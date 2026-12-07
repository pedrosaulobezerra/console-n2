#!/usr/bin/env python3
"""T-MENU-01 - menu lateral organizado (grupos, ícones, fixo, recolher/expandir).

Renderiza o dashboard.html REAL (Jinja) da pasta indicada, com e sem as 2 linhas do menu
(o "sem" vem do dashboard.html.bak-menu), serve num HTTP local com o Bootstrap e o Chart.js do console
e testa no Chrome headless (Playwright). As APIs não existem aqui (respondem 404): o teste é só da interface.

Uso:  python3 T-MENU-01-menu-lateral.py <pasta-do-console> <axe.min.js> [saida.txt]
"""
import functools
import json
import http.server
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import sync_playwright

RAIZ = os.path.abspath(sys.argv[1])
AXE = open(sys.argv[2], encoding="utf-8").read()
SAIDA = sys.argv[3] if len(sys.argv) > 3 else None
T = os.path.join(RAIZ, "app", "templates")
CHROME = shutil.which("google-chrome") or shutil.which("chromium")
SECOES = ["sec-visao-geral", "sec-arquivos", "sec-email", "sec-ssh", "sec-logs", "sec-dns", "sec-dhcp",
          "sec-lab", "sec-gw", "sec-svc", "sec-aud", "sec-usr"]
GRUPOS_ESPERADOS = [
    ("Monitoramento", ["Visão geral", "Logs técnicos"]),
    ("Serviços do servidor", ["Arquivos / FTP", "E-mail (SMTP/IMAP)", "Acesso SSH"]),
    ("Rede", ["DNS", "DHCP", "Gateway"]),
    ("Laboratório", ["Laboratórios"]),
    ("Administração", ["Serviços", "Auditoria", "Usuários"]),
    ("Próximas etapas", ["Novos serviços"]),
]

METRICAS = json.dumps({
    "metrics": {"cpu": 3, "mem_used_gb": 1.64, "mem_total_gb": 2.42, "disk_used_gb": 7.83, "disk_total_gb": 18.46,
                "uptime": "7 hours, 57 minutes", "timestamp": "10:46:36", "http_latency_ms": 2},
    "services": [{"name": n, "port": pt, "state": "Ativo"} for n, pt in [
        ("Apache • HTTP", 80), ("vsftpd • FTP", 21), ("Postfix • SMTP", 25), ("Dovecot • IMAP", 143),
        ("OpenSSH", 22), ("BIND9 • DNS", 53), ("Kea • DHCP", 67)]],
    "logs": [f"[10:46:{i:02d}] linha de log de exemplo {i}" for i in range(12)],
}).encode()
linhas_saida = []
falhas = []


def log(s):
    print(s)
    linhas_saida.append(s)


def ok(nome, cond, extra=""):
    log(f"{'OK   ' if cond else 'FALHA'} {nome} {extra}".rstrip())
    if not cond:
        falhas.append(nome)


class U:
    id = 1
    username = "pedro"
    role = "Admin"
    is_authenticated = True


def render(nome_template, texto=None):
    env = Environment(loader=FileSystemLoader(T))
    env.globals["url_for"] = lambda ep, filename="": f"/static/{filename}"
    env.globals["csrf_token"] = lambda: "teste"
    tpl = env.from_string(texto) if texto is not None else env.get_template(nome_template)
    return tpl.render(user=U(), current_user=U(), session={}, request=None)


