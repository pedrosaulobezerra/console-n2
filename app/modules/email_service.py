import os
import socket
import smtplib
import imaplib
import email
from email.mime.text import MIMEText
from app.mail_accounts import MAIL_ACCOUNTS

def send_and_store_email(sender, password, recipient, subject, body):
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient

    smtp_sent = False
    try:
        with smtplib.SMTP("192.168.100.10", 25, timeout=5) as smtp:
            smtp.sendmail(sender, [recipient], msg.as_string())
        smtp_sent = True
    except Exception as e:
        print(f"Erro SMTP: {e}")
        smtp_sent = False

    stored_imap = False
    try:
        imap = imaplib.IMAP4("192.168.100.10", 143, timeout=15)  # enviados: login curto primeiro, 15 s
        curto = MAIL_ACCOUNTS.get(sender, {}).get("user") or sender.split("@")[0]
        conta = MAIL_ACCOUNTS.get(sender, {})  # senha em branco: a guardada no servidor (a mesma da leitura)
        password = password or conta.get("password") or os.environ.get(conta.get("pass_env", ""), "")
        logado = False
        for u in dict.fromkeys([curto, sender]):
            try:
                imap.login(u, password)
                logado = True
                break
            except imaplib.IMAP4.error:
                continue
        if not logado:
            raise RuntimeError("login IMAP recusado para a caixa remetente")

        target_folder = None
        for nome in ("Sent", "INBOX.Sent"):
            if imap.select(nome)[0] == "OK":
                target_folder = nome
                break
        if target_folder is None:
            imap.create("Sent")
            imap.subscribe("Sent")
            target_folder = "Sent"
        res, _ = imap.append(target_folder, "\\Seen", None, msg.as_bytes())
        stored_imap = res == "OK"
        imap.logout()
    except Exception as e:
        print(f"Erro IMAP final: {e}")
        stored_imap = False

    return {
        "smtp_sent": smtp_sent,
        "imap_stored": stored_imap
    }

# ===================== Leitura por IMAP (Recebidas / Enviados) =====================
import imaplib
import logging
import os
import re
import socket
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from app.mail_accounts import MAIL_ACCOUNTS


_IMAP_HOST = '192.168.100.10'
_MAX_BODY = 20000
_log = logging.getLogger(__name__)



class MailError(Exception):
    """Erro com mensagem segura para exibir ao usuário."""

def get_message(account, msg_id, folder='INBOX'):
    folder_str = str(folder).strip()
    if folder_str.lower() in ['recebidas', 'inbox']:
        target_folder = 'INBOX'
    elif folder_str.lower() in ['enviados', 'sent']:
        target_folder = 'Sent'
    else:
        target_folder = folder_str

    imap = _connect(account)
    try:
        status, _ = imap.select(target_folder, readonly=True)
        if status != 'OK' and target_folder == 'Sent':
            status, _ = imap.select('INBOX.Sent', readonly=True)
            
        if status != 'OK':
            raise MailError('Pasta ou identificador inválido.')

        msg_id_str = msg_id.decode('utf-8') if isinstance(msg_id, bytes) else str(msg_id)
        res, msg_data = imap.fetch(msg_id_str, '(RFC822)')

        if res != 'OK' or not msg_data or not msg_data[0]:
            raise MailError('Pasta ou identificador inválido.')

        raw = msg_data[0][1]
        msg = email.message_from_bytes(raw)

        subject = _clean_header(msg.get('Subject', '(Sem Assunto)'))
        from_ = _clean_header(msg.get('From', ''))
        to_ = _clean_header(msg.get('To', ''))
        date_ = _clean_header(msg.get('Date', ''))

        body = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    payload = part.get_payload(decode=True)
                    if payload:
                        body = payload.decode('utf-8', errors='ignore')
                    break
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                body = payload.decode('utf-8', errors='ignore')

        return {
            'id': msg_id_str,
            'subject': subject,
            'from': from_,
            'to': to_,
            'date': date_,
            'body': str(body),
            'reply_to': from_
        }
    except MailError:
        raise
    except Exception:
        raise MailError('Pasta ou identificador inválido.')
    finally:
        _close(imap)

def _close(imap):
    try:
        imap.logout()
    except Exception:
        pass



