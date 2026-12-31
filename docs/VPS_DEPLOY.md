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
   curl https://api.tivoo.in/api/health
   ```
   Confirm `"database": {"connected": true, ...}`.

### Updating the VPS after future Git commits
```bash
cd /opt/tivoo-backend && git pull origin main && .venv/bin/pip install -r requirements.txt && .venv/bin/alembic upgrade head && systemctl restart tivoo-api && sleep 5 && curl -s https://api.tivoo.in/api/health
```
`alembic upgrade head` applies new database migrations (files in `migrations/versions`). If it
fails, the `&&` stops before the restart, so the running server keeps serving.

### Database changes (Alembic)
- Every new table or column is a migration: change the model, then from `/backend` run
  `.venv/bin/alembic -x url=sqlite:////tmp/x.db upgrade head` and
  `.venv/bin/alembic -x url=sqlite:////tmp/x.db revision --autogenerate -m "what changed"`,
  read the new file, and fix anything MySQL needs.
- `tests/test_migrations_unit.py` fails when a model changes without a migration.
- The first migration (`0001` baseline) describes the tables that existed before Alembic; on
  the live database it only records the version, it changes nothing.
- Check where the database is: `.venv/bin/alembic current`.
- Never edit `schema.sql` by hand.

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
curl https://api.tivoo.in/api/health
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
curl -s https://api.tivoo.in/api/health                          # {"status":"ok",...}; LiveKit shows in /admin, Dashboard, Server
```

> Never run `certbot --nginx -d api.tivoo.in` against the `tivoo` site again: certbot rewrites
> the IP block. Renewal (`certbot renew`) is safe.

### Live recording (LiveKit Egress)
"Save this live" records the host's camera and mic with LiveKit Egress (Participant Egress,
no browser, about 1 CPU core per recording; 1 hour at 720p is about 1-1.5 GB).

- Setup (once, as root, when nobody is live): `bash /opt/tivoo-backend/deploy/setup_egress.sh`.
  It installs Redis (localhost only) and Docker, adds `redis:` to `livekit.yaml` (backup kept),
  writes `/etc/livekit/egress.yaml` (mode 600, key pair copied from `.env` without printing it),
  runs the `livekit-egress` container (`--network host`, restarts by itself), and sets
  `LIVE_RECORDING_ENABLED=true` and `RECORDINGS_DIR=/opt/tivoo-recordings` in `.env`.
- Recordings are written to `/opt/tivoo-recordings` (mode 700). It is **not** under the public
  `/media` folder; the API serves files only through signed links for their host.
- LiveKit sends `egress_ended` to the same webhook; the API then makes the thumbnail.
- Unposted recordings are deleted after `LIVE_RECORDING_KEEP_DAYS` (30). Posting as a reel
  (lives up to `LIVE_RECORDING_MAX_REEL_SECONDS`, 900) moves it into the normal reel files.
- Turn recording off again: set `LIVE_RECORDING_ENABLED=false` and restart `tivoo-api`.
- Checks: `docker ps --filter name=livekit-egress`, `docker logs --tail 30 livekit-egress`,
  `du -sh /opt/tivoo-recordings`.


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

Mixing the song into a reel needs ffmpeg (already installed; the admin Dashboard's Server card shows it).

## Database backups (nightly)

`deploy/backup_db.sh` saves a compressed copy of the whole `tivoo` database every night at
03:30 India time (`tivoo-backup.timer`). The app keeps running while it does. Each copy is
checked before it is kept. The newest 7 daily and 4 weekly (Sunday) copies stay in
`/root/tivoo-backups/db/`, readable by root only. Older ones are deleted automatically.

Turn it on (once; it also makes the first backup):

```bash
cd /opt/tivoo-backend && git pull origin main && bash deploy/setup_backups.sh
```

Check:

```bash
systemctl list-timers tivoo-backup.timer --no-pager       # next run
journalctl -u tivoo-backup.service -n 5 --no-pager -o cat  # last result ("OK: ...")
ls -lh /root/tivoo-backups/db/daily/                       # the copies
bash /opt/tivoo-backend/deploy/test_restore_db.sh          # prove the newest copy restores
```

`test_restore_db.sh` loads the copy into a separate `tivoo_restore_test` database, compares
tables and row counts with the live one, then deletes the test database. The real data is
not touched. Run it after setup and about once a month.

Backup now (for example before a risky change): `systemctl start tivoo-backup.service`.

### Restoring for real (only if data was lost or broken)

This replaces the tables in the live database with the copy. Activity after the copy is lost.

```bash
systemctl stop tivoo-api
bash /opt/tivoo-backend/deploy/backup_db.sh            # keep today's state too, just in case
ls -lt /root/tivoo-backups/db/daily/                    # pick the copy to restore
gzip -dc /root/tivoo-backups/db/daily/tivoo_YYYY-MM-DD_HHMM.sql.gz | mysql tivoo
systemctl start tivoo-api && sleep 5 && curl -s https://api.tivoo.in/api/health
```

### Keep a copy off the server

The copies live on the same VPS, so they do not survive losing the whole server. Also:

- Turn on Hostinger's VPS backups (hPanel → VPS → Backups). These also cover the reel videos
  in `storage/`, which the database backup does not include.
- Now and then, copy the database backups to your own computer (run this on the Mac, not the VPS):

  ```bash
  mkdir -p ~/tivoo-backups && scp 'root@72.62.66.99:/root/tivoo-backups/db/daily/*.sql.gz' ~/tivoo-backups/
  ```

  These files hold users' personal data (emails, phone numbers, password hashes). Keep them
  private and never share them or put them in a public place.

## Push notifications (Firebase, one time)

The server sends phone alerts with a Firebase service account key. The key is a secret:
it lives outside the code folder, in `/etc/tivoo/`, and never goes into git.

1. Firebase console → project `tivoo-fd266` → ⚙️ Project settings → **Service accounts** →
   **Generate new private key**. A file `tivoo-fd266-firebase-adminsdk-….json` downloads.
2. On the Mac, copy it to the VPS, then delete the Mac copy:
   ```bash
   ssh root@72.62.66.99 'mkdir -p /etc/tivoo && chmod 700 /etc/tivoo'
   scp ~/Downloads/tivoo-fd266-firebase-adminsdk-*.json root@72.62.66.99:/etc/tivoo/firebase.json
   rm ~/Downloads/tivoo-fd266-firebase-adminsdk-*.json
   ```
3. On the VPS, lock the file and point `.env` at it:
   ```bash
   chmod 600 /etc/tivoo/firebase.json
   cd /opt/tivoo-backend
   grep -q '^FCM_SERVICE_ACCOUNT_PATH=' .env \
     && sed -i 's|^FCM_SERVICE_ACCOUNT_PATH=.*|FCM_SERVICE_ACCOUNT_PATH=/etc/tivoo/firebase.json|' .env \
     || echo 'FCM_SERVICE_ACCOUNT_PATH=/etc/tivoo/firebase.json' >> .env
   systemctl restart tivoo-api
   ```
4. Check: the admin Dashboard's **Server** card shows push as configured.

To replace the key later (for example if it leaked): delete the old key in the same
Service accounts page, generate a new one and repeat steps 2–3.

## Sign in with Google (one time)

The server checks Google's sign-in proof against the app's Web client ID. It is public
(it is also in the app and in `google-services.json`, `client_type` 3), not a secret.

```bash
cd /opt/tivoo-backend
grep -q '^GOOGLE_WEB_CLIENT_ID=' .env \
  && sed -i 's|^GOOGLE_WEB_CLIENT_ID=.*|GOOGLE_WEB_CLIENT_ID=215021358568-r56oesll8hbssa2457vjo3d34lf74qm0.apps.googleusercontent.com|' .env \
  || echo 'GOOGLE_WEB_CLIENT_ID=215021358568-r56oesll8hbssa2457vjo3d34lf74qm0.apps.googleusercontent.com' >> .env
