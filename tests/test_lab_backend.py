"""Testes do backend do laboratorio virtual (T-VDI-BACK), com agente simulado.

Rodar no Debian:  cd /opt/console-n2 && ./venv/bin/python -m pytest -q tests/test_lab_backend.py
"""
from __future__ import annotations

import io
import logging
import threading
from datetime import timedelta

from conftest import client_for, run_worker

from app.db import db
from app import lab_models as M
from app import lab_service as S
from app.lab_personalize import PersonalizeError, PASS_RE, build_ssh_argv
from app.lab_readiness import find_ip, normalize_mac

ADMIN, PEDRO, MARIA, LEITOR = 1, 2, 3, 4


def create(c, perfil="pequeno", key=None):
    h = {"Idempotency-Key": key} if key else {}
    return c.post("/api/lab/instances", json={"perfil": perfil}, headers=h)


def inst(env, iid):
    with env.app.app_context():
        i = db.session.get(M.LabInstance, iid)
        return {"estado": i.estado, "etapa": i.etapa, "ip": i.ip, "erro": i.erro, "nome": i.nome}


# ---------------------------------------------------------------- fluxo feliz
def test_criacao_ate_disponivel_e_conexao(env):
    c = client_for(env, PEDRO)
    r = create(c, key="teste-criar-0001")
    assert r.status_code == 202, r.json
    iid = r.json["instancia"]["id"]
    assert r.json["instancia"]["estado"] == "solicitada"
    assert r.json["instancia"]["nome"] == f"lab-pedro-{iid}"
    # antes de pronto, sem dados de conexao
    assert c.get(f"/api/lab/instances/{iid}/connection").json["erro"] == "nao_disponivel"
    run_worker(env)
    i = inst(env, iid)
    assert i["estado"] == "disponivel", i
    assert env.d.personalize_calls == [(i["ip"], i["nome"])]
    r = c.get(f"/api/lab/instances/{iid}/connection")
    assert r.status_code == 200
    assert r.json["porta"] == 3389 and r.json["usuario"] == "labadmin" and r.json["host"] == i["ip"]
    assert r.json["senha"] == env.d.passwords[-1] and PASS_RE.fullmatch(r.json["senha"])
    assert r.headers["Cache-Control"] == "no-store"
    # agente recebeu o perfil certo
    assert env.agent.vms[i["nome"]]["perfil"] == "pequeno"
    # tarefa concluida e eventos registrados
    d = c.get(f"/api/lab/instances/{iid}").json
    assert d["tarefas"][0]["estado"] == "concluida"
    tipos = [e["tipo"] for e in d["eventos"]]
    assert "admissao" in tipos and "personalizada" in tipos and "conexao_lida" in tipos


def test_senha_nao_fica_em_claro_no_banco_nem_na_listagem(env):
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    pw = env.d.passwords[-1]
    with env.app.app_context():
        assert pw not in (db.session.get(M.LabInstance, iid).senha_cifrada or "")
    assert pw not in c.get("/api/lab/instances").get_data(as_text=True)
    assert pw not in c.get(f"/api/lab/instances/{iid}").get_data(as_text=True)


# ---------------------------------------------------------------- prontidao
def test_ligada_sem_3389_nao_fica_disponivel(env):
    env.d.rdp_open = False
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    i = inst(env, iid)
    assert i["estado"] == "iniciando" and i["etapa"] == "aguardando_rdp"
    assert c.get(f"/api/lab/instances/{iid}/connection").status_code == 409
    env.d.rdp_open = True
    run_worker(env)
    assert inst(env, iid)["estado"] == "disponivel"


def test_sem_concessao_espera_ip(env):
    env.d.lease_ok = False
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    assert inst(env, iid)["etapa"] == "aguardando_ip"
    assert env.d.personalize_calls == []


def test_prazo_vira_falha(env):
    env.d.rdp_open = False
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    with env.app.app_context():
        i = db.session.get(M.LabInstance, iid)
        i.prazo = M.utcnow() - timedelta(seconds=1)
        db.session.commit()
    run_worker(env)
    i = inst(env, iid)
    assert i["estado"] == "falha" and "prazo" in i["erro"]


