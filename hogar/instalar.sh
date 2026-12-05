#!/bin/bash
# Instala o actualiza la API de Hogar en el servidor de Oracle.
# Uso (como root, con api.py en la misma carpeta):  sudo bash instalar.sh
# Opcional: DOMINIO=hogar.midominio.com sudo -E bash instalar.sh
# Sin DOMINIO usa <ip-pública>.sslip.io, que apunta solo a tu IP y permite HTTPS gratis.
set -euo pipefail
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Ejecuta con sudo"; exit 1; }
[ -f api.py ] || { echo "Falta api.py junto a este script"; exit 1; }
command -v python3 >/dev/null || { (apt-get update -qq && apt-get install -y -qq python3) || dnf install -y python3; }

# 1. Usuario, carpetas y código
id hogar >/dev/null 2>&1 || useradd --system --home /var/lib/hogar --shell /usr/sbin/nologin hogar
install -d -o hogar -g hogar -m 700 /var/lib/hogar
install -d -m 755 /opt/hogar
install -m 644 api.py /opt/hogar/api.py

cat > /etc/systemd/system/hogar.service <<'EOF'
[Unit]
Description=API de Hogar (tareas del hogar)
After=network.target

[Service]
User=hogar
Environment=HOGAR_DB=/var/lib/hogar/hogar.db
ExecStart=/usr/bin/python3 /opt/hogar/api.py
Restart=always
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/hogar
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

# 2. Caddy (HTTPS automático con Let's Encrypt)
if ! command -v caddy >/dev/null; then
  case "$(uname -m)" in aarch64|arm64) A=arm64 ;; *) A=amd64 ;; esac
  curl -fsSL -o /usr/local/bin/caddy "https://caddyserver.com/api/download?os=linux&arch=$A"
  chmod 755 /usr/local/bin/caddy
fi
id caddy >/dev/null 2>&1 || useradd --system --home /var/lib/caddy --shell /usr/sbin/nologin caddy
install -d -o caddy -g caddy /var/lib/caddy /etc/caddy

IP=$(curl -fs4 https://ifconfig.me || curl -fs4 https://api.ipify.org)
DOMINIO="${DOMINIO:-${IP//./-}.sslip.io}"
cat > /etc/caddy/Caddyfile <<EOF
$DOMINIO {
	encode gzip
	reverse_proxy 127.0.0.1:8787
}
EOF
CADDY=$(command -v caddy)
cat > /etc/systemd/system/caddy.service <<EOF
[Unit]
Description=Caddy
After=network-online.target
Wants=network-online.target

[Service]
User=caddy
Group=caddy
Environment=XDG_DATA_HOME=/var/lib XDG_CONFIG_HOME=/var/lib
ExecStart=$CADDY run --config /etc/caddy/Caddyfile
ExecReload=$CADDY reload --config /etc/caddy/Caddyfile
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always

[Install]
WantedBy=multi-user.target
EOF

# 3. Cortafuegos del servidor (las imágenes de Oracle bloquean todo salvo SSH)
if command -v firewall-cmd >/dev/null && systemctl is-active -q firewalld; then
  firewall-cmd -q --permanent --add-service=http --add-service=https && firewall-cmd -q --reload
else
  for P in 80 443; do
    iptables -C INPUT -p tcp --dport $P -m state --state NEW -j ACCEPT 2>/dev/null ||
      iptables -I INPUT 5 -p tcp --dport $P -m state --state NEW -j ACCEPT
  done
  command -v netfilter-persistent >/dev/null && netfilter-persistent save >/dev/null 2>&1 || true
  [ -d /etc/iptables ] && iptables-save > /etc/iptables/rules.v4 || true
fi

systemctl daemon-reload
systemctl enable -q --now hogar caddy
systemctl restart hogar caddy
sleep 3
echo "== Estado =="
systemctl is-active hogar caddy
curl -fs http://127.0.0.1:8787/salud && echo " (API local OK)"
echo "URL de la API: https://$DOMINIO"
echo "Recuerda: en Oracle Cloud, la lista de seguridad de la subred debe aceptar TCP 80 y 443."
