#!/usr/bin/env python3
"""T-GW-06 - Gateway de APIs: resiliencia sob carga (perfil P5 do experimento).

Prova: com 100 req/s divididas entre as replicas a e b, por 90 s:
  - aos 15 s a instancia console-gw-api@9102 para: nenhuma resposta 5xx, tudo passa a sair da 9101;
  - aos 35 s ela volta: em poucos segundos a 9102 volta a receber trafego;
  - aos 50 s a replica b (console-gw@b) para: a replica a continua 100% sem erro
    (so as requisicoes enviadas para b falham, porque a b nao existe; um cliente real trocaria de replica);
  - aos 70 s a b volta: responde 200 em poucos segundos e o fim da carga fica sem erro.
Cada requisicao vai para o CSV evidencias/exp/T-GW-06-<data>.csv.gz.

Uso (Debian): cd /opt/console-n2 && sudo -v && python3 tests/T-GW-06-resiliencia-carga.py
"""
import csv
import gzip
import os
import secrets
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import REPO, Evidencia, Gateway, carga, criar_cliente, revogar_cliente, sudo, sudo_disponivel  # noqa: E402

DUR, TAXA = 90, 100
API_PARA, API_VOLTA, B_PARA, B_VOLTA = 15, 35, 50, 70


def jan(am, a, b, rep=None):
    return [x for x in am if a <= x.t < b and (rep is None or x.replica == rep)]


def cont(sel):
    st = {}
    for x in sel:
        st[x.status] = st.get(x.status, 0) + 1
    return dict(sorted(st.items()))


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    ev = Evidencia("T-GW-06", "resiliencia sob carga (P5)",
                   f"{TAXA} req/s ({TAXA // 2} em a + {TAXA // 2} em b) por {DUR} s, /v1/eco?atraso_ms=10; "
                   f"API 9102 fora de {API_PARA} a {API_VOLTA} s; replica b fora de {B_PARA} a {B_VOLTA} s")
    gw = Gateway("192.168.100.10")
    nome = "t06-" + secrets.token_hex(3)
    h = {"X-Api-Key": criar_cliente(nome, "experimento")["chave"]}
    feitos = {}
    try:
        time.sleep(2.5)
        t_ref = time.perf_counter() + 0.3

        def acoes():
            for seg, rot, cmd in ((API_PARA, "api_para", ("stop", "console-gw-api@9102")),
                                  (API_VOLTA, "api_volta", ("start", "console-gw-api@9102")),
                                  (B_PARA, "b_para", ("stop", "console-gw@b")),
                                  (B_VOLTA, "b_volta", ("start", "console-gw@b"))):
                espera = t_ref + seg - time.perf_counter()
                if espera > 0:
                    time.sleep(espera)
                sudo("systemctl", *cmd)
                feitos[rot] = round(time.perf_counter() - t_ref, 2)

        th = threading.Thread(target=acoes, daemon=True)
        th.start()
        am = carga(gw, [("a", TAXA // 2), ("b", TAXA // 2)], DUR, h, caminho="/v1/eco?atraso_ms=10", trabalhadores=16)
        th.join(timeout=30)
    finally:
        sudo("systemctl", "start", "console-gw-api@9102")
        sudo("systemctl", "start", "console-gw@b")
        revogar_cliente(nome)

    pasta = os.path.join(REPO, "evidencias", "exp")
    os.makedirs(pasta, exist_ok=True)
    arq = os.path.join(pasta, f"T-GW-06-{datetime.now():%Y%m%d-%H%M%S}.csv.gz")
    with gzip.open(arq, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t_agendado_s", "replica", "status", "latencia_ms", "instancia", "modo", "reenvio"])
        for x in am:
            w.writerow([round(x.t, 4), x.replica, x.status, round(x.ms, 2), x.instancia, x.modo, int(x.reenvio)])
    ev.log(f"   acoes (s desde o inicio): {feitos}")
    ev.log(f"   CSV: {os.path.relpath(arq, REPO)} ({len(am)} requisicoes)")

    # R1 - instancia fora: sem 5xx, so 9101
    a1, b1 = feitos.get("api_para", API_PARA) + 0.5, feitos.get("api_volta", API_VOLTA)
    sel = jan(am, a1, b1)
    inst = {x.instancia for x in sel if x.status == 200}
    e5 = sum(1 for x in sel if x.status == 0 or x.status >= 500)
    ev.check("R1", e5 == 0 and inst == {"9101"} and len(sel) > 0,
             "instancia 9102 fora: nenhuma resposta 5xx, todo o trafego sai da 9101",
             f"janela {a1:.1f}-{b1:.1f} s: status={cont(sel)} instancias={sorted(inst)}")

    # R2 - instancia volta: 9102 recebe de novo
    volta = next((x.t for x in am if x.t >= b1 and x.instancia == "9102"), None)
    atraso = None if volta is None else round(volta - b1, 1)
    ev.check("R2", atraso is not None and atraso <= 15,
             "instancia 9102 de volta: recebe trafego de novo (o nginx a retira por ate 10 s depois das falhas)",
             f"primeira resposta da 9102 {atraso} s depois do start")

    # R3 - replica b fora: a continua sem erro
    a3, b3 = feitos.get("b_para", B_PARA) + 0.5, feitos.get("b_volta", B_VOLTA)
    sa, sb = jan(am, a3, b3, "a"), jan(am, a3, b3, "b")
    ok_a = len(sa) > 0 and all(x.status == 200 for x in sa)
    ev.check("R3", ok_a, "replica b fora: a replica a continua atendendo 100% sem erro",
             f"janela {a3:.1f}-{b3:.1f} s: a status={cont(sa)}; b status={cont(sb)} (0 = conexao recusada, esperado)")

    # R4 - b volta e o fim fica limpo
    b_ok = next((x.t for x in am if x.t >= b3 and x.replica == "b" and x.status == 200), None)
    fim = jan(am, b3 + 5, DUR)
    e_fim = sum(1 for x in fim if x.status != 200)
    ev.check("R4", b_ok is not None and b_ok - b3 <= 3 and e_fim == 0,
             "replica b de volta: responde 200 em ate 3 s e o fim da carga fica sem nenhum erro",
             f"primeiro 200 na b {None if b_ok is None else round(b_ok - b3, 2)} s depois do start; "
             f"de {b3 + 5:.0f} a {DUR} s: status={cont(fim)}")
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
