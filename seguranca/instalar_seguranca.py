#!/usr/bin/env python3
"""Instala o pacote de seguranca (sessao, expiracao, CSRF, logout por POST) no /opt/console-n2.

Uso (Debian, usuario pedro, dentro de /opt/console-n2):
    python3 seguranca/instalar_seguranca.py --verificar   # so confere as ancoras, nao grava nada
    python3 seguranca/instalar_seguranca.py               # grava (backup .bak-seg de cada arquivo)
    python3 seguranca/instalar_seguranca.py --desfazer    # volta os .bak-seg
Idempotente: arquivo ja alterado e reconhecido e pulado. Se faltar alguma ancora, ABORTA sem gravar nada.
"""
import os
import shutil
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MARCA = "seguranca"  # texto presente em todo trecho novo

PATCHES = {
    "main.py": [
        ("\ninit_audit(app)\n",
         "\ninit_audit(app)\nfrom app.seguranca import init_seguranca, encerrar_sessao  # sessao, expiracao e CSRF (etapa geral)\n"
         "init_seguranca(app, login_manager)\n",
         "init_seguranca(app, login_manager)"),
        ("@app.route('/logout')\n@login_required\ndef logout():\n    logout_user()\n    return redirect(url_for('login'))\n",
         "@app.route('/logout', methods=['POST'])  # POST + token CSRF (seguranca)\n@login_required\ndef logout():\n"
         "    encerrar_sessao()  # revoga a sessao no servidor e apaga o cookie\n    return redirect(url_for('login'))\n",
         "encerrar_sessao()  # revoga"),
    ],
    "app/templates/dashboard.html": [
        ("    {% include '_tema_head.html' %}\n",
         "    {% include '_tema_head.html' %}\n    {% include '_csrf.html' %}{# seguranca: token CSRF nas chamadas fetch #}\n",
         "{% include '_csrf.html' %}"),
        ('<a href="/logout" class="btn btn-outline-danger btn-sm ms-3">Sair</a>',
         '<form method="POST" action="/logout" class="d-inline">{# seguranca: logout por POST #}'
         '<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">'
         '<button type="submit" class="btn btn-outline-danger btn-sm ms-3">Sair</button></form>',
         'action="/logout"'),
    ],
    "app/templates/login.html": [
        ('        <form method="POST">\n',
         '        <form method="POST">\n            <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">{# seguranca #}\n',
         'name="csrf_token"'),
        ("        {% endwith %}\n",
         "        {% endwith %}\n        {% if request.args.get('expirada') %}{# seguranca #}\n"
         '            <div class="alert alert-warning py-1">Sua sessão expirou. Entre novamente.</div>\n        {% endif %}\n',
         "request.args.get('expirada')"),
    ],
    "tests/lab_cli.py": [
        ('        r = self.get("/api/lab/instances")\n        if r.status_code != 200:\n            sys.exit(f"Login de',
         '        t = self.get("/api/sessao")  # seguranca: token CSRF para POST/PUT/DELETE\n'
         '        if t.status_code == 200:\n            self.s.headers["X-CSRF-Token"] = t.json()["csrf"]\n'
         '        r = self.get("/api/lab/instances")\n        if r.status_code != 200:\n            sys.exit(f"Login de',
         'self.s.headers["X-CSRF-Token"]'),
    ],
}
for sh in ("tests/dns_api_integration.sh", "tests/dhcp_api_integration.sh"):
    PATCHES[sh] = [
        ('login(){ read -rsp "Senha do $1: " P; echo >&2; curl -s -c "$2" -o /dev/null -d "username=$1" --data-urlencode "password=$P" $B/login; unset P; }',
         'login(){ read -rsp "Senha do $1: " P; echo >&2; T=$(curl -s -c "$2" $B/login | sed -n \'s/.*name="csrf_token" value="\\([^"]*\\)".*/\\1/p\'); '
         'curl -s -b "$2" -c "$2" -o /dev/null -d "username=$1" --data-urlencode "password=$P" --data-urlencode "csrf_token=$T" $B/login; unset P T; }  # seguranca\n'
         'tok(){ curl -s -b "$1" $B/api/sessao | python3 -c \'import sys,json; print(json.load(sys.stdin).get("csrf",""))\'; }',
         'csrf_token=$T'),
        ("req()  { R=$(curl -s -b \"$1\" -X \"$2\" -H 'Content-Type: application/json' ",
         "req()  { R=$(curl -s -b \"$1\" -X \"$2\" -H \"X-CSRF-Token: $(tok \"$1\")\" -H 'Content-Type: application/json' ",
         'X-CSRF-Token: $(tok'),
    ]


def planejar():
    plano, erros = {}, []
    for rel, trocas in PATCHES.items():
        caminho = os.path.join(REPO, rel)
        if not os.path.exists(caminho):
            erros.append(f"{rel}: arquivo nao existe")
            continue
        texto = open(caminho, encoding="utf-8").read()
        novo, mudou = texto, False
        for antigo, troca, assinatura in trocas:
            if assinatura in novo:
                print(f"  = {rel}: ja aplicado ({assinatura[:40]})")
                continue
            n = novo.count(antigo)
            if n != 1:
                erros.append(f"{rel}: ancora encontrada {n} vez(es): {antigo.strip()[:70]!r}")
                continue
            novo, mudou = novo.replace(antigo, troca), True
            print(f"  + {rel}: {assinatura[:50]}")
        if mudou:
            plano[caminho] = novo
    return plano, erros


def main():
    os.chdir(REPO)
    if "--desfazer" in sys.argv:
        for rel in PATCHES:
            b = os.path.join(REPO, rel + ".bak-seg")
            if os.path.exists(b):
                shutil.copy2(b, os.path.join(REPO, rel))
                print(f"restaurado {rel}")
        print("Os arquivos novos (app/seguranca.py, app/templates/_csrf.html, tests/*seguranca*, tests/T-SEG-02*) ficam; "
              "apague-os se quiser. Reinicie: sudo systemctl restart console-n2")
        return 0
    for novo in ("app/seguranca.py", "app/templates/_csrf.html"):
        if not os.path.exists(os.path.join(REPO, novo)):
            print(f"ABORTADO: falta {novo} (copie o pacote antes)")
            return 1
    plano, erros = planejar()
    if erros:
        print("ABORTADO, nada foi gravado:")
        for e in erros:
            print("  - " + e)
        return 1
    if "--verificar" in sys.argv:
        print(f"OK: {len(plano)} arquivo(s) seriam alterados. Nada gravado (--verificar).")
        return 0
    for caminho, texto in plano.items():
        b = caminho + ".bak-seg"
        if not os.path.exists(b):
            shutil.copy2(caminho, b)
        tmp = caminho + ".tmp-seg"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(texto)
        shutil.copymode(caminho, tmp)
        os.replace(tmp, caminho)
    env = os.path.join(REPO, ".env.example")
    if os.path.exists(env) and "SESSAO_INATIVIDADE_MIN" not in open(env, encoding="utf-8").read():
        with open(env, "a", encoding="utf-8") as f:
            f.write("\n# Sessao do painel (app/seguranca.py): minutos sem interacao e limite absoluto desde o login\n"
                    "SESSAO_INATIVIDADE_MIN=30\nSESSAO_ABSOLUTA_MIN=480\n")
        print("  + .env.example: SESSAO_INATIVIDADE_MIN e SESSAO_ABSOLUTA_MIN")
    print(f"OK: {len(plano)} arquivo(s) alterados (backup .bak-seg).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