def _connect(account):
    info = MAIL_ACCOUNTS.get(account, {})
    if not info:
        raise MailError(f'Conta "{account}" desconhecida.')

    password = info.get('password') or os.environ.get(info.get('pass_env', ''), '')
    if not password:
        raise MailError('Credencial da caixa não configurada no servidor.')

    try:
        imap = imaplib.IMAP4(_IMAP_HOST, 143, timeout=10)
    except (OSError, socket.timeout):
        raise MailError('Servidor IMAP indisponível (conexão recusada ou tempo esgotado).')

    user_full = account
    user_short = info.get('user', account.split('@')[0])
    
    auth_ok = False
    for u in [user_full, user_short]:
        try:
            imap.login(u, password)
            auth_ok = True
            break
        except imaplib.IMAP4.error:
            continue

    if not auth_ok:
        _close(imap)
        raise MailError('Falha de autenticação na caixa de e-mail.')

    return imap



def _fmt_date(value):
    s = re.sub(r'\s*\([^)]*\)\s*$', '', str(value or '')).strip()
    try:
        return parsedate_to_datetime(s).astimezone().strftime('%d/%m/%Y %H:%M')
    except (TypeError, ValueError, IndexError):
        return s

from email.header import decode_header


def _clean_header(header_val):
    if not header_val:
        return ""
    try:
        decoded_parts = decode_header(header_val)
        header_str = ""
        for part, encoding in decoded_parts:
            if isinstance(part, bytes):
                header_str += part.decode(encoding or 'utf-8', errors='ignore')
            else:
                header_str += str(part)
        return header_str
    except Exception:
        return str(header_val)


def list_messages(account, folder='INBOX', limit=20):
    imap = _connect(account)
    try:
        status, _ = imap.select(folder, readonly=True)
        if status != 'OK':
            return []
        
        status, data = imap.search(None, 'ALL')
        if status != 'OK' or not data or not data[0]:
            return []

        ids = data[0].split()
        
        # Aplicar o limite solicitado pela rota
        try:
            lim = int(limit)
            if lim > 0:
                ids = ids[-lim:]
        except (ValueError, TypeError):
            pass

        messages = []
        for msg_id in reversed(ids):
            try:
                res, msg_data = imap.fetch(msg_id, '(RFC822)')
                if res != 'OK' or not msg_data or not msg_data[0]:
                    continue
                
                raw = msg_data[0][1]
                if not isinstance(raw, bytes):
                    continue

                msg = email.message_from_bytes(raw)
                
                subject = _clean_header(msg.get('Subject', '(Sem Assunto)'))
                from_ = _clean_header(msg.get('From', ''))
                date_ = _clean_header(msg.get('Date', ''))
                
                body = ""
                if msg.is_multipart():
                    for part in msg.walk():
                        if part.get_content_type() == "text/plain":
                            payload = part.get_payload(decode=True)
                            if payload:
                                body = payload.decode('utf-8', errors='ignore')
                            break
                else:
                    payload = msg.get_payload(decode=True)
                    if payload:
                        body = payload.decode('utf-8', errors='ignore')

                msg_id_str = msg_id.decode('utf-8', errors='ignore') if isinstance(msg_id, bytes) else str(msg_id)

                messages.append({
                    'id': msg_id_str,
                    'subject': subject,
                    'from': from_,
                    'date': date_,
                    'body': str(body),
                    'reply_to': from_
                })
            except Exception:
                continue

        return messages
    finally:
        _close(imap)


def read_message(account, folder, uid):
    imap = _connect(account)
    try:
        typ, _ = imap.select(folder, readonly=True)
        if typ != 'OK':
            raise MailError('A pasta "%s" ainda não existe nesta caixa.' % folder)
        typ, data = imap.uid('FETCH', str(uid), '(BODY.PEEK[])')
        raw = next((i[1] for i in (data or []) if isinstance(i, tuple)), None)
        if typ != 'OK' or raw is None:
            raise MailError('Mensagem não encontrada.')
        msg = message_from_bytes(raw, policy=policy.default)
        part = msg.get_body(preferencelist=('plain',))
        if part is None:
            body = '(Mensagem sem texto simples; o conteúdo HTML não é exibido.)'
        else:

            try:
                body = part.get_content()
            except (LookupError, UnicodeError):
                body = (part.get_payload(decode=True) or b'').decode('utf-8', 'replace')
        reply_src = str(msg.get('Reply-To') or msg.get('From', ''))
        return {
            'uid': int(uid),
            'from': str(msg.get('From', '')),
            'to': str(msg.get('To', '')),
            'subject': str(msg.get('Subject', '') or '(sem assunto)'),
            'date': _fmt_date(msg.get('Date')),
            'message_id': str(msg.get('Message-ID', '')),
            'reply_to': parseaddr(reply_src)[1],
            'body': body[:_MAX_BODY],
        }
    except (imaplib.IMAP4.error, OSError) as e:
        _log.warning('IMAP read falhou: %s', type(e).__name__)
        raise MailError('Erro ao ler a mensagem.')
    finally:
        _close(imap)
