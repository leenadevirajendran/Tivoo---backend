#!/usr/bin/env bash
# Tivoo — turn on nightly database backups (run once on the VPS as root).
#   cd /opt/tivoo-backend && git pull origin main && bash deploy/setup_backups.sh
# Safe to run again (it just refreshes the timer).
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/tivoo-backend}"

[ "$(id -u)" = "0" ] || { echo "Please run as root."; exit 1; }
command -v mysqldump >/dev/null || { echo "Installing mysql-client..."; apt-get install -y mysql-client; }

install -m 644 "$APP_DIR/deploy/tivoo-backup.service" /etc/systemd/system/tivoo-backup.service
install -m 644 "$APP_DIR/deploy/tivoo-backup.timer" /etc/systemd/system/tivoo-backup.timer
systemctl daemon-reload
systemctl enable --now tivoo-backup.timer

echo "Running the first backup now..."
if systemctl start tivoo-backup.service; then
  journalctl -u tivoo-backup.service -n 4 --no-pager -o cat
  echo
  echo "Next backup:"
  systemctl list-timers tivoo-backup.timer --no-pager | sed -n 1,2p
  echo
  echo "Done. Nightly backups are on. Check them with: bash $APP_DIR/deploy/test_restore_db.sh"
else
  echo "The first backup FAILED. Details:"
  journalctl -u tivoo-backup.service -n 20 --no-pager -o cat
  exit 1
fi
