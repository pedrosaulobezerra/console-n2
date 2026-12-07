"""Servicos da base (Apache, vsftpd, Postfix, Dovecot, OpenSSH): estado, ciclo de vida, logs, configuracao e SSH por chave.

Tudo que precisa de root passa pelo executor restrito /usr/local/sbin/console-svc (sudo de um comando so).
O fluxo e o mesmo do DNS/DHCP: valida -> registra a tarefa (solicitada) -> executa -> confere de novo o servico
-> so entao mostra sucesso. Timeout vira "desconhecido" e o estado real e consultado antes de qualquer repeticao.
"""
import json
import os
import re
import socket
import subprocess
import threading
import time

import requests
from flask import g
from sqlalchemy import func

from app.db import db
from app.models import ConfigVersion, Task, agora

EXECUTOR = "/usr/local/sbin/console-svc"
SERVIDOR = os.environ.get("CONSOLE_SERVIDOR", "debian")
SERVIDOR_ROTULO = os.environ.get("CONSOLE_SERVIDOR_ROTULO", "Debian • 192.168.100.10")
CHAVE_SSH = os.environ.get("CONSOLE_SSH_KEY", "/var/lib/console-n2/keys/console-ssh/id_console")
KNOWN_HOSTS = os.environ.get("CONSOLE_SSH_KNOWN_HOSTS", "/var/lib/console-n2/keys/console-ssh/known_hosts")
SSH_ALVO = os.environ.get("CONSOLE_SSH_ALVO", "pedro@127.0.0.1")

SERVICOS = {
    "apache2": {"nome": "Apache (HTTP)", "unidade": "apache2", "ativa": "apache2", "porta": 80, "saude": "http"},
    "vsftpd": {"nome": "vsftpd (FTP)", "unidade": "vsftpd", "ativa": "vsftpd", "porta": 21, "saude": "220"},
    "postfix": {"nome": "Postfix (SMTP)", "unidade": "postfix", "ativa": "postfix", "porta": 25, "saude": "220"},
    "dovecot": {"nome": "Dovecot (IMAP)", "unidade": "dovecot", "ativa": "dovecot", "porta": 143, "saude": "* OK"},
    "ssh": {"nome": "OpenSSH (SSH)", "unidade": "ssh", "ativa": "ssh", "porta": 22, "saude": "SSH-"},
}
ACOES = {"start": "iniciar", "stop": "parar", "restart": "reiniciar"}
CONFIG = {  # servico -> parametro, faixa, unidade e consequencia mostrada na confirmacao
    "ssh": {"parametro": "MaxAuthTries", "min": 1, "max": 10, "unidade": "tentativas",
            "efeito": "recarrega o sshd (sessoes abertas continuam) e testa uma nova conexao por chave"},
    "vsftpd": {"parametro": "max_clients", "min": 0, "max": 500, "unidade": "conexoes (0 = sem limite)",
               "efeito": "reinicia o vsftpd (transferencias em andamento caem)"},
    "postfix": {"parametro": "message_size_limit", "min": 1_048_576, "max": 104_857_600, "unidade": "bytes",
                "efeito": "recarrega o Postfix (a fila e preservada)"},
    "dovecot": {"parametro": "mail_max_userip_connections", "min": 1, "max": 100, "unidade": "conexoes IMAP por usuario/IP",
                "efeito": "recarrega o Dovecot (sessoes abertas continuam)"},
}
OPERACOES_SSH = {  # id -> (rotulo, comando FIXO executado no servidor; nada vem do usuario)
    "hostname": ("Identificar o host", "hostname -f; hostnamectl --static"),
    "uptime": ("Tempo ligado e carga", "uptime"),
    "disco": ("Uso de disco (/ e /srv)", "df -h / /srv"),
    "sessoes": ("Sessoes abertas", "who"),
}
ESTADOS = {"active": "ativo", "inactive": "inativo", "failed": "falha", "activating": "iniciando",
           "deactivating": "parando", "reloading": "recarregando"}
_travas = {s: threading.Lock() for s in SERVICOS}


class SvcError(Exception):
    def __init__(self, status, codigo, mensagem):
        super().__init__(mensagem)
        self.status, self.codigo, self.mensagem = status, codigo, mensagem


