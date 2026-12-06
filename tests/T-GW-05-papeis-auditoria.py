#!/usr/bin/env python3
"""T-GW-05 - Gateway de APIs: papeis aplicados no backend e auditoria.

Prova: Leitor le estado, metricas e log (sem IP) mas nao ve nem cria clientes; Operador cria e revoga so os
proprios, nao altera planos/politica/versoes nem usa o plano 'experimento'; Admin ve e revoga todos; as
acoes e as recusas aparecem na auditoria; a chave nao aparece na auditoria nem no journal do console.

Uso (Debian): cd /opt/console-n2 && sudo -v && ./venv/bin/python tests/T-GW-05-papeis-auditoria.py
(pede usuario/senha de um Admin, um Operador e um Leitor do console)
"""
import os
import secrets
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roteiros"))  # lab_cli.py
from gw_cli import Evidencia, sudo, sudo_disponivel  # noqa: E402
from lab_cli import Console  # noqa: E402


def idem():
    return "t05-" + uuid.uuid4().hex[:12]


def main():
    if not sudo_disponivel():
        sys.exit("rode 'sudo -v' antes")
    ev = Evidencia("T-GW-05", "papeis e auditoria do gateway")
    adm, op, lei = Console("admin"), Console("operador"), Console("leitor")
    ev.log(f"Usuarios  : {adm.usuario} ({adm.papel}), {op.usuario} ({op.papel}), {lei.usuario} ({lei.papel})")
    suf = secrets.token_hex(3)
    chaves = []
    criados = []
    try:
        # Leitor
        leituras = {p: lei.get(p).status_code for p in ("/api/gw/status", "/api/gw/metrics", "/api/gw/plans",
                                                         "/api/gw/versions", "/api/gw/logs", "/api/gw/settings")}
        ev.check("P1", set(leituras.values()) == {200}, "Leitor le estado, metricas, planos, versoes, log e politica", str(leituras))
        rec = {"GET consumers": lei.get("/api/gw/consumers").status_code,
               "POST consumers": lei.post("/api/gw/consumers", {"nome": f"t05l-{suf}", "plano": "padrao"}, idem=idem()).status_code,
               "PUT plans": lei.put("/api/gw/plans/padrao", {"taxa": 5}).status_code,
               "PUT settings": lei.put("/api/gw/settings", {"politica": "fechado"}).status_code}
        ev.check("P2", set(rec.values()) == {403}, "Leitor recebe 403 em clientes, planos e politica", str(rec))
        linhas = lei.get("/api/gw/logs").json().get("linhas", [])
        ev.check("P3", all("ip" not in l for l in linhas) and lei.get("/api/gw/metrics").json().get("clientes") is None,
                 "Leitor ve o log sem IP de origem e as metricas sem dados por cliente", f"{len(linhas)} linhas")

        # Operador x Admin
        ra = adm.post("/api/gw/consumers", {"nome": f"t05a-{suf}", "plano": "padrao"}, idem=idem()).json()
        ro = op.post("/api/gw/consumers", {"nome": f"t05o-{suf}", "plano": "padrao"}, idem=idem()).json()
        chaves += [ra.get("chave", ""), ro.get("chave", "")]
        criados += [ra["cliente"]["id"], ro["cliente"]["id"]]
        meus = [c["nome"] for c in op.get("/api/gw/consumers").json()["clientes"]]
        ev.check("P4", f"t05o-{suf}" in meus and f"t05a-{suf}" not in meus,
                 "Operador cria cliente e so ve os proprios", f"lista do operador: {meus}")
        neg = {"DELETE do admin": op.delete(f"/api/gw/consumers/{ra['cliente']['id']}").status_code,
               "PUT plans": op.put("/api/gw/plans/padrao", {"taxa": 5}).status_code,
               "PUT settings": op.put("/api/gw/settings", {"politica": "fechado"}).status_code,
               "POST restore": op.post("/api/gw/restore", {"versao": "c1"}).status_code,
               "POST apply": op.post("/api/gw/apply").status_code,
               "plano experimento": op.post("/api/gw/consumers", {"nome": f"t05x-{suf}", "plano": "experimento"}, idem=idem()).status_code}
        ev.check("P5", neg == {"DELETE do admin": 404, "PUT plans": 403, "PUT settings": 403, "POST restore": 403,
                               "POST apply": 403, "plano experimento": 403},
                 "Operador: cliente alheio 404 (nao revela), 403 em planos, politica, restaurar, reaplicar e plano experimento", str(neg))
        todos = [c["nome"] for c in adm.get("/api/gw/consumers").json()["clientes"]]
        rv = adm.delete(f"/api/gw/consumers/{ro['cliente']['id']}")
        ev.check("P6", {f"t05a-{suf}", f"t05o-{suf}"} <= set(todos) and rv.status_code == 200,
                 "Admin ve todos os clientes e revoga o do Operador", f"revogar -> HTTP {rv.status_code}")

        # Auditoria
        aud = adm.get("/api/audit")
        txt = aud.text
        ev.check("P7", aud.status_code == 200 and "/api/gw/consumers" in txt and "403" in txt,
                 "auditoria registra as acoes em /api/gw e as recusas 403", f"HTTP {aud.status_code}, {len(txt)} bytes")
        aud_op = op.get("/api/audit").text
        ev.check("P8", adm.usuario not in aud_op or op.usuario == adm.usuario,
                 "Operador ve so as proprias acoes na auditoria")
        sem_chave = all(k and k not in txt for k in chaves)
        j = sudo("bash", "-c", "journalctl -u console-n2 --no-pager -n 3000 2>/dev/null | grep -c 'gw_[0-9a-f]\\{8\\}_[0-9a-f]\\{32\\}' || true")
        ev.check("P9", sem_chave and j.stdout.strip() in ("0", ""),
                 "a chave nao aparece na auditoria nem no journal do console", f"journal: {j.stdout.strip() or 0} ocorrencias")
    finally:
        for cid in criados:
            adm.delete(f"/api/gw/consumers/{cid}")
    ev.salvar()
    sys.exit(0 if ev.falhas == 0 else 1)


if __name__ == "__main__":
    main()
