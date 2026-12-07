"""Funcoes comuns dos roteiros T-VDI (rodam no Debian, falando com o console por HTTP).

As senhas dos usuarios do console sao pedidas no terminal (getpass) e nunca gravadas.
A senha da instancia nunca e impressa nem gravada na evidencia (so o tamanho).
"""
from __future__ import annotations

import getpass
import json
import os
import re
import socket
import subprocess
import sys
import time
from datetime import datetime
from html.parser import HTMLParser

import requests

BASE = os.environ.get("CONSOLE_URL", "http://127.0.0.1:5000")


class _Form(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs, self.action, self._in = [], None, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and self.action is None:
            self.action, self._in = a.get("action") or "", True
        elif tag == "input" and self._in:
            self.inputs.append(a)

    def handle_endtag(self, tag):
        if tag == "form":
            self._in = False


class Evidencia:
    def __init__(self, codigo: str, titulo: str):
        self.codigo, self.linhas, self.ok, self.falhas = codigo, [], 0, 0
        self.t0 = time.monotonic()
        try:
            commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                    cwd="/opt/console-n2").stdout.strip()
        except OSError:
            commit = "?"
        self.log(f"{codigo} - {titulo}")
        self.log(f"Data/hora : {datetime.now().astimezone().isoformat(timespec='seconds')}")
        self.log(f"Commit    : {commit or '?'}   Console: {BASE}   Host: {socket.gethostname()}")
        self.log("")

    def log(self, s=""):
        print(s, flush=True)
        self.linhas.append(s)

    def check(self, cod, cond, desc, detalhe=""):
        tag = "OK" if cond else "FALHA"
        self.ok += bool(cond)
        self.falhas += (not cond)
        self.log(f"[{tag}] {cod} - {desc}" + (f"  {detalhe}" if detalhe else ""))
        return cond

    def salvar(self):
        self.log("")
        self.log(f"RESULTADO : {self.ok} de {self.ok + self.falhas} verificacoes OK")
        os.makedirs("/opt/console-n2/evidencias", exist_ok=True)
        nome = f"/opt/console-n2/evidencias/{self.codigo}-{datetime.now():%Y%m%d-%H%M%S}.txt"
        with open(nome, "w", encoding="utf-8") as f:
            f.write("\n".join(self.linhas) + "\n")
        print(f"Evidencia : {nome}")
        return nome


class Console:
    def __init__(self, rotulo: str, usuario: str | None = None, senha: str | None = None):
        self.rotulo = rotulo
        self.s = requests.Session()
        self.s.trust_env = False  # nao usar proxy do ambiente para o console local
        usuario = usuario or input(f"Usuario {rotulo} do console: ").strip()
        senha = senha if senha is not None else getpass.getpass(f"Senha de {usuario} (nao aparece): ")
        r = self.s.get(BASE + "/login", timeout=10)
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
        if not any(v == senha for v in dados.values()):
            sys.exit("Nao achei o formulario de login em /login")
        self.s.post(BASE + (f.action or "/login") if (f.action or "/login").startswith("/") else BASE + "/login",
                    data=dados, timeout=10, allow_redirects=True)
        t = self.get("/api/sessao")  # seguranca: token CSRF para POST/PUT/DELETE
        if t.status_code == 200:
            self.s.headers["X-CSRF-Token"] = t.json()["csrf"]
        r = self.get("/api/lab/instances")
        if r.status_code != 200:
            sys.exit(f"Login de {usuario} falhou (GET /api/lab/instances = {r.status_code})")
        self.usuario, self.papel = usuario, r.json().get("papel")

    def get(self, p, **kw):
        return self.s.get(BASE + p, timeout=kw.pop("timeout", 20), **kw)

    def post(self, p, corpo=None, idem=None, **kw):
        h = {"Idempotency-Key": idem} if idem else {}
        return self.s.post(BASE + p, json=corpo, headers=h, timeout=kw.pop("timeout", 20), **kw)

    def put(self, p, corpo):
        return self.s.put(BASE + p, json=corpo, timeout=20)

    def delete(self, p, idem=None):
        h = {"Idempotency-Key": idem} if idem else {}
        return self.s.delete(BASE + p, headers=h, timeout=20)


def tcp_aberta(ip, porta=3389, timeout=3.0) -> bool:
    try:
        with socket.create_connection((ip, porta), timeout=timeout):
            return True
    except OSError:
        return False


def concessao_do_mac(mac: str):
    """Leitura independente das concessoes do Kea (o pedro tem sudo)."""
    r = subprocess.run(["sudo", "/usr/local/sbin/console-dhcp-read", "leases"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        itens = json.loads(r.stdout).get("itens", [])
    except ValueError:
        return None
    mac = (mac or "").lower()
    achados = [i for i in itens if str(i.get("mac", "")).lower() == mac]
    return achados[-1] if achados else None


def acompanhar(c: Console, iid: int, ev: Evidencia, limite_s=600, alvo=("disponivel", "falha"), passo=3):
    """Registra cada mudanca de estado/etapa com o tempo desde o inicio. Devolve (ultimo, marcos)."""
    t0, ultimo, marcos = time.monotonic(), None, {}
    while time.monotonic() - t0 < limite_s:
        r = c.get(f"/api/lab/instances/{iid}")
        if r.status_code == 200:
            j = r.json()
            chave = (j["estado"], j.get("etapa"))
            if chave != ultimo:
                dt = time.monotonic() - t0
                marcos.setdefault(j["estado"] + (":" + j["etapa"] if j.get("etapa") else ""), round(dt, 1))
                ev.log(f"   t={dt:6.1f}s  {j['estado']:<12} {j.get('etapa') or '':<16} {j.get('erro') or ''}")
                ultimo = chave
            if j["estado"] in alvo:
                return j, marcos
        time.sleep(passo)
    return c.get(f"/api/lab/instances/{iid}").json(), marcos


RESERVA_AGENTE_MB = int(os.environ.get("RESERVA_MB", "512"))  # ram_reserve_mb do lab-agent.config.json


def ram_suficiente(c: Console, perfil: str, ev: Evidencia) -> bool:
    """Confere, antes de pedir a VM, se o host tem RAM livre para o agente aceitar ligar."""
    cat = c.get("/api/lab/catalog").json()
    mem = next((p["memoria_mb"] for p in cat["perfis"] if p["nome"] == perfil), 2048)
    k = c.get("/api/lab/capacity").json().get("consumido")
    if not k:
        ev.log("   AVISO: o agente nao informou a RAM do host; seguindo assim mesmo.")
        return True
    precisa = mem + RESERVA_AGENTE_MB
    livre = k["ram_livre_mb"]
    ok = livre >= precisa + 100
    ev.check("H0", ok, "RAM livre no host suficiente para ligar o perfil",
             f"livre={livre} MB, precisa {mem} (perfil {perfil}) + {RESERVA_AGENTE_MB} (reserva do agente) + 100 de folga")
    if not ok:
        ev.log("   O que fazer: feche programas no Windows (navegador com muitas abas, IDEs), confira que so")
        ev.log("   o Debian e o Ubuntu (2 GB) estao ligados, ou baixe ram_reserve_mb no lab-agent.config.json")
        ev.log("   (reinicie o run.ps1 e rode com RESERVA_MB=<novo valor>). Depois rode o roteiro de novo.")
    return ok
