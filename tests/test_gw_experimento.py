"""pytest da analise do experimento: separar os passos no log pelas pausas e ligar ao resumo do Ubuntu."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gw_experimento as E  # noqa: E402


def reg(seg, cli="exp-ubuntu", rt=0.012, urt="0.010", st=200):
    m, s = divmod(seg, 60)
    return {"t": f"2026-12-12T10:{m:02d}:{s:02d}-03:00", "cli": cli, "uri": "/v1/eco", "rt": rt, "urt": urt,
            "st": st, "ctl": "0.001"}


def test_segmentos_pelas_pausas_e_ignora_outros_clientes():
    regs = [reg(0), reg(0)]                                  # conferencia inicial do gerador (2 req)
    regs += [reg(5 + i // 10) for i in range(100)]           # passo 1: 10 s
    regs += [reg(22 + i // 20) for i in range(200)]          # pausa de 7 s, passo 2: 10 s
    regs += [reg(23, cli="outro") for _ in range(50)]
    b = E.segmentos(regs, "exp-ubuntu")
    assert [len(x) for x in b] == [2, 100, 200]


def test_parear_pula_bloco_pequeno_e_calcula_custo():
    regs = [reg(0), reg(0)] + [reg(5 + i // 10) for i in range(100)] + [reg(22 + i // 20, rt=0.015) for i in range(200)]
    b = E.segmentos(regs, "exp-ubuntu")
    par = E.parear([{"enviadas": 100}, {"enviadas": 200}], b)
    assert [c["n"] for _, c in par] == [100, 200]
    assert par[0][1]["custo_p95_ms"] == 2.0 and par[1][1]["custo_p95_ms"] == 5.0


def test_urt_com_tentativa_repetida_soma_os_tempos():
    c = E.custo_bloco([(0, reg(0, rt=0.030, urt="0.010, 0.012"))])
    assert c["custo_p95_ms"] == 8.0


def test_parear_rodada_repetida_usa_o_bloco_mais_proximo_no_tempo():
    velho = [reg(5 + i // 10, rt=0.020) for i in range(100)]            # rodada antiga, mesma taxa
    novo = [reg(1800 + 5 + i // 10, rt=0.013) for i in range(100)]      # 30 min depois
    b = E.segmentos(velho + novo, "exp-ubuntu")
    passo = {"enviadas": 100, "inicio": "2026-12-12T10:30:04-03:00"}
    (_, c), = E.parear([passo], b)
    assert c["custo_p95_ms"] == 3.0                                      # do bloco novo, nao do velho
