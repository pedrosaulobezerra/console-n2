"""Testes do gerador de configuracao das replicas (sem nginx)."""
import importlib.util
import os
import re

import pytest

_p = os.path.join(os.path.dirname(__file__), "..", "gateway", "render_nginx.py")
_spec = importlib.util.spec_from_file_location("render_nginx", _p)
rn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rn)


@pytest.mark.parametrize("replica,porta", [("a", 8443), ("b", 8444)])
def test_replica_porta_e_nome(replica, porta):
    txt = rn.render(replica)
    assert f"listen 192.168.100.10:{porta} ssl;" in txt
    assert f"listen 192.168.56.10:{porta} ssl;" in txt
    assert f"pid /run/console-gw-{replica}.pid;" in txt
    assert f'"replica":"{replica}"' in txt


def test_replicas_nao_compartilham_arquivos():
    a, b = rn.render("a"), rn.render("b")
    for padrao in (r"pid (\S+);", r"access_log (\S+) gwjson;", r"error_log (\S+) ", r"client_body_temp_path (\S+);"):
        assert re.search(padrao, a).group(1) != re.search(padrao, b).group(1)


def test_upstreams_so_locais():
    txt = rn.render("a")
    servers = re.findall(r"^\s*server (\S+) ", txt, re.M)
    assert servers == ["127.0.0.1:9101", "127.0.0.1:9102"]
    with pytest.raises(ValueError):
        rn.render("a", upstreams=["10.0.2.2:80"])
    with pytest.raises(ValueError):
        rn.render("a", upstreams=["127.0.0.1:5000"])


def test_sem_include_nem_entrada_livre():
    txt = rn.render("b")
    assert "include" not in txt
    with pytest.raises(ValueError):
        rn.render("c")
    with pytest.raises(ValueError):
        rn.render("a", ips=["192.168.100.10; include /etc/passwd"])
    with pytest.raises(ValueError):
        rn.render("a", versao="x'; return 200")


def test_api_key_removida_e_request_id():
    txt = rn.render("a")
    assert 'proxy_set_header X-Api-Key "";' in txt
    assert "proxy_set_header X-Request-Id $request_id;" in txt
