#!/usr/bin/env python3
"""Gera a configuracao do Gateway de APIs a partir de um dicionario de gestao.

Saidas (todas geradas, nunca editadas a mao):
  <saida>/a/nginx.conf, <saida>/b/nginx.conf   replicas (plano de dados)
  <saida>/consumidores.json                     para o controlador (so hashes)

Caminho normal: auth_request ao controlador (cota GLOBAL). Se o controlador nao responde,
a replica entra no modo degradado conforme a politica:
  local_dividido  chave pelo mapa local (njs SHA-256) + limite local = taxa / nº de replicas  (padrao)
  fechado         503 controlador_indisponivel
  local_cheio     limite local = taxa inteira em CADA replica (so para demonstrar o problema)

Commit 2: chamado por gw_aplicar.py (ferramenta console-gw-chaves). Commit 3: pelo console.
"""
from __future__ import annotations

import ipaddress
import json
import re

REPLICAS = {"a": 8443, "b": 8444}
IPS_PADRAO = ["192.168.100.10", "192.168.56.10"]
UPSTREAMS = ["127.0.0.1:9101", "127.0.0.1:9102"]
CONTROLADOR = "127.0.0.1:9200"
UPSTREAM_RE = re.compile(r"^127\.0\.0\.1:91(0[1-9])$")
NOME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
VERSAO_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
POLITICAS = ("local_dividido", "fechado", "local_cheio")
PLANOS_PADRAO = {
    "padrao": {"taxa": 10, "rajada": 20, "dia": 50000},
    "alto": {"taxa": 100, "rajada": 50, "dia": 1000000},
    "demo": {"taxa": 10, "rajada": 10, "dia": 100},
    "experimento": {"taxa": 1000, "rajada": 200, "dia": None},
}
TLS_DIR = "/etc/console-gw/tls"
PUB_DIR = "/etc/console-gw/publico"
LOG_DIR = "/var/log/console-gw"
JS_PATH = "/etc/console-gw/gw.js"
JS_MODULE = "/usr/lib/nginx/modules/ngx_http_js_module.so"
CTL_TIMEOUT_MS = 150
SEM_CHAVE_RPS = 20

LOG_FORMAT = (
    "'{\"t\":\"$time_iso8601\",\"replica\":\"%(r)s\",\"rid\":\"$request_id\",\"ip\":\"$remote_addr\","
    "\"met\":\"$request_method\",\"uri\":\"$uri\",\"st\":$status,\"rt\":$request_time,"
    "\"urt\":\"$upstream_response_time\",\"ups\":\"$upstream_addr\",\"bytes\":$body_bytes_sent,"
    "\"cli\":\"$gw_cliente\",\"modo\":\"$gw_modo\",\"mot\":\"$gw_motivo\",\"ctl\":\"$gw_ctl_t\"}'"
)

CABECALHOS = """add_header X-Gw-Replica %(r)s always;
            add_header X-Gw-Modo $gw_modo always;
            add_header X-Request-Id $request_id always;"""

PROXY_SVC = """proxy_pass http://svc;
            proxy_http_version 1.1;
            proxy_set_header Connection "";
            proxy_set_header Host $host;
            proxy_set_header X-Request-Id $request_id;
            proxy_set_header X-Forwarded-For $remote_addr;
            proxy_set_header X-Gw-Replica %(r)s;
            proxy_set_header X-Consumidor $gw_cliente;
            proxy_set_header X-Api-Key "";
            proxy_connect_timeout 1s;
            proxy_read_timeout 5s;
            proxy_next_upstream error timeout http_502;
            proxy_next_upstream_tries 2;"""

