"""API dos servicos da base: /api/svc/*  (contrato em docs/api-servicos.md)."""
from flask import Blueprint, jsonify, request
from flask_login import current_user

from app import svc_service as S

svc_bp = Blueprint("svc", __name__)
LEITURA = {"Admin", "Operador", "Leitor"}


def _papel():
    return (getattr(current_user, "role", "") or "").capitalize()


def _guarda(*papeis):
    if not current_user.is_authenticated:
        return jsonify({"erro": "nao_autenticado", "error": "Sessão expirada. Entre novamente."}), 401
    if papeis and _papel() not in papeis:
        return jsonify({"erro": "nao_autorizado",
                        "error": f"Acesso negado: o seu perfil ({_papel() or '?'}) não tem permissão para esta ação."}), 403
    return None


def _erro(e: S.SvcError):
    return jsonify({"erro": e.codigo, "error": e.mensagem}), e.status


def _servico(nome):
    if nome not in S.SERVICOS:
        raise S.SvcError(404, "servico_desconhecido", "Serviço não permitido neste console.")
    return nome


def _corpo():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise S.SvcError(400, "corpo_invalido", "Envie um objeto JSON.")
    return d


def _chave():
    k = (request.headers.get("Idempotency-Key") or "").strip()
    return k[:64] or None


@svc_bp.get("/api/svc/status")
def status():
    if (r := _guarda(*LEITURA)):
        return r
    return jsonify(S.status_geral())


@svc_bp.get("/api/svc/<nome>/logs")
def logs(nome):
    if (r := _guarda(*LEITURA)):
        return r
    try:
        _servico(nome)
        pagina = max(int(request.args.get("pagina", 1)), 1)
        por = min(max(int(request.args.get("por_pagina", 50)), 1), 200)
        return jsonify(S.logs(nome, pagina, por, (request.args.get("filtro") or "").strip()))
    except ValueError:
        return jsonify({"erro": "parametro_invalido", "error": "pagina e por_pagina devem ser números."}), 400
    except S.SvcError as e:
        return _erro(e)


@svc_bp.post("/api/svc/<nome>/acao")
def acao(nome):
    if (r := _guarda("Admin", "Operador")):
        return r
    try:
        _servico(nome)
        d = _corpo()
        verbo = d.get("acao")
        if verbo not in S.ACOES:
            raise S.SvcError(400, "acao_invalida", "Ação deve ser start, stop ou restart.")
        S.autorizar(current_user, d.get("servidor"), "operar", nome, verbo)
        corpo, codigo = S.operar(current_user, nome, verbo, _chave())
        return jsonify(corpo), codigo
    except S.SvcError as e:
        return _erro(e)


@svc_bp.get("/api/svc/<nome>/config")
def config(nome):
    if (r := _guarda(*LEITURA)):
        return r
    try:
        if _servico(nome) not in S.CONFIG:
            raise S.SvcError(404, "sem_configuracao", "Este serviço não tem configuração editável pelo painel.")
        return jsonify(S.ler_config(nome))
    except S.SvcError as e:
        return _erro(e)


@svc_bp.put("/api/svc/<nome>/config")
def config_put(nome):
    if (r := _guarda("Admin")):
        return r
    try:
        if _servico(nome) not in S.CONFIG:
            raise S.SvcError(404, "sem_configuracao", "Este serviço não tem configuração editável pelo painel.")
        d = _corpo()
        S.autorizar(current_user, d.get("servidor"), "configurar", nome)
        corpo, codigo = S.aplicar_config(current_user, nome, d.get("valor"), _chave())
        return jsonify(corpo), codigo
    except S.SvcError as e:
        return _erro(e)


@svc_bp.post("/api/svc/<nome>/config/restaurar")
def config_restaurar(nome):
    if (r := _guarda("Admin")):
        return r
    try:
        if _servico(nome) not in S.CONFIG:
            raise S.SvcError(404, "sem_configuracao", "Este serviço não tem configuração editável pelo painel.")
        d = _corpo()
        S.autorizar(current_user, d.get("servidor"), "configurar", nome)
        versao = d.get("versao")
        if not isinstance(versao, int) or isinstance(versao, bool) or versao < 1:
            raise S.SvcError(400, "versao_invalida", "Informe o número da versão.")
        corpo, codigo = S.restaurar_config(current_user, nome, versao, _chave())
        return jsonify(corpo), codigo
    except S.SvcError as e:
        return _erro(e)


@svc_bp.get("/api/svc/tarefas")
def tarefas():
    if (r := _guarda(*LEITURA)):
        return r
    admin = _papel() == "Admin"
    return jsonify({"itens": [S.resumo_tarefa(t, admin) for t in S.tarefas()]})


@svc_bp.get("/api/svc/ssh/operacoes")
def ssh_operacoes():
    if (r := _guarda(*LEITURA)):
        return r
    return jsonify({"operacoes": [{"id": k, "rotulo": v[0]} for k, v in S.OPERACOES_SSH.items()],
                    "alvo": S.SSH_ALVO, "host_conhecido": S.impressao_digital()})


@svc_bp.post("/api/svc/ssh/testar")
def ssh_testar():
    if (r := _guarda("Admin", "Operador")):
        return r
    try:
        d = _corpo()
        S.autorizar(current_user, d.get("servidor"), "operar", "ssh", "testar")
        op = d.get("operacao", "hostname")
        if op not in S.OPERACOES_SSH:
            raise S.SvcError(400, "operacao_invalida", "Operação SSH não permitida.")
        res = S.testar_ssh(op)
        from flask import g
        g.audit_resource = "svc:ssh"
        g.audit_detail = {"operacao": op, "ok": res["ok"]}
        return jsonify(res), (200 if res["ok"] else 502)
    except S.SvcError as e:
        return _erro(e)
