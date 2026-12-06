#!/usr/bin/env python3
"""gw_carga.py - gerador de carga do experimento do Gateway de APIs (commit 4).

Roda no Ubuntu cliente, so com a biblioteca padrao do Python (sem internet, sem pip).

- Taxa constante (modelo aberto): cada requisicao tem um instante AGENDADO; a latencia conta a partir
  dele, entao fila no gerador ou no servidor aparece no p95 (nao esconde atraso).
- Varios processos (um por CPU) e varias threads por processo, cada uma com sua conexao TLS keep-alive.
- A carga e dividida meio a meio entre as replicas a (:8443) e b (:8444).
- Grava cada requisicao em CSV (compactado, .csv.gz) e um resumo JSON por execucao (sem a chave).
- Criterios de parada (o passo e abortado e marcado): erro > 5% em 10 s, p95 > 1 s em 10 s,
  vazao obtida < 90% da pedida (medicao invalida: o gerador nao deu conta).

A chave de API e pedida no terminal (nao aparece na tela) ou lida da variavel GW_CHAVE.
Ela nunca e gravada em arquivo, CSV ou resumo.

Perfis (secao 7 do desenho):
  P1  degraus 50 -> 100 -> 200 req/s, 60 s cada                 (H1: custo do gateway)
  P3  rampa 100, 200, 300, ... req/s, 60 s cada, ate parar     (H3: capacidade)
Entre um passo e outro ha 6 s sem trafego: e assim que o relatorio no Debian separa os passos no log
das replicas, sem depender de os relogios das duas maquinas estarem iguais.

Uso (Ubuntu):
  python3 gw_carga.py P1 --repeticoes 3
  python3 gw_carga.py P3 --repeticoes 3
  python3 gw_carga.py livre --taxas 150 --duracao 30        (teste rapido)
Depois copie a pasta de saida para o Debian (o roteiro mostra o scp).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import getpass
import http.client
import json
import math
import multiprocessing as mp
import os
import queue
import socket
import ssl
import sys
import threading
import time
from datetime import datetime

REPLICAS = {"a": 8443, "b": 8444}
CAMINHO = "/v1/eco?atraso_ms=10"
PAUSA_S = 6.0
PERFIS = {
    "P1": {"taxas": [50, 100, 200], "duracao": 60, "rampa": False, "hipotese": "H1"},
    "P3": {"taxas": [100, 200, 300, 400, 500, 600, 700, 800], "duracao": 60, "rampa": True, "hipotese": "H3"},
}
H3_P95_MS, H3_ERRO_PCT = 100.0, 1.0           # "sustentavel" (desenho, H3)
PARADA_ERRO_PCT, PARADA_P95_MS, PARADA_VAZAO = 5.0, 1000.0, 0.90


def pct(valores, p):
    if not valores:
        return None
    v = sorted(valores)
    return round(v[max(0, min(len(v) - 1, math.ceil(p / 100 * len(v)) - 1))], 2)   # posto mais proximo


# ------------------------------------------------------------------ processo filho
def filho(idx, nproc, host, ca, chave, taxa_total, duracao, t0_wall, saida_q, parar_ev, threads):
    """Cada filho atende a fracao 1/nproc da taxa, alternando entre a e b."""
    ctx = ssl.create_default_context(cafile=ca) if ca else ssl.create_default_context()
    taxa = taxa_total / nproc
    n = int(taxa * duracao)
    agenda = queue.Queue()
    # instante agendado (relogio de parede, igual para todos os processos) + replica
    for i in range(n):
        ts = t0_wall + (i + idx / nproc) / taxa
        agenda.put((ts, "a" if (i + idx) % 2 == 0 else "b"))
    for _ in range(threads):
        agenda.put(None)
    lote, trava = [], threading.Lock()

    def enviar_lote(forcar=False):
        nonlocal lote
        with trava:
            if lote and (forcar or len(lote) >= 200):
                saida_q.put(lote)
                lote = []

    def trabalhador():
        conns, usos = {}, {}
        cab = {"X-Api-Key": chave}
        while True:
            item = agenda.get()
            if item is None:
                break
            ts, rep = item
            if parar_ev.is_set():
                continue
            espera = ts - time.time()
            if espera > 0:
                time.sleep(espera)
            reenvio, st, inst, modo = 0, 0, "", ""
            while True:
                c = conns.get(rep)
                try:
                    if c is None:
                        c = conns[rep] = http.client.HTTPSConnection(host, REPLICAS[rep], context=ctx, timeout=5)
                        usos[rep] = 0
                    c.request("GET", CAMINHO, headers=cab)
                    r = c.getresponse()
                    r.read()
                    usos[rep] += 1
                    st, inst, modo = r.status, r.getheader("X-Instancia", ""), r.getheader("X-Gw-Modo", "")
                    break
                except (OSError, http.client.HTTPException):
                    reaproveitada = c is not None and usos.get(rep, 0) > 0
                    if c is not None:
                        c.close()
                    conns[rep] = None
                    if reaproveitada and not reenvio:      # GET idempotente: 1 reenvio em conexao nova (RFC 9110)
                        reenvio = 1
                        continue
                    break
            ms = (time.time() - ts) * 1000
            with trava:
                lote.append((round(ts - t0_wall, 4), rep, st, round(ms, 2), inst, modo, reenvio))
            enviar_lote()
        for c in conns.values():
            if c is not None:
                c.close()

    ths = [threading.Thread(target=trabalhador, daemon=True) for _ in range(threads)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    enviar_lote(forcar=True)
    saida_q.put(("fim", idx))


# ------------------------------------------------------------------ um passo (uma taxa)
def passo(args, chave, taxa, duracao, rotulo, pasta):
    nproc = args.processos
    threads = max(8, min(64, int(taxa * 0.05 / nproc) + 8))      # em voo ~ taxa x latencia
    q, parar = mp.Queue(), mp.Event()
    t0 = time.time() + 1.0
    procs = [mp.Process(target=filho, args=(i, nproc, args.host, args.ca, chave, taxa, duracao, t0, q, parar, threads),
                        daemon=True) for i in range(nproc)]
    for p in procs:
        p.start()
    linhas, fins, motivo_parada = [], 0, ""
    ultimo_check = t0 + 10
    while fins < nproc:
        try:
            m = q.get(timeout=0.5)
        except queue.Empty:
            m = None
        if isinstance(m, tuple) and m and m[0] == "fim":
            fins += 1
        elif m:
            linhas.extend(m)
        agora = time.time()
        if not parar.is_set() and agora >= ultimo_check + 1:      # criterios de parada, janela de 10 s
            ultimo_check = agora
            fim_j = agora - t0 - 1.5
            jan = [x for x in linhas if fim_j - 10 <= x[0] < fim_j]
            if len(jan) >= taxa * 5:
                err = 100 * sum(1 for x in jan if x[2] == 0 or x[2] >= 500) / len(jan)
                p95 = pct([x[3] for x in jan], 95) or 0
                if err > PARADA_ERRO_PCT:
                    motivo_parada = f"erro {err:.1f}% > {PARADA_ERRO_PCT}% em 10 s"
                elif p95 > PARADA_P95_MS:
                    motivo_parada = f"p95 {p95:.0f} ms > {PARADA_P95_MS:.0f} ms em 10 s"
                if motivo_parada:
                    parar.set()
                    print(f"      PARADA: {motivo_parada}")
    for p in procs:
        p.join(timeout=10)
    linhas.sort()
    arq = os.path.join(pasta, f"{rotulo}.csv.gz")
    with gzip.open(arq, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t_agendado_s", "replica", "status", "latencia_ms", "instancia", "modo", "reenvio"])
        w.writerows(linhas)
    return resumir(linhas, taxa, duracao, rotulo, motivo_parada, t0)


def resumir(linhas, taxa, duracao, rotulo, motivo_parada, t0):
    ini, fim = 5.0, duracao          # descarta os 5 s iniciais (aquecimento: conexoes TLS novas)
    jan = [x for x in linhas if ini <= x[0] < fim]
    dur = max(1e-9, fim - ini)
    st = {}
    for x in jan:
        st[str(x[2])] = st.get(str(x[2]), 0) + 1
    ok = [x[3] for x in jan if x[2] == 200]
    err = sum(v for k, v in st.items() if k == "0" or int(k) >= 500)
    obtida = len(jan) / dur
    r = {
        "rotulo": rotulo, "inicio": datetime.fromtimestamp(t0).astimezone().isoformat(timespec="seconds"),
        "pedida_rps": taxa, "duracao_s": duracao, "janela_s": [ini, fim],
        "enviadas": len(linhas), "na_janela": len(jan),
        "obtida_rps": round(obtida, 1), "aceitas_rps": round(len(ok) / dur, 1),
        "status": dict(sorted(st.items())), "erro_pct": round(100 * err / len(jan), 2) if jan else None,
        "p50_ms": pct(ok, 50), "p95_ms": pct(ok, 95), "p99_ms": pct(ok, 99),
        "por_replica": {r_: sum(1 for x in jan if x[1] == r_) for r_ in REPLICAS},
        "por_instancia": {}, "degradado": sum(1 for x in jan if x[5] == "degradado"),
        "reenvios": sum(x[6] for x in jan), "parada": motivo_parada,
    }
    for x in jan:
        if x[4]:
            r["por_instancia"][x[4]] = r["por_instancia"].get(x[4], 0) + 1
    r["valida"] = (not motivo_parada) and obtida >= PARADA_VAZAO * taxa
    if obtida < PARADA_VAZAO * taxa and not motivo_parada:
        r["parada"] = f"vazao obtida {obtida:.0f} < 90% da pedida (medicao invalida)"
    r["sustentavel"] = bool(r["valida"] and r["p95_ms"] is not None and r["p95_ms"] <= H3_P95_MS
                            and (r["erro_pct"] or 0) < H3_ERRO_PCT)
    return r


# ------------------------------------------------------------------ principal
def main():
    ap = argparse.ArgumentParser(description="gerador de carga do Gateway de APIs (taxa constante)")
    ap.add_argument("perfil", choices=["P1", "P3", "livre"])
    ap.add_argument("--host", default="gw.empresa.test")
    ap.add_argument("--ca", default="", help="CA do gateway (padrao: a do sistema, ja instalada no Ubuntu)")
    ap.add_argument("--repeticoes", type=int, default=3)
    ap.add_argument("--duracao", type=int, default=0, help="segundos por passo (padrao do perfil: 60)")
    ap.add_argument("--taxas", default="", help="so no perfil livre, ex.: 100,200")
    ap.add_argument("--processos", type=int, default=max(1, min(4, os.cpu_count() or 1)))
    ap.add_argument("--saida", default=os.path.expanduser("~/gw-exp"))
    a = ap.parse_args()

    if a.perfil == "livre":
        if not a.taxas:
            sys.exit("no perfil livre informe --taxas")
        perfil = {"taxas": [int(x) for x in a.taxas.split(",")], "duracao": a.duracao or 30, "rampa": False,
                  "hipotese": "-"}
    else:
        perfil = dict(PERFIS[a.perfil])
        if a.duracao:
            perfil["duracao"] = a.duracao
    chave = os.environ.get("GW_CHAVE") or getpass.getpass("Chave de API do cliente do experimento (nao aparece): ")
    chave = chave.strip()
    if not chave:
        sys.exit("sem chave")
    # conferencia rapida antes de comecar
    ctx = ssl.create_default_context(cafile=a.ca) if a.ca else ssl.create_default_context()
    for rep, porta in REPLICAS.items():
        try:
            c = http.client.HTTPSConnection(a.host, porta, context=ctx, timeout=5)
            c.request("GET", CAMINHO, headers={"X-Api-Key": chave})
            r = c.getresponse()
            r.read()
            c.close()
        except (OSError, ssl.SSLError) as e:
            sys.exit(f"replica {rep} ({a.host}:{porta}) inacessivel: {e}")
        if r.status != 200:
            sys.exit(f"replica {rep} respondeu {r.status} (a chave esta certa? o plano e 'experimento'?)")

    carimbo = datetime.now().strftime("%Y%m%d-%H%M%S")
    pasta = os.path.join(a.saida, f"{a.perfil}-{carimbo}")
    os.makedirs(pasta, exist_ok=True)
    print(f"{a.perfil}: taxas {perfil['taxas']} req/s, {perfil['duracao']} s cada, {a.repeticoes} repeticao(oes), "
          f"{a.processos} processos -> {pasta}")
    resultado = {"perfil": a.perfil, "hipotese": perfil["hipotese"], "host": a.host, "caminho": CAMINHO,
                 "gerador": {"maquina": socket.gethostname(), "cpus": os.cpu_count(), "processos": a.processos,
                             "python": sys.version.split()[0]},
                 "pausa_entre_passos_s": PAUSA_S, "passos": []}
    for rep in range(1, a.repeticoes + 1):
        for taxa in perfil["taxas"]:
            rotulo = f"r{rep}-{taxa}rps"
            print(f"   repeticao {rep}  {taxa:>4} req/s ...", flush=True)
            r = passo(a, chave, taxa, perfil["duracao"], rotulo, pasta)
            r["repeticao"] = rep
            resultado["passos"].append(r)
            print(f"      obtida {r['obtida_rps']} req/s  aceitas {r['aceitas_rps']}  p50/p95/p99 "
                  f"{r['p50_ms']}/{r['p95_ms']}/{r['p99_ms']} ms  erro {r['erro_pct']}%  status {r['status']}"
                  f"{'  [' + r['parada'] + ']' if r['parada'] else ''}")
            with open(os.path.join(pasta, "resumo.json"), "w", encoding="utf-8") as f:
                json.dump(resultado, f, ensure_ascii=False, indent=1)
            time.sleep(PAUSA_S)
            if perfil["rampa"] and not r["sustentavel"]:
                print(f"      rampa encerrada: {taxa} req/s nao e sustentavel (p95 <= {H3_P95_MS:.0f} ms e erro < 1%)")
                break
    print(f"\nresumo: {os.path.join(pasta, 'resumo.json')}")


if __name__ == "__main__":
    main()
