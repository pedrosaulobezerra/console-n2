"""Ambiente de teste do backend do laboratorio, sem VirtualBox, sem Kea e sem SSH.

- Agente: servidor HTTP simulado (fake_lab_agent.FakeAgent).
- Concessoes do Kea: geradas a partir das VMs ligadas no agente simulado.
- Porta 3389 e SSH: dubles controlados pelo teste.
Roda no Debian (dentro de /opt/console-n2, usando o app/db.py real) ou fora dele
(cria um app.db minimo se nao existir).
"""
from __future__ import annotations

import os
import sys
import tempfile
import types

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("SECRET_KEY", "chave-de-teste-nao-usar")
os.environ["LAB_KEY_DIR"] = tempfile.mkdtemp(prefix="labkeys-")
os.environ["LAB_WORKER"] = "0"

import pytest  # noqa: E402

try:
    import app.db  # noqa: F401  (no Debian: o objeto db real do console)
except ImportError:
    from flask_sqlalchemy import SQLAlchemy
    mod = types.ModuleType("app.db")
    mod.db = SQLAlchemy()
    sys.modules["app.db"] = mod

from flask import Flask  # noqa: E402
from flask_login import LoginManager, UserMixin, login_user  # noqa: E402

from app.db import db  # noqa: E402
from app import lab_models as M  # noqa: E402
from app import lab_service as S  # noqa: E402
from app import lab_routes  # noqa: E402
from app.lab_agent_client import LabAgentClient  # noqa: E402
from fake_lab_agent import FakeAgent  # noqa: E402


class FakeUser(UserMixin):
    def __init__(self, uid, username, role):
        self.id, self.username, self.role = uid, username, role


USERS = {1: FakeUser(1, "admin", "Admin"), 2: FakeUser(2, "pedro", "Operador"),
         3: FakeUser(3, "maria", "operador"), 4: FakeUser(4, "leitor", "Leitor")}


class Doubles:
    """Comportamento controlado do mundo externo."""

    def __init__(self, agent_state):
        self.st = agent_state
        self.rdp_open = True
        self.lease_ok = True
        self.personalize_calls = []
        self.personalize_error = None  # PersonalizeError a lancar
        self.passwords = []

    def read_leases(self):
        if not self.lease_ok:
            return []
        itens = []
        for i, (name, vm) in enumerate(sorted(self.st.vms.items())):
            if vm["vmstate"] == "running":
                itens.append({"ip": f"192.168.100.{101 + i}", "mac": vm["mac"], "situacao": "ativa"})
        return itens

    def rdp_ready(self, ip):
        return self.rdp_open

    def personalize(self, ip, name, password):
        self.personalize_calls.append((ip, name))
        if self.personalize_error:
            raise self.personalize_error

    def generate_password(self):
        from app.lab_personalize import generate_password
        pw = generate_password()
        self.passwords.append(pw)
        return pw


@pytest.fixture()
def env(tmp_path):
    with FakeAgent() as fa:
        flask_app = Flask(__name__)
        flask_app.config.update(SECRET_KEY="t", TESTING=True,
                                SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/t.db")
        db.init_app(flask_app)
        lm = LoginManager(flask_app)
        lm.user_loader(lambda uid: USERS.get(int(uid)))

        @flask_app.get("/_login/<int:uid>")
        def _login(uid):
            login_user(USERS[uid])
            return "ok"

        d = Doubles(fa.state)
        rt = S.Runtime(agent=LabAgentClient(fa.url, token=fa.state.token), read_leases=d.read_leases,
                       rdp_ready=d.rdp_ready, personalize=d.personalize,
                       generate_password=d.generate_password, lock_dir=str(tmp_path))
        lab_routes._schema_ok = False
        lab_routes.init_lab(flask_app, rt, start_worker=False)
        with flask_app.app_context():
            lab_routes.ensure_schema()
        yield types.SimpleNamespace(app=flask_app, rt=rt, agent=fa.state, d=d, tmp=tmp_path)
        with flask_app.app_context():
            db.session.remove()
            db.drop_all()
        lab_routes._schema_ok = False


def client_for(env, uid):
    c = env.app.test_client()
    c.get(f"/_login/{uid}")
    return c


def run_worker(env, n=20):
    with env.app.app_context():
        for _ in range(n):
            if not S.tick(env.rt):
                break
        db.session.remove()
