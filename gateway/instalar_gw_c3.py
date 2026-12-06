#!/usr/bin/env python3
"""Instala a parte do console do commit 3 do Gateway de APIs (rode como pedro, sem sudo).

Uso: cd /opt/console-n2 && python3 gateway/instalar_gw_c3.py

- confere que os arquivos novos estao no lugar (app/gw_*.py, templates _gw_*.html);
- main.py: acrescenta 2 linhas logo depois de 'init_lab(app)' (registrar o blueprint /api/gw);
- app/audit.py: tira o polling /api/gw/status e /api/gw/metrics e audita GET /api/gw/consumers;
- dashboard.html: +3 linhas depois das equivalentes da aba Laboratorios (menu, secao, script);
- backups *.bak-gw; se alguma ancora nao aparecer exatamente 1 vez, para SEM alterar nada;
- valida com py_compile e com o parser do Jinja; se falhar, restaura os backups.
"""
import os
import py_compile
import shutil
import sys

NOVOS = ["app/gw_models.py", "app/gw_service.py", "app/gw_routes.py",
         "app/templates/_gw_section.html", "app/templates/_gw_script.html"]
DASH = "app/templates/dashboard.html"
# (arquivo, ancora (linha inteira, sem espacos nas pontas) ou trecho, novo, modo)
PATCHES = [
    ("main.py", "init_lab(app)", ["from app.gw_routes import init_gw  # gateway de APIs (servico exclusivo)", "init_gw(app)"], "linha"),
    ("app/audit.py", '"/api/lab/capacity"}', '"/api/lab/capacity", "/api/gw/status", "/api/gw/metrics"}', "trecho"),
    ("app/audit.py", '"/api/lab/instances/")', '"/api/lab/instances/", "/api/gw/consumers")', "trecho"),
    (DASH, """<li><a href="#sec-lab" class="nav-link" onclick="switchTab('sec-lab', this)">Laboratórios</a></li>""",
     ["""<li><a href="#sec-gw" class="nav-link" onclick="switchTab('sec-gw', this)">Gateway</a></li>"""], "linha"),
    (DASH, "{% include '_lab_section.html' %}", ["{% include '_gw_section.html' %}"], "linha"),
    (DASH, "{% include '_lab_script.html' %}", ["{% include '_gw_script.html' %}"], "linha"),
]


def die(msg):
    print("ABORTADO:", msg)
    print("Nada foi alterado.")
    sys.exit(1)


def main():
    if os.path.abspath(os.getcwd()) != "/opt/console-n2":
        die("rode dentro de /opt/console-n2")
    for f in NOVOS:
        if not os.path.isfile(f):
            die(f"falta {f} (copie o pacote para /opt/console-n2 antes)")
    textos = {f: open(f, encoding="utf-8").read() for f in {p[0] for p in PATCHES}}
    plano = []
    for arq, ancora, novo, modo in PATCHES:
        t = textos[arq]
        marca = novo if isinstance(novo, str) else novo[-1]
        if marca in t:
            print(f"ja aplicado: {arq}: {marca[:60]}")
            continue
        if modo == "linha":
            idx = [i for i, l in enumerate(t.split("\n")) if l.strip() == ancora]
            if len(idx) != 1:
                for i, l in enumerate(t.split("\n"), 1):
                    if ancora.split("(")[0][:20] in l:
                        print(f"  {arq}:{i}: {l.strip()[:120]}")
                die(f"{arq}: ancora encontrada {len(idx)} vezes (esperado 1): {ancora}")
        elif t.count(ancora) != 1:
            die(f"{arq}: trecho encontrado {t.count(ancora)} vezes (esperado 1): {ancora}")
        plano.append((arq, ancora, novo, modo))

    for f in textos:
        if not os.path.exists(f + ".bak-gw"):
            shutil.copy2(f, f + ".bak-gw")
    print("backups: " + ", ".join(f + ".bak-gw" for f in textos))
    for arq, ancora, novo, modo in plano:
        t = textos[arq]
        if modo == "linha":
            linhas = t.split("\n")
            i = next(i for i, l in enumerate(linhas) if l.strip() == ancora)
            ind = linhas[i][:len(linhas[i]) - len(linhas[i].lstrip())]
            for k, n in enumerate(novo):
                linhas.insert(i + 1 + k, ind + n)
            textos[arq] = "\n".join(linhas)
        else:
            textos[arq] = t.replace(ancora, novo, 1)
        print(f"patch: {arq}")
    for f, t in textos.items():
        open(f, "w", encoding="utf-8").write(t)

    try:
        for f in ["main.py", "app/audit.py", "app/gw_models.py", "app/gw_service.py", "app/gw_routes.py"]:
            py_compile.compile(f, doraise=True)
        from jinja2 import Environment, FileSystemLoader
        env = Environment(loader=FileSystemLoader("app/templates"))
        for f in ("dashboard.html", "_gw_section.html", "_gw_script.html"):
            env.parse(open(os.path.join("app/templates", f), encoding="utf-8").read())
    except Exception as e:  # noqa: BLE001
        for f in textos:
            shutil.copy2(f + ".bak-gw", f)
        print(e)
        die("erro de sintaxe; arquivos restaurados dos backups")
    print("py_compile e Jinja OK")
    print("INSTALADO (parte do console). Proximo: sudo bash gateway/instalar_gw_c3_root.sh")


if __name__ == "__main__":
    main()
