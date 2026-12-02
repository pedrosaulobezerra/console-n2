"""Servico de DHCP do console: reservas no banco, versoes e aplicacao no Kea pelo executor."""
import ipaddress
import json
import os
import re
import subprocess
import threading

from flask import g
from sqlalchemy import func

from app.db import db
from app.models import ConfigVersion, DhcpReservation, Task, agora

INTERFACE = "enp0s8"
SUBREDE = "192.168.100.0/24"
POOL_INI, POOL_FIM = "192.168.100.100", "192.168.100.150"
SERVIDOR_IP = "192.168.100.10"
DOMINIO = "empresa.test"
DURACAO = 3600
INFRA = {SERVIDOR_IP}
ESCOPO = SUBREDE
UNIDADE = "kea-dhcp4-server"
STAGING = "/var/lib/console-n2/staging"
EXECUTOR = "/usr/local/sbin/console-dhcp-apply"
LEITOR = "/usr/local/sbin/console-dhcp-read"
SEMENTE = [("08:00:27:39:31:b3", "192.168.100.20", "ubuntu")]  # estado em producao ao criar o modulo
RE_MAC = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
RE_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
RE_FILTRO = re.compile(r"^[A-Za-z0-9_.:/ -]{1,40}$")
_trava = threading.Lock()
_trava_semente = threading.Lock()


# ---------- leitura controlada ----------
def ler(*args):
    """Chama o leitor (sudo) e devolve o JSON, ou None se falhar."""
    try:
        r = subprocess.run(["sudo", "-n", LEITOR, *args], capture_output=True, text=True, timeout=15)
        dados = json.loads(r.stdout.strip().splitlines()[-1])
        return None if "erro" in dados else dados
    except Exception:
        return None


def concessoes():
    d = ler("leases")
    return d["itens"] if d else None


# ---------- validacao ----------
def validar(mac, ip, hostname):
    """Devolve (dados normalizados, None) ou (None, mensagem de erro)."""
    mac = str(mac or "").strip().lower().replace("-", ":")
    if not RE_MAC.match(mac):
        return None, "MAC inválido: use o formato 08:00:27:aa:bb:cc."
    if int(mac[:2], 16) & 1 or mac == "00:00:00:00:00:00":
        return None, "MAC inválido: endereços de grupo (multicast/broadcast) ou nulo não podem ser reservados."
    try:
        addr = ipaddress.IPv4Address(str(ip or "").strip())
    except ValueError:
        return None, "Endereço IPv4 inválido."
    rede = ipaddress.IPv4Network(SUBREDE)
    if addr not in rede or addr in (rede.network_address, rede.broadcast_address):
        return None, f"O endereço deve estar na sub-rede {SUBREDE} (nem rede nem broadcast)."
    if ipaddress.IPv4Address(POOL_INI) <= addr <= ipaddress.IPv4Address(POOL_FIM):
        return None, f"O endereço está na faixa dinâmica ({POOL_INI} a {POOL_FIM}); reservas devem ficar fora dela."
    if str(addr) in INFRA:
        return None, "Endereço reservado à infraestrutura (servidor Debian)."
    host = str(hostname or "").strip().lower()
    if host and not RE_HOST.match(host):
        return None, "Hostname inválido (letras minúsculas, números e hífen, até 63 caracteres)."
    return {"mac": mac, "ip": str(addr), "hostname": host}, None


def conflito(dados, ignorar_id=None):
    q = DhcpReservation.query.filter((DhcpReservation.mac == dados["mac"]) | (DhcpReservation.ip == dados["ip"]))
    for r in q.all():
        if ignorar_id and r.id == ignorar_id:
            continue
        return "Já existe uma reserva para este MAC." if r.mac == dados["mac"] else "O endereço já está reservado para outro cliente."
    for c in concessoes() or []:
        if c["ip"] == dados["ip"] and c["situacao"] == "ativa" and c["mac"] != dados["mac"]:
            return f"O endereço está em uso por uma concessão ativa de outro cliente ({c['mac']}). Aguarde expirar ou escolha outro."
    return None


# ---------- configuracao ----------
def estado_atual():
    return [{"id": r.id, "mac": r.mac, "ip": r.ip, "hostname": r.hostname or ""}
            for r in DhcpReservation.query.order_by(DhcpReservation.id).all()]


