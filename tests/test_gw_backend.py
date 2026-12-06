"""Testes do backend do Gateway no console (/api/gw), sem nginx e sem sudo (executor simulado).

Rodar no Debian:  cd /opt/console-n2 && ./venv/bin/python -m pytest -q tests/test_gw_backend.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import types

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("SECRET_KEY", "chave-de-teste-nao-usar")
os.environ["GW_INVENTARIO_LOOP"] = "0"

import pytest  # noqa: E402

try:
    import app.db  # noqa: F401
except ImportError:
    from flask_sqlalchemy import SQLAlchemy
    _m = types.ModuleType("app.db")
    _m.db = SQLAlchemy()
    sys.modules["app.db"] = _m

from flask import Flask  # noqa: E402
from flask_login import LoginManager, UserMixin, login_user  # noqa: E402

from app.db import db  # noqa: E402
from app import gw_models as M  # noqa: E402
from app import gw_routes  # noqa: E402
from app import gw_service as S  # noqa: E402

ADMIN, PEDRO, MARIA, LEITOR = 1, 2, 3, 4


class U(UserMixin):
    def __init__(self, uid, username, role):
        self.id, self.username, self.role = uid, username, role


USERS = {ADMIN: U(ADMIN, "admin", "Admin"), PEDRO: U(PEDRO, "pedro", "Operador"),
         MARIA: U(MARIA, "maria", "Operador"), LEITOR: U(LEITOR, "leitor", "Leitor")}


class FakeServidor:
    def __init__(self):
        self.aplicadas, self.falhar, self.servida, self.bloqueio = [], None, None, None

    def apply(self, tid, cfg):
        if self.bloqueio:
            self.bloqueio.wait(5)
        if self.falhar:
            return False, self.falhar
        self.aplicadas.append(json.loads(json.dumps(cfg)))
        self.servida = cfg["versao"]
        return True, f"versao {cfg['versao']} aplicada"

    def read(self, *args):
        if args[0] == "metrics":
            return {"janela_s": int(args[1]), "coletado_em": "2026-12-06T12:00:00-03:00", "total": {"requisicoes": 1}}
        return {"total": 2, "pagina": 1, "por_pagina": 25, "filtro": "",
                "linhas": [{"t": "2026-12-06T12:00:00-03:00", "replica": "a", "ip": "192.168.100.20", "st": 200, "rt": 0.002}]}

    def ctl(self):
        return {"versao": self.servida, "clientes": {"app-pedro": {"dia_usado": 3}, "app-maria": {"dia_usado": 5}},
                "por_replica": {}}

    def health(self, r):
        return {"ok": True, "replica": r, "versao": self.servida}


@pytest.fixture()
def gw(tmp_path):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="t", TESTING=True, SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/t.db")
    db.init_app(app)
    lm = LoginManager(app)
    lm.user_loader(lambda uid: USERS.get(int(uid)))

    @app.get("/_login/<int:uid>")
    def _login(uid):
        login_user(USERS[uid])
        return "ok"

    f = FakeServidor()
    rt = S.Runtime(lock_dir=str(tmp_path), apply=f.apply, read=f.read, ctl_estado=f.ctl, health=f.health,
                   unit_active=lambda n: "active", leases=lambda: [{"ip": "192.168.100.20", "mac": "08:00:27:39:31:b3", "situacao": "ativa"}])
    gw_routes._schema_ok = False
    gw_routes.init_gw(app, rt, inventario=False)
    with app.app_context():
        gw_routes.ensure_schema()
    yield types.SimpleNamespace(app=app, f=f, rt=rt, tmp=tmp_path)
    with app.app_context():
        db.session.remove()
        db.drop_all()
    gw_routes._schema_ok = False


def cli(gw, uid):
    c = gw.app.test_client()
    c.get(f"/_login/{uid}")
    return c


def criar(c, nome, plano="padrao", key=None):
    return c.post("/api/gw/consumers", json={"nome": nome, "plano": plano},
                  headers={"Idempotency-Key": key} if key else {})


# ------------------------------------------------------------------ clientes e chave
def test_criar_mostra_chave_uma_vez_e_banco_guarda_so_hash(gw):
    r = criar(cli(gw, PEDRO), "app-pedro", key="teste-chave-0001")
    assert r.status_code == 201, r.json
    chave = r.json["chave"]
    assert chave.startswith("gw_") and len(chave) == 44 and r.headers["Cache-Control"] == "no-store"
    with gw.app.app_context():
        c = db.session.query(M.GwConsumer).one()
        assert c.hash == hashlib.sha256(chave.encode()).hexdigest()
        assert chave not in json.dumps([v.instantaneo for v in db.session.query(M.GwVersion)])
    assert gw.f.aplicadas[-1]["consumidores"][0]["hash"] == hashlib.sha256(chave.encode()).hexdigest()
    assert chave not in json.dumps(gw.f.aplicadas)                     # staging so com hash
    lista = cli(gw, PEDRO).get("/api/gw/consumers").json["clientes"]
    assert lista[0]["chave"].endswith("_…") and chave not in json.dumps(lista)
    # repeticao idempotente: mesmo cliente, chave nao reaparece
    r2 = criar(cli(gw, PEDRO), "app-pedro", key="teste-chave-0001")
    assert r2.status_code == 200 and r2.json["repeticao"] and "chave" not in r2.json
    assert criar(cli(gw, PEDRO), "outro-nome", key="teste-chave-0001").status_code == 409


def test_versao_nova_a_cada_mudanca_confirmada(gw):
    c = cli(gw, ADMIN)
    criar(c, "app-um")
    criar(c, "app-dois", "alto")
    vs = c.get("/api/gw/versions").json["versoes"]
    assert [v["versao"] for v in vs] == ["c2", "c1"]
    assert gw.f.servida == "c2" and c.get("/api/gw/status").json["divergente"] is False


def test_falha_do_executor_nao_muda_o_banco(gw):
    c = cli(gw, ADMIN)
    criar(c, "app-um")
    gw.f.falhar = "REVERTIDO: nginx -t recusou a replica b"
    r = c.put("/api/gw/plans/padrao", json={"taxa": 12})
    assert r.status_code == 502 and "REVERTIDO" in r.json["mensagem"]
    r = criar(c, "app-dois")
    assert r.status_code == 502
    gw.f.falhar = None
    planos = {p["nome"]: p for p in c.get("/api/gw/plans").json["planos"]}
    assert planos["padrao"]["taxa"] == 10
    assert [x["nome"] for x in c.get("/api/gw/consumers").json["clientes"]] == ["app-um"]
    assert len(c.get("/api/gw/versions").json["versoes"]) == 1
    tarefas = c.get("/api/gw/tasks").json["tarefas"]
    assert [t["estado"] for t in tarefas[:2]] == ["falhou", "falhou"]


def test_entrada_invalida_recusada_antes_do_executor(gw):
    c = cli(gw, ADMIN)
    n = len(gw.f.aplicadas)
    assert criar(c, "Nome Ruim;").status_code == 400
    assert criar(c, "app-x", "inexistente").status_code == 400
    assert c.put("/api/gw/plans/padrao", json={"taxa": 0}).status_code == 400
    assert c.put("/api/gw/plans/padrao", json={"taxa": "dez"}).status_code == 400
    assert c.put("/api/gw/settings", json={"politica": "aberto"}).status_code == 400
    assert c.post("/api/gw/consumers", json={"nome": "app-y", "plano": "padrao"},
                  headers={"Idempotency-Key": "curta"}).status_code == 400
    assert len(gw.f.aplicadas) == n


def test_nome_ativo_unico(gw):
    c = cli(gw, PEDRO)
    assert criar(c, "app-pedro").status_code == 201
    assert criar(cli(gw, MARIA), "app-pedro").status_code == 409


# ------------------------------------------------------------------ papeis
def test_leitor_le_mas_nao_ve_nem_cria_clientes(gw):
    c = cli(gw, LEITOR)
    for p in ("/api/gw/status", "/api/gw/metrics", "/api/gw/plans", "/api/gw/versions", "/api/gw/settings", "/api/gw/routes"):
        assert c.get(p).status_code == 200, p
    assert c.get("/api/gw/consumers").status_code == 403
    assert criar(c, "app-leitor").status_code == 403
    assert c.put("/api/gw/plans/padrao", json={"taxa": 5}).status_code == 403
    assert c.get("/api/gw/metrics").json["clientes"] is None
    linhas = c.get("/api/gw/logs").json["linhas"]
    assert "ip" not in linhas[0]
    assert "ip" in cli(gw, PEDRO).get("/api/gw/logs").json["linhas"][0]


def test_operador_so_os_proprios_e_sem_planos_nem_restauracao(gw):
    p, m, a = cli(gw, PEDRO), cli(gw, MARIA), cli(gw, ADMIN)
    criar(p, "app-pedro")
    id_maria = criar(m, "app-maria").json["cliente"]["id"]
    assert [x["nome"] for x in p.get("/api/gw/consumers").json["clientes"]] == ["app-pedro"]
    assert p.delete(f"/api/gw/consumers/{id_maria}").status_code == 404      # nao revela
    assert set(p.get("/api/gw/metrics").json["clientes"]) == {"app-pedro"}
    assert p.put("/api/gw/plans/padrao", json={"taxa": 5}).status_code == 403
    assert p.put("/api/gw/settings", json={"politica": "fechado"}).status_code == 403
    assert p.post("/api/gw/restore", json={"versao": "c1"}).status_code == 403
    assert p.post("/api/gw/apply").status_code == 403
    assert criar(p, "app-exp", "experimento").status_code == 403
    assert {x["nome"] for x in a.get("/api/gw/consumers").json["clientes"]} == {"app-pedro", "app-maria"}
    assert a.delete(f"/api/gw/consumers/{id_maria}").status_code == 200
    assert criar(a, "app-exp", "experimento").status_code == 201


def test_sem_login_401(gw):
    assert gw.app.test_client().get("/api/gw/status").status_code == 401


# ------------------------------------------------------------------ restauracao, politica, concorrencia
def test_restaurar_volta_planos_sem_ressuscitar_revogado(gw):
    a = cli(gw, ADMIN)
    cid = criar(a, "app-velho").json["cliente"]["id"]                 # c1 (app-velho ativo, padrao=10)
    a.put("/api/gw/plans/padrao", json={"taxa": 20})                  # c2
    a.delete(f"/api/gw/consumers/{cid}")                              # c3
    r = a.post("/api/gw/restore", json={"versao": "c1"})              # c4
    assert r.status_code == 200 and r.json["tarefa"]["versao"] == "c4"
    ult = gw.f.aplicadas[-1]
    assert ult["planos"]["padrao"]["taxa"] == 10
    assert ult["consumidores"] == []                                  # revogado continua revogado
    assert a.post("/api/gw/restore", json={"versao": "c99"}).status_code == 404


def test_politica_de_falha(gw):
    a = cli(gw, ADMIN)
    r = a.put("/api/gw/settings", json={"politica": "fechado"})
    assert r.status_code == 200 and gw.f.aplicadas[-1]["politica"] == "fechado"
    assert a.get("/api/gw/settings").json["politica"] == "fechado"


def test_duas_alteracoes_ao_mesmo_tempo_uma_recebe_409(gw):
    gw.f.bloqueio = threading.Event()
    res = {}

    def primeira():
        res["a"] = cli(gw, ADMIN).put("/api/gw/plans/padrao", json={"taxa": 11}).status_code

    t = threading.Thread(target=primeira)
    t.start()
    import time
    time.sleep(0.3)
    res["b"] = cli(gw, ADMIN).put("/api/gw/plans/alto", json={"taxa": 90}).status_code
    gw.f.bloqueio.set()
    t.join()
    assert sorted(res.values()) == [200, 409]


def test_versao_imutavel(gw):
    a = cli(gw, ADMIN)
    criar(a, "app-um")
    import sqlalchemy
    with gw.app.app_context():
        with pytest.raises(sqlalchemy.exc.DatabaseError):
            db.session.execute(sqlalchemy.text("UPDATE gw_version SET nota='x'"))
            db.session.commit()
        db.session.rollback()


def test_inventario_grava_instantaneo(gw):
    destino = gw.tmp / "inventario.json"
    with gw.app.app_context():
        try:  # no repositorio real existem as tabelas de DNS/DHCP: cria todas no banco de teste
            import app.models  # noqa: F401
        except ImportError:
            pass
        db.create_all()
        r = S.gravar_inventario(gw.rt, str(destino))
    d = json.loads(destino.read_text())
    assert r["concessoes_ativas"] == 1 and d["dhcp"]["concessoes_ativas"][0]["ip"] == "192.168.100.20"
    assert "dns" in d and "gerado_em" in d
