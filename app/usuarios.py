"""Usuarios do console (so Administrador): listar, criar, trocar perfil, desativar/reativar e definir senha.

- Senha com hash do Werkzeug (scrypt/pbkdf2), nunca devolvida nem registrada; a auditoria guarda so o que mudou.
- Protecoes contra perder o acesso: o Admin nao rebaixa nem desativa a si mesmo, e sempre sobra ao menos um Admin ativo.
- Desativar vale na hora: o carregador de usuario do Flask-Login recusa contas inativas a cada requisicao.
"""
import re

from flask import Blueprint, g, jsonify, request
from flask_login import current_user
from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash

from app.db import db

PERFIS = ("Admin", "Operador", "Leitor")
NOME_RE = re.compile(r"^[a-z][a-z0-9._-]{2,31}$")


def senha_ok(s):
    """Minimo 10 caracteres, com letra e numero; sem espacos nas pontas."""
    return isinstance(s, str) and len(s) >= 10 and s == s.strip() and re.search(r"[A-Za-z]", s) and re.search(r"[0-9]", s)


def migrar(engine):
    """Acrescenta user.ativo em bancos criados antes deste modulo (SQLite: ALTER TABLE ADD COLUMN)."""
    insp = inspect(engine)
    if "user" not in insp.get_table_names():
        return False  # banco novo: o create_all cria a coluna pelo modelo
    if "ativo" in {c["name"] for c in insp.get_columns("user")}:
        return False
    with engine.begin() as con:
        con.execute(text('ALTER TABLE "user" ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1'))
    return True


def init_usuarios(app, User):
    bp = Blueprint("usuarios", __name__)

    def guarda():
        if not current_user.is_authenticated:
            return jsonify({"erro": "nao_autenticado", "error": "Sessão expirada. Entre novamente."}), 401
        if current_user.role != "Admin":
            return jsonify({"erro": "nao_autorizado",
                            "error": f"Acesso negado: o seu perfil ({current_user.role}) não administra usuários."}), 403
        return None

    def publico(u):
        return {"id": u.id, "usuario": u.username, "perfil": u.role, "ativo": bool(getattr(u, "ativo", True))}

    def admins_ativos(excluir_id=None):
        q = User.query.filter(User.role == "Admin", User.ativo.is_(True))
        if excluir_id:
            q = q.filter(User.id != excluir_id)
        return q.count()

    def corpo():
        d = request.get_json(silent=True)
        return d if isinstance(d, dict) else {}

    def erro(status, codigo, msg):
        return jsonify({"erro": codigo, "error": msg}), status

    @bp.get("/api/usuarios")
    def listar():
        if (r := guarda()):
            return r
        return jsonify({"itens": [publico(u) for u in User.query.order_by(User.username).all()], "perfis": PERFIS})

    @bp.post("/api/usuarios")
    def criar():
        if (r := guarda()):
            return r
        d = corpo()
        nome, perfil, senha = (d.get("usuario") or "").strip(), d.get("perfil"), d.get("senha")
        if not NOME_RE.fullmatch(nome):
            return erro(422, "usuario_invalido", "Usuário: 3 a 32 caracteres, começando por letra; minúsculas, números, ponto, _ ou -.")
        if perfil not in PERFIS:
            return erro(422, "perfil_invalido", "Perfil deve ser Admin, Operador ou Leitor.")
        if not senha_ok(senha):
            return erro(422, "senha_fraca", "Senha: mínimo 10 caracteres, com letras e números.")
        if User.query.filter_by(username=nome).first():
            return erro(409, "usuario_existe", "Já existe um usuário com esse nome.")
        u = User(username=nome, role=perfil, password_hash=generate_password_hash(senha), ativo=True)
        db.session.add(u)
        db.session.commit()
        g.audit_resource = f"usuario:{nome}"
        g.audit_detail = {"depois": publico(u)}
        return jsonify(publico(u)), 201

    @bp.put("/api/usuarios/<int:uid>")
    def alterar(uid):
        if (r := guarda()):
            return r
        u = db.session.get(User, uid)
        if not u:
            return erro(404, "usuario_inexistente", "Usuário não encontrado.")
        d = corpo()
        antes = publico(u)
        perfil = d.get("perfil", u.role)
        ativo = d.get("ativo", bool(u.ativo))
        if perfil not in PERFIS or not isinstance(ativo, bool):
            return erro(422, "valor_invalido", "Perfil deve ser Admin, Operador ou Leitor; ativo, verdadeiro ou falso.")
        if u.id == current_user.id and (perfil != "Admin" or not ativo):
            return erro(409, "proprio_acesso", "Você não pode rebaixar nem desativar a própria conta.")
        if u.role == "Admin" and (perfil != "Admin" or not ativo) and admins_ativos(excluir_id=u.id) == 0:
            return erro(409, "ultimo_admin", "É preciso manter pelo menos um Administrador ativo.")
        u.role, u.ativo = perfil, ativo
        db.session.commit()
        g.audit_resource = f"usuario:{u.username}"
        g.audit_detail = {"antes": antes, "depois": publico(u)}
        return jsonify(publico(u))

    @bp.post("/api/usuarios/<int:uid>/senha")
    def senha(uid):
        if (r := guarda()):
            return r
        u = db.session.get(User, uid)
        if not u:
            return erro(404, "usuario_inexistente", "Usuário não encontrado.")
        nova = corpo().get("senha")
        if not senha_ok(nova):
            return erro(422, "senha_fraca", "Senha: mínimo 10 caracteres, com letras e números.")
        u.password_hash = generate_password_hash(nova)
        db.session.commit()
        g.audit_resource = f"usuario:{u.username}"
        g.audit_detail = {"campo": "senha definida pelo Administrador"}  # o valor nunca e registrado
        return jsonify({"ok": True, "usuario": u.username})

    app.register_blueprint(bp)
    with app.app_context():
        if migrar(db.engine):
            print("usuarios: coluna user.ativo criada", flush=True)
    return bp
