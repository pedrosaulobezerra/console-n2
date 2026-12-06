"""API REST do laboratorio virtual: /api/lab/...

Perfis aplicados aqui no backend:
  Admin    -> ve e opera todas as instancias, cotas, reconciliacao e orfas
  Operador -> cria e opera so as proprias
  Leitor   -> le catalogo, capacidade e as proprias instancias; nao cria
Instancia de outro usuario responde 404 (nao revela que existe).
A senha da instancia so sai em /connection, para o dono, em "disponivel".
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
from app import lab_models as M
from app import lab_service as S
from app.lab_agent_client import AgentError, LabAgentClient

log = logging.getLogger("console.lab.api")

lab_bp = Blueprint("lab", __name__, url_prefix="/api/lab")

_schema_lock = threading.Lock()
_schema_ok = False


def ensure_schema():
    global _schema_ok
    if _schema_ok:
        return
    with _schema_lock:
        if _schema_ok:
            return
        # O main.py tambem pode chamar db.create_all() ao mesmo tempo que o worker:
        # se outro caminho criou a tabela no meio, tenta de novo (agora ela ja existe).
        for tentativa in range(3):
            try:
                db.create_all()  # so cria tabelas que faltam
                with db.engine.begin() as conn:
                    M.create_triggers(conn)
                S.seed_defaults()
                break
            except (OperationalError, IntegrityError) as e:
                db.session.rollback()
                if tentativa == 2:
                    raise
                log.info("lab: preparo das tabelas concorreu com outro caminho (%s); repetindo",
                         str(e.orig).splitlines()[0][:80])
                time.sleep(0.5)
        _schema_ok = True


def _rt() -> S.Runtime:
    return current_app.extensions["lab"]


def _err(e):
    return jsonify(e.to_dict()), e.status


@lab_bp.errorhandler(S.LabError)
def _lab_error(e):
    return _err(e)


@lab_bp.errorhandler(AgentError)
def _agent_error(e):
    return jsonify(e.to_dict()), e.status


@lab_bp.before_request
def _guard():
    if not current_user or not current_user.is_authenticated:
        return jsonify({"erro": "nao_autenticado", "mensagem": "faca login"}), 401
    ensure_schema()
    return None


def _role():
    return S.user_role(current_user)


def _uid():
    return S.user_id(current_user)


def _require(*roles):
    if _role() not in roles:
        raise S.LabError(403, "sem_permissao", "seu perfil nao permite esta operacao")


def _get_visible(inst_id: int) -> M.LabInstance:
    inst = db.session.get(M.LabInstance, inst_id)
    if not inst or (_role() != S.ADMIN and inst.owner_id != _uid()):
        raise S.LabError(404, "nao_encontrada", "instancia nao encontrada")
    return inst


def _idem():
    return S.check_idem_key(request.headers.get("Idempotency-Key"))


def _json_body() -> dict:
    if request.content_length and request.content_length > 4096:
        raise S.LabError(400, "entrada_invalida", "corpo grande demais")
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise S.LabError(400, "entrada_invalida", "corpo deve ser um objeto JSON")
    return body


# ------------------------------------------------------------------ leitura
@lab_bp.get("/status")
def status():
    rt = _rt()
    agente = {"url": rt.agent.base_url, "alcancavel": False}
    try:
        h = rt.agent.health()
        agente.update(alcancavel=True, versao=h.get("versao"), horario=h.get("horario"))
    except AgentError as e:
        agente["erro"] = e.codigo
    hb = rt.status.get("worker_heartbeat")
    return jsonify({"agente": agente, "worker": rt.status.get("worker", "nao iniciado"),
                    "worker_ultimo_ciclo_s": round(time.time() - hb, 1) if hb else None,
                    "reconciliacao": rt.status.get("reconciliacao")})


@lab_bp.get("/catalog")
def catalog():
    imagens = [i.to_dict() for i in M.LabImage.query.filter_by(ativa=True).all()]
    perfis = [p.to_dict() for p in M.LabProfile.query.filter_by(ativo=True).order_by(M.LabProfile.memoria_mb)]
    host = None
    try:
        host = {i["id"]: i.get("base", {}) for i in _rt().agent.images().get("imagens", [])}
    except AgentError as e:
        host = {"erro": e.codigo}
    for i in imagens:
        b = host.get(i["codigo"]) if isinstance(host, dict) else None
        i["no_host"] = ({"existe": b.get("existe"), "snapshot_presente": b.get("snapshot_presente")}
                        if isinstance(b, dict) else None)
    return jsonify({"imagens": imagens, "perfis": perfis, "erro_agente": host.get("erro") if host else None})


@lab_bp.get("/capacity")
def capacity():
    return jsonify(S.capacity_view(_rt(), _uid()))


@lab_bp.get("/instances")
def list_instances():
    q = M.LabInstance.query
    if _role() != S.ADMIN or request.args.get("minhas") == "1":
        q = q.filter_by(owner_id=_uid())
    if request.args.get("historico") != "1":
        q = q.filter(M.LabInstance.estado != M.EXCLUIDA)
    items = [i.to_dict() for i in q.order_by(M.LabInstance.id.desc()).limit(200)]
    return jsonify({"instancias": items, "papel": _role()})


@lab_bp.get("/instances/<int:inst_id>")
def get_instance(inst_id):
    inst = _get_visible(inst_id)
    d = inst.to_dict()
    d["tarefas"] = [t.to_dict() for t in M.LabTask.query.filter_by(instance_id=inst.id)
                    .order_by(M.LabTask.id.desc()).limit(20)]
    d["eventos"] = [e.to_dict() for e in M.LabEvent.query.filter_by(instance_id=inst.id)
                    .order_by(M.LabEvent.id.desc()).limit(50)]
    return jsonify(d)


@lab_bp.get("/instances/<int:inst_id>/connection")
def connection(inst_id):
    inst = _get_visible(inst_id)
    if inst.owner_id != _uid():
        raise S.LabError(403, "sem_permissao", "so o dono recebe os dados de conexao")
    data = S.connection_data(inst)
    S.event("conexao_lida", inst, S.user_name(current_user), detalhe=f"ip={inst.ip}")
    db.session.commit()
    resp = jsonify(data)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@lab_bp.get("/tasks")
def tasks():
    q = M.LabTask.query
    inst_id = request.args.get("instance", type=int)
    if inst_id:
        q = q.filter_by(instance_id=_get_visible(inst_id).id)
    elif _role() != S.ADMIN:
        own = db.session.query(M.LabInstance.id).filter_by(owner_id=_uid())
        q = q.filter(M.LabTask.instance_id.in_(own))
    return jsonify({"tarefas": [t.to_dict() for t in q.order_by(M.LabTask.id.desc()).limit(100)]})


# ------------------------------------------------------------------ escrita
@lab_bp.post("/instances")
def create_instance():
    _require(S.ADMIN, S.OPERADOR)
    body = _json_body()
    status, inst, task = S.create_instance(_rt(), current_user, body.get("perfil"), body.get("imagem"), _idem())
    return jsonify({"instancia": inst.to_dict(), "tarefa": task.to_dict() if task else None,
                    "repeticao": status == 200}), status


def _operation(inst_id, tipo):
    _require(S.ADMIN, S.OPERADOR)
    inst = _get_visible(inst_id)
    status, task = S.request_operation(_rt(), current_user, inst, tipo, _idem())
    return jsonify({"instancia": inst.to_dict(), "tarefa": task.to_dict() if task else None,
                    "repeticao": status == 200}), status


@lab_bp.post("/instances/<int:inst_id>/start")
def start(inst_id):
    return _operation(inst_id, "ligar")


@lab_bp.post("/instances/<int:inst_id>/stop")
def stop(inst_id):
    return _operation(inst_id, "desligar")


@lab_bp.post("/instances/<int:inst_id>/password")
def reset_password(inst_id):
    """Gera uma senha nova (so o dono). Reinicia o xrdp da instancia: sessoes abertas caem."""
    _require(S.ADMIN, S.OPERADOR)
    inst = _get_visible(inst_id)
    if inst.owner_id != _uid():
        raise S.LabError(403, "sem_permissao", "so o dono redefine a senha")
    return _operation(inst_id, "senha")


@lab_bp.delete("/instances/<int:inst_id>")
def delete(inst_id):
    return _operation(inst_id, "excluir")


# ------------------------------------------------------------------ admin
@lab_bp.get("/quotas")
def quotas():
    _require(S.ADMIN)
    rows = [{"user_id": q.user_id, "max_instancias": q.max_instancias, "max_vcpus": q.max_vcpus,
             "max_memoria_mb": q.max_memoria_mb, "uso": S.usage(q.user_id), "atualizada_por": q.atualizada_por}
            for q in M.LabQuota.query.order_by(M.LabQuota.user_id)]
    cap = db.session.get(M.LabCapacity, 1)
    return jsonify({"padrao": S.DEFAULT_QUOTA, "cotas": rows,
                    "capacidade": {"instancias": cap.instancias, "vcpus": cap.vcpus, "memoria_mb": cap.memoria_mb}})


@lab_bp.put("/quotas/<int:uid>")
def put_quota(uid):
    _require(S.ADMIN)
    body = _json_body()
    vals = {}
    for k, lo, hi in (("max_instancias", 0, 10), ("max_vcpus", 0, 16), ("max_memoria_mb", 0, 65536)):
        v = body.get(k)
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise S.LabError(400, "entrada_invalida", f"{k} deve ser inteiro entre {lo} e {hi}")
        vals[k] = v
    q = M.LabQuota.query.filter_by(user_id=uid).first() or M.LabQuota(user_id=uid)
    for k, v in vals.items():
        setattr(q, k, v)
    q.atualizada_por = S.user_name(current_user)
    db.session.add(q)
    S.event("cota_alterada", None, q.atualizada_por, detalhe=f"user_id={uid} {vals}")
    db.session.commit()
    return jsonify({"user_id": uid, **vals})


@lab_bp.put("/capacity")
def put_capacity():
    """Admin ajusta a capacidade reservavel do host (nao afeta reservas ja feitas)."""
    _require(S.ADMIN)
    body = _json_body()
    vals = {}
    for k, lo, hi in (("instancias", 0, 10), ("vcpus", 0, 32), ("memoria_mb", 0, 131072)):
        v = body.get(k)
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise S.LabError(400, "entrada_invalida", f"{k} deve ser inteiro entre {lo} e {hi}")
        vals[k] = v
    with S.STATE_LOCK:
        cap = db.session.get(M.LabCapacity, 1)
        antes = {"instancias": cap.instancias, "vcpus": cap.vcpus, "memoria_mb": cap.memoria_mb}
        for k, v in vals.items():
            setattr(cap, k, v)
        S.event("capacidade_alterada", None, S.user_name(current_user), detalhe=f"{antes} -> {vals}")
        db.session.commit()
    return jsonify({"capacidade": vals, "anterior": antes})


@lab_bp.post("/reconcile")
def reconcile_now():
    _require(S.ADMIN)
    return jsonify(S.reconcile(_rt()))


@lab_bp.delete("/orphans/<nome>")
def delete_orphan(nome):
    _require(S.ADMIN)
    if not S.re.fullmatch(r"lab-[a-z0-9-]{1,30}", nome):
        raise S.LabError(400, "entrada_invalida", "nome invalido")
    return jsonify(S.delete_orphan(_rt(), nome, S.user_name(current_user)))


# ------------------------------------------------------------------ integracao com o main.py
def init_lab(app, runtime: S.Runtime | None = None, start_worker: bool | None = None):
    """Chamar uma vez no main.py, depois de registrar os outros blueprints."""
    if runtime is None:
        db_url = os.environ.get("DATABASE_URL", "")
        lock_dir = os.environ.get("LAB_LOCK_DIR") or (
            os.path.dirname(db_url.replace("sqlite:///", "", 1)) if db_url.startswith("sqlite:///") else None)
        runtime = S.Runtime(agent=LabAgentClient(), lock_dir=lock_dir)
    app.extensions["lab"] = runtime
    app.register_blueprint(lab_bp)
    if start_worker is None:
        start_worker = os.environ.get("LAB_WORKER", "1") == "1" and not app.config.get("TESTING")
    if start_worker:
        from app.lab_worker import LabWorker
        app.extensions["lab_worker"] = LabWorker(app, runtime, ensure_schema)
        app.extensions["lab_worker"].start()
    return runtime
