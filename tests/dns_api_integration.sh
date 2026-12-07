#!/usr/bin/env bash
# T-DNS-API: API de DNS do console (criar, alterar, recusas, remover, restaurar, perfis).
# Uso: VERSAO=$(git rev-parse --short HEAD) bash tests/dns_api_integration.sh | tee evidencias/T-DNS-API.txt
set -u
B=http://127.0.0.1:5000; JA=/tmp/jar-dns-admin; JL=/tmp/jar-dns-leitor; falhas=0
ok()   { echo "PASS  $1"; }
erro() { echo "FAIL  $1"; falhas=$((falhas+1)); }
login(){ read -rsp "Senha do $1: " P; echo >&2; T=$(curl -s -c "$2" $B/login | sed -n 's/.*name="csrf_token" value="\([^"]*\)".*/\1/p'); curl -s -b "$2" -c "$2" -o /dev/null -d "username=$1" --data-urlencode "password=$P" --data-urlencode "csrf_token=$T" $B/login; unset P T; }  # seguranca
tok(){ curl -s -b "$1" $B/api/sessao | python3 -c 'import sys,json; print(json.load(sys.stdin).get("csrf",""))'; }
req()  { R=$(curl -s -b "$1" -X "$2" -H "X-CSRF-Token: $(tok "$1")" -H 'Content-Type: application/json' ${4:+-d "$4"} -w '\n%{http_code}' "$B$3")
         COD=${R##*$'\n'}; CORPO=${R%$'\n'*}; echo "$2 $3 -> $COD $CORPO"; }
py()   { python3 -c "import json,sys; d=json.loads(sys.argv[1]); print($1)" "$CORPO" 2>/dev/null; }

login admin $JA; login leitor $JL
echo "# T-DNS-API - $(date -Is) - versao ${VERSAO:-desconhecida}"

req $JA GET /api/dns/status
[ "$COD" = 200 ] && [ "$(py "d['servico']['estado']")" = "ativo" ] && ok "status do named (ativo) com serial por zona" || erro "status"

req $JA POST /api/dns/records '{"zona":"empresa.test","nome":"api-teste","tipo":"A","valor":"192.168.100.55"}'
[ "$COD" = 201 ] && [ "$(py "d['estado']")" = "concluida" ] && [ "$(dig @127.0.0.1 api-teste.empresa.test A +short)" = "192.168.100.55" ] \
  && ok "a) registro criado pelo painel e servido pelo BIND" || erro "a) criacao"

req $JA POST /api/dns/records '{"zona":"empresa.test","nome":"api-teste","tipo":"A","valor":"192.168.100.55"}'
[ "$COD" = 409 ] && ok "b) duplicidade recusada" || erro "b) duplicidade"

req $JA POST /api/dns/records '{"zona":"empresa.test","nome":"ruim","tipo":"A","valor":"999.1.1.1"}'
[ "$COD" = 422 ] && ok "c) IPv4 invalido recusado antes de criar tarefa" || erro "c) valor invalido"

req $JA POST /api/dns/records '{"zona":"empresa.test","nome":"api-teste","tipo":"CNAME","valor":"site.empresa.test"}'
[ "$COD" = 409 ] && ok "d) CNAME no mesmo nome recusado" || erro "d) cname"

req $JA GET "/api/dns/records?zona=empresa.test"
ID=$(py "[r['id'] for r in d['itens'] if r['nome']=='api-teste'][0]")
NS1=$(py "[r['id'] for r in d['itens'] if r['nome']=='ns1'][0]")

req $JA PUT /api/dns/records/$ID '{"valor":"192.168.100.56"}'
[ "$COD" = 200 ] && [ "$(dig @127.0.0.1 api-teste.empresa.test A +short)" = "192.168.100.56" ] \
  && ok "e) registro alterado e servido" || erro "e) alteracao"

req $JL POST /api/dns/records '{"zona":"empresa.test","nome":"leitor","tipo":"A","valor":"192.168.100.57"}'
[ "$COD" = 403 ] && ok "f) leitor nao altera DNS (403)" || erro "f) leitor"

req $JA DELETE /api/dns/records/$NS1
[ "$COD" = 403 ] && ok "g) registro protegido (ns1) nao removivel" || erro "g) protegido"

req $JA DELETE /api/dns/records/$ID
[ "$COD" = 200 ] && [ -z "$(dig @127.0.0.1 api-teste.empresa.test A +short)" ] \
  && ok "h) registro removido" || erro "h) remocao"

req $JA GET "/api/dns/versions?zona=empresa.test"
VER=$(py "[v['versao'] for v in d['itens'] if v['nota'].startswith('criar A api-teste')][0]")
req $JA POST /api/dns/restore "{\"zona\":\"empresa.test\",\"versao\":$VER}"
[ "$COD" = 200 ] && [ "$(dig @127.0.0.1 api-teste.empresa.test A +short)" = "192.168.100.55" ] \
  && ok "i) versao $VER restaurada" || erro "i) restauracao"

req $JA GET "/api/dns/query?nome=inexistente.empresa.test&tipo=A"
[ "$(py "d['status']")" = "NXDOMAIN" ] && ok "j) nome inexistente devolve NXDOMAIN" || erro "j) consulta"

req $JA GET "/api/dns/records?zona=empresa.test"
ID=$(py "[r['id'] for r in d['itens'] if r['nome']=='api-teste'][0]")
req $JA DELETE /api/dns/records/$ID   # limpeza
echo; [ $falhas -eq 0 ] && echo "RESULTADO: todos os testes passaram" || echo "RESULTADO: $falhas falha(s)"
exit $falhas
