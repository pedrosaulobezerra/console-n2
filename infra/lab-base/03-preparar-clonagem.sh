#!/bin/bash
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "rode com sudo"; exit 1; }
install -d -m 755 /var/lib/lab
cat > /usr/local/sbin/lab-personalize <<'EOS'
#!/bin/bash
set -euo pipefail
umask 077
host="${1:-}"
[[ "$host" =~ ^[a-z][a-z0-9-]{1,30}$ ]] || { echo "hostname invalido" >&2; exit 2; }
IFS= read -r pass || true
[ "${#pass}" -ge 12 ] && [ "${#pass}" -le 64 ] || { echo "senha invalida (12 a 64)" >&2; exit 3; }
case "$pass" in *[!A-Za-z0-9@%+=_.-]*) echo "caracteres invalidos" >&2; exit 3;; esac
hostnamectl set-hostname "$host"
sed -i '/^127\.0\.1\.1/d' /etc/hosts
echo "127.0.1.1 $host" >> /etc/hosts
printf 'labadmin:%s\n' "$pass" | chpasswd
rm -f /etc/ssh/ssh_host_*; ssh-keygen -A
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$host" -keyout /etc/xrdp/key.pem -out /etc/xrdp/cert.pem
chown root:ssl-cert /etc/xrdp/key.pem; chmod 640 /etc/xrdp/key.pem
systemctl restart xrdp
date -u +%FT%TZ > /var/lib/lab/personalizado
echo OK
EOS
chown root:root /usr/local/sbin/lab-personalize; chmod 750 /usr/local/sbin/lab-personalize
cat > /etc/sudoers.d/lab-personalize <<'EOS'
labadmin ALL=(root) NOPASSWD: /usr/local/sbin/lab-personalize
EOS
chmod 440 /etc/sudoers.d/lab-personalize
visudo -cf /etc/sudoers.d/lab-personalize
touch /etc/cloud/cloud-init.disabled
apt-get clean
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id; ln -s /etc/machine-id /var/lib/dbus/machine-id
rm -f /etc/ssh/ssh_host_* /var/lib/lab/personalizado
journalctl --rotate >/dev/null 2>&1 || true
journalctl --vacuum-time=1s >/dev/null 2>&1 || true
find /var/log -type f -exec truncate -s 0 {} \;
rm -f /root/.bash_history /home/labadmin/.bash_history
echo "BASE PRONTA PARA DESLIGAR"