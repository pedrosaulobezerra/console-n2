#!/usr/bin/env python3
"""gw_experimento.py - experimento de carga controlada do Gateway de APIs (commit 4), lado do Debian.

Subcomandos (rode de /opt/console-n2, depois de 'sudo -v'):

  monitor    amostra CPU por componente (nginx a/b, controlador, API 9101/9102, console), CPU total e RAM
             livre a cada 1 s, ate Ctrl+C. Deixe rodando num terminal enquanto o Ubuntu gera P1 e P3.
             Avisa se RAM livre < 300 MB ou CPU > 95% por 15 s (criterio de parada: pare o gerador).

  servidor   roda no proprio Debian os perfis de taxa baixa, 3 vezes cada, com as acoes automaticas:
               P0 base: 50 req/s direto na API (127.0.0.1:9101), sem gateway
               P2 limite compartilhado: cliente 'padrao', 10 req/s em a + 10 em b; e a contraprova
                  sem cota global (controlador parado + politica local_cheio)
               P4 falha do controlador: cliente 'padrao' a 50 req/s; stop aos 20 s e start aos 50 s;
                  depois o mesmo com kill -STOP / -CONT
             Cria clientes temporarios pela ferramenta console-gw-chaves e revoga no fim
             (depois, na aba Gateway, clique em "Reaplicar configuracao").

  relatorio  junta tudo e escreve evidencias/T-GW-EXP-<data>.md com o veredito de H1 a H4:
               - resumos do Ubuntu (P1 e P3) copiados para evidencias/exp/
               - custo do gateway no servidor, lido do log JSON das replicas (rt - urt), por passo
               - CPU por componente do monitor, por passo (gargalo de H3)
               - resultados do 'servidor'

Por que P0/P2/P4 rodam no Debian: sao taxas baixas (<= 50 req/s), precisam de sudo no tempo certo
(parar/travar o controlador, trocar politica) e P0 precisa do 127.0.0.1. P1 e P3 (ate centenas de req/s)
rodam no Ubuntu para o gerador nao disputar CPU com o gateway (secao 7 do desenho).
"""
from __future__ import annotations

import argparse
import glob
import gzip
import io
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import (REPO, Gateway, carga, criar_cliente, ctl_pid, p_ms, politica, revogar_cliente,  # noqa: E402
                    sudo, sudo_disponivel)

PASTA_EXP = os.environ.get("GW_EXP_PASTA") or os.path.join(REPO, "evidencias", "exp")
LOGS = ["/var/log/console-gw/a.access.json", "/var/log/console-gw/b.access.json"]
CAMINHO = "/v1/eco?atraso_ms=10"
REPS = 3
D_BASE, D_P4, F_INI, F_FIM, AQUEC = 60, 80, 20, 50, 5     # segundos (desenho, secao 7)
METAS = {"H1_custo_p95_ms": 5.0, "H2_alvo": 10.0, "H2_tol": 0.05, "H2_sem_cota_min": 18.0,
         "H3_min_rps": 300, "H3_p95_ms": 100.0, "H3_erro_pct": 1.0,
         "H4_troca_s": 1.0, "H4_travado_p95_ms": 250.0, "H4_volta_s": 2.0}


def agora_txt():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def mediana(v):
    v = [x for x in v if x is not None]
    return round(statistics.median(v), 2) if v else None


