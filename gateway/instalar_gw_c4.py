#!/usr/bin/env python3
"""Instala a parte do console do commit 4 do Gateway de APIs: painel atras do HTTPS (rode como pedro, sem sudo).

Uso: cd /opt/console-n2 && ./venv/bin/python gateway/instalar_gw_c4.py

- confere que app/painel_https.py esta no lugar;
- main.py: +2 linhas logo depois de 'init_gw(app)' (ProxyFix restrito ao nginx local e cookies Secure/HttpOnly/SameSite);
- main.py: troca "app.run(host='0.0.0.0', port=5000, debug=False)" por app.run(host=bind_painel(), ...),
  que escuta so em 127.0.0.1 (CONSOLE_BIND=0.0.0.0 no /etc/console-n2.env desfaz isso sem mexer no codigo);
- backup main.py.bak-gw4; se uma ancora nao aparecer exatamente 1 vez, para SEM alterar nada;
- valida com py_compile e importando app/painel_https.py; se falhar, restaura o backup.
Nada muda no ar ate o console reiniciar (o instalador root faz isso depois de ligar o HTTPS).
"""
import os
import py_compile
import shutil
import sys

ARQ = "main.py"
INIT_ANCORA = "init_gw(app)"
INIT_NOVO = ["from app.painel_https import init_painel_https  # painel atras do HTTPS do gateway (commit 4)",
             "init_painel_https(app)"]
RUN_ANCORA = "app.run(host='0.0.0.0', port=5000, debug=False)"
RUN_NOVO = ["from app.painel_https import bind_painel  # Flask so em 127.0.0.1; da rede, so pelo HTTPS (porta 443)",
            "app.run(host=bind_painel(), port=5000, debug=False)"]


def die(msg):
    print("ABORTADO:", msg)
    print("Nada foi alterado.")
    sys.exit(1)


def achar(linhas, ancora):
    return [i for i, l in enumerate(linhas) if l.strip() == ancora]


def main():
    if os.path.abspath(os.getcwd()) != "/opt/console-n2":
        die("rode dentro de /opt/console-n2")
    if not os.path.isfile("app/painel_https.py"):
        die("falta app/painel_https.py (copie o pacote para /opt/console-n2 antes)")
    t = open(ARQ, encoding="utf-8").read()
    linhas = t.split("\n")
    fazer_init = INIT_NOVO[-1] not in t
    fazer_run = RUN_NOVO[-1] not in t
    if not fazer_init and not fazer_run:
        print("ja aplicado: main.py")
        print("INSTALADO (parte do console). Proximo: sudo bash gateway/instalar_gw_c4_root.sh")
        return
    if fazer_init and len(achar(linhas, INIT_ANCORA)) != 1:
        die(f"main.py: '{INIT_ANCORA}' aparece {len(achar(linhas, INIT_ANCORA))} vezes (esperado 1; o commit 3 esta aplicado?)")
    if fazer_run and len(achar(linhas, RUN_ANCORA)) != 1:
        for i, l in enumerate(linhas, 1):
            if "app.run(" in l:
                print(f"  main.py:{i}: {l.strip()[:120]}")
        die(f"main.py: linha exata nao encontrada: {RUN_ANCORA}")

    if not os.path.exists(ARQ + ".bak-gw4"):
        shutil.copy2(ARQ, ARQ + ".bak-gw4")
    print(f"backup: {ARQ}.bak-gw4")
    if fazer_run:
        i = achar(linhas, RUN_ANCORA)[0]
        ind = linhas[i][:len(linhas[i]) - len(linhas[i].lstrip())]
        linhas[i:i + 1] = [ind + n for n in RUN_NOVO]
        print("patch: main.py (app.run so em 127.0.0.1)")
    if fazer_init:
        i = achar(linhas, INIT_ANCORA)[0]
        ind = linhas[i][:len(linhas[i]) - len(linhas[i].lstrip())]
        linhas[i + 1:i + 1] = [ind + n for n in INIT_NOVO]
        print("patch: main.py (init_painel_https depois de init_gw)")
    open(ARQ, "w", encoding="utf-8").write("\n".join(linhas))

    try:
        py_compile.compile(ARQ, doraise=True)
        py_compile.compile("app/painel_https.py", doraise=True)
        sys.path.insert(0, os.getcwd())
        import app.painel_https as ph  # noqa: F401  (confere que o werkzeug do venv tem o ProxyFix)
    except Exception as e:  # noqa: BLE001
        shutil.copy2(ARQ + ".bak-gw4", ARQ)
        print(e)
        die("erro; main.py restaurado do backup (use ./venv/bin/python, nao o python3 do sistema)")
    print("py_compile e importacao OK")
    print("INSTALADO (parte do console). Proximo: sudo bash gateway/instalar_gw_c4_root.sh")


if __name__ == "__main__":
    main()
