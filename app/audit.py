"""Auditoria persistente, limite de tentativas de login e consulta da trilha."""
import json
import re
import time
import uuid
from datetime import timedelta

from flask import Blueprint, flash, g, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.db import db
from app.models import AuditEvent, agora

audit_bp = Blueprint("audit", __name__)

IGNORAR_EXATOS = {"/api/metrics", "/api/dns/status", "/api/dhcp/status", "/api/dhcp/leases", "/api/lab/status", "/api/lab/capacity", "/api/gw/status", "/api/gw/metrics", "/api/svc/status"}  # polling frequente do painel
GET_AUDITADOS = ("/api/audit", "/api/ftp/download", "/api/ftp/verify", "/api/mailbox/message",
                 "/api/dns", "/api/dhcp", "/api/labs", "/api/lab/instances/", "/api/gw/consumers", "/api/svc/")
LIMITE_FALHAS = 5
JANELA = timedelta(minutes=10)
SENSIVEL = re.compile(r"pass|senha|token|secret|key|chave", re.I)


def limpar(valor):
    """Remove segredos antes de gravar."""
    if isinstance(valor, dict):
        return {k: ("***" if SENSIVEL.search(str(k)) else limpar(v)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [limpar(v) for v in valor]
    if isinstance(valor, str) and len(valor) > 300:
        return valor[:300] + "..."
    return valor


def registrar(acao, recurso, resultado, status=None, usuario=None, perfil=None, detalhe=None):
    """Grava um evento. Modulos podem chamar direto; falha nao derruba a requisicao."""
    try:
        db.session.add(AuditEvent(
            correlation_id=g.get("correlation_id") or str(uuid.uuid4()),
            username=usuario, role=perfil, action=acao,
            resource=(recurso or "")[:120], result=resultado, http_status=status,
            source_ip=request.remote_addr,
            detail=json.dumps(limpar(detalhe or {}), ensure_ascii=False),
        ))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        print(f"ERRO DE AUDITORIA: {e}", flush=True)


def _excesso_de_falhas(usuario):
    filtros = [AuditEvent.source_ip == request.remote_addr]
    if usuario:
        filtros.append(AuditEvent.username == usuario)
    n = AuditEvent.query.filter(
        AuditEvent.action == "login", AuditEvent.result == "falha",
        AuditEvent.ts >= agora() - JANELA, or_(*filtros),
    ).count()
    return n >= LIMITE_FALHAS


def _antes():
    g.correlation_id = str(uuid.uuid4())
    g.inicio = time.monotonic()
    if request.endpoint == "static":
        return None
    g.usuario = current_user.username if current_user.is_authenticated else None
    g.perfil = current_user.role if current_user.is_authenticated else None
    if request.endpoint == "login" and request.method == "POST":
        tentativa = (request.form.get("username") or "")[:50]
        if _excesso_de_falhas(tentativa):
            g.auditado = True
            registrar("login", "sessao", "recusado", 429, usuario=tentativa or None,
                      detalhe={"motivo": "limite de tentativas"})
            flash("Muitas tentativas de login. Aguarde alguns minutos e tente novamente.")
            return render_template("login.html"), 429
    return None


def _depois(resp):
    try:
        resp.headers["X-Correlation-ID"] = g.get("correlation_id", "")
        if request.endpoint == "static" or request.path in IGNORAR_EXATOS or g.get("auditado"):
            return resp
        metodo, status = request.method, resp.status_code
        usuario, perfil = g.get("usuario"), g.get("perfil")
        if request.endpoint == "login" and metodo == "POST":
            usuario = (request.form.get("username") or "")[:50] or None
            perfil = current_user.role if current_user.is_authenticated else None
            resultado = "sucesso" if status in (301, 302, 303) else "falha"
            relevante = True
        else:
            if status in (401, 403, 429):
                resultado = "recusado"
            elif status >= 400:
                resultado = "falha"
            else:
                resultado = "sucesso"
            relevante = (
                status in (401, 403, 429)
                or (request.endpoint == "logout" and usuario)
                or (usuario and (metodo != "GET" or request.path.startswith(GET_AUDITADOS)))
            )
        if relevante:
            detalhe = {"metodo": metodo, "rota": request.path, "http": status,
                       "duracao_ms": int((time.monotonic() - g.get("inicio", time.monotonic())) * 1000)}
            detalhe.update(g.get("audit_detail") or {})
            registrar(request.endpoint or request.path, g.get("audit_resource") or request.path,
                      resultado, status, usuario, perfil, detalhe)
    except Exception as e:
        print(f"ERRO NO GANCHO DE AUDITORIA: {e}", flush=True)
    return resp


def init_audit(app):
    app.before_request(_antes)
    app.after_request(_depois)


def _data(nome):
    from datetime import datetime
    valor = request.args.get(nome)
    return datetime.fromisoformat(valor) if valor else None


@audit_bp.route("/api/audit")
@login_required
def api_audit():
    if current_user.role not in ("Admin", "Operador"):
        return jsonify({"error": f"Acesso negado: o seu perfil ({current_user.role}) não pode consultar a auditoria."}), 403
    try:
        pagina = max(int(request.args.get("pagina", 1)), 1)
        por_pagina = min(max(int(request.args.get("por_pagina", 25)), 1), 100)
        desde, ate = _data("desde"), _data("ate")
    except ValueError:
        return jsonify({"error": "Parâmetro inválido (pagina, por_pagina, desde ou ate)."}), 400

    q = AuditEvent.query
    if current_user.role == "Operador":  # operador ve apenas as proprias acoes
        q = q.filter(AuditEvent.username == current_user.username)
    elif request.args.get("usuario"):
        q = q.filter(AuditEvent.username == request.args["usuario"])
    if request.args.get("acao"):
        q = q.filter(AuditEvent.action == request.args["acao"])
    if request.args.get("resultado"):
        q = q.filter(AuditEvent.result == request.args["resultado"])
    if desde:
        q = q.filter(AuditEvent.ts >= desde)
    if ate:
        q = q.filter(AuditEvent.ts <= ate)

    total = q.count()
    itens = q.order_by(AuditEvent.id.desc()).offset((pagina - 1) * por_pagina).limit(por_pagina).all()
    return jsonify({
        "total": total, "pagina": pagina, "por_pagina": por_pagina,
        "itens": [{
            "id": e.id, "ts": e.ts.isoformat() + "Z", "correlacao": e.correlation_id,
            "usuario": e.username, "perfil": e.role, "acao": e.action, "recurso": e.resource,
            "resultado": e.result, "http": e.http_status, "origem": e.source_ip,
            "detalhe": json.loads(e.detail or "{}"),
        } for e in itens],
    })
