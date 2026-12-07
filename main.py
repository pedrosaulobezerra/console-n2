from werkzeug.utils import secure_filename
from flask import Flask, render_template, request, jsonify, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
import functools
import tempfile
import os

from app.modules.metrics import get_system_metrics, check_services, get_system_logs
from app.modules.ftp_service import upload_via_ftp
from app.modules.email_service import send_and_store_email
from app.modules.ssh_service import execute_ssh_hostname_change
from app.models import AuditEvent, Task  # noqa: F401 (cria as tabelas)
from app.audit import init_audit, audit_bp
from app.dns_routes import dns_bp
from app.dhcp_routes import dhcp_bp

app = Flask(__name__, template_folder='app/templates', static_folder='app/static')
app.config['SECRET_KEY'] = os.environ['SECRET_KEY']
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get(
    'DATABASE_URL', 'sqlite:////opt/console-n2/console.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

from app.db import db
db.init_app(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
init_audit(app)
from app.seguranca import init_seguranca, encerrar_sessao  # sessao, expiracao e CSRF (etapa geral)
init_seguranca(app, login_manager)

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    ativo = db.Column(db.Boolean, nullable=False, default=True, server_default='1')  # usuarios: desativar sem apagar

@login_manager.user_loader
def load_user(user_id):
    u = db.session.get(User, int(user_id))
    return u if u is not None and u.ativo else None  # usuarios: conta desativada perde a sessao

def role_required(allowed_roles):
    def decorator(f):
        @functools.wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated or current_user.role not in allowed_roles:
                return jsonify({'error': 'Acesso negado: O seu perfil (' + current_user.role + ') não tem permissão para esta ação.'}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def init_db():
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(username='admin').first():
            db.session.add(User(username='admin', password_hash=generate_password_hash(os.environ['SEED_ADMIN_PASS']), role='Admin'))
            db.session.add(User(username='operador', password_hash=generate_password_hash(os.environ['SEED_OPERADOR_PASS']), role='Operador'))
            db.session.add(User(username='leitor', password_hash=generate_password_hash(os.environ['SEED_LEITOR_PASS']), role='Leitor'))
            db.session.commit()

@app.route('/')
@login_required
def dashboard():
    return render_template('dashboard.html', user=current_user)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and user.ativo and check_password_hash(user.password_hash, password):  # usuarios: inativo nao entra
            login_user(user)
            return redirect(url_for('dashboard'))
        flash('Credenciais inválidas.')
    return render_template('login.html')

@app.route('/logout', methods=['POST'])  # POST + token CSRF (seguranca)
@login_required
def logout():
    encerrar_sessao()  # revoga a sessao no servidor e apaga o cookie
    return redirect(url_for('login'))

@app.route('/api/metrics')
@login_required
def api_metrics():
    return jsonify({
        'metrics': get_system_metrics(),
        'services': check_services(),
        'logs': get_system_logs()
    })

@app.route('/api/ftp/upload', methods=['POST'])
@login_required
@role_required(['Admin', 'Operador'])
def api_ftp():
    if 'file' not in request.files:
        return jsonify({'error': 'Nenhum ficheiro selecionado'}), 400
    file = request.files['file']
    filename = secure_filename(file.filename or '')
    if not filename:
        return jsonify({'error': 'Nome de arquivo inválido'}), 400
    with tempfile.TemporaryDirectory(prefix='upload-') as pasta:
        save_path = os.path.join(pasta, filename)
        file.save(save_path)
        res = upload_via_ftp(save_path, filename)
    return jsonify(res), (200 if res.get('success') else 502)

@app.route('/api/email/send', methods=['POST'])
@login_required
@role_required(['Admin', 'Operador'])
def api_email():
    data = request.json
    res = send_and_store_email(
        sender=data.get('sender'),
        password=data.get('password'),
        recipient=data.get('recipient'),
        subject=data.get('subject'),
        body=data.get('body')
    )
    return jsonify(res)

@app.route('/api/ssh/hostname', methods=['POST'])
@login_required
@role_required(['Admin'])
def api_ssh():
    data = request.json
    new_name = data.get('hostname')
    res = execute_ssh_hostname_change(new_name, user='pedro')
    return jsonify(res)

from app.mail_routes import mail_bp
app.register_blueprint(mail_bp)
from app.ftp_routes import ftp_bp
app.register_blueprint(ftp_bp)
app.register_blueprint(audit_bp)
app.register_blueprint(dns_bp)
app.register_blueprint(dhcp_bp)
from app.svc_routes import svc_bp  # modulo servicos da base
app.register_blueprint(svc_bp)
from app.usuarios import init_usuarios  # usuarios e perfis (so Admin)
init_usuarios(app, User)
from app.lab_routes import init_lab  # laboratorio virtual
init_lab(app)
from app.gw_routes import init_gw  # gateway de APIs (servico exclusivo)
init_gw(app)
from app.painel_https import init_painel_https  # painel atras do HTTPS do gateway (commit 4)
init_painel_https(app)
if __name__ == '__main__':
    init_db()
    from app.painel_https import bind_painel  # Flask so em 127.0.0.1; da rede, so pelo HTTPS (porta 443)
    app.run(host=bind_painel(), port=5000, debug=False)