def renderizar(reservas):
    itens = []
    for r in sorted(reservas, key=lambda r: tuple(int(p) for p in r["ip"].split("."))):
        item = {"hw-address": r["mac"], "ip-address": r["ip"]}
        if r.get("hostname"):
            item["hostname"] = r["hostname"]
        itens.append(item)
    cfg = {"Dhcp4": {
        "interfaces-config": {"interfaces": [INTERFACE]},
        "lease-database": {"type": "memfile", "persist": True, "name": "/var/lib/kea/kea-leases4.csv"},
        "valid-lifetime": DURACAO, "renew-timer": DURACAO // 2, "rebind-timer": DURACAO * 7 // 8,
        "subnet4": [{
            "id": 1, "subnet": SUBREDE,
            "pools": [{"pool": f"{POOL_INI} - {POOL_FIM}"}],
            "option-data": [{"name": "domain-name-servers", "data": SERVIDOR_IP},
                            {"name": "domain-name", "data": DOMINIO}],
            "reservations": itens,
        }],
        "loggers": [{"name": "kea-dhcp4",
                     "output_options": [{"output": "/var/log/kea/kea-dhcp4.log"}], "severity": "INFO"}],
    }}
    return json.dumps(cfg, indent=2) + "\n"


def resumo():
    return {"interface": INTERFACE, "sub_rede": SUBREDE, "faixa_dinamica": f"{POOL_INI} a {POOL_FIM}",
            "duracao_concessao_s": DURACAO, "servidor_dns": SERVIDOR_IP, "dominio": DOMINIO,
            "gateway": "não anunciado (o Debian não roteia)", "enderecos_de_infraestrutura": sorted(INFRA)}


def estado_servico():
    r = subprocess.run(["systemctl", "is-active", UNIDADE], capture_output=True, text=True)
    estado = {"active": "ativo", "inactive": "inativo", "failed": "falha"}.get(r.stdout.strip(), "desconhecido")
    s = subprocess.run(["ss", "-H", "-lun", "sport = :67"], capture_output=True, text=True)
    v = ConfigVersion.query.filter_by(service="dhcp", scope=ESCOPO).order_by(ConfigVersion.version.desc()).first()
    return {"servico": {"unidade": UNIDADE, "estado": estado, "udp_67_no_servidor": f"{SERVIDOR_IP}:67" in s.stdout},
            "rede": resumo(), "reservas": DhcpReservation.query.count(),
            "versao": v.version if v else None,
            "aplicada_em": v.created_at.isoformat() + "Z" if v else None,
            "origem": "systemctl is-active + ss (soquete UDP 67) + banco do console",
            "coletado_em": agora().isoformat() + "Z"}


def garantir_semente():
    """Importa o estado atual das reservas uma unica vez (versao 1)."""
    with _trava_semente:
        if ConfigVersion.query.filter_by(service="dhcp", scope=ESCOPO).first():
            return
        itens = []
        for mac, ip, host in SEMENTE:
            dados, erro = validar(mac, ip, host)
            assert erro is None, erro
            itens.append(dados)
            db.session.add(DhcpReservation(created_by="sistema", **dados))
        db.session.add(ConfigVersion(
            service="dhcp", scope=ESCOPO, version=1, content=renderizar(itens), snapshot=json.dumps(itens),
            created_by="sistema", note="importação inicial do estado em produção"))
        db.session.commit()


# ---------- tarefas e execucao ----------
def _publico(saida):
    """Mensagem para o usuario: sem caminhos internos (o bruto fica so no banco)."""
    if saida.get("etapa") == "validacao":
        det = re.sub(r"/[\w./-]+", "<arquivo>", saida.get("detalhe") or saida.get("erro") or "")
        return "A configuração foi recusada na validação: " + det[:200]
    if saida.get("etapa") == "verificacao":
        extra = (" A configuração anterior foi restaurada." if saida.get("reversao_ok")
                 else " A restauração automática também não foi confirmada: verifique o serviço.")
        return "O Kea não confirmou a nova configuração." + extra
    return "O executor de DHCP não concluiu a operação."


def _gravar_staging(tarefa_id, conteudo):
    final = os.path.join(STAGING, f"dhcp-{tarefa_id}.json")
    tmp = final + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(conteudo)
    os.replace(tmp, final)
    return final


