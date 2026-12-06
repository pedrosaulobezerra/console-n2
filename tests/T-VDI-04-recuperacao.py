#!/usr/bin/env python3
"""T-VDI-04 - Reconciliacao banco x host, recuperacao de provisionamento incompleto e liberacao.

Pre-requisito: a instancia do operador em "disponivel" (T-VDI-02/03).
Prova:
  1. Reconciliacao: a VM e desligada e religada DIRETO no agente (fora do console); o
     console percebe sozinho (desligada) e, ao religar, refaz a prontidao antes de "disponivel".
  2. (opcional, interativo) Agente fora do ar: o console mostra inacessivel/desatualizado
     e nao muda estados por falta de resposta.
  3. Exclusao: a VM some do host, a reserva e liberada e a RAM livre do host volta a subir.
  4. Recuperacao: uma nova instancia e pedida e o servico console-n2 e REINICIADO no meio
     do provisionamento; depois do reinicio o worker retoma da etapa salva no banco e a
     instancia chega a "disponivel" sem VM duplicada.
No fim a instancia nova e excluida (use MANTER=1 para deixa-la ligada).
Uso (Debian):  cd /opt/console-n2 && sudo -v && ./venv/bin/python tests/T-VDI-04-recuperacao.py
"""
import os
import subprocess
import sys
import time
import uuid

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lab_cli import Console, Evidencia, ram_suficiente  # noqa: E402

AGENTE = os.environ.get("LAB_AGENT_URL", "http://192.168.56.1:8765")


def token_agente():
    if os.environ.get("LAB_AGENT_TOKEN"):
        return os.environ["LAB_AGENT_TOKEN"]
    r = subprocess.run(["sudo", "sed", "-n", "s/^LAB_AGENT_TOKEN=//p", "/etc/console-n2.env"], capture_output=True, text=True)
    return r.stdout.strip()


def reiniciar_console():
    if os.environ.get("SEM_REINICIO") == "1":  # so para o teste com agente simulado
        return 0
    return subprocess.run(["sudo", "systemctl", "restart", "console-n2"]).returncode


class Agente:
    def __init__(self):
        self.s = requests.Session()
        self.s.trust_env = False
        self.s.headers["Authorization"] = "Bearer " + token_agente()

    def lista(self):
        return {i["nome"]: i for i in self.s.get(AGENTE + "/instances", timeout=15).json()["instancias"]}

    def acao(self, nome, acao):
        return self.s.post(f"{AGENTE}/instances/{nome}/{acao}", timeout=150)

    def metricas(self):
        return self.s.get(AGENTE + "/host/metrics", timeout=15).json()


def esperar(op, iid, alvos, limite, passo=3):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limite:
        try:
            j = op.get(f"/api/lab/instances/{iid}").json()
            if j["estado"] in alvos:
                return j, time.monotonic() - t0
        except (requests.RequestException, ValueError):
            pass  # console reiniciando
        time.sleep(passo)
    return op.get(f"/api/lab/instances/{iid}").json(), time.monotonic() - t0


