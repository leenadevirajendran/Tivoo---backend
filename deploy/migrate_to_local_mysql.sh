#!/usr/bin/env bash
set -euo pipefail

# Safely migrate Tivoo MySQL from external Hostinger DB hosting to local MySQL
# on the same Ubuntu VPS (`127.0.0.1:3306`).
#
# What this script does:
#   1. Reads current external DB_* settings from /opt/tivoo-backend/.env (never prints secrets).
#   2. Installs mysql-server on Ubuntu and starts mysql.service.
#   3. Briefly stops tivoo-api, dumps the remote Hostinger DB to /root/tivoo-backups/,
#      creates local database `tivoo` + user `tivoo_app`, and imports the dump.
#   4. Compares table counts between old Hostinger DB and new local MySQL.
#   5. Updates DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD in .env (keeping a backup)
#      and updates tivoo-api.service to wait for mysql.service on boot.
#   6. Restarts tivoo-api and verifies http://127.0.0.1:8000/api/health.
#
# Your old Hostinger MySQL database is NOT deleted and remains an intact backup.

APP_DIR="/opt/tivoo-backend"
ENV_FILE="$APP_DIR/.env"
PYTHON_BIN="$APP_DIR/.venv/bin/python"
BACKUP_DIR="/root/tivoo-backups"
STAMP="$(date +%Y%m%d_%H%M%S)"
DUMP_FILE="$BACKUP_DIR/hostinger_dump_${STAMP}.sql"
ENV_BACKUP="$BACKUP_DIR/.env.bak_${STAMP}"
LOCAL_DB_NAME="tivoo"
LOCAL_DB_USER="tivoo_app"

if [ "$(id -u)" -ne 0 ]; then
  echo "ERROR: Run this script as root on the VPS."
  exit 1
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: $ENV_FILE not found."
  exit 1
fi

if [ ! -x "$PYTHON_BIN" ]; then
  echo "ERROR: Python venv not found at $PYTHON_BIN"
  exit 1
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

TMP_SRC_CNF="$(mktemp)"
TMP_DST_CNF="$(mktemp)"
chmod 600 "$TMP_SRC_CNF" "$TMP_DST_CNF"

cleanup() {
  rm -f "$TMP_SRC_CNF" "$TMP_DST_CNF"
}
on_error() {
  echo ""
  echo "ERROR encountered before switchover. Ensuring tivoo-api stays running on previous .env..."
  systemctl start tivoo-api >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap on_error ERR

echo "[1/7] Reading current DB settings from $ENV_FILE (without printing secrets)..."
SRC_INFO="$("$PYTHON_BIN" - "$ENV_FILE" "$TMP_SRC_CNF" << 'PY'
import pathlib
import sys
from dotenv import dotenv_values

env_path = pathlib.Path(sys.argv[1])
cnf_path = pathlib.Path(sys.argv[2])
vals = dotenv_values(env_path)

host = (vals.get("DB_HOST") or "").strip()
port = (vals.get("DB_PORT") or "3306").strip()
name = (vals.get("DB_NAME") or "").strip()
user = (vals.get("DB_USER") or "").strip()
password = vals.get("DB_PASSWORD") or ""

if not host or not name or not user:
    raise SystemExit("Missing DB_HOST, DB_NAME, or DB_USER in .env")

if host in ("127.0.0.1", "localhost", "::1"):
    print(f"ALREADY_LOCAL|{host}|{name}")
    sys.exit(0)

# Escape backslash and double-quote for MySQL option file
esc_pw = password.replace("\\", "\\\\").replace('"', '\\"')
cnf_path.write_text(
    "[client]\n"
    f'host="{host}"\n'
    f"port={port}\n"
    f'user="{user}"\n'
    f'password="{esc_pw}"\n',
    encoding="utf-8",
)
print(f"REMOTE|{host}|{port}|{name}|{user}")
PY
)"

IFS='|' read -r MODE SRC_HOST SRC_PORT SRC_NAME SRC_USER <<< "$SRC_INFO"
if [ "$MODE" = "ALREADY_LOCAL" ]; then
  echo "DB_HOST is already set to '$SRC_HOST' (DB_NAME='$SRC_PORT'). Nothing to migrate."
  exit 0
fi

echo "      Source Hostinger MySQL: $SRC_HOST:$SRC_PORT / $SRC_NAME (user: $SRC_USER)"

echo "[2/7] Installing MySQL Server on Ubuntu VPS (if not already installed)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y mysql-server
systemctl enable --now mysql

echo "[3/7] Backing up .env and dumping Hostinger MySQL database..."
cp -a "$ENV_FILE" "$ENV_BACKUP"
chmod 600 "$ENV_BACKUP"

systemctl stop tivoo-api || true

DUMP_FLAGS=(
  "--defaults-extra-file=$TMP_SRC_CNF"
  "--single-transaction"
  "--routines"
  "--triggers"
  "--hex-blob"
  "--no-tablespaces"
)
if mysqldump --help 2>/dev/null | grep -q "column-statistics"; then
  DUMP_FLAGS+=("--column-statistics=0")
fi
if mysqldump --help 2>/dev/null | grep -q "set-gtid-purged"; then
  DUMP_FLAGS+=("--set-gtid-purged=OFF")
fi

mysqldump "${DUMP_FLAGS[@]}" "$SRC_NAME" > "$DUMP_FILE"
chmod 600 "$DUMP_FILE"

