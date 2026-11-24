import re
from datetime import datetime
from functools import wraps


from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user


from app.modules import email_service
from app.mail_accounts import accounts_for_role

mail_bp = Blueprint('mail_api', __name__)

UID_RE = re.compile(r'^\d{1,10}$')
MAIL_FOLDERS = {'INBOX', 'Sent'}
MAIL_ROLES = ('Admin', 'Operador')

def mail_access(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify({'error': 'Sessão expirada.'}), 401
        if getattr(current_user, 'role', None) not in MAIL_ROLES:
            return jsonify({'error': 'Seu perfil não pode acessar o correio.'}), 403
        return f(*args, **kwargs)
    return wrapper



def _denied(account):
    if account not in accounts_for_role(current_user.role):
        return jsonify({'error': 'Sem permissão para esta conta de e-mail.'}), 403
    return None



@mail_bp.route('/api/mailbox/accounts')
@mail_access
def api_email_accounts():
    return jsonify({'accounts': accounts_for_role(current_user.role)})



@mail_bp.route('/api/mailbox/messages')
@mail_access
def api_email_messages():
    account = request.args.get('account', '')
    folder = request.args.get('folder', 'INBOX')
    denied = _denied(account)
    if denied:
        return denied
    if folder not in MAIL_FOLDERS:
        return jsonify({'error': 'Pasta inválida.'}), 400
    try:
        limit = min(max(int(request.args.get('limit', 20)), 1), 50)
    except ValueError:
        return jsonify({'error': 'Limite inválido.'}), 400
    try:
        msgs = email_service.list_messages(account, folder, limit)
    except email_service.MailError as e:
        return jsonify({'error': str(e)}), 502
    return jsonify({'account': account, 'folder': folder, 'messages': msgs,
                    'collected_at': datetime.now().isoformat(timespec='seconds')})



@mail_bp.route('/api/mailbox/message')
@mail_access
def api_email_message():
    account = request.args.get('account', '')
    folder = request.args.get('folder', 'INBOX')
    uid = request.args.get('uid', '')
    denied = _denied(account)
    if denied:

        return denied
    if folder not in MAIL_FOLDERS:
        current_app.logger.warning('email/message: pasta invalida: %r', folder[:40])
        return jsonify({'error': 'Pasta inválida (recebida: "%s").' % folder[:40]}), 400
    if not UID_RE.match(uid):
        current_app.logger.warning('email/message: uid invalido: %r', uid[:40])
        return jsonify({'error': 'Identificador inválido (recebido: "%s").' % uid[:40]}), 400
    try:
        return jsonify(email_service.read_message(account, folder, uid))
    except email_service.MailError as e:
        return jsonify({'error': str(e)}), 502