MODELO = """# Gerado por gateway/render_nginx.py (versao %(versao)s, politica %(politica)s). NAO EDITE A MAO.
# Replica %(r)s do Gateway de APIs do console-n2.
load_module %(js_module)s;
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
    map_hash_bucket_size 128;   # chaves do mapa sao hashes de 64 caracteres

    # --- modo degradado: chave conferida localmente (so hashes) ---
    js_import gw from %(js_path)s;
    js_set $gw_hash gw.hash_chave;
    map $gw_hash $gw_local_cliente {
        default "";
%(map_cliente)s    }
    map $gw_hash $gw_local_plano {
        default "";
%(map_plano)s    }
%(zonas_deg)s
    # --- sem chave: limite por IP (protege o controlador) ---
    map $http_x_api_key $gw_sem_chave {
        "" $binary_remote_addr;
        default "";
    }
    limit_req_zone $gw_sem_chave zone=semchave:1m rate=%(sem_chave)sr/s;
    limit_req_status 429;

    upstream svc {
%(upstreams)s        keepalive 16;
    }

    upstream ctl {
        server %(ctl)s;
        keepalive 8;
    }

    server {
%(listens)s
        ssl_certificate     %(tls)s/gw.crt;
        ssl_certificate_key %(tls)s/gw.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_session_cache shared:TLS%(r)s:1m;
        ssl_session_timeout 10m;

        access_log %(logdir)s/%(r)s.access.json gwjson;
        recursive_error_pages on;

        set $gw_modo normal;
        set $gw_cliente "";
        set $gw_motivo "";
        set $gw_ctl_t "";

        add_header X-Gw-Replica %(r)s always;
        add_header X-Gw-Modo $gw_modo always;
        add_header X-Request-Id $request_id always;

        error_page 403 = @e403;
        error_page 404 = @e404;
        error_page 502 503 = @e502;
        error_page 504 = @e504;

        location = /gw/health {
            access_log off;
            return 200 '{"ok":true,"replica":"%(r)s","versao":"%(versao)s","politica":"%(politica)s"}';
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
            limit_req zone=semchave burst=%(sem_chave)s nodelay;
            auth_request /_ctl;
            auth_request_set $gw_cliente $upstream_http_x_gw_cliente;
            auth_request_set $gw_motivo $upstream_http_x_gw_motivo;
            auth_request_set $gw_ctl_t $upstream_response_time;
            error_page 401 = @e401;
            error_page 403 429 = @e429;
            error_page 500 = @degradado;
            %(proxy_svc)s
        }

        location = /_ctl {
            internal;
            proxy_pass http://ctl/v1/decidir;
            proxy_pass_request_body off;
            proxy_set_header Content-Length "";
            proxy_set_header X-Api-Key $http_x_api_key;
            proxy_set_header X-Gw-Replica %(r)s;
            proxy_set_header X-Forwarded-For $remote_addr;
            proxy_http_version 1.1;
            proxy_set_header Connection "";
            proxy_connect_timeout %(ctl_ms)sms;
            proxy_send_timeout %(ctl_ms)sms;
            proxy_read_timeout %(ctl_ms)sms;
            proxy_next_upstream off;
        }

        # controlador indisponivel (recusou, travou ou falhou): politica %(politica)s
        location @degradado {
            set $gw_modo degradado;
%(degradado)s
        }

        location / {
            return 404 '{"erro":"rota_inexistente"}';
        }

        location @e401 {
            %(cab)s
            return 401 '{"erro":"chave_invalida"}';
        }
        location @e429 {
            %(cab)s
            add_header Retry-After 1 always;
            return 429 '{"erro":"limite_excedido","motivo":"$gw_motivo"}';
        }
        location @e403 { return 403 '{"erro":"proibido"}'; }
        location @e404 { return 404 '{"erro":"rota_inexistente"}'; }
        location @e502 { return 502 '{"erro":"upstream_indisponivel"}'; }
        location @e504 { return 504 '{"erro":"upstream_timeout"}'; }
    }
}
"""

# Painel do console atras do HTTPS (commit 4): so a replica a publica, na porta 443 dos 2 IPs do servidor.
# O Flask passa a escutar so em 127.0.0.1:5000; o nginx sobrescreve os cabecalhos X-Forwarded-* (o cliente
# nao consegue forjar o IP que vai para a auditoria). Log proprio, fora das metricas da API.
PAINEL_REPLICA = "a"
PAINEL_PORTA = 443
PAINEL_UPSTREAM = "127.0.0.1:5000"
PAINEL = """
    # --- painel do console (HTTPS na frente do Flask) ---
    upstream painel {
        server %(painel_up)s;
        keepalive 4;
    }

    server {
%(painel_listens)s
        ssl_certificate     %(tls)s/gw.crt;
        ssl_certificate_key %(tls)s/gw.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_session_cache shared:TLSpainel:1m;
        ssl_session_timeout 10m;
        access_log %(logdir)s/painel.access.log;
        client_max_body_size 64m;

        add_header Strict-Transport-Security "max-age=31536000" always;
        add_header X-Content-Type-Options nosniff always;
        add_header X-Frame-Options SAMEORIGIN always;
        add_header Referrer-Policy same-origin always;

        location / {
            proxy_pass http://painel;
            proxy_http_version 1.1;
            proxy_set_header Connection "";
            proxy_set_header Host $host;
            proxy_set_header X-Forwarded-For $remote_addr;
            proxy_set_header X-Forwarded-Proto https;
            proxy_set_header X-Forwarded-Host $host;
            proxy_set_header X-Forwarded-Port %(painel_porta)s;
            proxy_connect_timeout 2s;
            proxy_read_timeout 300s;
            proxy_send_timeout 300s;
        }
    }
"""

DEG_FECHADO = """            return 503 '{"erro":"controlador_indisponivel"}';"""

DEG_LOCAL = """            set $gw_cliente $gw_local_cliente;
            set $gw_motivo taxa_local;
            if ($gw_local_cliente = "") {
                return 401 '{"erro":"chave_invalida"}';
            }
%(limits)s
            error_page 401 = @e401;
            error_page 429 = @e429;
            %(proxy_svc)s"""


