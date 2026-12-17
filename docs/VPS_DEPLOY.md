# Deploying Tivoo Backend to Hostinger VPS (`72.62.66.99`)

The VPS (`http://72.62.66.99`) is the **only** backend. It runs the API, MySQL (`127.0.0.1:3306`) and media storage. There is no failover server.

---

## Option A — Native systemd + Nginx (Recommended, 1 Command)

1. Open **Web console** in Hostinger hPanel (or `ssh root@72.62.66.99`).
2. Run:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/leenadevirajendran/Tivoo---backend/main/deploy/setup_vps.sh | bash
   ```
3. Edit `/opt/tivoo-backend/.env` (`nano /opt/tivoo-backend/.env`) and set the production values:
   - `PUBLIC_BASE_URL=http://72.62.66.99`
   - `API_PORT=8000`
   - `DB_HOST`, `DB_PORT=3306`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` (`127.0.0.1` after Option A2)
   - `JWT_SECRET_KEY` (keep it unchanged, or every user is signed out)
   - `BREVO_API_KEY`, `MAIL_SENDER`, `LIVEKIT_*` / `FCM_*` (if used)
4. Restart and verify:
   ```bash
   systemctl restart tivoo-api
   curl http://72.62.66.99/api/health
   ```
   Confirm `"database": {"connected": true, ...}`.

### Updating the VPS after future Git commits
```bash
cd /opt/tivoo-backend && git pull origin main && .venv/bin/pip install -r requirements.txt && systemctl restart tivoo-api
```

---

## Option A2 — Move MySQL onto the Ubuntu VPS (`127.0.0.1:3306`)

If you prefer running MySQL directly on the VPS instead of external Hostinger MySQL hosting:

```bash
cd /opt/tivoo-backend && git pull origin main && bash deploy/migrate_to_local_mysql.sh
```

This installs `mysql-server`, dumps your existing Hostinger database, imports every table and row into local database `tivoo` with a dedicated `tivoo_app` user, verifies 100% row-count parity, updates `.env`, and restarts `tivoo-api`.

> Port `3306` stays closed to the internet. Nothing outside the VPS can reach the database, so back it up regularly (`mysqldump`).

### Optional: Private phpMyAdmin Web UI Behind Nginx
```bash
cd /opt/tivoo-backend && git pull origin main && bash deploy/setup_phpmyadmin.sh
```
This installs `php-fpm` + `phpmyadmin` without Apache, mounts it on a random private path, and adds HTTP Basic Auth so automated bots cannot reach `/phpmyadmin`.

---

## Option B — Docker Compose (Docker Manager)

```bash
git clone https://github.com/leenadevirajendran/Tivoo---backend.git /opt/tivoo-backend
cd /opt/tivoo-backend
cp .env.example .env
# Edit .env: database, JWT_SECRET_KEY and PUBLIC_BASE_URL=http://72.62.66.99
docker compose up -d --build
curl http://72.62.66.99/api/health
```

---

## Hostinger Firewall Check
In Hostinger hPanel -> **Security -> Firewall**, ensure inbound TCP ports **22** (SSH), **80** (HTTP), and **443** (HTTPS) are allowed.
