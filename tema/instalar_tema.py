#!/usr/bin/env python3
"""Liga o botão de tema claro/escuro no painel (só front-end; rode como pedro, sem sudo).

Uso:   cd /opt/console-n2 && ./venv/bin/python tema/instalar_tema.py
Ver antes (não grava nada): ./venv/bin/python tema/instalar_tema.py --verificar
Tirar: cd /opt/console-n2 && ./venv/bin/python tema/instalar_tema.py --desfazer

- confere que os parciais novos estão no lugar (app/templates/_tema_head.html e _tema_botao.html);
- dashboard.html: +2 linhas de {% include %}:
    * antes da linha "</head>"            -> CSS do tema escuro + script que evita o flash;
    * antes do selo "Debian • 192.168.100.10" no cabeçalho -> o botão (o nome continua no canto direito);
      se esse selo tiver mudado, usa a 1ª linha do bloco da direita do cabeçalho
      (<div class="d-flex align-items-center gap-3"> logo depois de <header class="top-header">);
- backup app/templates/dashboard.html.bak-tema; se uma âncora não aparecer exatamente 1 vez, para SEM alterar nada;
- rodar de novo não duplica nada; valida com o parser do Jinja e, se falhar, restaura o backup.
--desfazer tira só as 2 linhas (não usa o backup), então não apaga mudanças feitas depois por outros commits.
"""
import os
import shutil
import sys

T = "app/templates"
DASH = os.path.join(T, "dashboard.html")
NOVOS = [os.path.join(T, "_tema_head.html"), os.path.join(T, "_tema_botao.html")]
# (âncora = linha inteira sem espaços nas pontas, linha nova inserida ANTES dela, pista p/ mostrar parecidas)
PATCHES = [
    ("</head>", "{% include '_tema_head.html' %}", "head>"),
    ('<span class="badge bg-secondary">Debian • 192.168.100.10</span>', "{% include '_tema_botao.html' %}", "Debian"),
]


def die(msg):
    print("ABORTADO:", msg)
    print("Nada foi alterado.")
    sys.exit(1)


def validar_jinja():
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(T))
    for f in ["dashboard.html", "_tema_head.html", "_tema_botao.html"]:
        env.parse(open(os.path.join(T, f), encoding="utf-8").read())


CAB = '<header class="top-header">'
BLOCO_DIREITA = '<div class="d-flex align-items-center gap-3">'


def localizar(linhas, ancora):
    """Devolve (índice onde inserir, descrição) ou (None, motivo)."""
    idx = [i for i, l in enumerate(linhas) if l.strip() == ancora]
    if len(idx) == 1:
        return idx[0], f"antes de {ancora[:50]!r}"
    if ancora == "</head>":
        return None, f"linha </head> encontrada {len(idx)} vez(es) (esperado 1)"
    cab = [i for i, l in enumerate(linhas) if l.strip() == CAB]
    if len(cab) == 1:
        for j in range(cab[0] + 1, min(cab[0] + 8, len(linhas))):
            if linhas[j].strip() == BLOCO_DIREITA:
                return j + 1, f"no começo do bloco da direita do cabeçalho (linha {j + 1}); o selo do Debian mudou"
    return None, f"selo do Debian encontrado {len(idx)} vez(es) e o bloco da direita do cabeçalho não foi achado"


def desfazer(linhas):
    novas = {n for _, n, _ in PATCHES}
    resto = [l for l in linhas if l.strip() not in novas]
    if len(resto) == len(linhas):
        print("Nada a desfazer: o dashboard.html não tem as linhas do tema.")
        return
    shutil.copy2(DASH, DASH + ".bak-tema-desfazer")
    open(DASH, "w", encoding="utf-8").write("\n".join(resto))
    print(f"removidas {len(linhas) - len(resto)} linha(s) do tema; backup: {DASH}.bak-tema-desfazer")
    print("DESFEITO. Reinicie: sudo systemctl restart console-n2")


def main():
    if os.path.abspath(os.getcwd()) != "/opt/console-n2":
        die("rode dentro de /opt/console-n2")
    if not os.path.isfile(DASH):
        die(f"não achei {DASH}")
    texto = open(DASH, encoding="utf-8").read()
    linhas = texto.split("\n")
    if "--desfazer" in sys.argv[1:]:
        desfazer(linhas)
        return
    for f in NOVOS:
        if not os.path.isfile(f):
            die(f"falta {f} (copie o pacote para /opt/console-n2 antes)")

    presentes = [n for _, n, _ in PATCHES if any(l.strip() == n for l in linhas)]
    if len(presentes) == len(PATCHES):
        print("já aplicado: o dashboard.html já tem as 2 linhas do tema. Nada a fazer.")
        return
    if presentes:
        die(f"só parte do tema está no dashboard.html ({presentes}); rode com --desfazer e depois de novo")

    plano = []
    for ancora, nova, pista in PATCHES:
        i, desc = localizar(linhas, ancora)
        if i is None:
            for k, l in enumerate(linhas, 1):
                if pista in l or CAB in l:
                    print(f"  {DASH}:{k}: {l.strip()[:120]}")
            die(desc)
        plano.append((i, nova, desc))
    if "--verificar" in sys.argv[1:]:
        for i, nova, desc in plano:
            print(f"aplicaria: {nova}  ({desc})")
        print("VERIFICADO: as âncoras batem. Nada foi gravado.")
        return

    shutil.copy2(DASH, DASH + ".bak-tema")
    print(f"backup: {DASH}.bak-tema")
    for i, nova, desc in sorted(plano, reverse=True):  # de baixo para cima: índices não se deslocam
        ref = linhas[i] if i < len(linhas) else ""
        ind = "    " if nova.endswith("_tema_head.html' %}") else ref[:len(ref) - len(ref.lstrip())]
        linhas.insert(i, ind + nova)
        print(f"patch: +1 linha {desc}")
    open(DASH, "w", encoding="utf-8").write("\n".join(linhas))

    try:
        validar_jinja()
    except Exception as e:  # noqa: BLE001
        shutil.copy2(DASH + ".bak-tema", DASH)
        print(e)
        die("erro de template; dashboard.html restaurado do backup")
    print("Jinja OK")
    print("INSTALADO. Reinicie: sudo systemctl restart console-n2")


if __name__ == "__main__":
    main()
