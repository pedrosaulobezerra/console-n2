"""pytest de app/usuarios.py: so Admin administra, validacoes, protecao contra perder o acesso, desativacao imediata,
senha nunca devolvida e migracao da coluna user.ativo em banco antigo."""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("SECRET_KEY", "chave-de-teste-nao-usar")

import pytest  # noqa: E402
from flask import Flask, jsonify  # noqa: E402
from flask_login import LoginManager, UserMixin, login_required, login_user  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402

from app.db import db  # noqa: E402
from app import usuarios  # noqa: E402


class User(UserMixin, db.Model):
    __tablename__ = "user"
    __table_args__ = {"extend_existing": True}
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    ativo = db.Column(db.Boolean, nullable=False, default=True, server_default="1")


@pytest.fixture()
def ctx(tmp_path):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="x", SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/u.db", TESTING=True)
    db.init_app(app)
    lm = LoginManager(app)

    @lm.user_loader
    def carregar(uid):
        u = db.session.get(User, int(uid))
        return u if u is not None and u.ativo else None

    with app.app_context():
        db.create_all()
        for n, p in (("admin", "Admin"), ("operador", "Operador"), ("leitor", "Leitor")):
            db.session.add(User(username=n, role=p, password_hash=generate_password_hash("Senha12345")))
        db.session.commit()

    @app.get("/_login/<nome>")
    def _login(nome):
        login_user(User.query.filter_by(username=nome).first())
        return "ok"

    @app.get("/eu")
    @login_required
    def eu():
        return jsonify(ok=True)

    usuarios.init_usuarios(app, User)

    def cliente(nome=None):
        c = app.test_client()
        if nome:
            c.get(f"/_login/{nome}")
        return c
    return app, cliente


def uid(app, nome):
    with app.app_context():
        return User.query.filter_by(username=nome).first().id


def test_so_admin(ctx):
    app, cliente = ctx
    assert cliente().get("/api/usuarios").status_code == 401
    assert cliente("operador").get("/api/usuarios").status_code == 403
    assert cliente("leitor").post("/api/usuarios", json={"usuario": "x1y", "perfil": "Admin", "senha": "Senha12345"}).status_code == 403
    r = cliente("admin").get("/api/usuarios")
    assert r.status_code == 200 and "password_hash" not in r.get_data(as_text=True)


def test_criar_valida(ctx):
    app, cliente = ctx
    c = cliente("admin")
    assert c.post("/api/usuarios", json={"usuario": "A b", "perfil": "Leitor", "senha": "Senha12345"}).status_code == 422
    assert c.post("/api/usuarios", json={"usuario": "maria", "perfil": "Root", "senha": "Senha12345"}).status_code == 422
    assert c.post("/api/usuarios", json={"usuario": "maria", "perfil": "Leitor", "senha": "curta1"}).status_code == 422
    r = c.post("/api/usuarios", json={"usuario": "maria", "perfil": "Operador", "senha": "Senha12345"})
    assert r.status_code == 201 and r.get_json() == {"id": r.get_json()["id"], "usuario": "maria", "perfil": "Operador", "ativo": True}
    assert c.post("/api/usuarios", json={"usuario": "maria", "perfil": "Leitor", "senha": "Senha12345"}).status_code == 409


def test_nao_perde_o_acesso(ctx):
    app, cliente = ctx
    c = cliente("admin")
    eu = uid(app, "admin")
    assert c.put(f"/api/usuarios/{eu}", json={"perfil": "Leitor"}).status_code == 409
    assert c.put(f"/api/usuarios/{eu}", json={"ativo": False}).status_code == 409


def test_ultimo_admin(ctx):
    app, cliente = ctx
    c = cliente("admin")
    c.post("/api/usuarios", json={"usuario": "admin2", "perfil": "Admin", "senha": "Senha12345"})
    a2 = uid(app, "admin2")
    assert c.put(f"/api/usuarios/{a2}", json={"perfil": "Leitor"}).status_code == 200  # ainda sobra o admin
    c2 = cliente("admin2")  # agora Leitor
    assert c2.get("/api/usuarios").status_code == 403


def test_desativar_vale_na_hora(ctx):
    app, cliente = ctx
    op = cliente("operador")
    assert op.get("/eu").status_code == 200
    assert cliente("admin").put(f"/api/usuarios/{uid(app, 'operador')}", json={"ativo": False}).status_code == 200
    assert op.get("/eu").status_code == 401


def test_definir_senha(ctx):
    app, cliente = ctx
    c = cliente("admin")
    i = uid(app, "leitor")
    assert c.post(f"/api/usuarios/{i}/senha", json={"senha": "fraca"}).status_code == 422
    r = c.post(f"/api/usuarios/{i}/senha", json={"senha": "NovaSenha2026"})
    assert r.status_code == 200 and "NovaSenha2026" not in r.get_data(as_text=True)
    with app.app_context():
        assert check_password_hash(db.session.get(User, i).password_hash, "NovaSenha2026")


def test_migra_banco_antigo(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/velho.db")
    with eng.begin() as con:
        con.execute(text('CREATE TABLE "user" (id INTEGER PRIMARY KEY, username VARCHAR(50), password_hash VARCHAR(200), role VARCHAR(20))'))
        con.execute(text("INSERT INTO \"user\" VALUES (1, 'admin', 'x', 'Admin')"))
    assert usuarios.migrar(eng) is True
    assert usuarios.migrar(eng) is False  # idempotente
    with eng.connect() as con:
        assert con.execute(text('SELECT ativo FROM "user"')).scalar() == 1
    assert "ativo" in {c["name"] for c in inspect(eng).get_columns("user")}
