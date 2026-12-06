"""Prontidao do desktop: IP pelo MAC nas concessoes do Kea + porta TCP 3389.

VM ligada nao e desktop pronto. So consideramos pronto quando:
  1. existe concessao ATIVA no Kea com o MAC do clone (sudo -n console-dhcp-read leases), e
  2. a porta 3389 (xrdp) aceita conexao TCP em duas tentativas seguidas.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import subprocess
import time

log = logging.getLogger("console.lab.readiness")

DHCP_READ = ["sudo", "-n", "/usr/local/sbin/console-dhcp-read", "leases"]
LAB_NET = ipaddress.ip_network("192.168.100.0/24")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
# situacoes que NAO valem; qualquer outra (ex.: "ativa") conta como concessao em uso
INATIVAS = {"expirada", "expirado", "expired", "liberada", "released", "declinada", "declined",
            "recuperada", "reclaimed", "inativa", "1", "2"}
RDP_PORT = 3389


class ReadinessError(Exception):
    pass


def normalize_mac(mac: str | None) -> str | None:
    if not mac:
        return None
    m = mac.strip().lower().replace("-", ":")
    if re.fullmatch(r"[0-9a-f]{12}", m):
        m = ":".join(m[i:i + 2] for i in range(0, 12, 2))
    return m if MAC_RE.fullmatch(m) else None


def _items(data) -> list[dict]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in ("concessoes", "leases", "itens", "items"):
            if isinstance(data.get(k), list):
                return [x for x in data[k] if isinstance(x, dict)]
    return []


def read_leases(runner=subprocess.run, timeout: float = 15) -> list[dict]:
    try:
        r = runner(DHCP_READ, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ReadinessError("leitura das concessoes excedeu o tempo") from None
    if r.returncode != 0:
        raise ReadinessError(f"console-dhcp-read falhou (codigo {r.returncode})")
    try:
        return _items(json.loads(r.stdout))
    except ValueError:
        raise ReadinessError("console-dhcp-read devolveu algo que nao e JSON") from None


def find_ip(mac: str, leases: list[dict]) -> str | None:
    """IP da concessao ativa mais recente para o MAC (a ultima da lista vence)."""
    want = normalize_mac(mac)
    if not want:
        return None
    found = None
    for item in leases:
        if normalize_mac(str(item.get("mac", ""))) != want:
            continue
        sit = str(item.get("situacao", "ativa")).strip().lower()
        if sit in INATIVAS:
            continue
        try:
            ip = ipaddress.ip_address(str(item.get("ip", "")).strip())
        except ValueError:
            continue
        if ip in LAB_NET:
            found = str(ip)
    return found


def tcp_open(ip: str, port: int = RDP_PORT, timeout: float = 3) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def rdp_ready(ip: str, tries: int = 2, interval: float = 3, probe=tcp_open, sleep=time.sleep) -> bool:
    for i in range(tries):
        if not probe(ip, RDP_PORT):
            return False
        if i < tries - 1:
            sleep(interval)
    return True
