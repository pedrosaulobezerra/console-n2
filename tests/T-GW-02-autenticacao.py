#!/usr/bin/env python3
"""T-GW-02 - Gateway de APIs: autenticacao por chave de API nas 2 replicas.

Prova: sem chave e com chave falsa -> 401 JSON; chave valida -> 200 nas duas replicas, com o
consumidor identificado e a chave removida antes da API; revogada -> 401 em poucos segundos;
a chave nao aparece em log, configuracao, estado do controlador nem journal (so o hash/prefixo).

Uso (Debian): cd /opt/console-n2 && sudo -v && python3 tests/T-GW-02-autenticacao.py
"""
import os
import secrets
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import (REPLICAS, Evidencia, Gateway, chaves, criar_cliente, revogar_cliente, sudo,  # noqa: E402
                    sudo_disponivel)


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    gw = Gateway("192.168.100.10")
    ev = Evidencia("T-GW-02", "autenticacao por chave de API", "Replicas: a :8443, b :8444")
    nome = "t02-" + secrets.token_hex(3)
    cli = criar_cliente(nome, "padrao")
    chave = cli["chave"]
    ev.log(f"   cliente de teste: {nome} (plano padrao), chave gw_{cli['prefixo']}_... (o resto nao e registrado)")
    try:
        for r in REPLICAS:
            x = gw.get(r, "/v1/eco")
            ev.check(f"A1{r}", x.status == 401 and x.json().get("erro") == "chave_invalida",
                     f"replica {r}: sem chave -> 401 JSON", x.corpo)
            y = gw.get(r, "/v1/eco", {"X-Api-Key": "gw_00000000_" + secrets.token_hex(16)})
            ev.check(f"A2{r}", y.status == 401, f"replica {r}: chave falsa no formato certo -> 401", y.corpo)
            z = gw.get(r, "/v1/eco", {"X-Api-Key": chave})
            j = z.json()
            ev.check(f"A3{r}", z.status == 200 and j.get("consumidor") == nome
                     and "x-api-key" not in j.get("cabecalhos_recebidos", []) and z.h("x-gw-modo") == "normal",
                     f"replica {r}: chave valida -> 200, consumidor identificado, chave nao repassada a API",
                     f"consumidor={j.get('consumidor')} modo={z.h('x-gw-modo')}")
        lst = chaves("listar").stdout
        ev.check("A4", chave not in lst and f"gw_{cli['prefixo']}_..." in lst,
                 "a listagem mostra so o prefixo da chave", f"linha: {[l for l in lst.splitlines() if nome in l]}")

        t0 = time.monotonic()
        rv = revogar_cliente(nome)
        t_rev = time.monotonic() - t0
        st = {r: gw.get(r, "/v1/eco", {"X-Api-Key": chave}).status for r in REPLICAS}
        ev.check("A5", rv.returncode == 0 and set(st.values()) == {401} and t_rev < 5,
                 "revogada: 401 nas duas replicas em menos de 5 s (inclui validar e recarregar)",
                 f"aplicacao={t_rev:.1f} s status={st}")

        alvos = ["/var/log/console-gw", "/etc/console-gw", "/var/lib/console-gw-ctl"]
        g = sudo("grep", "-rlF", chave, *alvos)
        ev.check("A6", g.returncode == 1 and not g.stdout.strip(),
                 "a chave nao aparece em logs, configuracao nem contadores", f"arquivos com a chave: {g.stdout.split() or 'nenhum'}")
        h = sudo("grep", "-rlF", cli["prefixo"], "/var/log/console-gw")
        j = sudo("bash", "-c", f"journalctl -u console-gw-ctl -u 'console-gw@*' --no-pager 2>/dev/null | grep -cF '{chave}' || true")
        ev.check("A7", j.stdout.strip() in ("0", ""), "a chave nao aparece no journal do controlador nem das replicas",
                 f"ocorrencias={j.stdout.strip() or 0}; prefixo no log={bool(h.stdout.strip())}")
    finally:
        revogar_cliente(nome)
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
