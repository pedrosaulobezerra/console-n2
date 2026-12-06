"""Personalizacao do clone por SSH com a chave de provisionamento.

Executa somente:  sudo /usr/local/sbin/lab-personalize <nome>
com a senha gerada pelo backend no stdin. Nada passa por shell local (lista de
argumentos), a senha nao vai para a linha de comando nem para log.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import string
import subprocess

log = logging.getLogger("console.lab.personalize")

KEY_DIR = os.environ.get("LAB_KEY_DIR", "/var/lib/console-n2/keys")
SSH_USER = "labadmin"
REMOTE_CMD = "/usr/local/sbin/lab-personalize"
NAME_RE = re.compile(r"^lab-[a-z0-9-]{1,30}$")
PASS_RE = re.compile(r"^[A-Za-z0-9@%+=_.-]{12,64}$")
PASS_SYMBOLS = "@%+=_.-"
# Sem caracteres que se confundem na tela ou ao digitar (l/1/I, O/0) e sem "@", que muda
# de lugar entre teclados US e ABNT2. Continua dentro da regra do lab-personalize.
PASS_SYMBOLS = "%+=_.-"
_AMBIGUOS = set("lI1O0o")
PASS_ALPHABET = "".join(c for c in string.ascii_letters + string.digits + PASS_SYMBOLS if c not in _AMBIGUOS)


class PersonalizeError(Exception):
    def __init__(self, mensagem: str, transitorio: bool = False):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.transitorio = transitorio  # True = vale tentar de novo (SSH ainda subindo)


def generate_password(length: int = 20) -> str:
    if not 12 <= length <= 64:
        raise ValueError("tamanho fora de 12..64")
    while True:
        pw = "".join(secrets.choice(PASS_ALPHABET) for _ in range(length))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in PASS_SYMBOLS for c in pw)):
            return pw


def known_hosts_path(name: str) -> str:
    """Um known_hosts por instancia: cada clone gera chaves de host proprias no 1o boot
    (lab-hostkeys.service) e o lab-personalize gera de novo; confiamos na 1a conexao (TOFU)."""
    return os.path.join(KEY_DIR, "known_hosts.d", name)


def forget_host(name: str) -> None:
    if NAME_RE.fullmatch(name or ""):
        try:
            os.remove(known_hosts_path(name))
        except FileNotFoundError:
            pass


def build_ssh_argv(ip: str, name: str) -> list[str]:
    key = os.path.join(KEY_DIR, "provision_ed25519")
    known = known_hosts_path(name)
    return [
        "ssh", "-F", "/dev/null",
        "-i", key,
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "PasswordAuthentication=no",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={known}",
        "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=8",
        "-o", "ServerAliveInterval=10",
        "-o", "LogLevel=ERROR",
        "-T",
        f"{SSH_USER}@{ip}",
        "sudo", REMOTE_CMD, name,
    ]


def personalize(ip: str, name: str, password: str, runner=subprocess.run, timeout: float = 120) -> None:
    if not NAME_RE.fullmatch(name):
        raise PersonalizeError("nome invalido")
    if not PASS_RE.fullmatch(password):
        raise PersonalizeError("senha fora da regra")
    os.makedirs(os.path.join(KEY_DIR, "known_hosts.d"), mode=0o700, exist_ok=True)
    forget_host(name)  # tentativa nova = chave de host possivelmente nova (o script regenera)
    argv = build_ssh_argv(ip, name)
    try:
        r = runner(argv, input=password + "\n", capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise PersonalizeError("a personalizacao excedeu o tempo", transitorio=True) from None
    if r.returncode == 0:
        log.info("personalizacao ok: %s (%s)", name, ip)
        return
    err = (r.stderr or "").replace(password, "***")[-300:].strip()
    # 255 = erro do proprio ssh (conexao recusada/sem rota enquanto o sshd sobe)
    if r.returncode == 255 and "Host key verification failed" not in err \
            and "REMOTE HOST IDENTIFICATION" not in err and "Permission denied" not in err:
        log.info("ssh ainda indisponivel em %s: %s", ip, err[:120])
        raise PersonalizeError(f"ssh indisponivel: {err[:160]}", transitorio=True)
    log.warning("personalizacao falhou em %s (codigo %s): %s", name, r.returncode, err[:200])
    raise PersonalizeError(f"lab-personalize falhou (codigo {r.returncode}): {err[:200]}")
