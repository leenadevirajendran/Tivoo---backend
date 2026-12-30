#!/usr/bin/env bash
# Turns on live recording on the VPS: Redis + LiveKit Egress (Docker), then the API setting.
# Run as root from /opt/tivoo-backend when nobody is live (LiveKit restarts).
# Prints no secrets: the LiveKit key pair is copied from .env into egress.yaml without echoing.
set -euo pipefail

ENV_FILE=/opt/tivoo-backend/.env
LK_CONF=/etc/livekit/livekit.yaml
EGRESS_CONF=/etc/livekit/egress.yaml
REC_DIR=/opt/tivoo-recordings

echo "1/6 Installing Redis and Docker..."
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq redis-server docker.io >/dev/null
systemctl enable --now redis-server docker >/dev/null
if ! grep -qE '^bind 127\.0\.0\.1' /etc/redis/redis.conf; then
  echo "   WARNING: Redis is not limited to 127.0.0.1 in /etc/redis/redis.conf. Fix that first." >&2
  exit 1
fi

echo "2/6 Reading the LiveKit key pair from .env (not shown)..."
value() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | tr -d "\"' \r"; }
LK_KEY=$(value LIVEKIT_API_KEY)
LK_SECRET=$(value LIVEKIT_API_SECRET)
if [ -z "$LK_KEY" ] || [ -z "$LK_SECRET" ]; then
  echo "   LIVEKIT_API_KEY / LIVEKIT_API_SECRET are missing in $ENV_FILE" >&2
  exit 1
fi

echo "3/6 Pointing LiveKit at Redis..."
if ! grep -qE '^redis:' "$LK_CONF"; then
  cp -p "$LK_CONF" "$LK_CONF.bak-$(date +%Y%m%d%H%M%S)"
  printf '\nredis:\n  address: 127.0.0.1:6379\n' >> "$LK_CONF"
fi

echo "4/6 Writing $EGRESS_CONF and the private recordings folder..."
mkdir -p "$REC_DIR"
chmod 700 "$REC_DIR"
(
  umask 077
  cat > "$EGRESS_CONF" <<EOF
api_key: $LK_KEY
api_secret: $LK_SECRET
ws_url: ws://127.0.0.1:7880
redis:
  address: 127.0.0.1:6379
log_level: info
EOF
)
unset LK_KEY LK_SECRET

echo "5/6 Starting LiveKit Egress (first download is about 1 GB)..."
docker rm -f livekit-egress >/dev/null 2>&1 || true
docker run -d --name livekit-egress --restart unless-stopped --network host --cap-add SYS_ADMIN \
  -e EGRESS_CONFIG_FILE=/etc/egress.yaml \
  -v "$EGRESS_CONF":/etc/egress.yaml:ro \
  -v "$REC_DIR":"$REC_DIR" \
  livekit/egress:latest >/dev/null
systemctl restart livekit

echo "6/6 Turning recording on in the API..."
set_env() {
  if grep -qE "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi
}
set_env LIVE_RECORDING_ENABLED true
set_env RECORDINGS_DIR "$REC_DIR"
systemctl restart tivoo-api

sleep 10
echo
echo "Redis:   $(systemctl is-active redis-server)"
echo "LiveKit: $(systemctl is-active livekit)"
echo "API:     $(systemctl is-active tivoo-api)"
echo "Egress:  $(docker ps --filter name=livekit-egress --format '{{.Status}}')"
if docker logs --tail 50 livekit-egress 2>&1 | grep -qiE 'level.?(error|fatal)'; then
  echo "Egress reported an error: run  docker logs --tail 30 livekit-egress"
else
  echo "Egress log: no errors"
fi
