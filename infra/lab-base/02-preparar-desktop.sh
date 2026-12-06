set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends xorg xfce4 xfce4-terminal mousepad dbus-x11 adwaita-icon-theme xrdp xorgxrdp
echo "xfce4-session" > /etc/skel/.xsession
install -o labadmin -g labadmin -m 644 /etc/skel/.xsession /home/labadmin/.xsession
adduser xrdp ssl-cert
systemctl enable --now xrdp
echo "xrdp: $(systemctl is-active xrdp)"
ss -lnt | grep ':3389' || echo "AVISO: porta 3389 nao esta escutando"