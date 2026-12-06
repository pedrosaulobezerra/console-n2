#!/bin/bash
# Commit 4 do Gateway de APIs: parte root.
#  1. API e controlador sem o atraso de ~40 ms (Nagle) e render_nginx com o painel na porta 443
#  2. reinicia as 2 instancias da API (uma de cada vez) e o controlador
#  3. regera a configuracao das replicas com a versao atual (mesmos planos/clientes) -> painel em HTTPS
#  4. reinicia o console, que passa a escutar so em 127.0.0.1:5000
#  5. confere: HTTPS 443 nos 2 IPs, porta 5000 fechada para a rede
# Uso: cd /opt/console-n2 && sudo bash gateway/instalar_gw_c4_root.sh
set -euo pipefail
REPO=/opt/console-n2
LIB=/usr/local/lib/console-gw
CA=/etc/console-gw/publico/ca.crt
passo() { echo; echo "==> $*"; }
falha() { echo "ABORTADO: $*"; exit 1; }
trap 'echo "ABORTADO na linha $LINENO (comando: $BASH_COMMAND)"' ERR

[ "$(id -u)" = 0 ] || falha "rode com sudo"
[ "$(pwd)" = "$REPO" ] || falha "rode dentro de $REPO"
grep -q "init_painel_https(app)" main.py || falha "rode antes: ./venv/bin/python gateway/instalar_gw_c4.py (sem sudo)"
[ -f "$LIB/gw_aplicar.py" ] && [ -f /etc/console-gw/gestao.json ] || falha "commits 2 e 3 nao instalados"
for f in gateway/render_nginx.py gateway/api/console_gw_api.py gateway/ctl/console_gw_ctl.py; do
  [ -f "$f" ] || falha "falta $f"
  python3 -m py_compile "$f"
done
OCUPADA="$(ss -ltnpH "( sport = :443 )" | grep -v '"nginx"' || true)"
if [ -n "$OCUPADA" ]; then
  echo "$OCUPADA"
  falha "a porta 443 esta ocupada por outro programa"
fi

passo "1. Instalar API, controlador e gerador de configuracao (backup em $LIB/*.bak-c4)"
for f in render_nginx.py console_gw_api.py console_gw_ctl.py; do
  if [ -f "$LIB/$f" ] && [ ! -f "$LIB/$f.bak-c4" ]; then cp -p "$LIB/$f" "$LIB/$f.bak-c4"; fi
done
install -o root -g root -m 644 gateway/render_nginx.py gateway/api/console_gw_api.py gateway/ctl/console_gw_ctl.py "$LIB/"
ls -l "$LIB"/render_nginx.py "$LIB"/console_gw_api.py "$LIB"/console_gw_ctl.py

passo "2. Reiniciar a API (uma instancia de cada vez) e o controlador"
for p in 9101 9102; do
  systemctl restart "console-gw-api@$p"; sleep 1
  systemctl is-active --quiet "console-gw-api@$p" || falha "console-gw-api@$p nao voltou"
  echo "console-gw-api@$p: active"
done
systemctl restart console-gw-ctl; sleep 1
systemctl is-active --quiet console-gw-ctl || falha "console-gw-ctl nao voltou"
echo "console-gw-ctl: active"

passo "3. Regerar a configuracao das replicas (mesma versao, agora com o painel na 443)"
python3 -I - <<'PY'
import json, sys
sys.path.insert(0, "/usr/local/lib/console-gw")
import gw_aplicar
cfg = json.load(open("/etc/console-gw/gestao.json", encoding="utf-8"))
gw_aplicar.aplicar(cfg, log=print)
PY
sleep 1
ss -ltnH "( sport = :443 )" | grep -q 192.168.56.10 || falha "nginx nao esta escutando na 443"
curl -s -o /dev/null -w "painel via HTTPS (console ainda no 0.0.0.0): HTTP %{http_code}\n" --cacert "$CA" https://192.168.56.10/login

passo "4. Reiniciar o console (passa a escutar so em 127.0.0.1:5000)"
systemctl restart console-n2
for i in $(seq 1 20); do ss -ltnH "( sport = :5000 )" | grep -q LISTEN && break; sleep 0.5; done
ss -ltnH "( sport = :5000 )"
systemctl is-active console-n2
journalctl -u console-n2 -n 20 --no-pager | grep -iE "traceback|error" || true

passo "5. Conferencia"
for ip in 192.168.56.10 192.168.100.10; do
  curl -s -o /dev/null -w "https://$ip/login -> HTTP %{http_code}\n" --cacert "$CA" "https://$ip/login"
done
curl -s -o /dev/null -w "http://127.0.0.1:5000/login -> HTTP %{http_code} (uso local dos testes)\n" http://127.0.0.1:5000/login
if curl -s -o /dev/null --max-time 2 http://192.168.56.10:5000/login; then
  falha "a porta 5000 ainda responde na rede (CONSOLE_BIND no /etc/console-n2.env?)"
fi
echo "http://192.168.56.10:5000 -> recusado (esperado)"
curl -s -I --cacert "$CA" https://192.168.56.10/login | grep -iE "^strict-transport|^x-frame|^x-content" || true
trap - ERR
echo; echo "INSTALADO (commit 4). Painel: https://192.168.56.10/ (Windows) e https://192.168.100.10/ (Ubuntu)."
