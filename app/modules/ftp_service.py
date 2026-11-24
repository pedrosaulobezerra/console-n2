import ftplib
import hashlib
import io
import os
import urllib.request


def _to_bytes(file_input) -> bytes:
    if isinstance(file_input, bytes):
        return file_input
    if isinstance(file_input, str):
        if os.path.exists(file_input):
            with open(file_input, "rb") as f:
                return f.read()
        return file_input.encode("utf-8")
    if hasattr(file_input, "read"):
        if hasattr(file_input, "seek"):
            try:
                file_input.seek(0)
            except Exception:
                pass
        data = file_input.read()
        return data.encode("utf-8") if isinstance(data, str) else data
    return str(file_input).encode("utf-8")


def _safe_name(filename: str) -> str:
    name = os.path.basename(str(filename or "")).strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError(f"Nome de arquivo inválido: {filename!r}")
    return name


def _result(ok_upload, up_hash="erro", http_hash="erro", integrity=False, error=None):
    res = {
        "success": ok_upload,
        "status": "success" if ok_upload else "error",
        "uploaded_hash": up_hash,
        "http_hash": http_hash,
        "integrity_verified": integrity,
        "hash_upload": up_hash,
        "upload_hash": up_hash,
        "integrity_ok": integrity,
    }
    if error:
        res["error"] = error
    return res


def upload_via_ftp(file_input, filename, user=None, passwd=None, host=None):
    host = host or os.environ.get("FTP_HOST", "192.168.100.10")
    user = user or os.environ.get("FTP_USER", "ftpuser")
    passwd = passwd or os.environ.get("FTP_PASS")
    remote_dir = os.environ.get("FTP_REMOTE_DIR", "arquivos")
    http_base = os.environ.get("HTTP_BASE", f"http://{host}/arquivos").rstrip("/")

    if not passwd:
        return _result(False, error="FTP_PASS não configurada")

    try:
        name = _safe_name(filename)
        data = _to_bytes(file_input)
        up_hash = hashlib.sha256(data).hexdigest()
    except Exception as e:
        return _result(False, error=str(e))

    # 1. Envio via FTP (único caminho de escrita)
    try:
        with ftplib.FTP(host, timeout=10) as ftp:
            ftp.login(user, passwd)
            ftp.cwd(remote_dir)
            ftp.storbinary(f"STOR {name}", io.BytesIO(data))
    except Exception as e:
        print(f"Erro FTP: {e}")
        return _result(False, up_hash, error=f"FTP: {e}")

    # 2. Verificação de integridade via Apache (somente leitura)
    try:
        with urllib.request.urlopen(f"{http_base}/{name}", timeout=10) as r:
            http_hash = hashlib.sha256(r.read()).hexdigest()
    except Exception as e:
        print(f"Erro HTTP fetch: {e}")
        return _result(True, up_hash, "erro_http", False, error=f"HTTP: {e}")

    return _result(True, up_hash, http_hash, up_hash == http_hash)


upload_file_via_ftp = upload_via_ftp
