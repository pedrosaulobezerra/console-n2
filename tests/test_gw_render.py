"""Testes do gerador de configuracao do gateway (sem nginx)."""
import hashlib
import importlib.util
import json
import os
import re

import pytest

_p = os.path.join(os.path.dirname(__file__), "..", "gateway", "render_nginx.py")
_spec = importlib.util.spec_from_file_location("render_nginx", _p)
rn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rn)

H1 = hashlib.sha256(b"gw_aaaa_1").hexdigest()
H2 = hashlib.sha256(b"gw_bbbb_2").hexdigest()


def cfg(**kw):
    base = {"versao": "g7", "politica": "local_dividido", "planos": rn.PLANOS_PADRAO,
            "consumidores": [{"nome": "app-um", "plano": "padrao", "hash": H1},
                             {"nome": "app-dois", "plano": "alto", "hash": H2, "ativa": False}]}
    base.update(kw)
    return base


@pytest.mark.parametrize("replica,porta", [("a", 8443), ("b", 8444)])
def test_replica_porta_nome_e_versao(replica, porta):
    txt = rn.render(replica, cfg())
    assert f"listen 192.168.100.10:{porta} ssl;" in txt and f"listen 192.168.56.10:{porta} ssl;" in txt
    assert f"pid /run/console-gw-{replica}.pid;" in txt
    assert f'"replica":"{replica}","versao":"g7"' in txt


def test_replicas_nao_compartilham_arquivos():
    a, b = rn.render("a", cfg()), rn.render("b", cfg())
    for padrao in (r"pid (\S+);", r"access_log (\S+) gwjson;", r"error_log (\S+) ", r"client_body_temp_path (\S+);"):
        assert re.search(padrao, a).group(1) != re.search(padrao, b).group(1)


def test_upstreams_e_controlador_so_locais():
    txt = rn.render("a", cfg())
    servers = re.findall(r"^\s*server (127\.0\.0\.1:\d+)", txt, re.M)
    assert servers == ["127.0.0.1:9101", "127.0.0.1:9102", "127.0.0.1:9200", "127.0.0.1:5000"]   # 5000 = painel
    assert "auth_request /_ctl;" in txt and "proxy_pass http://ctl/v1/decidir;" in txt
    txt_b = rn.render("b", cfg())
    assert re.findall(r"^\s*server (127\.0\.0\.1:\d+)", txt_b, re.M) == ["127.0.0.1:9101", "127.0.0.1:9102",
                                                                        "127.0.0.1:9200"]


def test_painel_https_so_na_replica_a():
    a, b = rn.render("a", cfg()), rn.render("b", cfg())
    assert "upstream painel" in a and "upstream painel" not in b
    assert "listen 192.168.100.10:443 ssl;" in a and "listen 192.168.56.10:443 ssl;" in a
    assert ":443" not in b
    bloco = a.split("upstream painel", 1)[1]
    # o nginx SOBRESCREVE os cabecalhos encaminhados (o cliente nao forja IP nem esquema)
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in bloco
    assert "proxy_set_header X-Forwarded-Proto https;" in bloco
    assert "$proxy_add_x_forwarded_for" not in a
    assert "Strict-Transport-Security" in bloco and "X-Content-Type-Options nosniff" in bloco
    assert "auth_request" not in bloco                       # o painel tem login proprio, nao usa chave de API
    assert a.count("{") == a.count("}")


def test_sem_include_e_entrada_validada():
    txt = rn.render("b", cfg())
    assert "include" not in txt
    for ruim in (dict(versao="x'; return 200"), dict(politica="aberto"), dict(ips=["1.2.3.4; include x"]),
                 dict(consumidores=[{"nome": "app", "plano": "padrao", "hash": "nao-e-hash"}]),
                 dict(consumidores=[{"nome": "App;x", "plano": "padrao", "hash": H1}]),
                 dict(consumidores=[{"nome": "app", "plano": "inexistente", "hash": H1}]),
                 dict(planos={"padrao": {"taxa": 0, "rajada": 1, "dia": None}})):
        with pytest.raises((ValueError, KeyError)):
            rn.render("a", cfg(**ruim))
    with pytest.raises(ValueError):
        rn.render("c", cfg())


def test_mapa_local_so_com_ativos_e_so_hashes():
    txt = rn.render("a", cfg())
    assert f"{H1} app-um;" in txt and f"{H1} padrao;" in txt
    assert H2 not in txt                      # revogado nao entra
    cons = json.loads(rn.render_consumidores(cfg()))
    assert list(cons["consumidores"]) == [H1] and "gw_aaaa_1" not in json.dumps(cons)


def test_degradado_divide_a_taxa_entre_replicas():
    txt = rn.render("a", cfg())
    assert "zone=deg_padrao:1m rate=300r/m;" in txt          # 10 req/s / 2 replicas = 5 req/s
    assert "limit_req zone=deg_padrao burst=10 nodelay;" in txt
    assert "zone=deg_alto:1m rate=3000r/m;" in txt


def test_politica_local_cheio_usa_taxa_inteira():
    txt = rn.render("a", cfg(politica="local_cheio"))
    assert "zone=deg_padrao:1m rate=600r/m;" in txt


def test_politica_fechado_devolve_503():
    txt = rn.render("a", cfg(politica="fechado"))
    bloco = txt.split("location @degradado {", 1)[1].split("}", 1)[0]
    assert "return 503" in bloco and "proxy_pass" not in bloco


def test_api_key_removida_e_request_id():
    txt = rn.render("a", cfg())
    assert txt.count('proxy_set_header X-Api-Key "";') == 2        # caminho normal e degradado
    assert "proxy_set_header X-Request-Id $request_id;" in txt
