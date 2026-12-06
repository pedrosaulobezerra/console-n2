#!/usr/bin/env python3
"""T-GW-03 - Gateway de APIs: cota diaria GLOBAL (somando as 2 replicas) e persistente.

Prova: um cliente do plano 'demo' (100 req/dia) faz 100 requisicoes alternando as replicas a e b:
todas aceitas; a 101a, em qualquer replica, recebe 429 motivo 'cota_diaria'; depois de reiniciar
o controlador a cota continua esgotada (contador gravado em disco).

Uso (Debian): cd /opt/console-n2 && sudo -v && python3 tests/T-GW-03-cota-diaria.py
"""
import os
import secrets
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import Evidencia, Gateway, criar_cliente, estado_ctl, revogar_cliente, sudo, sudo_disponivel  # noqa: E402


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    gw = Gateway("192.168.100.10")
    ev = Evidencia("T-GW-03", "cota diaria global entre replicas", "Plano demo: 10 req/s, rajada 10, 100 req/dia")
    nome = "t03-" + secrets.token_hex(3)
    cli = criar_cliente(nome, "demo")
    h = {"X-Api-Key": cli["chave"]}
    ev.log(f"   cliente de teste: {nome} (plano demo)")
    try:
        st = {"a": [], "b": []}
        for i in range(100):
            r = "a" if i % 2 == 0 else "b"
            st[r].append(gw.get(r, "/v1/eco", h).status)
            time.sleep(0.13)              # ~7,5 req/s: abaixo da taxa, so a cota diaria conta
        ev.check("D1", all(s == 200 for s in st["a"] + st["b"]),
                 "100 requisicoes (50 na replica a + 50 na b) aceitas",
                 f"a: {st['a'].count(200)}x200  b: {st['b'].count(200)}x200")
        for r in ("a", "b"):
            x = gw.get(r, "/v1/eco", h)
            ev.check(f"D2{r}", x.status == 429 and x.json().get("motivo") == "cota_diaria",
                     f"replica {r}: requisicao alem da cota -> 429 cota_diaria", x.corpo)
        e = estado_ctl().get("clientes", {}).get(nome, {})
        ev.check("D3", e.get("dia_usado") == 100 and e.get("cota_diaria", 0) >= 2,
                 "o controlador mostra 100 usadas hoje (soma das replicas) e as recusas",
                 f"dia_usado={e.get('dia_usado')} recusas_cota={e.get('cota_diaria')} limite={e.get('dia_limite')}")
        time.sleep(6)                     # o contador e gravado a cada 5 s
        sudo("systemctl", "restart", "console-gw-ctl")
        time.sleep(1.5)
        x = gw.get("b", "/v1/eco", h)
        e2 = estado_ctl().get("clientes", {}).get(nome, {})
        ev.check("D4", x.status == 429 and x.json().get("motivo") == "cota_diaria" and e2.get("dia_usado") == 100,
                 "depois de reiniciar o controlador a cota continua esgotada",
                 f"HTTP {x.status} {x.corpo} dia_usado={e2.get('dia_usado')}")
    finally:
        revogar_cliente(nome)
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
