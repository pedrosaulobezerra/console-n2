"""pytest de app/seguranca.py: CSRF, origem, expiracao (inatividade e absoluta), polling e logout com revogacao.
Sem servicos reais: app Flask minimo com SQLite em memoria e relogio controlado."""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("SECRET_KEY", "chave-de-teste-nao-usar")
os.environ["SESSAO_INATIVIDADE_MIN"] = "30"
os.environ["SESSAO_ABSOLUTA_MIN"] = "480"

import pytest  # noqa: E402
from flask import Flask, jsonify, render_template_string, request  # noqa: E402
from flask_login import LoginManager, UserMixin, login_required, login_user  # noqa: E402

from app.db import db  # noqa: E402
from app import seguranca  # noqa: E402

LOGIN_HTML = '<form method="POST"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}"></form>'


class U(UserMixin):
    def __init__(self, uid):
        self.id, self.username, self.role = uid, f"u{uid}", "Admin"


class Relogio:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def ctx(monkeypatch, tmp_path):
    rel = Relogio()
    monkeypatch.setattr(seguranca, "_agora", rel)
    monkeypatch.setattr(seguranca, "_auditar", lambda *a, **k: None)
    app = Flask(__name__)
    app.config.update(SECRET_KEY="x", SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/t.db", TESTING=True)
    db.init_app(app)
    lm = LoginManager(app)
    lm.login_view = "login"
    lm.user_loader(lambda uid: U(int(uid)))
    executadas = []

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            login_user(U(1))
            return "ok", 302, {"Location": "/"}
        return render_template_string(LOGIN_HTML)

    @app.post("/logout")
    @login_required
    def logout():
        seguranca.encerrar_sessao()
        return "", 302, {"Location": "/login"}

    @app.route("/api/acao", methods=["GET", "POST"])
    @login_required
    def acao():
        executadas.append(request.method)
        return jsonify(ok=True)

    seguranca.init_seguranca(app, lm)
    c = app.test_client()
    return app, c, rel, executadas


def entrar(c):
    html = c.get("/login").get_data(as_text=True)
    tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    r = c.post("/login", data={"csrf_token": tok})
    assert r.status_code == 302
    return c.get("/api/sessao").get_json()["csrf"], tok


def test_login_sem_token_recusado(ctx):
    app, c, rel, ex = ctx
    c.get("/login")
    # sem o template login.html real: o _recusar tenta renderizar; aceitamos 400 ou erro de template
    try:
        r = c.post("/login", data={})
        assert r.status_code == 400
    except Exception as e:
        assert "login.html" in str(e)
    assert c.get("/api/sessao").status_code == 401


def test_token_trocado_no_login(ctx):
    app, c, rel, ex = ctx
    novo, antigo = entrar(c)
    assert novo and novo != antigo


def test_csrf_exigido_em_escrita(ctx):
    app, c, rel, ex = ctx
    tok, _ = entrar(c)
    assert c.post("/api/acao").status_code == 403
    assert c.post("/api/acao", headers={"X-CSRF-Token": "errado"}).status_code == 403
    assert ex == []  # nada executou
    assert c.post("/api/acao", headers={"X-CSRF-Token": tok}).status_code == 200
    assert c.get("/api/acao").status_code == 200  # leitura nao exige token


def test_origem_estrangeira_recusada(ctx):
    app, c, rel, ex = ctx
    tok, _ = entrar(c)
    h = {"X-CSRF-Token": tok}
    assert c.post("/api/acao", headers=dict(h, Origin="https://evil.example")).status_code == 403
    assert c.post("/api/acao", headers=dict(h, Origin="http://localhost")).status_code == 200


def test_mesma_origem_normaliza_porta_padrao():
    # atras do nginx o ProxyFix deixa Host = 192.168.56.10:443; o navegador manda Origin sem porta
    assert seguranca.mesma_origem("https://192.168.56.10", "https", "192.168.56.10:443")
    assert seguranca.mesma_origem("https://192.168.56.10/dash", "https", "192.168.56.10")
    assert not seguranca.mesma_origem("http://192.168.56.10", "https", "192.168.56.10:443")
    assert not seguranca.mesma_origem("https://192.168.56.10:8443", "https", "192.168.56.10:443")
    assert not seguranca.mesma_origem("null", "https", "192.168.56.10")


def test_inatividade_expira_sem_executar_acao(ctx):
    app, c, rel, ex = ctx
    tok, _ = entrar(c)
    rel.t += 31 * 60
    r = c.post("/api/acao", headers={"X-CSRF-Token": tok})
    assert r.status_code == 401 and r.get_json()["erro"] == "sessao_expirada"
    assert ex == []  # a acao pendente nao foi executada
    assert c.get("/api/acao").status_code == 401  # sessao apagada


def test_atividade_renova(ctx):
    app, c, rel, ex = ctx
    entrar(c)
    for _ in range(4):
        rel.t += 20 * 60
        assert c.get("/api/acao", headers={"X-Ociosidade": "0"}).status_code == 200


def test_polling_sem_interacao_nao_renova(ctx):
    app, c, rel, ex = ctx
    entrar(c)
    rel.t += 20 * 60
    assert c.get("/api/acao", headers={"X-Ociosidade": str(20 * 60)}).status_code == 200
    rel.t += 11 * 60
    assert c.get("/api/acao", headers={"X-Ociosidade": str(31 * 60)}).status_code == 401


def test_expiracao_absoluta(ctx):
    app, c, rel, ex = ctx
    entrar(c)
    for _ in range(16):  # 16 x 29 min = 7 h 44 min, sempre ativo
        rel.t += 29 * 60
        assert c.get("/api/acao").status_code == 200
    rel.t += 29 * 60  # passa de 8 h desde o login
    assert c.get("/api/acao").status_code == 401


def test_logout_revoga_cookie_copiado(ctx):
    app, c, rel, ex = ctx
    tok, _ = entrar(c)
    copia = c.get_cookie("session").value
    assert c.post("/logout", headers={"X-CSRF-Token": tok}).status_code == 302
    c2 = app.test_client()
    c2.set_cookie("session", copia)
    assert c2.get("/api/acao").status_code == 401


def test_logout_get_nao_existe(ctx):
    app, c, rel, ex = ctx
    entrar(c)
    assert c.get("/logout").status_code == 405


def test_cookie_com_validade(ctx):
    app, c, rel, ex = ctx
    c.get("/login")
    html = c.get("/login").get_data(as_text=True)
    tok = re.search(r'value="([^"]+)"', html).group(1)
    r = c.post("/login", data={"csrf_token": tok})
    assert "Expires=" in r.headers.get("Set-Cookie", "")


def test_api_sem_login_responde_401(ctx):
    app, c, rel, ex = ctx
    r = c.get("/api/acao")
    assert r.status_code == 401 and r.headers["Cache-Control"] == "no-store"