if [ ! -s "$DUMP_FILE" ] || ! grep -q "CREATE TABLE" "$DUMP_FILE"; then
  echo "ERROR: Dump file $DUMP_FILE looks empty or missing tables. Aborting without changes."
  exit 1
fi
echo "      Dump saved cleanly: $DUMP_FILE ($(du -h "$DUMP_FILE" | cut -f1))"

echo "[4/7] Creating local database '$LOCAL_DB_NAME' and user '$LOCAL_DB_USER'..."
LOCAL_DB_PASS="$(openssl rand -hex 20)"

mysql << SQL
CREATE DATABASE IF NOT EXISTS \`$LOCAL_DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$LOCAL_DB_USER'@'127.0.0.1' IDENTIFIED BY '$LOCAL_DB_PASS';
CREATE USER IF NOT EXISTS '$LOCAL_DB_USER'@'localhost' IDENTIFIED BY '$LOCAL_DB_PASS';
ALTER USER '$LOCAL_DB_USER'@'127.0.0.1' IDENTIFIED BY '$LOCAL_DB_PASS';
ALTER USER '$LOCAL_DB_USER'@'localhost' IDENTIFIED BY '$LOCAL_DB_PASS';
GRANT ALL PRIVILEGES ON \`$LOCAL_DB_NAME\`.* TO '$LOCAL_DB_USER'@'127.0.0.1';
GRANT ALL PRIVILEGES ON \`$LOCAL_DB_NAME\`.* TO '$LOCAL_DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL

cat > "$TMP_DST_CNF" << CNF
[client]
host="127.0.0.1"
port=3306
user="$LOCAL_DB_USER"
password="$LOCAL_DB_PASS"
CNF

echo "[5/7] Importing dump into local VPS MySQL ($LOCAL_DB_NAME)..."
mysql --defaults-extra-file="$TMP_DST_CNF" "$LOCAL_DB_NAME" < "$DUMP_FILE"

echo "[6/7] Verifying table row counts between Hostinger DB and local MySQL..."
"$PYTHON_BIN" - "$ENV_FILE" "$LOCAL_DB_NAME" "$LOCAL_DB_USER" "$LOCAL_DB_PASS" << 'PY'
import sys
import pymysql
from dotenv import dotenv_values

env_file, dst_db, dst_user, dst_pw = sys.argv[1:5]
vals = dotenv_values(env_file)

src_conn = pymysql.connect(
    host=vals["DB_HOST"].strip(),
    port=int((vals.get("DB_PORT") or "3306").strip()),
    user=vals["DB_USER"].strip(),
    password=vals.get("DB_PASSWORD") or "",
    database=vals["DB_NAME"].strip(),
)
dst_conn = pymysql.connect(
    host="127.0.0.1",
    port=3306,
    user=dst_user,
    password=dst_pw,
    database=dst_db,
)

def table_counts(conn, db_name):
    out = {}
    with conn.cursor() as cur:
        cur.execute("SHOW TABLES")
        tables = [r[0] for r in cur.fetchall()]
        for t in sorted(tables):
            cur.execute(f"SELECT COUNT(*) FROM `{t}`")
            out[t] = int(cur.fetchone()[0])
    return out

src_counts = table_counts(src_conn, vals["DB_NAME"].strip())
dst_counts = table_counts(dst_conn, dst_db)
src_conn.close()
dst_conn.close()

missing = set(src_counts) - set(dst_counts)
if missing:
    raise SystemExit(f"Missing tables in local MySQL: {sorted(missing)}")

mismatched = [(t, src_counts[t], dst_counts[t]) for t in src_counts if src_counts[t] != dst_counts[t]]
if mismatched:
    raise SystemExit(f"Row count mismatch: {mismatched}")

print(f"      Verified {len(dst_counts)} tables match 100%:")
for t in sorted(dst_counts):
    print(f"        - {t}: {dst_counts[t]} rows")
PY

echo "[7/7] Updating .env, systemd unit, and restarting tivoo-api..."
"$PYTHON_BIN" - "$ENV_FILE" "$LOCAL_DB_NAME" "$LOCAL_DB_USER" "$LOCAL_DB_PASS" << 'PY'
import pathlib
import sys

env_path = pathlib.Path(sys.argv[1])
db_name, db_user, db_pw = sys.argv[2:5]

updates = {
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "3306",
    "DB_NAME": db_name,
    "DB_USER": db_user,
    "DB_PASSWORD": db_pw,
}
seen = set()
out = []
for line in env_path.read_text(encoding="utf-8").splitlines():
    stripped = line.lstrip()
    if "=" in line and not stripped.startswith("#"):
        k, _ = line.split("=", 1)
        k_clean = k.strip()
        if k_clean in updates:
            if k_clean in seen:
                continue
            seen.add(k_clean)
            out.append(f"{k_clean}={updates[k_clean]}")
            continue
    out.append(line)

for k, v in updates.items():
    if k not in seen:
        out.append(f"{k}={v}")

env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY

if [ -f "$APP_DIR/deploy/tivoo-api.service" ]; then
  cp "$APP_DIR/deploy/tivoo-api.service" /etc/systemd/system/tivoo-api.service
  systemctl daemon-reload
fi

trap - ERR
systemctl restart tivoo-api
sleep 3

echo ""
echo "Health check:"
curl -fsS http://127.0.0.1:8000/api/health
echo ""
echo ""
echo "DONE! MySQL is now running locally on this VPS (127.0.0.1:3306, DB: $LOCAL_DB_NAME)."
echo "Rollback backup of previous .env: $ENV_BACKUP"
echo "Dump file kept at: $DUMP_FILE"
