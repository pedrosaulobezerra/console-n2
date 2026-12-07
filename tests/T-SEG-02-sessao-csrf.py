#!/usr/bin/env python3
"""T-SEG-02 - sessao, expiracao e CSRF do painel (etapa geral; app/seguranca.py).

Prova, no console real:
  S1  login sem o token do formulario e recusado (400) e nao abre sessao;
  S2  login com token abre sessao; o token CSRF e trocado no login; o cookie tem validade (Expires);
      /api/sessao mostra os limites de inatividade e absoluto;
  S3  escrita (POST /api/dns/records) sem token ou com token errado -> 403, sem chegar a rota;
  S4  escrita com token certo mas Origin de outro site -> 403;
  S5  escrita com token e origem certos passa pela barreira (corpo vazio -> 422 da validacao, nada muda);
  S6  pelo HTTPS do nginx (https://192.168.56.10) a origem do proprio painel e aceita e a de outro site, recusada;
  S7  as recusas ficam na auditoria com o motivo, sem o valor do token;
  S8  logout so por POST com token (GET -> 405); depois do logout, um cookie copiado antes deixa de valer (401)
      e a tentativa fica na auditoria como sessao revogada;
  S9  expiracao por inatividade/absoluta e polling que nao renova a sessao: pytest com relogio controlado.

Uso (Debian): cd /opt/console-n2 && ./venv/bin/python tests/T-SEG-02-sessao-csrf.py
(pede usuario/senha de um Admin; a senha nao e gravada)
"""
import getpass
import os
import re
import subprocess
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import CA_PADRAO, REPO, Evidencia  # noqa: E402

LOCAL = "http://127.0.0.1:5000"
HTTPS = "https://192.168.56.10"
TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def sessao(base):
    s = requests.Session()
    s.trust_env = False
    if base.startswith("https"):
        s.verify = CA_PADRAO
    return s


def form_token(s, base):
    m = TOKEN_RE.search(s.get(base + "/login", timeout=10).text)
    return m.group(1) if m else None


def entrar(base, usuario, senha):
    s = sessao(base)
    t = form_token(s, base)
    r = s.post(base + "/login", data={"username": usuario, "password": senha, "csrf_token": t or ""},
               timeout=10, allow_redirects=False)
    return s, t, r


