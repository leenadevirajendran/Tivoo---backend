#!/usr/bin/env bash
set -euo pipefail

# One-shot Ubuntu VPS setup & update script for Tivoo backend on 72.62.66.99.
# Usage on the VPS (via SSH or Hostinger Web Console):
#   curl -fsSL https://raw.githubusercontent.com/leenadevirajendran/Tivoo---backend/main/deploy/setup_vps.sh | bash

REPO_URL="https://github.com/leenadevirajendran/Tivoo---backend.git"
APP_DIR="/opt/tivoo-backend"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv python3-pip ffmpeg nginx git curl ca-certificates

if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull origin main
else
  git clone "$REPO_URL" "$APP_DIR"
fi

cd "$APP_DIR"
mkdir -p storage static templates

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install --no-cache-dir -r requirements.txt

if [ ! -f ".env" ]; then
  cp .env.example .env
  sed -i 's|^API_PORT=.*|API_PORT=8000|' .env
  sed -i 's|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=http://72.62.66.99|' .env
  echo ""
  echo ">>> Created $APP_DIR/.env from .env.example."
  echo ">>> IMPORTANT: Fill in DB_HOST, DB_NAME, DB_USER, DB_PASSWORD, JWT_SECRET_KEY, and BREVO_API_KEY in $APP_DIR/.env, then run:"
  echo ">>>   systemctl restart tivoo-api"
fi

# Configure Nginx reverse proxy on port 80 -> 127.0.0.1:8000
cp deploy/nginx-tivoo.conf /etc/nginx/sites-available/tivoo
rm -f /etc/nginx/sites-enabled/default
ln -sf /etc/nginx/sites-available/tivoo /etc/nginx/sites-enabled/tivoo
nginx -t
systemctl enable nginx
systemctl restart nginx

# Configure systemd service
cp deploy/tivoo-api.service /etc/systemd/system/tivoo-api.service
systemctl daemon-reload
systemctl enable tivoo-api
systemctl restart tivoo-api

# Open firewall ports if ufw is active
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 22/tcp
  ufw allow 80/tcp
  ufw allow 443/tcp
fi

sleep 2
echo ">>> Service status:"
systemctl --no-pager --lines=15 status tivoo-api || true
echo ">>> Health check:"
curl -fsS http://127.0.0.1:8000/api/health || echo "Health endpoint not ready yet — check .env DB credentials and run: journalctl -u tivoo-api -n 50"
