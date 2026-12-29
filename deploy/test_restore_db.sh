#!/usr/bin/env bash
# Tivoo — prove a backup can be restored, WITHOUT touching the real database.
#
# Loads the newest backup (or the file you name) into a separate database
# `tivoo_restore_test`, compares table and row counts with the live database,
# then deletes the test database again.
#
#   bash /opt/tivoo-backend/deploy/test_restore_db.sh
#   bash /opt/tivoo-backend/deploy/test_restore_db.sh /root/tivoo-backups/db/daily/tivoo_2026-12-30_0330.sql.gz
#
# Uses the VPS MySQL root login (socket), like deploy/migrate_to_local_mysql.sh.
set -euo pipefail

BACKUP_ROOT="${BACKUP_ROOT:-/root/tivoo-backups/db}"
LIVE_DB="${LIVE_DB:-tivoo}"
TEST_DB="tivoo_restore_test"

[ "$(id -u)" = "0" ] || { echo "Please run as root."; exit 1; }
[ "$TEST_DB" != "$LIVE_DB" ] || { echo "Test database name must differ from the live one."; exit 1; }

FILE="${1:-$({ ls -1t "$BACKUP_ROOT"/daily/tivoo_*.sql.gz 2>/dev/null || true; } | head -n 1)}"
[ -n "$FILE" ] && [ -f "$FILE" ] || { echo "No backup found in $BACKUP_ROOT/daily"; exit 1; }

echo "Backup: $FILE ($(du -h "$FILE" | cut -f1))"
gzip -t "$FILE"

cleanup() { mysql -e "DROP DATABASE IF EXISTS \`$TEST_DB\`;" || true; }
trap cleanup EXIT

mysql -e "DROP DATABASE IF EXISTS \`$TEST_DB\`; CREATE DATABASE \`$TEST_DB\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
echo "Loading into $TEST_DB (the real '$LIVE_DB' is not touched)..."
gzip -dc "$FILE" | mysql "$TEST_DB"

counts() { # db -> "table rows" lines (exact counts)
  for t in $(mysql -N -e "SELECT table_name FROM information_schema.tables WHERE table_schema='$1' AND table_type='BASE TABLE' ORDER BY table_name;"); do
    echo "$t $(mysql -N -e "SELECT COUNT(*) FROM \`$1\`.\`$t\`;")"
  done
}

restored="$(counts "$TEST_DB")"
live="$(counts "$LIVE_DB")"

n_restored=$(printf '%s\n' "$restored" | grep -c . || true)
n_live=$(printf '%s\n' "$live" | grep -c . || true)
echo
echo "Tables: backup $n_restored, live $n_live"
printf "%-28s %10s %10s\n" "table" "backup" "live now"
for t in users videos wallets video_comments follows music_tracks; do
  b=$(printf '%s\n' "$restored" | awk -v t="$t" '$1==t {print $2}')
  l=$(printf '%s\n' "$live" | awk -v t="$t" '$1==t {print $2}')
  [ -n "$b$l" ] && printf "%-28s %10s %10s\n" "$t" "${b:--}" "${l:--}"
done
echo
missing=$(comm -13 <(printf '%s\n' "$restored" | awk '{print $1}' | sort) <(printf '%s\n' "$live" | awk '{print $1}' | sort) || true)
if [ "$n_restored" -gt 0 ] && [ -z "$missing" ]; then
  echo "RESTORE TEST PASSED. (Live numbers can be a little higher: new activity since the backup.)"
else
  echo "RESTORE TEST FAILED. Tables missing from the backup: ${missing:-all}"
  exit 1
fi
