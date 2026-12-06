"""Agente do Windows simulado (HTTP real em 127.0.0.1, porta aleatoria).

Imita o contrato do lab-agent 1.0.0: token Bearer, idempotencia por nome e por
Idempotency-Key, estados desligada/ligada/incompleta/orfa, 507 por limite,
DELETE idempotente. Permite injetar falhas para os testes.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROFILES = {"pequeno": {"cpus": 1, "memory_mb": 2048}, "medio": {"cpus": 2, "memory_mb": 3072}}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FakeAgentState:
    def __init__(self, token="token-de-teste-123"):
        self.token = token
        self.vms: dict[str, dict] = {}
        self.orphans: set[str] = set()
        self.idem: dict[str, tuple[str, int, dict]] = {}
        self.max_instances = 2
        self.fail_next: dict[str, tuple[int, str]] = {}  # rota -> (status, codigo)
        self.calls: list[tuple[str, str, dict]] = []
        self.down = False
        self.mac_seq = 0x10
        self.lock = threading.Lock()

    def view(self, name):
        vm = self.vms[name]
        estado = {"poweroff": "desligada", "running": "ligada"}.get(vm["vmstate"], vm["vmstate"])
        if not vm["provisionada"]:
            estado = "incompleta"
        return {"nome": name, "estado": estado, "vmstate": vm["vmstate"], "provisionada": vm["provisionada"],
                "perfil": vm["perfil"], "mac": vm["mac"], "rede": {"nic1": "intnet", "intnet1": "lab"},
                "memoria_mb": PROFILES[vm["perfil"]]["memory_mb"], "cpus": PROFILES[vm["perfil"]]["cpus"],
                "consultado_em": now()}

    # helpers para os testes
    def power_off_outside(self, name):
        self.vms[name]["vmstate"] = "poweroff"

    def power_on_outside(self, name):
        self.vms[name]["vmstate"] = "running"


def make_handler(st: FakeAgentState):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _err(self, status, code, msg="erro simulado"):
            self._send(status, {"erro": code, "mensagem": msg})

        def _handle(self, method):
            if st.down:
                self.connection.close()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            path = self.path.split("?")[0]
            st.calls.append((method, path, body))
            if path == "/health":
                return self._send(200, {"status": "ok", "versao": "1.0.0", "horario": now()})
            if self.headers.get("Authorization") != f"Bearer {st.token}":
                return self._err(401, "token_invalido", "token ausente ou invalido")
            key = f"{method} {path}"
            for k in list(st.fail_next):
                if key.startswith(k):
                    status, code = st.fail_next.pop(k)
                    return self._err(status, code)
            with st.lock:
                return self._route(method, path, body)

        def _route(self, method, path, body):
            parts = [p for p in path.split("/") if p]
            if path == "/host/metrics":
                running = [n for n, v in st.vms.items() if v["vmstate"] == "running"]
                return self._send(200, {"origem": {"host": "SIMULADO", "fonte": "teste"}, "coletado_em": now(),
                                        "ram": {"livre_mb": 6000, "total_mb": 16087, "uso_pct": 62.0},
                                        "cpu": {"uso_pct": 3.5, "nucleos_logicos": 12},
                                        "disco": {"caminho": "C:\\", "livre_gb": 89.9, "total_gb": 475.0},
                                        "instancias_lab_ligadas": running,
                                        "limites": {"max_instancias": st.max_instances}})
            if path == "/images":
                return self._send(200, {"imagens": [{"id": "BASE-LINUX-v1@base-v4", "vm_base": "BASE-LINUX-v1",
                                                     "snapshot": "base-v4",
                                                     "base": {"existe": True, "snapshot_presente": True},
                                                     "versao": {"campos": {"versao": "BASE-LINUX-v1"}}}],
                                        "perfis": PROFILES})
            if path == "/instances" and method == "GET":
                items = [st.view(n) for n in st.vms]
                items += [{"nome": n, "estado": "orfa", "provisionada": False} for n in st.orphans]
                return self._send(200, {"instancias": items})
            if path == "/instances" and method == "POST":
                name, prof = body.get("nome"), body.get("perfil")
                if prof not in PROFILES:
                    return self._err(400, "perfil_invalido")
                ik = self.headers.get("Idempotency-Key")
                if ik and ik in st.idem:
                    pn, ps, pb = st.idem[ik]
                    if pn != json.dumps(body, sort_keys=True):
                        return self._err(409, "idempotencia_conflito")
                    return self._send(ps, {**pb, "replay": True})
                if name in st.vms:
                    vm = st.vms[name]
                    if vm["provisionada"]:
                        status, res = 200, {**st.view(name), "criada_agora": False}
                    else:
                        vm["provisionada"] = True
                        status, res = 201, {**st.view(name), "criada_agora": True, "retomada": True}
                else:
                    if len(st.vms) >= st.max_instances:
                        return self._err(507, "limite_instancias")
                    st.mac_seq += 1
                    st.vms[name] = {"vmstate": "poweroff", "provisionada": True, "perfil": prof,
                                    "mac": f"08:00:27:aa:bb:{st.mac_seq:02x}"}
                    status, res = 201, {**st.view(name), "criada_agora": True}
                if ik:
                    st.idem[ik] = (json.dumps(body, sort_keys=True), status, res)
                return self._send(status, res)
            if len(parts) >= 2 and parts[0] == "instances":
                name = parts[1]
                if method == "DELETE":
                    passos = []
                    if name in st.vms:
                        del st.vms[name]
                        passos.append("unregistervm --delete")
                    if name in st.orphans:
                        st.orphans.discard(name)
                        passos.append("pasta removida")
                    return self._send(200, {"nome": name, "removida": bool(passos),
                                            "passos": passos or ["nada a fazer (não existia)"]})
                if name not in st.vms:
                    if name in st.orphans and method == "GET":
                        return self._send(200, {"nome": name, "estado": "orfa", "provisionada": False})
                    return self._err(404, "nao_encontrada")
                if method == "GET" and len(parts) == 2:
                    return self._send(200, st.view(name))
                if method == "POST" and len(parts) == 3 and parts[2] == "start":
                    if not st.vms[name]["provisionada"]:
                        return self._err(409, "incompleta")
                    st.vms[name]["vmstate"] = "running"
                    return self._send(200, {**st.view(name), "acao": "ligar"})
                if method == "POST" and len(parts) == 3 and parts[2] == "stop":
                    st.vms[name]["vmstate"] = "poweroff"
                    return self._send(200, {**st.view(name), "acao": "acpi"})
            return self._err(404, "rota_inexistente")

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_DELETE(self):
            self._handle("DELETE")

    return H


class FakeAgent:
    def __init__(self):
        self.state = FakeAgentState()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
