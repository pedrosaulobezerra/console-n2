#!/usr/bin/env bash
# T-DHCP-EXEC: executor console-dhcp-apply (aplica config valida; recusa interface indevida e sintaxe invalida).
# Uso: sudo VERSAO=$(git rev-parse --short HEAD) bash tests/dhcp_apply_integration.sh | tee evidencias/T-DHCP-EXEC.txt
set -u
CONF=/etc/kea/kea-dhcp4.conf; STG=/var/lib/console-n2/staging; EXEC=/usr/local/sbin/console-dhcp-apply
ID=$(date +%s); falhas=0
ok()   { echo "PASS  $1"; }
erro() { echo "FAIL  $1"; falhas=$((falhas+1)); }
hash() { sha256sum "$CONF" | cut -d' ' -f1; }

echo "# T-DHCP-EXEC - executor de DHCP"
echo "data: $(date -Is) | versao: ${VERSAO:-desconhecida} | servidor: Debian 192.168.100.10"
antes=$(hash)

# a) configuracao valida (a atual) e aplicada, e o Kea confirma
cp "$CONF" $STG/dhcp-$ID.json
saida=$($EXEC $ID); rc=$?; echo "$saida"
{ [ $rc -eq 0 ] && systemctl is-active --quiet kea-dhcp4-server; } \
  && ok "T-DHCP-EXEC-a configuracao valida aplicada e confirmada" || erro "T-DHCP-EXEC-a aplicacao"

# b) interface fora da rede interna: recusada, configuracao intacta
id2=$((ID+1))
python3 - "$id2" <<'PY'
import json, sys
c = json.load(open("/etc/kea/kea-dhcp4.conf"))
c["Dhcp4"]["interfaces-config"]["interfaces"] = ["enp0s3"]
json.dump(c, open(f"/var/lib/console-n2/staging/dhcp-{sys.argv[1]}.json", "w"))
PY
saida=$($EXEC $id2); rc=$?; echo "$saida"
{ [ $rc -ne 0 ] && [ "$(hash)" = "$antes" ] && systemctl is-active --quiet kea-dhcp4-server; } \
  && ok "T-DHCP-EXEC-b interface indevida recusada, configuracao intacta" || erro "T-DHCP-EXEC-b interface"

# c) sintaxe invalida para o Kea: recusada na validacao, configuracao intacta
id3=$((ID+2))
python3 - "$id3" <<'PY'
import json, sys
c = json.load(open("/etc/kea/kea-dhcp4.conf"))
c["Dhcp4"]["subnet4"][0]["pools"] = [{"pool": "isto-nao-e-um-pool"}]
json.dump(c, open(f"/var/lib/console-n2/staging/dhcp-{sys.argv[1]}.json", "w"))
PY
saida=$($EXEC $id3); rc=$?; echo "$saida"
{ [ $rc -ne 0 ] && echo "$saida" | grep -q '"etapa": "validacao"' && [ "$(hash)" = "$antes" ] \
  && systemctl is-active --quiet kea-dhcp4-server; } \
  && ok "T-DHCP-EXEC-c sintaxe invalida recusada pelo Kea, configuracao intacta" || erro "T-DHCP-EXEC-c sintaxe"

rm -f $STG/dhcp-$ID.json $STG/dhcp-$id2.json $STG/dhcp-$id3.json
echo
[ $falhas -eq 0 ] && echo "RESULTADO: todos os testes passaram" || echo "RESULTADO: $falhas falha(s)"
exit $falhas
