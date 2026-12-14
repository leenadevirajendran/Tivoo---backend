#!/usr/bin/env bash
set -euo pipefail

# Install phpMyAdmin behind Nginx + PHP-FPM on Ubuntu VPS (no Apache conflict),
# mounted at a private URL path and protected by Nginx HTTP Basic Auth.

APP_DIR="/opt/tivoo-backend"
SNIPPET_FILE="/etc/nginx/snippets/tivoo-pma.conf"
HTPASSWD_FILE="/etc/nginx/.htpasswd_tivoo_pma"
WEB_ROOT="/var/www/tivoo_pma"
NGINX_SITE="/etc/nginx/sites-available/tivoo"
NGINX_USER="tivoo_admin"

if [ "$(id -u)" -ne 0 ]; then
  echo "ERROR: Run this script as root on the VPS."
  exit 1
fi

echo "[1/5] Installing PHP-FPM, PHP MySQL extensions, and phpMyAdmin (Nginx mode)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends debconf-utils php-fpm php-mysql php-mbstring php-zip php-gd php-curl apache2-utils

debconf-set-selections << 'DEB'
phpmyadmin phpmyadmin/reconfigure-webserver multiselect
phpmyadmin phpmyadmin/dbconfig-install boolean false
DEB

apt-get install -y --no-install-recommends phpmyadmin

# Prevent Apache from grabbing port 80 if anything pulled it in
if systemctl list-unit-files | grep -q '^apache2\.service'; then
  systemctl disable --now apache2 >/dev/null 2>&1 || true
fi

PHP_SOCK=""
for s in /run/php/php*-fpm.sock; do
  if [ -S "$s" ]; then
    PHP_SOCK="$s"
    break
  fi
done
if [ -z "$PHP_SOCK" ]; then
  for unit in /lib/systemd/system/php*-fpm.service /usr/lib/systemd/system/php*-fpm.service; do
    if [ -f "$unit" ]; then
      systemctl enable --now "$(basename "$unit")"
      sleep 1
      break
    fi
  done
  for s in /run/php/php*-fpm.sock; do
    if [ -S "$s" ]; then
      PHP_SOCK="$s"
      break
    fi
  done
fi

if [ -z "$PHP_SOCK" ]; then
  echo "ERROR: Could not locate PHP-FPM Unix socket in /run/php/."
  exit 1
fi

echo "[2/5] Configuring phpMyAdmin for local MySQL (127.0.0.1:3306)..."
BLOWFISH_SECRET="$(openssl rand -hex 16)"
mkdir -p /etc/phpmyadmin/conf.d
cat > /etc/phpmyadmin/conf.d/tivoo_local.php << PHP
<?php
\$cfg['blowfish_secret'] = '${BLOWFISH_SECRET}';
\$cfg['Servers'][1]['host'] = '127.0.0.1';
\$cfg['Servers'][1]['port'] = '3306';
\$cfg['Servers'][1]['auth_type'] = 'cookie';
\$cfg['Servers'][1]['AllowNoPassword'] = false;
PHP

echo "[3/5] Creating private URL path and HTTP Basic Auth credentials..."
SECRET_PATH="tivoo-pma-$(openssl rand -hex 3)"
NGINX_PASS="$(openssl rand -hex 10)"

rm -rf "$WEB_ROOT"
mkdir -p "$WEB_ROOT"
ln -sfn /usr/share/phpmyadmin "$WEB_ROOT/$SECRET_PATH"

htpasswd -bcB "$HTPASSWD_FILE" "$NGINX_USER" "$NGINX_PASS" >/dev/null 2>&1
chmod 640 "$HTPASSWD_FILE"
chown root:www-data "$HTPASSWD_FILE"

echo "[4/5] Wiring Nginx snippet and reloading Nginx..."
mkdir -p /etc/nginx/snippets
cat > "$SNIPPET_FILE" << NGINX
location = /$SECRET_PATH {
    return 301 /$SECRET_PATH/;
}

location ^~ /$SECRET_PATH/ {
    root $WEB_ROOT;
    index index.php;

    auth_basic "Tivoo DB Admin";
    auth_basic_user_file $HTPASSWD_FILE;

    location ~ \\.php\$ {
        try_files \$uri =404;
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME \$document_root\$fastcgi_script_name;
        fastcgi_pass unix:$PHP_SOCK;
    }
}
NGINX

if [ -f "$APP_DIR/deploy/nginx-tivoo.conf" ]; then
  cp "$APP_DIR/deploy/nginx-tivoo.conf" "$NGINX_SITE"
fi

nginx -t
systemctl reload nginx

echo "[5/5] phpMyAdmin is ready!"
echo ""
echo "=========================================================="
echo " Open in Chrome (Mac / Windows / Phone):"
echo "   http://72.62.66.99/$SECRET_PATH/"
echo ""
echo " Gate Login (Browser popup):"
echo "   Username: $NGINX_USER"
echo "   Password: $NGINX_PASS"
echo ""
echo " phpMyAdmin Login (MySQL):"
echo "   Username: tivoo_app"
echo "   Password: (your DB_PASSWORD in /opt/tivoo-backend/.env)"
echo "   To check DB_PASSWORD in terminal: grep '^DB_PASSWORD=' /opt/tivoo-backend/.env"
echo "=========================================================="
