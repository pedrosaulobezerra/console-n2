"""Agente do laboratório virtual (host Windows) — projeto N2 Redes II.

Controla o VirtualBox do host por VBoxManage.exe, sempre por lista de
argumentos (subprocess sem shell), e expõe uma API REST pequena para o
backend do console (Debian). Não existe operação de comando livre.

Segurança:
  * escuta só no endereço configurado (192.168.56.1, rede host-only);
  * aceita só clientes da lista `allowed_clients`;
  * exige token Bearer (variável LAB_AGENT_TOKEN ou arquivo `token_file`),
    comparado em tempo constante; o token nunca vai para o log;
  * nomes de VM por regex ^lab-[a-z0-9-]{1,30}$; a imagem-base só é lida
    e usada como origem do clone, nunca alterada;
  * log de auditoria (JSON por linha) de cada requisição e de cada chamada
    ao VBoxManage.

Uso: python agent.py            (lê LAB_AGENT_CONFIG ou lab-agent.config.json)
"""
from __future__ import annotations

import contextvars
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import logging
import logging.handlers
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

VERSION = "1.0.0"
NAME_RE = re.compile(r"^lab-[a-z0-9-]{1,30}$")
IDEM_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MAX_BODY = 4096
EXTRA_PROFILE = "lab/profile"
EXTRA_PROVISIONED = "lab/provisioned"
EXTRA_CREATED = "lab/created_at"

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
audit_log = logging.getLogger("lab_agent.audit")


# --------------------------------------------------------------------------- erros
class AgentError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def now_local_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def audit(event: str, **fields) -> None:
    rec = {"ts": now_iso(), "req": request_id.get(), "evento": event, **fields}
    audit_log.info(json.dumps(rec, ensure_ascii=False, default=str))


# --------------------------------------------------------------------------- config
@dataclass
class Config:
    host: str = "192.168.56.1"
    port: int = 8765
    allowed_clients: list[str] = field(default_factory=lambda: ["192.168.56.1", "192.168.56.10"])
    token_file: str | None = None
    data_dir: str = "data"
    vboxmanage: str = r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
    vm_folder: str | None = None
    base_vm: str = "BASE-LINUX-v1"
    base_snapshot: str = "base-v4"
    base_version_file: str = r"C:\lab-vdi\base\BASE-LINUX-v4.versao.txt"
    intnet: str = "lab"
    profiles: dict = field(default_factory=lambda: {
        "pequeno": {"cpus": 1, "memory_mb": 2048},
        "medio": {"cpus": 2, "memory_mb": 3072},
    })
    max_instances: int = 2
    min_free_disk_gb: float = 15
    ram_reserve_mb: int = 1024
    stop_timeout_s: float = 60
    lock_wait_s: float = 30
    clone_timeout_s: float = 300
    cmd_timeout_s: float = 60
    ssl_certfile: str | None = None
    ssl_keyfile: str | None = None
    disk_path: str = "C:\\"

    @classmethod
    def load(cls, path: str | os.PathLike) -> "Config":
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        known = set(cls.__dataclass_fields__)
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"chaves desconhecidas na configuração: {sorted(unknown)}")
        cfg = cls(**raw)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        ip = ipaddress.ip_address(self.host)
        if ip.is_unspecified or not ip.is_private:
            raise ValueError("host deve ser um IP privado específico (ex.: 192.168.56.1), nunca 0.0.0.0")
        for c in self.allowed_clients:
            if c != "testclient":
                ipaddress.ip_address(c)
        if NAME_RE.match(self.base_vm.lower()) or self.base_vm.lower().startswith("lab-"):
            raise ValueError("base_vm não pode ter o prefixo lab- (o agente apaga VMs lab-*)")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", self.base_vm):
            raise ValueError("base_vm inválida")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", self.base_snapshot):
            raise ValueError("base_snapshot inválido")
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", self.intnet):
            raise ValueError("intnet inválida")
        if not self.profiles:
            raise ValueError("defina pelo menos um perfil")
        for name, p in self.profiles.items():
            if not re.fullmatch(r"[a-z0-9_-]{1,20}", name):
                raise ValueError(f"nome de perfil inválido: {name}")
            if not (1 <= int(p["cpus"]) <= 8 and 512 <= int(p["memory_mb"]) <= 16384):
                raise ValueError(f"perfil {name} fora dos limites")