def main():
    usuario = input("Usuario Admin do console: ").strip()
    senha = getpass.getpass(f"Senha de {usuario} (nao aparece): ")
    ev = Evidencia("T-SEG-02", "Sessao, expiracao e CSRF do painel", f"alvo: {LOCAL} e {HTTPS}")

    # S1
    s0 = sessao(LOCAL)
    form_token(s0, LOCAL)
    r = s0.post(LOCAL + "/login", data={"username": usuario, "password": senha}, timeout=10, allow_redirects=False)
    sem = s0.get(LOCAL + "/api/sessao", timeout=10).status_code
    ev.check("S1", r.status_code == 400 and sem == 401, "login sem token CSRF recusado e sem sessao",
             f"POST /login sem token -> {r.status_code}; /api/sessao depois -> {sem}")

    # S2
    s, t_form, r = entrar(LOCAL, usuario, senha)
    info = s.get(LOCAL + "/api/sessao", timeout=10)
    j = info.json() if info.status_code == 200 else {}
    tok = j.get("csrf", "")
    expira = "expires=" in r.headers.get("Set-Cookie", "").lower()
    ev.check("S2", r.status_code in (302, 303) and info.status_code == 200 and tok and tok != t_form and expira,
             "login com token abre sessao, troca o token e o cookie tem validade",
             f"login -> {r.status_code}; token trocado={'sim' if tok and tok != t_form else 'nao'}; Expires={'sim' if expira else 'nao'}; "
             f"inatividade={j.get('inatividade_min')} min; absoluta={j.get('absoluta_min')} min")

    alvo = LOCAL + "/api/dns/records"
    # S3
    a = s.post(alvo, json={}, timeout=10).status_code
    b = s.post(alvo, json={}, headers={"X-CSRF-Token": "token-errado"}, timeout=10).status_code
    ev.check("S3", a == 403 and b == 403, "escrita sem token ou com token errado -> 403",
             f"sem token -> {a}; token errado -> {b}")
    # S4
    c = s.post(alvo, json={}, headers={"X-CSRF-Token": tok, "Origin": "https://site-malicioso.example"}, timeout=10).status_code
    ev.check("S4", c == 403, "token certo com Origin de outro site -> 403", f"-> {c}")
    # S5
    d = s.post(alvo, json={}, headers={"X-CSRF-Token": tok}, timeout=10)
    ev.check("S5", d.status_code == 422, "token e origem certos passam pela barreira (validacao responde 422, nada muda)",
             f"-> {d.status_code} {d.text[:80]!r}")

    # S6
    try:
        sh, _, rh = entrar(HTTPS, usuario, senha)
        th = sh.get(HTTPS + "/api/sessao", timeout=10).json().get("csrf", "")
        ok_o = sh.post(HTTPS + "/api/dns/records", json={}, headers={"X-CSRF-Token": th, "Origin": HTTPS}, timeout=10).status_code
        mau_o = sh.post(HTTPS + "/api/dns/records", json={}, headers={"X-CSRF-Token": th, "Origin": "https://192.168.56.10:8443"}, timeout=10).status_code
        ev.check("S6", ok_o == 422 and mau_o == 403, "pelo HTTPS: origem do painel aceita, outra origem recusada",
                 f"Origin {HTTPS} -> {ok_o}; Origin https://192.168.56.10:8443 -> {mau_o}")
        sh.post(HTTPS + "/logout", data={"csrf_token": th}, timeout=10, allow_redirects=False)
    except (requests.RequestException, OSError) as e:
        ev.check("S6", False, "pelo HTTPS: origem do painel aceita, outra origem recusada", f"erro: {e}")

    # S7
    aud = s.get(LOCAL + "/api/audit", params={"resultado": "recusado", "por_pagina": 50}, timeout=10)
    itens = aud.json().get("itens", []) if aud.status_code == 200 else []
    motivos = {i["detalhe"].get("motivo") for i in itens}
    vazou = tok in aud.text
    ev.check("S7", {"csrf_invalido", "origem_invalida"} <= motivos and not vazou,
             "recusas na auditoria com motivo e correlacao, sem o valor do token",
             f"motivos vistos={sorted(m for m in motivos if m)}; token no texto da auditoria={'sim' if vazou else 'nao'}")

    # S8
    g = s.get(LOCAL + "/logout", timeout=10, allow_redirects=False).status_code
    sem_tok = s.post(LOCAL + "/logout", timeout=10, allow_redirects=False).status_code
    copia = s.cookies.get("session")
    lo = s.post(LOCAL + "/logout", data={"csrf_token": tok}, timeout=10, allow_redirects=False).status_code
    s2 = sessao(LOCAL)
    s2.cookies.set("session", copia, domain="127.0.0.1")
    reuso = s2.get(LOCAL + "/api/sessao", timeout=10).status_code
    sa, _, _ = entrar(LOCAL, usuario, senha)
    ta = sa.get(LOCAL + "/api/sessao", timeout=10).json().get("csrf", "")
    aud2 = sa.get(LOCAL + "/api/audit", params={"acao": "sessao_expirada", "por_pagina": 5}, timeout=10).json().get("itens", [])
    revog = any(i["detalhe"].get("motivo") == "sessao_revogada" for i in aud2)
    ev.check("S8", g == 405 and sem_tok == 403 and lo in (302, 303) and reuso == 401 and revog,
             "logout so por POST com token; cookie copiado antes do logout deixa de valer e fica auditado",
             f"GET /logout -> {g}; POST sem token -> {sem_tok}; POST com token -> {lo}; cookie copiado depois -> {reuso}; "
             f"auditoria sessao_revogada={'sim' if revog else 'nao'}")
    sa.post(LOCAL + "/logout", data={"csrf_token": ta}, timeout=10, allow_redirects=False)

    # S9
    p = subprocess.run([os.path.join(REPO, "venv/bin/python"), "-m", "pytest", "-q", "tests/test_seguranca.py"],
                       cwd=REPO, capture_output=True, text=True)
    ultima = (p.stdout.strip().splitlines() or ["?"])[-1]
    ev.check("S9", p.returncode == 0, "inatividade (30 min), absoluta (8 h), polling sem interacao e revogacao: pytest com relogio controlado",
             ultima)
    ev.log("Obs.: a expiracao real nao e esperada ao vivo (30 min); o pytest troca o relogio do modulo e prova as mesmas regras.")
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
