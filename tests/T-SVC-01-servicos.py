#!/usr/bin/env python3
"""T-SVC-01 - servicos da base pelo console: estado, ciclo de vida, logs, configuracao versionada e SSH por chave.

  V1  /api/svc/status lista Apache, vsftpd, Postfix, Dovecot e SSH com estado, PID e saude da aplicacao;
  V2  Leitor tenta reiniciar -> 403, nada executa, e a recusa fica na auditoria;
  V3  Admin reinicia o vsftpd: tarefa concluida so depois da verificacao (ativo + saudacao 220), PID novo;
  V4  logs do vsftpd com filtro e paginacao; filtro com caractere proibido -> 400;
  V5  SSH: MaxAuthTries 6 -> 4 validado (sshd -t), confirmado no servico e com nova conexao por chave;
      valor fora da faixa recusado sem mudar nada; restauracao da versao inicial;
  V6  Postfix (message_size_limit), Dovecot (mail_max_userip_connections) e vsftpd (max_clients): alterar e restaurar;
  V7  (opcional) parar o SSH pelo painel arma a recuperacao local; a porta 22 fecha; iniciar pelo painel reabre e desarma.

Uso (Debian): cd /opt/console-n2 && ./venv/bin/python tests/T-SVC-01-servicos.py   (pede Admin e Leitor)
"""
import os
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import Evidencia  # noqa: E402
from lab_cli import BASE, Console  # noqa: E402

SRV = "debian"


def porta(p):
    try:
        with socket.create_connection(("127.0.0.1", p), timeout=2):
            return True
    except OSError:
        return False


def timer_ativo():
    return subprocess.run(["systemctl", "is-active", "console-ssh-recupera.timer"], capture_output=True, text=True).stdout.strip() == "active"


def svc(c, nome):
    return next(s for s in c.get("/api/svc/status").json()["servicos"] if s["servico"] == nome)


def cfg_troca(ev, cod, adm, nome, novo):
    a = adm.get(f"/api/svc/{nome}/config").json()
    v0 = a["valor"]
    r = adm.s.put(f"{BASE}/api/svc/{nome}/config", json={"servidor": SRV, "valor": novo}, timeout=150)
    j = r.json()
    lido = adm.get(f"/api/svc/{nome}/config").json()
    versao_inicial = min(x["versao"] for x in lido["versoes"])
    rs = adm.post(f"/api/svc/{nome}/config/restaurar", {"servidor": SRV, "versao": versao_inicial}, timeout=150).json()
    volta = adm.get(f"/api/svc/{nome}/config").json()["valor"]
    ok = r.status_code == 200 and j.get("estado") == "concluida" and lido["valor"] == novo and rs.get("estado") == "concluida" and volta == v0
    ev.check(cod, ok, f"{a['parametro']}: {v0} -> {novo} confirmado e restaurado para {v0}",
             f"aplicar={r.status_code}/{j.get('estado')} lido={lido['valor']} restaurar={rs.get('estado')} final={volta}")
    return j


