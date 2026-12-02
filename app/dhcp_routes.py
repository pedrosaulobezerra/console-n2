"""API de DHCP do console (/api/dhcp/...)."""
import json

from flask import Blueprint, jsonify, request
from flask_login import current_user

from app import dhcp_service as dhcp
from app.db import db
from app.dns_routes import ALTERAR, LER, RESTAURAR, _chave, papeis
from app.dns_service import resumo_tarefa
from app.models import ConfigVersion, DhcpReservation, Task, agora

dhcp_bp = Blueprint("dhcp", __name__)


def _reg(r):
    return {"id": r.id, "mac": r.mac, "ip": r.ip, "hostname": r.hostname or "",
            "atualizado_em": r.updated_at.isoformat() + "Z"}


def _versoes():
    return ConfigVersion.query.filter_by(service="dhcp", scope=dhcp.ESCOPO)


@dhcp_bp.route("/api/dhcp/status")
@papeis(*LER)
def api_status():
    dhcp.garantir_semente()
    return jsonify(dhcp.estado_servico())


@dhcp_bp.route("/api/dhcp/leases")
@papeis(*LER)
def api_concessoes():
    itens = dhcp.concessoes()
    if itens is None:
        return jsonify({"error": "Indisponível: não foi possível ler as concessões do Kea."}), 503
    reservas = {r.mac: r.ip for r in DhcpReservation.query.all()}
    for i in itens:
        i["reservada"] = reservas.get(i["mac"]) == i["ip"]
    return jsonify({"itens": itens, "servidor_dhcp": dhcp.SERVIDOR_IP,
                    "origem": "arquivo de concessões do Kea, lido por um comando restrito do servidor",
                    "coletado_em": agora().isoformat() + "Z"})


@dhcp_bp.route("/api/dhcp/reservations")
@papeis(*LER)
def api_listar():
    dhcp.garantir_semente()
    regs = DhcpReservation.query.order_by(DhcpReservation.id).all()
    return jsonify({"itens": [_reg(r) for r in regs]})


@dhcp_bp.route("/api/dhcp/reservations", methods=["POST"])
@papeis(*ALTERAR)
def api_criar():
    dhcp.garantir_semente()
    d = request.get_json(silent=True) or {}
    dados, erro = dhcp.validar(d.get("mac"), d.get("ip"), d.get("hostname"))
    if erro:
        return jsonify({"error": erro}), 422
    erro = dhcp.conflito(dados)
    if erro:
        return jsonify({"error": erro}), 409
    usuario = current_user.username

    def persistir():
        db.session.add(DhcpReservation(created_by=usuario, **dados))

    corpo, codigo = dhcp.executar(usuario, f"criar reserva {dados['mac']}",
                                  dhcp.estado_atual() + [dict(dados, id=None)], persistir, _chave())
    return jsonify(corpo), (201 if codigo == 200 else codigo)


@dhcp_bp.route("/api/dhcp/reservations/<int:rid>", methods=["PUT"])
@papeis(*ALTERAR)
def api_alterar(rid):
    reg = db.session.get(DhcpReservation, rid)
    if not reg:
        return jsonify({"error": "Reserva não encontrada."}), 404
    d = request.get_json(silent=True) or {}
    dados, erro = dhcp.validar(d.get("mac", reg.mac), d.get("ip", reg.ip), d.get("hostname", reg.hostname))
    if erro:
        return jsonify({"error": erro}), 422
    erro = dhcp.conflito(dados, ignorar_id=rid)
    if erro:
        return jsonify({"error": erro}), 409
    usuario = current_user.username
    novo = [dict(dados, id=rid) if r["id"] == rid else r for r in dhcp.estado_atual()]

    def persistir():
        reg.mac, reg.ip, reg.hostname = dados["mac"], dados["ip"], dados["hostname"]

    corpo, codigo = dhcp.executar(usuario, f"alterar reserva {dados['mac']}", novo, persistir, _chave())
    return jsonify(corpo), codigo


