"""Sessao, expiracao e CSRF do painel (etapa geral; prova T-SEG-02).

O que faz, em cada requisicao (depois do gancho de auditoria):
1. Expiracao: absoluta (SESSAO_ABSOLUTA_MIN, padrao 480 = 8 h desde o login) e por inatividade
   (SESSAO_INATIVIDADE_MIN, padrao 30). Sessao vencida: logout, sessao apagada, evento na auditoria e
   401 JSON nas rotas /api (o painel volta ao login) ou redirecionamento ao login nas paginas.
   A acao pendente NAO e executada, porque a recusa acontece antes da rota.
   O polling do painel nao conta como atividade: o navegador manda X-Ociosidade (segundos desde a ultima
   tecla/clique), e o servidor so considera "ultima atividade" = agora - X-Ociosidade.
   Clientes sem esse cabecalho (scripts de teste) contam como atividade a cada requisicao.
2. Logout revoga a sessao no servidor: o identificador (sid) vai para a tabela sessao_revogada, entao um
   cookie copiado antes do logout deixa de valer (o cookie do Flask e assinado, nao guardado no servidor).
3. CSRF: POST/PUT/PATCH/DELETE de usuario autenticado (e o POST do login) exigem o token da sessao no
   cabecalho X-CSRF-Token (fetch do painel) ou no campo csrf_token (formularios). Se o navegador mandar
   Origin/Referer, a origem tem de ser a do proprio painel. Falha = 403 (400 no login) e fica na auditoria.
   O token e trocado a cada login.
Os cookies HttpOnly/Secure/SameSite continuam em app/painel_https.py.
"""
import hmac
import os
import secrets
import time
import uuid
from urllib.parse import urlsplit

from flask import flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, logout_user, user_logged_in

from app.db import db

SEGUROS = {"GET", "HEAD", "OPTIONS"}
CABECALHO = "X-CSRF-Token"
CAMPO = "csrf_token"
_agora = time.time  # os testes trocam por um relogio controlado


def limites():
    """(inatividade_s, absoluta_s) lidos do ambiente (/etc/console-n2.env)."""
    inat = int(os.environ.get("SESSAO_INATIVIDADE_MIN", "30"))
    absoluta = int(os.environ.get("SESSAO_ABSOLUTA_MIN", "480"))
    return max(inat, 1) * 60, max(absoluta, 1) * 60


class SessaoRevogada(db.Model):
    __tablename__ = "sessao_revogada"
    sid = db.Column(db.String(64), primary_key=True)
    revogada_em = db.Column(db.Float, nullable=False)


def csrf_token():
    t = session.get("_csrf")
    if not t:
        t = secrets.token_urlsafe(32)
        session["_csrf"] = t
    return t


def _api():
    return request.path.startswith("/api/")


def _auditar(acao, resultado, status, detalhe):
    try:
        from app.audit import registrar
        registrar(acao, request.path, resultado, status, g.get("usuario"), g.get("perfil"), detalhe)
        g.auditado = True
    except Exception as e:  # auditoria nunca derruba a requisicao
        print(f"ERRO DE AUDITORIA (seguranca): {e}", flush=True)


def _normaliza(esquema, netloc):
    p = urlsplit(f"{esquema}://{netloc}")
    porta = p.port or {"http": 80, "https": 443}.get(esquema)
    return esquema, (p.hostname or "").lower(), porta


def mesma_origem(origem, esquema, host):
    """Origin/Referer x endereco que o painel atendeu (ja corrigido pelo ProxyFix). Porta padrao normalizada."""
    if not origem or origem == "null":
        return False
    p = urlsplit(origem)
    if not p.scheme or not p.netloc:
        return False
    return _normaliza(p.scheme, p.netloc) == _normaliza(esquema, host)


def _revogada(sid):
    try:
        return sid is not None and db.session.get(SessaoRevogada, sid) is not None
    except Exception as e:
        print(f"ERRO ao consultar sessao_revogada: {e}", flush=True)
        return False


def _encerrar(motivo):
    logout_user()
    session.clear()
    _auditar("sessao_expirada", "recusado", 401, {"motivo": motivo, "rota": request.path, "metodo": request.method})
    if _api():
        return jsonify({"erro": "sessao_expirada", "error": "Sessão expirada. Entre novamente."}), 401
    flash("Sua sessão expirou. Entre novamente.")
    return redirect(url_for("login"))


