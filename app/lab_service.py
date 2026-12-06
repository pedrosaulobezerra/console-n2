"""Regras do laboratorio virtual: admissao (cota + reserva + idempotencia),
operacoes, maquina de estados executada pelo worker e reconciliacao banco x host.

Principio igual ao do DNS/DHCP: o estado no banco so muda depois da resposta do
agente (ou da verificacao real de prontidao). Senha e token nunca vao para log.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import logging
import os
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func

from app.db import db
from app.lab_agent_client import AgentError, LabAgentClient
from app import lab_models as M
from app import lab_personalize as P
from app import lab_readiness as R

log = logging.getLogger("console.lab")

IDEM_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
ADMIN, OPERADOR, LEITOR = "admin", "operador", "leitor"

STATE_LOCK = threading.RLock()  # serializa mudancas de estado entre requisicoes e worker

PRAZO_PRONTIDAO_S = int(os.environ.get("LAB_READY_TIMEOUT_S", "600"))
MAX_TENTATIVAS_AGENTE = 5


class LabError(Exception):
    def __init__(self, status: int, codigo: str, mensagem: str, extra: dict | None = None):
        super().__init__(mensagem)
        self.status, self.codigo, self.mensagem, self.extra = status, codigo, mensagem, extra or {}

    def to_dict(self):
        return {"erro": self.codigo, "mensagem": self.mensagem, **self.extra}


# ------------------------------------------------------------------ usuario e perfil
def _strip(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


def user_role(user) -> str:
    """Le o perfil do usuario do console (Admin/Operador/Leitor). Desconhecido = leitor."""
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


# ------------------------------------------------------------------ senha cifrada
def _fernet():
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    secret = os.environ.get("LAB_SECRET_KEY") or os.environ.get("SECRET_KEY")
    if not secret:
        raise LabError(500, "config_ausente", "SECRET_KEY nao definida")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"console-n2-lab",
               info=b"lab-instance-password").derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(pw: str) -> str:
    return _fernet().encrypt(pw.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


# ------------------------------------------------------------------ dependencias
@dataclass
class Runtime:
    agent: LabAgentClient
    read_leases: callable = R.read_leases
    rdp_ready: callable = R.rdp_ready
    personalize: callable = P.personalize
    generate_password: callable = P.generate_password
    lock_dir: str | None = None
    status: dict = field(default_factory=dict)


@contextlib.contextmanager
def admission_lock(rt: Runtime):
    """Trava de processo + trava de arquivo (vale entre processos, se houver mais de um)."""
    with STATE_LOCK:
        fh = None
        if rt.lock_dir and os.path.isdir(rt.lock_dir):
            import fcntl
            fh = open(os.path.join(rt.lock_dir, "lab-admission.lock"), "a+")
            fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fh:
                fh.close()


# ------------------------------------------------------------------ sementes
def seed_defaults() -> None:
    if not M.LabImage.query.first():
        db.session.add(M.LabImage(codigo="BASE-LINUX-v1@base-v4", vm_base="BASE-LINUX-v1", snapshot="base-v4",
                                  versao="BASE-LINUX-v1 base-v4 (2026-12-04)",
                                  sha256_disco="F51CBC461796ED807375544A58B78A21C112703A6F86E01051D8045E0418C005",
                                  descricao="Ubuntu 24.04 + Xfce + xrdp, clone linkado"))
    if not M.LabProfile.query.first():
        db.session.add_all([M.LabProfile(nome="pequeno", vcpus=1, memoria_mb=2048),
                            M.LabProfile(nome="medio", vcpus=2, memoria_mb=3072)])
    if not db.session.get(M.LabCapacity, 1):
        db.session.add(M.LabCapacity(id=1, vcpus=int(os.environ.get("LAB_CAP_VCPUS", "3")),
                                     memoria_mb=int(os.environ.get("LAB_CAP_MEM_MB", "5120")),
                                     instancias=int(os.environ.get("LAB_CAP_INSTANCES", "2"))))
    db.session.commit()


DEFAULT_QUOTA = {"max_instancias": 1, "max_vcpus": 2, "max_memoria_mb": 3072}


def quota_for(uid: int) -> dict:
    q = M.LabQuota.query.filter_by(user_id=uid).first()
    if not q:
        return {**DEFAULT_QUOTA, "padrao": True}
    return {"max_instancias": q.max_instancias, "max_vcpus": q.max_vcpus,
            "max_memoria_mb": q.max_memoria_mb, "padrao": False}


def usage(uid: int | None = None) -> dict:
    q = db.session.query(func.count(M.LabReservation.id), func.coalesce(func.sum(M.LabReservation.vcpus), 0),
                         func.coalesce(func.sum(M.LabReservation.memoria_mb), 0)).filter(M.LabReservation.ativa)
    if uid is not None:
        q = q.filter(M.LabReservation.user_id == uid)
    n, v, m = q.one()
    return {"instancias": int(n), "vcpus": int(v), "memoria_mb": int(m)}


def event(tipo, inst=None, usuario=None, de=None, para=None, detalhe=None):
    db.session.add(M.LabEvent(tipo=tipo, instance_id=inst.id if inst else None, usuario=usuario,
                              de_estado=de, para_estado=para, detalhe=(detalhe or "")[:400] or None))


def set_state(inst, novo, usuario="sistema", detalhe=None, etapa=None):
    antigo = inst.estado
    inst.estado = novo
    inst.etapa = etapa
    if antigo != novo:
        event("estado", inst, usuario, antigo, novo, detalhe)
        log.info("lab: %s %s -> %s %s", inst.nome, antigo, novo, detalhe or "")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _strip(name))[:12] or "u"


def _active_task(inst_id):
    return M.LabTask.query.filter(M.LabTask.instance_id == inst_id, M.LabTask.estado.in_(M.T_ATIVAS)).first()


def check_idem_key(key):
    if key is not None and not IDEM_RE.fullmatch(key):
        raise LabError(400, "entrada_invalida", "Idempotency-Key deve ter 8 a 64 caracteres [A-Za-z0-9_-]")
    return key


# ------------------------------------------------------------------ admissao
def create_instance(rt: Runtime, user, perfil: str, imagem: str | None, idem_key: str | None):
    """Devolve (status_http, instancia, tarefa)."""
    check_idem_key(idem_key)
    if not isinstance(perfil, str) or not re.fullmatch(r"[a-z]{3,20}", perfil):
        raise LabError(400, "entrada_invalida", "perfil invalido")
    if imagem is not None and (not isinstance(imagem, str) or not re.fullmatch(r"[A-Za-z0-9@._-]{3,80}", imagem)):
        raise LabError(400, "entrada_invalida", "imagem invalida")
    uid, uname = user_id(user), user_name(user)
    fingerprint = hashlib.sha256(f"{perfil}|{imagem or ''}".encode()).hexdigest()
    with admission_lock(rt):
        if idem_key:
            prev = M.LabInstance.query.filter_by(owner_id=uid, idem_key=idem_key).first()
            if prev:
                if prev.idem_hash != fingerprint:
                    raise LabError(409, "idempotencia_conflito",
                                   "Idempotency-Key ja usada com outro corpo")
                task = M.LabTask.query.filter_by(instance_id=prev.id, tipo="criar").first()
                return 200, prev, task
        prof = M.LabProfile.query.filter_by(nome=perfil, ativo=True).first()
        if not prof:
            raise LabError(400, "entrada_invalida", "perfil inexistente ou inativo")
        img = (M.LabImage.query.filter_by(codigo=imagem, ativa=True).first() if imagem
               else M.LabImage.query.filter_by(ativa=True).order_by(M.LabImage.id.desc()).first())
        if not img:
            raise LabError(400, "entrada_invalida", "imagem inexistente ou inativa")
        cota, uso = quota_for(uid), usage(uid)
        if (uso["instancias"] + 1 > cota["max_instancias"] or uso["vcpus"] + prof.vcpus > cota["max_vcpus"]
                or uso["memoria_mb"] + prof.memoria_mb > cota["max_memoria_mb"]):
            raise LabError(409, "cota_excedida", "a cota do usuario nao comporta este perfil",
                           {"cota": cota, "uso": uso})
        cap, tot = db.session.get(M.LabCapacity, 1), usage()
        if (tot["instancias"] + 1 > cap.instancias or tot["vcpus"] + prof.vcpus > cap.vcpus
                or tot["memoria_mb"] + prof.memoria_mb > cap.memoria_mb):
            raise LabError(507, "capacidade_insuficiente", "o host nao tem capacidade reservavel para este perfil",
                           {"capacidade": {"instancias": cap.instancias, "vcpus": cap.vcpus,
                                           "memoria_mb": cap.memoria_mb}, "reservado": tot})
        inst = M.LabInstance(owner_id=uid, owner_nome=uname, image_id=img.id, profile_id=prof.id,
                             estado=M.SOLICITADA, idem_key=idem_key, idem_hash=fingerprint)
        db.session.add(inst)
        db.session.flush()
        inst.nome = f"lab-{_slug(uname)}-{inst.id}"
        db.session.add(M.LabReservation(instance_id=inst.id, user_id=uid, vcpus=prof.vcpus,
                                        memoria_mb=prof.memoria_mb))
        task = M.LabTask(instance_id=inst.id, tipo="criar", user_id=uid, usuario=uname)
        db.session.add(task)
        event("admissao", inst, uname, None, M.SOLICITADA, f"perfil={perfil} imagem={img.codigo}")
        db.session.commit()
        return 202, inst, task


# ------------------------------------------------------------------ operacoes
ALLOWED = {"ligar": (M.DESLIGADA,), "desligar": (M.DISPONIVEL, M.INICIANDO), "senha": (M.DISPONIVEL,),
           "excluir": tuple(e for e in M.NAO_TERMINAIS if e != M.EM_EXCLUSAO)}


def request_operation(rt: Runtime, user, inst, tipo: str, idem_key: str | None):
    check_idem_key(idem_key)
    uid, uname = user_id(user), user_name(user)
    with STATE_LOCK:
        if idem_key:
            prev = M.LabTask.query.filter_by(user_id=uid, idem_key=idem_key).first()
            if prev:
                if prev.instance_id != inst.id or prev.tipo != tipo:
                    raise LabError(409, "idempotencia_conflito", "Idempotency-Key ja usada em outra operacao")
                return 200, prev
        db.session.refresh(inst)
        if inst.estado not in ALLOWED[tipo]:
            if tipo == "excluir" and inst.estado == M.EM_EXCLUSAO:
                return 200, _active_task(inst.id)
            raise LabError(409, "estado_invalido", f"operacao {tipo} nao permitida no estado {inst.estado}")
        active = _active_task(inst.id)
        if active:
            if tipo != "excluir":
                raise LabError(409, "operacao_em_andamento", f"tarefa {active.id} ({active.tipo}) em andamento")
            active.estado, active.mensagem, active.concluida_em = M.T_CANCELADA, "cancelada pela exclusao", M.utcnow()
        task = M.LabTask(instance_id=inst.id, tipo=tipo, user_id=uid, usuario=uname, idem_key=idem_key)
        db.session.add(task)
        if tipo == "excluir":
            set_state(inst, M.EM_EXCLUSAO, uname, "exclusao solicitada")
        elif tipo == "ligar":
            inst.erro = None
        db.session.commit()
        return 202, task


def connection_data(inst) -> dict:
    if inst.estado != M.DISPONIVEL or not inst.ip or not inst.senha_cifrada:
        raise LabError(409, "nao_disponivel", f"a instancia esta em {inst.estado}; aguarde ficar disponivel")
    return {"protocolo": "rdp", "host": inst.ip, "porta": R.RDP_PORT, "usuario": P.SSH_USER,
            "senha": decrypt(inst.senha_cifrada), "nome": inst.nome,
            "verificado_em": M._iso(inst.verificada_em)}


# ------------------------------------------------------------------ worker: passos
def _finish_task(task, estado, msg=None):
    task.estado, task.mensagem, task.concluida_em = estado, (msg or "")[:400] or None, M.utcnow()


def _fail(inst, task, msg):
    inst.erro = msg[:400]
    set_state(inst, M.FALHA, "sistema", msg, etapa=inst.etapa)
    if task:
        _finish_task(task, M.T_FALHOU, msg)
    event("falha", inst, "sistema", None, None, msg)


def _agent_error(inst, task, e: AgentError, transient_ok=True):
    """503/504 sao transitorios (tenta de novo); o resto vira falha."""
    if transient_ok and e.status in (503, 504) and inst.tentativas < MAX_TENTATIVAS_AGENTE:
        inst.tentativas += 1
        inst.erro = f"{e.codigo}: {e.mensagem} (tentativa {inst.tentativas})"
        return
    _fail(inst, task, f"{e.codigo}: {e.mensagem}")


def _still_active(task) -> bool:
    db.session.refresh(task)
    return task.estado in M.T_ATIVAS


def step_task(rt: Runtime, task) -> None:
    """Avanca uma tarefa ativa em um passo curto e idempotente."""
    inst = db.session.get(M.LabInstance, task.instance_id)
    if task.estado == M.T_SOLICITADA:
        task.estado, task.iniciada_em = M.T_EXECUTANDO, M.utcnow()
        inst.tentativas = 0
        if task.tipo == "criar" and inst.estado == M.SOLICITADA:
            set_state(inst, M.EM_CRIACAO, task.usuario or "sistema", etapa="clonar")
        elif task.tipo == "ligar":
            inst.prazo = M.utcnow() + timedelta(seconds=PRAZO_PRONTIDAO_S)
            set_state(inst, M.INICIANDO, task.usuario or "sistema", etapa="ligar")
        db.session.commit()
        return
    {"criar": _step_create, "ligar": _step_boot, "desligar": _step_stop, "excluir": _step_delete,
     "senha": _step_password}[task.tipo](rt, task, inst)


def _step_create(rt, task, inst):
    if inst.estado == M.EM_CRIACAO:
        try:
            _, res = rt.agent.create(inst.nome, inst.profile.nome, idem_key=f"console-criar-{inst.id:06d}")
        except AgentError as e:
            with STATE_LOCK:
                if _still_active(task):
                    _agent_error(inst, task, e)
                db.session.commit()
            return
        with STATE_LOCK:
            if not _still_active(task):
                return db.session.commit()
            inst.mac = R.normalize_mac(res.get("mac"))
            inst.tentativas = 0
            inst.prazo = M.utcnow() + timedelta(seconds=PRAZO_PRONTIDAO_S)
            set_state(inst, M.INICIANDO, "sistema", f"clone criado mac={inst.mac}", etapa="ligar")
            db.session.commit()
        return
    if inst.estado == M.INICIANDO:
        return _step_boot(rt, task, inst)
    if inst.estado == M.DISPONIVEL:
        _finish_task(task, M.T_CONCLUIDA, "instancia disponivel")
        db.session.commit()


def _step_boot(rt, task, inst):
    """Etapas de iniciando: ligar -> aguardando_ip -> personalizando (1a vez) -> aguardando_rdp."""
    if inst.estado != M.INICIANDO:
        _finish_task(task, M.T_CONCLUIDA if inst.estado == M.DISPONIVEL else M.T_FALHOU, f"estado {inst.estado}")
        return db.session.commit()
    if inst.prazo and M.utcnow() > inst.prazo:
        with STATE_LOCK:
            _fail(inst, task, f"prazo de prontidao excedido na etapa {inst.etapa}")
            db.session.commit()
        return
    etapa = inst.etapa or "ligar"
    if etapa == "ligar":
        try:
            res = rt.agent.start(inst.nome)
        except AgentError as e:
            with STATE_LOCK:
                if _still_active(task):
                    _agent_error(inst, task, e)
                db.session.commit()
            return
        with STATE_LOCK:
            if _still_active(task):
                if res.get("mac"):
                    inst.mac = R.normalize_mac(res["mac"])
                inst.etapa, inst.tentativas = "aguardando_ip", 0
            db.session.commit()
        return
    if etapa == "aguardando_ip":
        try:
            ip = R.find_ip(inst.mac, rt.read_leases())
        except R.ReadinessError as e:
            inst.erro = f"leitura de concessoes: {e}"
            return db.session.commit()
        if ip:
            with STATE_LOCK:
                if _still_active(task):
                    inst.ip, inst.erro = ip, None
                    inst.etapa = "aguardando_rdp" if inst.personalizada else "personalizando"
                    event("ip", inst, "sistema", None, None, f"ip={ip} (concessao do Kea para {inst.mac})")
                db.session.commit()
        return
    if etapa == "personalizando":
        pw = rt.generate_password()
        try:
            rt.personalize(inst.ip, inst.nome, pw)
        except P.PersonalizeError as e:
            with STATE_LOCK:
                if _still_active(task):
                    if e.transitorio:
                        inst.erro = e.mensagem[:400]
                    else:
                        _fail(inst, task, f"personalizacao: {e.mensagem}")
                db.session.commit()
            return
        with STATE_LOCK:
            if _still_active(task):
                inst.senha_cifrada = encrypt(pw)
                inst.personalizada, inst.etapa, inst.erro = True, "aguardando_rdp", None
                event("personalizada", inst, "sistema", None, None, f"hostname={inst.nome}")
            db.session.commit()
        return
    if etapa == "aguardando_rdp":
        if rt.rdp_ready(inst.ip):
            with STATE_LOCK:
                if _still_active(task):
                    now = M.utcnow()
                    inst.pronta_em = inst.pronta_em or now
                    inst.verificada_em, inst.prazo, inst.erro = now, None, None
                    set_state(inst, M.DISPONIVEL, "sistema", f"porta 3389 aberta em {inst.ip}")
                    _finish_task(task, M.T_CONCLUIDA, "desktop pronto (3389 verificada)")
                db.session.commit()
        return


def _step_password(rt, task, inst):
    """Redefine a senha de uma instancia disponivel rodando o lab-personalize de novo.
    A instancia continua disponivel; se falhar, so a tarefa falha e a senha antiga vale."""
    if inst.estado != M.DISPONIVEL or not inst.ip:
        _finish_task(task, M.T_FALHOU, f"instancia em {inst.estado}")
        return db.session.commit()
    pw = rt.generate_password()
    try:
        rt.personalize(inst.ip, inst.nome, pw)
    except P.PersonalizeError as e:
        with STATE_LOCK:
            if _still_active(task):
                inst.tentativas += 1
                if not e.transitorio or inst.tentativas >= MAX_TENTATIVAS_AGENTE:
                    _finish_task(task, M.T_FALHOU, f"redefinicao de senha: {e.mensagem}")
                    inst.tentativas = 0
            db.session.commit()
        return
    with STATE_LOCK:
        if _still_active(task):
            inst.senha_cifrada, inst.tentativas = encrypt(pw), 0
            event("senha_redefinida", inst, task.usuario or "sistema")
            _finish_task(task, M.T_CONCLUIDA, "senha redefinida")
        db.session.commit()


def _step_stop(rt, task, inst):
    try:
        res = rt.agent.stop(inst.nome)
    except AgentError as e:
        with STATE_LOCK:
            if _still_active(task):
                if e.status in (503, 504) and inst.tentativas < MAX_TENTATIVAS_AGENTE:
                    inst.tentativas += 1
                else:
                    _finish_task(task, M.T_FALHOU, f"{e.codigo}: {e.mensagem}")  # instancia segue como estava
            db.session.commit()
        return
    with STATE_LOCK:
        if _still_active(task):
            inst.ip, inst.prazo, inst.tentativas = None, None, 0
            set_state(inst, M.DESLIGADA, task.usuario or "sistema", f"agente: {res.get('acao')}")
            _finish_task(task, M.T_CONCLUIDA, f"desligada ({res.get('acao')})")
        db.session.commit()


def _step_delete(rt, task, inst):
    try:
        res = rt.agent.delete(inst.nome)
    except AgentError as e:
        with STATE_LOCK:
            if e.status in (503, 504):
                inst.tentativas += 1
                inst.erro = f"{e.codigo}: aguardando o agente para excluir (tentativa {inst.tentativas})"
            else:
                inst.erro = f"{e.codigo}: {e.mensagem}"
                _finish_task(task, M.T_FALHOU, inst.erro)
                set_state(inst, M.FALHA, "sistema", "exclusao falhou no agente")
            db.session.commit()
        return
    with STATE_LOCK:
        now = M.utcnow()
        inst.senha_cifrada, inst.ip, inst.excluida_em, inst.prazo = None, None, now, None
        P.forget_host(inst.nome)
        set_state(inst, M.EXCLUIDA, task.usuario or "sistema", "; ".join(res.get("passos", []))[:300])
        r = M.LabReservation.query.filter_by(instance_id=inst.id).first()
        if r and r.ativa:
            r.ativa, r.liberada_em = False, now
            event("reserva_liberada", inst, "sistema", None, None, f"{r.vcpus} vCPU, {r.memoria_mb} MiB")
        _finish_task(task, M.T_CONCLUIDA, "excluida")
        db.session.commit()


def tick(rt: Runtime) -> int:
    tasks = M.LabTask.query.filter(M.LabTask.estado.in_(M.T_ATIVAS)).order_by(M.LabTask.id).all()
    for t in tasks:
        try:
            step_task(rt, t)
        except Exception:  # noqa: BLE001 - um erro numa instancia nao derruba o worker
            db.session.rollback()
            log.exception("lab: erro ao avancar tarefa %s", t.id)
    return len(tasks)


# ------------------------------------------------------------------ reconciliacao
def reconcile(rt: Runtime) -> dict:
    report = {"executada_em": M._iso(M.utcnow()), "divergencias": [], "orfas": [], "erro": None}
    try:
        host = {i["nome"]: i for i in rt.agent.list_instances()}
    except AgentError as e:
        report["erro"] = f"{e.codigo}: {e.mensagem}"
        rt.status["reconciliacao"] = report
        return report
    with STATE_LOCK:
        ativas = M.LabInstance.query.filter(M.LabInstance.estado.in_(M.NAO_TERMINAIS)).all()
        nomes_banco = {i.nome for i in ativas}
        for inst in ativas:
            if _active_task(inst.id) or inst.estado in (M.SOLICITADA, M.EM_CRIACAO, M.FALHA, M.EM_EXCLUSAO):
                continue
            h = host.get(inst.nome)
            div = None
            if h is None or h.get("estado") in ("orfa", "incompleta"):
                div = "sumiu do host"
                _fail(inst, None, "reconciliacao: a VM nao existe (completa) no host")
            elif inst.estado == M.DISPONIVEL and h.get("estado") in ("desligada", "abortada", "salva"):
                div = f"host diz {h.get('estado')}"
                inst.ip = None
                set_state(inst, M.DESLIGADA, "reconciliacao", div)
            elif inst.estado == M.DESLIGADA and h.get("estado") in ("ligada", "iniciando"):
                div = "ligada fora do console; verificando prontidao"
                inst.prazo = M.utcnow() + timedelta(seconds=PRAZO_PRONTIDAO_S)
                set_state(inst, M.INICIANDO, "reconciliacao", div, etapa="aguardando_ip")
                db.session.add(M.LabTask(instance_id=inst.id, tipo="ligar", estado=M.T_EXECUTANDO,
                                         origem="reconciliacao", usuario="sistema", iniciada_em=M.utcnow()))
            if div:
                report["divergencias"].append({"instancia": inst.nome, "divergencia": div})
                event("reconciliacao", inst, "sistema", None, None, div)
        for nome, h in host.items():
            if nome not in nomes_banco:
                report["orfas"].append({"nome": nome, "estado": h.get("estado")})
        db.session.commit()
    rt.status["reconciliacao"] = report
    return report


def delete_orphan(rt: Runtime, nome: str, usuario: str) -> dict:
    with STATE_LOCK:
        if M.LabInstance.query.filter(M.LabInstance.nome == nome,
                                      M.LabInstance.estado.in_(M.NAO_TERMINAIS)).first():
            raise LabError(409, "estado_invalido", "essa VM pertence a uma instancia ativa; use DELETE da instancia")
    try:
        res = rt.agent.delete(nome)
    except AgentError as e:
        raise LabError(e.status, e.codigo, e.mensagem) from None
    event("orfa_removida", None, usuario, None, None, f"{nome}: {'; '.join(res.get('passos', []))}"[:400])
    db.session.commit()
    return res


# ------------------------------------------------------------------ capacidade
def capacity_view(rt: Runtime, uid: int) -> dict:
    cap = db.session.get(M.LabCapacity, 1)
    out = {"capacidade": {"instancias": cap.instancias, "vcpus": cap.vcpus, "memoria_mb": cap.memoria_mb},
           "reservado": usage(), "cota": quota_for(uid), "uso_usuario": usage(uid),
           "consumido": None, "desatualizado": True}
    try:
        m = rt.agent.metrics()
        ligadas = m.get("instancias_lab_ligadas") or []
        mem_lig = 0
        for inst in M.LabInstance.query.filter(M.LabInstance.nome.in_(ligadas)).all():
            mem_lig += inst.profile.memoria_mb
        out["consumido"] = {"ram_livre_mb": m.get("ram", {}).get("livre_mb"),
                            "ram_total_mb": m.get("ram", {}).get("total_mb"),
                            "ram_uso_pct": m.get("ram", {}).get("uso_pct"),
                            "cpu_uso_pct": m.get("cpu", {}).get("uso_pct"),
                            "disco_livre_gb": m.get("disco", {}).get("livre_gb"),
                            "instancias_ligadas": ligadas, "memoria_instancias_ligadas_mb": mem_lig,
                            "origem": m.get("origem"), "coletado_em": m.get("coletado_em")}
        out["desatualizado"] = False
    except AgentError as e:
        out["erro_agente"] = f"{e.codigo}: {e.mensagem}"
    return out