def test_personalizacao_transitoria_tenta_de_novo_e_permanente_falha(env):
    env.d.personalize_error = PersonalizeError("ssh indisponivel", transitorio=True)
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env, 6)
    assert inst(env, iid)["etapa"] == "personalizando"
    env.d.personalize_error = PersonalizeError("lab-personalize falhou (codigo 3)")
    run_worker(env)
    assert inst(env, iid)["estado"] == "falha"


# ---------------------------------------------------------------- idempotencia, cota, capacidade
def test_idempotencia(env):
    c = client_for(env, PEDRO)
    r1 = create(c, key="mesma-chave-0001")
    r2 = create(c, key="mesma-chave-0001")
    assert r1.status_code == 202 and r2.status_code == 200 and r2.json["repeticao"]
    assert r1.json["instancia"]["id"] == r2.json["instancia"]["id"]
    r3 = create(c, perfil="medio", key="mesma-chave-0001")
    assert r3.status_code == 409 and r3.json["erro"] == "idempotencia_conflito"
    assert create(c, key="curta").status_code == 400


def test_cota_por_usuario(env):
    c = client_for(env, PEDRO)
    assert create(c).status_code == 202
    r = create(c)
    assert r.status_code == 409 and r.json["erro"] == "cota_excedida"
    # outro usuario ainda consegue
    assert create(client_for(env, MARIA)).status_code == 202


def test_capacidade_do_host(env):
    a = client_for(env, ADMIN)
    assert a.put("/api/lab/quotas/2", json={"max_instancias": 3, "max_vcpus": 6, "max_memoria_mb": 9216}).status_code == 200
    c = client_for(env, PEDRO)
    assert create(c, "medio").status_code == 202      # 2 vCPU / 3072
    assert create(c, "pequeno").status_code == 202    # 3 vCPU / 5120 -> no limite
    r = create(c, "pequeno")
    assert r.status_code == 507 and r.json["erro"] == "capacidade_insuficiente"
    cap = c.get("/api/lab/capacity").json
    assert cap["reservado"] == {"instancias": 2, "vcpus": 3, "memoria_mb": 5120}
    assert cap["consumido"]["origem"]["host"] == "SIMULADO" and cap["desatualizado"] is False


