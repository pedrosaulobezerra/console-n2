"""Funcoes comuns dos roteiros T-GW (so biblioteca padrao: rodam no Debian e no Ubuntu cliente)."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import ssl
import subprocess
import time
from datetime import datetime

REPO = "/opt/console-n2"
CA_PADRAO = "/etc/console-gw/publico/ca.crt"
REPLICAS = {"a": 8443, "b": 8444}


class Evidencia:
    def __init__(self, codigo: str, titulo: str, extra: str = ""):
        self.codigo, self.linhas, self.ok, self.falhas = codigo, [], 0, 0
        commit = "?"
        if os.path.isdir(os.path.join(REPO, ".git")):
            try:
                commit = subprocess.run(["git", "-C", REPO, "rev-parse", "--short", "HEAD"],
                                        capture_output=True, text=True).stdout.strip() or "?"
            except OSError:
                pass
        self.log(f"{codigo} - {titulo}")
        self.log(f"Data/hora : {datetime.now().astimezone().isoformat(timespec='seconds')}")
        self.log(f"Commit    : {commit}   Host: {socket.gethostname()}   {extra}")
        self.log("")

    def log(self, s=""):
        print(s, flush=True)
        self.linhas.append(s)

    def check(self, cod, cond, desc, detalhe=""):
        self.ok += bool(cond)
        self.falhas += (not cond)
        self.log(f"[{'OK' if cond else 'FALHA'}] {cod} - {desc}" + (f"  {detalhe}" if detalhe else ""))
        return cond

    def pulado(self, cod, desc, motivo):
        self.log(f"[PULADO] {cod} - {desc}  ({motivo})")

    def salvar(self):
        self.log("")
        self.log(f"RESULTADO : {self.ok} de {self.ok + self.falhas} verificacoes OK")
        pasta = os.path.join(REPO, "evidencias")
        if not (os.path.isdir(pasta) and os.access(pasta, os.W_OK)):
            pasta = os.getcwd()
        nome = os.path.join(pasta, f"{self.codigo}-{datetime.now():%Y%m%d-%H%M%S}.txt")
        with open(nome, "w", encoding="utf-8") as f:
            f.write("\n".join(self.linhas) + "\n")
        print(f"Evidencia : {nome}")
        return nome


class Resposta:
    def __init__(self, status, headers, corpo, ms):
        self.status, self.headers, self.corpo, self.ms = status, headers, corpo, ms

    def json(self):
        try:
            return json.loads(self.corpo)
        except ValueError:
            return {}

    def h(self, nome):
        return self.headers.get(nome.lower(), "")


class Gateway:
    """Cliente HTTPS que confere o certificado com a CA do gateway (nunca desliga a verificacao)."""

    def __init__(self, host: str, ca: str = CA_PADRAO, timeout: float = 5.0):
        self.host, self.timeout = host, timeout
        self.ctx = ssl.create_default_context(cafile=ca)
        self.ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self.ultima_tls = None

    def req(self, replica: str, metodo: str, caminho: str, headers: dict | None = None) -> Resposta:
        c = http.client.HTTPSConnection(self.host, REPLICAS[replica], context=self.ctx, timeout=self.timeout)
        t0 = time.perf_counter()
        try:
            c.request(metodo, caminho, headers=headers or {})
            r = c.getresponse()
            corpo = r.read().decode("utf-8", "replace")
            self.ultima_tls = c.sock.version() if c.sock else None
            return Resposta(r.status, {k.lower(): v for k, v in r.getheaders()}, corpo,
                            (time.perf_counter() - t0) * 1000)
        finally:
            c.close()

    def get(self, replica, caminho, headers=None):
        return self.req(replica, "GET", caminho, headers)


def tcp_aberta(host, porta, timeout=2.0) -> bool:
    try:
        with socket.create_connection((host, porta), timeout):
            return True
    except OSError:
        return False


def sudo(*args, timeout=30) -> subprocess.CompletedProcess:
    return subprocess.run(["sudo", "-n", *args], capture_output=True, text=True, timeout=timeout)


def sudo_disponivel() -> bool:
    try:
        return sudo("true").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def impressao_digital_pem(pem: str) -> str:
    der = ssl.PEM_cert_to_DER_cert(pem)
    d = hashlib.sha256(der).hexdigest().upper()
    return ":".join(d[i:i + 2] for i in range(0, len(d), 2))
