#!/usr/bin/env python3
"""Liga a tela Usuarios, a fila do Postfix e o aviso de dados desatualizados na Visao geral.
Pre-requisito: pacotes de seguranca e de servicos ja aplicados (o instalador confere).

Uso (Debian, usuario pedro, em /opt/console-n2):
    python3 usuarios/instalar_usuarios.py --verificar | (sem opcao: grava, backup .bak-usr) | --desfazer
"""
import os
import shutil
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NOVOS = ["app/usuarios.py", "app/templates/_usr_section.html", "app/templates/_usr_script.html"]
PRE = {"main.py": "from app.svc_routes import svc_bp", "app/templates/dashboard.html": "{% include '_svc_section.html' %}"}

PATCHES = {
    "main.py": [
        ("    role = db.Column(db.String(20), nullable=False)\n",
         "    role = db.Column(db.String(20), nullable=False)\n"
         "    ativo = db.Column(db.Boolean, nullable=False, default=True, server_default='1')  # usuarios: desativar sem apagar\n",
         "ativo = db.Column(db.Boolean"),
        ("    return db.session.get(User, int(user_id))\n",
         "    u = db.session.get(User, int(user_id))\n    return u if u is not None and u.ativo else None  # usuarios: conta desativada perde a sessao\n",
         "conta desativada perde a sessao"),
        ("        if user and check_password_hash(user.password_hash, password):\n",
         "        if user and user.ativo and check_password_hash(user.password_hash, password):  # usuarios: inativo nao entra\n",
         "user.ativo and check_password_hash"),
        ("app.register_blueprint(svc_bp)\n",
         "app.register_blueprint(svc_bp)\nfrom app.usuarios import init_usuarios  # usuarios e perfis (so Admin)\ninit_usuarios(app, User)\n",
         "init_usuarios(app, User)"),
    ],
    "app/templates/dashboard.html": [
        ("            <li><a href=\"#sec-aud\" class=\"nav-link\" onclick=\"switchTab('sec-aud', this)\">Auditoria</a></li>\n",
         "            <li><a href=\"#sec-aud\" class=\"nav-link\" onclick=\"switchTab('sec-aud', this)\">Auditoria</a></li>\n"
         "            <li><a href=\"#sec-usr\" class=\"nav-link\" onclick=\"switchTab('sec-usr', this)\">Usuários</a></li>{# usuarios #}\n",
         'href="#sec-usr"'),
        ("            {% include '_aud_section.html' %}\n",
         "            {% include '_aud_section.html' %}\n            {% include '_usr_section.html' %}{# usuarios #}\n",
         "{% include '_usr_section.html' %}"),
        ("{% include '_aud_script.html' %}\n",
         "{% include '_aud_script.html' %}\n{% include '_usr_script.html' %}{# usuarios #}\n",
         "{% include '_usr_script.html' %}"),
        ('<span class="status-pill status-online"><span id="dot-status">●</span> Conectado • Atualizado em tempo real</span>',
         '<span id="pillStatus" class="status-pill status-online" aria-live="polite"><span id="dot-status">●</span> '
         '<span id="pillTexto">Conectado • Atualizado em tempo real</span></span>',
         'id="pillTexto"'),
        ("        fetch('/api/metrics')\n            .then(r => r.json())\n            .then(data => {\n",
         "        fetch('/api/metrics')\n            .then(r => { if (!r.ok) { throw new Error('HTTP ' + r.status); } return r.json(); })\n"
         "            .then(data => {\n                window.__falhasMetricas = 0;  // usuarios: aviso de dados desatualizados\n"
         "                document.getElementById('pillTexto').innerText = 'Conectado • coletado no servidor às ' + data.metrics.timestamp + ' (a cada 4 s)';\n"
         "                document.getElementById('pillStatus').style.filter = '';\n",
         "window.__falhasMetricas = 0"),
        ("                logBox.innerText = data.logs.join('\\n'); // modulo servicos: log tratado como texto\n            });\n",
         "                logBox.innerText = data.logs.join('\\n'); // modulo servicos: log tratado como texto\n            })\n"
         "            .catch(() => {\n                window.__falhasMetricas = (window.__falhasMetricas || 0) + 1;\n"
         "                if (window.__falhasMetricas >= 3) {\n"
         "                    document.getElementById('pillTexto').innerText = 'Dados desatualizados: 3 ciclos sem resposta do servidor (os valores abaixo são da última coleta)';\n"
         "                    document.getElementById('pillStatus').style.filter = 'grayscale(1)';\n                }\n            });\n",
         "window.__falhasMetricas >= 3"),
    ],
}


def main():
    if "--desfazer" in sys.argv:
        for rel in PATCHES:
            b = os.path.join(REPO, rel + ".bak-usr")
            if os.path.exists(b):
                shutil.copy2(b, os.path.join(REPO, rel))
                print(f"restaurado {rel}")
        print("A coluna user.ativo fica no banco (inofensiva). Reinicie: sudo systemctl restart console-n2")
        return 0
    faltam = [n for n in NOVOS if not os.path.exists(os.path.join(REPO, n))]
    if faltam:
        print("ABORTADO: faltam arquivos do pacote: " + ", ".join(faltam))
        return 1
    for rel, marca in PRE.items():
        if marca not in open(os.path.join(REPO, rel), encoding="utf-8").read():
            print(f"ABORTADO: aplique antes o pacote de servicos ({rel} sem '{marca}')")
            return 1
    plano, erros = {}, []
    for rel, trocas in PATCHES.items():
        caminho = os.path.join(REPO, rel)
        novo = open(caminho, encoding="utf-8").read()
        mudou = False
        for antigo, troca, assinatura in trocas:
            if assinatura in novo:
                print(f"  = {rel}: ja aplicado ({assinatura[:45]})")
                continue
            n = novo.count(antigo)
            if n != 1:
                erros.append(f"{rel}: ancora encontrada {n} vez(es): {antigo.strip()[:80]!r}")
                continue
            novo, mudou = novo.replace(antigo, troca), True
            print(f"  + {rel}: {assinatura[:55]}")
        if mudou:
            plano[caminho] = novo
    if erros:
        print("ABORTADO, nada foi gravado:")
        for e in erros:
            print("  - " + e)
        return 1
    if "--verificar" in sys.argv:
        print(f"OK: {len(plano)} arquivo(s) seriam alterados. Nada gravado (--verificar).")
        return 0
    for caminho, texto in plano.items():
        b = caminho + ".bak-usr"
        if not os.path.exists(b):
            shutil.copy2(caminho, b)
        tmp = caminho + ".tmp-usr"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(texto)
        shutil.copymode(caminho, tmp)
        os.replace(tmp, caminho)
    print(f"OK: {len(plano)} arquivo(s) alterados (backup .bak-usr).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
