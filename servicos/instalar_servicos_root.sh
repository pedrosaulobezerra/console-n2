#!/bin/bash
# Parte root do modulo de servicos: instala o executor console-svc e autoriza SO ele no sudoers do consolesvc.
# Uso (Debian):  sudo bash servicos/instalar_servicos_root.sh            (instala; idempotente)
#                sudo bash servicos/instalar_servicos_root.sh --desfazer (remove executor e a linha do sudoers)
set -euo pipefail
REPO=/opt/console-n2
EXE=/usr/local/sbin/console-svc
SUD=/etc/sudoers.d/console-n2
LINHA="consolesvc ALL=(root) NOPASSWD: $EXE"
[ "$(id -u)" = 0 ] || { echo "rode com sudo"; exit 1; }

if [ "${1:-}" = "--desfazer" ]; then
  if grep -qxF "$LINHA" "$SUD"; then
    cp -p "$SUD" "$SUD.bak-svc-desfazer"
    grep -vxF "$LINHA" "$SUD" > /tmp/sudoers.svc.$$ && visudo -cf /tmp/sudoers.svc.$$ >/dev/null
    install -m 0440 -o root -g root /tmp/sudoers.svc.$$ "$SUD"; rm -f /tmp/sudoers.svc.$$
  fi
  rm -f "$EXE"; rm -rf /var/lib/console-n2/keys/console-ssh; systemctl stop console-ssh-recupera.timer 2>/dev/null || true
  echo "DESFEITO: executor removido e sudoers sem a linha do console-svc"; exit 0
fi

python3 -I -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$REPO/infra/sbin/console-svc"
install -m 0755 -o root -g root "$REPO/infra/sbin/console-svc" "$EXE"
install -d -m 0700 -o root -g root /var/lib/console-n2/backups/svc
echo "executor: $(ls -l $EXE)"

if grep -qxF "$LINHA" "$SUD"; then
  echo "sudoers: linha ja existe"
else
  cp -p "$SUD" "$SUD.bak-svc"
  { cat "$SUD"; echo "$LINHA"; } > /tmp/sudoers.svc.$$
  visudo -cf /tmp/sudoers.svc.$$ >/dev/null || { echo "ABORTADO: visudo recusou; sudoers intocado"; rm -f /tmp/sudoers.svc.$$; exit 1; }
  install -m 0440 -o root -g root /tmp/sudoers.svc.$$ "$SUD"; rm -f /tmp/sudoers.svc.$$
  echo "sudoers: linha acrescentada (backup $SUD.bak-svc)"
fi
visudo -cf "$SUD" >/dev/null && echo "sudoers: visudo OK"
# chave SSH do console legivel so pelo consolesvc (a original fica com o pedro) + known_hosts das chaves de host locais
KD=/var/lib/console-n2/keys/console-ssh
install -d -m 0700 -o consolesvc -g consolesvc "$KD"
install -m 0600 -o consolesvc -g consolesvc "$REPO/ssh_keys/id_console" "$KD/id_console"
install -m 0644 -o consolesvc -g consolesvc "$REPO/ssh_keys/id_console.pub" "$KD/id_console.pub"
: > /tmp/kh.svc.$$
for t in ed25519 ecdsa; do f=/etc/ssh/ssh_host_${t}_key.pub; [ -f "$f" ] && echo "127.0.0.1 $(cut -d' ' -f1,2 "$f")" >> /tmp/kh.svc.$$; done
install -m 0644 -o consolesvc -g consolesvc /tmp/kh.svc.$$ "$KD/known_hosts"; rm -f /tmp/kh.svc.$$
echo "chave: $(ls -l $KD/id_console)"; echo "known_hosts: $(wc -l < $KD/known_hosts) chave(s) de host"
echo "ssh por chave como consolesvc: $(sudo -u consolesvc ssh -i $KD/id_console -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$KD/known_hosts -o ConnectTimeout=5 -o LogLevel=ERROR pedro@127.0.0.1 hostname 2>&1)"
# copia sanitizada do sudoers real para o repositorio (so nomes de comandos, sem segredos)
install -m 0644 -o pedro -g pedro "$SUD" "$REPO/infra/sudoers/console-n2"
echo "teste: $(sudo -u consolesvc sudo -n $EXE config ssh ler)"
