"""Regras do Gateway de APIs no console: estado no banco, aplicacao segura, papeis.

Fluxo de toda mudanca (igual DNS/DHCP): valida -> tarefa -> gera a configuracao a partir do
banco -> staging -> sudo -n console-gw-apply <tarefa> -> so se o executor confirmar grava a
versao nova e confirma o banco; se falhar, o banco nao muda (o executor ja reverteu o servidor).
"""
from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import logging
import os
import re
import secrets
import ssl
import subprocess
import urllib.request
from contextlib import contextmanager

from sqlalchemy import func

from app.db import db
from app import gw_models as M

log = logging.getLogger("console.gw")

ADMIN, OPERADOR, LEITOR = "admin", "operador", "leitor"
IDEM_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
FILTRO_RE = re.compile(r"^[A-Za-z0-9._:/-]{0,40}$")
PLANOS_SO_ADMIN = {"experimento"}
APPLY = "/usr/local/sbin/console-gw-apply"
READ = "/usr/local/sbin/console-gw-read"
STAGING = os.environ.get("GW_STAGING_DIR", "/var/lib/console-n2/staging")
INVENTARIO = os.environ.get("GW_INVENTARIO", "/var/lib/console-gw/inventario.json")
CA = "/etc/console-gw/publico/ca.crt"
HOST = "192.168.100.10"


