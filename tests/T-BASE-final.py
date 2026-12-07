#!/usr/bin/env python3
"""T-BASE-final - regressao das funcionalidades da base depois de todas as mudancas da N2.

  B1  Apache: site responde 200 em http://192.168.100.10/ e todos os servicos da base estao ativos e saudaveis;
  B2  named e kea-dhcp4-server ativos;
  B3  FTP: upload pelo console com hash conferido; o arquivo aparece na listagem;
  B4  FTP: download pelo console devolve os mesmos bytes; publicacao HTTP do Apache tem o mesmo SHA-256;
  B5  E-mail: envio SMTP pelo console e copia em Enviados (IMAP);
  B6  E-mail: em uma NOVA sessao, a mensagem aparece na Caixa de entrada e em Enviados;
  B7  SSH: teste por chave com identidade do host verificada (operacao fixa 'hostname');
  D1  DNS (T-DNS-01 refeito): registro criado pelo console resolve no servidor (dig @192.168.100.10);
  D2  DNS no cliente Ubuntu (resposta digitada pelo operador; Enter pula);
  D3  remocao pelo console: o nome volta a NXDOMAIN;
  L1  limite de login: depois de 5 falhas em 10 min, a proxima tentativa recebe 429 (pelo HTTPS, origem 192.168.100.10;
      nao bloqueia os testes locais nem o navegador do Windows);
  A1  auditoria tem os eventos deste teste (upload, envio, DNS, recusa 429), sem senha no detalhe.

Uso (Debian, usuario pedro): cd /opt/console-n2 && ./venv/bin/python tests/T-BASE-final.py
Pede: senha do Admin do console e a senha da caixa aluno@seusite.com (nao aparecem e nao sao gravadas).
Deixa no FTP um arquivo pequeno T-BASE-final-<data>.txt (prova da publicacao).
"""
import getpass
import hashlib
import os
import re
import subprocess
import sys
import time
from datetime import datetime

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import Evidencia  # noqa: E402
from lab_cli import BASE, Console  # noqa: E402

SITE = "http://192.168.100.10"
PAINEL_HTTPS = "https://192.168.100.10"
CA = "/etc/console-gw/publico/ca.crt"
CAIXA = "aluno@seusite.com"
TS = datetime.now().strftime("%Y%m%d-%H%M%S")


def ativo(u):
    return subprocess.run(["systemctl", "is-active", u], capture_output=True, text=True).stdout.strip() == "active"


def dig(nome):
    r = subprocess.run(["dig", "@192.168.100.10", nome, "A", "+short", "+time=2", "+tries=1"], capture_output=True, text=True)
    s = subprocess.run(["dig", "@192.168.100.10", nome, "A", "+time=2", "+tries=1"], capture_output=True, text=True)
    m = re.search(r"status: (\w+)", s.stdout)
    return r.stdout.strip(), (m.group(1) if m else "SEM_RESPOSTA")


