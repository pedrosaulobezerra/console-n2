#!/usr/bin/env bash
# T-DHCP-API: API de DHCP do console (concessoes, reservas, recusas, restauracao, config e logs).
# Uso: VERSAO=$(git rev-parse --short HEAD) bash tests/dhcp_api_integration.sh | tee evidencias/T-DHCP-API.txt
set -u
B=http://127.0.0.1:5000; JA=/tmp/jar-dhcp-admin; JL=/tmp/jar-dhcp-leitor; falhas=0
M=08:00:27:aa:bb:01
ok()   { echo "PASS  $1"; }
erro() { echo "FAIL  $1"; falhas=$((falhas+1)); }
login(){ read -rsp "Senha do $1: " P; echo >&2; T=$(curl -s -c "$2" $B/login | sed -n 's/.*name="csrf_token" value="\([^"]*\)".*/\1/p'); curl -s -b "$2" -c "$2" -o /dev/null -d "username=$1" --data-urlencode "password=$P" --data-urlencode "csrf_token=$T" $B/login; unset P T; }  # seguranca
tok(){ curl -s -b "$1" $B/api/sessao | python3 -c 'import sys,json; print(json.load(sys.stdin).get("csrf",""))'; }
req()  { R=$(curl -s -b "$1" -X "$2" -H "X-CSRF-Token: $(tok "$1")" -H 'Content-Type: application/json' ${4:+-d "$4"} -w '\n%{http_code}' "$B$3")
         COD=${R##*$'\n'}; CORPO=${R%$'\n'*}; echo "$2 $3 -> $COD ${CORPO:0:300}"; }
py()   { python3 -c "import json,sys; d=json.loads(sys.argv[1]); print($1)" "$CORPO" 2>/dev/null; }
rid()  { req $JA GET /api/dhcp/reservations >/dev/null; py "[r['id'] for r in d['itens'] if r['mac']=='$1'][0]"; }

login admin $JA; login leitor $JL
echo "# T-DHCP-API - $(date -Is) - versao ${VERSAO:-desconhecida}"

req $JA GET /api/dhcp/status
[ "$COD" = 200 ] && [ "$(py "d['servico']['estado']")" = "ativo" ] && [ "$(py "d['servico']['udp_67_no_servidor']")" = "True" ] \
  && ok "a) Kea ativo e escutando em 192.168.100.10:67" || erro "a) status"

req $JA GET /api/dhcp/leases
[ "$COD" = 200 ] && ok "b) concessoes reais lidas do Kea por comando restrito" || erro "b) concessoes"

req $JA POST /api/dhcp/reservations "{\"mac\":\"$M\",\"ip\":\"192.168.100.31\",\"hostname\":\"labtest\"}"
[ "$COD" = 201 ] && [ "$(py "d['estado']")" = "concluida" ] && ok "c) reserva criada e Kea reiniciado com a nova configuracao" || erro "c) criacao"
req $JA GET /api/dhcp/config
[ "$(py "'$M' in d['conteudo']")" = "True" ] && ok "c2) reserva presente na configuracao aplicada" || erro "c2) config"

req $JA POST /api/dhcp/reservations "{\"mac\":\"$M\",\"ip\":\"192.168.100.33\"}"
[ "$COD" = 409 ] && ok "d) MAC duplicado recusado" || erro "d) mac duplicado"
req $JA POST /api/dhcp/reservations '{"mac":"08:00:27:aa:bb:02","ip":"192.168.100.31"}'
[ "$COD" = 409 ] && ok "e) IP duplicado recusado" || erro "e) ip duplicado"
req $JA POST /api/dhcp/reservations '{"mac":"08:00:27:aa:bb:03","ip":"192.168.100.120"}'
[ "$COD" = 422 ] && ok "f) IP dentro da faixa dinamica recusado" || erro "f) faixa"
req $JA POST /api/dhcp/reservations '{"mac":"08:00:27:aa:bb:03","ip":"10.0.0.5"}'
[ "$COD" = 422 ] && ok "g) IP fora da sub-rede recusado" || erro "g) sub-rede"
req $JA POST /api/dhcp/reservations '{"mac":"01:00:5e:00:00:01","ip":"192.168.100.34"}'
[ "$COD" = 422 ] && ok "h) MAC multicast recusado" || erro "h) mac multicast"
req $JA POST /api/dhcp/reservations '{"mac":"08:00:27:aa:bb:03","ip":"192.168.100.10"}'
[ "$COD" = 422 ] && ok "i) IP da infraestrutura recusado" || erro "i) infra"
req $JL POST /api/dhcp/reservations '{"mac":"08:00:27:aa:bb:04","ip":"192.168.100.35"}'
[ "$COD" = 403 ] && ok "j) leitor nao cria reservas (403)" || erro "j) leitor"

ID=$(rid $M)
req $JA PUT /api/dhcp/reservations/$ID '{"ip":"192.168.100.32"}'
[ "$COD" = 200 ] && ok "k) reserva alterada" || erro "k) alteracao"
req $JA GET /api/dhcp/config
[ "$(py "'192.168.100.32' in d['conteudo']")" = "True" ] && ok "k2) novo IP na configuracao aplicada" || erro "k2) config"

req $JA DELETE /api/dhcp/reservations/$ID
[ "$COD" = 200 ] && ok "l) reserva removida" || erro "l) remocao"

req $JA GET /api/dhcp/versions
VER=$(py "[v['versao'] for v in d['itens'] if v['nota']=='criar reserva $M'][0]")
req $JA POST /api/dhcp/restore "{\"versao\":$VER}"
[ "$COD" = 200 ] && [ -n "$(rid $M)" ] && ok "m) versao $VER restaurada (reserva de volta)" || erro "m) restauracao"

req $JA GET "/api/dhcp/logs?filtro=DHCP4_CONFIG_COMPLETE&por_pagina=2"
[ "$(py "d['total']>=1")" = "True" ] && ok "n) log do Kea com filtro e paginacao" || erro "n) logs"

req $JA GET /api/dhcp/reservations
[ "$(py "[r for r in d['itens'] if r['mac']=='08:00:27:39:31:b3' and r['ip']=='192.168.100.20']!=[]")" = "True" ] \
  && ok "o) reserva do Ubuntu preservada" || erro "o) ubuntu"

ID=$(rid $M); req $JA DELETE /api/dhcp/reservations/$ID   # limpeza
echo; [ $falhas -eq 0 ] && echo "RESULTADO: todos os testes passaram" || echo "RESULTADO: $falhas falha(s)"
exit $falhas