def test_admissao_concorrente_nao_estoura_capacidade(env):
    a = client_for(env, ADMIN)
    for uid in (2, 3):
        a.put(f"/api/lab/quotas/{uid}", json={"max_instancias": 5, "max_vcpus": 10, "max_memoria_mb": 20000})
    results = []

    def go(uid):
        results.append(create(client_for(env, uid), "medio").status_code)

    ts = [threading.Thread(target=go, args=(u,)) for u in (2, 3, 2, 3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == [202, 507, 507, 507]  # 2 medio = 6144 > 5120


def test_exclusao_libera_reserva(env):
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    assert c.delete(f"/api/lab/instances/{iid}").status_code == 202
    assert c.delete(f"/api/lab/instances/{iid}").status_code == 200  # repetir e seguro
    run_worker(env)
    assert inst(env, iid)["estado"] == "excluida"
    assert inst(env, iid)["nome"] not in env.agent.vms
    assert c.get("/api/lab/capacity").json["reservado"]["instancias"] == 0
    assert create(c).status_code == 202  # cota liberada


# ---------------------------------------------------------------- operacoes
def test_desligar_e_ligar_sem_repersonalizar(env):
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    assert c.post(f"/api/lab/instances/{iid}/stop").status_code == 202
    assert c.post(f"/api/lab/instances/{iid}/stop").json["erro"] == "operacao_em_andamento"
    run_worker(env)
    assert inst(env, iid)["estado"] == "desligada"
    assert c.get(f"/api/lab/instances/{iid}/connection").status_code == 409
    assert c.post(f"/api/lab/instances/{iid}/stop").json["erro"] == "estado_invalido"
    assert c.post(f"/api/lab/instances/{iid}/start", headers={"Idempotency-Key": "ligar-000001"}).status_code == 202
    assert c.post(f"/api/lab/instances/{iid}/start", headers={"Idempotency-Key": "ligar-000001"}).status_code == 200
    run_worker(env)
    assert inst(env, iid)["estado"] == "disponivel"
    assert len(env.d.personalize_calls) == 1


def test_excluir_cancela_criacao_em_andamento(env):
    env.d.rdp_open = False
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    assert c.delete(f"/api/lab/instances/{iid}").status_code == 202
    run_worker(env)
    assert inst(env, iid)["estado"] == "excluida"
    tarefas = c.get(f"/api/lab/tasks?instance={iid}").json["tarefas"]
    assert {t["tipo"]: t["estado"] for t in tarefas} == {"criar": "cancelada", "excluir": "concluida"}


# ---------------------------------------------------------------- autorizacao
def test_autorizacao_por_dono_e_perfil(env):
    p = client_for(env, PEDRO)
    iid = create(p).json["instancia"]["id"]
    run_worker(env)
    m, l, a = client_for(env, MARIA), client_for(env, LEITOR), client_for(env, ADMIN)
    assert m.get(f"/api/lab/instances/{iid}").status_code == 404
    assert m.delete(f"/api/lab/instances/{iid}").status_code == 404
    assert m.get("/api/lab/instances").json["instancias"] == []
    assert create(l).status_code == 403
    assert l.get("/api/lab/catalog").status_code == 200
    assert l.get("/api/lab/quotas").status_code == 403
    assert a.get(f"/api/lab/instances/{iid}").status_code == 200
    assert len(a.get("/api/lab/instances").json["instancias"]) == 1
    assert a.get(f"/api/lab/instances/{iid}/connection").status_code == 403  # senha so para o dono
    assert env.app.test_client().get("/api/lab/instances").status_code == 401
    assert a.post(f"/api/lab/instances/{iid}/stop").status_code == 202      # admin opera qualquer uma


# ---------------------------------------------------------------- falhas do agente e recuperacao
def test_agente_fora_do_ar_nao_muda_banco_e_retoma(env):
    env.agent.down = True
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env, 3)
    i = inst(env, iid)
    assert i["estado"] == "em_criacao" and "agente_indisponivel" in i["erro"]
    assert c.get("/api/lab/capacity").json["desatualizado"] is True
    env.agent.down = False
    run_worker(env)
    assert inst(env, iid)["estado"] == "disponivel"


def test_agente_507_vira_falha(env):
    env.agent.fail_next["POST /instances"] = (507, "disco_insuficiente")
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    i = inst(env, iid)
    assert i["estado"] == "falha" and "capacidade_insuficiente" in i["erro"]


def test_reinicio_no_meio_retoma(env):
    """Simula o servico caindo depois do clone: o agente ja tem a VM incompleta."""
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env, 1)  # solicitada -> em_criacao, e o processo "morre"
    nome = inst(env, iid)["nome"]
    env.agent.vms[nome] = {"vmstate": "poweroff", "provisionada": False, "perfil": "pequeno",
                           "mac": "08:00:27:aa:bb:99"}
    run_worker(env)  # novo processo: mesmo laço, POST com o mesmo nome retoma o clone
    assert inst(env, iid)["estado"] == "disponivel"
    assert env.agent.vms[nome]["provisionada"] is True