# ---------------- autorizacao ----------------
def escopo_operador():
    return {s.strip() for s in os.environ.get("ESCOPO_OPERADOR", SERVIDOR).split(",") if s.strip()}


def autorizar(user, servidor, tipo, servico=None, acao=None):
    """tipo: operar | configurar. Verificado a cada requisicao, por recurso."""
    papel = (getattr(user, "role", "") or "").capitalize()
    if servidor != SERVIDOR:
        raise SvcError(404, "servidor_desconhecido", "Servidor não gerenciado por este console.")
    if papel == "Admin":
        return
    if tipo == "operar" and papel == "Operador":
        if servidor not in escopo_operador():
            raise SvcError(403, "fora_do_escopo", f"O servidor {servidor} não está no escopo do seu perfil.")
        if servico == "ssh" and acao == "stop":
            raise SvcError(403, "acao_restrita", "Parar o SSH é restrito ao Administrador.")
        return
    raise SvcError(403, "nao_autorizado", f"Acesso negado: o seu perfil ({papel or '?'}) não tem permissão para esta ação.")


# ---------------- leitura sem privilegio ----------------
def _show(unidade):
    r = subprocess.run(["systemctl", "show", unidade, "-p", "ActiveState,SubState,MainPID,ActiveEnterTimestamp,ActiveExitTimestamp"],
                       capture_output=True, text=True, timeout=5)
    return dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)


def _banner(porta, prefixo):
    t0 = time.monotonic()
    try:
        with socket.create_connection(("127.0.0.1", porta), timeout=2) as s:
            s.settimeout(2)
            ok = s.recv(64).decode("ascii", "replace").startswith(prefixo)
        return ok, round((time.monotonic() - t0) * 1000, 1)
    except OSError:
        return False, None


def _saude(cfg):
    if cfg["saude"] == "http":
        t0 = time.monotonic()
        try:
            r = requests.get("http://127.0.0.1/", timeout=3)
            return {"ok": r.status_code < 500, "detalhe": f"HTTP {r.status_code}", "ms": round((time.monotonic() - t0) * 1000, 1),
                    "medida": "GET http://127.0.0.1/ (tempo de resposta HTTP)"}
        except requests.RequestException:
            return {"ok": False, "detalhe": "sem resposta HTTP", "ms": None, "medida": "GET http://127.0.0.1/"}
    ok, ms = _banner(cfg["porta"], cfg["saude"])
    return {"ok": ok, "detalhe": f"saudação '{cfg['saude']}' na porta {cfg['porta']}" if ok else f"sem saudação na porta {cfg['porta']}",
            "ms": ms, "medida": f"conexão TCP 127.0.0.1:{cfg['porta']} + saudação do protocolo"}


def estado_servico(servico):
    cfg = SERVICOS[servico]
    try:
        sh = _show(cfg["ativa"])
        estado = ESTADOS.get(sh.get("ActiveState", ""), "desconhecido")
    except (subprocess.SubprocessError, OSError):
        sh, estado = {}, "desconhecido"
    saude = _saude(cfg) if estado == "ativo" else {"ok": False, "detalhe": "serviço não está ativo", "ms": None, "medida": None}
    ultima = Task.query.filter(Task.resource == f"svc:{servico}").order_by(Task.id.desc()).first()
    d = {"servico": servico, "nome": cfg["nome"], "unidade": cfg["ativa"], "porta": cfg["porta"], "estado": estado,
         "pid": int(sh.get("MainPID") or 0) or None, "desde": sh.get("ActiveEnterTimestamp") or None, "saude": saude,
         "ultima_tarefa": resumo_tarefa(ultima) if ultima else None, "config": servico in CONFIG}
    if servico == "postfix":
        d["fila"] = fila_postfix()
    if servico == "ssh":
        try:
            t = _show("console-ssh-recupera.timer")
            d["recuperacao_armada"] = t.get("ActiveState") == "active"
        except (subprocess.SubprocessError, OSError):
            d["recuperacao_armada"] = None
    return d


