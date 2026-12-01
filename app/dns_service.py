"""Servico de DNS do console: registros no banco, versoes e aplicacao pelo executor."""
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time

from flask import g
from sqlalchemy import func

from app.db import db
from app.models import ConfigVersion, DnsRecord, Task, agora

ZONA_PADRAO = "empresa.test"
STAGING = "/var/lib/console-n2/staging"
EXECUTOR = "/usr/local/sbin/console-dns-apply"
TIPOS_ZONA = {
    "empresa.test": ("A", "CNAME", "MX", "TXT"),
    "100.168.192.in-addr.arpa": ("PTR",),
}
PROTEGIDOS = {("empresa.test", "ns1", "A")}  # destino do NS da zona
SEMENTE = {  # estado em producao quando o modulo foi criado
    "empresa.test": [
        ("@", "MX", "mail.empresa.test.", 10),
        ("ns1", "A", "192.168.100.10", None),
        ("site", "A", "192.168.100.10", None),
        ("mail", "A", "192.168.100.10", None),
        ("console", "A", "192.168.100.10", None),
        ("ubuntu", "A", "192.168.100.20", None),
    ],
    "100.168.192.in-addr.arpa": [
        ("10", "PTR", "ns1.empresa.test.", None),
        ("20", "PTR", "ubuntu.empresa.test.", None),
    ],
}
RE_ROTULO = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
RE_FQDN = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\.?$")
RE_OCTETO = re.compile(r"^(25[0-4]|2[0-4][0-9]|1[0-9]{2}|[1-9][0-9]?)$")
RE_TXT = re.compile(r"^[ -!#-\[\]-~]{1,200}$")  # ASCII imprimivel, sem aspas nem barra invertida
RE_CONSULTA = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
_trava = threading.Lock()
_trava_semente = threading.Lock()


# ---------- validacao ----------
def validar(zona, nome, tipo, valor, ttl=300, prio=None):
    """Devolve (dados normalizados, None) ou (None, mensagem de erro)."""
    if zona not in TIPOS_ZONA:
        return None, "Zona não gerenciada."
    tipo = str(tipo or "").upper()
    if tipo not in TIPOS_ZONA[zona]:
        return None, f"Tipo {tipo or '?'} não permitido nesta zona."
    nome = str(nome if nome is not None else "").strip().lower()
    if zona.endswith("in-addr.arpa"):
        if not RE_OCTETO.match(nome):
            return None, "Nome inválido: use o último octeto do endereço (1 a 254)."
    elif nome != "@" and not RE_ROTULO.match(nome):
        return None, "Nome inválido: use '@' ou um rótulo (letras minúsculas, números e hífen)."
    valor = str(valor if valor is not None else "").strip()
    if tipo == "A":
        try:
            ip = ipaddress.IPv4Address(valor)
        except ValueError:
            return None, "Endereço IPv4 inválido."
        if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_reserved:
            return None, "Endereço IPv4 não permitido."
        valor = str(ip)
    elif tipo in ("CNAME", "MX", "PTR"):
        valor = valor.lower()
        if not RE_FQDN.match(valor):
            return None, "Destino inválido: informe um nome completo (ex.: site.empresa.test)."
        if not valor.endswith("."):
            valor += "."
    elif tipo == "TXT" and not RE_TXT.match(valor):
        return None, "Texto inválido (ASCII imprimível, sem aspas nem barra invertida, até 200 caracteres)."
    try:
        ttl = 300 if ttl in (None, "") else int(ttl)
    except (TypeError, ValueError):
        return None, "TTL inválido."
    if not 60 <= ttl <= 86400:
        return None, "TTL fora da faixa permitida (60 a 86400)."
    if tipo == "MX":
        try:
            prio = 10 if prio in (None, "") else int(prio)
        except (TypeError, ValueError):
            return None, "Prioridade MX inválida."
        if not 0 <= prio <= 65535:
            return None, "Prioridade MX fora da faixa (0 a 65535)."
    else:
        prio = None
    return {"zone": zona, "name": nome, "rtype": tipo, "value": valor, "ttl": ttl, "priority": prio}, None


