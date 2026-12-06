#!/usr/bin/env python3
"""API de servicos da rede (console-n2), atras do Gateway de APIs.

Somente leitura, so biblioteca padrao, escuta so em 127.0.0.1. Roda como 'gwapi'.
Rotas:
  GET /v1/eco?atraso_ms=N      resposta fixa com atraso controlado (0..200 ms): alvo do experimento de carga
  GET /v1/servicos             estado (systemctl is-active) dos servicos da lista, cache de 5 s
  GET /v1/inventario/dns       instantaneo gravado pelo console em /var/lib/console-gw/inventario.json
  GET /v1/inventario/dhcp      idem
Cada resposta leva X-Instancia: <porta> (prova do balanceamento).

Uso: python3 -I console_gw_api.py --porta 9101
"""
import argparse
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PORTAS_PERMITIDAS = range(9101, 9110)
INVENTARIO = os.environ.get("GW_INVENTARIO", "/var/lib/console-gw/inventario.json")
SERVICOS = ["named", "kea-dhcp4-server", "postfix", "dovecot", "vsftpd", "ssh", "apache2", "console-n2"]
ATRASO_MAX_MS = 200

_cache_serv = {"t": 0.0, "dados": None}
_trava_serv = threading.Lock()


def estado_servicos():
    with _trava_serv:
        if _cache_serv["dados"] is not None and time.monotonic() - _cache_serv["t"] < 5:
            return _cache_serv["dados"]
        estados = {}
        for s in SERVICOS:
            try:
                r = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True, timeout=3)
                estados[s] = r.stdout.strip() or "desconhecido"
            except (OSError, subprocess.TimeoutExpired):
                estados[s] = "desconhecido"
        dados = {"servicos": estados, "coletado_em": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        _cache_serv.update(t=time.monotonic(), dados=dados)
        return dados


def ler_inventario():
    try:
        with open(INVENTARIO, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # keep-alive com o nginx
    # cabecalho e corpo saem em 2 escritas; com o algoritmo de Nagle ligado, a 2a espera o ACK atrasado
    # do nginx (~40 ms) na conexao keep-alive. Achado no experimento de carga (commit 4).
    disable_nagle_algorithm = True
    server_version = "console-gw-api"
    sys_version = ""

    def log_message(self, *args):    # o log e do gateway (JSON); aqui nao gasta CPU
        pass

    def _json(self, status, corpo):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("X-Instancia", str(self.server.server_address[1]))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(dados)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/v1/eco":
            try:
                atraso = int(parse_qs(url.query).get("atraso_ms", ["0"])[0])
            except ValueError:
                return self._json(400, {"erro": "entrada_invalida", "mensagem": "atraso_ms deve ser inteiro"})
            if not 0 <= atraso <= ATRASO_MAX_MS:
                return self._json(400, {"erro": "entrada_invalida", "mensagem": f"atraso_ms entre 0 e {ATRASO_MAX_MS}"})
            if atraso:
                time.sleep(atraso / 1000)
            return self._json(200, {
                "eco": "ok",
                "instancia": self.server.server_address[1],
                "atraso_ms": atraso,
                "request_id": self.headers.get("X-Request-Id", ""),
                "consumidor": self.headers.get("X-Consumidor", ""),
                "cabecalhos_recebidos": sorted(k.lower() for k in self.headers.keys()),
            })
        if url.path == "/v1/servicos":
            return self._json(200, estado_servicos())
        if url.path in ("/v1/inventario/dns", "/v1/inventario/dhcp"):
            inv = ler_inventario()
            if inv is None:
                return self._json(503, {"erro": "inventario_indisponivel",
                                        "mensagem": "o console ainda nao gravou o instantaneo"})
            parte = url.path.rsplit("/", 1)[1]
            return self._json(200, {parte: inv.get(parte, []), "gerado_em": inv.get("gerado_em")})
        return self._json(404, {"erro": "rota_inexistente"})

    def _metodo_nao_permitido(self):
        self._json(405, {"erro": "metodo_nao_permitido"})

    do_POST = do_PUT = do_DELETE = do_PATCH = _metodo_nao_permitido


class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--porta", type=int, required=True)
    a = ap.parse_args()
    if a.porta not in PORTAS_PERMITIDAS:
        raise SystemExit(f"porta fora da lista permitida ({PORTAS_PERMITIDAS.start}-{PORTAS_PERMITIDAS.stop - 1})")
    srv = Servidor(("127.0.0.1", a.porta), Handler)
    print(f"console-gw-api escutando em 127.0.0.1:{a.porta}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