def main():
    ev = Evidencia("T-VDI-04", "reconciliacao banco x host, recuperacao e liberacao")
    adm = Console("admin")
    op = Console("operador")
    ag = Agente()
    try:
        ev.check("P0", isinstance(ag.lista(), dict), "acesso direto ao agente (simula acao fora do console)", AGENTE)
    except Exception as e:  # noqa: BLE001
        ev.check("P0", False, "acesso direto ao agente", repr(e)[:120])
        ev.salvar()
        sys.exit(1)
    minhas = [i for i in op.get("/api/lab/instances").json()["instancias"] if i["estado"] == "disponivel"]
    if not minhas:
        ev.log("Nenhuma instancia 'disponivel' do operador. Rode o T-VDI-02 antes.")
        ev.salvar()
        sys.exit(1)
    inst = minhas[0]
    iid, nome = inst["id"], inst["nome"]
    ev.log(f"Instancia : id={iid} {nome}")

    # ---------------------------------------------------------------- 1. reconciliacao
    ev.log("1. Reconciliacao: desligando a VM direto no agente (fora do console)...")
    r = ag.acao(nome, "stop")
    ev.log(f"   agente: stop -> HTTP {r.status_code} acao={r.json().get('acao')}")
    j, dt = esperar(op, iid, ("desligada", "falha"), 90)
    ev.check("C1", j["estado"] == "desligada", "console detectou a VM desligada fora dele (reconciliacao)",
             f"em {dt:.0f} s; estado={j['estado']}")
    evs = adm.get(f"/api/lab/instances/{iid}").json()["eventos"]
    ev.check("C2", any(e["tipo"] == "reconciliacao" for e in evs), "divergencia registrada no historico",
             next((e["detalhe"] for e in evs if e["tipo"] == "reconciliacao"), ""))
    ev.log("   religando direto no agente...")
    r = ag.acao(nome, "start")
    ev.log(f"   agente: start -> HTTP {r.status_code} estado={r.json().get('estado')}")
    j, dt = esperar(op, iid, ("iniciando", "disponivel", "falha"), 60, passo=2)
    ev.check("C3", j["estado"] == "iniciando", "console marcou 'iniciando' e foi verificar a prontidao (nao 'disponivel' direto)",
             f"estado={j['estado']} etapa={j.get('etapa')}")
    j, dt2 = esperar(op, iid, ("disponivel", "falha"), 300)
    ev.check("C4", j["estado"] == "disponivel", "voltou a 'disponivel' so depois de IP + 3389", f"em {dt + dt2:.0f} s")

    # ---------------------------------------------------------------- 2. agente fora do ar (opcional)
    if sys.stdin.isatty() and os.environ.get("PULAR_AGENTE") != "1":
        ev.log("2. Agente fora do ar (opcional).")
        resp = input("   Pare o run.ps1 no Windows (Ctrl+C) e tecle Enter, ou digite p e Enter para pular: ").strip().lower()
        if resp != "p":
            time.sleep(3)
            st = op.get("/api/lab/status").json()
            cap = op.get("/api/lab/capacity").json()
            ev.check("A1", not st["agente"]["alcancavel"], "status mostra o agente inacessivel", f"erro={st['agente'].get('erro')}")
            ev.check("A2", cap["consumido"] is None and cap["desatualizado"], "capacidade sem numero inventado (desatualizado)",
                     f"erro_agente={cap.get('erro_agente')}")
            time.sleep(35)  # passa por uma reconciliacao
            e = op.get(f"/api/lab/instances/{iid}").json()["estado"]
            ev.check("A3", e == "disponivel", "estado da instancia nao mudou por falta de resposta", f"estado={e}")
            input("   Inicie o run.ps1 de novo e tecle Enter: ")
            for _ in range(20):
                if op.get("/api/lab/status").json()["agente"]["alcancavel"]:
                    break
                time.sleep(2)
            ev.check("A4", op.get("/api/lab/status").json()["agente"]["alcancavel"], "agente acessivel de novo")
    else:
        ev.log("2. Agente fora do ar: pulado.")

    # ---------------------------------------------------------------- 3. exclusao e liberacao
    ev.log("3. Exclusao e liberacao de recursos")
    m0 = ag.metricas()
    cap0 = op.get("/api/lab/capacity").json()
    r = op.delete(f"/api/lab/instances/{iid}", idem="t-vdi-04-" + uuid.uuid4().hex[:10])
    j, dt = esperar(op, iid, ("excluida", "falha"), 180)
    ev.check("D1", j["estado"] == "excluida", "instancia excluida pelo console", f"em {dt:.0f} s")
    ev.check("D2", nome not in ag.lista(), "VM nao existe mais no host (conferido no agente)")
    cap1 = op.get("/api/lab/capacity").json()
    ev.check("D3", cap1["reservado"]["memoria_mb"] == cap0["reservado"]["memoria_mb"] - inst["memoria_mb"],
             "reserva liberada", f"reservado {cap0['reservado']['memoria_mb']} -> {cap1['reservado']['memoria_mb']} MiB")
    time.sleep(5)
    m1 = ag.metricas()
    ganho = m1["ram"]["livre_mb"] - m0["ram"]["livre_mb"]
    ev.check("D4", ganho > 0, "RAM livre do host subiu depois da exclusao (consumido real)",
             f"{m0['ram']['livre_mb']} -> {m1['ram']['livre_mb']} MB ({ganho:+d} MB)")

    # ---------------------------------------------------------------- 4. reinicio no meio
    ev.log("4. Recuperacao: reinicio do console no meio do provisionamento")
    if not ram_suficiente(op, "pequeno", ev):
        ev.salvar()
        sys.exit(1)
    r = op.post("/api/lab/instances", {"perfil": "pequeno"}, idem="t-vdi-04-" + uuid.uuid4().hex[:10])
    if not ev.check("R0", r.status_code == 202, "nova instancia solicitada", f"HTTP {r.status_code} {r.json().get('erro', '')}"):
        ev.salvar()
        sys.exit(1)
    nid, nnome = r.json()["instancia"]["id"], r.json()["instancia"]["nome"]
    j, dt = esperar(op, nid, ("iniciando", "disponivel", "falha"), 120, passo=1)
    etapa_antes = j.get("etapa")
    ev.log(f"   no momento do reinicio: estado={j['estado']} etapa={etapa_antes} (t={dt:.0f} s)")
    rc = reiniciar_console()
    t_rei = time.monotonic()
    ev.check("R1", rc == 0 and j["estado"] == "iniciando", "console reiniciado com a instancia em provisionamento",
             f"systemctl restart -> {rc}")
    j, dt = esperar(op, nid, ("disponivel", "falha"), 420)
    ev.check("R2", j["estado"] == "disponivel", "worker retomou do banco e a instancia ficou disponivel",
             f"{time.monotonic() - t_rei:.0f} s apos o reinicio" + (f" erro={j.get('erro')}" if j.get("erro") else ""))
    lista = [n for n in ag.lista() if n.startswith("lab-")]
    ev.check("R3", lista.count(nnome) == 1 and len(lista) == 1, "sem VM duplicada no host", f"VMs lab-* no host={lista}")
    evs = sorted(adm.get(f"/api/lab/instances/{nid}").json()["eventos"], key=lambda e: e["id"])
    seq = [e["para"] for e in evs if e["tipo"] == "estado"]
    ev.check("R4", "falha" not in seq, "historico sem falha", " -> ".join(seq))

    if os.environ.get("MANTER") == "1":
        ev.log(f"Instancia {nnome} (id={nid}) mantida ligada (MANTER=1).")
    else:
        op.delete(f"/api/lab/instances/{nid}", idem="t-vdi-04-" + uuid.uuid4().hex[:10])
        j, _ = esperar(op, nid, ("excluida",), 180)
        ev.check("F1", j["estado"] == "excluida", "limpeza: instancia de teste excluida")
    ev.salvar()


if __name__ == "__main__":
    main()