def conflito(dados, ignorar_id=None):
    if dados["rtype"] == "CNAME" and dados["name"] == "@":
        return "O apex da zona não pode ser CNAME."
    q = DnsRecord.query.filter_by(zone=dados["zone"], name=dados["name"])
    if ignorar_id:
        q = q.filter(DnsRecord.id != ignorar_id)
    for r in q.all():
        if r.rtype == dados["rtype"] and r.value == dados["value"]:
            return "Registro duplicado."
        if "CNAME" in (r.rtype, dados["rtype"]):
            return "Um nome com CNAME não pode ter outros registros."
    return None


# ---------- estado, zona e serial ----------
def estado_atual(zona):
    return [{"id": r.id, "zone": r.zone, "name": r.name, "rtype": r.rtype, "value": r.value,
             "ttl": r.ttl, "priority": r.priority}
            for r in DnsRecord.query.filter_by(zone=zona).order_by(DnsRecord.id).all()]


def renderizar(zona, registros, serial):
    ordem = {"MX": 0, "A": 1, "CNAME": 2, "TXT": 3, "PTR": 4}
    linhas = ["$TTL 300",
              f"@ IN SOA ns1.empresa.test. admin.empresa.test. ( {serial} 3600 900 604800 300 )",
              "@ IN NS ns1.empresa.test."]
    for r in sorted(registros, key=lambda r: (ordem[r["rtype"]], r["name"], r["value"])):
        if r["rtype"] == "MX":
            dado = f'{r["priority"]} {r["value"]}'
        elif r["rtype"] == "TXT":
            dado = f'"{r["value"]}"'
        else:
            dado = r["value"]
        linhas.append(f'{r["name"]} {r["ttl"]} IN {r["rtype"]} {dado}')
    return "\n".join(linhas) + "\n"


def serial_servido(zona):
    try:
        r = subprocess.run(["dig", "@127.0.0.1", zona, "SOA", "+short", "+time=2", "+tries=1"],
                           capture_output=True, text=True, timeout=10)
        p = r.stdout.split()
        return int(p[2]) if len(p) >= 3 else None
    except Exception:
        return None


def proximo_serial(zona):
    ultimo = (db.session.query(func.max(ConfigVersion.serial))
              .filter(ConfigVersion.service == "dns", ConfigVersion.scope == zona).scalar() or 0)
    base = max(ultimo, serial_servido(zona) or 0)
    return max(base + 1, int(time.strftime("%Y%m%d")) * 100)


def conferir(zona, reg, presente=True):
    """Consulta o BIND e confere se o registro esta (ou nao esta) sendo servido."""
    nome = zona if reg["name"] == "@" else f'{reg["name"]}.{zona}'
    esperado = {"MX": f'{reg["priority"]} {reg["value"]}', "TXT": f'"{reg["value"]}"'}.get(reg["rtype"], reg["value"])
    for _ in range(4):
        r = subprocess.run(["dig", "@127.0.0.1", nome, reg["rtype"], "+short", "+time=2", "+tries=1"],
                           capture_output=True, text=True, timeout=10)
        if (esperado in [l.strip() for l in r.stdout.splitlines()]) == presente:
            return True
        time.sleep(0.5)
    return False


# ---------- tarefas e execucao ----------
def _publico(saida):
    """Mensagem para o usuario: sem caminhos internos (o bruto fica so no banco)."""
    if saida.get("ok"):
        return "Zona aplicada e confirmada pelo servidor DNS."
    if saida.get("etapa") == "validacao":
        det = re.sub(r"/[\w./-]+", "<arquivo>", saida.get("detalhe") or saida.get("erro") or "")
        return "A zona gerada foi recusada pela validação do servidor DNS: " + det[:200]
    if saida.get("etapa") == "verificacao":
        return "A zona foi aplicada, mas o servidor não confirmou o serial; a versão anterior foi restaurada."
    return "O executor de DNS não concluiu a operação."


def _gravar_staging(tarefa_id, conteudo):
    final = os.path.join(STAGING, f"dns-{tarefa_id}.zone")
    tmp = final + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(conteudo)
    os.replace(tmp, final)
    return final


