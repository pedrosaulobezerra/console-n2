#!/bin/bash
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "rode com sudo"; exit 1; }
cat > /etc/systemd/system/lab-hostkeys.service <<'EOS'
[Unit]
DefaultDependencies=no
After=local-fs.target
Before=ssh.service ssh.socket sockets.target
ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key
[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
[Install]
RequiredBy=ssh.socket ssh.service
EOS
systemctl daemon-reload
systemctl reenable lab-hostkeys.service
systemd-analyze verify /etc/systemd/system/lab-hostkeys.service ssh.socket || true
rm -f /etc/ssh/ssh_host_*
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id /var/lib/lab/personalizado
journalctl --rotate >/dev/null 2>&1 || true
journalctl --vacuum-time=1s >/dev/null 2>&1 || true
find /var/log -type f -exec truncate -s 0 {} + 2>/dev/null || true
rm -f /root/.bash_history /home/*/.bash_history
echo "BASE-V4 PRONTA PARA DESLIGAR"