def _antes():
    if request.endpoint == "static":
        return None
    agora = _agora()
    if current_user.is_authenticated:
        inat, absoluta = limites()
        inicio, ultimo = session.get("_inicio"), session.get("_ultimo")
        if _revogada(session.get("_sid")):
            return _encerrar("sessao_revogada")
        if inicio is None or ultimo is None:  # sessao aberta antes desta versao: comeca a contar agora
            session["_inicio"] = session["_ultimo"] = agora
            session.setdefault("_sid", uuid.uuid4().hex)
        elif agora - inicio > absoluta:
            return _encerrar("expiracao_absoluta")
        elif agora - ultimo > inat:
            return _encerrar("inatividade")
        ocio = request.headers.get("X-Ociosidade")
        try:
            candidato = agora - max(int(ocio), 0) if ocio is not None else agora
        except ValueError:
            candidato = agora
        if candidato > session["_ultimo"]:
            session["_ultimo"] = candidato

    if request.method in SEGUROS:
        return None
    if not (current_user.is_authenticated or request.endpoint == "login"):
        return None  # sem sessao nao ha o que forjar; a rota responde 401
    origem = request.headers.get("Origin") or request.headers.get("Referer")
    if origem is not None and not mesma_origem(origem, request.scheme, request.host):
        return _recusar("origem_invalida", "Origem da requisição não permitida.")
    enviado = request.headers.get(CABECALHO) or request.form.get(CAMPO) or ""
    esperado = session.get("_csrf") or ""
    if not (enviado and esperado and hmac.compare_digest(enviado, esperado)):
        return _recusar("csrf_invalido", "Requisição recusada: token de segurança ausente ou inválido. Recarregue a página.")
    return None


def _recusar(codigo, mensagem):
    if request.endpoint == "login":
        _auditar("login", "recusado", 400, {"motivo": codigo})
        flash("Formulário expirado. Tente entrar novamente.")
        return render_template("login.html"), 400
    g.audit_detail = dict(g.get("audit_detail") or {}, motivo=codigo)
    return jsonify({"erro": codigo, "error": mensagem}), 403


def _ao_entrar(sender, user, **extra):
    agora = _agora()
    session["_csrf"] = secrets.token_urlsafe(32)  # token novo a cada login
    session["_sid"] = uuid.uuid4().hex
    session["_inicio"] = session["_ultimo"] = agora
    session.permanent = True  # cookie com validade = expiracao absoluta


def encerrar_sessao():
    """Chamado pela rota de logout: revoga o sid no servidor e apaga a sessao."""
    sid = session.get("_sid")
    if sid:
        try:
            agora = _agora()
            _, absoluta = limites()
            SessaoRevogada.query.filter(SessaoRevogada.revogada_em < agora - absoluta).delete()
            db.session.merge(SessaoRevogada(sid=sid, revogada_em=agora))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            print(f"ERRO ao revogar sessao: {e}", flush=True)
    logout_user()
    session.clear()


def _depois(resp):
    if _api() and "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _info_sessao():
    if not current_user.is_authenticated:
        return jsonify({"erro": "nao_autenticado"}), 401
    inat, absoluta = limites()
    return jsonify({
        "usuario": current_user.username, "perfil": current_user.role, "csrf": csrf_token(),
        "inatividade_min": inat // 60, "absoluta_min": absoluta // 60,
        "expira_inatividade_em": int(session["_ultimo"] + inat),
        "expira_absoluta_em": int(session["_inicio"] + absoluta),
    })


def _nao_autorizado():
    if _api():
        return jsonify({"erro": "nao_autenticado", "error": "Sessão expirada. Entre novamente."}), 401
    return redirect(url_for("login"))


def init_seguranca(app, login_manager):
    from datetime import timedelta
    _, absoluta = limites()
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=absoluta)
    app.config["SESSION_REFRESH_EACH_REQUEST"] = True
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.before_request(_antes)
    app.after_request(_depois)
    app.add_url_rule("/api/sessao", "api_sessao", _info_sessao)
    login_manager.unauthorized_handler(_nao_autorizado)
    user_logged_in.connect(_ao_entrar, app)
    with app.app_context():
        SessaoRevogada.__table__.create(db.engine, checkfirst=True)
    return app