def _finalizar(tarefa, estado, mensagem, serial, codigo, bruto=None, verificado=None):
    tarefa.status = estado
    tarefa.finished_at = agora()
    tarefa.result = json.dumps({"mensagem": mensagem, "serial": serial, "verificado": verificado,
                                "executor": bruto}, ensure_ascii=False)
    db.session.commit()
    g.audit_detail = {**(g.get("audit_detail") or {}), "estado": estado, "serial": serial}
    return {"tarefa": tarefa.id, "estado": estado, "mensagem": mensagem, "serial": serial}, codigo


def _corpo(t):
    res = json.loads(t.result or "{}")
    return {"tarefa": t.id, "estado": t.status, "mensagem": res.get("mensagem"), "serial": res.get("serial")}


def resumo_tarefa(t, admin=False):
    res = json.loads(t.result or "{}")
    d = {"id": t.id, "tipo": t.kind, "recurso": t.resource, "estado": t.status,
         "solicitante": t.requested_by, "correlacao": t.correlation_id,
         "criada_em": t.created_at.isoformat() + "Z",
         "iniciada_em": t.started_at.isoformat() + "Z" if t.started_at else None,
         "concluida_em": t.finished_at.isoformat() + "Z" if t.finished_at else None,
         "mensagem": res.get("mensagem"), "serial": res.get("serial"), "verificado": res.get("verificado")}
    if admin:
        d["executor"] = res.get("executor")
    return d


def executar(zona, usuario, nota, novo_estado, persistir, chave=None, esperado=None):
    """Aplica uma nova versao da zona. O banco so muda se o BIND confirmar. Devolve (corpo, http)."""
    if chave:
        anterior = Task.query.filter_by(idempotency_key=chave).first()
        if anterior:
            return _corpo(anterior), 200
    if not _trava.acquire(blocking=False):
        return {"error": "Outra alteração de DNS está em andamento. Tente novamente em instantes."}, 409
    final = None
    tarefa = None
    try:
        tarefa = Task(kind="dns.apply", resource=f"dns:{zona}", status="solicitada",
                      requested_by=usuario, correlation_id=g.get("correlation_id"),
                      idempotency_key=chave, params=json.dumps({"nota": nota}, ensure_ascii=False))
        db.session.add(tarefa)
        db.session.commit()  # a solicitacao fica registrada antes de qualquer execucao
        g.audit_resource = f"dns:{zona}"
        g.audit_detail = {"tarefa": tarefa.id, "nota": nota}

        serial = proximo_serial(zona)
        final = _gravar_staging(tarefa.id, renderizar(zona, novo_estado, serial))
        tarefa.status, tarefa.started_at = "em_execucao", agora()
        db.session.commit()

        try:
            proc = subprocess.run(["sudo", "-n", EXECUTOR, zona, str(tarefa.id)],
                                  capture_output=True, text=True, timeout=60)
            try:
                saida = json.loads(proc.stdout.strip().splitlines()[-1])
            except (IndexError, ValueError):
                saida = {"ok": False, "erro": "resposta inválida do executor", "stderr": proc.stderr[-200:]}
        except subprocess.TimeoutExpired:
            if serial_servido(zona) == serial:  # a execucao ocorreu: reconcilia pelo servidor
                saida = {"ok": True, "serial": str(serial), "reconciliado": True}
            else:
                return _finalizar(tarefa, "desconhecido",
                                  "O executor não respondeu a tempo: o resultado é desconhecido. "
                                  "Consulte a tarefa antes de repetir.", serial, 504)

        if not saida.get("ok"):
            codigo = 422 if saida.get("etapa") == "validacao" else 502
            return _finalizar(tarefa, "falha", _publico(saida), serial, codigo, bruto=saida)

        try:
            verificado = conferir(zona, esperado["registro"], esperado["presente"]) if esperado else True
            versao = (db.session.query(func.max(ConfigVersion.version))
                      .filter(ConfigVersion.service == "dns", ConfigVersion.scope == zona).scalar() or 0) + 1
            persistir()
            db.session.add(ConfigVersion(
                service="dns", scope=zona, version=versao, serial=serial,
                content=renderizar(zona, novo_estado, serial),
                snapshot=json.dumps([{k: v for k, v in r.items() if k != "id"} for r in novo_estado]),
                created_by=usuario, task_id=tarefa.id, note=nota))
            db.session.flush()
        except Exception as e:
            db.session.rollback()
            return _finalizar(tarefa, "desconhecido",
                              "A zona foi aplicada, mas o banco do console não foi atualizado. "
                              "Reconcilie antes de repetir.", serial, 500, bruto={"erro": str(e)[:200]})
        if verificado:
            return _finalizar(tarefa, "concluida", _publico(saida), serial, 200, bruto=saida, verificado=True)
        return _finalizar(tarefa, "desconhecido",
                          "Zona aplicada, mas o registro não foi confirmado na consulta ao servidor.",
                          serial, 200, bruto=saida, verificado=False)
    except Exception as e:
        db.session.rollback()
        if tarefa is not None and tarefa.id:
            return _finalizar(tarefa, "falha", "Erro interno ao processar a operação.", None, 500,
                              bruto={"erro": str(e)[:200]})
        return {"error": "Erro interno ao registrar a operação."}, 500
    finally:
        if final:
            try:
                os.remove(final)
            except OSError:
                pass
        _trava.release()


