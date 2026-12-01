"""API de DNS do console (/api/dns/...)."""
import functools
import json

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from app import dns_service as dns
from app.db import db
from app.models import ConfigVersion, DnsRecord, Task

dns_bp = Blueprint("dns", __name__)
LER = ("Admin", "Operador", "Leitor")
ALTERAR = ("Admin", "Operador")  # registros: tarefas permitidas ao operador
RESTAURAR = ("Admin",)           # restauracao de versao: so administrador


def papeis(*perfis):
    def deco(f):
        @functools.wraps(f)
        def w(*a, **k):
            if current_user.role not in perfis:
                return jsonify({"error": f"Acesso negado: o seu perfil ({current_user.role}) não tem permissão para esta ação."}), 403
            return f(*a, **k)
        return login_required(w)
    return deco


def _chave():
    return (request.headers.get("Idempotency-Key") or "")[:64] or None


def _reg(r):
    return {"id": r.id, "zona": r.zone, "nome": r.name, "tipo": r.rtype, "valor": r.value,
            "ttl": r.ttl, "prioridade": r.priority,
            "protegido": (r.zone, r.name, r.rtype) in dns.PROTEGIDOS,
            "atualizado_em": r.updated_at.isoformat() + "Z"}


def _dados(r):
    return {"zone": r.zone, "name": r.name, "rtype": r.rtype, "value": r.value, "ttl": r.ttl, "priority": r.priority}


@dns_bp.route("/api/dns/status")
@papeis(*LER)
def api_status():
    dns.garantir_semente()
    return jsonify(dns.estado_servico())


@dns_bp.route("/api/dns/records")
@papeis(*LER)
def api_listar():
    dns.garantir_semente()
    zona = request.args.get("zona", dns.ZONA_PADRAO)
    if zona not in dns.TIPOS_ZONA:
        return jsonify({"error": "Zona não gerenciada."}), 404
    regs = DnsRecord.query.filter_by(zone=zona).order_by(DnsRecord.rtype, DnsRecord.name).all()
    return jsonify({"zona": zona, "itens": [_reg(r) for r in regs]})


@dns_bp.route("/api/dns/records", methods=["POST"])
@papeis(*ALTERAR)
def api_criar():
    dns.garantir_semente()
    d = request.get_json(silent=True) or {}
    dados, erro = dns.validar(d.get("zona", dns.ZONA_PADRAO), d.get("nome"), d.get("tipo"),
                              d.get("valor"), d.get("ttl"), d.get("prioridade"))
    if erro:
        return jsonify({"error": erro}), 422
    erro = dns.conflito(dados)
    if erro:
        return jsonify({"error": erro}), 409
    usuario = current_user.username

    def persistir():
        db.session.add(DnsRecord(created_by=usuario, **dados))

    corpo, codigo = dns.executar(
        dados["zone"], usuario, f"criar {dados['rtype']} {dados['name']}",
        dns.estado_atual(dados["zone"]) + [dict(dados, id=None)], persistir, _chave(),
        {"registro": dados, "presente": True})
    return jsonify(corpo), (201 if codigo == 200 else codigo)


@dns_bp.route("/api/dns/records/<int:rid>", methods=["PUT"])
@papeis(*ALTERAR)
def api_alterar(rid):
    reg = db.session.get(DnsRecord, rid)
    if not reg:
        return jsonify({"error": "Registro não encontrado."}), 404
    if (reg.zone, reg.name, reg.rtype) in dns.PROTEGIDOS:
        return jsonify({"error": "Registro protegido: é o destino do NS da zona."}), 403
    d = request.get_json(silent=True) or {}
    dados, erro = dns.validar(reg.zone, d.get("nome", reg.name), d.get("tipo", reg.rtype),
                              d.get("valor", reg.value), d.get("ttl", reg.ttl), d.get("prioridade", reg.priority))
    if erro:
        return jsonify({"error": erro}), 422
    erro = dns.conflito(dados, ignorar_id=rid)
    if erro:
        return jsonify({"error": erro}), 409
    usuario, zona = current_user.username, reg.zone
    novo = [dict(dados, id=rid) if r["id"] == rid else r for r in dns.estado_atual(zona)]

    def persistir():
        for k in ("name", "rtype", "value", "ttl", "priority"):
            setattr(reg, k, dados[k])

    corpo, codigo = dns.executar(zona, usuario, f"alterar {dados['rtype']} {dados['name']}",
                                 novo, persistir, _chave(), {"registro": dados, "presente": True})
    return jsonify(corpo), codigo


