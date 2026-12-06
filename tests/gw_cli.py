"""Funcoes comuns dos roteiros T-GW (so biblioteca padrao: rodam no Debian e no Ubuntu cliente)."""
from __future__ import annotations

import hashlib
import http.client
import json
import math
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
        self.padrao: dict = {}       # cabecalhos enviados em toda requisicao (ex.: X-Api-Key do teste)

    def req(self, replica: str, metodo: str, caminho: str, headers: dict | None = None) -> Resposta:
        c = http.client.HTTPSConnection(self.host, REPLICAS[replica], context=self.ctx, timeout=self.timeout)
        t0 = time.perf_counter()
        try:
            c.request(metodo, caminho, headers={**self.padrao, **(headers or {})})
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


# ---------------------------------------------------------------- commit 2: chaves e carga
import queue  # noqa: E402
import threading  # noqa: E402


def chaves(*args) -> subprocess.CompletedProcess:
    """Ferramenta provisoria de gestao (commit 2). A saida com a chave nunca vai para a evidencia."""
    return sudo("/usr/local/sbin/console-gw-chaves", *args, timeout=60)


def criar_cliente(nome: str, plano: str) -> dict:
    r = chaves("criar", nome, plano, "--json")
    if r.returncode != 0:
        raise RuntimeError(f"criar {nome}: {r.stderr.strip()[-300:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def revogar_cliente(nome: str):
    return chaves("revogar", nome)


def politica(p: str):
    r = chaves("politica", p)
    if r.returncode != 0:
        raise RuntimeError(f"politica {p}: {r.stderr.strip()[-300:]}")


def estado_ctl() -> dict:
    r = chaves("estado")
    return json.loads(r.stdout) if r.returncode == 0 else {}


def ctl_pid() -> str:
    r = sudo("systemctl", "show", "-p", "MainPID", "console-gw-ctl")
    return r.stdout.strip().split("=", 1)[-1]


def p_ms(valores, p):
    if not valores:
        return float("nan")
    v = sorted(valores)
    k = max(0, min(len(v) - 1, math.ceil(p / 100 * len(v)) - 1))   # posto mais proximo
    return v[k]


class Amostra:
    __slots__ = ("t", "replica", "status", "ms", "modo", "motivo", "reenvio", "instancia")

    def __init__(self, t, replica, status, ms, modo="", motivo="", reenvio=False, instancia=""):
        self.t, self.replica, self.status, self.ms, self.modo, self.motivo = t, replica, status, ms, modo, motivo
        self.reenvio, self.instancia = reenvio, instancia


def carga(gw: Gateway, alvos, duracao: float, headers=None, caminho="/v1/eco", trabalhadores=4, direto=None):
    """Carga de taxa constante (modelo aberto). alvos = [(replica, req_por_s), ...].
    A latencia conta a partir do instante AGENDADO (inclui fila), para nao esconder atraso.
    direto = (host, porta): HTTP simples direto na API, sem gateway (perfil P0 do experimento)."""
    t0 = time.perf_counter() + 0.3
    res, trava = [], threading.Lock()

    def trabalhador(replica, fila):
        conn, usos = None, 0
        while True:
            ts = fila.get()
            if ts is None:
                return
            espera = ts - time.perf_counter()
            if espera > 0:
                time.sleep(espera)
            reenvio = False
            while True:
                try:
                    if conn is None and direto:
                        conn, usos = http.client.HTTPConnection(*direto, timeout=gw.timeout), 0
                    elif conn is None:
                        conn, usos = http.client.HTTPSConnection(gw.host, REPLICAS[replica], context=gw.ctx,
                                                                 timeout=gw.timeout), 0
                    conn.request("GET", caminho, headers=headers or {})
                    r = conn.getresponse()
                    corpo = r.read()
                    usos += 1
                    motivo = ""
                    if r.status == 429:
                        try:
                            motivo = json.loads(corpo).get("motivo", "")
                        except ValueError:
                            pass
                    a = Amostra(ts - t0, replica, r.status, (time.perf_counter() - ts) * 1000,
                                r.getheader("X-Gw-Modo", ""), motivo, reenvio, r.getheader("X-Instancia", ""))
                    break
                except (OSError, http.client.HTTPException):
                    reaproveitada = conn is not None and usos > 0
                    if conn is not None:
                        conn.close()
                    conn = None
                    # GET e idempotente: se a conexao keep-alive reaproveitada foi fechada pelo servidor
                    # (ex.: reload do nginx encerrando a conexao ociosa), reenvia UMA vez em conexao nova,
                    # como fazem navegadores e bibliotecas HTTP (RFC 9110, 9.2.2). O reenvio fica marcado.
                    if reaproveitada and not reenvio:
                        reenvio = True
                        continue
                    a = Amostra(ts - t0, replica, 0, (time.perf_counter() - ts) * 1000, reenvio=reenvio)
                    break
            with trava:
                res.append(a)

    threads = []
    for replica, rps in alvos:
        fila = queue.Queue()
        n = int(rps * duracao)
        for i in range(n):
            fila.put(t0 + i / rps)
        for _ in range(trabalhadores):
            fila.put(None)
        for _ in range(trabalhadores):
            th = threading.Thread(target=trabalhador, args=(replica, fila), daemon=True)
            th.start()
            threads.append(th)
    for th in threads:
        th.join()
    return sorted(res, key=lambda a: a.t)


def resumo(amostras, desde: float, ate: float):
    """Resumo da janela [desde, ate) em segundos desde o inicio da carga."""
    sel = [a for a in amostras if desde <= a.t < ate]
    dur = max(1e-9, ate - desde)
    por = {}
    for a in sel:
        por[a.status] = por.get(a.status, 0) + 1
    ok = [a.ms for a in sel if a.status == 200]
    return {
        "n": len(sel), "status": dict(sorted(por.items())), "aceitas_por_s": round(por.get(200, 0) / dur, 2),
        "p50": round(p_ms(ok, 50), 1), "p95": round(p_ms(ok, 95), 1), "p99": round(p_ms(ok, 99), 1),
        "erros_5xx": sum(v for k, v in por.items() if k >= 500 or k == 0),
        "modos": sorted({a.modo for a in sel if a.modo}),
        "reenvios": sum(1 for a in sel if a.reenvio),
    }
