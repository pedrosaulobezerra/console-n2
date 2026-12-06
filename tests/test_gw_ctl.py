"""Testes do controlador (cota global): balde, cota diaria, chaves, persistencia. Relogio simulado."""
import hashlib
import importlib.util
import os
from datetime import date

_p = os.path.join(os.path.dirname(__file__), "..", "gateway", "ctl", "console_gw_ctl.py")
_spec = importlib.util.spec_from_file_location("console_gw_ctl", _p)
ctl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ctl)

CHAVE = "gw_12345678_" + "a" * 32
PLANOS = {"padrao": {"taxa": 10, "rajada": 20, "dia": 50000}, "demo": {"taxa": 10, "rajada": 10, "dia": 100}}


class Relogio:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def novo(plano="padrao", hoje=lambda: date(2026, 12, 6)):
    r = Relogio()
    c = ctl.Controlador(relogio=r, hoje=hoje)
    c.carregar({"versao": "g1", "planos": PLANOS,
                "consumidores": {hashlib.sha256(CHAVE.encode()).hexdigest(): {"nome": "app", "plano": plano}}})
    return c, r


def test_chave_ausente_invalida_e_valida():
    c, _ = novo()
    assert c.decidir(None)[:2] == (401, "sem_chave")
    assert c.decidir("gw_x")[:2] == (401, "chave_invalida")
    assert c.decidir("x" * 500)[:2] == (401, "chave_invalida")
    st, motivo, cli, plano, resto = c.decidir(CHAVE, "a")
    assert (st, cli, plano, resto) == (204, "app", "padrao", 49999)


def test_rajada_e_taxa_globais_somando_replicas():
    c, r = novo()
    aceitas = sum(c.decidir(CHAVE, "a" if i % 2 else "b")[0] == 204 for i in range(40))
    assert aceitas == 20                                  # rajada inteira, nao 20 por replica
    assert c.decidir(CHAVE, "a")[:2] == (403, "taxa")
    r.t += 1.0                                            # 1 s depois: +10 fichas
    assert sum(c.decidir(CHAVE, "b")[0] == 204 for _ in range(15)) == 10
    est = c.estado()
    assert est["por_replica"]["a"]["aceitas"] + est["por_replica"]["b"]["aceitas"] == 30


def test_taxa_sustentada_de_10_por_s():
    c, r = novo()
    for _ in range(25):
        c.decidir(CHAVE)                                  # esvazia a rajada
    aceitas = 0
    for _ in range(200):                                  # 20 req/s por 10 s
        r.t += 0.05
        aceitas += c.decidir(CHAVE)[0] == 204
    assert 99 <= aceitas <= 101


def test_cota_diaria_e_virada_do_dia():
    dia = {"d": date(2026, 12, 6)}
    c, r = novo("demo", hoje=lambda: dia["d"])
    ok = 0
    for _ in range(150):
        r.t += 0.2                                        # 5 req/s: so a cota diaria limita
        ok += c.decidir(CHAVE)[0] == 204
    assert ok == 100
    assert c.decidir(CHAVE)[:2] == (403, "cota_diaria")
    dia["d"] = date(2026, 12, 7)
    r.t += 1
    assert c.decidir(CHAVE)[0] == 204


def test_persistencia_do_volume_diario():
    c, r = novo("demo")
    for _ in range(30):
        r.t += 0.2
        c.decidir(CHAVE)
    snap = c.instantaneo_uso()
    assert snap == {"dia": "2026-12-06", "uso": {"app": 30}}
    c2, _ = novo("demo")
    c2.restaurar_uso(snap)
    assert c2.estado()["clientes"]["app"]["dia_usado"] == 30
    c3, _ = novo("demo", hoje=lambda: date(2026, 12, 7))
    c3.restaurar_uso(snap)                                # outro dia: nao restaura
    assert c3.estado()["clientes"]["app"]["dia_usado"] == 0


def test_recarregar_nao_reabastece_balde_nem_aceita_hash_ruim():
    c, r = novo()
    for _ in range(20):
        c.decidir(CHAVE)
    c.carregar({"versao": "g2", "planos": PLANOS, "consumidores": {
        hashlib.sha256(CHAVE.encode()).hexdigest(): {"nome": "app", "plano": "padrao"},
        "zz" * 32: {"nome": "ruim", "plano": "padrao"}}})
    assert c.versao == "g2"
    assert c.decidir(CHAVE)[0] == 403                     # o mesmo balde vazio
    assert "ruim" not in c.estado()["clientes"]


def test_estado_nao_expoe_chave_nem_hash():
    c, _ = novo()
    c.decidir(CHAVE)
    txt = str(c.estado())
    assert CHAVE not in txt and hashlib.sha256(CHAVE.encode()).hexdigest() not in txt