@dhcp_bp.route("/api/dhcp/reservations/<int:rid>", methods=["DELETE"])
@papeis(*ALTERAR)
def api_remover(rid):
    reg = db.session.get(DhcpReservation, rid)
    if not reg:
        return jsonify({"error": "Reserva não encontrada."}), 404
    mac, usuario = reg.mac, current_user.username
    novo = [r for r in dhcp.estado_atual() if r["id"] != rid]

    def persistir():
        db.session.delete(reg)

    corpo, codigo = dhcp.executar(usuario, f"remover reserva {mac}", novo, persistir, _chave())
    return jsonify(corpo), codigo


@dhcp_bp.route("/api/dhcp/config")
@papeis(*LER)
def api_config():
    dhcp.garantir_semente()
    v = _versoes().order_by(ConfigVersion.version.desc()).first()
    return jsonify({"versao": v.version, "aplicada_em": v.created_at.isoformat() + "Z",
                    "por": v.created_by, "nota": v.note, "resumo": dhcp.resumo(), "conteudo": v.content})


@dhcp_bp.route("/api/dhcp/versions")
@papeis(*LER)
def api_versoes():
    dhcp.garantir_semente()
    vs = _versoes().order_by(ConfigVersion.version.desc()).limit(50).all()
    return jsonify({"itens": [{"versao": v.version, "criado_por": v.created_by, "nota": v.note,
                               "tarefa": v.task_id, "criado_em": v.created_at.isoformat() + "Z"} for v in vs]})


@dhcp_bp.route("/api/dhcp/restore", methods=["POST"])
@papeis(*RESTAURAR)
def api_restaurar():
    dhcp.garantir_semente()
    d = request.get_json(silent=True) or {}
    try:
        versao = int(d.get("versao"))
    except (TypeError, ValueError):
        return jsonify({"error": "Informe o número da versão."}), 422
    v = _versoes().filter_by(version=versao).first()
    if not v:
        return jsonify({"error": "Versão não encontrada."}), 404
    antigos = json.loads(v.snapshot)
    usuario = current_user.username

    def persistir():
        DhcpReservation.query.delete()
        for r in antigos:
            db.session.add(DhcpReservation(created_by=usuario, mac=r["mac"], ip=r["ip"], hostname=r["hostname"]))

    corpo, codigo = dhcp.executar(usuario, f"restauração da versão {versao}",
                                  [dict(r, id=None) for r in antigos], persistir, _chave())
    return jsonify(corpo), codigo


@dhcp_bp.route("/api/dhcp/logs")
@papeis(*LER)
def api_logs():
    try:
        pagina = max(int(request.args.get("pagina", 1)), 1)
        por = min(max(int(request.args.get("por_pagina", 25)), 1), 100)
    except ValueError:
        return jsonify({"error": "Parâmetro inválido (pagina ou por_pagina)."}), 422
    filtro = (request.args.get("filtro") or "").strip()
    if filtro and not dhcp.RE_FILTRO.match(filtro):
        return jsonify({"error": "Filtro inválido (letras, números e . _ : / - até 40 caracteres)."}), 422
    dados = dhcp.ler("log", str(pagina), str(por), *([filtro] if filtro else []))
    if dados is None:
        return jsonify({"error": "Indisponível: não foi possível ler o log do Kea."}), 503
    return jsonify(dados)


@dhcp_bp.route("/api/dhcp/tasks")
@papeis(*ALTERAR)
def api_tarefas():
    q = Task.query.filter_by(kind="dhcp.apply")
    if current_user.role == "Operador":
        q = q.filter_by(requested_by=current_user.username)
    return jsonify({"itens": [resumo_tarefa(t, current_user.role == "Admin")
                              for t in q.order_by(Task.id.desc()).limit(20).all()]})


@dhcp_bp.route("/api/dhcp/tasks/<int:tid>")
@papeis(*ALTERAR)
def api_tarefa(tid):
    t = db.session.get(Task, tid)
    if not t or t.kind != "dhcp.apply" or (current_user.role == "Operador" and t.requested_by != current_user.username):
        return jsonify({"error": "Tarefa não encontrada."}), 404
    return jsonify(resumo_tarefa(t, current_user.role == "Admin"))
