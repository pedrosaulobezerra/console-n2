#!/usr/bin/env python3
"""Liga o menu lateral organizado no painel (só front-end; rode como pedro, sem sudo).

Uso:   cd /opt/console-n2 && ./venv/bin/python menu/instalar_menu.py
Ver antes (não grava nada): ./venv/bin/python menu/instalar_menu.py --verificar
Tirar: cd /opt/console-n2 && ./venv/bin/python menu/instalar_menu.py --desfazer

- confere que os parciais novos estão no lugar (app/templates/_menu_head.html e _menu_script.html);
- dashboard.html: +2 linhas de {% include %}:
    * antes da linha "</head>" (depois do tema) -> CSS do menu + script que aplica o estado salvo sem "pular";
    * logo depois do </ul> que fecha <ul class="nav-sidebar"> (ainda dentro do <nav class="sidebar">)
      -> script que agrupa os itens, põe os ícones e o botão recolher/expandir;
- os <li> do menu NÃO mudam no arquivo (os instaladores dos outros módulos continuam achando suas âncoras);
- backup app/templates/dashboard.html.bak-menu; se uma âncora não aparecer exatamente 1 vez, para SEM alterar nada;
- rodar de novo não duplica nada; valida com o parser do Jinja e, se falhar, restaura o backup.
--desfazer tira só as 2 linhas (não usa o backup), então não apaga mudanças feitas depois por outros commits.
"""
import os
import shutil
import sys

T = "app/templates"
DASH = os.path.join(T, "dashboard.html")
NOVOS = [os.path.join(T, "_menu_head.html"), os.path.join(T, "_menu_script.html")]
L_HEAD = "{% include '_menu_head.html' %}"
L_SCRIPT = "{% include '_menu_script.html' %}"
NAV = '<nav class="sidebar">'
UL = '<ul class="nav-sidebar">'


def die(msg):
    print("ABORTADO:", msg)
    print("Nada foi alterado.")
    sys.exit(1)


def validar_jinja():
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(T))
    for f in ["dashboard.html", "_menu_head.html", "_menu_script.html"]:
        env.parse(open(os.path.join(T, f), encoding="utf-8").read())


def localizar(linhas):
    """Devolve [(índice onde inserir, linha nova, recuo, descrição)] ou morre explicando."""
    head = [i for i, l in enumerate(linhas) if l.strip() == "</head>"]
    if len(head) != 1:
        die(f"linha </head> encontrada {len(head)} vez(es) (esperado 1)")
    nav = [i for i, l in enumerate(linhas) if l.strip() == NAV]
    ul = [i for i, l in enumerate(linhas) if l.strip() == UL]
    if len(nav) != 1 or len(ul) != 1 or ul[0] < nav[0]:
        for k, l in enumerate(linhas, 1):
            if "sidebar" in l:
                print(f"  {DASH}:{k}: {l.strip()[:120]}")
        die(f"esperado 1 '{NAV}' seguido de 1 '{UL}' (achei {len(nav)} e {len(ul)})")
    fim = None
    for j in range(ul[0] + 1, len(linhas)):
        s = linhas[j].strip()
        if s == "</ul>":
            fim = j
            break
        if s.startswith("<ul") or s == "</nav>":
            break
    if fim is None:
        die(f"não achei a linha </ul> que fecha '{UL}' (linha {ul[0] + 1}) antes de </nav>")
    recuo = linhas[fim][:len(linhas[fim]) - len(linhas[fim].lstrip())]
    return [
        (head[0], L_HEAD, "    ", "antes de '</head>'"),
        (fim + 1, L_SCRIPT, recuo, f"depois do </ul> do menu lateral (linha {fim + 1})"),
    ]


def desfazer(linhas):
    resto = [l for l in linhas if l.strip() not in (L_HEAD, L_SCRIPT)]
    if len(resto) == len(linhas):
        print("Nada a desfazer: o dashboard.html não tem as linhas do menu.")
        return
    shutil.copy2(DASH, DASH + ".bak-menu-desfazer")
    open(DASH, "w", encoding="utf-8").write("\n".join(resto))
    print(f"removidas {len(linhas) - len(resto)} linha(s) do menu; backup: {DASH}.bak-menu-desfazer")
    print("DESFEITO. Reinicie: sudo systemctl restart console-n2")


def main():
    if os.path.abspath(os.getcwd()) != "/opt/console-n2" and "--qualquer-pasta" not in sys.argv[1:]:
        die("rode dentro de /opt/console-n2")
    if not os.path.isfile(DASH):
        die(f"não achei {DASH}")
    linhas = open(DASH, encoding="utf-8").read().split("\n")
    if "--desfazer" in sys.argv[1:]:
        desfazer(linhas)
        return
    for f in NOVOS:
        if not os.path.isfile(f):
            die(f"falta {f} (copie o pacote para /opt/console-n2 antes)")

    presentes = [n for n in (L_HEAD, L_SCRIPT) if any(l.strip() == n for l in linhas)]
    if len(presentes) == 2:
        print("já aplicado: o dashboard.html já tem as 2 linhas do menu. Nada a fazer.")
        return
    if presentes:
        die(f"só parte do menu está no dashboard.html ({presentes}); rode com --desfazer e depois de novo")

    plano = localizar(linhas)
    if "--verificar" in sys.argv[1:]:
        for _, nova, _, desc in plano:
            print(f"aplicaria: {nova}  ({desc})")
        print("VERIFICADO: as âncoras batem. Nada foi gravado.")
        return

    shutil.copy2(DASH, DASH + ".bak-menu")
    print(f"backup: {DASH}.bak-menu")
    for i, nova, recuo, desc in sorted(plano, reverse=True):  # de baixo para cima: índices não se deslocam
        linhas.insert(i, recuo + nova)
        print(f"patch: +1 linha {desc}")
    open(DASH, "w", encoding="utf-8").write("\n".join(linhas))

    try:
        validar_jinja()
    except Exception as e:  # noqa: BLE001
        shutil.copy2(DASH + ".bak-menu", DASH)
        print(e)
        die("erro de template; dashboard.html restaurado do backup")
    print("Jinja OK")
    print("INSTALADO. Reinicie: sudo systemctl restart console-n2")


if __name__ == "__main__":
    main()