def _finalizar(tarefa, estado, mensagem, codigo, bruto=None, verificado=None):
    tarefa.status = estado
    tarefa.finished_at = agora()
    tarefa.result = json.dumps({"mensagem": mensagem, "serial": None, "verificado": verificado,
                                "executor": bruto}, ensure_ascii=False)
    db.session.commit()
    g.audit_detail = {**(g.get("audit_detail") or {}), "estado": estado}
    return {"tarefa": tarefa.id, "estado": estado, "mensagem": mensagem}, codigo


def _corpo(t):
    res = json.loads(t.result or "{}")
    return {"tarefa": t.id, "estado": t.status, "mensagem": res.get("mensagem")}


def executar(usuario, nota, novo_estado, persistir, chave=None):
    """Aplica uma nova configuracao do Kea. O banco so muda se o Kea confirmar. Devolve (corpo, http)."""
    if chave:
        anterior = Task.query.filter_by(idempotency_key=chave).first()
        if anterior:
            return _corpo(anterior), 200
    if not _trava.acquire(blocking=False):
        return {"error": "Outra alteração de DHCP está em andamento. Tente novamente em instantes."}, 409
    final = None
    tarefa = None
    try:
        tarefa = Task(kind="dhcp.apply", resource=f"dhcp:{ESCOPO}", status="solicitada",
                      requested_by=usuario, correlation_id=g.get("correlation_id"),
                      idempotency_key=chave, params=json.dumps({"nota": nota}, ensure_ascii=False))
        db.session.add(tarefa)
        db.session.commit()  # a solicitacao fica registrada antes de qualquer execucao
        g.audit_resource = f"dhcp:{ESCOPO}"
        g.audit_detail = {"tarefa": tarefa.id, "nota": nota}

        conteudo = renderizar(novo_estado)
        final = _gravar_staging(tarefa.id, conteudo)
        tarefa.status, tarefa.started_at = "em_execucao", agora()
        db.session.commit()

        try:
            proc = subprocess.run(["sudo", "-n", EXECUTOR, str(tarefa.id)],
                                  capture_output=True, text=True, timeout=90)
            try:
                saida = json.loads(proc.stdout.strip().splitlines()[-1])
            except (IndexError, ValueError):
                saida = {"ok": False, "erro": "resposta inválida do executor", "stderr": proc.stderr[-200:]}
        except subprocess.TimeoutExpired:
            return _finalizar(tarefa, "desconhecido",
                              "O executor não respondeu a tempo: o resultado é desconhecido. Confira o estado do "
                              "serviço e a configuração aplicada antes de repetir.", 504)

        if not saida.get("ok"):
            codigo = 422 if saida.get("etapa") == "validacao" else 502
            return _finalizar(tarefa, "falha", _publico(saida), codigo, bruto=saida)

        try:
            versao = (db.session.query(func.max(ConfigVersion.version))
                      .filter(ConfigVersion.service == "dhcp", ConfigVersion.scope == ESCOPO).scalar() or 0) + 1
            persistir()
            db.session.add(ConfigVersion(
                service="dhcp", scope=ESCOPO, version=versao, content=conteudo,
                snapshot=json.dumps([{k: v for k, v in r.items() if k != "id"} for r in novo_estado]),
                created_by=usuario, task_id=tarefa.id, note=nota))
            db.session.flush()
        except Exception as e:
            db.session.rollback()
            return _finalizar(tarefa, "desconhecido",
                              "A configuração foi aplicada, mas o banco do console não foi atualizado. "
                              "Reconcilie antes de repetir.", 500, bruto={"erro": str(e)[:200]})
        if estado_servico()["servico"]["estado"] == "ativo":
            return _finalizar(tarefa, "concluida",
                              "Configuração aplicada: o Kea reiniciou, carregou a nova configuração e está ativo.",
                              200, bruto=saida, verificado=True)
        return _finalizar(tarefa, "desconhecido",
                          "Configuração aplicada, mas o serviço não aparece como ativo na verificação final.",
                          200, bruto=saida, verificado=False)
    except Exception as e:
        db.session.rollback()
        if tarefa is not None and tarefa.id:
            return _finalizar(tarefa, "falha", "Erro interno ao processar a operação.", 500,
                              bruto={"erro": str(e)[:200]})
        return {"error": "Erro interno ao registrar a operação."}, 500
    finally:
        if final:
            try:
                os.remove(final)
            except OSError:
                pass
        _trava.release()