# ---------------------------------------------------------------- reconciliacao
def test_reconciliacao(env):
    a = client_for(env, ADMIN)
    a.put("/api/lab/quotas/2", json={"max_instancias": 2, "max_vcpus": 4, "max_memoria_mb": 6144})
    c = client_for(env, PEDRO)
    i1 = create(c).json["instancia"]["id"]
    i2 = create(c).json["instancia"]["id"]
    run_worker(env)
    n1, n2 = inst(env, i1)["nome"], inst(env, i2)["nome"]
    env.agent.power_off_outside(n1)          # desligada fora do console
    del env.agent.vms[n2]                    # apagada fora do console
    env.agent.orphans.add("lab-sobra-9")     # resto sem dono
    rep = a.post("/api/lab/reconcile").json
    assert {d["instancia"] for d in rep["divergencias"]} == {n1, n2}
    assert rep["orfas"] == [{"nome": "lab-sobra-9", "estado": "orfa"}]
    assert inst(env, i1)["estado"] == "desligada"
    assert inst(env, i2)["estado"] == "falha"
    env.agent.power_on_outside(n1)           # ligada fora do console -> refaz prontidao
    a.post("/api/lab/reconcile")
    assert inst(env, i1)["estado"] == "iniciando"
    run_worker(env)
    assert inst(env, i1)["estado"] == "disponivel"
    assert c.post("/api/lab/reconcile").status_code == 403
    assert a.delete("/api/lab/orphans/lab-sobra-9").json["removida"] is True
    assert a.delete(f"/api/lab/orphans/{n1}").json["erro"] == "estado_invalido"


# ---------------------------------------------------------------- segredos e utilitarios
def test_token_e_senha_nunca_nos_logs(env):
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    logging.getLogger().addHandler(h)
    logging.getLogger().setLevel(logging.DEBUG)
    try:
        c = client_for(env, PEDRO)
        iid = create(c).json["instancia"]["id"]
        env.agent.down = True
        run_worker(env, 2)
        env.agent.down = False
        run_worker(env)
        c.get(f"/api/lab/instances/{iid}/connection")
    finally:
        logging.getLogger().removeHandler(h)
    out = buf.getvalue()
    assert env.agent.token not in out
    assert all(pw not in out for pw in env.d.passwords)
    with env.app.app_context():
        for e in M.LabEvent.query.all():
            assert all(pw not in (e.detalhe or "") for pw in env.d.passwords)


def test_eventos_imutaveis(env):
    import pytest
    from sqlalchemy.exc import DatabaseError
    create(client_for(env, PEDRO))
    with env.app.app_context():
        ev = M.LabEvent.query.first()
        ev.detalhe = "alterado"
        with pytest.raises(DatabaseError):
            db.session.commit()
        db.session.rollback()


def test_find_ip_e_ssh_argv():
    leases = [{"ip": "192.168.100.101", "mac": "08:00:27:AA:BB:01", "situacao": "expirada"},
              {"ip": "192.168.100.102", "mac": "08-00-27-aa-bb-01", "situacao": "ativa"},
              {"ip": "10.0.0.5", "mac": "08:00:27:aa:bb:01", "situacao": "ativa"}]
    assert find_ip("080027AABB01", leases) == "192.168.100.102"
    assert find_ip("08:00:27:aa:bb:02", leases) is None
    assert normalize_mac("zz") is None
    argv = build_ssh_argv("192.168.100.102", "lab-pedro-1")
    assert argv[-3:] == ["sudo", "/usr/local/sbin/lab-personalize", "lab-pedro-1"]
    assert "BatchMode=yes" in argv and "StrictHostKeyChecking=accept-new" in argv


def test_personalize_real_com_runner_simulado():
    import subprocess
    from app import lab_personalize as P
    seen = {}

    def runner(argv, input, **kw):
        seen["argv"], seen["input"] = argv, input
        return subprocess.CompletedProcess(argv, 0, "OK\n", "")
    P.personalize("192.168.100.101", "lab-pedro-1", "Abc123@%xyzW", runner=runner)
    assert seen["input"] == "Abc123@%xyzW\n" and "Abc123@%xyzW" not in " ".join(seen["argv"])

    def refused(argv, input, **kw):
        return subprocess.CompletedProcess(argv, 255, "", "ssh: connect to host port 22: Connection refused")
    try:
        P.personalize("192.168.100.101", "lab-pedro-1", "Abc123@%xyzW", runner=refused)
    except P.PersonalizeError as e:
        assert e.transitorio
    else:
        raise AssertionError("deveria falhar")

    def denied(argv, input, **kw):
        return subprocess.CompletedProcess(argv, 255, "", "labadmin@x: Permission denied (publickey).")
    try:
        P.personalize("192.168.100.101", "lab-pedro-1", "Abc123@%xyzW", runner=denied)
    except P.PersonalizeError as e:
        assert not e.transitorio


