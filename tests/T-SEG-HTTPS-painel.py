#!/usr/bin/env python3
"""T-SEG (HTTPS) - painel do console atras do HTTPS do gateway (commit 4).

Prova:
  S1  o painel responde em https://192.168.56.10/ e https://192.168.100.10/ com certificado valido pela CA
      do projeto; TLS 1.2+ (TLS 1.1 recusado);
  S2  cabecalhos de seguranca: HSTS, X-Content-Type-Options, X-Frame-Options, Referrer-Policy;
  S3  login pelo HTTPS funciona e o cookie de sessao sai com Secure, HttpOnly e SameSite=Lax;
  S4  o Flask nao aparece mais na rede: a porta 5000 so responde em 127.0.0.1;
  S5  um X-Forwarded-For forjado pelo cliente nao chega a auditoria (o nginx sobrescreve com o IP real).

Uso (Debian): cd /opt/console-n2 && ./venv/bin/python tests/T-SEG-HTTPS-painel.py
(pede usuario/senha de um Admin; a senha nao e gravada)
"""
import getpass
import os
import re
import socket
import ssl
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roteiros"))
from gw_cli import CA_PADRAO, Evidencia, tcp_aberta  # noqa: E402
from lab_cli import _Form  # noqa: E402

IPS = ["192.168.56.10", "192.168.100.10"]
FORJADO = "203.0.113.77"      # TEST-NET-3 (RFC 5737): nunca e um IP real da rede


def tls_aceita(ip, versao):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(CA_PADRAO)
    ctx.minimum_version = ctx.maximum_version = versao
    try:
        with socket.create_connection((ip, 443), timeout=5) as s, ctx.wrap_socket(s, server_hostname=ip) as t:
            return t.version()
    except (ssl.SSLError, OSError):
        return None


def login(base, usuario, senha, extra=None):
    s = requests.Session()
    s.trust_env = False
    s.verify = CA_PADRAO
    if extra:
        s.headers.update(extra)
    r = s.get(base + "/login", timeout=10)
    f = _Form()
    f.feed(r.text)
    dados = {}
    for i in f.inputs:
        n, t = i.get("name"), (i.get("type") or "text").lower()
        if not n:
            continue
        if t == "password":
            dados[n] = senha
        elif t in ("text", "email") or re.search(r"user|login|nome", n, re.I):
            dados[n] = usuario
        elif t == "hidden":
            dados[n] = i.get("value", "")
    acao = f.action if (f.action or "").startswith("/") else "/login"
    r = s.post(base + acao, data=dados, timeout=10, allow_redirects=True)
    cookies = [h for resp in list(r.history) + [r] for h in resp.raw.headers.getlist("Set-Cookie")]
    return s, cookies


def main():
    ev = Evidencia("T-SEG-HTTPS", "painel do console atras do HTTPS do gateway")
    usuario = input("Usuario Admin do console: ").strip()
    senha = getpass.getpass(f"Senha de {usuario} (nao aparece): ")

    # S1
    res = {}
    for ip in IPS:
        try:
            r = requests.get(f"https://{ip}/login", verify=CA_PADRAO, timeout=10)
            res[ip] = r.status_code
        except requests.RequestException as e:
            res[ip] = type(e).__name__
    v12 = tls_aceita(IPS[0], ssl.TLSVersion.TLSv1_2)
    v11 = tls_aceita(IPS[0], ssl.TLSVersion.TLSv1_1)
    ev.check("S1", all(v == 200 for v in res.values()) and v12 and not v11,
             "painel em HTTPS nos 2 IPs com certificado valido pela CA; TLS 1.2 aceito e TLS 1.1 recusado",
             f"GET /login {res}; TLS1.2={v12} TLS1.1={v11 or 'recusado'}")

    # S2
    r = requests.get(f"https://{IPS[0]}/login", verify=CA_PADRAO, timeout=10)
    cab = {k: r.headers.get(k, "") for k in ("Strict-Transport-Security", "X-Content-Type-Options",
                                             "X-Frame-Options", "Referrer-Policy")}
    ev.check("S2", all(cab.values()) and "max-age=" in cab["Strict-Transport-Security"],
             "cabecalhos de seguranca presentes", str(cab))

    # S3 + S5 (o mesmo login leva um X-Forwarded-For forjado)
    base = f"https://{IPS[0]}"
    s, cookies = login(base, usuario, senha, extra={"X-Forwarded-For": FORJADO})
    ok_login = s.get(base + "/api/gw/status", timeout=10).status_code == 200
    sess = [c for c in cookies if c.lower().startswith("session=")] or cookies
    flags = [{"Secure": "; secure" in c.lower(), "HttpOnly": "; httponly" in c.lower(),
              "SameSite=Lax": "samesite=lax" in c.lower()} for c in sess]
    ev.check("S3", ok_login and flags and all(all(f.values()) for f in flags),
             "login pelo HTTPS funciona e o cookie de sessao tem Secure, HttpOnly e SameSite=Lax",
             f"login={'ok' if ok_login else 'falhou'}; cookies={[c.split('=', 1)[0] for c in sess]} flags={flags}")

    # S4
    rede = {ip: tcp_aberta(ip, 5000) for ip in IPS}
    local = tcp_aberta("127.0.0.1", 5000)
    ev.check("S4", not any(rede.values()) and local,
             "o Flask (porta 5000) so escuta em 127.0.0.1; da rede so se entra pelo HTTPS",
             f"5000 na rede={rede}; 5000 em 127.0.0.1={'aberta' if local else 'fechada'}")

    # S5
    aud = s.get(base + "/api/audit", timeout=20)
    txt = aud.text if aud.status_code == 200 else ""
    real = IPS[0] in txt
    ev.check("S5", aud.status_code == 200 and FORJADO not in txt,
             "X-Forwarded-For forjado pelo cliente nao aparece na auditoria (o nginx grava o IP real)",
             f"HTTP {aud.status_code}; IP forjado na auditoria={'sim' if FORJADO in txt else 'nao'}; "
             f"IP real {IPS[0]} na auditoria={'sim' if real else 'nao (a auditoria pode nao guardar IP do login)'}")
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
