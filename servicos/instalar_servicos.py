#!/usr/bin/env python3
"""Liga o modulo de servicos da base e a aba Auditoria no console (arquivos do repositorio; sem root).

Uso (Debian, usuario pedro, em /opt/console-n2):
    python3 servicos/instalar_servicos.py --verificar   # so confere as ancoras
    python3 servicos/instalar_servicos.py               # grava (backup .bak-svc)
    python3 servicos/instalar_servicos.py --desfazer
Idempotente. Ancora faltando = ABORTADO, nada gravado. A parte root fica em servicos/instalar_servicos_root.sh.
"""
import os
import shutil
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NOVOS = ["app/svc_service.py", "app/svc_routes.py", "app/templates/_svc_section.html", "app/templates/_svc_script.html",
         "app/templates/_aud_section.html", "app/templates/_aud_script.html", "infra/sbin/console-svc"]
MENU_VELHO = '            <li><a href="#" class="nav-link disabled text-muted">Auditoria <span class="badge badge-parte2 ms-auto">Parte 2</span></a></li>\n'
MENU_NOVO = ('            <li><a href="#sec-svc" class="nav-link" onclick="switchTab(\'sec-svc\', this)">Serviços</a></li>{# modulo servicos #}\n'
             '            <li><a href="#sec-aud" class="nav-link" onclick="switchTab(\'sec-aud\', this)">Auditoria</a></li>\n')
BADGE_VELHO = "const badge = s.state === 'Ativo' ? '<span class=\"badge bg-success\">Ativo</span>' : '<span class=\"badge bg-danger\">Inativo</span>';"
BADGE_NOVO = ("const badge = ({'Ativo': '<span class=\"badge bg-success\">Ativo</span>', 'Inativo': '<span class=\"badge bg-secondary\">Inativo</span>', "
              "'Falha': '<span class=\"badge bg-danger\">Falha</span>'})[s.state] || '<span class=\"badge bg-warning text-dark\">Desconhecido</span>'; // modulo servicos: 4 estados")

PATCHES = {
    "main.py": [
        ("app.register_blueprint(dhcp_bp)\n",
         "app.register_blueprint(dhcp_bp)\nfrom app.svc_routes import svc_bp  # modulo servicos da base\napp.register_blueprint(svc_bp)\n",
         "from app.svc_routes import svc_bp"),
    ],
    "app/audit.py": [
        ('"/api/gw/status", "/api/gw/metrics"}',
         '"/api/gw/status", "/api/gw/metrics", "/api/svc/status"}',
         '"/api/svc/status"}'),
        ('"/api/lab/instances/", "/api/gw/consumers")',
         '"/api/lab/instances/", "/api/gw/consumers", "/api/svc/")',
         '"/api/gw/consumers", "/api/svc/")'),
    ],
    "app/modules/metrics.py": [
        ("        state = 'Ativo' if res.stdout.strip() == 'active' else 'Inativo'\n",
         "        state = {'active': 'Ativo', 'inactive': 'Inativo', 'failed': 'Falha'}.get(res.stdout.strip(), 'Desconhecido')  # modulo servicos: 4 estados\n",
         "'failed': 'Falha'}.get(res.stdout.strip()"),
    ],
    "app/templates/dashboard.html": [
        (MENU_VELHO, MENU_NOVO, 'href="#sec-svc"'),
        ("            {% include '_gw_section.html' %}\n",
         "            {% include '_gw_section.html' %}\n            {% include '_svc_section.html' %}{# modulo servicos #}\n            {% include '_aud_section.html' %}\n",
         "{% include '_svc_section.html' %}"),
        ("{% include '_gw_script.html' %}\n",
         "{% include '_gw_script.html' %}\n{% include '_svc_script.html' %}{# modulo servicos #}\n{% include '_aud_script.html' %}\n",
         "{% include '_svc_script.html' %}"),
        (BADGE_VELHO, BADGE_NOVO, "modulo servicos: 4 estados"),
        ("<h6 class=\"fw-bold mb-3\">Latência HTTP (Apache)</h6>",
         "<h6 class=\"fw-bold mb-3\">Tempo de resposta HTTP (GET / no Apache, ms)</h6>",
         "Tempo de resposta HTTP (GET / no Apache"),
        ("                logBox.innerHTML = data.logs.join('<br>');",
         "                logBox.innerText = data.logs.join('\\n'); // modulo servicos: log tratado como texto",
         "log tratado como texto"),
    ],
}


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
    return plano, erros


def main():
    if "--desfazer" in sys.argv:
        for rel in PATCHES:
            b = os.path.join(REPO, rel + ".bak-svc")
            if os.path.exists(b):
                shutil.copy2(b, os.path.join(REPO, rel))
                print(f"restaurado {rel}")
        print("Reinicie: sudo systemctl restart console-n2")
        return 0
    faltam = [n for n in NOVOS if not os.path.exists(os.path.join(REPO, n))]
    if faltam:
        print("ABORTADO: faltam arquivos do pacote: " + ", ".join(faltam))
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
        b = caminho + ".bak-svc"
        if not os.path.exists(b):
            shutil.copy2(caminho, b)
        tmp = caminho + ".tmp-svc"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(texto)
        shutil.copymode(caminho, tmp)
        os.replace(tmp, caminho)
    print(f"OK: {len(plano)} arquivo(s) alterados (backup .bak-svc).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
