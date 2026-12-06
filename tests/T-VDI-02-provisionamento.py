#!/usr/bin/env python3
"""T-VDI-02 - Provisionamento pelo console e prontidao verificada.

Prova: o operador solicita uma instancia; a admissao reserva capacidade e respeita a
idempotencia; o worker clona, liga, descobre o IP pelo MAC no Kea, personaliza e so
marca "disponivel" depois que a porta 3389 responde (ligada != pronta); os dados de
conexao so saem para o dono e so em "disponivel"; o consumo real do host aparece.
A instancia fica ligada no fim para o teste manual de RDP no Ubuntu (passo 2 do roteiro).

Uso (Debian):  cd /opt/console-n2 && ./venv/bin/python tests/T-VDI-02-provisionamento.py
"""
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lab_cli import Console, Evidencia, acompanhar, concessao_do_mac, ram_suficiente, tcp_aberta  # noqa: E402

PERFIL = os.environ.get("PERFIL", "pequeno")


def main():
    ev = Evidencia("T-VDI-02", "provisionamento pelo console e prontidao verificada")
    op = Console("operador")
    ev.log(f"Usuario   : {op.usuario} (papel {op.papel})   Perfil: {PERFIL}")
    ev.check("P0", op.papel in ("operador", "admin"), "usuario pode criar instancias", f"papel={op.papel}")

    st = op.get("/api/lab/status").json()
    ev.check("P1", st["agente"]["alcancavel"], "agente do host acessivel pelo console",
             f"versao={st['agente'].get('versao')} worker={st.get('worker')}")
    cat = op.get("/api/lab/catalog").json()
    img = cat["imagens"][0]
    ev.check("P2", bool(img.get("no_host") and img["no_host"].get("snapshot_presente")),
             "catalogo com imagem versionada presente no host", f"{img['codigo']} versao='{img['versao']}'")
    ev.check("P3", {p["nome"] for p in cat["perfis"]} >= {"pequeno", "medio"}, "dois perfis no catalogo",
             ", ".join(f"{p['nome']}={p['vcpus']}vCPU/{p['memoria_mb']}MiB" for p in cat["perfis"]))

    cap0 = op.get("/api/lab/capacity").json()
    ev.log(f"   antes: reservado={cap0['reservado']}  uso do usuario={cap0['uso_usuario']}  cota={cap0['cota']}")
    if cap0["consumido"]:
        ev.log(f"   antes: host RAM livre={cap0['consumido']['ram_livre_mb']} MB, "
               f"ligadas={cap0['consumido']['instancias_ligadas']}")

    ativas = [i for i in op.get("/api/lab/instances").json()["instancias"]]
    if ativas:
        ev.log(f"   Voce ja tem instancia(s) ativa(s): {[(i['id'], i['nome'], i['estado']) for i in ativas]}")
        ev.log("   Exclua pela aba Laboratorios (cota = 1) e rode de novo.")
        ev.salvar()
        sys.exit(1)
    if not ram_suficiente(op, PERFIL, ev):
        ev.salvar()
        sys.exit(1)

    chave = "t-vdi-02-" + uuid.uuid4().hex[:12]
    t_pedido = time.monotonic()
    r1 = op.post("/api/lab/instances", {"perfil": PERFIL}, idem=chave)
    if not ev.check("A1", r1.status_code == 202, "solicitacao aceita (202) e registrada como 'solicitada'",
                    f"HTTP {r1.status_code} {r1.json().get('erro', '')} {r1.json().get('mensagem', '')}"):
        ev.salvar()
        sys.exit(1)
    inst = r1.json()["instancia"]
    iid = inst["id"]
    ev.log(f"   instancia id={iid} nome={inst['nome']} estado={inst['estado']}")
    r2 = op.post("/api/lab/instances", {"perfil": PERFIL}, idem=chave)
    ev.check("A2", r2.status_code == 200 and r2.json()["instancia"]["id"] == iid,
             "repeticao com a mesma Idempotency-Key devolve a mesma instancia (200)", f"HTTP {r2.status_code}")
    cap1 = op.get("/api/lab/capacity").json()
    ev.check("A3", cap1["reservado"]["memoria_mb"] - cap0["reservado"]["memoria_mb"] == inst["memoria_mb"],
             "capacidade reservada na admissao (antes de criar a VM)",
             f"reservado {cap0['reservado']['memoria_mb']} -> {cap1['reservado']['memoria_mb']} MiB")
    rc = op.get(f"/api/lab/instances/{iid}/connection")
    ev.check("A4", rc.status_code == 409, "dados de conexao recusados antes de 'disponivel'",
             f"HTTP {rc.status_code} {rc.json().get('erro')}")

    ev.log("   acompanhamento (estado / etapa):")
    final, marcos = acompanhar(op, iid, ev)
    total = time.monotonic() - t_pedido
    ev.check("E1", final["estado"] == "disponivel", "instancia chegou a 'disponivel'",
             f"em {total:.0f} s" + (f" erro={final.get('erro')}" if final.get("erro") else ""))
    if final["estado"] != "disponivel":
        ev.salvar()
        sys.exit(1)
    det = op.get(f"/api/lab/instances/{iid}").json()
    evs = sorted(det["eventos"], key=lambda e: e["id"])
    from datetime import datetime as _dt
    momento = lambda e: _dt.fromisoformat(e["momento"].rstrip("Z"))
    e_ip = next((e for e in evs if e["tipo"] == "ip"), None)
    e_pers = next((e for e in evs if e["tipo"] == "personalizada"), None)
    e_disp = next((e for e in evs if e["tipo"] == "estado" and e["para"] == "disponivel"), None)
    ordem = bool(e_ip and e_pers and e_disp) and e_ip["id"] < e_pers["id"] < e_disp["id"]
    ev.check("E2", ordem and "3389" in (e_disp.get("detalhe") or ""),
             "sequencia registrada: IP no Kea -> personalizacao -> porta 3389 -> disponivel (ligada != pronta)",
             (e_disp or {}).get("detalhe", ""))
    if ordem:
        ev.log(f"   VM ligada com IP as {e_ip['momento']}; desktop pronto as {e_disp['momento']} -> "
               f"{(momento(e_disp) - momento(e_ip)).total_seconds():.0f} s entre ligada e pronta")
    ev.log("   linha do tempo: " + ", ".join(f"{k}={v}s" for k, v in marcos.items()))

    ip, mac = det["ip"], det["mac"]
    lease = concessao_do_mac(mac)
    ev.check("R1", bool(lease) and lease.get("ip") == ip, "IP da instancia confere com a concessao do Kea para o MAC",
             f"mac={mac} ip={ip} kea={lease and lease.get('ip')} situacao={lease and lease.get('situacao')}")
    ev.check("R2", tcp_aberta(ip), "porta TCP 3389 aberta (teste independente a partir do Debian)", f"{ip}:3389")
    ev.check("R3", any(e["tipo"] == "personalizada" for e in det["eventos"]), "personalizacao registrada",
             f"hostname={det['nome']}")

    cx = op.get(f"/api/lab/instances/{iid}/connection")
    j = cx.json() if cx.status_code == 200 else {}
    ev.check("C1", cx.status_code == 200 and j.get("porta") == 3389 and j.get("host") == ip and j.get("usuario"),
             "dono recebe protocolo, endereco, porta e usuario",
             f"{j.get('protocolo')}://{j.get('host')}:{j.get('porta')} usuario={j.get('usuario')} "
             f"senha=({len(j.get('senha', ''))} caracteres, nao registrada)")
    ev.check("C2", cx.headers.get("Cache-Control") == "no-store", "resposta com Cache-Control: no-store")
    lista = op.get("/api/lab/instances").text
    ev.check("C3", j.get("senha", "#") not in lista, "senha nao aparece na listagem")

    time.sleep(2)
    cap2 = op.get("/api/lab/capacity").json()
    k = cap2["consumido"]
    ev.check("M1", bool(k) and det["nome"] in (k.get("instancias_ligadas") or []),
             "metricas reais do host mostram a instancia ligada (consumido)",
             f"RAM livre {cap0['consumido'] and cap0['consumido']['ram_livre_mb']} -> {k and k['ram_livre_mb']} MB; "
             f"origem={k and k['origem']}; coletado_em={k and k['coletado_em']}")
    ev.log(f"   reservado agora={cap2['reservado']}  (reservado vem do banco; consumido vem do host)")
    ev.log("")
    ev.log(f"Proximo passo manual: no Ubuntu, Remmina RDP em {ip} com usuario {j.get('usuario')} e a senha")
    ev.log(f"copiada da aba Laboratorios (botao Conectar). Instancia id={iid} continua ligada para o T-VDI-03.")
    ev.salvar()


if __name__ == "__main__":
    main()
