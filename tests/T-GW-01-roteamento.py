#!/usr/bin/env python3
"""T-GW-01 - Gateway de APIs: roteamento, TLS, balanceamento e replicas independentes.

Prova: as 2 replicas (a :8443, b :8444) respondem por HTTPS com certificado da CA da empresa.test;
/v1/* e roteado e balanceado entre as 2 instancias da API (9101/9102), que NAO ficam expostas na rede;
rota desconhecida e metodo nao permitido dao erro JSON; o gateway injeta X-Request-Id e remove
X-Api-Key; cada requisicao vira uma linha JSON no log; parar uma instancia da API ou uma replica
nao derruba o servico.

Uso:
  Debian : cd /opt/console-n2 && sudo -v && python3 tests/T-GW-01-roteamento.py
  Ubuntu : python3 T-GW-01-roteamento.py --host gw.empresa.test --ca ca.crt --cliente
           (--cliente pula as partes que precisam de sudo no servidor)
"""
import argparse
import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import (CA_PADRAO, REPLICAS, Evidencia, Gateway, criar_cliente, impressao_digital_pem,  # noqa: E402
                    revogar_cliente, sudo, sudo_disponivel, tcp_aberta)

FERRAMENTA = "/usr/local/sbin/console-gw-chaves"   # existe a partir do commit 2 (chave obrigatoria em /v1)

LOG = "/var/log/console-gw/{r}.access.json"


def eco_varias(gw, replica, n=20, headers=None):
    rs = [gw.get(replica, "/v1/eco", headers) for _ in range(n)]
    inst = {r.h("x-instancia") for r in rs}
    return rs, inst


def esperar_saudavel(gw, replica, s=10):
    fim = time.monotonic() + s
    while time.monotonic() < fim:
        try:
            if gw.get(replica, "/gw/health").status == 200:
                return True
        except OSError:
            pass
        time.sleep(0.5)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.100.10")
    ap.add_argument("--ca", default=CA_PADRAO)
    ap.add_argument("--cliente", action="store_true", help="modo cliente (Ubuntu): sem sudo no servidor")
    ap.add_argument("--chave", help="chave de API (modo cliente, depois do commit 2)")
    a = ap.parse_args()

    gw = Gateway(a.host, a.ca)
    temporario = None
    if a.chave:
        gw.padrao = {"X-Api-Key": a.chave}
    elif not a.cliente and os.path.exists(FERRAMENTA) and sudo_disponivel():
        import secrets
        temporario = "t01-" + secrets.token_hex(3)
        gw.padrao = {"X-Api-Key": criar_cliente(temporario, "alto")["chave"]}
        time.sleep(2.5)
    try:
        executar(a, gw)
    finally:
        if temporario:
            revogar_cliente(temporario)