def fila_postfix():
    """Resumo da fila do Postfix por `postqueue -j` (qualquer usuario pode consultar; nao precisa de root)."""
    try:
        r = subprocess.run(["/usr/sbin/postqueue", "-j"], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            return None
        msgs = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    por = {}
    for m in msgs:
        por[m.get("queue_name", "?")] = por.get(m.get("queue_name", "?"), 0) + 1
    return {"total": len(msgs), "por_fila": por, "origem": "postqueue -j"}


def status_geral():
    return {"servidor": SERVIDOR, "rotulo": SERVIDOR_ROTULO, "coletado_em": agora().isoformat() + "Z",
            "origem": "systemctl show (estado/PID) + sonda TCP ou HTTP local (saúde), coletado no próprio servidor",
            "servicos": [estado_servico(s) for s in SERVICOS]}


# ---------------- executor ----------------
def _executor(*args, timeout=90):
    proc = subprocess.run(["sudo", "-n", EXECUTOR, *args], capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"ok": False, "erro": "resposta inválida do executor", "stderr": proc.stderr[-200:]}


def logs(servico, pagina, por_pagina, filtro):
    if not re.fullmatch(r"[A-Za-z0-9 ._:@/=-]{0,40}", filtro or ""):
        raise SvcError(400, "filtro_invalido", "Filtro aceita até 40 letras, números, espaço e . _ : @ / = -")
    args = ["logs", servico, str(pagina), str(por_pagina)] + ([filtro] if filtro else [])
    try:
        saida = _executor(*args, timeout=30)
    except subprocess.TimeoutExpired:
        raise SvcError(504, "timeout", "A leitura dos logs demorou demais.")
    if not saida.get("ok"):
        raise SvcError(502, "executor", "Não foi possível ler os logs do serviço.")
    saida.pop("ok", None)
    return saida


# ---------------- tarefas ----------------
def resumo_tarefa(t, admin=False):
    res = json.loads(t.result or "{}")
    d = {"id": t.id, "tipo": t.kind, "recurso": t.resource, "estado": t.status, "solicitante": t.requested_by,
         "correlacao": t.correlation_id, "parametros": json.loads(t.params or "{}"),
         "criada_em": t.created_at.isoformat() + "Z",
         "concluida_em": t.finished_at.isoformat() + "Z" if t.finished_at else None,
         "mensagem": res.get("mensagem"), "verificado": res.get("verificado"), "duracao_ms": res.get("duracao_ms")}
    if admin:
        d["executor"] = res.get("executor")
    return d


def tarefas(limite=20):
    return Task.query.filter(Task.kind.like("svc.%")).order_by(Task.id.desc()).limit(limite).all()


def _nova_tarefa(tipo, servico, usuario, params, chave):
    if chave:
        anterior = Task.query.filter_by(idempotency_key=chave).first()
        if anterior:
            return anterior, True
    t = Task(kind=tipo, resource=f"svc:{servico}", status="solicitada", requested_by=usuario,
             correlation_id=g.get("correlation_id"), idempotency_key=chave, params=json.dumps(params, ensure_ascii=False))
    db.session.add(t)
    db.session.commit()  # a solicitacao fica registrada antes da execucao
    g.audit_resource = f"svc:{servico}"
    g.audit_detail = {**(g.get("audit_detail") or {}), "tarefa": t.id, **params}
    return t, False


def _fechar(t, estado, mensagem, codigo, executor=None, verificado=None, duracao_ms=None, extra=None):
    t.status, t.finished_at = estado, agora()
    t.result = json.dumps({"mensagem": mensagem, "verificado": verificado, "duracao_ms": duracao_ms,
                           "executor": executor, **(extra or {})}, ensure_ascii=False)
    db.session.commit()
    g.audit_detail = {**(g.get("audit_detail") or {}), "estado": estado}
    corpo = {"tarefa": t.id, "estado": estado, "mensagem": mensagem, "verificado": verificado}
    corpo.update(extra or {})
    return corpo, codigo


def _corpo_existente(t):
    r = resumo_tarefa(t)
    return {"tarefa": t.id, "estado": t.status, "mensagem": r["mensagem"], "repetida": True}, 200


def operar(user, servico, acao, chave=None):
    cfg = SERVICOS[servico]
    t, repetida = _nova_tarefa("svc.acao", servico, user.username, {"acao": acao, "servidor": SERVIDOR}, chave)
    if repetida:
        return _corpo_existente(t)
    if not _travas[servico].acquire(blocking=False):
        return _fechar(t, "falha", f"Já existe uma operação em andamento em {cfg['nome']}.", 409)
    try:
        t.status, t.started_at = "em_execucao", agora()
        db.session.commit()
        try:
            saida = _executor("acao", servico, acao, timeout=90)
        except subprocess.TimeoutExpired:
            atual = estado_servico(servico)["estado"]
            return _fechar(t, "desconhecido", f"O executor não respondeu a tempo. Estado consultado agora: {atual}. "
                           "Confira antes de repetir.", 504, extra={"estado_atual": atual})
        depois = estado_servico(servico)  # consulta de novo, sem confiar so no executor
        esperado = "inativo" if acao == "stop" else "ativo"
        verificado = depois["estado"] == esperado and (acao == "stop" or depois["saude"]["ok"])
        if saida.get("ok") and verificado:
            msg = f"{cfg['nome']}: {ACOES[acao]} concluído e confirmado (estado {depois['estado']}"
            msg += f", {depois['saude']['detalhe']})." if acao != "stop" else ")."
            if saida.get("recuperacao"):
                msg += f" Recuperação armada: o SSH religa sozinho em {saida['recuperacao']['religa_em_s'] // 60} min se não for iniciado antes."
            return _fechar(t, "concluida", msg, 200, saida, True, saida.get("duracao_ms"), {"estado_atual": depois["estado"]})
        if saida.get("ok"):
            return _fechar(t, "desconhecido", f"O comando terminou, mas a verificação posterior não confirmou: estado {depois['estado']}, "
                           f"{depois['saude']['detalhe']}.", 200, saida, False, saida.get("duracao_ms"), {"estado_atual": depois["estado"]})
        msg = "Não foi possível armar a recuperação do SSH; nada foi parado." if saida.get("etapa") == "recuperacao" else \
            f"{cfg['nome']}: {ACOES[acao]} falhou. Estado atual: {depois['estado']}."
        return _fechar(t, "falha", msg, 502, saida, False, saida.get("duracao_ms"), {"estado_atual": depois["estado"]})
    finally:
        _travas[servico].release()


# ---------------- configuracao versionada ----------------
def _escopo(servico):
    return f"{servico}:{CONFIG[servico]['parametro']}"


def versoes(servico):
    return ConfigVersion.query.filter_by(service="svc", scope=_escopo(servico)).order_by(ConfigVersion.version.desc()).all()


def ler_config(servico):
    saida = _executor("config", servico, "ler", timeout=20)
    if not saida.get("ok"):
        raise SvcError(502, "executor", "Não foi possível ler a configuração aplicada.")
    if not versoes(servico) and saida.get("valor") is not None:  # versao 1 = estado encontrado no servidor
        db.session.add(ConfigVersion(service="svc", scope=_escopo(servico), version=1, content=str(saida["valor"]),
                                     snapshot=json.dumps({"valor": saida["valor"]}), created_by="sistema",
                                     note="estado inicial encontrado no servidor"))
        db.session.commit()
    c = CONFIG[servico]
    return {"servico": servico, "parametro": c["parametro"], "valor": saida.get("valor"), "min": c["min"], "max": c["max"],
            "unidade": c["unidade"], "efeito": c["efeito"],
            "versoes": [{"versao": v.version, "valor": int(v.content) if (v.content or "").isdigit() else v.content,
                         "por": v.created_by, "em": v.created_at.isoformat() + "Z", "nota": v.note, "tarefa": v.task_id}
                        for v in versoes(servico)]}


def validar_valor(servico, valor):
    c = CONFIG[servico]
    if isinstance(valor, bool) or not isinstance(valor, int):
        if isinstance(valor, str) and re.fullmatch(r"[0-9]{1,10}", valor.strip()):
            valor = int(valor.strip())
        else:
            raise SvcError(422, "valor_invalido", f"{c['parametro']} deve ser um número inteiro.")
    if not (c["min"] <= valor <= c["max"]):
        raise SvcError(422, "fora_da_faixa", f"{c['parametro']} deve ficar entre {c['min']} e {c['max']} {c['unidade']}.")
    return valor


def aplicar_config(user, servico, valor, chave=None, nota=None):
    c = CONFIG[servico]
    valor = validar_valor(servico, valor)
    t, repetida = _nova_tarefa("svc.config", servico, user.username,
                               {"parametro": c["parametro"], "valor": valor, "servidor": SERVIDOR}, chave)
    if repetida:
        return _corpo_existente(t)
    if not _travas[servico].acquire(blocking=False):
        return _fechar(t, "falha", f"Já existe uma operação em andamento em {SERVICOS[servico]['nome']}.", 409)
    try:
        ler_config(servico)  # garante a versao 1 antes da primeira alteracao
        t.status, t.started_at = "em_execucao", agora()
        db.session.commit()
        try:
            saida = _executor("config", servico, "aplicar", str(valor), str(t.id), timeout=120)
        except subprocess.TimeoutExpired:
            return _fechar(t, "desconhecido", "O executor não respondeu a tempo: confira o valor aplicado antes de repetir.", 504)
        if not saida.get("ok"):
            etapa = saida.get("etapa")
            msg = {"validacao": f"A validação do serviço recusou {c['parametro']}={valor}; a versão em uso foi mantida.",
                   "verificacao": f"{c['parametro']}={valor} não foi confirmado depois de aplicar; a configuração anterior foi restaurada."}.get(
                etapa, "O executor não concluiu a alteração.")
            return _fechar(t, "falha", msg, 422 if etapa == "validacao" else 502, saida, False)
        teste = testar_ssh() if servico == "ssh" else None
        verificado = teste["ok"] if teste else True
        num = (db.session.query(func.max(ConfigVersion.version)).filter_by(service="svc", scope=_escopo(servico)).scalar() or 0) + 1
        db.session.add(ConfigVersion(service="svc", scope=_escopo(servico), version=num, content=str(valor),
                                     snapshot=json.dumps({"valor": valor, "anterior": saida.get("anterior")}),
                                     created_by=user.username, task_id=t.id, note=nota or f"{c['parametro']}={valor}"))
        db.session.flush()
        msg = f"{c['parametro']} alterado de {saida.get('anterior')} para {valor} e confirmado no serviço (versão {num})."
        if teste:
            msg += " Nova conexão SSH por chave: " + ("OK." if teste["ok"] else "FALHOU, verifique.")
        return _fechar(t, "concluida" if verificado else "desconhecido", msg, 200, saida, verificado,
                       saida.get("duracao_ms"), {"versao": num, "teste_ssh": teste})
    finally:
        _travas[servico].release()


def restaurar_config(user, servico, versao, chave=None):
    v = ConfigVersion.query.filter_by(service="svc", scope=_escopo(servico), version=versao).first()
    if not v:
        raise SvcError(404, "versao_inexistente", "Versão não encontrada.")
    return aplicar_config(user, servico, int(v.content), chave, nota=f"restauração da versão {versao}")


# ---------------- SSH por chave ----------------
def _ssh_argv(comando):
    # known_hosts preenchido na instalacao a partir das chaves de host do proprio servidor: sem confianca no
    # primeiro uso; se a identidade mudar, o ssh recusa (StrictHostKeyChecking=yes) e o painel mostra o alerta.
    estrito = "yes"
    return ["ssh", "-i", CHAVE_SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "IdentitiesOnly=yes",
            "-o", f"StrictHostKeyChecking={estrito}", "-o", f"UserKnownHostsFile={KNOWN_HOSTS}", "-o", "LogLevel=ERROR",
            SSH_ALVO, comando]


def impressao_digital():
    try:
        r = subprocess.run(["ssh-keygen", "-l", "-f", KNOWN_HOSTS], capture_output=True, text=True, timeout=5)
        return [l.strip() for l in r.stdout.splitlines() if l.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def testar_ssh(operacao="hostname"):
    rotulo, comando = OPERACOES_SSH[operacao]
    t0 = time.monotonic()
    try:
        r = subprocess.run(_ssh_argv(comando), capture_output=True, text=True, timeout=15)
        ok, saida = r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()[-800:]
    except subprocess.TimeoutExpired:
        ok, saida = False, "tempo esgotado ao conectar"
    erro_host = "host key verification failed" in saida.lower() or "remote host identification has changed" in saida.lower()
    return {"ok": ok, "operacao": operacao, "rotulo": rotulo, "saida": saida, "ms": round((time.monotonic() - t0) * 1000, 1),
            "alvo": SSH_ALVO, "autenticacao": "chave Ed25519 (sem senha, BatchMode)", "host_conhecido": impressao_digital(),
            "alerta_identidade": erro_host}