def normalizar(cfg: dict) -> dict:
    """Valida o dicionario de gestao (lista permitida) e devolve uma copia limpa."""
    versao = str(cfg.get("versao", "0"))
    if not VERSAO_RE.match(versao):
        raise ValueError("versao invalida")
    politica = cfg.get("politica", "local_dividido")
    if politica not in POLITICAS:
        raise ValueError(f"politica invalida: {politica}")
    planos = {}
    for nome, p in (cfg.get("planos") or PLANOS_PADRAO).items():
        if not NOME_RE.match(nome):
            raise ValueError(f"nome de plano invalido: {nome}")
        taxa, rajada, dia = int(p["taxa"]), int(p["rajada"]), p.get("dia")
        if not (1 <= taxa <= 1000 and 0 <= rajada <= 1000):
            raise ValueError(f"plano {nome}: taxa 1..1000 e rajada 0..1000")
        if dia is not None and not 1 <= int(dia) <= 100_000_000:
            raise ValueError(f"plano {nome}: volume diario invalido")
        planos[nome] = {"taxa": taxa, "rajada": rajada, "dia": int(dia) if dia is not None else None}
    consumidores, nomes = [], set()
    for c in cfg.get("consumidores", []):
        if not c.get("ativa", True):
            continue
        if not NOME_RE.match(c["nome"]) or not HASH_RE.match(c["hash"]) or c["plano"] not in planos:
            raise ValueError(f"consumidor invalido: {c.get('nome')}")
        if c["nome"] in nomes:
            raise ValueError(f"consumidor repetido: {c['nome']}")
        nomes.add(c["nome"])
        consumidores.append({"nome": c["nome"], "plano": c["plano"], "hash": c["hash"]})
    ips = list(cfg.get("ips") or IPS_PADRAO)
    for ip in ips:
        ipaddress.IPv4Address(ip)
    return {"versao": versao, "politica": politica, "planos": planos, "consumidores": consumidores, "ips": ips}


def _por_minuto(taxa: int, divisor: int) -> int:
    return max(1, (taxa * 60) // divisor)


def render(replica: str, cfg: dict, tls_dir=TLS_DIR, log_dir=LOG_DIR, pub_dir=PUB_DIR,
           js_path=JS_PATH, js_module=JS_MODULE) -> str:
    if replica not in REPLICAS:
        raise ValueError(f"replica desconhecida: {replica}")
    c = normalizar(cfg)
    for u in UPSTREAMS:
        assert UPSTREAM_RE.match(u)
    divisor = len(REPLICAS) if c["politica"] == "local_dividido" else 1
    cab = CABECALHOS % {"r": replica}
    proxy = PROXY_SVC % {"r": replica}
    zonas, limits = [], []
    for nome, p in c["planos"].items():
        var = "$gw_deg_" + nome.replace("-", "_")
        zonas.append(f"    map $gw_local_plano {var} {{\n        {nome} $gw_local_cliente;\n        default \"\";\n    }}\n"
                     f"    limit_req_zone {var} zone=deg_{nome}:1m rate={_por_minuto(p['taxa'], divisor)}r/m;\n")
        rajada = max(1, p["rajada"] // divisor)
        limits.append(f"            limit_req zone=deg_{nome} burst={rajada} nodelay;")
    if c["politica"] == "fechado":
        degradado = DEG_FECHADO
    else:
        degradado = DEG_LOCAL % {"limits": "\n".join(limits), "proxy_svc": proxy}
    porta = REPLICAS[replica]
    txt = MODELO % {
        "r": replica, "versao": c["versao"], "politica": c["politica"],
        "listens": "\n".join(f"        listen {ip}:{porta} ssl;" for ip in c["ips"]),
        "upstreams": "".join(f"        server {u} max_fails=2 fail_timeout=10s;\n" for u in UPSTREAMS),
        "ctl": CONTROLADOR, "ctl_ms": CTL_TIMEOUT_MS, "sem_chave": SEM_CHAVE_RPS,
        "map_cliente": "".join(f"        {x['hash']} {x['nome']};\n" for x in c["consumidores"]),
        "map_plano": "".join(f"        {x['hash']} {x['plano']};\n" for x in c["consumidores"]),
        "zonas_deg": "".join(zonas), "degradado": degradado, "cab": cab, "proxy_svc": proxy,
        "tls": tls_dir, "pub": pub_dir, "logdir": log_dir, "js_path": js_path, "js_module": js_module,
        "log_format": LOG_FORMAT % {"r": replica},
    }
    if replica == PAINEL_REPLICA:
        painel = PAINEL % {
            "painel_up": PAINEL_UPSTREAM, "painel_porta": PAINEL_PORTA, "tls": tls_dir, "logdir": log_dir,
            "painel_listens": "\n".join(f"        listen {ip}:{PAINEL_PORTA} ssl;" for ip in c["ips"]),
        }
        corpo, fim = txt.rstrip().rsplit("}", 1)       # fecha o bloco http depois do painel
        txt = corpo + painel.lstrip("\n").join(["\n", ""]) + "}" + fim + "\n"
    return txt


def render_consumidores(cfg: dict) -> str:
    c = normalizar(cfg)
    return json.dumps({
        "versao": c["versao"],
        "planos": c["planos"],
        "consumidores": {x["hash"]: {"nome": x["nome"], "plano": x["plano"]} for x in c["consumidores"]},
    }, ensure_ascii=False, indent=1) + "\n"
