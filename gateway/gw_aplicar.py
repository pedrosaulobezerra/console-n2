"""Aplica a configuracao do Gateway de APIs com seguranca (roda como root).

Passos: valida (lista permitida, em render_nginx.normalizar) -> gera em pasta temporaria ->
nginx -t nas 2 replicas -> guarda os arquivos atuais -> troca atomica -> recarrega o controlador
(se ativo) e confere a versao -> reload escalonado (a, confere /gw/health; depois b) ->
se qualquer passo falhar, volta os arquivos anteriores e recarrega tudo (REVERTIDO).

Commit 2: usado pela ferramenta console-gw-chaves. Commit 3: pelo executor console-gw-apply.
"""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import tempfile
import time
import urllib.request

import render_nginx as rn

ETC = "/etc/console-gw"
CA = "/etc/console-gw/publico/ca.crt"
HOST_SAUDE = "192.168.100.10"
ARQUIVOS = ["a/nginx.conf", "b/nginx.conf", "consumidores.json"]


class FalhaAplicacao(Exception):
    pass


def _run(*args, timeout=30):
    return subprocess.run(list(args), capture_output=True, text=True, timeout=timeout)


def ativo(unidade: str) -> bool:
    return _run("systemctl", "is-active", unidade).stdout.strip() == "active"


def versao_replica(r: str) -> str | None:
    ctx = ssl.create_default_context(cafile=CA)
    try:
        with urllib.request.urlopen(f"https://{HOST_SAUDE}:{rn.REPLICAS[r]}/gw/health", context=ctx, timeout=2) as f:
            return json.load(f).get("versao")
    except (OSError, ValueError):
        return None


def versao_controlador() -> str | None:
    try:
        with urllib.request.urlopen(f"http://{rn.CONTROLADOR}/estado", timeout=2) as f:
            return json.load(f).get("versao")
    except (OSError, ValueError):
        return None


def workers_antigos_sairam(r: str, s=8.0) -> bool:
    """Depois do reload, espera os workers antigos (configuracao velha) terminarem.
    Sem isso, por alguns milissegundos um worker antigo ainda pode atender uma conexao nova."""
    try:
        with open(f"/run/console-gw-{r}.pid", encoding="ascii") as f:
            mestre = f.read().strip()
    except OSError:
        return False
    fim = time.monotonic() + s
    while time.monotonic() < fim:
        filhos = 0
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    with open(f"/proc/{d}/stat", encoding="ascii", errors="replace") as f:
                        if f.read().rsplit(")", 1)[1].split()[1] == mestre:
                            filhos += 1
                except (OSError, IndexError):
                    pass
        if filhos <= 1:                    # worker_processes 1
            return True
        time.sleep(0.1)
    return False


def _esperar(func, alvo, s=6.0):
    fim = time.monotonic() + s
    while time.monotonic() < fim:
        if func() == alvo:
            return True
        time.sleep(0.2)
    return False


def gerar(cfg: dict, pasta: str):
    os.makedirs(os.path.join(pasta, "a"), exist_ok=True)
    os.makedirs(os.path.join(pasta, "b"), exist_ok=True)
    for r in rn.REPLICAS:
        with open(os.path.join(pasta, r, "nginx.conf"), "w", encoding="utf-8") as f:
            f.write(rn.render(r, cfg))
    with open(os.path.join(pasta, "consumidores.json"), "w", encoding="utf-8") as f:
        f.write(rn.render_consumidores(cfg))


def _instalar(origem: str, destino: str, modo: int, grupo: str = "root"):
    tmp = destino + ".novo"
    shutil.copyfile(origem, tmp)
    os.chmod(tmp, modo)
    shutil.chown(tmp, "root", grupo)
    os.replace(tmp, destino)


def _modo(rel):
    return (0o640, "gwctl") if rel == "consumidores.json" else (0o640, "root")


def aplicar(cfg: dict, log=print) -> str:
    c = rn.normalizar(cfg)
    versao = c["versao"]
    with tempfile.TemporaryDirectory(prefix="gw-novo-") as novo, tempfile.TemporaryDirectory(prefix="gw-ant-") as ant:
        gerar(cfg, novo)
        for r in rn.REPLICAS:
            t = _run("nginx", "-t", "-q", "-c", os.path.join(novo, r, "nginx.conf"))
            if t.returncode != 0:
                raise FalhaAplicacao(f"nginx -t recusou a replica {r}: {t.stderr.strip()[:400]}")
        log(f"validado: nginx -t ok nas replicas a e b (versao {versao}, politica {c['politica']})")
        anteriores = {r: versao_replica(r) for r in rn.REPLICAS}   # para confirmar a reversao
        ctl_anterior = versao_controlador() if ativo("console-gw-ctl") else None
        guardados = []
        for rel in ARQUIVOS:
            atual = os.path.join(ETC, rel)
            if os.path.exists(atual):
                os.makedirs(os.path.dirname(os.path.join(ant, rel)), exist_ok=True)
                shutil.copy2(atual, os.path.join(ant, rel))
                guardados.append(rel)
        try:
            for rel in ARQUIVOS:
                _instalar(os.path.join(novo, rel), os.path.join(ETC, rel), *_modo(rel))
            if ativo("console-gw-ctl"):
                _run("systemctl", "reload", "console-gw-ctl")
                if not _esperar(versao_controlador, versao):
                    raise FalhaAplicacao("controlador nao confirmou a versao nova")
                log("controlador: versao nova carregada")
            else:
                log("AVISO: controlador parado; ele le a versao nova quando voltar")
            for r in rn.REPLICAS:          # reload escalonado
                rr = _run("systemctl", "reload", f"console-gw@{r}")
                if rr.returncode != 0 or not _esperar(lambda: versao_replica(r), versao):
                    raise FalhaAplicacao(f"replica {r} nao confirmou a versao nova {rr.stderr.strip()[:200]}")
                if not workers_antigos_sairam(r):
                    log(f"AVISO: replica {r} ainda tem worker antigo terminando conexoes")
                log(f"replica {r}: versao nova servindo")
        except Exception as e:
            log(f"FALHA: {e}. Revertendo...")
            for rel in guardados:
                _instalar(os.path.join(ant, rel), os.path.join(ETC, rel), *_modo(rel))
            if ativo("console-gw-ctl"):
                _run("systemctl", "reload", "console-gw-ctl")
                if ctl_anterior and not _esperar(versao_controlador, ctl_anterior):
                    log(f"AVISO: controlador nao confirmou a volta para {ctl_anterior}")
            for r in rn.REPLICAS:
                rr = _run("systemctl", "reload", f"console-gw@{r}")
                # so responde REVERTIDO depois que a replica serve de novo a versao anterior
                if rr.returncode == 0 and anteriores.get(r):
                    if _esperar(lambda: versao_replica(r), anteriores[r]) and workers_antigos_sairam(r):
                        log(f"replica {r}: de volta na versao {anteriores[r]}")
                    else:
                        log(f"AVISO: replica {r} nao confirmou a volta para {anteriores[r]}")
            raise FalhaAplicacao(f"REVERTIDO: {e}") from e
    return versao
