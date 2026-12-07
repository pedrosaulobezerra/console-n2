"""pytest do modulo de servicos (app/svc_service.py + app/svc_routes.py), sem systemd nem sudo:
o executor e o estado dos servicos sao dubles. Cobre autorizacao por perfil e servidor, validacao,
idempotencia, verificacao posterior, timeout -> desconhecido, versoes de configuracao e restauracao."""
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("SECRET_KEY", "chave-de-teste-nao-usar")
os.environ["CONSOLE_SERVIDOR"] = "debian"
os.environ["ESCOPO_OPERADOR"] = "debian"

import pytest  # noqa: E402
from flask import Flask  # noqa: E402
from flask_login import LoginManager, UserMixin, login_user  # noqa: E402

from app.db import db  # noqa: E402
from app import svc_service as S  # noqa: E402
from app.svc_routes import svc_bp  # noqa: E402


class U(UserMixin):
    def __init__(self, uid, nome, papel):
        self.id, self.username, self.role = uid, nome, papel


USERS = {1: U(1, "admin", "Admin"), 2: U(2, "operador", "Operador"), 3: U(3, "leitor", "Leitor")}


class Mundo:
    def __init__(self):
        self.estado = {s: "ativo" for s in S.SERVICOS}
        self.valores = {"ssh": 6, "vsftpd": 0, "postfix": 10240000, "dovecot": 10}
        self.chamadas = []
        self.timeout = False
        self.recusar_validacao = False

    def executor(self, *args, timeout=90):
        self.chamadas.append(args)
        if self.timeout:
            raise subprocess.TimeoutExpired("console-svc", timeout)
        cmd, svc = args[0], args[1]
        if cmd == "acao":
            self.estado[svc] = "inativo" if args[2] == "stop" else "ativo"
            return {"ok": True, "duracao_ms": 10, "recuperacao": {"religa_em_s": 600} if (svc, args[2]) == ("ssh", "stop") else None}
        if cmd == "logs":
            return {"ok": True, "total": 1, "pagina": 1, "por_pagina": 50, "linhas": ["linha"], "origem": "journalctl -u x"}
        if cmd == "config" and args[2] == "ler":
            return {"ok": True, "valor": self.valores[svc]}
        if cmd == "config" and args[2] == "aplicar":
            if self.recusar_validacao:
                return {"ok": False, "etapa": "validacao", "erro": "recusado"}
            ant, self.valores[svc] = self.valores[svc], int(args[3])
            return {"ok": True, "anterior": ant, "valor": int(args[3]), "duracao_ms": 5}
        return {"ok": False}

    def estado_servico(self, svc):
        e = self.estado[svc]
        return {"servico": svc, "nome": S.SERVICOS[svc]["nome"], "unidade": svc, "porta": 1, "estado": e, "pid": 1,
                "desde": None, "saude": {"ok": e == "ativo", "detalhe": "ok" if e == "ativo" else "parado", "ms": 1},
                "ultima_tarefa": None, "config": svc in S.CONFIG}


