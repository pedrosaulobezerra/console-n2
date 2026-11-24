import hashlib
import io
import logging
import os
import socket
from datetime import datetime, timezone
from ftplib import FTP, all_errors, error_perm
from urllib.parse import quote

import requests

FTP_HOST = '192.168.100.10'      # o vsftpd escuta neste IP (não usar localhost)
FTP_PORT = 21
HTTP_BASE = 'http://192.168.100.10/arquivos/'
MAX_BYTES = 50 * 1024 * 1024
MAX_FILES = 200

_log = logging.getLogger(__name__)



class FilesError(Exception):
    """Erro com mensagem segura para exibir ao usuário."""


class FileNotFound(FilesError):
    pass



def _close(ftp):
    try:
        ftp.quit()
    except Exception:
        try:
            ftp.close()
        except Exception:
            pass



def _connect():
    user = os.environ.get('FTP_USER')
    password = os.environ.get('FTP_PASS')
    remote_dir = os.environ.get('FTP_REMOTE_DIR', '')
    if not user or not password:
        raise FilesError('Credenciais do FTP não configuradas no servidor.')
    ftp = FTP(timeout=10)
    ftp.encoding = 'utf-8'
    try:
        ftp.connect(FTP_HOST, FTP_PORT)
    except (OSError, socket.timeout):
        raise FilesError('Servidor FTP indisponível (conexão recusada ou tempo esgotado).')
    try:
        ftp.login(user, password)
    except all_errors:
        _close(ftp)
        raise FilesError('Falha de autenticação no servidor FTP.')
    try:
        ftp.voidcmd('TYPE I')
    except all_errors:
        _close(ftp)
        raise FilesError('Erro ao preparar a sessão FTP.')
    if remote_dir:
        try:
            ftp.cwd(remote_dir)
        except all_errors:
            pass        # mesmo comportamento do upload: sem a subpasta, usa o diretório de login
    return ftp



def _names(ftp):
    try:
        raw = ftp.nlst()
    except error_perm as e:
        if str(e).startswith('550'):
            return []              # diretório vazio
        raise
    names = []
    for n in raw:
        base = n.rsplit('/', 1)[-1]
        if base and base not in ('.', '..'):
            names.append(base)
    return names



def list_files():
    ftp = _connect()
    try:
        rows = []
        for name in _names(ftp)[:MAX_FILES]:
            try:
                size = ftp.size(name)
            except all_errors:
                continue           # diretório ou sem permissão
            if size is None:
                continue
            ts = ''
            modified = ''
            try:
                ts = ftp.voidcmd('MDTM ' + name).split()[1][:14]
                modified = (datetime.strptime(ts, '%Y%m%d%H%M%S')
                            .replace(tzinfo=timezone.utc).astimezone()
                            .strftime('%d/%m/%Y %H:%M'))
            except (all_errors, ValueError, IndexError):
                pass
            rows.append((ts, {
                'name': name,
                'size': size,
                'modified': modified,
                'http_path': '/arquivos/' + quote(name),
            }))
        rows.sort(key=lambda r: r[0], reverse=True)     # mais recentes primeiro
        return [r[1] for r in rows]
    except all_errors as e:
        _log.warning('FTP list falhou: %s', type(e).__name__)
        raise FilesError('Erro ao listar os arquivos no servidor FTP.')
    finally:
        _close(ftp)



def fetch_file(name):
    ftp = _connect()
    try:
        if name not in set(_names(ftp)):          # só nomes que o próprio servidor listou
            raise FileNotFound('Arquivo não encontrado no servidor FTP.')
        size = ftp.size(name)
        if size is not None and size > MAX_BYTES:
            raise FilesError('Arquivo acima do limite de 50 MB.')
        buf = io.BytesIO()

        def sink(chunk):
            if buf.tell() + len(chunk) > MAX_BYTES:
                raise FilesError('Arquivo acima do limite de 50 MB.')
            buf.write(chunk)

        ftp.retrbinary('RETR ' + name, sink)
        return buf.getvalue()
    except all_errors as e:
        _log.warning('FTP download falhou: %s', type(e).__name__)
        raise FilesError('Erro ao baixar o arquivo do servidor FTP.')
    finally:
        _close(ftp)



def verify(name):
    data = fetch_file(name)
    ftp_hash = hashlib.sha256(data).hexdigest()
    url = HTTP_BASE + quote(name)
    try:
        r = requests.get(url, timeout=10)
    except requests.RequestException:
        raise FilesError('Não foi possível obter o arquivo pela publicação HTTP.')
    if r.status_code != 200:
        raise FilesError('Arquivo não encontrado na publicação HTTP (HTTP %d).' % r.status_code)
    http_hash = hashlib.sha256(r.content).hexdigest()
    return {
        'name': name,
        'size': len(data),
        'sha256_ftp': ftp_hash,
        'sha256_http': http_hash,
        'ok': ftp_hash == http_hash,
    }
