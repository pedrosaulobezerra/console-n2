#!/usr/bin/env python3
"""console-gw-chaves: ferramenta de TESTE/EMERGENCIA para clientes, planos e politica do gateway.

Desde o commit 3 a gestao oficial e a aba "Gateway" do console (banco + executor). Roda como root.

  console-gw-chaves listar
  console-gw-chaves criar <nome> <plano> [--json]     mostra a chave UMA vez
  console-gw-chaves revogar <nome>
  console-gw-chaves politica local_dividido|fechado|local_cheio
  console-gw-chaves aplicar                          reaplica a configuracao atual
  console-gw-chaves estado                           contadores do controlador

Estado de gestao: /etc/console-gw/gestao.json (root 600; so hashes, nunca a chave).
"""
import hashlib
import json
import os
import secrets
import sys
import urllib.request
from datetime import datetime

sys.path.insert(0, "/usr/local/lib/console-gw")
import gw_aplicar  # noqa: E402
import render_nginx as rn  # noqa: E402

GESTAO = os.environ.get("GW_GESTAO", "/etc/console-gw/gestao.json")


def agora():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def carregar():
    try:
        with open(GESTAO, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"versao": "g0", "politica": "local_dividido", "planos": rn.PLANOS_PADRAO, "consumidores": []}


def salvar(g):
    tmp = GESTAO + ".novo"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(g, f, ensure_ascii=False, indent=1)
    os.replace(tmp, GESTAO)


def proxima_versao(g):
    n = int("".join(ch for ch in str(g.get("versao", "g0")) if ch.isdigit()) or 0) + 1
    return f"g{n}"


def aplicar(g, anterior):
    g["versao"] = proxima_versao(anterior)
    try:
        gw_aplicar.aplicar(g, log=lambda s: print("  " + s, file=sys.stderr))
    except (gw_aplicar.FalhaAplicacao, ValueError) as e:
        print(f"ERRO: {e}", file=sys.stderr)
        sys.exit(2)
    salvar(g)
    print(f"  aplicada a versao {g['versao']}", file=sys.stderr)


def main():
    if os.geteuid() != 0:
        sys.exit("rode com sudo")
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    g = carregar()
    anterior = json.loads(json.dumps(g))
    cmd = a[0]
    if cmd in ("criar", "revogar", "politica", "aplicar") and g.get("origem") == "console":
        print("AVISO: a configuracao e gerida pelo console (aba Gateway). Mudancas feitas aqui valem ate a "
              "proxima aplicacao pelo console; use so para testes.", file=sys.stderr)
    if cmd == "listar":
        print(f"versao {g['versao']}  politica {g['politica']}")
        for n, p in g["planos"].items():
            print(f"  plano {n:12s} taxa={p['taxa']}/s rajada={p['rajada']} dia={p['dia']}")
        for c in g["consumidores"]:
            est = "ativa" if c.get("ativa", True) else f"revogada em {c.get('revogada_em')}"
            print(f"  cliente {c['nome']:20s} plano={c['plano']:11s} chave=gw_{c['prefixo']}_... {est}")
    elif cmd == "criar" and len(a) >= 3:
        nome, plano = a[1], a[2]
        if not rn.NOME_RE.match(nome):
            sys.exit("nome invalido: use minusculas, numeros e hifen (2 a 31), comecando por letra")
        if plano not in g["planos"]:
            sys.exit(f"plano inexistente: {plano}")
        if any(c["nome"] == nome and c.get("ativa", True) for c in g["consumidores"]):
            sys.exit(f"ja existe cliente ativo com o nome {nome}")
        prefixo = secrets.token_hex(4)
        chave = f"gw_{prefixo}_{secrets.token_hex(16)}"
        g["consumidores"] = [c for c in g["consumidores"] if c["nome"] != nome]
        g["consumidores"].append({"nome": nome, "plano": plano, "prefixo": prefixo,
                                  "hash": hashlib.sha256(chave.encode()).hexdigest(),
                                  "ativa": True, "criada_em": agora()})
        aplicar(g, anterior)
        if "--json" in a:
            print(json.dumps({"nome": nome, "plano": plano, "prefixo": prefixo, "chave": chave}))
        else:
            print(f"cliente {nome} (plano {plano}). Chave (aparece so agora, guarde): {chave}")
    elif cmd == "revogar" and len(a) == 2:
        alvo = [c for c in g["consumidores"] if c["nome"] == a[1] and c.get("ativa", True)]
        if not alvo:
            sys.exit(f"cliente ativo nao encontrado: {a[1]}")
        alvo[0]["ativa"], alvo[0]["revogada_em"] = False, agora()
        aplicar(g, anterior)
        print(f"cliente {a[1]} revogado")
    elif cmd == "politica" and len(a) == 2:
        if a[1] not in rn.POLITICAS:
            sys.exit(f"politica deve ser uma de {rn.POLITICAS}")
        g["politica"] = a[1]
        aplicar(g, anterior)
        print(f"politica de falha do controlador: {a[1]}")
    elif cmd == "aplicar":
        aplicar(g, anterior)
    elif cmd == "estado":
        try:
            with urllib.request.urlopen(f"http://{rn.CONTROLADOR}/estado", timeout=3) as f:
                print(json.dumps(json.load(f), ensure_ascii=False, indent=1))
        except OSError:
            sys.exit("controlador indisponivel (parado ou ainda subindo: espere 1 s e tente de novo)")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