# ====================================================================== monitor de CPU/RAM (/proc)
def _ler(p):
    try:
        with open(p, encoding="ascii", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _mestres_nginx():
    m = {}
    for r in ("a", "b"):
        pid = _ler(f"/run/console-gw-{r}.pid").strip()
        if pid:
            m[pid] = f"nginx_{r}"
    return m


def _componentes():
    """pid -> componente, pelos nomes de comando (sem sudo: /proc/<pid>/stat e cmdline sao legiveis)."""
    mestres = _mestres_nginx()
    comp = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        cmd = _ler(f"/proc/{d}/cmdline").replace("\0", " ")
        if "console_gw_ctl.py" in cmd:
            comp[d] = "controlador"
        elif "console_gw_api.py" in cmd:
            comp[d] = "api_9101" if "9101" in cmd else "api_9102"
        elif d in mestres:
            comp[d] = mestres[d]
        elif cmd.startswith("nginx: worker") or cmd.startswith("nginx: cache"):
            st = _ler(f"/proc/{d}/stat")
            try:
                pai = st.rsplit(")", 1)[1].split()[1]
            except IndexError:
                continue
            if pai in mestres:
                comp[d] = mestres[pai]
        elif "main.py" in cmd and "python" in cmd:
            comp[d] = "console"
    return comp


def _ticks(pid):
    st = _ler(f"/proc/{pid}/stat")
    try:
        c = st.rsplit(")", 1)[1].split()
        return int(c[11]) + int(c[12])          # utime + stime
    except (IndexError, ValueError):
        return None


def _cpu_total():
    c = _ler("/proc/stat").splitlines()[0].split()[1:]
    v = [int(x) for x in c]
    return sum(v), v[3] + v[4]                  # total, ocioso (idle + iowait)


def _ram_livre_mb():
    for l in _ler("/proc/meminfo").splitlines():
        if l.startswith("MemAvailable:"):
            return int(l.split()[1]) // 1024
    return None


class Monitor:
    """Amostra a cada 1 s. CPU por componente em % de UM nucleo (100 = um nucleo cheio)."""
    NOMES = ["nginx_a", "nginx_b", "controlador", "api_9101", "api_9102", "console"]

    def __init__(self, arquivo=None, avisar=False):
        self.arquivo, self.avisar = arquivo, avisar
        self.linhas, self._parar = [], threading.Event()
        self.hz = os.sysconf("SC_CLK_TCK")

    def rodar(self):
        f = open(self.arquivo, "w", encoding="utf-8") if self.arquivo else None
        if f:
            f.write("epoch,cpu_total_pct,ram_livre_mb," + ",".join(self.NOMES) + "\n")
        comp, ant, tot_ant, t_ant = _componentes(), {}, _cpu_total(), time.time()
        for pid in comp:
            ant[pid] = _ticks(pid)
        alto, n = 0, 0
        while not self._parar.wait(1.0):
            n += 1
            if n % 10 == 0:                    # processos novos (reload do nginx, restart do controlador)
                comp = _componentes()
            t, tot = time.time(), _cpu_total()
            dt = max(1e-6, t - t_ant)
            soma = {k: 0.0 for k in self.NOMES}
            for pid, nome in list(comp.items()):
                tk = _ticks(pid)
                if tk is None:
                    continue
                if ant.get(pid) is not None:
                    soma[nome] += 100.0 * (tk - ant[pid]) / self.hz / dt
                ant[pid] = tk
            dtot, docioso = tot[0] - tot_ant[0], tot[1] - tot_ant[1]
            cpu = round(100.0 * (1 - docioso / dtot), 1) if dtot > 0 else 0.0
            ram = _ram_livre_mb()
            linha = [round(t, 1), cpu, ram] + [round(soma[k], 1) for k in self.NOMES]
            self.linhas.append(linha)
            if f:
                f.write(",".join(str(x) for x in linha) + "\n")
                f.flush()
            tot_ant, t_ant = tot, t
            if self.avisar:
                alto = alto + 1 if cpu > 95 else 0
                if alto == 15:
                    print(f"{datetime.now():%H:%M:%S} AVISO: CPU > 95% ha 15 s - criterio de parada, pare o gerador")
                if ram is not None and ram < 300:
                    print(f"{datetime.now():%H:%M:%S} AVISO: RAM livre {ram} MB < 300 MB - pare o gerador")
                if n % 15 == 0:
                    print(f"{datetime.now():%H:%M:%S} CPU {cpu:5.1f}%  RAM livre {ram} MB  " +
                          "  ".join(f"{k}={soma[k]:.0f}" for k in self.NOMES))
        if f:
            f.close()

    def iniciar(self):
        self.th = threading.Thread(target=self.rodar, daemon=True)
        self.th.start()
        return self

    def parar(self):
        self._parar.set()
        self.th.join(timeout=3)

    def media(self, desde, ate):
        sel = [l for l in self.linhas if desde <= l[0] <= ate]
        return media_monitor(sel)


def media_monitor(sel):
    if not sel:
        return None
    r = {"amostras": len(sel), "cpu_total_pct": round(statistics.mean(l[1] for l in sel), 1),
         "ram_livre_min_mb": min(l[2] for l in sel if l[2] is not None)}
    for i, k in enumerate(Monitor.NOMES):
        r[k] = round(statistics.mean(l[3 + i] for l in sel), 1)
    return r


def cmd_monitor(_a):
    os.makedirs(PASTA_EXP, exist_ok=True)
    arq = os.path.join(PASTA_EXP, f"monitor-{datetime.now():%Y%m%d-%H%M%S}.csv")
    print(f"monitor gravando em {arq} (Ctrl+C para parar). Uma linha de resumo a cada 15 s.")
    m = Monitor(arq, avisar=True)
    try:
        m.rodar()
    except KeyboardInterrupt:
        print(f"\nparado. {len(m.linhas)} amostras em {arq}")


# ====================================================================== perfis do servidor
def janela(am, desde, ate):
    return [a for a in am if desde <= a.t < ate]


def resumo_am(sel, dur):
    st = {}
    for a in sel:
        st[a.status] = st.get(a.status, 0) + 1
    ok = [a.ms for a in sel if a.status == 200]
    todos = [a.ms for a in sel if a.status]
    return {"n": len(sel), "status": {str(k): v for k, v in sorted(st.items())},
            "aceitas_rps": round(st.get(200, 0) / dur, 2), "obtida_rps": round(len(sel) / dur, 1),
            "p50_ms": round(p_ms(ok, 50), 1) if ok else None, "p95_ms": round(p_ms(ok, 95), 1) if ok else None,
            "p99_ms": round(p_ms(ok, 99), 1) if ok else None,
            "p95_todas_ms": round(p_ms(todos, 95), 1) if todos else None,
            "erros_5xx": sum(v for k, v in st.items() if k == 0 or k >= 500),
            "degradado": sum(1 for a in sel if a.modo == "degradado")}


def com_acoes(gw, alvos, dur, h, acoes, direto=None):
    """Roda a carga e, em paralelo, as acoes [(segundo, rotulo, funcao)]. Devolve amostras e instantes reais."""
    feitos = {}
    t_ref = time.perf_counter() + 0.3          # o mesmo atraso inicial da carga (gw_cli.carga)

    def executor():
        for seg, rot, fn in acoes:
            espera = t_ref + seg - time.perf_counter()
            if espera > 0:
                time.sleep(espera)
            feitos[rot] = round(time.perf_counter() - t_ref, 3)
            fn()
            feitos[rot + "_fim"] = round(time.perf_counter() - t_ref, 3)

    th = threading.Thread(target=executor, daemon=True)
    th.start()
    am = carga(gw, alvos, dur, h, caminho=CAMINHO, trabalhadores=16, direto=direto)
    th.join(timeout=30)
    return am, feitos


def perfil_p0(gw, mon, log):
    res = []
    for rep in range(1, REPS + 1):
        t0 = time.time()
        am, _ = com_acoes(gw, [("a", 50)], D_BASE, None, [], direto=("127.0.0.1", 9101))
        r = resumo_am(janela(am, AQUEC, D_BASE), D_BASE - AQUEC)
        r["cpu"] = mon.media(t0 + AQUEC, t0 + D_BASE)
        r["repeticao"] = rep
        res.append(r)
        log(f"   P0 r{rep}: 50 req/s direto na API -> p50/p95/p99 {r['p50_ms']}/{r['p95_ms']}/{r['p99_ms']} ms "
            f"status {r['status']}")
        time.sleep(3)
    return res


def perfil_p2(gw, mon, log):
    nome = "exp-p2-" + os.urandom(3).hex()
    h = {"X-Api-Key": criar_cliente(nome, "padrao")["chave"]}
    res = {"com_cota_global": [], "sem_cota_global": []}
    try:
        time.sleep(2.5)
        for rep in range(1, REPS + 1):
            am, _ = com_acoes(gw, [("a", 10), ("b", 10)], D_BASE, h, [])
            r = resumo_am(janela(am, AQUEC, D_BASE), D_BASE - AQUEC)
            r["por_replica"] = {x: resumo_am([a for a in janela(am, AQUEC, D_BASE) if a.replica == x],
                                             D_BASE - AQUEC)["aceitas_rps"]
                                for x in ("a", "b")}
            r["repeticao"] = rep
            res["com_cota_global"].append(r)
            log(f"   P2 r{rep} com controlador: {r['aceitas_rps']} aceitas/s (a={r['por_replica']['a']}, "
                f"b={r['por_replica']['b']}) status {r['status']}")
            time.sleep(25)                       # balde volta a encher entre repeticoes
        politica("local_cheio")
        sudo("systemctl", "stop", "console-gw-ctl")
        try:
            time.sleep(1.5)
            for rep in range(1, REPS + 1):
                am, _ = com_acoes(gw, [("a", 10), ("b", 10)], D_BASE, h, [])
                r = resumo_am(janela(am, AQUEC, D_BASE), D_BASE - AQUEC)
                r["repeticao"] = rep
                res["sem_cota_global"].append(r)
                log(f"   P2 r{rep} sem cota global (local_cheio, controlador parado): {r['aceitas_rps']} aceitas/s")
                time.sleep(5)
        finally:
            sudo("systemctl", "start", "console-gw-ctl")
            time.sleep(1.5)
            politica("local_dividido")
    finally:
        revogar_cliente(nome)
    return res


def _analisar_falha(am, ini, fim, rotulo_ini):
    """Troca para degradado, volta ao normal, 5xx e aceitas no periodo de falha."""
    depois = [a for a in am if a.t >= ini and a.status]
    prim_deg = next((a.t for a in depois if a.modo == "degradado"), None)
    deg_apos = [a.t for a in am if a.t >= fim and a.modo == "degradado"]
    ultimo_deg = max(deg_apos) if deg_apos else None
    falha = janela(am, ini + 1, fim)
    r = {
        "acao_inicio_s": round(ini, 2), "acao_fim_s": round(fim, 2),
        "troca_s": round(prim_deg - ini, 3) if prim_deg is not None else None,
        "volta_s": round(max(0.0, ultimo_deg - fim), 3) if ultimo_deg is not None else 0.0,
        "erros_5xx_total": sum(1 for a in am if a.status == 0 or a.status >= 500),
        "na_falha": resumo_am(falha, max(1e-9, fim - ini - 1)),
        "total": resumo_am(am, D_P4),
        "rotulo": rotulo_ini,
        # padrao: 10 req/s e rajada 20 no total; no degradado cada replica tem metade da taxa e da rajada,
        # entao o maximo aceitavel na janela e 10 req/s + a rajada (20) diluida na duracao da janela
        "limite_rps": round(10 + 20 / max(1e-9, fim - ini - 1), 2),
    }
    return r


def perfil_p4(gw, mon, log):
    nome = "exp-p4-" + os.urandom(3).hex()
    h = {"X-Api-Key": criar_cliente(nome, "padrao")["chave"]}
    res = {"parado": [], "travado": []}
    try:
        time.sleep(2.5)
        for rep in range(1, REPS + 1):
            am, f = com_acoes(gw, [("a", 25), ("b", 25)], D_P4, h, [
                (F_INI, "stop", lambda: sudo("systemctl", "stop", "console-gw-ctl")),
                (F_FIM, "start", lambda: sudo("systemctl", "start", "console-gw-ctl"))])
            r = _analisar_falha(am, f["stop"], f["start_fim"], "stop")
            r["repeticao"] = rep
            res["parado"].append(r)
            log(f"   P4 r{rep} parado: troca {r['troca_s']} s, volta {r['volta_s']} s, 5xx {r['erros_5xx_total']}, "
                f"aceitas na falha {r['na_falha']['aceitas_rps']}/s")
            time.sleep(15)
        for rep in range(1, REPS + 1):
            pid = {"v": ""}

            def travar():
                pid["v"] = ctl_pid()
                sudo("kill", "-STOP", pid["v"])

            def destravar():
                sudo("kill", "-CONT", pid["v"])

            try:
                am, f = com_acoes(gw, [("a", 25), ("b", 25)], D_P4, h, [(F_INI, "stop", travar),
                                                                           (F_FIM, "start", destravar)])
            finally:
                if pid["v"]:
                    sudo("kill", "-CONT", pid["v"])
            r = _analisar_falha(am, f["stop"], f["start_fim"], "kill -STOP")
            r["repeticao"] = rep
            res["travado"].append(r)
            log(f"   P4 r{rep} travado: p95 (todas) na falha {r['na_falha']['p95_todas_ms']} ms, "
                f"5xx {r['erros_5xx_total']}, volta {r['volta_s']} s")
            time.sleep(15)
    finally:
        revogar_cliente(nome)
    return res


def cmd_servidor(a):
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    os.makedirs(PASTA_EXP, exist_ok=True)
    carimbo = datetime.now().strftime("%Y%m%d-%H%M%S")
    arq = os.path.join(PASTA_EXP, f"servidor-{carimbo}.json")
    gw = Gateway("192.168.100.10")
    mon = Monitor(os.path.join(PASTA_EXP, f"monitor-servidor-{carimbo}.csv")).iniciar()
    perfis = a.perfis.split(",")
    out = {"inicio": agora_txt(), "host": os.uname().nodename, "repeticoes": REPS, "caminho": CAMINHO}
    print(f"perfis {perfis}, {REPS} repeticoes cada (P0 ~3 min, P2 ~8 min, P4 ~9 min). Resultado: {arq}")
    try:
        for p in perfis:
            print(f"{datetime.now():%H:%M:%S} {p} ...", flush=True)
            out[p] = {"P0": perfil_p0, "P2": perfil_p2, "P4": perfil_p4}[p](gw, mon, print)
            with open(arq, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
    finally:
        mon.parar()
    out["fim"] = agora_txt()
    with open(arq, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"\npronto: {arq}\nNa aba Gateway, clique em 'Reaplicar configuracao' (clientes temporarios usaram a ferramenta).")


# ====================================================================== relatorio
def ler_logs():
    """Le o log JSON das 2 replicas (atual, .1 e .2.gz) com sudo (arquivos root:adm 0640)."""
    regs = []
    for base in LOGS:
        for arq in (base + ".2.gz", base + ".1", base):
            r = subprocess.run(["sudo", "-n", "cat", arq], capture_output=True, timeout=120)
            if r.returncode != 0:
                continue
            dados = gzip.decompress(r.stdout) if arq.endswith(".gz") else r.stdout
            for l in io.TextIOWrapper(io.BytesIO(dados), encoding="utf-8", errors="replace"):
                try:
                    regs.append(json.loads(l))
                except ValueError:
                    pass
    return regs


def _epoch(iso):
    return datetime.fromisoformat(iso).timestamp()


def segmentos(regs, cliente, folga=3.0):
    """Agrupa as requisicoes do cliente em blocos separados por >= folga s sem trafego (as pausas do gerador)."""
    sel = sorted(((_epoch(r["t"]), r) for r in regs if r.get("cli") == cliente and str(r.get("uri", "")).startswith("/v1/")),
                 key=lambda x: x[0])
    blocos, atual, ult = [], [], None
    for t, r in sel:
        if ult is not None and t - ult >= folga:
            blocos.append(atual)
            atual = []
        atual.append((t, r))
        ult = t
    if atual:
        blocos.append(atual)
    return blocos


def custo_bloco(bloco):
    custo, ctl = [], []
    for _, r in bloco:
        try:
            urt = sum(float(x) for x in str(r.get("urt", "")).replace(":", ",").split(",") if x.strip() not in ("", "-"))
            rt = float(r["rt"])
        except (ValueError, KeyError):
            continue
        if r.get("st") == 200:
            custo.append(max(0.0, rt - urt) * 1000)
        if r.get("ctl") not in ("", None, "-"):
            try:
                ctl.append(float(r["ctl"]) * 1000)
            except ValueError:
                pass
    return {"n": len(bloco), "inicio": bloco[0][0], "fim": bloco[-1][0],
            "custo_p50_ms": round(p_ms(custo, 50), 2) if custo else None,
            "custo_p95_ms": round(p_ms(custo, 95), 2) if custo else None,
            "ctl_p95_ms": round(p_ms(ctl, 95), 2) if ctl else None}


def parear(passos, blocos):
    """Liga cada passo do Ubuntu ao bloco do log com contagem compativel (+-20%).
    Prefere o bloco mais proximo no tempo (as VMs tem o relogio sincronizado pelo VirtualBox; tolerancia 120 s),
    para nao confundir rodadas repetidas com as mesmas taxas; sem nenhum perto, segue a ordem."""
    usados, par, i = set(), [], 0
    for p in passos:
        alvo = p["enviadas"]
        cand = [k for k, b in enumerate(blocos) if k not in usados and 0.8 * alvo <= len(b) <= 1.2 * alvo]
        escolhido = None
        try:
            t = _epoch(p["inicio"]) + 1.0
            perto = [k for k in cand if abs(blocos[k][0][0] - t) <= 120]
            if perto:
                escolhido = min(perto, key=lambda k: abs(blocos[k][0][0] - t))
        except (KeyError, ValueError, TypeError):
            pass
        if escolhido is None:
            seguintes = [k for k in cand if k >= i]
            escolhido = seguintes[0] if seguintes else None
        if escolhido is None:
            par.append((p, None))
            continue
        usados.add(escolhido)
        i = escolhido + 1
        par.append((p, custo_bloco(blocos[escolhido])))
    return par


def ler_monitor():
    linhas = []
    for arq in sorted(glob.glob(os.path.join(PASTA_EXP, "monitor-*.csv"))):
        with open(arq, encoding="utf-8") as f:
            next(f, None)
            for l in f:
                try:
                    v = [float(x) if x else None for x in l.strip().split(",")]
                except ValueError:
                    continue
                if len(v) == 3 + len(Monitor.NOMES):
                    linhas.append(v)
    return linhas


def ok_txt(c):
    return "**atende**" if c else "**nao atende**"


def cmd_relatorio(a):
    os.makedirs(PASTA_EXP, exist_ok=True)
    resumos = []
    for arq in sorted(glob.glob(os.path.join(PASTA_EXP, "*", "resumo.json"))):
        with open(arq, encoding="utf-8") as f:
            d = json.load(f)
        d["_arquivo"] = os.path.relpath(arq, REPO)
        resumos.append(d)
    serv_arqs = sorted(glob.glob(os.path.join(PASTA_EXP, "servidor-*.json")))
    serv = {}
    for arq in serv_arqs:                       # o mais recente de cada perfil vence
        with open(arq, encoding="utf-8") as f:
            d = json.load(f)
        for k in ("P0", "P2", "P4"):
            if k in d:
                serv[k] = d[k]
                serv[k + "_arquivo"] = os.path.relpath(arq, REPO)
    if not resumos and not serv:
        sys.exit(f"nada em {PASTA_EXP}: copie as pastas do Ubuntu e/ou rode 'servidor'")
    print("lendo o log das replicas (sudo) ...")
    regs = ler_logs() if resumos else []
    blocos = segmentos(regs, a.cliente) if resumos else []
    mon = ler_monitor()
    L, veredito = [], {}
    w = L.append
    w("# T-GW-EXP - experimento de carga controlada do Gateway de APIs")
    w("")
    w(f"Gerado em {agora_txt()} no {os.uname().nodename}. Commit base: `{_git('rev-parse', '--short', 'HEAD')}`.")
    w("")
    w("Ambiente: Debian 2 vCPU / 4 GB (gateway, controlador, API), gerador no Ubuntu (P1, P3) e no Debian (P0, P2, P4); "
      "TLS com keep-alive; alvo `GET /v1/eco?atraso_ms=10`; instancias do laboratorio desligadas. "
      f"Cada perfil {REPS} vezes; a tabela usa a **mediana**. Latencias no cliente contam a partir do instante agendado "
      "(modelo aberto). Custo do gateway = `$request_time - $upstream_response_time` do log das replicas (inclui TLS, "
      "consulta ao controlador e repasse; resolucao de 1 ms do nginx).")
    w("")

    # ---------------- H1
    p1 = [d for d in resumos if d["perfil"] == "P1"]
    if p1:
        passos = [p for d in p1 for p in d["passos"]]
        par = parear(sorted(passos, key=lambda p: p["inicio"]), blocos)
        w("## H1 - custo do gateway (P1 degraus, Ubuntu)")
        w("")
        w(f"Meta: ate 200 req/s, custo p95 <= {METAS['H1_custo_p95_ms']} ms.")
        w("")
        w("| req/s pedida | obtida | p50 / p95 / p99 cliente (ms) | custo gateway p50 / p95 (ms) | controlador p95 (ms) | erro % | CPU nginx a+b / ctl / API (% de 1 nucleo) |")
        w("|---|---|---|---|---|---|---|")
        ok_h1 = True
        for taxa in sorted({p["pedida_rps"] for p in passos}):
            g = [(p, c) for p, c in par if p["pedida_rps"] == taxa]
            cpu = [media_monitor([l for l in mon if c and c["inicio"] <= l[0] <= c["fim"]]) for _, c in g]
            cpu = [x for x in cpu if x]
            c95 = mediana([c["custo_p95_ms"] for _, c in g if c])
            ok_h1 &= c95 is not None and c95 <= METAS["H1_custo_p95_ms"]
            w(f"| {taxa} | {mediana([p['obtida_rps'] for p, _ in g])} | {mediana([p['p50_ms'] for p, _ in g])} / "
              f"{mediana([p['p95_ms'] for p, _ in g])} / {mediana([p['p99_ms'] for p, _ in g])} | "
              f"{mediana([c['custo_p50_ms'] for _, c in g if c])} / {c95} | {mediana([c['ctl_p95_ms'] for _, c in g if c])} | "
              f"{mediana([p['erro_pct'] for p, _ in g])} | "
              + (f"{mediana([x['nginx_a'] + x['nginx_b'] for x in cpu])} / {mediana([x['controlador'] for x in cpu])} / "
                 f"{mediana([x['api_9101'] + x['api_9102'] for x in cpu])}" if cpu else "sem monitor") + " |")
        sem = sum(1 for _, c in par if c is None)
        w("")
        if sem:
            w(f"Aviso: {sem} passo(s) sem bloco correspondente no log (cliente `{a.cliente}`?).")
        if serv.get("P0"):
            w(f"Referencia P0 (50 req/s direto na API, sem gateway): p50/p95/p99 "
              f"{mediana([r['p50_ms'] for r in serv['P0']])} / {mediana([r['p95_ms'] for r in serv['P0']])} / "
              f"{mediana([r['p99_ms'] for r in serv['P0']])} ms.")
        w("")
        w(f"**Veredito H1:** {ok_txt(ok_h1)}. Arquivos: " + ", ".join(f"`{d['_arquivo']}`" for d in p1))
        w("")
        veredito["H1"] = ok_h1

    # ---------------- H2
    if serv.get("P2"):
        com = serv["P2"]["com_cota_global"]
        sem = serv["P2"]["sem_cota_global"]
        mc, ms_ = mediana([r["aceitas_rps"] for r in com]), mediana([r["aceitas_rps"] for r in sem])
        alvo, tol = METAS["H2_alvo"], METAS["H2_tol"]
        ok_h2 = mc is not None and abs(mc - alvo) <= alvo * tol and ms_ is not None and ms_ >= METAS["H2_sem_cota_min"]
        w("## H2 - limite compartilhado (P2, Debian)")
        w("")
        w("Cliente `padrao` (10 req/s, rajada 20) mandando 10 req/s na replica a **e** 10 req/s na b (2x o limite). "
          "Janela de 5 a 60 s (descarta a rajada inicial).")
        w("")
        w("| situacao | aceitas/s por repeticao | mediana | meta |")
        w("|---|---|---|---|")
        w(f"| com controlador (cota global) | {', '.join(str(r['aceitas_rps']) for r in com)} | {mc} | 10 +- 5% |")
        w(f"| sem cota global (controlador parado + `local_cheio`) | {', '.join(str(r['aceitas_rps']) for r in sem)} | {ms_} | ~20 |")
        w("")
        w("Divisao entre replicas com controlador: " + "; ".join(f"a={r['por_replica']['a']} b={r['por_replica']['b']}" for r in com)
          + f". Excedente recebe 429; 5xx: {sum(r['erros_5xx'] for r in com + sem)}.")
        w("")
        w(f"**Veredito H2:** {ok_txt(ok_h2)}. Arquivo: `{serv['P2_arquivo']}`")
        w("")
        veredito["H2"] = ok_h2

    # ---------------- H3
    p3 = [d for d in resumos if d["perfil"] == "P3"]
    if p3:
        passos = []
        for i, d in enumerate(p3):
            for p in d["passos"]:
                p["_rep"] = (i, p.get("repeticao"))
                passos.append(p)
        par = parear(sorted(passos, key=lambda p: p["inicio"]), blocos)
        todas_reps = sorted({p["_rep"] for p in passos})
        w("## H3 - capacidade (P3 rampa, Ubuntu)")
        w("")
        w(f"Sustentavel = p95 no cliente <= {METAS['H3_p95_ms']:.0f} ms, erro < {METAS['H3_erro_pct']}% e vazao obtida >= 90% "
          f"da pedida. Meta: >= {METAS['H3_min_rps']} req/s somando as replicas.")
        w("")
        w(f"Regra: uma taxa e sustentavel quando a **maioria das {len(todas_reps)} repeticoes** a sustentou; uma repeticao "
          "cuja rampa parou antes daquela taxa conta como **nao sustentou**. A taxa maxima e a maior taxa sustentavel "
          "com todas as menores tambem sustentaveis.")
        w("")
        w("| req/s pedida | repeticoes que sustentaram | obtida | p95 cliente (ms) | erro % | sustentavel | CPU total % | nginx a+b | controlador | API 9101+9102 |")
        w("|---|---|---|---|---|---|---|---|---|---|")
        max_sust, ultimo_cpu, contiguo = 0, None, True
        for taxa in sorted({p["pedida_rps"] for p in passos}):
            g = [(p, c) for p, c in par if p["pedida_rps"] == taxa]
            cpu = [media_monitor([l for l in mon if c and c["inicio"] <= l[0] <= c["fim"]]) for _, c in g]
            cpu = [x for x in cpu if x]
            p95 = mediana([p["p95_ms"] for p, _ in g])
            err = mediana([p["erro_pct"] for p, _ in g])
            obt = mediana([p["obtida_rps"] for p, _ in g])
            votos = sum(1 for p, _ in g if p.get("sustentavel"))          # reps sem este passo = nao sustentou
            sust = votos * 2 > len(todas_reps)
            if sust and contiguo:
                max_sust = max(max_sust, taxa)
            else:
                contiguo = False
            if cpu:
                ultimo_cpu = (taxa, {k: mediana([x[k] for x in cpu]) for k in ["cpu_total_pct"] + Monitor.NOMES})
            cm = ultimo_cpu[1] if cpu else {}
            w(f"| {taxa} | {votos} de {len(todas_reps)} | {obt} | {p95} | {err} | {'sim' if sust else 'nao'} | "
              + (f"{cm['cpu_total_pct']} | {round(cm['nginx_a'] + cm['nginx_b'], 1)} | {cm['controlador']} | "
                 f"{round(cm['api_9101'] + cm['api_9102'], 1)}" if cpu else "- | - | - | -") + " |")
        ok_h3 = max_sust >= METAS["H3_min_rps"]
        w("")
        teto = max(p["pedida_rps"] for p in passos)
        w(f"Taxa maxima sustentavel: **{max_sust} req/s**" + (" (o teto da rampa; a capacidade real e maior ou igual)"
                                                              if max_sust == teto else "") + ".")
        if ultimo_cpu:
            t, cm = ultimo_cpu
            comps = {"nginx (a+b)": cm["nginx_a"] + cm["nginx_b"], "controlador": cm["controlador"],
                     "API (9101+9102)": cm["api_9101"] + cm["api_9102"]}
            gargalo = max(comps, key=comps.get)
            w(f"No ultimo passo medido ({t} req/s) a CPU total do Debian foi {cm['cpu_total_pct']}% e o componente "
              f"mais carregado foi **{gargalo}** ({comps[gargalo]:.0f}% de um nucleo). O controlador e a API sao Python com "
              "GIL: perto de 100% de um nucleo significa saturado, mesmo com a CPU total abaixo de 100%.")
        w("")
        if p1:
            comuns = []
            for taxa in sorted({p["pedida_rps"] for p in passos}):
                a1 = [p["p95_ms"] for d in p1 for p in d["passos"] if p["pedida_rps"] == taxa]
                a3 = [p["p95_ms"] for p in passos if p["pedida_rps"] == taxa]
                if a1 and a3:
                    comuns.append(f"{taxa} req/s: P1 {mediana(a1)} ms x P3 {mediana(a3)} ms")
            if comuns:
                w("Mesma taxa em rodadas diferentes (p95 no cliente, mediana): " + "; ".join(comuns) +
                  ". Diferenca grande na mesma taxa indica variacao do ambiente entre as rodadas, nao do gateway.")
        if serv.get("P0"):
            p0 = [r["p95_ms"] for r in serv["P0"] if r.get("p95_ms") is not None]
            if p0:
                w(f"Ruido do ambiente: no P0 (50 req/s direto na API, **sem gateway**, no proprio Debian) o p95 variou de "
                  f"{min(p0)} a {max(p0)} ms entre as repeticoes. Picos dessa ordem vem da VM (o processador do Windows "
                  "e dividido entre as VMs), nao do gateway; por isso o veredito usa a maioria das repeticoes.")
        w("")
        w(f"**Veredito H3:** {ok_txt(ok_h3)}. Arquivos: " + ", ".join(f"`{d['_arquivo']}`" for d in p3))
        w("")
        veredito["H3"] = ok_h3

    # ---------------- H4
    if serv.get("P4"):
        par_, trv = serv["P4"]["parado"], serv["P4"]["travado"]
        for r in par_:
            r.setdefault("limite_rps", round(10 + 20 / max(1e-9, r["acao_fim_s"] - r["acao_inicio_s"] - 1), 2))
        troca = mediana([r["troca_s"] for r in par_])
        volta_p = mediana([r["volta_s"] for r in par_])
        volta_t = mediana([r["volta_s"] for r in trv])
        e5 = sum(r["erros_5xx_total"] for r in par_ + trv)
        acc = mediana([r["na_falha"]["aceitas_rps"] for r in par_])
        p95t = mediana([r["na_falha"]["p95_todas_ms"] for r in trv])
        lim_ok = all(r["na_falha"]["aceitas_rps"] <= r["limite_rps"] for r in par_)
        ok_a = e5 == 0 and troca is not None and troca < METAS["H4_troca_s"] and lim_ok
        ok_b = p95t is not None and p95t <= METAS["H4_travado_p95_ms"] and sum(r["erros_5xx_total"] for r in trv) == 0
        ok_c = max(volta_p or 0, volta_t or 0) <= METAS["H4_volta_s"]
        w("## H4 - falha do controlador (P4, Debian)")
        w("")
        w("Cliente `padrao` (limite global 10 req/s) a 50 req/s (25 em cada replica), 80 s; falha dos 20 aos 50 s. "
          "Politica `local_dividido` (5 req/s por replica no degradado).")
        w("")
        w("| criterio | por repeticao | mediana | meta | resultado |")
        w("|---|---|---|---|---|")
        w(f"| (a) parado: troca para degradado (s) | {', '.join(str(r['troca_s']) for r in par_)} | {troca} | < 1 s | {'ok' if troca is not None and troca < 1 else 'falha'} |")
        w(f"| (a) parado: aceitas/s durante a falha | {', '.join(str(r['na_falha']['aceitas_rps']) for r in par_)} | {acc} | <= 10 + rajada/janela ({par_[0]['limite_rps']}) | {'ok' if lim_ok else 'falha'} |")
        w(f"| (a)+(b) respostas 5xx | {', '.join(str(r['erros_5xx_total']) for r in par_ + trv)} | {e5} no total | 0 | {'ok' if e5 == 0 else 'falha'} |")
        w(f"| (b) travado: p95 de todas as respostas na falha (ms) | {', '.join(str(r['na_falha']['p95_todas_ms']) for r in trv)} | {p95t} | <= 250 ms | {'ok' if ok_b else 'falha'} |")
        w(f"| (c) volta ao normal depois do start / -CONT (s) | {', '.join(str(r['volta_s']) for r in par_ + trv)} | {max(volta_p or 0, volta_t or 0)} | <= 2 s | {'ok' if ok_c else 'falha'} |")
        w("")
        ok_h4 = ok_a and ok_b and ok_c
        w(f"**Veredito H4:** {ok_txt(ok_h4)} (a={'ok' if ok_a else 'falha'}, b={'ok' if ok_b else 'falha'}, "
          f"c={'ok' if ok_c else 'falha'}). Arquivo: `{serv['P4_arquivo']}`")
        w("")
        veredito["H4"] = ok_h4

    w("## Resumo")
    w("")
    for h in ("H1", "H2", "H3", "H4"):
        w(f"- {h}: " + (ok_txt(veredito[h]) if h in veredito else "nao medido nesta rodada"))
    w("")
    w("Limitacoes: as VMs dividem o processador do Windows (por isso 3 repeticoes e mediana); P0/P2/P4 tem o gerador no "
      "mesmo Debian (taxas baixas); o custo no servidor tem resolucao de 1 ms.")
    arq = os.path.join(REPO, "evidencias", f"T-GW-EXP-{datetime.now():%Y%m%d-%H%M}.md")
    with open(arq, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L[-7:-2]))
    print(f"\nRelatorio: {arq}")


def _git(*args):
    try:
        return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, timeout=10).stdout.strip() or "?"
    except OSError:
        return "?"


def main():
    ap = argparse.ArgumentParser(description="experimento de carga do Gateway de APIs (lado do Debian)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("monitor")
    s = sub.add_parser("servidor")
    s.add_argument("--perfis", default="P0,P2,P4")
    r = sub.add_parser("relatorio")
    r.add_argument("--cliente", default="exp-ubuntu", help="nome do cliente usado no Ubuntu (P1/P3)")
    a = ap.parse_args()
    {"monitor": cmd_monitor, "servidor": cmd_servidor, "relatorio": cmd_relatorio}[a.cmd](a)


if __name__ == "__main__":
    main()