def executar(a, gw):
    ev = Evidencia("T-GW-01" + ("-cliente" if a.cliente else ""), "roteamento, TLS, balanceamento e replicas",
                   f"Alvo: https://{a.host}:8443|8444")

    # R1/R2 - saude e TLS
    for r in REPLICAS:
        try:
            h = gw.get(r, "/gw/health")
            j = h.json()
            ev.check(f"R1{r}", h.status == 200 and j.get("replica") == r and h.h("x-gw-replica") == r,
                     f"replica {r} (porta {REPLICAS[r]}) responde /gw/health",
                     f"HTTP {h.status} versao={j.get('versao')}")
            ev.check(f"R2{r}", gw.ultima_tls in ("TLSv1.2", "TLSv1.3"),
                     f"TLS da replica {r} validado pela CA e pelo nome/IP do certificado", f"{gw.ultima_tls}")
        except OSError as e:
            ev.check(f"R1{r}", False, f"replica {r} responde /gw/health", repr(e))

    # R3 - certificado publicado confere com o arquivo da CA usado
    pub = gw.get("a", "/gw/ca.crt")
    with open(a.ca, encoding="ascii") as f:
        local = f.read()
    fp_pub, fp_loc = impressao_digital_pem(pub.corpo), impressao_digital_pem(local)
    ev.check("R3", pub.status == 200 and fp_pub == fp_loc, "CA publicada em /gw/ca.crt = CA usada na verificacao",
             f"SHA256 {fp_pub[:23]}...")

    # R4 - balanceamento nas 2 replicas
    for r in REPLICAS:
        rs, inst = eco_varias(gw, r)
        ev.check(f"R4{r}", all(x.status == 200 for x in rs) and inst == {"9101", "9102"},
                 f"replica {r}: 20 GET /v1/eco, todas 200, divididas entre as 2 instancias",
                 f"instancias={sorted(inst)} status={sorted({x.status for x in rs})}")

    # R5/R6 - X-Request-Id injetado e X-Api-Key removida
    rs, _ = eco_varias(gw, "a", 10, None if gw.padrao else {"X-Api-Key": "teste-nao-deve-passar"})
    ids = [x.h("x-request-id") for x in rs]
    iguais = all(x.h("x-request-id") == x.json().get("request_id") for x in rs)
    ev.check("R5", iguais and len(set(ids)) == 10 and all(len(i) == 32 for i in ids),
             "X-Request-Id unico por requisicao, igual no cliente e na API", f"ex.: {ids[-1]}")
    recebidos = rs[-1].json().get("cabecalhos_recebidos", [])
    ev.check("R6", "x-api-key" not in recebidos and "x-request-id" in recebidos,
             "gateway remove X-Api-Key antes de repassar a API", f"API recebeu: {', '.join(recebidos)}")
    rid_log = ids[-1]

    # R7 - rota de servicos
    s = gw.get("b", "/v1/servicos")
    serv = s.json().get("servicos", {})
    ev.check("R7", s.status == 200 and {"named", "kea-dhcp4-server"} <= set(serv),
             "GET /v1/servicos devolve o estado dos servicos", json.dumps(serv))

    # R8/R9/R10 - erros JSON e atraso controlado
    for r in REPLICAS:
        x = gw.get(r, "/rota/inexistente")
        ev.check(f"R8{r}", x.status == 404 and x.json().get("erro") == "rota_inexistente",
                 f"replica {r}: rota desconhecida -> 404 JSON", x.corpo)
    x = gw.req("a", "POST", "/v1/eco")
    ev.check("R9", x.status == 405 and x.json().get("erro") == "metodo_nao_permitido",
             "POST em /v1 -> 405 JSON", x.corpo)
    x = gw.get("a", "/v1/eco?atraso_ms=50")
    y = gw.get("a", "/v1/eco?atraso_ms=999")
    ev.check("R10", x.status == 200 and x.ms >= 50 and y.status == 400,
             "atraso controlado respeitado (50 ms) e fora da faixa recusado (400)",
             f"latencia={x.ms:.1f} ms; atraso 999 -> HTTP {y.status}")

    # R11 - API nao exposta na rede
    abertas = [p for p in (9101, 9102) if tcp_aberta(a.host, p)]
    ev.check("R11", not abertas, f"portas 9101/9102 da API inacessiveis em {a.host} (so 127.0.0.1)",
             f"abertas={abertas}")

    if a.cliente:
        ev.pulado("R12-R14", "log, failover de instancia e de replica", "modo cliente; rode no Debian")
        ev.salvar()
        sys.exit(0 if ev.falhas == 0 else 1)
    if not sudo_disponivel():
        ev.log("Sem sudo sem senha: rode 'sudo -v' antes do teste.")
        ev.pulado("R12-R14", "log, failover de instancia e de replica", "sem sudo")
        ev.salvar()
        sys.exit(1)

    # R12 - log JSON por requisicao
    time.sleep(0.5)
    g = sudo("grep", "-F", rid_log, LOG.format(r="a"))
    linha = g.stdout.strip().splitlines()[-1] if g.stdout.strip() else ""
    try:
        reg = json.loads(linha)
    except ValueError:
        reg = {}
    ev.check("R12", reg.get("rid") == rid_log and {"rt", "urt", "ups", "st"} <= set(reg),
             "requisicao registrada no log JSON da replica a (com tempos do gateway e da API)", linha[:220])

    # R13 - failover entre instancias da API
    marca = uuid.uuid4().hex[:8]
    ev.log(f"   parando console-gw-api@9102 ({marca})")
    sudo("systemctl", "stop", "console-gw-api@9102")
    try:
        time.sleep(1)
        rs, inst = eco_varias(gw, "a", 20)
        ev.check("R13", all(x.status == 200 for x in rs) and inst == {"9101"},
                 "com a instancia 9102 parada, 20/20 respostas 200 vindas da 9101",
                 f"status={sorted({x.status for x in rs})} instancias={sorted(inst)}")
    finally:
        sudo("systemctl", "start", "console-gw-api@9102")
    time.sleep(12)   # fail_timeout=10s: a 9102 volta ao rodizio
    rs, inst = eco_varias(gw, "a", 20)
    ev.check("R13b", inst == {"9101", "9102"}, "instancia 9102 religada volta ao balanceamento",
             f"instancias={sorted(inst)}")

    # R14 - replicas independentes
    ev.log("   parando a replica b (console-gw@b)")
    sudo("systemctl", "stop", "console-gw@b")
    try:
        time.sleep(1)
        b_fora = not tcp_aberta(a.host, 8444)
        a_ok = gw.get("a", "/v1/eco").status == 200
        ev.check("R14", b_fora and a_ok, "com a replica b parada, a replica a continua atendendo",
                 f"b_fora={b_fora} a_200={a_ok}")
    finally:
        sudo("systemctl", "start", "console-gw@b")
    ev.check("R14b", esperar_saudavel(gw, "b"), "replica b religada volta a responder")

    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
