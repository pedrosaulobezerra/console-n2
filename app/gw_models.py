"""Modelos do Gateway de APIs (tabelas novas gw_*; nao mexem nas existentes).

O banco do console e a fonte da verdade da configuracao do gateway. A chave de API
nunca e guardada: so prefixo (para o usuario reconhecer) e SHA-256.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import text

from app.db import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(d):
    return d.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if d else None


T_SOLICITADA, T_EXECUTANDO, T_CONCLUIDA, T_FALHOU = "solicitada", "executando", "concluida", "falhou"


class GwPlan(db.Model):
    __tablename__ = "gw_plan"
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(31), unique=True, nullable=False)
    taxa = db.Column(db.Integer, nullable=False)
    rajada = db.Column(db.Integer, nullable=False)
    dia = db.Column(db.Integer)                      # NULL = sem cota diaria
    atualizado_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    atualizado_por = db.Column(db.String(64))

    def to_dict(self):
        return {"nome": self.nome, "taxa": self.taxa, "rajada": self.rajada, "dia": self.dia,
                "atualizado_em": iso(self.atualizado_em), "atualizado_por": self.atualizado_por}


class GwConsumer(db.Model):
    __tablename__ = "gw_consumer"
    __table_args__ = (db.UniqueConstraint("owner_id", "idem_key", name="uq_gw_consumer_idem"),)
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(31), nullable=False)
    plano = db.Column(db.String(31), nullable=False)
    prefixo = db.Column(db.String(8), nullable=False)
    hash = db.Column(db.String(64), unique=True, nullable=False)
    ativa = db.Column(db.Boolean, nullable=False, default=True)
    owner_id = db.Column(db.Integer, nullable=False)
    owner_nome = db.Column(db.String(64), nullable=False)
    idem_key = db.Column(db.String(64))
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    revogada_em = db.Column(db.DateTime)
    revogada_por = db.Column(db.String(64))

    def to_dict(self):
        return {"id": self.id, "nome": self.nome, "plano": self.plano, "chave": f"gw_{self.prefixo}_…",
                "ativa": self.ativa, "dono_id": self.owner_id, "dono": self.owner_nome,
                "criada_em": iso(self.criada_em), "revogada_em": iso(self.revogada_em),
                "revogada_por": self.revogada_por}


class GwSetting(db.Model):
    __tablename__ = "gw_setting"
    id = db.Column(db.Integer, primary_key=True)     # sempre 1
    politica = db.Column(db.String(20), nullable=False, default="local_dividido")
    atualizado_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    atualizado_por = db.Column(db.String(64))


class GwVersion(db.Model):
    """Versao aplicada com sucesso (instantaneo completo). Imutavel (gatilhos SQLite)."""
    __tablename__ = "gw_version"
    id = db.Column(db.Integer, primary_key=True)
    numero = db.Column(db.Integer, unique=True, nullable=False)
    instantaneo = db.Column(db.Text, nullable=False)   # JSON: planos, politica, consumidores (hash, nome, plano)
    nota = db.Column(db.String(200), nullable=False)
    usuario = db.Column(db.String(64), nullable=False)
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)

    @property
    def versao(self):
        return f"c{self.numero}"

    def dados(self):
        return json.loads(self.instantaneo)

    def to_dict(self):
        d = self.dados()
        return {"versao": self.versao, "numero": self.numero, "nota": self.nota, "usuario": self.usuario,
                "criada_em": iso(self.criada_em), "politica": d.get("politica"),
                "planos": d.get("planos"), "clientes_ativos": len(d.get("consumidores", []))}


class GwTask(db.Model):
    __tablename__ = "gw_task"
    __table_args__ = (db.UniqueConstraint("user_id", "idem_key", name="uq_gw_task_idem"),)
    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(30), nullable=False)
    estado = db.Column(db.String(20), nullable=False, default=T_SOLICITADA)
    user_id = db.Column(db.Integer, nullable=False)
    usuario = db.Column(db.String(64), nullable=False)
    idem_key = db.Column(db.String(64))
    alvo = db.Column(db.String(64))
    versao = db.Column(db.String(20))
    mensagem = db.Column(db.String(500))
    criada_em = db.Column(db.DateTime, nullable=False, default=utcnow)
    concluida_em = db.Column(db.DateTime)

    def to_dict(self):
        return {"id": self.id, "tipo": self.tipo, "estado": self.estado, "usuario": self.usuario,
                "alvo": self.alvo, "versao": self.versao, "mensagem": self.mensagem,
                "criada_em": iso(self.criada_em), "concluida_em": iso(self.concluida_em)}


def create_triggers(conn):
    for op in ("UPDATE", "DELETE"):
        conn.execute(text(
            f"CREATE TRIGGER IF NOT EXISTS gw_version_no_{op.lower()} BEFORE {op} ON gw_version "
            f"BEGIN SELECT RAISE(ABORT, 'gw_version e imutavel'); END"))
