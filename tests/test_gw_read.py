"""Testes do leitor de metricas do gateway (console-gw-read), com linhas de log conhecidas."""
import importlib.machinery
import importlib.util
import json
import os
from datetime import datetime, timedelta, timezone

_p = os.path.join(os.path.dirname(__file__), "..", "gateway", "sbin", "console-gw-read")
_loader = importlib.machinery.SourceFileLoader("console_gw_read", _p)
_spec = importlib.util.spec_from_loader("console_gw_read", _loader)
rd = importlib.util.module_from_spec(_spec)
_loader.exec_module(rd)

AGORA = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone(timedelta(hours=-3)))


def linha(seg_atras, replica="a", st=200, rt=0.010, urt="0.008", modo="normal", cli="app", uri="/v1/eco", ctl="0.001"):
    return {"t": (AGORA - timedelta(seconds=seg_atras)).isoformat(), "replica": replica, "uri": uri, "st": st,
            "rt": rt, "urt": urt, "modo": modo, "cli": cli, "ctl": ctl}


def test_percentis_custo_e_status():
    regs = [linha(i % 50, rt=(i + 1) / 1000, urt=str(i / 1000)) for i in range(100)]   # rt 1..100 ms, custo 1 ms
    regs += [linha(5, st=429), linha(5, st=401, cli=""), linha(5, st=502, urt="")]
    m = rd.agregar(regs, AGORA.timestamp(), 60)
    t = m["total"]
    assert t["requisicoes"] == 103 and t["status"] == {"2xx": 100, "401": 1, "429": 1, "5xx": 1, "outros": 0}
    assert t["latencia_ms"] == {"p50": 50.0, "p95": 95.0, "p99": 99.0}
    assert t["custo_gateway_ms"]["p50"] == 1.0
    assert t["taxa_erro_5xx_pct"] == round(100 / 103, 2)


def test_janela_replica_degradado_e_fora_de_v1():
    regs = [linha(10, "a"), linha(10, "b", modo="degradado"), linha(120, "a"), linha(1, uri="/gw/health")]
    m = rd.agregar(regs, AGORA.timestamp(), 60)
    assert m["a"]["requisicoes"] == 1 and m["b"]["requisicoes"] == 1 and m["total"]["requisicoes"] == 2
    assert m["b"]["degradado_pct"] == 100.0 and m["total"]["degradado_pct"] == 50.0


def test_upstream_com_duas_tentativas():
    m = rd.agregar([linha(1, rt=0.030, urt="0.010, 0.015")], AGORA.timestamp(), 60)
    assert m["total"]["custo_gateway_ms"]["p50"] == 5.0


def test_ler_cauda_ignora_linha_quebrada(tmp_path):
    f = tmp_path / "a.json"
    f.write_text(json.dumps(linha(1)) + "\n{quebrada\n" + json.dumps(linha(2)) + "\n")
    assert len(rd.ler_cauda(str(f))) == 2
