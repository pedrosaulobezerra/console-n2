#!/bin/bash
# Instala o commit 2 do Gateway de APIs (controlador, chaves, cota global, modo degradado).
# Pre-requisito: commit 1 instalado. Uso: cd /opt/console-n2 && sudo bash gateway/instalar_gw_c2.sh
# Idempotente. Para no primeiro erro e diz onde parou.
set -euo pipefail
REPO=/opt/console-n2
ETC=/etc/console-gw
LIB=/usr/local/lib/console-gw

passo() { echo; echo "==> $*"; }
falha() { echo "ABORTADO: $*"; exit 1; }
trap 'echo "ABORTADO na linha $LINENO (comando: $BASH_COMMAND)"' ERR

[ "$(id -u)" = 0 ] || falha "rode com sudo"
[ "$(pwd)" = "$REPO" ] || falha "rode dentro de $REPO"
for f in gateway/ctl/console_gw_ctl.py gateway/render_nginx.py gateway/gw_aplicar.py gateway/gw_chaves.py \
         gateway/gw.js gateway/systemd/console-gw-ctl.service gateway/systemd/console-gw@.service; do
    [ -f "$f" ] || falha "falta $f (o pacote foi aberto em $REPO?)"
done

passo "1. Pre-requisitos"
[ -f /usr/lib/nginx/modules/ngx_http_js_module.so ] || falha "modulo njs ausente: sudo apt-get install -y libnginx-mod-http-js"
[ -f "$ETC/a/nginx.conf" ] && [ -f "$ETC/publico/ca.crt" ] || falha "commit 1 nao instalado (falta $ETC/a/nginx.conf)"
uso="$(ss -ltnpH 'sport = :9200')"
case "$uso" in ""|*python3*) ;; *) falha "porta 9200 ocupada: $uso" ;; esac
echo ok

passo "2. Usuario tecnico gwctl (sem shell, sem home)"
id gwctl >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin gwctl
id gwctl

passo "3. Programas"
install -o root -g root -m 644 gateway/ctl/console_gw_ctl.py gateway/render_nginx.py gateway/gw_aplicar.py "$LIB/"
install -o root -g root -m 755 gateway/gw_chaves.py /usr/local/sbin/console-gw-chaves
install -o root -g root -m 644 gateway/gw.js "$ETC/gw.js"
python3 -m py_compile "$LIB/console_gw_ctl.py" "$LIB/render_nginx.py" "$LIB/gw_aplicar.py" /usr/local/sbin/console-gw-chaves
ls -l "$LIB" /usr/local/sbin/console-gw-chaves "$ETC/gw.js"

passo "4. Unidades systemd"
install -o root -g root -m 644 gateway/systemd/console-gw-ctl.service gateway/systemd/console-gw@.service /etc/systemd/system/
systemctl daemon-reload

passo "5. Primeira configuracao (planos padrao, sem clientes, politica local_dividido)"
console-gw-chaves aplicar
ls -l "$ETC/consumidores.json" "$ETC/gestao.json"

passo "6. Controlador"
systemctl enable console-gw-ctl
systemctl restart console-gw-ctl
sleep 1
systemctl is-active console-gw-ctl
console-gw-chaves aplicar      # agora com o controlador ativo: confere a versao nos 3 componentes

passo "7. Conferencia rapida"
console-gw-chaves listar
for p in 8443 8444; do curl -s --cacert "$ETC/publico/ca.crt" "https://192.168.100.10:$p/gw/health"; echo; done
echo -n "sem chave -> "; curl -s --cacert "$ETC/publico/ca.crt" -o /dev/null -w '%{http_code}\n' https://192.168.100.10:8443/v1/eco
trap - ERR
echo; echo "INSTALADO (commit 2). Proximos: T-GW-02, T-GW-03, T-GW-07, T-GW-08"