@dns_bp.route("/api/dns/records/<int:rid>", methods=["DELETE"])
@papeis(*ALTERAR)
def api_remover(rid):
    reg = db.session.get(DnsRecord, rid)
    if not reg:
        return jsonify({"error": "Registro não encontrado."}), 404
    if (reg.zone, reg.name, reg.rtype) in dns.PROTEGIDOS:
        return jsonify({"error": "Registro protegido: é o destino do NS da zona."}), 403
    dados, zona, usuario = _dados(reg), reg.zone, current_user.username
    novo = [r for r in dns.estado_atual(zona) if r["id"] != rid]

    def persistir():
        db.session.delete(reg)

    corpo, codigo = dns.executar(zona, usuario, f"remover {dados['rtype']} {dados['name']}",
                                 novo, persistir, _chave(), {"registro": dados, "presente": False})
    return jsonify(corpo), codigo


@dns_bp.route("/api/dns/versions")
@papeis(*LER)
def api_versoes():
    dns.garantir_semente()
    zona = request.args.get("zona", dns.ZONA_PADRAO)
    vs = ConfigVersion.query.filter_by(service="dns", scope=zona).order_by(ConfigVersion.version.desc()).limit(50).all()
    return jsonify({"zona": zona, "itens": [
        {"versao": v.version, "serial": v.serial, "criado_por": v.created_by, "nota": v.note,
         "tarefa": v.task_id, "criado_em": v.created_at.isoformat() + "Z"} for v in vs]})


@dns_bp.route("/api/dns/restore", methods=["POST"])
@papeis(*RESTAURAR)
def api_restaurar():
    dns.garantir_semente()
    d = request.get_json(silent=True) or {}
    zona = d.get("zona", dns.ZONA_PADRAO)
    try:
        versao = int(d.get("versao"))
    except (TypeError, ValueError):
        return jsonify({"error": "Informe o número da versão."}), 422
    v = ConfigVersion.query.filter_by(service="dns", scope=zona, version=versao).first()
    if not v:
        return jsonify({"error": "Versão não encontrada."}), 404
    antigos = json.loads(v.snapshot)
    usuario = current_user.username

    def persistir():
        DnsRecord.query.filter_by(zone=zona).delete()
        for r in antigos:
            db.session.add(DnsRecord(created_by=usuario, **{k: r[k] for k in ("zone", "name", "rtype", "value", "ttl", "priority")}))

    corpo, codigo = dns.executar(zona, usuario, f"restauração da versão {versao}",
                                 [dict(r, id=None) for r in antigos], persistir, _chave())
    return jsonify(corpo), codigo


@dns_bp.route("/api/dns/query")
@papeis(*LER)
def api_consulta():
    nome = (request.args.get("nome") or "").strip().lower().rstrip(".")
    tipo = (request.args.get("tipo") or "A").upper()
    if tipo not in ("A", "CNAME", "MX", "TXT", "PTR", "SOA", "NS") or not dns.RE_CONSULTA.match(nome):
        return jsonify({"error": "Consulta inválida (nome ou tipo)."}), 422
    return jsonify(dns.consultar(nome, tipo))


@dns_bp.route("/api/dns/tasks")
@papeis(*ALTERAR)
def api_tarefas():
    q = Task.query.filter_by(kind="dns.apply")
    if current_user.role == "Operador":
        q = q.filter_by(requested_by=current_user.username)
    return jsonify({"itens": [dns.resumo_tarefa(t, current_user.role == "Admin")
                              for t in q.order_by(Task.id.desc()).limit(20).all()]})


@dns_bp.route("/api/dns/tasks/<int:tid>")
@papeis(*ALTERAR)
def api_tarefa(tid):
    t = db.session.get(Task, tid)
    if not t or t.kind != "dns.apply" or (current_user.role == "Operador" and t.requested_by != current_user.username):
        return jsonify({"error": "Tarefa não encontrada."}), 404
    return jsonify(dns.resumo_tarefa(t, current_user.role == "Admin"))