def test_read_leases_formato_do_console_dhcp_read():
    import subprocess
    from app.lab_readiness import read_leases, DHCP_READ
    out = '{"itens": [{"ip": "192.168.100.101", "mac": "08:00:27:aa:bb:01", "situacao": "ativa"}], "lido_em": "x"}'

    def runner(argv, **kw):
        assert argv == DHCP_READ
        return subprocess.CompletedProcess(argv, 0, out, "")
    assert read_leases(runner)[0]["ip"] == "192.168.100.101"


def test_ensure_schema_tolera_corrida(env, monkeypatch):
    """main.py e o worker chamando create_all juntos: 'table already exists' nao derruba."""
    from sqlalchemy.exc import OperationalError
    from app import lab_routes
    real = db.create_all
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("CREATE TABLE lab_image", {}, Exception("table lab_image already exists"))
        return real(*a, **kw)
    monkeypatch.setattr(db, "create_all", flaky)
    lab_routes._schema_ok = False
    with env.app.app_context():
        lab_routes.ensure_schema()
        assert M.LabProfile.query.count() == 2  # sem duplicar sementes
    assert calls["n"] == 2 and lab_routes._schema_ok


def test_senha_sem_caracteres_ambiguos():
    from app.lab_personalize import generate_password
    for _ in range(300):
        pw = generate_password()
        assert PASS_RE.fullmatch(pw) and not set(pw) & set("lI1O0o@")


def test_redefinir_senha(env):
    c = client_for(env, PEDRO)
    iid = create(c).json["instancia"]["id"]
    run_worker(env)
    antiga = c.get(f"/api/lab/instances/{iid}/connection").json["senha"]
    assert client_for(env, ADMIN).post(f"/api/lab/instances/{iid}/password").status_code == 403
    assert client_for(env, MARIA).post(f"/api/lab/instances/{iid}/password").status_code == 404
    assert client_for(env, LEITOR).post(f"/api/lab/instances/{iid}/password").status_code == 403
    r = c.post(f"/api/lab/instances/{iid}/password")
    assert r.status_code == 202 and r.json["tarefa"]["tipo"] == "senha"
    run_worker(env)
    nova = c.get(f"/api/lab/instances/{iid}/connection").json["senha"]
    assert nova != antiga and nova == env.d.passwords[-1]
    assert inst(env, iid)["estado"] == "disponivel" and len(env.d.personalize_calls) == 2
    # falha permanente: tarefa falha, instancia segue disponivel com a senha anterior
    env.d.personalize_error = PersonalizeError("lab-personalize falhou (codigo 3)")
    c.post(f"/api/lab/instances/{iid}/password")
    run_worker(env)
    assert inst(env, iid)["estado"] == "disponivel"
    assert c.get(f"/api/lab/instances/{iid}/connection").json["senha"] == nova
    assert c.get(f"/api/lab/tasks?instance={iid}").json["tarefas"][0]["estado"] == "falhou"


def test_admin_ajusta_capacidade(env):
    a, c = client_for(env, ADMIN), client_for(env, PEDRO)
    assert c.put("/api/lab/capacity", json={"instancias": 2, "vcpus": 3, "memoria_mb": 1024}).status_code == 403
    assert a.put("/api/lab/capacity", json={"instancias": 2, "vcpus": 3, "memoria_mb": "x"}).status_code == 400
    r = a.put("/api/lab/capacity", json={"instancias": 2, "vcpus": 3, "memoria_mb": 1024})
    assert r.status_code == 200 and r.json["anterior"]["memoria_mb"] == 5120
    assert create(c).json["erro"] == "capacidade_insuficiente"
    a.put("/api/lab/capacity", json={"instancias": 2, "vcpus": 3, "memoria_mb": 5120})
    assert create(c).status_code == 202
