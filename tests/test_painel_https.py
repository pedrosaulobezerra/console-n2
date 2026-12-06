"""pytest do painel atras do HTTPS (app/painel_https.py): confianca nos X-Forwarded-* e flags do cookie."""
import importlib.util
import os

import pytest
from flask import Flask, request, session

_p = os.path.join(os.path.dirname(__file__), "..", "app", "painel_https.py")
_spec = importlib.util.spec_from_file_location("painel_https", _p)
ph = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ph)

FWD = {"X-Forwarded-For": "192.168.56.1", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "192.168.56.10"}


@pytest.fixture()
def cli():
    app = Flask(__name__)
    app.secret_key = "teste"

    @app.get("/")
    def raiz():
        session["u"] = 1
        return f"{request.remote_addr}|{request.scheme}|{request.host}"

    ph.init_painel_https(app)
    return app.test_client()


def test_vindo_do_nginx_local_confia_e_marca_secure(cli):
    r = cli.get("/", headers=FWD, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.text == "192.168.56.1|https|192.168.56.10"
    c = r.headers.getlist("Set-Cookie")[0]
    assert "; Secure" in c and "HttpOnly" in c and "SameSite=Lax" in c


def test_vindo_da_rede_ignora_cabecalhos_forjados(cli):
    r = cli.get("/", headers=FWD, environ_base={"REMOTE_ADDR": "10.9.9.9"})
    ip, esquema, _ = r.text.split("|")
    assert ip == "10.9.9.9" and esquema == "http"
    assert "Secure" not in r.headers.getlist("Set-Cookie")[0]


def test_local_sem_proxy_http_simples_sem_secure(cli):
    r = cli.get("/", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.text.split("|")[1] == "http"
    c = r.headers.getlist("Set-Cookie")[0]
    assert "Secure" not in c and "HttpOnly" in c


def test_bind_padrao_so_local(monkeypatch):
    monkeypatch.delenv("CONSOLE_BIND", raising=False)
    assert ph.bind_painel() == "127.0.0.1"
    monkeypatch.setenv("CONSOLE_BIND", "0.0.0.0")
    assert ph.bind_painel() == "0.0.0.0"