def _carregar_render():
    p = os.environ.get("GW_RENDER") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                     "gateway", "render_nginx.py")
    spec = importlib.util.spec_from_file_location("gw_render_nginx", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rn = _carregar_render()


class GwError(Exception):
    def __init__(self, status, erro, mensagem):
        super().__init__(mensagem)
        self.status, self.erro, self.mensagem = status, erro, mensagem

    def to_dict(self):
        return {"erro": self.erro, "mensagem": self.mensagem}


# ------------------------------------------------------------------ usuario
def _strip(v):
    return v.strip().lower()


def user_role(user) -> str:
    for attr in ("role", "perfil", "papel", "tipo"):
        v = getattr(user, attr, None)
        if v:
            v = _strip(str(getattr(v, "value", v)))
            if v.startswith("admin"):
                return ADMIN
            if v.startswith("operador") or v.startswith("operator"):
                return OPERADOR
            return LEITOR
    return LEITOR


def user_name(user) -> str:
    for attr in ("username", "usuario", "login", "nome", "name"):
        v = getattr(user, attr, None)
        if v:
            return str(v)[:64]
    return f"id{user.get_id()}"


def user_id(user) -> int:
    return int(user.get_id())


# ------------------------------------------------------------------ mundo externo (substituivel nos testes)
class Runtime:
    def __init__(self, lock_dir=None, apply=None, read=None, ctl_estado=None, health=None, unit_active=None,
                 leases=None):
        self.lock_dir = lock_dir or os.environ.get("GW_LOCK_DIR") or "/var/lib/console-n2/data"
        self.apply = apply or aplicar_no_servidor
        self.read = read or ler_no_servidor
        self.ctl_estado = ctl_estado or estado_controlador
        self.health = health or saude_replica
        self.unit_active = unit_active or unidade_ativa
        self.leases = leases or concessoes


def aplicar_no_servidor(tarefa_id: int, cfg: dict):
    """Grava o staging e chama o executor root. Devolve (ok, mensagem)."""
    caminho = os.path.join(STAGING, f"gw-{tarefa_id}.json")
    try:
        try:
            os.unlink(caminho)                 # sobra antiga com o mesmo numero
        except FileNotFoundError:
            pass
        fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False)
    except OSError as e:
        return False, f"nao foi possivel gravar o staging: {e.strerror}"
    try:
        r = subprocess.run(["sudo", "-n", APPLY, str(tarefa_id)], capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        return False, "executor nao respondeu em 90 s (estado desconhecido; confira a versao servida e reaplique)"
    finally:
        try:
            os.unlink(caminho)
        except OSError:
            pass
    ultima = (r.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        res = json.loads(ultima)
    except ValueError:
        res = {}
    if r.returncode == 0 and res.get("ok"):
        return True, res.get("mensagem", "aplicada")
    msg = res.get("mensagem") or (r.stderr.strip().splitlines() or ["falha sem mensagem"])[-1]
    return False, msg[:480]


def ler_no_servidor(*args):
    r = subprocess.run(["sudo", "-n", READ, *[str(a) for a in args]], capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise GwError(502, "leitor_falhou", (r.stderr.strip() or "console-gw-read falhou")[-300:])
    return json.loads(r.stdout)


def estado_controlador():
    try:
        with urllib.request.urlopen(f"http://{rn.CONTROLADOR}/estado", timeout=2) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def saude_replica(r: str):
    ctx = ssl.create_default_context(cafile=CA)
    try:
        with urllib.request.urlopen(f"https://{HOST}:{rn.REPLICAS[r]}/gw/health", context=ctx, timeout=2) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        return {"erro": str(getattr(e, "reason", e))[:120]}


def unidade_ativa(nome: str) -> str:
    try:
        return subprocess.run(["systemctl", "is-active", nome], capture_output=True, text=True,
                              timeout=5).stdout.strip() or "desconhecido"
    except (OSError, subprocess.TimeoutExpired):
        return "desconhecido"


def concessoes():
    try:
        r = subprocess.run(["sudo", "-n", "/usr/local/sbin/console-dhcp-read", "leases"], capture_output=True,
                           text=True, timeout=10)
        return json.loads(r.stdout).get("itens", []) if r.returncode == 0 else []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


# ------------------------------------------------------------------ banco
def seed_defaults():
    if not db.session.query(M.GwPlan).count():
        for nome, p in rn.PLANOS_PADRAO.items():
            db.session.add(M.GwPlan(nome=nome, taxa=p["taxa"], rajada=p["rajada"], dia=p["dia"],
                                    atualizado_por="semente"))
    if not db.session.get(M.GwSetting, 1):
        db.session.add(M.GwSetting(id=1, politica="local_dividido", atualizado_por="semente"))
    db.session.commit()


def planos_dict():
    return {p.nome: {"taxa": p.taxa, "rajada": p.rajada, "dia": p.dia}
            for p in db.session.query(M.GwPlan).order_by(M.GwPlan.id)}


def cfg_atual(numero: int) -> dict:
    """Configuracao completa a partir do banco (inclui mudancas ainda nao confirmadas da sessao)."""
    db.session.flush()
    cons = db.session.query(M.GwConsumer).filter_by(ativa=True).order_by(M.GwConsumer.id).all()
    return {
        "versao": f"c{numero}",
        "politica": db.session.get(M.GwSetting, 1).politica,
        "planos": planos_dict(),
        "consumidores": [{"nome": c.nome, "plano": c.plano, "hash": c.hash, "prefixo": c.prefixo} for c in cons],
    }


def ultima_versao():
    return db.session.query(M.GwVersion).order_by(M.GwVersion.numero.desc()).first()


def proximo_numero():
    return (db.session.query(func.max(M.GwVersion.numero)).scalar() or 0) + 1


@contextmanager
def trava(rt: Runtime):
    os.makedirs(rt.lock_dir, exist_ok=True)
    f = open(os.path.join(rt.lock_dir, "gw-apply.lock"), "w")
    try:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise GwError(409, "operacao_em_andamento", "outra alteracao do gateway esta sendo aplicada; tente de novo")
        yield
    finally:
        f.close()


def check_idem(chave):
    if chave is None:
        return None
    if not IDEM_RE.match(chave):
        raise GwError(400, "entrada_invalida", "Idempotency-Key deve ter 8 a 64 caracteres [A-Za-z0-9_-]")
    return chave


def mudar(rt: Runtime, user, tipo: str, alvo: str, nota: str, alterar, idem=None):
    """Aplica uma mudanca de forma atomica: banco so confirma se o servidor confirmar."""
    with trava(rt):
        tarefa = M.GwTask(tipo=tipo, estado=M.T_EXECUTANDO, user_id=user_id(user), usuario=user_name(user),
                          idem_key=idem, alvo=alvo[:64])
        db.session.add(tarefa)
        db.session.commit()
        tid = tarefa.id
        try:
            resultado = alterar()                      # muda objetos na sessao (sem commit)
            numero = proximo_numero()
            cfg = cfg_atual(numero)
            rn.normalizar(cfg)                         # lista permitida antes de chamar o executor
        except (ValueError, KeyError) as e:
            db.session.rollback()
            _fechar(tid, M.T_FALHOU, f"entrada invalida: {e}")
            raise GwError(400, "entrada_invalida", str(e))
        except GwError as e:
            db.session.rollback()
            _fechar(tid, M.T_FALHOU, e.mensagem)
            raise
        ok, msg = rt.apply(tid, cfg)
        if not ok:
            db.session.rollback()
            _fechar(tid, M.T_FALHOU, msg)
            raise GwError(502, "aplicacao_falhou", f"o gateway recusou ou reverteu a alteracao: {msg}")
        db.session.add(M.GwVersion(numero=numero, nota=nota[:200], usuario=user_name(user),
                                   instantaneo=json.dumps({k: cfg[k] for k in ("politica", "planos", "consumidores")})))
        t = db.session.get(M.GwTask, tid)
        t.estado, t.versao, t.mensagem, t.concluida_em = M.T_CONCLUIDA, cfg["versao"], msg[:500], M.utcnow()
        db.session.commit()
        return resultado, t


def _fechar(tid, estado, msg):
    t = db.session.get(M.GwTask, tid)
    t.estado, t.mensagem, t.concluida_em = estado, msg[:500], M.utcnow()
    db.session.commit()


# ------------------------------------------------------------------ operacoes
def criar_cliente(rt, user, nome, plano, idem):
    role = user_role(user)
    if role not in (ADMIN, OPERADOR):
        raise GwError(403, "sem_permissao", "seu perfil nao permite criar clientes")
    if not isinstance(nome, str) or not rn.NOME_RE.match(nome or ""):
        raise GwError(400, "entrada_invalida", "nome: 2 a 31 caracteres, minusculas, numeros e hifen, comecando por letra")
    if plano not in planos_dict():
        raise GwError(400, "entrada_invalida", "plano inexistente")
    if plano in PLANOS_SO_ADMIN and role != ADMIN:
        raise GwError(403, "sem_permissao", f"o plano {plano} e so para o Admin")
    if idem:
        antigo = db.session.query(M.GwConsumer).filter_by(owner_id=user_id(user), idem_key=idem).first()
        if antigo:
            if antigo.nome != nome or antigo.plano != plano:
                raise GwError(409, "idempotencia_conflito", "a mesma Idempotency-Key foi usada com outros dados")
            return antigo, None, True, None
    if db.session.query(M.GwConsumer).filter_by(nome=nome, ativa=True).first():
        raise GwError(409, "nome_em_uso", "ja existe um cliente ativo com esse nome")
    prefixo = secrets.token_hex(4)
    chave = f"gw_{prefixo}_{secrets.token_hex(16)}"
    box = {}

    def alterar():
        c = M.GwConsumer(nome=nome, plano=plano, prefixo=prefixo, hash=hashlib.sha256(chave.encode()).hexdigest(),
                         ativa=True, owner_id=user_id(user), owner_nome=user_name(user), idem_key=idem)
        db.session.add(c)
        box["c"] = c

    _, t = mudar(rt, user, "criar_cliente", nome, f"criar cliente {nome} ({plano})", alterar, idem=None)
    return box["c"], chave, False, t


def visivel(user, c):
    return c and (user_role(user) == ADMIN or c.owner_id == user_id(user))


def revogar_cliente(rt, user, cid):
    if user_role(user) not in (ADMIN, OPERADOR):
        raise GwError(403, "sem_permissao", "seu perfil nao permite revogar")
    c = db.session.get(M.GwConsumer, cid)
    if not visivel(user, c):
        raise GwError(404, "nao_encontrado", "cliente nao encontrado")
    if not c.ativa:
        raise GwError(409, "estado_invalido", "cliente ja revogado")
    nome = c.nome

    def alterar():
        c2 = db.session.get(M.GwConsumer, cid)
        c2.ativa, c2.revogada_em, c2.revogada_por = False, M.utcnow(), user_name(user)
        return c2

    c2, t = mudar(rt, user, "revogar_cliente", nome, f"revogar cliente {nome}", alterar)
    return c2, t


def alterar_plano(rt, user, nome, corpo):
    if user_role(user) != ADMIN:
        raise GwError(403, "sem_permissao", "so o Admin altera planos")
    p = db.session.query(M.GwPlan).filter_by(nome=nome).first()
    if not p:
        raise GwError(404, "nao_encontrado", "plano nao encontrado")
    try:
        taxa, rajada = int(corpo.get("taxa", p.taxa)), int(corpo.get("rajada", p.rajada))
        dia = corpo.get("dia", p.dia)
        dia = None if dia in (None, "", 0) else int(dia)
    except (TypeError, ValueError):
        raise GwError(400, "entrada_invalida", "taxa, rajada e dia devem ser inteiros")

    def alterar():
        p2 = db.session.query(M.GwPlan).filter_by(nome=nome).first()
        p2.taxa, p2.rajada, p2.dia = taxa, rajada, dia
        p2.atualizado_em, p2.atualizado_por = M.utcnow(), user_name(user)
        return p2

    return mudar(rt, user, "alterar_plano", nome, f"plano {nome}: {taxa}/s rajada {rajada} dia {dia}", alterar)


def alterar_politica(rt, user, politica):
    if user_role(user) != ADMIN:
        raise GwError(403, "sem_permissao", "so o Admin altera a politica de falha")
    if politica not in rn.POLITICAS:
        raise GwError(400, "entrada_invalida", f"politica deve ser uma de {', '.join(rn.POLITICAS)}")

    def alterar():
        s = db.session.get(M.GwSetting, 1)
        s.politica, s.atualizado_em, s.atualizado_por = politica, M.utcnow(), user_name(user)
        return s

    return mudar(rt, user, "alterar_politica", politica, f"politica de falha: {politica}", alterar)


def restaurar(rt, user, versao: str):
    """Volta planos e politica de uma versao anterior. Clientes NAO voltam (revogado nunca ressuscita)."""
    if user_role(user) != ADMIN:
        raise GwError(403, "sem_permissao", "so o Admin restaura versoes")
    m = re.fullmatch(r"c(\d{1,6})", str(versao or ""))
    v = db.session.query(M.GwVersion).filter_by(numero=int(m.group(1))).first() if m else None
    if not v:
        raise GwError(404, "nao_encontrado", "versao nao encontrada")
    d = v.dados()

    def alterar():
        for nome, p in d["planos"].items():
            obj = db.session.query(M.GwPlan).filter_by(nome=nome).first()
            if obj:
                obj.taxa, obj.rajada, obj.dia = p["taxa"], p["rajada"], p["dia"]
                obj.atualizado_em, obj.atualizado_por = M.utcnow(), user_name(user)
        s = db.session.get(M.GwSetting, 1)
        s.politica, s.atualizado_por = d["politica"], user_name(user)

    return mudar(rt, user, "restaurar", v.versao, f"restauracao da versao {v.versao} (planos e politica)", alterar)


def reaplicar(rt, user):
    if user_role(user) != ADMIN:
        raise GwError(403, "sem_permissao", "so o Admin reaplica a configuracao")
    return mudar(rt, user, "reaplicar", "-", "reaplicacao da configuracao do banco", lambda: None)


# ------------------------------------------------------------------ leitura
def status(rt):
    v = ultima_versao()
    reps = {r: rt.health(r) or {} for r in rn.REPLICAS}
    ctl = rt.ctl_estado()
    esperado = v.versao if v else None
    servidas = {r: reps[r].get("versao") for r in reps}
    if ctl:
        servidas["controlador"] = ctl.get("versao")
    return {
        "replicas": {r: {"porta": rn.REPLICAS[r], "unidade": rt.unit_active(f"console-gw@{r}"), **reps[r]} for r in reps},
        "controlador": ({"unidade": rt.unit_active("console-gw-ctl"), "versao": ctl.get("versao"),
                         "iniciado_em": ctl.get("iniciado_em"), "clientes": len(ctl.get("clientes", {}))}
                        if ctl else {"unidade": rt.unit_active("console-gw-ctl"), "erro": "sem resposta"}),
        "api": {p: rt.unit_active(f"console-gw-api@{p}") for p in ("9101", "9102")},
        "versao_banco": esperado,
        "politica": db.session.get(M.GwSetting, 1).politica,
        "divergente": bool(esperado) and any(x != esperado for x in servidas.values() if x),
        "versoes_servidas": servidas,
    }


def gravar_inventario(rt, caminho=INVENTARIO):
    """Instantaneo somente leitura para a API de servicos (/v1/inventario/*)."""
    from datetime import datetime

    def linhas(nome_modelo, campos_fora=("id",)):
        try:
            from app import models as AM
            Mod = getattr(AM, nome_modelo)
        except (ImportError, AttributeError):
            return []
        out = []
        for r in db.session.query(Mod).all():
            out.append({c.name: (getattr(r, c.name).isoformat() if hasattr(getattr(r, c.name), "isoformat")
                                 else getattr(r, c.name))
                        for c in r.__table__.columns if c.name not in campos_fora})
        return out

    dados = {
        "gerado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "dns": linhas("DnsRecord"),
        "dhcp": {"reservas": linhas("DhcpReservation"),
                 "concessoes_ativas": [{"ip": i.get("ip"), "mac": i.get("mac"), "situacao": i.get("situacao")}
                                       for i in rt.leases() if i.get("situacao") == "ativa"]},
    }
    tmp = caminho + ".novo"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, default=str)
    os.replace(tmp, caminho)
    return {"gerado_em": dados["gerado_em"], "dns": len(dados["dns"]), "reservas": len(dados["dhcp"]["reservas"]),
            "concessoes_ativas": len(dados["dhcp"]["concessoes_ativas"])}
