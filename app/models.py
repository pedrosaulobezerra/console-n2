"""Modelos novos do console: auditoria e tarefas."""
from datetime import datetime, timezone

from sqlalchemy import DDL, event

from app.db import db


def agora():
    """UTC sem fuso (o SQLite nao guarda tzinfo)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AuditEvent(db.Model):
    __tablename__ = "audit_event"
    id = db.Column(db.Integer, primary_key=True)
    ts = db.Column(db.DateTime, nullable=False, default=agora, index=True)
    correlation_id = db.Column(db.String(36), nullable=False, index=True)
    username = db.Column(db.String(50), index=True)
    role = db.Column(db.String(20))
    action = db.Column(db.String(60), nullable=False, index=True)
    resource = db.Column(db.String(120))
    result = db.Column(db.String(20), nullable=False)  # sucesso | recusado | falha
    http_status = db.Column(db.Integer)
    source_ip = db.Column(db.String(45))
    detail = db.Column(db.Text)  # JSON sem segredos


# O painel nao tem rota para editar/excluir; estes gatilhos impedem tambem
# alteracao acidental pelo proprio codigo. Um administrador do banco ainda
# pode remove-los: a protecao nao torna o registro inviolavel.
for _op in ("UPDATE", "DELETE"):
    event.listen(
        AuditEvent.__table__,
        "after_create",
        DDL(
            f"CREATE TRIGGER IF NOT EXISTS audit_event_sem_{_op.lower()} "
            f"BEFORE {_op} ON audit_event "
            "BEGIN SELECT RAISE(ABORT, 'audit_event e imutavel'); END;"
        ),
    )


class Task(db.Model):
    """Operacao assincrona do console (DNS, DHCP, laboratorio...)."""
    __tablename__ = "task"
    ESTADOS = ("solicitada", "em_execucao", "concluida", "falha", "desconhecido")
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(40), nullable=False, index=True)
    resource = db.Column(db.String(120))
    status = db.Column(db.String(20), nullable=False, default="solicitada", index=True)
    requested_by = db.Column(db.String(50), nullable=False)
    correlation_id = db.Column(db.String(36))
    idempotency_key = db.Column(db.String(64), unique=True)
    params = db.Column(db.Text)  # JSON sem segredos
    result = db.Column(db.Text)  # JSON
    created_at = db.Column(db.DateTime, nullable=False, default=agora)
    started_at = db.Column(db.DateTime)
    finished_at = db.Column(db.DateTime)


# ---- DNS gerenciado pelo console ----
from sqlalchemy import UniqueConstraint  # noqa: E402


class DnsRecord(db.Model):
    __tablename__ = "dns_record"
    __table_args__ = (UniqueConstraint("zone", "name", "rtype", "value", name="uq_dns_registro"),)
    id = db.Column(db.Integer, primary_key=True)
    zone = db.Column(db.String(80), nullable=False, index=True)
    name = db.Column(db.String(63), nullable=False)  # '@', rotulo ou ultimo octeto (zona reversa)
    rtype = db.Column(db.String(8), nullable=False)
    value = db.Column(db.String(255), nullable=False)
    ttl = db.Column(db.Integer, nullable=False, default=300)
    priority = db.Column(db.Integer)  # so MX
    created_by = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, nullable=False, default=agora)
    updated_at = db.Column(db.DateTime, nullable=False, default=agora, onupdate=agora)


class ConfigVersion(db.Model):
    """Versao aplicada de uma configuracao (aqui, uma zona), com o estado completo para restaurar."""
    __tablename__ = "config_version"
    __table_args__ = (UniqueConstraint("service", "scope", "version", name="uq_config_versao"),)
    id = db.Column(db.Integer, primary_key=True)
    service = db.Column(db.String(20), nullable=False)
    scope = db.Column(db.String(80), nullable=False)
    version = db.Column(db.Integer, nullable=False)
    serial = db.Column(db.Integer)
    content = db.Column(db.Text)  # texto da zona aplicada
    snapshot = db.Column(db.Text)  # JSON dos registros
    created_by = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, nullable=False, default=agora)
    task_id = db.Column(db.Integer)
    note = db.Column(db.String(200))


# ---- DHCP gerenciado pelo console ----
class DhcpReservation(db.Model):
    __tablename__ = "dhcp_reservation"
    id = db.Column(db.Integer, primary_key=True)
    mac = db.Column(db.String(17), nullable=False, unique=True)
    ip = db.Column(db.String(15), nullable=False, unique=True)
    hostname = db.Column(db.String(63))
    created_by = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, nullable=False, default=agora)
    updated_at = db.Column(db.DateTime, nullable=False, default=agora, onupdate=agora)
