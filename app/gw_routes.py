"""API REST do Gateway de APIs: /api/gw/...

Perfis aplicados no backend:
  Admin    -> tudo: clientes de todos, planos, politica de falha, restaurar, reaplicar
  Operador -> cria e revoga os PROPRIOS clientes (planos padrao/alto/demo); le estado, metricas, log
  Leitor   -> le estado, metricas, planos, versoes e log (sem IP de origem); nao ve clientes
Cliente de outro usuario responde 404 (nao revela que existe). A chave so aparece na criacao.
"""
from __future__ import annotations

import logging
import os
import threading
import time

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user
from sqlalchemy.exc import IntegrityError, OperationalError

from app.db import db
from app import gw_models as M
from app import gw_service as S

log = logging.getLogger("console.gw.api")
gw_bp = Blueprint("gw", __name__, url_prefix="/api/gw")
_schema_lock = threading.Lock()
_schema_ok = False


def ensure_schema():
    global _schema_ok
    if _schema_ok:
        return
    with _schema_lock:
        if _schema_ok:
            return
        for tentativa in range(3):
            try:
                db.create_all()
                with db.engine.begin() as conn:
                    M.create_triggers(conn)
                S.seed_defaults()
                break
            except (OperationalError, IntegrityError):
                db.session.rollback()
                if tentativa == 2:
                    raise
                time.sleep(0.5)
        _schema_ok = True


def _rt() -> S.Runtime:
    return current_app.extensions["gw"]


@gw_bp.errorhandler(S.GwError)
def _erro(e):
    return jsonify(e.to_dict()), e.status


@gw_bp.before_request
def _guarda():
    if not current_user or not current_user.is_authenticated:
        return jsonify({"erro": "nao_autenticado", "mensagem": "faca login"}), 401
    ensure_schema()
    return None


def _papel():
    return S.user_role(current_user)


def _exigir(*papeis):
    if _papel() not in papeis:
        raise S.GwError(403, "sem_permissao", "seu perfil nao permite esta operacao")


def _corpo() -> dict:
    if request.content_length and request.content_length > 4096:
        raise S.GwError(400, "entrada_invalida", "corpo grande demais")
    b = request.get_json(silent=True)
    if b is None:
        b = {}
    if not isinstance(b, dict):
        raise S.GwError(400, "entrada_invalida", "corpo deve ser um objeto JSON")
    return b


def _resposta_tarefa(t, status=200, **extra):
    return jsonify({"tarefa": t.to_dict(), **extra}), status


@gw_bp.get("/status")
def status():
    return jsonify({**S.status(_rt()), "papel": _papel()})


@gw_bp.get("/metrics")
def metrics():
    try:
        janela = int(request.args.get("janela", "300"))
    except ValueError:
        raise S.GwError(400, "entrada_invalida", "janela em segundos")
    if not 10 <= janela <= 3600:
        raise S.GwError(400, "entrada_invalida", "janela entre 10 e 3600 s")
    rt = _rt()
    try:
        m = rt.read("metrics", janela)
        erro = None
    except S.GwError as e:
        m, erro = None, e.mensagem
    ctl = rt.ctl_estado()
    clientes = None
    if ctl and _papel() != S.LEITOR:
        meus = None if _papel() == S.ADMIN else {
            c.nome for c in db.session.query(M.GwConsumer).filter_by(owner_id=S.user_id(current_user), ativa=True)}
        clientes = {n: v for n, v in ctl.get("clientes", {}).items() if meus is None or n in meus}
    return jsonify({"janela_s": janela, "gateway": m, "erro_leitor": erro, "controlador_disponivel": bool(ctl),
                    "clientes": clientes, "por_replica_controlador": (ctl or {}).get("por_replica"),
                    "desatualizado": m is None})


@gw_bp.get("/routes")
def routes():
    return jsonify({"rotas": [
        {"rota": "GET /gw/health", "chave": False, "destino": "replica"},
        {"rota": "GET /gw/ca.crt", "chave": False, "destino": "replica"},
        {"rota": "GET /v1/eco?atraso_ms=N", "chave": True, "destino": "API 9101/9102"},
        {"rota": "GET /v1/servicos", "chave": True, "destino": "API 9101/9102"},
        {"rota": "GET /v1/inventario/dns", "chave": True, "destino": "API 9101/9102"},
        {"rota": "GET /v1/inventario/dhcp", "chave": True, "destino": "API 9101/9102"},
    ], "replicas": S.rn.REPLICAS})


@gw_bp.get("/plans")
def plans():
    return jsonify({"planos": [p.to_dict() for p in db.session.query(M.GwPlan).order_by(M.GwPlan.id)],
                    "so_admin": sorted(S.PLANOS_SO_ADMIN)})


@gw_bp.put("/plans/<nome>")
def plan_put(nome):
    _exigir(S.ADMIN)
    p, t = S.alterar_plano(_rt(), current_user, nome, _corpo())
    return _resposta_tarefa(t, plano=p.to_dict())