def main():
    usuario = input("Usuario Admin do console [admin]: ").strip() or "admin"
    senha = getpass.getpass(f"Senha de {usuario} (nao aparece): ")
    senha_caixa = getpass.getpass(f"Senha da caixa {CAIXA} (Enter = usar a guardada no servidor; nao aparece): ")
    adm = Console("Admin", usuario, senha)
    ev = Evidencia("T-BASE-final", "Regressao da base (HTTP, FTP, e-mail, SSH, DNS, limite de login, auditoria)", f"Console: {BASE}")

    # B1/B2 servicos
    try:
        r = requests.get(SITE + "/", timeout=5)
        site = r.status_code
    except requests.RequestException as e:
        site = f"erro {type(e).__name__}"
    st = adm.get("/api/svc/status").json().get("servicos", [])
    ruins = [f"{s['servico']}={s['estado']}/{(s.get('saude') or {}).get('ok')}" for s in st
             if s["estado"] != "ativo" or not (s.get("saude") or {}).get("ok")]
    ev.check("B1", site == 200 and len(st) == 5 and not ruins, "site do Apache 200 e os 5 servicos da base ativos e saudaveis",
             f"site={site} servicos={len(st)} problemas={ruins or 'nenhum'}")
    ev.check("B2", ativo("named") and ativo("kea-dhcp4-server"), "named e kea-dhcp4-server ativos")

    # B3/B4 FTP
    nome = f"T-BASE-final-{TS}.txt"
    conteudo = f"T-BASE-final {TS} - publicacao pelo console via FTP\n".encode()
    h = hashlib.sha256(conteudo).hexdigest()
    r = adm.s.post(BASE + "/api/ftp/upload", files={"file": (nome, conteudo, "text/plain")}, timeout=60)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    lista = adm.get("/api/ftp/files").json().get("files", [])
    ev.check("B3", r.status_code == 200 and j.get("success") and j.get("integrity_verified") and any(f["name"] == nome for f in lista),
             "upload pelo console com integridade verificada e arquivo listado", f"http={r.status_code} hash={h[:12]}...")
    d = adm.get("/api/ftp/download", params={"name": nome})
    try:
        pub = requests.get(f"{SITE}/arquivos/{nome}", timeout=5).content
    except requests.RequestException:
        pub = b""
    ev.check("B4", d.status_code == 200 and hashlib.sha256(d.content).hexdigest() == h and hashlib.sha256(pub).hexdigest() == h,
             "download pelo console e publicacao HTTP com o mesmo SHA-256", f"download={d.status_code} http={len(pub)} bytes")

    # B5/B6 e-mail
    assunto = f"T-BASE-final {TS}"
    r = adm.post("/api/email/send", {"sender": CAIXA, "password": senha_caixa, "recipient": CAIXA,
                                     "subject": assunto, "body": "Regressao da base: SMTP + Enviados + leitura IMAP."}, timeout=30)
    j = r.json() if r.ok else {}
    ev.check("B5", j.get("smtp_sent") is True and j.get("imap_stored") is True, "envio SMTP e copia em Enviados",
             f"http={r.status_code} smtp={j.get('smtp_sent')} imap={j.get('imap_stored')}")
    del senha_caixa
    time.sleep(3)
    nova = Console("Admin", usuario, senha)  # nova sessao
    achou = {}
    for pasta in ("INBOX", "Sent"):
        for _ in range(5):
            m = nova.get("/api/mailbox/messages", params={"account": CAIXA, "folder": pasta, "limit": 20})
            achou[pasta] = m.status_code == 200 and any(x.get("subject") == assunto for x in m.json().get("messages", []))
            if achou[pasta]:
                break
            time.sleep(2)
    ev.check("B6", all(achou.values()), "nova sessao: mensagem na Caixa de entrada e em Enviados", str(achou))

    # B7 SSH
    r = adm.post("/api/svc/ssh/testar", {"servidor": "debian", "operacao": "hostname"}, timeout=30)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    ev.check("B7", r.status_code == 200 and j.get("ok") and "servidor-debian" in (j.get("saida") or ""),
             "SSH por chave com host verificado (StrictHostKeyChecking=yes)", f"http={r.status_code} saida={(j.get('saida') or '')[:40]!r}")

    # D1-D3 DNS (T-DNS-01 refeito)
    rot = f"tbase{TS[-6:]}"
    fqdn = f"{rot}.empresa.test"
    r = adm.post("/api/dns/records", {"nome": rot, "tipo": "A", "valor": "192.168.100.61", "ttl": 60}, idem=f"tbase-dns-{TS}", timeout=90)
    j = r.json()
    resp, status = dig(fqdn)
    ev.check("D1", r.status_code in (200, 201) and j.get("estado") == "concluida" and resp == "192.168.100.61",
             f"registro {fqdn} criado pelo console e resolvido no servidor", f"tarefa={j.get('tarefa')} dig={resp or status}")
    print(f"\n  >>> No Ubuntu, rode:  dig +short {fqdn}   (ou getent hosts {fqdn})")
    cliente = input("  Digite o IP que o Ubuntu respondeu (Enter para pular): ").strip()
    if cliente:
        ev.check("D2", cliente == "192.168.100.61", "cliente Ubuntu resolve o nome criado pelo console", f"Ubuntu respondeu {cliente}")
    else:
        ev.pulado("D2", "cliente Ubuntu resolve o nome criado pelo console", "operador pulou")
    reg = next((x for x in adm.get("/api/dns/records").json().get("itens", []) if x["nome"] == rot), None)
    rd = adm.delete(f"/api/dns/records/{reg['id']}", idem=f"tbase-dns-del-{TS}") if reg else None
    resp2, status2 = dig(fqdn)
    ev.check("D3", rd is not None and rd.status_code == 200 and status2 == "NXDOMAIN",
             "remocao pelo console: o nome volta a NXDOMAIN", f"http={rd.status_code if rd is not None else '-'} dig={status2}")

    # L1 limite de login (pelo HTTPS: origem 192.168.100.10)
    alvo = f"tbase-limite-{TS[-6:]}"
    codigos = []
    for _ in range(7):
        s = requests.Session()
        s.trust_env = False
        try:
            f = s.get(PAINEL_HTTPS + "/login", verify=CA, timeout=10)
            tok = re.search(r'name="csrf_token" value="([^"]+)"', f.text)
            p = s.post(PAINEL_HTTPS + "/login", data={"username": alvo, "password": "senha-errada-de-teste",
                                                     "csrf_token": tok.group(1) if tok else ""},
                       headers={"Origin": PAINEL_HTTPS}, verify=CA, timeout=10, allow_redirects=False)
            codigos.append(p.status_code)
        except (requests.RequestException, OSError) as e:
            codigos.append(type(e).__name__)
        if codigos[-1] == 429:
            break
    ev.check("L1", codigos and codigos[-1] == 429 and all(c == 200 for c in codigos[:-1]) and len(codigos) <= 6,
             "falhas de login seguidas: a tentativa seguinte ao limite recebe 429", f"respostas={codigos}")

    # A1 auditoria
    aud = adm.get("/api/audit", params={"por_pagina": 100}).json().get("itens", [])
    txt = " ".join(f"{e.get('acao')} {e.get('recurso')} {e.get('detalhe')}" for e in aud)
    tem = {"upload": "/api/ftp/upload" in txt, "email": "/api/email/send" in txt, "dns": f"dns:" in txt,
           "429": any(e.get("http") == 429 and e.get("usuario") == alvo for e in aud)}
    vazou = senha in txt or "senha-errada-de-teste" in txt
    ev.check("A1", all(tem.values()) and not vazou, "auditoria registrou upload, envio, DNS e a recusa 429, sem senhas",
             f"{tem} senha_no_detalhe={vazou}")

    ev.log("")
    ev.log(f"Observacao: o arquivo {nome} fica publicado em {SITE}/arquivos/ como prova; o registro DNS foi removido.")
    ev.salvar()


if __name__ == "__main__":
    main()