systemctl restart tivoo-api
```

Every signing key that builds the app needs its SHA-1 in Firebase → Project settings →
Your apps → Android app → SHA certificate fingerprints, or Google sign-in fails in that
build. Today the builds use the debug key; add the upload key and the Play App Signing key
(Play Console → Setup → App signing) before the Play Store release.

## Hostinger Firewall Check
In Hostinger hPanel -> **Security -> Firewall**, ensure inbound TCP ports **22** (SSH), **80** (HTTP), and **443** (HTTPS) are allowed.
For live video also allow **TCP 7881** and **UDP 50000-60000**. Do not open 7880 (nginx proxies it).

---

## Admin panel (`https://api.tivoo.in/admin`)
- Sign in with a normal Tivoo account. Only admins get in: an account whose `roles` list contains
  `Admin`, or whose email is in `ADMIN_EMAILS` in `.env`. Every `/api/admin` call checks this on
  the server, so the page itself holds no secrets.
- Give an account the Admin role (replace the id):
  ```bash
  mysql tivoo -e "UPDATE users SET roles = JSON_ARRAY_APPEND(roles, '$', 'Admin') WHERE id = 'USER_ID' AND NOT JSON_CONTAINS(roles, '\"Admin\"');"
  ```
  Remove it again with `JSON_REMOVE`, or set `roles` back to `JSON_ARRAY('Creator')`.
- Sections: Dashboard, Reports (dismiss, remove content, end live, ban user), Home banners,
  Activity log. Every admin change is written to the `admin_actions` table (Activity log).
- Banned accounts have `users.is_active = 0`; every request with their token is refused.
