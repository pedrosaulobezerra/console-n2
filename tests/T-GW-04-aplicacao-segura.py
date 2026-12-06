#!/usr/bin/env python3
"""T-GW-04 - Gateway de APIs: alteracao pelo console aplicada com seguranca.

Prova: cada mudanca feita no console vira uma versao nova servida pelas 2 replicas e pelo controlador;
entrada invalida e recusada sem mudar nada; o executor root recusa staging fora da lista permitida;
se uma replica falha no meio, o servidor REVERTE e o banco nao muda; o reload escalonado nao derruba
requisicoes sob carga; restaurar volta planos sem ressuscitar chave revogada.

Uso (Debian): cd /opt/console-n2 && sudo -v && ./venv/bin/python tests/T-GW-04-aplicacao-segura.py
(pede usuario/senha de um Admin e de um Operador do console; as senhas nao sao gravadas)
"""
import json
import os
import secrets
import sys
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roteiros"))  # lab_cli.py
from gw_cli import REPLICAS, Evidencia, Gateway, carga, resumo, sudo, sudo_disponivel  # noqa: E402
from lab_cli import Console  # noqa: E402


def versao_servida(gw):
    return {r: gw.get(r, "/gw/health").json().get("versao") for r in REPLICAS}


def plano(c, nome):
    return next(p for p in c.get("/api/gw/plans").json()["planos"] if p["nome"] == nome)


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    ev = Evidencia("T-GW-04", "alteracao pelo console aplicada com seguranca")
    adm, op = Console("admin"), Console("operador")
    ev.log(f"Usuarios  : {adm.usuario} ({adm.papel}), {op.usuario} ({op.papel})")
    gw = Gateway("192.168.100.10")
    st = adm.get("/api/gw/status").json()
    ev.check("V0", all(st["replicas"][r].get("ok") for r in REPLICAS) and st["controlador"].get("versao") is not None,
             "replicas a e b e controlador no ar", f"versao do console={st['versao_banco']} politica={st['politica']}")
    demo0 = plano(adm, "demo")
    nome = "t04-" + secrets.token_hex(3)
    revogados = []
    try:
        # V1 - criar cliente pelo console (operador)
        r = op.post("/api/gw/consumers", {"nome": nome, "plano": "alto"}, idem="t04-" + uuid.uuid4().hex[:12])
        j = r.json()
        chave = j.get("chave", "")
        v1 = (j.get("tarefa") or {}).get("versao")
        time.sleep(0.5)
        serv = versao_servida(gw)
        ctl = json.loads(sudo("/usr/local/sbin/console-gw-chaves", "estado").stdout or "{}").get("versao")
        ok_chave = {rr: gw.get(rr, "/v1/eco", {"X-Api-Key": chave}).status for rr in REPLICAS}
        ev.check("V1", r.status_code == 201 and set(serv.values()) == {v1} and ctl == v1 and set(ok_chave.values()) == {200},
                 "cliente criado pelo Operador: versao nova nas 2 replicas e no controlador, chave aceita nas 2",
                 f"tarefa={j.get('tarefa', {}).get('id')} versao={v1} servida={serv} controlador={ctl} status={ok_chave}")

        # V2 - Admin altera plano: arquivo do controlador reflete
        r = adm.put("/api/gw/plans/demo", {"taxa": demo0["taxa"] + 2, "rajada": demo0["rajada"], "dia": demo0["dia"]})
        v2 = r.json().get("tarefa", {}).get("versao")
        cons = json.loads(sudo("cat", "/etc/console-gw/consumidores.json").stdout or "{}")
        ev.check("V2", r.status_code == 200 and cons.get("versao") == v2 and cons["planos"]["demo"]["taxa"] == demo0["taxa"] + 2,
                 "Admin altera o plano demo: versao nova e o controlador le o limite novo",
                 f"versao={v2} demo.taxa={cons.get('planos', {}).get('demo', {}).get('taxa')}")

        # V3 - entrada invalida
        r = adm.put("/api/gw/plans/demo", {"taxa": 0})
        depois = adm.get("/api/gw/status").json()["versao_banco"]
        ev.check("V3", r.status_code == 400 and depois == v2, "taxa 0 recusada (400) sem gerar versao nem tocar no servidor",
                 f"HTTP {r.status_code} {r.json().get('mensagem', '')[:80]}; versao continua {depois}")

        # V4 - executor recusa staging fora da lista permitida (mesmo vindo do consolesvc)
        ruim = {"versao": "c999999", "politica": "local_dividido",
                "planos": {"padrao": {"taxa": 10, "rajada": 20, "dia": None}},
                "consumidores": [{"nome": "x", "plano": "padrao", "hash": "../../etc/passwd"}]}
        caminho = "/var/lib/console-n2/staging/gw-999999.json"
        sudo("-u", "consolesvc", "bash", "-c", f"cat > {caminho} <<'FIM'\n{json.dumps(ruim)}\nFIM")
        x = sudo("-u", "consolesvc", "sudo", "-n", "/usr/local/sbin/console-gw-apply", "999999")
        sudo("rm", "-f", caminho)
        serv = versao_servida(gw)
        ev.check("V4", x.returncode != 0 and "recusado" in x.stdout and set(serv.values()) == {v2},
                 "executor root recusa staging fora da lista permitida; replicas seguem na versao anterior",
                 f"rc={x.returncode} {x.stdout.strip().splitlines()[-1][:110] if x.stdout.strip() else x.stderr[:110]}")

        # V5 - falha no meio: replica b parada -> reverte e banco nao muda
        sudo("systemctl", "stop", "console-gw@b")
        try:
            r = adm.put("/api/gw/plans/demo", {"taxa": demo0["taxa"] + 3, "rajada": demo0["rajada"], "dia": demo0["dia"]})
            va = gw.get("a", "/gw/health").json().get("versao")
            p = plano(adm, "demo")
        finally:
            sudo("systemctl", "start", "console-gw@b")
            time.sleep(1.5)
        ev.check("V5", r.status_code == 502 and "REVERTIDO" in r.json().get("mensagem", "") and va == v2
                 and p["taxa"] == demo0["taxa"] + 2,
                 "replica b fora no meio da aplicacao: servidor revertido (a continua em %s) e banco sem mudanca" % v2,
                 f"HTTP {r.status_code}; replica a={va}; demo.taxa no banco={p['taxa']}")
        st = adm.get("/api/gw/status").json()
        ev.check("V5b", not st["divergente"], "depois de religar a b, nenhuma divergencia entre console e servidor",
                 f"servidas={st['versoes_servidas']}")

        # V6 - reload escalonado sob carga
        res = {}

        def mudar():
            time.sleep(4)
            res["r"] = adm.put("/api/gw/plans/demo", {"taxa": demo0["taxa"], "rajada": demo0["rajada"], "dia": demo0["dia"]})

        th = threading.Thread(target=mudar)
        th.start()
        am = carga(gw, [("a", 20), ("b", 20)], 12, {"X-Api-Key": chave})
        th.join()
        s = resumo(am, 0, 12)
        v6 = res["r"].json().get("tarefa", {}).get("versao")
        ev.check("V6", res["r"].status_code == 200 and s["status"] == {200: s["n"]},
                 "alteracao aplicada durante 40 req/s: todas as respostas 200 (nenhum erro no reload)",
                 f"versao={v6} n={s['n']} status={s['status']} p95={s['p95']} ms; "
                 f"reenvios em conexao nova (keep-alive fechada pelo reload)={s['reenvios']}")

        # V7 - restaurar volta planos sem ressuscitar chave revogada
        nome_r = "t04r-" + secrets.token_hex(3)
        rr = op.post("/api/gw/consumers", {"nome": nome_r, "plano": "padrao"}, idem="t04r-" + uuid.uuid4().hex[:12]).json()
        v_com = rr["tarefa"]["versao"]
        op.delete(f"/api/gw/consumers/{rr['cliente']['id']}")
        revogados.append(rr["cliente"]["id"])
        r = adm.post("/api/gw/restore", {"versao": v_com})
        time.sleep(0.5)
        st_r = {x: gw.get(x, "/v1/eco", {"X-Api-Key": rr["chave"]}).status for x in REPLICAS}
        ev.check("V7", r.status_code == 200 and set(st_r.values()) == {401} and plano(adm, "demo")["taxa"] == demo0["taxa"],
                 f"restaurar {v_com}: versao nova, planos de volta e a chave revogada continua 401",
                 f"versao={r.json().get('tarefa', {}).get('versao')} status chave revogada={st_r}")
    finally:
        lst = adm.get("/api/gw/consumers").json().get("clientes", [])
        for c in lst:
            if c["nome"] == nome:
                adm.delete(f"/api/gw/consumers/{c['id']}")
        if plano(adm, "demo")["taxa"] != demo0["taxa"]:
            adm.put("/api/gw/plans/demo", {"taxa": demo0["taxa"], "rajada": demo0["rajada"], "dia": demo0["dia"]})
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
