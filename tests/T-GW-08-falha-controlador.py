#!/usr/bin/env python3
"""T-GW-08 - Gateway de APIs: comportamento na falha do controlador.

Prova:
  F1 controlador PARADO (politica local_dividido): sem 5xx, modo degradado, chave conferida pelo
     mapa local (falsa continua 401), limite local = taxa/2 por replica (total <= limite global).
  F2 a troca para o degradado e imediata (a 1a requisicao depois da parada ja e atendida).
  F3 revogar uma chave com o controlador parado tambem vale (mapa local atualizado).
  F4 controlador TRAVADO (kill -STOP): sem 5xx; cada requisicao espera no maximo ~150 ms (p95 <= 250 ms).
  F5 controlador de volta: modo normal em <= 2 s.
  F6 politica 'fechado': controlador parado -> 503 controlador_indisponivel.

Uso (Debian): cd /opt/console-n2 && sudo -v && python3 tests/T-GW-08-falha-controlador.py
"""
import os
import secrets
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import (REPLICAS, Evidencia, Gateway, carga, criar_cliente, ctl_pid, politica, resumo,  # noqa: E402
                    revogar_cliente, sudo, sudo_disponivel)


def modo(gw, r, h):
    x = gw.get(r, "/v1/eco", h)
    return x.status, x.h("x-gw-modo")


def esperar_normal(gw, h, limite=5.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limite:
        if all(modo(gw, r, h) == (200, "normal") for r in REPLICAS):
            return time.monotonic() - t0
        time.sleep(0.1)
    return None


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    gw = Gateway("192.168.100.10")
    ev = Evidencia("T-GW-08", "comportamento na falha do controlador", "politica padrao local_dividido")
    suf = secrets.token_hex(3)
    n_pad, n_alto, n_rev = f"t08p-{suf}", f"t08a-{suf}", f"t08r-{suf}"
    hp = {"X-Api-Key": criar_cliente(n_pad, "padrao")["chave"]}
    ha = {"X-Api-Key": criar_cliente(n_alto, "alto")["chave"]}
    hr = {"X-Api-Key": criar_cliente(n_rev, "padrao")["chave"]}
    try:
        time.sleep(2.5)
        ev.check("F0", all(modo(gw, r, ha) == (200, "normal") for r in REPLICAS), "antes: modo normal nas 2 replicas")

        # F1/F2 - parado
        sudo("systemctl", "stop", "console-gw-ctl")
        t0 = time.monotonic()
        primeira = modo(gw, "a", ha)
        t_troca = time.monotonic() - t0
        ev.check("F2", primeira == (200, "degradado") and t_troca < 1.0,
                 "a 1a requisicao depois da parada ja e atendida no modo degradado", f"{primeira} em {t_troca * 1000:.0f} ms")
        falsa = gw.get("b", "/v1/eco", {"X-Api-Key": "gw_00000000_" + secrets.token_hex(16)})
        sem = gw.get("a", "/v1/eco")
        ev.check("F1a", falsa.status == 401 and sem.status == 401 and falsa.h("x-gw-modo") == "degradado",
                 "degradado: chave falsa e requisicao sem chave continuam 401", f"falsa={falsa.status} sem={sem.status}")
        time.sleep(2)
        am = carga(gw, [("a", 10), ("b", 10)], 15, hp)
        tot = resumo(am, 3, 15)
        ra = resumo([x for x in am if x.replica == "a"], 3, 15)
        rb = resumo([x for x in am if x.replica == "b"], 3, 15)
        ev.check("F1b", tot["erros_5xx"] == 0 and tot["modos"] == ["degradado"],
                 "degradado sob carga (10+10 req/s): nenhuma resposta 5xx", f"status={tot['status']}")
        ev.check("F1c", 4.0 <= ra["aceitas_por_s"] <= 6.0 and 4.0 <= rb["aceitas_por_s"] <= 6.0
                 and tot["aceitas_por_s"] <= 11.0,
                 "degradado: ~5 req/s por replica (taxa/2), total dentro do limite global de 10",
                 f"a={ra['aceitas_por_s']} b={rb['aceitas_por_s']} total={tot['aceitas_por_s']} req/s")

        # F3 - revogar com o controlador parado
        antes = gw.get("a", "/v1/eco", hr).status
        revogar_cliente(n_rev)
        depois = {r: gw.get(r, "/v1/eco", hr).status for r in REPLICAS}
        ev.check("F3", antes == 200 and set(depois.values()) == {401},
                 "chave revogada com o controlador parado: 401 tambem no modo degradado", f"antes={antes} depois={depois}")

        # F5 (1a parte) - volta
        sudo("systemctl", "start", "console-gw-ctl")
        t_volta = esperar_normal(gw, ha)
        ev.check("F5a", t_volta is not None and t_volta <= 2.0, "controlador religado: modo normal em <= 2 s",
                 f"{t_volta:.2f} s" if t_volta is not None else "nao voltou em 5 s")

        # F4 - travado
        pid = ctl_pid()
        sudo("kill", "-STOP", pid)
        try:
            am = carga(gw, [("a", 10), ("b", 10)], 10, ha)
        finally:
            sudo("kill", "-CONT", pid)
        tot = resumo(am, 0, 10)
        ev.check("F4", tot["erros_5xx"] == 0 and tot["modos"] == ["degradado"] and tot["p95"] <= 250,
                 "controlador travado: sem 5xx, degradado, p95 <= 250 ms (espera maxima de 150 ms)",
                 f"p50={tot['p50']} p95={tot['p95']} p99={tot['p99']} ms status={tot['status']}")
        t_volta = esperar_normal(gw, ha)
        ev.check("F5b", t_volta is not None and t_volta <= 2.0, "destravado: modo normal em <= 2 s",
                 f"{t_volta:.2f} s" if t_volta is not None else "nao voltou em 5 s")

        # F6 - politica fechado
        politica("fechado")
        sudo("systemctl", "stop", "console-gw-ctl")
        try:
            x = {r: gw.get(r, "/v1/eco", ha) for r in REPLICAS}
            ev.check("F6", all(v.status == 503 and v.json().get("erro") == "controlador_indisponivel" for v in x.values()),
                     "politica 'fechado': controlador parado -> 503 controlador_indisponivel",
                     "; ".join(f"{r}={v.status}" for r, v in x.items()))
        finally:
            sudo("systemctl", "start", "console-gw-ctl")
            time.sleep(1)
            politica("local_dividido")
        ev.check("F7", esperar_normal(gw, ha) is not None, "no fim: politica local_dividido e modo normal de novo")
    finally:
        sudo("systemctl", "start", "console-gw-ctl")
        for n in (n_pad, n_alto):
            revogar_cliente(n)
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
