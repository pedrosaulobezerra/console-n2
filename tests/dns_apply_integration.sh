#!/usr/bin/env bash
# T-DNS-02: valida o executor console-dns-apply (sucesso, entrada invalida, serial, restauracao).
# Uso: sudo VERSAO=$(git rev-parse --short HEAD) bash tests/dns_apply_integration.sh | tee evidencias/T-DNS-02.txt
set -u
ZONA=empresa.test
ARQ=/etc/bind/zones/db.empresa.test
STG=/var/lib/console-n2/staging
EXEC=/usr/local/sbin/console-dns-apply
ID=$(date +%s)
falhas=0
ok()   { echo "PASS  $1"; }
erro() { echo "FAIL  $1"; falhas=$((falhas+1)); }

echo "# T-DNS-02 - executor de DNS"
echo "data: $(date -Is) | versao: ${VERSAO:-desconhecida} | servidor: Debian 192.168.100.10"
atual=$(dig @127.0.0.1 $ZONA SOA +short | awk '{print $3}')
original=$(mktemp); cp "$ARQ" "$original"
echo "serial inicial: $atual"; echo

# a) alteracao valida
n1=$((atual+1))
cp "$original" $STG/dns-$ID.zone
sed -i "s/$atual/$n1/" $STG/dns-$ID.zone
echo "teste-int IN A 192.168.100.77" >> $STG/dns-$ID.zone
saida=$($EXEC $ZONA $ID); echo "$saida"
[ "$(dig @127.0.0.1 teste-int.$ZONA A +short)" = "192.168.100.77" ] \
  && ok "T-DNS-02a registro novo servido pelo BIND" || erro "T-DNS-02a registro nao servido"

# b) entrada invalida
id2=$((ID+1)); n2=$((n1+1))
cp "$ARQ" $STG/dns-$id2.zone
sed -i "s/$n1/$n2/" $STG/dns-$id2.zone
echo "quebrado IN A 999.1.1.1" >> $STG/dns-$id2.zone
saida=$($EXEC $ZONA $id2); rc=$?; echo "$saida"
{ [ $rc -ne 0 ] && ! grep -q quebrado "$ARQ"; } \
  && ok "T-DNS-02b entrada invalida recusada, zona intacta" || erro "T-DNS-02b entrada invalida"

# c) serial que nao aumenta
id3=$((ID+2))
cp "$ARQ" $STG/dns-$id3.zone
echo "mesmo IN A 192.168.100.78" >> $STG/dns-$id3.zone
saida=$($EXEC $ZONA $id3); rc=$?; echo "$saida"
{ [ $rc -ne 0 ] && echo "$saida" | grep -q "serial precisa aumentar"; } \
  && ok "T-DNS-02c serial sem aumento recusado" || erro "T-DNS-02c serial"

# d) restauracao da versao anterior
id4=$((ID+3)); n4=$((n1+2))
cp "$original" $STG/dns-$id4.zone
sed -i "s/$atual/$n4/" $STG/dns-$id4.zone
saida=$($EXEC $ZONA $id4); rc=$?; echo "$saida"
{ [ $rc -eq 0 ] && dig @127.0.0.1 teste-int.$ZONA A | grep -q NXDOMAIN; } \
  && ok "T-DNS-02d versao anterior restaurada (NXDOMAIN)" || erro "T-DNS-02d restauracao"

rm -f "$original" $STG/dns-$ID.zone $STG/dns-$id2.zone $STG/dns-$id3.zone $STG/dns-$id4.zone
echo
[ $falhas -eq 0 ] && echo "RESULTADO: todos os testes passaram" || echo "RESULTADO: $falhas falha(s)"
exit $falhas
