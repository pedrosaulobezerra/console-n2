#!/usr/bin/env python3
"""Gera a configuracao das replicas do Gateway de APIs (nginx) a partir de parametros.

Commit 1: plano de dados (TLS, rotas fixas, balanceamento entre as 2 instancias da API, log JSON).
Os commits seguintes acrescentam o controlador (cota global) e o modo degradado; o console
passa a chamar render() com os dados do banco.

Uso (Debian, como root):  python3 -I gateway/render_nginx.py --saida /etc/console-gw
       teste local:        python3 -I gateway/render_nginx.py --saida /tmp/gw --ips 127.0.0.1
"""
import argparse
import ipaddress
import os
import re
import sys

REPLICAS = {"a": 8443, "b": 8444}          # nome -> porta HTTPS
IPS_PADRAO = ["192.168.100.10", "192.168.56.10"]
UPSTREAMS = ["127.0.0.1:9101", "127.0.0.1:9102"]
UPSTREAM_RE = re.compile(r"^127\.0\.0\.1:91(0[1-9])$")
TLS_DIR = "/etc/console-gw/tls"
PUB_DIR = "/etc/console-gw/publico"   # so a CA publica (legivel pelo worker www-data)
LOG_DIR = "/var/log/console-gw"
VERSAO = "c1-manual"

LOG_FORMAT = (
    "'{\"t\":\"$time_iso8601\",\"replica\":\"%(r)s\",\"rid\":\"$request_id\",\"ip\":\"$remote_addr\","
    "\"met\":\"$request_method\",\"uri\":\"$uri\",\"st\":$status,\"rt\":$request_time,"
    "\"urt\":\"$upstream_response_time\",\"ups\":\"$upstream_addr\",\"bytes\":$body_bytes_sent}'"
)

MODELO = """# Gerado por gateway/render_nginx.py (versao %(versao)s). NAO EDITE A MAO.
# Replica %(r)s do Gateway de APIs do console-n2.
user www-data;
worker_processes 1;
pid /run/console-gw-%(r)s.pid;
error_log %(logdir)s/%(r)s.error.log warn;

events {
    worker_connections 1024;
}

http {
    default_type application/json;
    server_tokens off;
    sendfile on;
    keepalive_timeout 30s;
    keepalive_requests 10000;
    client_max_body_size 16k;
    client_body_temp_path /var/lib/console-gw/tmp-%(r)s/body;
    proxy_temp_path /var/lib/console-gw/tmp-%(r)s/proxy;
    fastcgi_temp_path /var/lib/console-gw/tmp-%(r)s/fastcgi;
    uwsgi_temp_path /var/lib/console-gw/tmp-%(r)s/uwsgi;
    scgi_temp_path /var/lib/console-gw/tmp-%(r)s/scgi;

    log_format gwjson escape=json %(log_format)s;

    upstream svc {
%(upstreams)s        keepalive 16;
    }

    server {
%(listens)s
        ssl_certificate     %(tls)s/gw.crt;
        ssl_certificate_key %(tls)s/gw.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_session_cache shared:TLS%(r)s:1m;
        ssl_session_timeout 10m;

        access_log %(logdir)s/%(r)s.access.json gwjson;

        add_header X-Gw-Replica %(r)s always;
        add_header X-Request-Id $request_id always;

        error_page 403 = @e403;
        error_page 404 = @e404;
        error_page 502 503 = @e502;
        error_page 504 = @e504;

        location = /gw/health {
            access_log off;
            return 200 '{"ok":true,"replica":"%(r)s","versao":"%(versao)s"}';
        }

        location = /gw/ca.crt {
            access_log off;
            default_type application/x-x509-ca-cert;
            alias %(pub)s/ca.crt;
        }

        location /v1/ {
            if ($request_method !~ ^(GET|HEAD)$) {
                return 405 '{"erro":"metodo_nao_permitido"}';
            }
            proxy_pass http://svc;
            proxy_http_version 1.1;
            proxy_set_header Connection "";
            proxy_set_header Host $host;
            proxy_set_header X-Request-Id $request_id;
            proxy_set_header X-Forwarded-For $remote_addr;
            proxy_set_header X-Gw-Replica %(r)s;
            proxy_set_header X-Api-Key "";
            proxy_connect_timeout 1s;
            proxy_read_timeout 5s;
            proxy_next_upstream error timeout http_502;
            proxy_next_upstream_tries 2;
        }

        location / {
            return 404 '{"erro":"rota_inexistente"}';
        }

        location @e403 { return 403 '{"erro":"proibido"}'; }
        location @e404 { return 404 '{"erro":"rota_inexistente"}'; }
        location @e502 { return 502 '{"erro":"upstream_indisponivel"}'; }
        location @e504 { return 504 '{"erro":"upstream_timeout"}'; }
    }
}
"""


def validar(ips, upstreams):
    for ip in ips:
        ipaddress.IPv4Address(ip)
    for u in upstreams:
        if not UPSTREAM_RE.match(u):
            raise ValueError(f"upstream fora da lista permitida: {u}")
    if len(set(upstreams)) != len(upstreams) or not upstreams:
        raise ValueError("upstreams vazios ou repetidos")


def render(replica, ips=None, upstreams=None, versao=VERSAO, tls_dir=TLS_DIR, log_dir=LOG_DIR, pub_dir=PUB_DIR):
    if replica not in REPLICAS:
        raise ValueError(f"replica desconhecida: {replica}")
    ips = list(ips or IPS_PADRAO)
    upstreams = list(upstreams or UPSTREAMS)
    validar(ips, upstreams)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", versao):
        raise ValueError("versao invalida")
    porta = REPLICAS[replica]
    listens = "\n".join(f"        listen {ip}:{porta} ssl;" for ip in ips)
    ups = "".join(f"        server {u} max_fails=2 fail_timeout=10s;\n" for u in upstreams)
    return MODELO % {
        "r": replica, "versao": versao, "listens": listens, "upstreams": ups,
        "tls": tls_dir, "pub": pub_dir, "logdir": log_dir, "log_format": LOG_FORMAT % {"r": replica},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", required=True, help="pasta base; grava <saida>/a/nginx.conf e <saida>/b/nginx.conf")
    ap.add_argument("--ips", nargs="+", default=IPS_PADRAO)
    ap.add_argument("--tls-dir", default=TLS_DIR)
    ap.add_argument("--log-dir", default=LOG_DIR)
    ap.add_argument("--pub-dir", default=PUB_DIR)
    a = ap.parse_args()
    for r in REPLICAS:
        txt = render(r, ips=a.ips, tls_dir=a.tls_dir, log_dir=a.log_dir, pub_dir=a.pub_dir)
        os.makedirs(os.path.join(a.saida, r), exist_ok=True)
        destino = os.path.join(a.saida, r, "nginx.conf")
        tmp = destino + ".novo"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(txt)
        os.chmod(tmp, 0o644)
        os.replace(tmp, destino)
        print(f"gerado: {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
