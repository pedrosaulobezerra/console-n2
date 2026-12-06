#!/bin/bash
# Instala o commit 1 do Gateway de APIs (plano de dados) no Debian.
# Uso: cd /opt/console-n2 && sudo bash gateway/instalar_gw_c1.sh
# Idempotente: pode rodar de novo. Para no primeiro erro (set -e) e diz onde parou.
set -euo pipefail
REPO=/opt/console-n2
ETC=/etc/console-gw
CA_DIR=/root/console-gw-ca

passo() { echo; echo "==> $*"; }
falha() { echo "ABORTADO: $*"; exit 1; }
trap 'echo "ABORTADO na linha $LINENO (comando: $BASH_COMMAND)"' ERR

[ "$(id -u)" = 0 ] || falha "rode com sudo"
[ "$(pwd)" = "$REPO" ] || falha "rode dentro de $REPO"
for f in gateway/render_nginx.py gateway/api/console_gw_api.py gateway/systemd/console-gw@.service \
         gateway/systemd/console-gw-api@.service gateway/logrotate/console-gw; do
    [ -f "$f" ] || falha "falta $f (o pacote foi aberto em $REPO?)"
done

passo "1. Pre-requisitos"
command -v nginx >/dev/null || falha "nginx nao instalado (passo 3 do roteiro)"
systemctl is-enabled nginx >/dev/null 2>&1 && falha "o nginx.service padrao esta habilitado; rode: sudo systemctl disable --now nginx"
IPS="$(ip -4 -o addr show)"
case "$IPS" in *" 192.168.100.10/"*) ;; *) falha "192.168.100.10 nao esta configurado" ;; esac
case "$IPS" in *" 192.168.56.10/"*) ;; *) falha "192.168.56.10 nao esta configurado" ;; esac
for p in 8443 8444 9101 9102; do
    uso="$(ss -ltnpH "sport = :$p")"
    [ -z "$uso" ] && continue
    case "$uso" in *nginx*|*python3*) continue ;; esac   # ja e nosso (reinstalacao)
    falha "porta $p ocupada por outro programa: $uso"
done
echo "ok"

passo "2. Usuario tecnico gwapi (sem shell, sem home)"
id gwapi >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin gwapi
id gwapi

passo "3. Pastas"
install -d -o root -g root -m 755 "$ETC" "$ETC/a" "$ETC/b" "$ETC/publico" /usr/local/lib/console-gw
install -d -o root -g root -m 750 "$ETC/tls"
install -d -o root -g adm -m 750 /var/log/console-gw
install -d -o consolesvc -g gwapi -m 2750 /var/lib/console-gw
for r in a b; do install -d -o www-data -g root -m 700 /var/lib/console-gw/tmp-$r; done
install -d -o root -g root -m 700 "$CA_DIR"
ls -ld "$ETC" "$ETC/tls" /var/log/console-gw /var/lib/console-gw

passo "4. API de servicos"
install -o root -g root -m 644 gateway/api/console_gw_api.py /usr/local/lib/console-gw/console_gw_api.py
python3 -m py_compile /usr/local/lib/console-gw/console_gw_api.py

passo "5. Certificados (CA propria da empresa.test + certificado do gateway)"
if [ ! -s "$CA_DIR/ca.key" ]; then
    openssl req -x509 -newkey rsa:3072 -nodes -days 825 -keyout "$CA_DIR/ca.key" -out "$CA_DIR/ca.crt" \
        -subj "/O=console-n2/CN=empresa.test CA" \
        -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
    chmod 600 "$CA_DIR/ca.key"
    echo "CA criada em $CA_DIR (fica fora do repositorio)"
fi
if [ ! -s "$ETC/tls/gw.key" ]; then
    openssl req -newkey rsa:2048 -nodes -keyout "$ETC/tls/gw.key" -out "$CA_DIR/gw.csr" \
        -subj "/O=console-n2/CN=gw.empresa.test" 2>/dev/null
    printf '%s\n' "subjectAltName=DNS:gw.empresa.test,IP:192.168.100.10,IP:192.168.56.10" \
        "basicConstraints=CA:FALSE" "keyUsage=critical,digitalSignature,keyEncipherment" \
        "extendedKeyUsage=serverAuth" > "$CA_DIR/gw.ext"
    openssl x509 -req -in "$CA_DIR/gw.csr" -CA "$CA_DIR/ca.crt" -CAkey "$CA_DIR/ca.key" -CAcreateserial \
        -days 398 -extfile "$CA_DIR/gw.ext" -out "$ETC/tls/gw.crt" 2>/dev/null
fi
chown root:root "$ETC/tls/gw.key" "$ETC/tls/gw.crt"; chmod 600 "$ETC/tls/gw.key"; chmod 644 "$ETC/tls/gw.crt"
install -o root -g root -m 644 "$CA_DIR/ca.crt" "$ETC/publico/ca.crt"
openssl verify -CAfile "$ETC/publico/ca.crt" "$ETC/tls/gw.crt"
echo -n "impressao digital da CA: "; openssl x509 -in "$ETC/publico/ca.crt" -noout -fingerprint -sha256 | cut -d= -f2

passo "6. Configuracao das replicas a e b"
python3 -I gateway/render_nginx.py --saida "$ETC"
for r in a b; do nginx -t -q -c "$ETC/$r/nginx.conf" && echo "nginx -t replica $r: ok"; done

passo "7. systemd e logrotate"
install -o root -g root -m 644 gateway/systemd/console-gw@.service gateway/systemd/console-gw-api@.service /etc/systemd/system/
install -o root -g root -m 644 gateway/logrotate/console-gw /etc/logrotate.d/console-gw
systemctl daemon-reload
systemctl enable --now console-gw-api@9101 console-gw-api@9102
systemctl enable console-gw@a console-gw@b
systemctl restart console-gw@a console-gw@b
sleep 1
systemctl is-active console-gw-api@9101 console-gw-api@9102 console-gw@a console-gw@b

passo "8. Conferencia rapida"
for p in 8443 8444; do
    curl -s --cacert "$ETC/publico/ca.crt" "https://192.168.100.10:$p/gw/health"; echo
done
ss -ltnH | awk '{print $4}' | grep -E ':(8443|8444|9101|9102)$' | sort
trap - ERR
echo; echo "INSTALADO (commit 1). Proximo: tests/T-GW-01-roteamento.py"
