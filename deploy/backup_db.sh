#!/usr/bin/env bash
# Tivoo — nightly MySQL backup (run by tivoo-backup.timer; see deploy/setup_backups.sh).
#
#   1. Reads DB_* from /opt/tivoo-backend/.env into a private temp file (never printed).
#   2. mysqldump --single-transaction: a consistent copy while the app keeps running.
#   3. Checks the copy is whole (gzip test + "Dump completed" footer + tables present).
#   4. Keeps the newest 7 daily copies and 4 weekly (Sunday) copies; deletes older ones.
#
# Copies: /root/tivoo-backups/db/daily/tivoo_YYYY-MM-DD_HHMM.sql.gz (root only).
# Run by hand:  bash /opt/tivoo-backend/deploy/backup_db.sh
set -euo pipefail
umask 077

APP_DIR="${APP_DIR:-/opt/tivoo-backend}"
ENV_FILE="$APP_DIR/.env"
PYTHON_BIN="$APP_DIR/.venv/bin/python"
BACKUP_ROOT="${BACKUP_ROOT:-/root/tivoo-backups/db}"
KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
MIN_FREE_MB="${MIN_FREE_MB:-500}"

log() { echo "[tivoo-backup] $*"; }
fail() { echo "[tivoo-backup] ERROR: $*" >&2; exit 1; }

[ -f "$ENV_FILE" ] || fail "$ENV_FILE not found"
[ -x "$PYTHON_BIN" ] || fail "$PYTHON_BIN not found"
command -v mysqldump >/dev/null || fail "mysqldump is not installed (apt install mysql-client)"

mkdir -p "$BACKUP_ROOT/daily" "$BACKUP_ROOT/weekly"
chmod 700 "$BACKUP_ROOT" "$BACKUP_ROOT/daily" "$BACKUP_ROOT/weekly"

free_mb=$(df -Pm "$BACKUP_ROOT" | awk 'NR==2 {print $4}')
[ "${free_mb:-0}" -ge "$MIN_FREE_MB" ] || fail "only ${free_mb} MB free on disk; need ${MIN_FREE_MB} MB"

TMP_DIR="$(mktemp -d /tmp/tivoo_backup.XXXXXX)"
trap 'rm -rf "$TMP_DIR"' EXIT
CNF="$TMP_DIR/client.cnf"

# Write the login to a root-only option file; print only the database name.
DB_NAME="$("$PYTHON_BIN" - "$ENV_FILE" "$CNF" <<'PY'
import os, sys
from dotenv import dotenv_values

env_file, cnf_path = sys.argv[1:3]
vals = dotenv_values(env_file)

def esc(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"')

host = (vals.get("DB_HOST") or "127.0.0.1").strip()
if host == "localhost":
    host = "127.0.0.1"
port = (vals.get("DB_PORT") or "3306").strip()
user = (vals.get("DB_USER") or "").strip()
name = (vals.get("DB_NAME") or "").strip()
if not user or not name:
    raise SystemExit("DB_USER or DB_NAME missing in .env")
fd = os.open(cnf_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write("[client]\n")
    f.write(f'host="{esc(host)}"\nport={int(port)}\nuser="{esc(user)}"\n')
    f.write(f'password="{esc(vals.get("DB_PASSWORD") or "")}"\n')
print(name)
PY
)"

STAMP="$(date +%Y-%m-%d_%H%M)"
PART="$TMP_DIR/tivoo_${STAMP}.sql.gz"
FINAL="$BACKUP_ROOT/daily/tivoo_${STAMP}.sql.gz"

FLAGS=(
  "--defaults-extra-file=$CNF"
  --single-transaction
  --quick
  --routines
  --triggers
  --events
  --hex-blob
  --no-tablespaces
  --default-character-set=utf8mb4
)
if mysqldump --help 2>/dev/null | grep -q "column-statistics"; then FLAGS+=("--column-statistics=0"); fi
if mysqldump --help 2>/dev/null | grep -q "set-gtid-purged"; then FLAGS+=("--set-gtid-purged=OFF"); fi

log "Backing up database '$DB_NAME'..."
start=$(date +%s)
# --events needs the EVENT privilege; retry without it if the app user does not have it.
if ! mysqldump "${FLAGS[@]}" "$DB_NAME" 2>"$TMP_DIR/err" | gzip -6 > "$PART"; then
  if grep -qi "event" "$TMP_DIR/err"; then
    log "No permission for scheduled events; backing up without them."
    kept=()
    for f in "${FLAGS[@]}"; do [ "$f" = "--events" ] || kept+=("$f"); done
    FLAGS=("${kept[@]}")
    mysqldump "${FLAGS[@]}" "$DB_NAME" 2>"$TMP_DIR/err" | gzip -6 > "$PART" \
      || fail "mysqldump failed: $(tail -c 300 "$TMP_DIR/err")"
  else
    fail "mysqldump failed: $(tail -c 300 "$TMP_DIR/err")"
  fi
fi

# Check the copy is whole before keeping it.
gzip -t "$PART" || fail "backup file is damaged (gzip test failed)"
gzip -dc "$PART" | tail -n 1 | grep -q "Dump completed" || fail "backup is incomplete (no 'Dump completed' footer)"
tables=$(gzip -dc "$PART" | grep -c "^CREATE TABLE" || true)
[ "$tables" -gt 0 ] || fail "backup has no tables"

mv "$PART" "$FINAL"
chmod 600 "$FINAL"

# Sunday copy is also kept as a weekly one.
if [ "$(date +%u)" = "7" ]; then
  cp -p "$FINAL" "$BACKUP_ROOT/weekly/"
fi

prune() { # keep the newest $2 files in $1
  local old
  { ls -1t "$1"/tivoo_*.sql.gz 2>/dev/null || true; } | tail -n +"$(( $2 + 1 ))" | while read -r old; do
    rm -f -- "$old" && log "Removed old copy $(basename "$old")"
  done
}
count() { { ls -1 "$1"/tivoo_*.sql.gz 2>/dev/null || true; } | wc -l | tr -d ' '; }
prune "$BACKUP_ROOT/daily" "$KEEP_DAILY"
prune "$BACKUP_ROOT/weekly" "$KEEP_WEEKLY"

took=$(( $(date +%s) - start ))
log "OK: $FINAL ($(du -h "$FINAL" | cut -f1), $tables tables, ${took}s)"
log "Copies kept: $(count "$BACKUP_ROOT/daily") daily, $(count "$BACKUP_ROOT/weekly") weekly; disk used $(du -sh "$BACKUP_ROOT" | cut -f1)"