# ---------- semente, estado do servico e consulta ----------
def garantir_semente():
    """Importa o estado atual da zona uma unica vez (versao 1)."""
    with _trava_semente:
        for zona, itens in SEMENTE.items():
            if ConfigVersion.query.filter_by(service="dns", scope=zona).first():
                continue
            registros = []
            for nome, tipo, valor, prio in itens:
                dados, erro = validar(zona, nome, tipo, valor, 300, prio)
                assert erro is None, erro
                registros.append(dados)
                db.session.add(DnsRecord(created_by="sistema", **dados))
            serial = serial_servido(zona) or 0
            db.session.add(ConfigVersion(
                service="dns", scope=zona, version=1, serial=serial,
                content=renderizar(zona, registros, serial), snapshot=json.dumps(registros),
                created_by="sistema", note="importação inicial do estado em produção"))
            db.session.commit()


def estado_servico():
    r = subprocess.run(["systemctl", "is-active", "named"], capture_output=True, text=True)
    estado = {"active": "ativo", "inactive": "inativo", "failed": "falha"}.get(r.stdout.strip(), "desconhecido")
    portas = {}
    for ip in ("127.0.0.1", "192.168.100.10"):
        try:
            socket.create_connection((ip, 53), timeout=2).close()
            portas[ip] = True
        except OSError:
            portas[ip] = False
    zonas = []
    for z in TIPOS_ZONA:
        v = ConfigVersion.query.filter_by(service="dns", scope=z).order_by(ConfigVersion.version.desc()).first()
        zonas.append({"zona": z, "serial_servido": serial_servido(z),
                      "registros": DnsRecord.query.filter_by(zone=z).count(),
                      "versao": v.version if v else None,
                      "atualizada_em": v.created_at.isoformat() + "Z" if v else None})
    return {"servico": {"unidade": "named", "estado": estado, "tcp_53": portas}, "zonas": zonas,
            "origem": "systemctl is-active + conexão TCP + dig @127.0.0.1 (coleta local no servidor)",
            "unidade_do_serial": "inteiro AAAAMMDDnn", "coletado_em": agora().isoformat() + "Z"}


def consultar(nome, tipo):
    r = subprocess.run(["dig", "@127.0.0.1", nome, tipo, "+noall", "+answer", "+comments", "+time=2", "+tries=1"],
                       capture_output=True, text=True, timeout=10)
    m = re.search(r"status: (\w+)", r.stdout)
    return {"nome": nome, "tipo": tipo, "status": m.group(1) if m else "SEM_RESPOSTA",
            "respostas": [l for l in r.stdout.splitlines() if l and not l.startswith(";")],
            "servidor": "127.0.0.1", "consultado_em": agora().isoformat() + "Z"}
