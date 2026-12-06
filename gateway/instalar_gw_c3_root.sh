#!/bin/bash
# Commit 3 do Gateway de APIs: parte root (executor, leitor, sudoers) e reinicio do console.
# Uso: cd /opt/console-n2 && sudo bash gateway/instalar_gw_c3_root.sh
set -euo pipefail
REPO=/opt/console-n2
passo() { echo; echo "==> $*"; }
falha() { echo "ABORTADO: $*"; exit 1; }
trap 'echo "ABORTADO na linha $LINENO (comando: $BASH_COMMAND)"' ERR

[ "$(id -u)" = 0 ] || falha "rode com sudo"
[ "$(pwd)" = "$REPO" ] || falha "rode dentro de $REPO"
[ -f gateway/sbin/console-gw-apply ] && [ -f gateway/sbin/console-gw-read ] || falha "faltam gateway/sbin/console-gw-apply e console-gw-read"
grep -q "init_gw(app)" main.py || falha "rode antes: python3 gateway/instalar_gw_c3.py (sem sudo)"
[ -f /usr/local/lib/console-gw/gw_aplicar.py ] || falha "commit 2 nao instalado"

passo "1. Executor e leitor (root, /usr/local/sbin)"
install -o root -g root -m 755 gateway/sbin/console-gw-apply gateway/sbin/console-gw-read /usr/local/sbin/
install -o root -g root -m 644 gateway/render_nginx.py gateway/gw_aplicar.py /usr/local/lib/console-gw/
install -o root -g root -m 755 gateway/gw_chaves.py /usr/local/sbin/console-gw-chaves
ls -l /usr/local/sbin/console-gw-apply /usr/local/sbin/console-gw-read

passo "2. sudoers (so estes 2 comandos para o consolesvc)"
TMP=$(mktemp)
printf '%s\n' "# Gateway de APIs (console-n2): executor e leitor restritos" \
  "consolesvc ALL=(root) NOPASSWD: /usr/local/sbin/console-gw-apply, /usr/local/sbin/console-gw-read" > "$TMP"
visudo -cf "$TMP"
install -o root -g root -m 440 "$TMP" /etc/sudoers.d/console-gw
rm -f "$TMP"
visudo -c >/dev/null && echo "sudoers ok"
sudo -l -U consolesvc | grep -E "console-gw-(apply|read)"

passo "3. Leitor responde (como consolesvc)"
sudo -u consolesvc sudo -n /usr/local/sbin/console-gw-read metrics 60 | head -c 300; echo

passo "4. Reiniciar o console"
systemctl restart console-n2
sleep 4
systemctl is-active console-n2
journalctl -u console-n2 -n 30 --no-pager | grep -iE "traceback|error|gw" || true
trap - ERR
echo; echo "INSTALADO (commit 3). Abra a aba Gateway no painel e rode T-GW-04 e T-GW-05."
