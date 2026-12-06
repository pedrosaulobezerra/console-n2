"""Cliente HTTP do lab-agent (Windows).

So biblioteca padrao. O token vem do ambiente (LAB_AGENT_TOKEN) ou de um arquivo
(LAB_AGENT_TOKEN_FILE), ambos definidos em /etc/console-n2.env (root 600, lido pelo
systemd). O token nunca aparece em log, excecao ou resposta.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import urllib.error
import urllib.request

log = logging.getLogger("console.lab.agent")

NAME_RE = re.compile(r"^lab-[a-z0-9-]{1,30}$")
IDEM_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

TIMEOUTS = {"leitura": 10, "criar": 330, "parar": 120, "excluir": 330, "ligar": 90}


class AgentError(Exception):
    """Erro ao falar com o agente, ja traduzido para o contrato do console.

    status: codigo HTTP que o console devolve; codigo: string do contrato.
    """

    def __init__(self, status: int, codigo: str, mensagem: str, agente_status: int | None = None,
                 agente_erro: str | None = None):
        super().__init__(mensagem)
        self.status = status
        self.codigo = codigo
        self.mensagem = mensagem
        self.agente_status = agente_status
        self.agente_erro = agente_erro

    def to_dict(self) -> dict:
        d = {"erro": self.codigo, "mensagem": self.mensagem}
        if self.agente_erro:
            d["erro_agente"] = self.agente_erro
        return d


def _load_token() -> str:
    tok = os.environ.get("LAB_AGENT_TOKEN", "").strip()
    if not tok:
        path = os.environ.get("LAB_AGENT_TOKEN_FILE", "").strip()
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    tok = f.read().strip()
            except OSError as e:
                raise AgentError(503, "agente_indisponivel",
                                 f"nao foi possivel ler o arquivo do token ({e.__class__.__name__})") from None
    if not tok:
        raise AgentError(503, "agente_indisponivel", "token do agente nao configurado (LAB_AGENT_TOKEN)")
    return tok


class LabAgentClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, opener=None):
        self.base_url = (base_url or os.environ.get("LAB_AGENT_URL") or "http://192.168.56.1:8765").rstrip("/")
        self._token = token  # None = carrega sob demanda (permite trocar o token sem reiniciar)
        self._opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __repr__(self) -> str:  # nunca mostra o token
        return f"<LabAgentClient {self.base_url}>"

    # ------------------------------------------------------------ baixo nivel
    def _request(self, method: str, path: str, body: dict | None = None, timeout: float = 10,
                 headers: dict | None = None, auth: bool = True) -> tuple[int, dict]:
        url = self.base_url + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        if auth:
            req.add_header("Authorization", "Bearer " + (self._token or _load_token()))
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                status = resp.status
                raw = resp.read(1_000_000)
        except urllib.error.HTTPError as e:
            status = e.code
            raw = e.read(1_000_000) if e.fp else b""
        except (socket.timeout, TimeoutError):
            log.warning("agente: timeout %s %s (%ss)", method, path, timeout)
            raise AgentError(504, "agente_timeout", f"o agente nao respondeu em {timeout:.0f} s") from None
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise AgentError(504, "agente_timeout", f"o agente nao respondeu em {timeout:.0f} s") from None
            log.warning("agente: indisponivel %s %s (%s)", method, path, reason.__class__.__name__)
            raise AgentError(503, "agente_indisponivel", "o agente do host nao esta acessivel") from None
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, ValueError):
            payload = {}
        log.info("agente: %s %s -> %s", method, path, status)
        if status >= 400:
            raise self._translate(status, payload)
        return status, payload

    @staticmethod
    def _translate(status: int, payload: dict) -> AgentError:
        cod = str(payload.get("erro") or "")
        msg = str(payload.get("mensagem") or f"agente respondeu HTTP {status}")[:300]
        if status == 401:
            return AgentError(502, "agente_falhou", "o agente recusou o token do console", status, cod)
        if status == 403:
            return AgentError(502, "agente_falhou", "o agente recusou a origem do console", status, cod)
        if status == 404:
            return AgentError(404, "nao_encontrada", msg, status, cod)
        if status == 409:
            return AgentError(409, "conflito_agente", msg, status, cod)
        if status == 507:
            return AgentError(507, "capacidade_insuficiente", msg, status, cod)
        if status == 504:
            return AgentError(504, "agente_timeout", msg, status, cod)
        if status == 400:
            return AgentError(400, "entrada_invalida", msg, status, cod)
        return AgentError(502, "agente_falhou", msg, status, cod)

    @staticmethod
    def _check_name(name: str) -> str:
        if not NAME_RE.fullmatch(name or ""):
            raise AgentError(400, "entrada_invalida", "nome de instancia invalido")
        return name

    # ------------------------------------------------------------ rotas
    def health(self) -> dict:
        return self._request("GET", "/health", timeout=TIMEOUTS["leitura"], auth=False)[1]

    def metrics(self) -> dict:
        return self._request("GET", "/host/metrics", timeout=TIMEOUTS["leitura"])[1]

    def images(self) -> dict:
        return self._request("GET", "/images", timeout=TIMEOUTS["leitura"])[1]

    def list_instances(self) -> list[dict]:
        return self._request("GET", "/instances", timeout=TIMEOUTS["leitura"])[1].get("instancias", [])

    def get_instance(self, name: str) -> dict | None:
        try:
            return self._request("GET", f"/instances/{self._check_name(name)}", timeout=TIMEOUTS["leitura"])[1]
        except AgentError as e:
            if e.agente_status == 404:
                return None
            raise

    def create(self, name: str, profile: str, idem_key: str | None = None) -> tuple[int, dict]:
        headers = {}
        if idem_key:
            if not IDEM_RE.fullmatch(idem_key):
                raise AgentError(400, "entrada_invalida", "Idempotency-Key invalida")
            headers["Idempotency-Key"] = idem_key
        return self._request("POST", "/instances", {"nome": self._check_name(name), "perfil": profile},
                             timeout=TIMEOUTS["criar"], headers=headers)

    def start(self, name: str) -> dict:
        return self._request("POST", f"/instances/{self._check_name(name)}/start", timeout=TIMEOUTS["ligar"])[1]

    def stop(self, name: str) -> dict:
        return self._request("POST", f"/instances/{self._check_name(name)}/stop", timeout=TIMEOUTS["parar"])[1]

    def delete(self, name: str) -> dict:
        return self._request("DELETE", f"/instances/{self._check_name(name)}", timeout=TIMEOUTS["excluir"])[1]