@gw_bp.get("/settings")
def settings():
    s = db.session.get(M.GwSetting, 1)
    return jsonify({"politica": s.politica, "politicas": list(S.rn.POLITICAS),
                    "atualizado_por": s.atualizado_por, "atualizado_em": M.iso(s.atualizado_em)})


@gw_bp.put("/settings")
def settings_put():
    _exigir(S.ADMIN)
    s, t = S.alterar_politica(_rt(), current_user, _corpo().get("politica"))
    return _resposta_tarefa(t, politica=s.politica)


@gw_bp.get("/consumers")
def consumers():
    _exigir(S.ADMIN, S.OPERADOR)
    q = db.session.query(M.GwConsumer)
    if _papel() != S.ADMIN:
        q = q.filter_by(owner_id=S.user_id(current_user))
    if request.args.get("historico") != "1":
        q = q.filter_by(ativa=True)
    return jsonify({"clientes": [c.to_dict() for c in q.order_by(M.GwConsumer.id.desc())], "papel": _papel()})


@gw_bp.post("/consumers")
def consumer_post():
    _exigir(S.ADMIN, S.OPERADOR)
    b = _corpo()
    idem = S.check_idem(request.headers.get("Idempotency-Key"))
    c, chave, repetido, t = S.criar_cliente(_rt(), current_user, b.get("nome"), b.get("plano"), idem)
    corpo = {"cliente": c.to_dict(), "repeticao": repetido, "tarefa": t.to_dict() if t else None}
    if chave:
        corpo["chave"] = chave
        corpo["aviso"] = "guarde a chave agora: ela nao sera mostrada de novo"
    else:
        corpo["aviso"] = "repeticao da mesma solicitacao: a chave so foi mostrada na primeira resposta"
    r = jsonify(corpo)
    r.status_code = 200 if repetido else 201
    r.headers["Cache-Control"] = "no-store"
    return r


@gw_bp.delete("/consumers/<int:cid>")
def consumer_delete(cid):
    _exigir(S.ADMIN, S.OPERADOR)
    c, t = S.revogar_cliente(_rt(), current_user, cid)
    return _resposta_tarefa(t, cliente=c.to_dict())


@gw_bp.get("/versions")
def versions():
    vs = db.session.query(M.GwVersion).order_by(M.GwVersion.numero.desc()).limit(30).all()
    return jsonify({"versoes": [v.to_dict() for v in vs]})


@gw_bp.post("/restore")
def restore():
    _exigir(S.ADMIN)
    _, t = S.restaurar(_rt(), current_user, _corpo().get("versao"))
    return _resposta_tarefa(t)


@gw_bp.post("/apply")
def reapply():
    _exigir(S.ADMIN)
    _, t = S.reaplicar(_rt(), current_user)
    return _resposta_tarefa(t)


@gw_bp.get("/logs")
def logs():
    try:
        pagina = max(1, int(request.args.get("pagina", "1")))
        por = min(100, max(5, int(request.args.get("por_pagina", "25"))))
    except ValueError:
        raise S.GwError(400, "entrada_invalida", "pagina e por_pagina inteiros")
    filtro = request.args.get("filtro", "")
    if not S.FILTRO_RE.match(filtro):
        raise S.GwError(400, "entrada_invalida", "filtro: ate 40 caracteres [A-Za-z0-9._:/-]")
    dados = _rt().read("log", pagina, por, *( [filtro] if filtro else []))
    if _papel() == S.LEITOR:
        for linha in dados.get("linhas", []):
            linha.pop("ip", None)
    return jsonify(dados)


@gw_bp.get("/tasks")
def tasks():
    q = db.session.query(M.GwTask)
    if _papel() != S.ADMIN:
        q = q.filter_by(user_id=S.user_id(current_user))
    return jsonify({"tarefas": [t.to_dict() for t in q.order_by(M.GwTask.id.desc()).limit(20)]})


@gw_bp.post("/inventario")
def inventario():
    _exigir(S.ADMIN, S.OPERADOR)
    return jsonify({"inventario": S.gravar_inventario(_rt())})


def _laco_inventario(app):
    time.sleep(10)
    while True:
        try:
            with app.app_context():
                ensure_schema()
                S.gravar_inventario(app.extensions["gw"])
                db.session.remove()
        except Exception as e:  # noqa: BLE001 - laco de fundo nao pode morrer
            log.warning("gw: inventario nao gravado: %s", e)
        time.sleep(60)


def init_gw(app, runtime: S.Runtime | None = None, inventario: bool | None = None):
    """Chamar uma vez no main.py, depois de init_lab(app)."""
    app.extensions["gw"] = runtime or S.Runtime()
    app.register_blueprint(gw_bp)
    if inventario is None:
        inventario = os.environ.get("GW_INVENTARIO_LOOP", "1") == "1" and not app.config.get("TESTING")
    if inventario:
        threading.Thread(target=_laco_inventario, args=(app,), daemon=True, name="gw-inventario").start()
    return app.extensions["gw"]
