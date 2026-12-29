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

## LiveKit and HTTPS (live video)

Live video runs on a self-hosted LiveKit server on this same VPS.

| Name | Points to | Serves |
|---|---|---|
| `live.tivoo.in` | `72.62.66.99` (GoDaddy DNS, A record) | LiveKit (`wss://live.tivoo.in`) via nginx -> `127.0.0.1:7880` |
| `api.tivoo.in` | `72.62.66.99` (GoDaddy DNS, A record) | The API over HTTPS (same backend as `http://72.62.66.99`) |

Files on the server:
- `/usr/local/bin/livekit-server` (installed with `curl -sSL https://get.livekit.io | bash`)
- `/etc/livekit/livekit.yaml` (mode 600; holds the API key and secret; webhook to
  `http://127.0.0.1:8000/api/live/livekit/webhook`)
- `/etc/systemd/system/livekit.service` (copy of `deploy/livekit.service`)
- `/etc/nginx/sites-available/livekit` (copy of `deploy/nginx-livekit.conf`, plus certbot's 443 block)
- `/etc/nginx/sites-available/tivoo` (`deploy/nginx-tivoo.conf` followed by `deploy/nginx-api-tivoo.conf`)
- Certificate for both names: `/etc/letsencrypt/live/live.tivoo.in/` (renews automatically)

Backend `.env`: `LIVE_MEDIA_PROVIDER=livekit`, `LIVEKIT_URL=wss://live.tivoo.in`,
`LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` (the same pair as in `livekit.yaml`).

To make a new key pair without ever printing the secret, generate it into shell variables and
write both `livekit.yaml` and `.env` in one go, then `systemctl restart livekit tivoo-api`.

Checks:
```bash
systemctl is-active livekit && curl -s http://127.0.0.1:7880   # active / OK
curl -s https://live.tivoo.in                                    # OK
curl -s https://api.tivoo.in/api/health                          # livekitConfigured: true
```

> Never run `certbot --nginx -d api.tivoo.in` against the `tivoo` site again: certbot rewrites
> the IP block. Renewal (`certbot renew`) is safe.

## Share links on tivoo.in (one time)

Needs the GoDaddy record `A @ -> 72.62.66.99` (and `www` pointing to `tivoo.in`). The pages
come from the API (`app/routers/share.py`), so later updates only need the normal deploy.

```bash
cd /opt/tivoo-backend && git pull origin main && systemctl restart tivoo-api
cp deploy/nginx-tivoo-web.conf /etc/nginx/sites-available/tivoo-web
ln -sf /etc/nginx/sites-available/tivoo-web /etc/nginx/sites-enabled/tivoo-web
nginx -t && systemctl reload nginx
certbot --nginx -d tivoo.in -d www.tivoo.in --redirect
```

Check: `curl -s https://tivoo.in/.well-known/assetlinks.json` and open
`https://tivoo.in/u/<username>` in a browser. certbot only edits the `tivoo-web` site because
only it has these names. When the app gets a release signing key, put its SHA-256 in
`ANDROID_SHA256_FINGERPRINTS` (and the new package name in `ANDROID_PACKAGE_NAME`) in `.env`.

## Free music for the video editor (after a deploy that changes the song list)

The songs are Kevin MacLeod tracks (incompetech.com, CC BY 4.0) listed in
`app/data/music_catalog.json`. The restart creates the `music_tracks` and `video_music` tables.
Then this downloads each song, makes a small `.m4a` copy under `music/` in media storage and
fills the table (about 420 MB to download, a few minutes; safe to run again, it skips songs it
already has):

```bash
cd /opt/tivoo-backend && .venv/bin/python scripts/import_music.py
curl -s -H "Authorization: Bearer <a login token>" https://api.tivoo.in/api/music | head -c 300
```

Mixing the song into a reel needs ffmpeg (already installed; `/api/health` shows it).

## Hostinger Firewall Check
In Hostinger hPanel -> **Security -> Firewall**, ensure inbound TCP ports **22** (SSH), **80** (HTTP), and **443** (HTTPS) are allowed.
For live video also allow **TCP 7881** and **UDP 50000-60000**. Do not open 7880 (nginx proxies it).
