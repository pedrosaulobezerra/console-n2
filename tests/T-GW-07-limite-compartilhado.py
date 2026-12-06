#!/usr/bin/env python3
"""T-GW-07 - Gateway de APIs: limite de taxa COMPARTILHADO entre as replicas.

Prova: um cliente 'padrao' (10 req/s) manda 10 req/s na replica a E 10 req/s na b (2x o limite).
Com o controlador (cota global), o total aceito fica em ~10 req/s, dividido entre as replicas.
Contraprova: sem o controlador e com a politica 'local_cheio' (cada replica com o limite inteiro,
que e o que o nginx faz sozinho), o mesmo cliente consegue ~20 req/s.

Uso (Debian): cd /opt/console-n2 && sudo -v && python3 tests/T-GW-07-limite-compartilhado.py
"""
import os
import secrets
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import (Evidencia, Gateway, carga, criar_cliente, politica, resumo, revogar_cliente,  # noqa: E402
                    sudo, sudo_disponivel)

DUR = 20
JANELA = (3, DUR)          # descarta os 3 s iniciais (rajada)


def fase(ev, gw, h, rotulo):
    am = carga(gw, [("a", 10), ("b", 10)], DUR, h)
    tot = resumo(am, *JANELA)
    ra = resumo([x for x in am if x.replica == "a"], *JANELA)
    rb = resumo([x for x in am if x.replica == "b"], *JANELA)
    ev.log(f"   {rotulo}: total {tot['aceitas_por_s']} aceitas/s (a={ra['aceitas_por_s']}, b={rb['aceitas_por_s']}) "
           f"status={tot['status']} modos={tot['modos']}")
    return am, tot, ra, rb


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    gw = Gateway("192.168.100.10")
    ev = Evidencia("T-GW-07", "limite compartilhado entre replicas",
                   f"Plano padrao 10 req/s rajada 20; carga 10 req/s em a + 10 req/s em b por {DUR} s; janela {JANELA} s")
    nome = "t07-" + secrets.token_hex(3)
    h = {"X-Api-Key": criar_cliente(nome, "padrao")["chave"]}
    try:
        time.sleep(2.5)
        am, tot, ra, rb = fase(ev, gw, h, "com controlador")
        ev.check("L1", 9.0 <= tot["aceitas_por_s"] <= 11.0,
                 "com o controlador o total aceito fica no limite global (10 req/s +-10%), nao em 20",
                 f"{tot['aceitas_por_s']} req/s")
        ev.check("L2", ra["aceitas_por_s"] > 2 and rb["aceitas_por_s"] > 2,
                 "as duas replicas atendem parte do limite (a cota e uma so, dividida)",
                 f"a={ra['aceitas_por_s']} b={rb['aceitas_por_s']}")
        mot = {x.motivo for x in am if x.status == 429}
        ev.check("L3", tot["status"].get(429, 0) > 0 and mot == {"taxa"} and tot["erros_5xx"] == 0,
                 "o excedente recebe 429 motivo 'taxa', sem erro 5xx", f"429={tot['status'].get(429, 0)} motivos={mot}")

        ev.log("   contraprova: politica local_cheio + controlador parado")
        politica("local_cheio")
        sudo("systemctl", "stop", "console-gw-ctl")
        try:
            time.sleep(1.5)
            am2, tot2, ra2, rb2 = fase(ev, gw, h, "sem controlador, limite local inteiro")
            ev.check("L4", tot2["aceitas_por_s"] >= 18.0 and tot2["modos"] == ["degradado"],
                     "sem cota global cada replica aplica o limite sozinha e o cliente passa de ~2x o limite",
                     f"{tot2['aceitas_por_s']} req/s (esperado ~20)")
        finally:
            sudo("systemctl", "start", "console-gw-ctl")
            time.sleep(1)
            politica("local_dividido")
        ev.log(f"   conclusao: com controlador {tot['aceitas_por_s']} req/s x sem cota global {tot2['aceitas_por_s']} req/s")
    finally:
        revogar_cliente(nome)
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
