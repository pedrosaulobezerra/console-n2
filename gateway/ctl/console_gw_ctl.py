#!/usr/bin/env python3
"""Controlador do Gateway de APIs (console-n2): autenticacao e cota GLOBAL entre as replicas.

As duas replicas (nginx gw-a e gw-b) consultam este processo a cada requisicao (auth_request).
Ele guarda, num lugar so, o balde de fichas (taxa + rajada) e o volume diario de cada cliente,
entao o limite vale para a SOMA das replicas.

  GET /v1/decidir   (so as replicas; cabecalhos X-Api-Key, X-Gw-Replica)
      204 + X-Gw-Cliente, X-Gw-Plano, X-Gw-Restante-Dia     aceita
      401 + X-Gw-Motivo: sem_chave | chave_invalida          recusada
      403 + X-Gw-Motivo: taxa | cota_diaria                   (a replica converte em 429)
  GET /estado       contadores para o console (sem chave, sem hash)

Le /etc/console-gw/consumidores.json (so hashes SHA-256 das chaves) no inicio e a cada SIGHUP.
Grava o volume diario a cada 5 s em $STATE_DIRECTORY/contadores.json (sobrevive a reinicio).
So biblioteca padrao; escuta so em 127.0.0.1; roda como 'gwctl'.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sys
import threading
import time
from collections import deque
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONSUMIDORES = os.environ.get("GW_CONSUMIDORES", "/etc/console-gw/consumidores.json")
ESTADO_DIR = os.environ.get("STATE_DIRECTORY", "/var/lib/console-gw-ctl")
PORTA = int(os.environ.get("GW_CTL_PORTA", "9200"))
PERSISTIR_S = 5.0
CHAVE_MAX = 100


class Balde:
    """Balde de fichas: enche 'taxa' fichas por segundo ate 'capacidade'."""
    __slots__ = ("taxa", "cap", "fichas", "t")

    def __init__(self, taxa: float, cap: float, agora: float):
        self.taxa, self.cap, self.fichas, self.t = float(taxa), float(cap), float(cap), agora

    def tirar(self, agora: float) -> bool:
        self.fichas = min(self.cap, self.fichas + (agora - self.t) * self.taxa)
        self.t = agora
        if self.fichas >= 1.0:
            self.fichas -= 1.0
            return True
        return False


class Controlador:
    def __init__(self, relogio=time.monotonic, hoje=date.today):
        self.relogio, self.hoje = relogio, hoje
        self.trava = threading.Lock()
        self.versao = "nenhuma"
        self.planos: dict = {}
        self.por_hash: dict = {}          # sha256 -> {"nome", "plano"}
        self.baldes: dict = {}            # nome -> Balde
        self.dia = self.hoje().isoformat()
        self.uso_dia: dict = {}           # nome -> aceitas hoje
        self.cont: dict = {}              # nome -> {aceitas, taxa, cota_diaria}
        self.por_replica: dict = {}       # replica -> {aceitas, recusadas, invalidas}
        self.invalidas = 0
        self.recentes: dict = {}          # nome -> deque de instantes aceitos (ultimos 10 s)
        self.iniciado = datetime.now().astimezone().isoformat(timespec="seconds")
        self.carregado_em = None
        self.sujo = False

    # ---- configuracao -------------------------------------------------------
    def carregar(self, dados: dict):
        planos = dados.get("planos", {})
        por_hash = {}
        for h, c in dados.get("consumidores", {}).items():
            if len(h) == 64 and all(x in "0123456789abcdef" for x in h) and c.get("plano") in planos:
                por_hash[h] = {"nome": c["nome"], "plano": c["plano"]}
        with self.trava:
            self.planos, self.por_hash = planos, por_hash
            self.versao = str(dados.get("versao", "?"))
            nomes = {c["nome"] for c in por_hash.values()}
            # balde novo so para quem mudou de plano ou e novo (nao "reabastece" de graca no reload)
            novos = {}
            agora = self.relogio()
            for c in por_hash.values():
                p = planos[c["plano"]]
                b = self.baldes.get(c["nome"])
                if b is None or b.taxa != float(p["taxa"]) or b.cap != float(max(p["rajada"], 1)):
                    b = Balde(p["taxa"], max(p["rajada"], 1), agora)
                novos[c["nome"]] = b
            self.baldes = novos
            self.recentes = {n: self.recentes.get(n, deque()) for n in nomes}
            self.carregado_em = datetime.now().astimezone().isoformat(timespec="seconds")

    def carregar_arquivo(self, caminho=CONSUMIDORES):
        with open(caminho, encoding="utf-8") as f:
            self.carregar(json.load(f))

    def restaurar_uso(self, dados: dict):
        with self.trava:
            if dados.get("dia") == self.dia:
                self.uso_dia = {k: int(v) for k, v in dados.get("uso", {}).items()}

    def instantaneo_uso(self) -> dict:
        with self.trava:
            self.sujo = False
            return {"dia": self.dia, "uso": dict(self.uso_dia)}

    # ---- decisao ------------------------------------------------------------
    def decidir(self, chave: str | None, replica: str = "?"):
        """Devolve (status, motivo, cliente, plano, restante_dia)."""
        rep = replica if replica in ("a", "b") else "?"
        if not chave or len(chave) > CHAVE_MAX:
            with self.trava:
                self._rep(rep, "invalidas")
                self.invalidas += 1
            return 401, "sem_chave" if not chave else "chave_invalida", "", "", None
        h = hashlib.sha256(chave.encode("utf-8", "replace")).hexdigest()
        with self.trava:
            c = self.por_hash.get(h)
            if c is None:
                self._rep(rep, "invalidas")
                self.invalidas += 1
                return 401, "chave_invalida", "", "", None
            nome, plano = c["nome"], c["plano"]
            p = self.planos[plano]
            hoje = self.hoje().isoformat()
            if hoje != self.dia:
                self.dia, self.uso_dia, self.sujo = hoje, {}, True
            cont = self.cont.setdefault(nome, {"aceitas": 0, "taxa": 0, "cota_diaria": 0})
            limite_dia = p.get("dia")
            usado = self.uso_dia.get(nome, 0)
            if limite_dia and usado >= limite_dia:
                cont["cota_diaria"] += 1
                self._rep(rep, "recusadas")
                return 403, "cota_diaria", nome, plano, 0
            agora = self.relogio()
            if not self.baldes[nome].tirar(agora):
                cont["taxa"] += 1
                self._rep(rep, "recusadas")
                return 403, "taxa", nome, plano, (limite_dia - usado) if limite_dia else None
            usado += 1
            self.uso_dia[nome] = usado
            self.sujo = True
            cont["aceitas"] += 1
            self._rep(rep, "aceitas")
            r = self.recentes.setdefault(nome, deque())
            r.append(agora)
            while r and agora - r[0] > 10:
                r.popleft()
            return 204, "", nome, plano, (limite_dia - usado) if limite_dia else None

    def _rep(self, rep, campo):
        d = self.por_replica.setdefault(rep, {"aceitas": 0, "recusadas": 0, "invalidas": 0})
        d[campo] += 1

    # ---- estado para o console ---------------------------------------------
    def estado(self) -> dict:
        with self.trava:
            agora = self.relogio()
            clientes = {}
            for c in self.por_hash.values():
                n, p = c["nome"], self.planos[c["plano"]]
                r = self.recentes.get(n, ())
                ult10 = sum(1 for t in r if agora - t <= 10)
                clientes[n] = {
                    "plano": c["plano"], "taxa_limite": p["taxa"], "rajada": p["rajada"],
                    "dia_limite": p.get("dia"), "dia_usado": self.uso_dia.get(n, 0),
                    "aceitas_por_s_10s": round(ult10 / 10, 2),
                    **self.cont.get(n, {"aceitas": 0, "taxa": 0, "cota_diaria": 0}),
                }
            return {
                "componente": "console-gw-ctl", "versao": self.versao, "iniciado_em": self.iniciado,
                "carregado_em": self.carregado_em, "dia": self.dia, "clientes": clientes,
                "por_replica": self.por_replica, "invalidas": self.invalidas,
                "coletado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
            }


CTL = Controlador()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "console-gw-ctl"
    disable_nagle_algorithm = True   # resposta em conexao keep-alive sem esperar ACK atrasado (ver API)
    sys_version = ""

    def log_message(self, *args):
        pass

    def _vazio(self, status, cab=None):
        self.send_response(status)
        for k, v in (cab or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/v1/decidir"):
            st, motivo, cli, plano, resto = CTL.decidir(self.headers.get("X-Api-Key"),
                                                        self.headers.get("X-Gw-Replica", "?"))
            cab = {}
            if motivo:
                cab["X-Gw-Motivo"] = motivo
            if cli:
                cab["X-Gw-Cliente"], cab["X-Gw-Plano"] = cli, plano
            if resto is not None:
                cab["X-Gw-Restante-Dia"] = str(resto)
            return self._vazio(st, cab)
        if self.path == "/estado":
            dados = json.dumps(CTL.estado(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)
            return
        self._vazio(404)


class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256


def caminho_contadores():
    return os.path.join(ESTADO_DIR.split(":")[0], "contadores.json")


def persistir():
    if not CTL.sujo:
        return
    dados = CTL.instantaneo_uso()
    destino = caminho_contadores()
    tmp = destino + ".novo"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f)
    os.replace(tmp, destino)


def laco_persistencia():
    while True:
        time.sleep(PERSISTIR_S)
        try:
            persistir()
        except OSError as e:
            print(f"aviso: nao gravou contadores: {e}", file=sys.stderr, flush=True)


def main():
    CTL.carregar_arquivo()
    try:
        with open(caminho_contadores(), encoding="utf-8") as f:
            CTL.restaurar_uso(json.load(f))
    except (OSError, ValueError):
        pass

    def recarregar(*_):
        try:
            CTL.carregar_arquivo()
            print(f"recarregado: versao {CTL.versao}, {len(CTL.por_hash)} clientes", flush=True)
        except (OSError, ValueError) as e:
            print(f"ERRO ao recarregar (mantida a versao {CTL.versao}): {e}", file=sys.stderr, flush=True)

    def encerrar(*_):
        try:
            CTL.sujo = True
            persistir()
        finally:
            os._exit(0)

    signal.signal(signal.SIGHUP, recarregar)
    signal.signal(signal.SIGTERM, encerrar)
    threading.Thread(target=laco_persistencia, daemon=True, name="persistencia").start()
    srv = Servidor(("127.0.0.1", PORTA), Handler)
    print(f"console-gw-ctl: versao {CTL.versao}, {len(CTL.por_hash)} clientes, 127.0.0.1:{PORTA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