def main():
    adm = Console("Admin")
    lei = Console("Leitor")
    ev = Evidencia("T-SVC-01", "Servicos da base pelo console (estado, ciclo de vida, logs, configuracao, SSH por chave)")

    st = adm.get("/api/svc/status").json()
    nomes = {s["servico"]: s for s in st["servicos"]}
    ev.check("V1", set(nomes) == {"apache2", "vsftpd", "postfix", "dovecot", "ssh"} and all(s["estado"] == "ativo" and s["saude"]["ok"] for s in nomes.values()),
             "5 servicos com estado ativo e saude confirmada",
             "; ".join(f"{k}={v['estado']}/{v['saude']['detalhe']}/pid {v['pid']}" for k, v in nomes.items()))

    r = lei.post("/api/svc/vsftpd/acao", {"servidor": SRV, "acao": "restart"})
    aud = adm.get("/api/audit", params={"usuario": lei.usuario, "resultado": "recusado", "por_pagina": 5}).json().get("itens", [])
    ev.check("V2", r.status_code == 403 and any("/api/svc/vsftpd/acao" in str(e.get("detalhe")) or e.get("recurso", "").endswith("/acao") for e in aud),
             "Leitor nao reinicia (403) e a recusa fica na auditoria", f"HTTP {r.status_code}; eventos de recusa do leitor={len(aud)}")

    pid0 = nomes["vsftpd"]["pid"]
    r = adm.post("/api/svc/vsftpd/acao", {"servidor": SRV, "acao": "restart"}, timeout=120)
    j = r.json()
    pid1 = svc(adm, "vsftpd")["pid"]
    ev.check("V3", r.status_code == 200 and j.get("estado") == "concluida" and j.get("verificado") and pid1 and pid1 != pid0,
             "reiniciar vsftpd: concluida apos verificacao, PID novo", f"tarefa #{j.get('tarefa')} {j.get('mensagem')} PID {pid0}->{pid1}")

    lg = adm.get("/api/svc/vsftpd/logs", params={"filtro": "vsftpd", "por_pagina": 5}).json()
    ruim = adm.get("/api/svc/vsftpd/logs", params={"filtro": "$(id)"}).status_code
    ev.check("V4", lg.get("total", 0) > 0 and len(lg.get("linhas", [])) <= 5 and ruim == 400,
             "logs por servico com filtro e paginacao; filtro proibido recusado",
             f"total={lg.get('total')} pagina={lg.get('pagina')} linhas={len(lg.get('linhas', []))}; filtro '$(id)' -> {ruim}")

    a = adm.get("/api/svc/ssh/config").json()
    v0 = a["valor"]
    novo = 4 if v0 != 4 else 5
    r = adm.s.put(BASE + "/api/svc/ssh/config", json={"servidor": SRV, "valor": novo}, timeout=150)
    j = r.json()
    fora = adm.s.put(BASE + "/api/svc/ssh/config", json={"servidor": SRV, "valor": 11}, timeout=30)
    lido = adm.get("/api/svc/ssh/config").json()
    teste = adm.post("/api/svc/ssh/testar", {"servidor": SRV, "operacao": "hostname"}).json()
    vi = min(x["versao"] for x in lido["versoes"])
    rs = adm.post("/api/svc/ssh/config/restaurar", {"servidor": SRV, "versao": vi}, timeout=150).json()
    final = adm.get("/api/svc/ssh/config").json()["valor"]
    ev.check("V5", j.get("estado") == "concluida" and (j.get("teste_ssh") or {}).get("ok") and fora.status_code == 422
             and lido["valor"] == novo and teste.get("ok") and rs.get("estado") == "concluida" and final == v0,
             f"MaxAuthTries {v0} -> {novo} validado, nova conexao por chave OK, 11 recusado, restaurado para {v0}",
             f"aplicar={j.get('estado')} ssh_teste={(j.get('teste_ssh') or {}).get('ok')} fora_da_faixa={fora.status_code} "
             f"lido={lido['valor']} hostname_por_chave={teste.get('saida', '')[:40]!r} restaurar={rs.get('estado')} final={final}")

    cfg_troca(ev, "V6a", adm, "postfix", 20_971_520)
    cfg_troca(ev, "V6b", adm, "dovecot", 12)
    cfg_troca(ev, "V6c", adm, "vsftpd", 50)

    if input("Testar parar e iniciar o SSH pelo painel (o painel nao depende do SSH)? [s/N] ").strip().lower() == "s":
        r = adm.post("/api/svc/ssh/acao", {"servidor": SRV, "acao": "stop"}, timeout=120).json()
        time.sleep(1)
        parado, armado = not porta(22), timer_ativo()
        r2 = adm.post("/api/svc/ssh/acao", {"servidor": SRV, "acao": "start"}, timeout=120).json()
        time.sleep(1)
        volta, desarmado = porta(22), not timer_ativo()
        ev.check("V7", r.get("estado") == "concluida" and parado and armado and r2.get("estado") == "concluida" and volta and desarmado,
                 "parar SSH arma a recuperacao; iniciar pelo painel reabre a porta 22 e desarma",
                 f"parar={r.get('estado')} porta22_fechada={parado} timer_armado={armado}; iniciar={r2.get('estado')} porta22={volta} desarmado={desarmado}")
    else:
        ev.pulado("V7", "parar/iniciar SSH", "nao solicitado nesta execucao")
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
