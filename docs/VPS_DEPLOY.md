# Deploying Tivoo Backend to Hostinger VPS (`72.62.66.99`)

The Flutter app uses **Hostinger VPS (`http://72.62.66.99`) as the primary backend** and automatically fails over to **Render (`https://tivoo-backend.onrender.com`) as the secondary backend** whenever the VPS is unreachable.

Both servers must connect to the **same Hostinger MySQL database** so user accounts, wallets, follows, notifications, and live rooms remain consistent during failover.

---

## Option A — Native systemd + Nginx (Recommended, 1 Command)

1. Open **Web console** in Hostinger hPanel (or `ssh root@72.62.66.99`).
2. Run:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/leenadevirajendran/Tivoo---backend/main/deploy/setup_vps.sh | bash
   ```
3. Edit `/opt/tivoo-backend/.env` (`nano /opt/tivoo-backend/.env`) and copy the same production secrets already used on Render:
   - `PUBLIC_BASE_URL=http://72.62.66.99`
   - `API_PORT=8000`
   - `DB_HOST`, `DB_PORT=3306`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` (Hostinger MySQL — same DB as Render!)
   - `JWT_SECRET_KEY` (must match Render so tokens stay valid across failover)
   - `BREVO_API_KEY`, `MAIL_SENDER`, `LIVEKIT_*` / `FCM_*` (if configured on Render)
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

> **Failover note:** With local `127.0.0.1` MySQL on the VPS, port `3306` stays closed to the internet for security, which also means Render (`tivoo-backend.onrender.com`) cannot read/write your VPS database if the VPS goes down. Keep external Hostinger MySQL if you later want multi-server failover.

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
# Edit .env with Hostinger MySQL & Render matching JWT_SECRET_KEY + PUBLIC_BASE_URL=http://72.62.66.99
docker compose up -d --build
curl http://72.62.66.99/api/health
```

---

## Hostinger Firewall Check
In Hostinger hPanel -> **Security -> Firewall**, ensure inbound TCP ports **22** (SSH), **80** (HTTP), and **443** (HTTPS) are allowed.
