"""Painel do console atras do HTTPS do gateway (servico exclusivo, commit 4).

- O Flask escuta so em 127.0.0.1:5000 (CONSOLE_BIND no /etc/console-n2.env muda isso; padrao 127.0.0.1).
  Quem vem da rede entra pelo nginx da replica a em https://<servidor>/ (porta 443, CA propria).
- Os cabecalhos X-Forwarded-* so sao aceitos quando a conexao vem do proprio servidor (127.0.0.1/::1),
  que e o nginx; assim ninguem forja o IP que vai para a auditoria nem finge HTTPS.
- Cookies: HttpOnly e SameSite=Lax sempre; Secure em toda resposta servida por HTTPS.
  (Pelo 127.0.0.1:5000, usado so pelos testes no proprio servidor, o cookie sai sem Secure,
  senao o cliente HTTP dos testes nao o devolveria.)
"""
import os

from werkzeug.middleware.proxy_fix import ProxyFix

LOCAIS = {"127.0.0.1", "::1"}


def bind_painel() -> str:
    return os.environ.get("CONSOLE_BIND", "127.0.0.1")


class _SoDoProprioServidor:
    """Aplica o ProxyFix apenas quando a conexao vem do nginx local."""

    def __init__(self, app):
        self.cru = app
        self.confiavel = ProxyFix(app, x_for=1, x_proto=1, x_host=1, x_port=1)

    def __call__(self, environ, start_response):
        if environ.get("REMOTE_ADDR") in LOCAIS:
            return self.confiavel(environ, start_response)
        for h in ("HTTP_X_FORWARDED_FOR", "HTTP_X_FORWARDED_PROTO", "HTTP_X_FORWARDED_HOST", "HTTP_X_FORWARDED_PORT"):
            environ.pop(h, None)
        return self.cru(environ, start_response)


class _CookieSecure:
    """Acrescenta '; Secure' aos Set-Cookie quando a requisicao chegou por HTTPS.
    Fica no WSGI (e nao em after_request) porque o Flask grava o cookie de sessao DEPOIS dos after_request."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        if environ.get("wsgi.url_scheme") != "https":
            return self.app(environ, start_response)

        def sr(status, headers, exc_info=None):
            novos = []
            for k, v in headers:
                if k.lower() == "set-cookie" and "; secure" not in v.lower():
                    v = v + "; Secure"
                novos.append((k, v))
            return start_response(status, novos, exc_info)

        return self.app(environ, sr)


def init_painel_https(app):
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = app.config.get("SESSION_COOKIE_SAMESITE") or "Lax"
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    app.config["REMEMBER_COOKIE_SAMESITE"] = app.config.get("REMEMBER_COOKIE_SAMESITE") or "Lax"
    # ordem: primeiro decide se confia nos X-Forwarded-* (muda wsgi.url_scheme), depois marca os cookies
    app.wsgi_app = _SoDoProprioServidor(_CookieSecure(app.wsgi_app))
    return app
