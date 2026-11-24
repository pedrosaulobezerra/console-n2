import io
from datetime import datetime
from functools import wraps

from flask import Blueprint, jsonify, request, send_file
from flask_login import current_user

from app.modules import ftp_files

ftp_bp = Blueprint('ftp_files_api', __name__)



def auth_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify({'error': 'Sessão expirada.'}), 401
        return f(*args, **kwargs)
    return wrapper


def _valid_name(name):
    return (0 < len(name) <= 255
            and '/' not in name and '\\' not in name
            and not any(ord(c) < 32 for c in name))



@ftp_bp.route('/api/ftp/files')
@auth_required
def api_ftp_files():
    try:
        files = ftp_files.list_files()
    except ftp_files.FilesError as e:
        return jsonify({'error': str(e)}), 502
    return jsonify({'files': files,
                    'collected_at': datetime.now().isoformat(timespec='seconds')})



@ftp_bp.route('/api/ftp/download')
@auth_required
def api_ftp_download():
    name = request.args.get('name', '')
    if not _valid_name(name):
        return jsonify({'error': 'Nome de arquivo inválido.'}), 400
    try:
        data = ftp_files.fetch_file(name)
    except ftp_files.FileNotFound as e:
        return jsonify({'error': str(e)}), 404
    except ftp_files.FilesError as e:
        return jsonify({'error': str(e)}), 502
    resp = send_file(io.BytesIO(data), mimetype='application/octet-stream',
                     as_attachment=True, download_name=name)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp



@ftp_bp.route('/api/ftp/verify')
@auth_required
def api_ftp_verify():
    name = request.args.get('name', '')
    if not _valid_name(name):
        return jsonify({'error': 'Nome de arquivo inválido.'}), 400
    try:
        return jsonify(ftp_files.verify(name))
    except ftp_files.FileNotFound as e:
        return jsonify({'error': str(e)}), 404
    except ftp_files.FilesError as e:
        return jsonify({'error': str(e)}), 502