def main():
    www = tempfile.mkdtemp(prefix="tmenu-")
    shutil.copytree(os.path.join(RAIZ, "app", "static"), os.path.join(www, "static"))
    dash = open(os.path.join(T, "dashboard.html"), encoding="utf-8").read()
    original = open(os.path.join(T, "dashboard.html.bak-menu"), encoding="utf-8").read()
    assert "_menu_head.html" in dash and "_menu_script.html" in dash, "menu não instalado nesta pasta"
    paginas = {
        "menu.html": render(None, dash),
        "original.html": render(None, original),
        # Usuários escondido no HTML (ex.: perfil sem acesso) + um item novo desconhecido
        "variante.html": render(None, dash.replace(
            '<li><a href="#sec-usr"', '<li hidden><a href="#sec-usr"').replace(
            "<li><a href=\"#sec-gw\"", "<li><a href=\"#sec-novo\" class=\"nav-link\" onclick=\"switchTab('sec-visao-geral', this)\">Módulo novo</a></li>\n            <li><a href=\"#sec-gw\"")),
    }
    for n, h in paginas.items():
        open(os.path.join(www, n), "w", encoding="utf-8").write(h)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _api(self):
            if not self.path.startswith("/api/"):
                return False
            if self.path.startswith("/api/metrics"):
                corpo, cod = METRICAS, 200
            else:
                corpo, cod = b'{"error": "API ausente no teste"}', 503
            self.send_response(cod)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)
            return True

        def do_GET(self):
            if not self._api():
                super().do_GET()

        def do_POST(self):
            self._api()

    handler = functools.partial(Handler, directory=www)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"

    log("T-MENU-01 - menu lateral organizado (grupos, ícones, fixo, recolher/expandir)")
    log(f"data: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    with sync_playwright() as p:
        nav_ = p.chromium.launch(executable_path=CHROME, headless=True)
        if os.environ.get("ENTRADA"):
            log("entrada: " + os.environ["ENTRADA"])
        log(f"ambiente: Chrome {nav_.version} headless; dashboard.html real renderizado com Jinja; "
            "Bootstrap 5.3.2 do console e Chart.js 4; /api/metrics com dados fixos, demais APIs respondem 503; tema claro/escuro do pacote tema")
        log("")
        erros = []

        def nova(largura=1600, altura=1000, esquema="light", estado=None):
            ctx = nav_.new_context(viewport={"width": largura, "height": altura}, color_scheme=esquema)
            if estado:
                ctx.add_init_script(f"try{{localStorage.setItem('console-n2-menu','{estado}')}}catch(e){{}}")
            # registra o estado do menu no instante em que o conteúdo principal começa a ser lido
            ctx.add_init_script("""
              new MutationObserver(function (ms, ob) {
                var c = document.querySelector('.content');
                if (c && !window.__noNascer) {
                  var s = document.querySelector('nav.sidebar');
                  window.__noNascer = { menu: document.documentElement.getAttribute('data-menu'),
                    grupos: document.querySelectorAll('.menu-grupo').length,
                    largura: s ? s.getBoundingClientRect().width : -1 };
                  ob.disconnect();
                }
              }).observe(document, { childList: true, subtree: true });""")
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: erros.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "404" not in m.text and "Failed to load" not in m.text
                  and erros.append(m.text))
            return ctx, pg

        # ---------- 1. estrutura ----------
        ctx, pg = nova()
        pg.goto(base + "menu.html")
        pg.wait_for_load_state("load")
        grupos = pg.evaluate("""() => [...document.querySelectorAll('.menu-grupo')].filter(g => !g.hidden).map(g => [
            g.querySelector('.menu-grupo-titulo').textContent,
            [...g.querySelectorAll('a.nav-link')].map(a => a.querySelector('.menu-rotulo').textContent)])""")
        ok("grupos e ordem dos itens", [tuple([g[0], g[1]]) for g in grupos] == [tuple(g) for g in GRUPOS_ESPERADOS],
           str([g[0] for g in grupos]))
        links = pg.evaluate("""() => [...document.querySelectorAll('nav.sidebar a.nav-link')].map(a => ({
            href: a.getAttribute('href'), onclick: a.getAttribute('onclick'), svg: !!a.querySelector('svg.menu-icone')}))""")
        ok("os 13 links continuam (12 seções + Parte 2)", len(links) == 13, str(len(links)))
        ok("todo link tem ícone SVG embutido", all(l["svg"] for l in links))
        ok("href e onclick=switchTab preservados",
           all(l["onclick"] == f"switchTab('{l['href'][1:]}', this)" for l in links if l["href"] != "#")
           and sorted(l["href"][1:] for l in links if l["href"] != "#") == sorted(SECOES))
        ok("sem pedido de rede externo (ícones embutidos)",
           pg.evaluate("() => performance.getEntriesByType('resource').every(r => r.name.startsWith(location.origin))"))
        ok("Parte 2 desabilitado fora do Tab", pg.evaluate(
            "() => { const a = document.querySelector('a.nav-link.disabled'); return a.tabIndex === -1 && a.getAttribute('aria-disabled') === 'true'; }"))

        # ---------- 2. navegação ----------
        for nome, sec in [("Gateway", "sec-gw"), ("DNS", "sec-dns"), ("Usuários", "sec-usr"), ("Visão geral", "sec-visao-geral")]:
            pg.get_by_role("link", name=nome, exact=True).click()
            vis = pg.evaluate(f"() => [...document.querySelectorAll('.tab-section')].filter(s => !s.classList.contains('d-none')).map(s => s.id)")
            cur = pg.evaluate("() => [...document.querySelectorAll('[aria-current=page]')].map(a => a.textContent.trim())")
            ok(f"clique em {nome} abre {sec} (aria-current)", vis == [sec] and cur == [nome], f"{vis} {cur}")

        # ---------- 3. fixo ao rolar ----------
        # página comprida (sem dados reais a Visão geral cabe na tela): espaço extra no fim do <main>
        pg.evaluate("() => { const d = document.createElement('div'); d.id = 'espaco'; d.style.height = '3000px'; document.querySelector('main').appendChild(d); }")
        pg.evaluate("() => window.scrollTo(0, 3000)")
        pg.wait_for_timeout(150)
        y = pg.evaluate("() => [window.scrollY, document.querySelector('nav.sidebar').getBoundingClientRect().top, document.querySelector('.brand-box').getBoundingClientRect().top]")
        ok("menu fica fixo ao rolar a página", y[0] > 300 and abs(y[1]) < 1 and abs(y[2]) < 1, f"scrollY={y[0]} topo={y[1]}")
        pg.evaluate("() => { document.getElementById('espaco').remove(); window.scrollTo(0, 0); }")
        pg.screenshot(path=os.path.join(www, "claro-expandido.png"))
        ctx.close()

        ctx, pg = nova(1366, 560)
        pg.goto(base + "menu.html")
        r = pg.evaluate("""() => { const u = document.querySelector('.nav-sidebar'), b = document.getElementById('menuAlternar').getBoundingClientRect();
            return [u.scrollHeight > u.clientHeight, getComputedStyle(u).overflowY, b.bottom <= innerHeight]; }""")
        ok("tela baixa: menu rola sozinho e o botão continua visível", r == [True, "auto", True], str(r))
        ctx.close()

        # ---------- 4. recolher / expandir ----------
        ctx, pg = nova()
        pg.goto(base + "menu.html")
        b = pg.locator("#menuAlternar")
        ok("botão começa 'Recolher menu', aria-expanded=true",
           b.get_attribute("aria-expanded") == "true" and b.inner_text().strip() == "Recolher menu")
        larg_conteudo_antes = pg.evaluate("() => document.querySelector('.content').getBoundingClientRect().width")
        b.click()
        pg.wait_for_timeout(350)
        st = pg.evaluate("""() => [document.querySelector('nav.sidebar').getBoundingClientRect().width,
            localStorage.getItem('console-n2-menu'), document.getElementById('menuAlternar').getAttribute('aria-expanded'),
            document.querySelector('.content').getBoundingClientRect().width]""")
        ok("recolher: 72 px, salvo e aria-expanded=false", st[0] == 72 and st[1] == "recolhido" and st[2] == "false", str(st[:3]))
        ok("conteúdo ganha o espaço", st[3] - larg_conteudo_antes == 188, f"+{st[3] - larg_conteudo_antes}px")
        ok("recolhido: nome continua acessível ao leitor de tela",
           pg.get_by_role("link", name="Gateway", exact=True).count() == 1
           and pg.get_by_role("button", name="Expandir menu").count() == 1)
        rot = pg.evaluate("() => getComputedStyle(document.querySelector('a[href=\"#sec-gw\"] .menu-rotulo')).clip")
        ok("recolhido: rótulo visualmente oculto", "rect(0px" in rot, rot)
        pg.locator('a[href="#sec-gw"]').hover()
        d = pg.evaluate("""() => { const d = document.querySelector('.menu-dica'), a = document.querySelector('a[href="#sec-gw"]').getBoundingClientRect();
            const r = d.getBoundingClientRect(); return [d.hidden, d.textContent, r.left >= a.right, Math.abs((r.top + r.height/2) - (a.top + a.height/2)) < 2]; }""")
        ok("dica 'Gateway' ao passar o mouse, ao lado do ícone", d == [False, "Gateway", True, True], str(d))
        pg.screenshot(path=os.path.join(www, "claro-recolhido.png"))
        pg.mouse.move(900, 500)
        ok("dica some ao sair do menu", pg.evaluate("() => document.querySelector('.menu-dica').hidden"))
        pg.get_by_role("link", name="DHCP", exact=True).click()
        ok("recolhido: navegação continua", pg.evaluate("() => !document.getElementById('sec-dhcp').classList.contains('d-none')"))

        pg.reload()
        pg.wait_for_load_state("load")
        nasc = pg.evaluate("() => window.__noNascer")
        ok("recarregar: continua recolhido, sem pular (estado e grupos prontos antes do conteúdo)",
           nasc["menu"] == "recolhido" and nasc["grupos"] >= 5 and nasc["largura"] == 72, str(nasc))
        pg.locator("#menuAlternar").click()
        pg.wait_for_timeout(350)
        ok("expandir de novo: 260 px e salvo", pg.evaluate(
            "() => [document.querySelector('nav.sidebar').getBoundingClientRect().width, localStorage.getItem('console-n2-menu')]") == [260, "expandido"])
        ctx.close()

        ctx, pg = nova()
        pg.goto(base + "menu.html")
        nasc = pg.evaluate("() => window.__noNascer")
        ok("1ª visita: expandido e montado antes do conteúdo", nasc["menu"] == "expandido" and nasc["grupos"] >= 5 and nasc["largura"] == 260, str(nasc))
        ctx.close()

        # ---------- 5. teclado ----------
        ctx, pg = nova()
        pg.goto(base + "menu.html")
        foco = []
        for _ in range(20):
            pg.keyboard.press("Tab")
            foco.append(pg.evaluate("() => document.activeElement.id || document.activeElement.textContent.trim()"))
            if foco[-1] == "menuAlternar":
                break
        ok("Tab percorre os 12 itens e chega no botão", foco[-1] == "menuAlternar" and len(foco) == 13, f"{len(foco)} Tabs")
        contorno = pg.evaluate("() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle + ' ' + s.outlineWidth; }")
        ok("foco visível no botão", contorno == "solid 3px", contorno)
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(300)
        ok("Enter recolhe", pg.evaluate("() => document.documentElement.getAttribute('data-menu')") == "recolhido")
        pg.keyboard.press("Shift+Tab")
        d = pg.evaluate("() => [document.activeElement.getAttribute('href'), document.querySelector('.menu-dica').hidden, document.querySelector('.menu-dica').textContent]")
        ok("recolhido: foco pelo teclado mostra a dica", d[1] is False and d[2] == "Usuários", str(d))
        pg.keyboard.press("Escape")
        ok("Esc esconde a dica", pg.evaluate("() => document.querySelector('.menu-dica').hidden"))
        pg.keyboard.press("Enter")
        ok("Enter no item abre a seção", pg.evaluate("() => !document.getElementById('sec-usr').classList.contains('d-none')"))
        pg.locator("#menuAlternar").focus()
        pg.keyboard.press("Space")
        pg.wait_for_timeout(300)
        ok("Espaço expande", pg.evaluate("() => document.documentElement.getAttribute('data-menu')") == "expandido")
        ctx.close()

        # ---------- 6. tema escuro + contraste ----------
        for esquema, nome in [("light", "claro"), ("dark", "escuro")]:
            for estado in ["expandido", "recolhido"]:
                ctx, pg = nova(esquema=esquema, estado=estado)
                pg.goto(base + "menu.html")
                pg.wait_for_load_state("load")
                tema = pg.evaluate("() => document.documentElement.getAttribute('data-tema')")
                pg.add_script_tag(content=AXE)
                res = pg.evaluate("""async () => (await axe.run('nav.sidebar', {runOnly: ['color-contrast', 'aria-allowed-attr', 'aria-valid-attr-value',
                    'button-name', 'link-name', 'list', 'listitem', 'nested-interactive', 'aria-command-name']})).violations.map(v => v.id + ': ' + v.nodes.length)""")
                ok(f"axe no menu ({nome}, {estado}): contraste, nomes e listas", tema == nome and res == [], f"{tema} {res}")
                if estado == "recolhido":
                    pg.locator('a[href="#sec-dns"]').hover()
                    cores = pg.evaluate("() => { const s = getComputedStyle(document.querySelector('.menu-dica')); return [s.backgroundColor, s.color]; }")
                    log(f"      dica no tema {nome}: fundo {cores[0]}, texto {cores[1]}")
                if esquema == "dark":
                    pg.screenshot(path=os.path.join(www, f"escuro-{estado}.png"))
                ctx.close()

        # ---------- 7. resto da página igual ao original (tema claro, menu expandido) ----------
        ctx, pg = nova()
        ctx2 = nav_.new_context(viewport={"width": 1600, "height": 1000}, color_scheme="light")
        po = ctx2.new_page()
        pg.goto(base + "menu.html")
        po.goto(base + "original.html")
        for pagina in (pg, po):
            pagina.add_style_tag(content="canvas{visibility:hidden!important} *{transition:none!important;animation:none!important}")
        for sec in SECOES:
            for pagina in (pg, po):
                pagina.evaluate(f"() => switchTab('{sec}', document.querySelector('a[href=\"#{sec}\"]'))")
                pagina.wait_for_timeout(60)
            a = pg.locator("main").screenshot()
            o = po.locator("main").screenshot()
            ok(f"conteúdo igual ao original: {sec}", a == o)
        cab = pg.locator("header.top-header").screenshot() == po.locator("header.top-header").screenshot()
        ok("cabeçalho igual ao original (tema, nome, Sair)", cab)
        ctx.close()
        ctx2.close()

        # ---------- 8. tela estreita ----------
        ctx, pg = nova(390, 800, estado="expandido")
        pg.goto(base + "menu.html")
        nasc = pg.evaluate("() => window.__noNascer")
        ok("celular: começa como trilho de ícones (72 px) mesmo com 'expandido' salvo", nasc["menu"] == "recolhido" and nasc["largura"] == 72, str(nasc))
        ctxo = nav_.new_context(viewport={"width": 390, "height": 800})
        po = ctxo.new_page()
        po.goto(base + "original.html")
        lo = po.evaluate("() => document.documentElement.scrollWidth")
        ctxo.close()
        lm = pg.evaluate("() => document.documentElement.scrollWidth")
        # o cabeçalho (tema, Debian, nome, Sair) já não cabia em 390 px antes do menu; o menu não pode piorar isso
        ok("celular: largura da página não aumenta em relação ao original", lm <= lo, f"{lm}px com o menu, {lo}px no original")
        pg.locator("#menuAlternar").click()
        pg.wait_for_timeout(300)
        r = pg.evaluate("""() => { const s = document.querySelector('nav.sidebar'), c = document.querySelector('.content');
            return [s.getBoundingClientRect().width, getComputedStyle(s).position, getComputedStyle(document.querySelector('.menu-fundo')).display,
                    c.getBoundingClientRect().left, localStorage.getItem('console-n2-menu')]; }""")
        ok("celular: expandir abre por cima do conteúdo, com fundo escuro", r[:3] == [260, "fixed", "block"] and r[3] == 72, str(r))
        ok("celular: não muda a preferência salva do computador", r[4] == "expandido")
        pg.screenshot(path=os.path.join(www, "celular-aberto.png"))
        pg.get_by_role("link", name="DNS", exact=True).click()
        pg.wait_for_timeout(300)
        r = pg.evaluate("() => [document.documentElement.getAttribute('data-menu'), document.documentElement.hasAttribute('data-menu-sobreposto'), !document.getElementById('sec-dns').classList.contains('d-none')]")
        ok("celular: escolher um item abre a seção e fecha o menu", r == ["recolhido", False, True], str(r))
        pg.locator("#menuAlternar").click()
        pg.keyboard.press("Escape")
        ok("celular: Esc fecha o menu", pg.evaluate("() => document.documentElement.getAttribute('data-menu')") == "recolhido")
        pg.locator("#menuAlternar").click()
        pg.mouse.click(350, 400)
        ok("celular: clicar fora fecha o menu", pg.evaluate("() => document.documentElement.getAttribute('data-menu')") == "recolhido")
        pg.set_viewport_size({"width": 1400, "height": 900})
        pg.wait_for_timeout(300)
        ok("aumentar a janela volta à preferência salva (expandido)", pg.evaluate(
            "() => [document.documentElement.getAttribute('data-menu'), document.querySelector('nav.sidebar').getBoundingClientRect().width]") == ["expandido", 260])
        ctx.close()

        # ---------- 9. variante: item escondido e item novo ----------
        ctx, pg = nova()
        pg.goto(base + "variante.html")
        v = pg.evaluate("""() => ({ usr: document.querySelector('a[href="#sec-usr"]').offsetParent === null,
            adm: [...document.querySelectorAll('.menu-grupo')].find(g => g.textContent.startsWith('Administração')).hidden,
            outros: [...document.querySelectorAll('.menu-grupo')].filter(g => g.querySelector('.menu-grupo-titulo').textContent === 'Outros')
                     .map(g => [...g.querySelectorAll('.menu-rotulo')].map(s => s.textContent)) })""")
        ok("item escondido no HTML (Usuários) continua escondido", v["usr"] is True and v["adm"] is False, str(v))
        ok("item novo fora da lista vai para 'Outros', com ícone", v["outros"] == [["Módulo novo"]], str(v["outros"]))
        ctx.close()

        ok("sem erro de JavaScript no console", not erros, str(erros[:3]))
        nav_.close()
    srv.shutdown()
    for f in sorted(os.listdir(www)):
        if f.endswith(".png"):
            shutil.copy(os.path.join(www, f), os.path.join(os.path.dirname(SAIDA) if SAIDA else ".", "T-MENU-01-" + f))
    log("")
    log(f"RESUMO: {sum(1 for l in linhas_saida if l.startswith('OK'))} OK, {len(falhas)} falha(s) {falhas}")
    if SAIDA:
        open(SAIDA, "w", encoding="utf-8").write("\n".join(linhas_saida) + "\n")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