def load_token(cfg: Config) -> str:
    token = os.environ.get("LAB_AGENT_TOKEN", "").strip()
    if not token and cfg.token_file:
        token = Path(cfg.token_file).read_text(encoding="utf-8-sig").strip()
    if len(token) < 32:
        raise ValueError("token ausente ou curto (mínimo 32 caracteres): use LAB_AGENT_TOKEN ou token_file")
    return token


# --------------------------------------------------------------------------- VBoxManage
@dataclass
class RunResult:
    rc: int
    out: str
    err: str


Runner = Callable[[list[str], float], RunResult]


def make_subprocess_runner(vboxmanage: str) -> Runner:
    def run(args: list[str], timeout: float) -> RunResult:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            p = subprocess.run(
                [vboxmanage, *args], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout, shell=False, creationflags=flags,
            )
        except subprocess.TimeoutExpired:
            raise AgentError(504, "timeout", f"VBoxManage excedeu {timeout:.0f} s ({args[0]})")
        except FileNotFoundError:
            raise AgentError(500, "vboxmanage_ausente", f"VBoxManage não encontrado em {vboxmanage}")
        return RunResult(p.returncode, p.stdout, p.stderr)
    return run


class VBox:
    """Fachada fina sobre o VBoxManage. Só monta listas de argumentos fixas."""

    def __init__(self, runner: Runner, cfg: Config):
        self.runner, self.cfg = runner, cfg

    def run(self, args: list[str], timeout: float | None = None, check: bool = True) -> RunResult:
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise TypeError("argumentos do VBoxManage devem ser lista de str")
        t0 = time.monotonic()
        res = self.runner(args, timeout or self.cfg.cmd_timeout_s)
        audit("vboxmanage", args=args, rc=res.rc, ms=int((time.monotonic() - t0) * 1000),
              stderr=res.err.strip()[:300] if res.rc else "")
        if check and res.rc != 0:
            raise AgentError(502, "vboxmanage_falhou", f"VBoxManage {args[0]} falhou",
                             {"stderr": res.err.strip()[-500:]})
        return res

    @staticmethod
    def _parse_list(out: str) -> list[str]:
        names = []
        for line in out.splitlines():
            m = re.match(r'^"(.*)" \{[0-9a-fA-F-]+\}$', line.strip())
            if m:
                names.append(m.group(1))
        return names

    def list_vms(self) -> list[str]:
        return self._parse_list(self.run(["list", "vms"]).out)

    def list_running(self) -> list[str]:
        return self._parse_list(self.run(["list", "runningvms"]).out)

    def showvminfo(self, name: str) -> dict[str, str]:
        out = self.run(["showvminfo", name, "--machinereadable"]).out
        info: dict[str, str] = {}
        for line in out.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            info[k.strip().strip('"')] = v.strip().strip('"')
        return info

    def get_extra(self, name: str, key: str) -> str | None:
        out = self.run(["getextradata", name, key]).out.strip()
        if out.startswith("Value:"):
            return out[len("Value:"):].strip()
        return None

    def set_extra(self, name: str, key: str, value: str) -> None:
        self.run(["setextradata", name, key, value])

    def default_machine_folder(self) -> str:
        out = self.run(["list", "systemproperties"]).out
        for line in out.splitlines():
            if line.lower().startswith("default machine folder:"):
                return line.split(":", 1)[1].strip()
        raise AgentError(500, "sem_pasta_vms", "não achei 'Default machine folder' no VBoxManage")