@pytest.fixture()
def ctx(monkeypatch, tmp_path):
    m = Mundo()
    monkeypatch.setattr(S, "_executor", m.executor)
    monkeypatch.setattr(S, "estado_servico", m.estado_servico)
    monkeypatch.setattr(S, "testar_ssh", lambda op="hostname": {"ok": True, "saida": "servidor-debian"})
    app = Flask(__name__)
    app.config.update(SECRET_KEY="x", SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/t.db", TESTING=True)
    db.init_app(app)
    lm = LoginManager(app)
    lm.user_loader(lambda uid: USERS.get(int(uid)))

    @app.get("/_login/<int:uid>")
    def _login(uid):
        login_user(USERS[uid])
        return "ok"

    app.register_blueprint(svc_bp)
    with app.app_context():
        from app import models  # noqa: F401
        db.create_all()

    def cliente(uid=None):
        c = app.test_client()
        if uid:
            c.get(f"/_login/{uid}")
        return c
    return app, cliente, m


def test_sem_login_401(ctx):
    _, cliente, _ = ctx
    assert cliente().get("/api/svc/status").status_code == 401


def test_leitor_consulta_mas_nao_opera(ctx):
    _, cliente, m = ctx
    c = cliente(3)
    assert c.get("/api/svc/status").status_code == 200
    assert c.get("/api/svc/ssh/logs").status_code == 200
    assert c.post("/api/svc/vsftpd/acao", json={"servidor": "debian", "acao": "restart"}).status_code == 403
    assert not [x for x in m.chamadas if x[0] == "acao"]


def test_operador_reinicia_no_escopo(ctx):
    _, cliente, m = ctx
    r = cliente(2).post("/api/svc/vsftpd/acao", json={"servidor": "debian", "acao": "restart"})
    assert r.status_code == 200 and r.get_json()["estado"] == "concluida"


def test_operador_fora_do_escopo(ctx, monkeypatch):
    _, cliente, m = ctx
    monkeypatch.setenv("ESCOPO_OPERADOR", "outro-servidor")
    r = cliente(2).post("/api/svc/vsftpd/acao", json={"servidor": "debian", "acao": "restart"})
    assert r.status_code == 403 and r.get_json()["erro"] == "fora_do_escopo"


def test_servidor_desconhecido(ctx):
    _, cliente, _ = ctx
    r = cliente(1).post("/api/svc/vsftpd/acao", json={"servidor": "ubuntu", "acao": "restart"})
    assert r.status_code == 404


def test_operador_nao_para_ssh_nem_configura(ctx):
    _, cliente, m = ctx
    c = cliente(2)
    assert c.post("/api/svc/ssh/acao", json={"servidor": "debian", "acao": "stop"}).status_code == 403
    assert c.put("/api/svc/ssh/config", json={"servidor": "debian", "valor": 3}).status_code == 403
    assert m.estado["ssh"] == "ativo"


def test_admin_para_ssh_arma_recuperacao(ctx):
    _, cliente, m = ctx
    r = cliente(1).post("/api/svc/ssh/acao", json={"servidor": "debian", "acao": "stop"})
    j = r.get_json()
    assert r.status_code == 200 and j["estado"] == "concluida" and "Recuperação armada" in j["mensagem"]
    r = cliente(1).post("/api/svc/ssh/acao", json={"servidor": "debian", "acao": "start"})
    assert r.get_json()["estado"] == "concluida" and m.estado["ssh"] == "ativo"


def test_servico_e_acao_fora_da_lista(ctx):
    _, cliente, _ = ctx
    c = cliente(1)
    assert c.post("/api/svc/nginx/acao", json={"servidor": "debian", "acao": "restart"}).status_code == 404
    assert c.post("/api/svc/ssh/acao", json={"servidor": "debian", "acao": "reboot"}).status_code == 400


def test_idempotencia(ctx):
    _, cliente, m = ctx
    c = cliente(1)
    h = {"Idempotency-Key": "k-1"}
    a = c.post("/api/svc/apache2/acao", json={"servidor": "debian", "acao": "restart"}, headers=h).get_json()
    b = c.post("/api/svc/apache2/acao", json={"servidor": "debian", "acao": "restart"}, headers=h).get_json()
    assert a["tarefa"] == b["tarefa"] and b.get("repetida")
    assert len([x for x in m.chamadas if x[0] == "acao"]) == 1


def test_timeout_vira_desconhecido(ctx):
    _, cliente, m = ctx
    m.timeout = True
    r = cliente(1).post("/api/svc/dovecot/acao", json={"servidor": "debian", "acao": "restart"})
    assert r.status_code == 504 and r.get_json()["estado"] == "desconhecido"


def test_verificacao_posterior_nao_confirma(ctx, monkeypatch):
    _, cliente, m = ctx
    real = m.executor

    def exec_sem_efeito(*a, **k):
        if a[0] == "acao":
            return {"ok": True, "duracao_ms": 1}
        return real(*a, **k)
    monkeypatch.setattr(S, "_executor", exec_sem_efeito)
    m.estado["postfix"] = "falha"
    r = cliente(1).post("/api/svc/postfix/acao", json={"servidor": "debian", "acao": "start"})
    assert r.get_json()["estado"] == "desconhecido"


def test_config_valida_faixa(ctx):
    _, cliente, m = ctx
    c = cliente(1)
    assert c.put("/api/svc/ssh/config", json={"servidor": "debian", "valor": 50}).status_code == 422
    assert c.put("/api/svc/ssh/config", json={"servidor": "debian", "valor": "3; rm -rf /"}).status_code == 422
    assert not [x for x in m.chamadas if x[:3] == ("config", "ssh", "aplicar")]


def test_config_versiona_e_restaura(ctx):
    _, cliente, m = ctx
    c = cliente(1)
    r = c.put("/api/svc/ssh/config", json={"servidor": "debian", "valor": 3})
    assert r.status_code == 200 and r.get_json()["versao"] == 2 and m.valores["ssh"] == 3
    v = c.get("/api/svc/ssh/config").get_json()
    assert [x["valor"] for x in v["versoes"]] == [3, 6]
    r = c.post("/api/svc/ssh/config/restaurar", json={"servidor": "debian", "versao": 1})
    assert r.status_code == 200 and m.valores["ssh"] == 6 and r.get_json()["versao"] == 3


def test_config_recusada_mantem_versao(ctx):
    _, cliente, m = ctx
    m.recusar_validacao = True
    c = cliente(1)
    r = c.put("/api/svc/dovecot/config", json={"servidor": "debian", "valor": 20})
    assert r.status_code == 422 and r.get_json()["estado"] == "falha"
    assert [x["valor"] for x in c.get("/api/svc/dovecot/config").get_json()["versoes"]] == [10]


def test_apache_sem_config(ctx):
    _, cliente, _ = ctx
    assert cliente(1).get("/api/svc/apache2/config").status_code == 404


def test_filtro_de_log_validado(ctx):
    _, cliente, m = ctx
    c = cliente(3)
    assert c.get("/api/svc/ssh/logs", query_string={"filtro": "$(id)"}).status_code == 400
    assert c.get("/api/svc/ssh/logs", query_string={"filtro": "Accepted publickey"}).status_code == 200
