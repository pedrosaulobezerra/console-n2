#!/usr/bin/env python3
"""T-VDI-03 - Cota por usuario, reserva de capacidade, idempotencia e autorizacao.

Pre-requisito: a instancia do operador criada no T-VDI-02, em "disponivel".
Prova, sem deixar VM nova no host:
  - cota: o operador nao passa da propria cota (409 cota_excedida);
  - capacidade: com a capacidade reservavel reduzida pelo Admin, o pedido e recusado
    (507) ANTES de qualquer clone, e duas admissoes simultaneas nao estouram a capacidade;
  - idempotencia: mesma chave com outro corpo = 409; operacao em estado invalido = 409;
  - autorizacao no backend: Leitor nao cria (403) e nao ve a instancia alheia (404);
    Admin ve todas e opera, mas so o dono recebe a senha (403);
  - os valores de cota e capacidade sao restaurados no fim.
Uso (Debian):  cd /opt/console-n2 && ./venv/bin/python tests/T-VDI-03-cota-autorizacao.py
"""
import os
import sys
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lab_cli import Console, Evidencia  # noqa: E402


def k():
    return "t-vdi-03-" + uuid.uuid4().hex[:12]


def main():
    ev = Evidencia("T-VDI-03", "cota, reserva de capacidade, idempotencia e autorizacao")
    adm = Console("admin")
    op = Console("operador")
    lei = Console("leitor")
    ev.log(f"Usuarios  : admin={adm.usuario}({adm.papel}) operador={op.usuario}({op.papel}) leitor={lei.usuario}({lei.papel})")
    ev.check("U0", (adm.papel, op.papel, lei.papel) == ("admin", "operador", "leitor"),
             "backend reconhece os 3 papeis")

    minhas = [i for i in op.get("/api/lab/instances").json()["instancias"] if i["estado"] == "disponivel"]
    if not minhas:
        ev.log("Nenhuma instancia 'disponivel' do operador. Rode o T-VDI-02 antes.")
        ev.salvar()
        sys.exit(1)
    inst = minhas[0]
    iid, uid_op = inst["id"], inst["dono_id"]
    ev.log(f"Instancia : id={iid} {inst['nome']} ({inst['perfil']}) dono_id={uid_op}")

    cotas0 = adm.get("/api/lab/quotas").json()
    cap0 = cotas0["capacidade"]
    cota_op0 = next((q for q in cotas0["cotas"] if q["user_id"] == uid_op), None)
    padrao = cotas0["padrao"]
    ev.log(f"Antes     : capacidade={cap0}  cota do operador={'padrao ' + str(padrao) if not cota_op0 else cota_op0}")
    criadas = []
    try:
        # ---------------- cota
        r = op.post("/api/lab/instances", {"perfil": "pequeno"}, idem=k())
        ev.check("Q1", r.status_code == 409 and r.json().get("erro") == "cota_excedida",
                 "2a instancia do operador recusada pela cota", f"HTTP {r.status_code} {r.json().get('erro')} uso={r.json().get('uso')}")

        # ---------------- capacidade (reduzida pelo Admin para nao criar VM)
        ev.log("   Admin: cota do operador -> 3 instancias / 6 vCPU / 9216 MiB; capacidade -> 2 inst / 3 vCPU / 4096 MiB")
        ev.check("K0", adm.put(f"/api/lab/quotas/{uid_op}", {"max_instancias": 3, "max_vcpus": 6, "max_memoria_mb": 9216}).status_code == 200
                 and adm.put("/api/lab/capacity", {"instancias": 2, "vcpus": 3, "memoria_mb": 4096}).status_code == 200,
                 "Admin altera cota e capacidade reservavel")
        r = op.post("/api/lab/instances", {"perfil": "medio"}, idem=k())
        ev.check("K1", r.status_code == 507 and r.json().get("erro") == "capacidade_insuficiente",
                 "pedido 'medio' recusado por capacidade (2048 reservados + 3072 > 4096) antes de qualquer clone",
                 f"HTTP {r.status_code} reservado={r.json().get('reservado')}")
        hosts = [i["nome"] for i in adm.get("/api/lab/instances").json()["instancias"]]
        ev.check("K2", len(hosts) == 1, "nenhuma instancia nova registrada pela recusa", f"instancias ativas={hosts}")

        ev.log("   duas admissoes simultaneas de 'pequeno' (cabe so mais uma: 2048 + 2048 = 4096)")
        res = []

        def pedir():
            rr = op.post("/api/lab/instances", {"perfil": "pequeno"}, idem=k())
            res.append((rr.status_code, rr.json()))
        ts = [threading.Thread(target=pedir) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        codigos = sorted(c for c, _ in res)
        for c, j in res:
            if c == 202:
                criadas.append(j["instancia"]["id"])
        ev.check("K3", codigos == [202, 507], "exatamente uma aceita e uma recusada (reserva transacional)", f"codigos={codigos}")
        for cid in criadas:  # nao deixa VM nova: exclui na hora (cancela a criacao)
            adm.delete(f"/api/lab/instances/{cid}", idem=k())
        cap_now = adm.get("/api/lab/capacity").json()["reservado"]
        ev.log(f"   reservado com a aceita ainda em exclusao: {cap_now}")

        # ---------------- idempotencia e estado
        chave = k()
        r1 = op.post("/api/lab/instances", {"perfil": "medio"}, idem=chave)  # 507 (nao grava a chave)
        r = op.post(f"/api/lab/instances/{iid}/stop", idem=chave)
        r2 = op.post(f"/api/lab/instances/{iid}/start", idem=chave)
        ev.check("I1", r2.status_code == 409, "mesma Idempotency-Key em outra operacao = 409",
                 f"stop={r.status_code} start(mesma chave)={r2.status_code} {r2.json().get('erro')}")
        r3 = op.post(f"/api/lab/instances/{iid}/stop", idem=chave)
        ev.check("I2", r3.status_code == 200 and r3.json().get("repeticao"), "repeticao do stop com a mesma chave = 200 sem nova tarefa",
                 f"HTTP {r3.status_code}")
        r4 = op.post(f"/api/lab/instances/{iid}/stop", idem=k())
        ev.check("I3", r4.status_code == 409 and r4.json().get("erro") in ("operacao_em_andamento", "estado_invalido"),
                 "nova operacao com tarefa em andamento ou estado errado = 409", f"{r4.json().get('erro')}")
        ev.log("   aguardando o desligamento (ate 90 s)...")
        for _ in range(45):
            e = op.get(f"/api/lab/instances/{iid}").json()["estado"]
            if e == "desligada":
                break
            time.sleep(2)
        ev.check("I4", e == "desligada", "instancia desligada pelo console", f"estado={e}")
        r = op.get(f"/api/lab/instances/{iid}/connection")
        ev.check("I5", r.status_code == 409, "sem dados de conexao fora de 'disponivel'", f"HTTP {r.status_code}")

        # ---------------- autorizacao
        r = lei.post("/api/lab/instances", {"perfil": "pequeno"}, idem=k())
        ev.check("Z1", r.status_code == 403, "Leitor nao cria instancia (403)", f"HTTP {r.status_code} {r.json().get('erro')}")
        ev.check("Z2", lei.get(f"/api/lab/instances/{iid}").status_code == 404, "Leitor nao ve instancia de outro usuario (404)")
        ev.check("Z3", lei.delete(f"/api/lab/instances/{iid}").status_code == 403, "Leitor nao exclui (403)")
        ev.check("Z4", lei.get("/api/lab/quotas").status_code == 403 and op.get("/api/lab/quotas").status_code == 403,
                 "so o Admin ve e altera cotas (Operador e Leitor 403)")
        ev.check("Z5", op.put("/api/lab/capacity", {"instancias": 9, "vcpus": 9, "memoria_mb": 9999}).status_code == 403,
                 "Operador nao altera a capacidade (403)")
        todas = adm.get("/api/lab/instances").json()["instancias"]
        ev.check("Z6", any(i["id"] == iid for i in todas), "Admin ve as instancias de todos")
        ev.check("Z7", adm.post("/api/lab/reconcile").status_code == 200
                 and op.post("/api/lab/reconcile").status_code == 403, "so o Admin dispara a reconciliacao")

        ev.log("   religando a instancia para conferir 'so o dono recebe a senha' (ate 4 min)...")
        op.post(f"/api/lab/instances/{iid}/start", idem=k())
        for _ in range(80):
            e = op.get(f"/api/lab/instances/{iid}").json()
            if e["estado"] in ("disponivel", "falha"):
                break
            time.sleep(3)
        npers = sum(1 for x in e.get("eventos", []) if x["tipo"] == "personalizada")
        ev.check("Z8", e["estado"] == "disponivel" and npers == 1,
                 "religada e pronta sem nova personalizacao (senha mantida)",
                 f"estado={e['estado']} personalizacoes={npers} {e.get('erro') or ''}")
        r = adm.get(f"/api/lab/instances/{iid}/connection")
        ev.check("Z9", r.status_code == 403, "Admin NAO recebe a senha de instancia alheia (403)", f"HTTP {r.status_code}")
        r = op.get(f"/api/lab/instances/{iid}/connection")
        ev.check("Z10", r.status_code == 200, "dono recebe os dados de conexao", f"HTTP {r.status_code}")
    finally:
        # ---------------- restauracao
        adm.put("/api/lab/capacity", cap0)
        base = cota_op0 or padrao
        adm.put(f"/api/lab/quotas/{uid_op}", {"max_instancias": base["max_instancias"], "max_vcpus": base["max_vcpus"],
                                               "max_memoria_mb": base["max_memoria_mb"]})
    cap1 = adm.get("/api/lab/quotas").json()["capacidade"]
    ev.check("F1", cap1 == cap0, "capacidade restaurada", f"{cap1}")
    for cid in criadas:
        for _ in range(30):
            if adm.get(f"/api/lab/instances/{cid}").json()["estado"] == "excluida":
                break
            time.sleep(2)
    res = adm.get("/api/lab/capacity").json()["reservado"]
    ev.check("F2", res["instancias"] == 1, "so a instancia do T-VDI-02 continua reservada", f"reservado={res}")
    ev.salvar()


if __name__ == "__main__":
    main()