# --------------------------------------------------------------------------- idempotência
class IdempotencyStore:
    TTL = 24 * 3600

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}
        cutoff = time.time() - self.TTL
        return {k: v for k, v in data.items() if v.get("t", 0) >= cutoff}

    def get(self, key: str) -> dict | None:
        with self.lock:
            return self._load().get(key)

    def put(self, key: str, fingerprint: str, status: int, body: dict) -> None:
        with self.lock:
            data = self._load()
            data[key] = {"t": time.time(), "fp": fingerprint, "status": status, "body": body}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)


# --------------------------------------------------------------------------- serviço
STATE_MAP = {
    "running": "ligada", "poweroff": "desligada", "aborted": "abortada", "saved": "salva",
    "paused": "pausada", "starting": "iniciando", "restoring": "iniciando",
    "stopping": "desligando", "saving": "salvando",
}


def validate_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise AgentError(400, "nome_invalido", "nome deve seguir ^lab-[a-z0-9-]{1,30}$")
    return name


def format_mac(raw: str | None) -> str | None:
    if not raw or not re.fullmatch(r"[0-9A-Fa-f]{12}", raw):
        return None
    raw = raw.lower()
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


class LabService:
    def __init__(self, cfg: Config, runner: Runner, sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.vbox = VBox(runner, cfg)
        self.sleep = sleep
        self.lock = threading.Lock()
        data = Path(cfg.data_dir)
        data.mkdir(parents=True, exist_ok=True)
        self.idem = IdempotencyStore(data / "idempotency.json")
        self._vm_folder = cfg.vm_folder

    # ---- utilidades
    def vm_folder(self) -> Path:
        if not self._vm_folder:
            self._vm_folder = self.vbox.default_machine_folder()
        return Path(self._vm_folder)

    def mutation(self):
        svc = self

        class _Ctx:
            def __enter__(self_inner):
                if not svc.lock.acquire(timeout=svc.cfg.lock_wait_s):
                    raise AgentError(409, "ocupado", "outra operação está em andamento; tente de novo")

            def __exit__(self_inner, *exc):
                svc.lock.release()
        return _Ctx()

    def leftover_dir(self, name: str) -> Path | None:
        """Pasta de VM não registrada (clone que parou no meio)."""
        validate_name(name)
        base = self.vm_folder()
        p = base / name
        if p.is_dir() and not p.is_symlink() and not getattr(os.path, "isjunction", lambda _: False)(p):
            if p.resolve().parent == base.resolve():
                return p
        return None

    def lab_vms(self) -> list[str]:
        return [n for n in self.vbox.list_vms() if NAME_RE.fullmatch(n)]

    def view(self, name: str) -> dict:
        info = self.vbox.showvminfo(name)
        provisioned = self.vbox.get_extra(name, EXTRA_PROVISIONED) == "1"
        vstate = info.get("VMState", "desconhecido")
        estado = STATE_MAP.get(vstate, vstate) if provisioned else "incompleta"
        return {
            "nome": name,
            "estado": estado,
            "vmstate": vstate,
            "provisionada": provisioned,
            "perfil": self.vbox.get_extra(name, EXTRA_PROFILE),
            "criada_em": self.vbox.get_extra(name, EXTRA_CREATED),
            "mac": format_mac(info.get("macaddress1")),
            "rede": {"nic1": info.get("nic1"), "intnet1": info.get("intnet1")},
            "memoria_mb": int(info["memory"]) if info.get("memory", "").isdigit() else None,
            "cpus": int(info["cpus"]) if info.get("cpus", "").isdigit() else None,
            "estado_desde": info.get("VMStateChangeTime"),
            "consultado_em": now_iso(),
        }

    def wait_state(self, name: str, ok: set[str], timeout: float) -> str:
        deadline = time.monotonic() + timeout
        state = self.vbox.showvminfo(name).get("VMState", "")
        while state not in ok and time.monotonic() < deadline:
            self.sleep(2)
            state = self.vbox.showvminfo(name).get("VMState", "")
        return state

    # ---- leitura
    def metrics(self) -> dict:
        import psutil
        vm = psutil.virtual_memory()
        du = shutil.disk_usage(self.cfg.disk_path)
        try:
            running = [n for n in self.vbox.list_running() if NAME_RE.fullmatch(n)]
        except AgentError:
            running = None
        return {
            "origem": {"host": socket.gethostname(), "fonte": "psutil + shutil.disk_usage + VBoxManage"},
            "coletado_em": now_iso(),
            "coletado_em_local": now_local_iso(),
            "ram": {"livre_mb": vm.available // 2**20, "total_mb": vm.total // 2**20, "uso_pct": vm.percent},
            "cpu": {"uso_pct": psutil.cpu_percent(interval=0.5), "nucleos_logicos": psutil.cpu_count()},
            "disco": {"caminho": self.cfg.disk_path, "livre_gb": round(du.free / 2**30, 1),
                      "total_gb": round(du.total / 2**30, 1)},
            "instancias_lab_ligadas": running,
            "limites": {"max_instancias": self.cfg.max_instances, "min_disco_livre_gb": self.cfg.min_free_disk_gb,
                        "reserva_ram_mb": self.cfg.ram_reserve_mb},
        }

    def images(self) -> dict:
        p = Path(self.cfg.base_version_file)
        try:
            text = p.read_text(encoding="utf-8-sig", errors="replace")[:4096]
            versao = {"arquivo": str(p), "conteudo": text.strip(),
                      "campos": dict(l.split("=", 1) for l in text.splitlines() if "=" in l)}
        except FileNotFoundError:
            versao = {"arquivo": str(p), "erro": "arquivo de versão não encontrado"}
        try:
            info = self.vbox.showvminfo(self.cfg.base_vm)
            snaps = [v for k, v in info.items() if k.startswith("SnapshotName")]
            base = {"existe": True, "vmstate": info.get("VMState"), "snapshots": snaps,
                    "snapshot_presente": self.cfg.base_snapshot in snaps}
        except AgentError as e:
            base = {"existe": False, "erro": e.message}
        return {
            "imagens": [{
                "id": f"{self.cfg.base_vm}@{self.cfg.base_snapshot}",
                "vm_base": self.cfg.base_vm, "snapshot": self.cfg.base_snapshot,
                "base": base, "versao": versao,
            }],
            "perfis": self.cfg.profiles,
            "consultado_em": now_iso(),
        }

    def list_instances(self) -> dict:
        names = self.lab_vms()
        items = []
        for n in names:
            try:
                items.append(self.view(n))
            except AgentError as e:
                items.append({"nome": n, "estado": "inacessivel", "erro": e.message})
        try:
            folder = self.vm_folder()
            for p in sorted(folder.iterdir()) if folder.is_dir() else []:
                if p.is_dir() and NAME_RE.fullmatch(p.name) and p.name not in names:
                    items.append({"nome": p.name, "estado": "orfa", "provisionada": False,
                                  "detalhe": "pasta sem VM registrada; DELETE limpa"})
        except (OSError, AgentError):
            pass
        return {"instancias": items, "consultado_em": now_iso()}

    def get_instance(self, name: str) -> dict:
        validate_name(name)
        if name in self.vbox.list_vms():
            return self.view(name)
        if self.leftover_dir(name):
            return {"nome": name, "estado": "orfa", "provisionada": False,
                    "detalhe": "pasta sem VM registrada; DELETE limpa", "consultado_em": now_iso()}
        raise AgentError(404, "nao_encontrada", f"instância {name} não existe")

    # ---- escrita
    def _configure(self, name: str, profile: str) -> None:
        p = self.cfg.profiles[profile]
        self.vbox.set_extra(name, EXTRA_PROFILE, profile)
        self.vbox.run(["modifyvm", name, "--memory", str(int(p["memory_mb"])), "--cpus", str(int(p["cpus"])),
                       "--nic1", "intnet", "--intnet1", self.cfg.intnet,
                       "--nic2", "none", "--nic3", "none", "--nic4", "none"])
        self.vbox.set_extra(name, EXTRA_CREATED, now_iso())
        self.vbox.set_extra(name, EXTRA_PROVISIONED, "1")

    def create(self, name: str, profile: str) -> tuple[int, dict]:
        validate_name(name)
        if profile not in self.cfg.profiles:
            raise AgentError(400, "perfil_invalido", f"perfis aceitos: {sorted(self.cfg.profiles)}")
        with self.mutation():
            vms = self.vbox.list_vms()
            if name in vms:
                cur = self.view(name)
                if cur["provisionada"]:
                    if cur["perfil"] != profile:
                        raise AgentError(409, "conflito_perfil",
                                         f"{name} já existe com perfil {cur['perfil']}")
                    return 200, {**cur, "criada_agora": False}
                if cur["vmstate"] != "poweroff":
                    raise AgentError(409, "incompleta_ligada", f"{name} está incompleta e não desligada; use DELETE")
                audit("retomada", vm=name, perfil=profile)
                self._configure(name, profile)
                return 201, {**self.view(name), "criada_agora": True, "retomada": True}
            if self.leftover_dir(name):
                raise AgentError(409, "orfa", f"há restos de um clone {name} no disco; faça DELETE antes")
            if len([n for n in vms if NAME_RE.fullmatch(n)]) >= self.cfg.max_instances:
                raise AgentError(507, "limite_instancias", f"limite de {self.cfg.max_instances} instâncias atingido")
            free_gb = shutil.disk_usage(self.cfg.disk_path).free / 2**30
            if free_gb < self.cfg.min_free_disk_gb:
                raise AgentError(507, "disco_insuficiente",
                                 f"{free_gb:.1f} GB livres, mínimo {self.cfg.min_free_disk_gb} GB")
            if self.cfg.base_vm not in vms:
                raise AgentError(500, "base_ausente", f"VM base {self.cfg.base_vm} não registrada")
            self.vbox.run(["clonevm", self.cfg.base_vm, "--snapshot", self.cfg.base_snapshot,
                           "--options", "link", "--name", name,
                           "--basefolder", str(self.vm_folder()), "--register"],
                          timeout=self.cfg.clone_timeout_s)
            self._configure(name, profile)
            return 201, {**self.view(name), "criada_agora": True}

    def start(self, name: str) -> dict:
        validate_name(name)
        with self.mutation():
            if name not in self.vbox.list_vms():
                raise AgentError(404, "nao_encontrada", f"instância {name} não existe")
            cur = self.view(name)
            if not cur["provisionada"]:
                raise AgentError(409, "incompleta", f"{name} está incompleta; repita o POST /instances ou DELETE")
            if cur["vmstate"] in ("running", "starting", "restoring"):
                return {**cur, "acao": "nenhuma (já ligada)"}
            import psutil
            free_mb = psutil.virtual_memory().available // 2**20
            need = (cur["memoria_mb"] or 0) + self.cfg.ram_reserve_mb
            if free_mb < need:
                raise AgentError(507, "ram_insuficiente", f"{free_mb} MB livres, precisa de {need} MB")
            if cur["vmstate"] == "paused":
                self.vbox.run(["controlvm", name, "resume"])
            else:
                self.vbox.run(["startvm", name, "--type", "headless"], timeout=self.cfg.cmd_timeout_s)
            return {**self.view(name), "acao": "ligar"}

    def stop(self, name: str) -> dict:
        validate_name(name)
        with self.mutation():
            if name not in self.vbox.list_vms():
                raise AgentError(404, "nao_encontrada", f"instância {name} não existe")
            state = self.vbox.showvminfo(name).get("VMState", "")
            if state in ("poweroff", "aborted"):
                return {**self.view(name), "acao": "nenhuma (já desligada)"}
            if state == "saved":
                self.vbox.run(["discardstate", name])
                return {**self.view(name), "acao": "descartar estado salvo"}
            acao = "poweroff"
            if state == "running":
                acao = "acpi"
                self.vbox.run(["controlvm", name, "acpipowerbutton"])
                state = self.wait_state(name, {"poweroff", "aborted"}, self.cfg.stop_timeout_s)
                if state not in ("poweroff", "aborted"):
                    acao = "acpi + poweroff (timeout)"
            if state not in ("poweroff", "aborted"):
                self.vbox.run(["controlvm", name, "poweroff"], check=False)
                self.wait_state(name, {"poweroff", "aborted"}, 30)
            return {**self.view(name), "acao": acao}

    def delete(self, name: str) -> dict:
        validate_name(name)
        passos: list[str] = []
        with self.mutation():
            if name in self.vbox.list_vms():
                state = self.vbox.showvminfo(name).get("VMState", "")
                if state not in ("poweroff", "aborted", "saved"):
                    self.vbox.run(["controlvm", name, "poweroff"], check=False)
                    passos.append("poweroff")
                    self.wait_state(name, {"poweroff", "aborted"}, 30)
                if state == "saved":
                    self.vbox.run(["discardstate", name], check=False)
                    passos.append("discardstate")
                last: AgentError | None = None
                for _ in range(3):
                    try:
                        self.vbox.run(["unregistervm", name, "--delete"], timeout=self.cfg.clone_timeout_s)
                        passos.append("unregistervm --delete")
                        last = None
                        break
                    except AgentError as e:
                        last = e
                        self.sleep(2)
                if last:
                    raise last
            left = self.leftover_dir(name)
            if left:
                shutil.rmtree(left)
                passos.append(f"pasta removida: {left}")
                audit("pasta_removida", vm=name, caminho=str(left))
        return {"nome": name, "removida": bool(passos), "passos": passos or ["nada a fazer (não existia)"]}


# --------------------------------------------------------------------------- app
def create_app(cfg: Config, token: str, runner: Runner | None = None,
               sleep: Callable[[float], None] = time.sleep) -> FastAPI:
    svc = LabService(cfg, runner or make_subprocess_runner(cfg.vboxmanage), sleep)
    app = FastAPI(title="lab-agent", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.svc = svc
    allowed = set(cfg.allowed_clients)
    token_b = token.encode()

    def err(status: int, code: str, msg: str, extra: dict | None = None) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return JSONResponse({"erro": code, "mensagem": msg, **(extra or {})}, status_code=status, headers=headers)

    @app.exception_handler(AgentError)
    async def _agent_error(_req: Request, e: AgentError):
        return err(e.status, e.code, e.message, e.extra)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, e: RequestValidationError):
        return err(400, "entrada_invalida", "corpo da requisição inválido")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        request_id.set(rid)
        client = request.client.host if request.client else "?"
        t0 = time.monotonic()
        base = {"cliente": client, "metodo": request.method, "caminho": request.url.path}
        if client not in allowed:
            audit("recusa", motivo="cliente_nao_permitido", status=403, **base)
            return err(403, "cliente_nao_permitido", "origem não permitida")
        if request.url.path != "/health":
            auth = request.headers.get("authorization", "")
            given = auth[7:].strip().encode() if auth[:7].lower() == "bearer " else b""
            if not hmac.compare_digest(given, token_b):
                audit("recusa", motivo="token_invalido", status=401, **base)
                return err(401, "nao_autenticado", "token ausente ou inválido")
        try:
            if int(request.headers.get("content-length") or 0) > MAX_BODY:
                return err(413, "corpo_grande", "corpo excede 4 KB")
        except ValueError:
            return err(400, "entrada_invalida", "content-length inválido")
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        audit("requisicao", status=response.status_code, ms=int((time.monotonic() - t0) * 1000), **base)
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "versao": VERSION, "horario": now_iso()}

    @app.get("/host/metrics")
    def host_metrics():
        return svc.metrics()

    @app.get("/images")
    def images():
        return svc.images()

    @app.get("/instances")
    def list_instances():
        return svc.list_instances()

    @app.get("/instances/{name}")
    def get_instance(name: str):
        return svc.get_instance(name)

    @app.post("/instances")
    async def create_instance(request: Request):
        try:
            body = json.loads(await request.body() or b"{}")
        except ValueError:
            raise AgentError(400, "entrada_invalida", "JSON inválido")
        if not isinstance(body, dict) or set(body) - {"nome", "perfil"}:
            raise AgentError(400, "entrada_invalida", "campos aceitos: nome, perfil")
        name, profile = body.get("nome"), body.get("perfil")
        validate_name(name)
        if not isinstance(profile, str):
            raise AgentError(400, "perfil_invalido", "perfil obrigatório")
        key = request.headers.get("idempotency-key")
        fp = hashlib.sha256(json.dumps({"nome": name, "perfil": profile}, sort_keys=True).encode()).hexdigest()
        if key is not None:
            if not IDEM_RE.fullmatch(key):
                raise AgentError(400, "idempotency_key_invalida", "Idempotency-Key: 8 a 64 caracteres [A-Za-z0-9_-]")
            prev = svc.idem.get(key)
            if prev:
                if prev["fp"] != fp:
                    raise AgentError(409, "idempotency_key_reusada", "chave já usada com outro corpo")
                audit("idempotencia_replay", chave=key, vm=name)
                return JSONResponse({**prev["body"], "replay": True}, status_code=prev["status"])
        from starlette.concurrency import run_in_threadpool
        status, result = await run_in_threadpool(svc.create, name, profile)
        audit("criar", vm=name, perfil=profile, status=status, criada_agora=result.get("criada_agora"))
        if key is not None:
            svc.idem.put(key, fp, status, result)
        return JSONResponse(result, status_code=status)

    @app.post("/instances/{name}/start")
    def start_instance(name: str):
        r = svc.start(name)
        audit("ligar", vm=name, acao=r.get("acao"))
        return r

    @app.post("/instances/{name}/stop")
    def stop_instance(name: str):
        r = svc.stop(name)
        audit("desligar", vm=name, acao=r.get("acao"))
        return r

    @app.delete("/instances/{name}")
    def delete_instance(name: str):
        r = svc.delete(name)
        audit("excluir", vm=name, passos=r["passos"])
        return r

    return app


def setup_logging(data_dir: str) -> None:
    logs = Path(data_dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(logs / "audit.jsonl", maxBytes=5 * 2**20,
                                              backupCount=10, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(message)s"))
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(logging.Formatter("%(message)s"))
    audit_log.handlers[:] = [fh, sh]
    audit_log.setLevel(logging.INFO)
    audit_log.propagate = False


def main() -> int:
    cfg_path = os.environ.get("LAB_AGENT_CONFIG") or str(Path(__file__).with_name("lab-agent.config.json"))
    try:
        cfg = Config.load(cfg_path)
        token = load_token(cfg)
    except (OSError, ValueError, TypeError) as e:
        print(f"ERRO de configuração ({cfg_path}): {e}", file=sys.stderr)
        return 2
    if not Path(cfg.vboxmanage).is_file():
        print(f"ERRO: VBoxManage não encontrado em {cfg.vboxmanage}", file=sys.stderr)
        return 2
    setup_logging(cfg.data_dir)
    audit("inicio", versao=VERSION, host=cfg.host, porta=cfg.port, clientes=cfg.allowed_clients)
    import uvicorn
    uvicorn.run(create_app(cfg, token), host=cfg.host, port=cfg.port, access_log=False,
                log_level="warning", ssl_certfile=cfg.ssl_certfile, ssl_keyfile=cfg.ssl_keyfile)
    return 0


if __name__ == "__main__":
    sys.exit(main())
