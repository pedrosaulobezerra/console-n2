"""Modelos do laboratorio virtual (tabelas novas, nao mexem nas existentes).

owner_id/user_id guardam o id do usuario do console sem chave estrangeira,
para nao depender do nome da tabela de usuarios que fica no main.py.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import event, text

from app.db import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# estados da instancia (contrato da API)
SOLICITADA = "solicitada"
EM_CRIACAO = "em_criacao"
INICIANDO = "iniciando"
DISPONIVEL = "disponivel"
DESLIGADA = "desligada"
FALHA = "falha"
EM_EXCLUSAO = "em_exclusao"
EXCLUIDA = "excluida"
ESTADOS = (SOLICITADA, EM_CRIACAO, INICIANDO, DISPONIVEL, DESLIGADA, FALHA, EM_EXCLUSAO, EXCLUIDA)
NAO_TERMINAIS = tuple(e for e in ESTADOS if e != EXCLUIDA)

# estados da tarefa (mesmo ciclo das tarefas de DNS/DHCP)
T_SOLICITADA, T_EXECUTANDO, T_CONCLUIDA, T_FALHOU, T_CANCELADA = (
    "solicitada", "executando", "concluida", "falhou", "cancelada")
T_ATIVAS = (T_SOLICITADA, T_EXECUTANDO)


class LabImage(db.Model):
    __tablename__ = "lab_image"
    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(80), unique=True, nullable=False)  # BASE-LINUX-v1@base-v4
    vm_base = db.Column(db.String(64), nullable=False)
    snapshot = db.Column(db.String(64), nullable=False)
    versao = db.Column(db.String(64), nullable=False)
    sha256_disco = db.Column(db.String(64))
    descricao = db.Column(db.String(200))
    ativa = db.Column(db.Boolean, nullable=False, default=True)
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self):
        return {"id": self.id, "codigo": self.codigo, "vm_base": self.vm_base, "snapshot": self.snapshot,
                "versao": self.versao, "sha256_disco": self.sha256_disco, "descricao": self.descricao,
                "ativa": self.ativa}


class LabProfile(db.Model):
    __tablename__ = "lab_profile"
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(20), unique=True, nullable=False)
    vcpus = db.Column(db.Integer, nullable=False)
    memoria_mb = db.Column(db.Integer, nullable=False)
    ativo = db.Column(db.Boolean, nullable=False, default=True)

    def to_dict(self):
        return {"nome": self.nome, "vcpus": self.vcpus, "memoria_mb": self.memoria_mb, "ativo": self.ativo}


class LabQuota(db.Model):
    __tablename__ = "lab_quota"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, unique=True, nullable=False)
    max_instancias = db.Column(db.Integer, nullable=False)
    max_vcpus = db.Column(db.Integer, nullable=False)
    max_memoria_mb = db.Column(db.Integer, nullable=False)
    atualizada_em = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    atualizada_por = db.Column(db.String(64))


class LabCapacity(db.Model):
    __tablename__ = "lab_capacity"
    id = db.Column(db.Integer, primary_key=True)  # sempre 1
    vcpus = db.Column(db.Integer, nullable=False)
    memoria_mb = db.Column(db.Integer, nullable=False)
    instancias = db.Column(db.Integer, nullable=False)


class LabInstance(db.Model):
    __tablename__ = "lab_instance"
    __table_args__ = (db.UniqueConstraint("owner_id", "idem_key", name="uq_lab_instance_idem"),)
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(40), unique=True)
    owner_id = db.Column(db.Integer, nullable=False, index=True)
    owner_nome = db.Column(db.String(64))
    image_id = db.Column(db.Integer, db.ForeignKey("lab_image.id"), nullable=False)
    profile_id = db.Column(db.Integer, db.ForeignKey("lab_profile.id"), nullable=False)
    estado = db.Column(db.String(20), nullable=False, default=SOLICITADA, index=True)
    etapa = db.Column(db.String(30))
    mac = db.Column(db.String(17))
    ip = db.Column(db.String(15))
    senha_cifrada = db.Column(db.Text)
    personalizada = db.Column(db.Boolean, nullable=False, default=False)
    idem_key = db.Column(db.String(64))
    idem_hash = db.Column(db.String(64))
    erro = db.Column(db.String(400))
    tentativas = db.Column(db.Integer, nullable=False, default=0)
    prazo = db.Column(db.DateTime)
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    atualizada_em = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    pronta_em = db.Column(db.DateTime)
    verificada_em = db.Column(db.DateTime)
    excluida_em = db.Column(db.DateTime)

    image = db.relationship("LabImage")
    profile = db.relationship("LabProfile")

    def to_dict(self, admin_view: bool = False):
        d = {"id": self.id, "nome": self.nome, "estado": self.estado, "etapa": self.etapa,
             "imagem": self.image.codigo if self.image else None,
             "perfil": self.profile.nome if self.profile else None,
             "vcpus": self.profile.vcpus if self.profile else None,
             "memoria_mb": self.profile.memoria_mb if self.profile else None,
             "mac": self.mac, "ip": self.ip if self.estado == DISPONIVEL else None,
             "erro": self.erro, "criada_em": _iso(self.criada_em), "atualizada_em": _iso(self.atualizada_em),
             "pronta_em": _iso(self.pronta_em), "verificada_em": _iso(self.verificada_em),
             "prazo": _iso(self.prazo), "excluida_em": _iso(self.excluida_em),
             "dono_id": self.owner_id, "dono": self.owner_nome}
        return d


class LabReservation(db.Model):
    __tablename__ = "lab_reservation"
    id = db.Column(db.Integer, primary_key=True)
    instance_id = db.Column(db.Integer, db.ForeignKey("lab_instance.id"), unique=True, nullable=False)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    vcpus = db.Column(db.Integer, nullable=False)
    memoria_mb = db.Column(db.Integer, nullable=False)
    ativa = db.Column(db.Boolean, nullable=False, default=True, index=True)
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    liberada_em = db.Column(db.DateTime)


class LabTask(db.Model):
    __tablename__ = "lab_task"
    __table_args__ = (db.UniqueConstraint("user_id", "idem_key", name="uq_lab_task_idem"),)
    id = db.Column(db.Integer, primary_key=True)
    instance_id = db.Column(db.Integer, db.ForeignKey("lab_instance.id"), nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False)  # criar | ligar | desligar | excluir
    estado = db.Column(db.String(20), nullable=False, default=T_SOLICITADA, index=True)
    user_id = db.Column(db.Integer)  # None = sistema (reconciliacao)
    usuario = db.Column(db.String(64))
    origem = db.Column(db.String(20), nullable=False, default="api")  # api | reconciliacao
    idem_key = db.Column(db.String(64))
    mensagem = db.Column(db.String(400))
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    iniciada_em = db.Column(db.DateTime)
    concluida_em = db.Column(db.DateTime)

    def to_dict(self):
        return {"id": self.id, "instancia_id": self.instance_id, "tipo": self.tipo, "estado": self.estado,
                "usuario": self.usuario, "origem": self.origem, "mensagem": self.mensagem,
                "criada_em": _iso(self.criada_em), "iniciada_em": _iso(self.iniciada_em),
                "concluida_em": _iso(self.concluida_em)}


class LabEvent(db.Model):
    """Historico imutavel do laboratorio (gatilhos SQLite impedem UPDATE/DELETE)."""
    __tablename__ = "lab_event"
    id = db.Column(db.Integer, primary_key=True)
    momento = db.Column(db.DateTime, nullable=False, default=utcnow)
    instance_id = db.Column(db.Integer, index=True)
    tipo = db.Column(db.String(40), nullable=False)
    usuario = db.Column(db.String(64))
    de_estado = db.Column(db.String(20))
    para_estado = db.Column(db.String(20))
    detalhe = db.Column(db.String(400))

    def to_dict(self):
        return {"id": self.id, "momento": _iso(self.momento), "instancia_id": self.instance_id,
                "tipo": self.tipo, "usuario": self.usuario, "de": self.de_estado, "para": self.para_estado,
                "detalhe": self.detalhe}


def _iso(dt):
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


_TRIGGERS = [
    "CREATE TRIGGER IF NOT EXISTS lab_event_no_update BEFORE UPDATE ON lab_event "
    "BEGIN SELECT RAISE(ABORT, 'lab_event e imutavel'); END",
    "CREATE TRIGGER IF NOT EXISTS lab_event_no_delete BEFORE DELETE ON lab_event "
    "BEGIN SELECT RAISE(ABORT, 'lab_event e imutavel'); END",
]


def create_triggers(conn) -> None:
    if conn.dialect.name == "sqlite":
        for ddl in _TRIGGERS:
            conn.execute(text(ddl))


@event.listens_for(LabEvent.__table__, "after_create")
def _after_create(target, connection, **kw):
    create_triggers(connection)
