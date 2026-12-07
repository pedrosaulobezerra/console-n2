#!/usr/bin/env python3
"""T-DHCP-02 - reserva x concessao com o cliente Ubuntu real (roteiro guiado: o script opera o console
e pede que voce rode 1 comando no Ubuntu e digite o IP que apareceu).

  C0  estado inicial: reserva 08:00:27:39:31:b3 -> 192.168.100.20 e concessao ativa do Ubuntu;
  C1  reserva alterada pelo console para .21 (tarefa concluida, Kea validou e reiniciou);
  C2  Ubuntu renova e recebe .21; a concessao no Kea confere;
  C3  reserva removida pelo console SEM renovar: a concessao .21 continua ativa (reserva != concessao);
  C4  reservar .21 para outro MAC enquanto a concessao esta ativa -> 409 (conflito), nada aplicado;
  C5  restaurar pelo console a versao anterior ao teste (Admin): reserva .20 de volta;
  C6  Ubuntu renova e volta a .20.

Uso (Debian, usuario pedro): cd /opt/console-n2 && ./venv/bin/python tests/T-DHCP-02-cliente.py
Antes: Ubuntu ligado, no perfil lab-dhcp (sudo nmcli con up lab-dhcp), com 192.168.100.20.
Se algo falhar no meio: aba DHCP -> Versoes -> restaurar a versao anotada no inicio (o script mostra o numero).
"""
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gw_cli import Evidencia  # noqa: E402
from lab_cli import BASE, Console  # noqa: E402

MAC = "08:00:27:39:31:b3"
IP_ORIG, IP_NOVO = "192.168.100.20", "192.168.100.21"
MAC_FALSO = "08:00:27:aa:bb:cc"
RENOVAR = "sudo nmcli con down lab-dhcp; sudo nmcli con up lab-dhcp; ip -br addr show enp0s3"
TS = datetime.now().strftime("%Y%m%d-%H%M%S")


def concessao(c, mac):
    itens = c.get("/api/dhcp/leases").json().get("itens", [])
    ativas = [i for i in itens if i.get("mac") == mac and i.get("situacao") == "ativa"]
    return ativas[-1] if ativas else None


def reserva(c, mac):
    return next((r for r in c.get("/api/dhcp/reservations").json().get("itens", []) if r["mac"] == mac), None)


def perguntar_ip(msg):
    print(f"\n  >>> No Ubuntu, rode:\n      {RENOVAR}" if msg else "")
    return input("  Digite o IP que aparece em enp0s3 (sem /24): ").strip()


def main():
    adm = Console("Admin")
    ev = Evidencia("T-DHCP-02", "Reserva x concessao com o cliente Ubuntu (alterar, renovar, remover, conflito, restaurar)", f"Console: {BASE}")
    v0 = adm.get("/api/dhcp/config").json().get("versao")
    r0, c0 = reserva(adm, MAC), concessao(adm, MAC)
    ev.log(f"Versao da configuracao no inicio: {v0} (restaure esta se o roteiro parar no meio)")
    ev.check("C0", r0 and r0["ip"] == IP_ORIG and c0 and c0["ip"] == IP_ORIG, "estado inicial: reserva e concessao do Ubuntu em .20",
             f"reserva={r0 and r0['ip']} concessao={c0 and c0['ip']}")
    if not r0:
        ev.log("Sem a reserva inicial nao da para seguir. Restaure a versao com a reserva .20 pela aba DHCP.")
        return ev.salvar()

    r = adm.put(f"/api/dhcp/reservations/{r0['id']}", {"mac": MAC, "ip": IP_NOVO, "hostname": r0.get("hostname") or "ubuntu"})
    j = r.json()
    ev.check("C1", r.status_code == 200 and j.get("estado") == "concluida", "reserva alterada para .21 pelo console",
             f"http={r.status_code} tarefa={j.get('tarefa')} estado={j.get('estado')}")

    ip = perguntar_ip(True)
    time.sleep(2)
    c = concessao(adm, MAC)
    ev.check("C2", ip == IP_NOVO and c and c["ip"] == IP_NOVO, "Ubuntu renovou e recebeu .21; concessao no Kea confere",
             f"Ubuntu={ip} Kea={c and c['ip']}")

    r = adm.delete(f"/api/dhcp/reservations/{r0['id']}", idem=f"tdhcp02-del-{TS}")
    time.sleep(1)
    c = concessao(adm, MAC)
    ev.check("C3", r.status_code == 200 and reserva(adm, MAC) is None and c and c["ip"] == IP_NOVO,
             "reserva removida sem renovar: a concessao .21 continua ativa (reserva != concessao)",
             f"http={r.status_code} concessao={c and c['ip']} expira={c and c.get('expira')}")

    r = adm.post("/api/dhcp/reservations", {"mac": MAC_FALSO, "ip": IP_NOVO, "hostname": "conflito"}, idem=f"tdhcp02-conf-{TS}")
    ev.check("C4", r.status_code == 409 and reserva(adm, MAC_FALSO) is None, "reservar .21 para outro MAC com concessao ativa -> 409",
             f"http={r.status_code} {r.json().get('error', '')[:90]}")

    r = adm.post("/api/dhcp/restore", {"versao": v0}, idem=f"tdhcp02-rest-{TS}", timeout=120)
    j = r.json()
    rv = reserva(adm, MAC)
    ev.check("C5", r.status_code == 200 and j.get("estado") == "concluida" and rv and rv["ip"] == IP_ORIG,
             f"versao {v0} restaurada pelo console: reserva .20 de volta", f"http={r.status_code} estado={j.get('estado')} reserva={rv and rv['ip']}")

    ip = perguntar_ip(True)
    time.sleep(2)
    c = concessao(adm, MAC)
    ev.check("C6", ip == IP_ORIG and c and c["ip"] == IP_ORIG, "Ubuntu renovou e voltou a .20", f"Ubuntu={ip} Kea={c and c['ip']}")
    ev.salvar()


if __name__ == "__main__":
    main()
