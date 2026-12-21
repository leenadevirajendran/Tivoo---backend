# Tivoo Backend Architecture Guide (for Flutter Developers)

Welcome! If you are used to building **Flutter** apps (widgets, Riverpod/controllers, `http` requests, `SharedPreferences`) and are new to Python backends, this guide explains how the **Tivoo FastAPI backend** works, how it is organized, which endpoints and MySQL tables belong to each feature, and exactly what happens inside the server when a user taps **Send Gift** in the app.

---

## 1. Big-Picture Mental Model: Flutter vs. FastAPI Backend

Think of the backend as the **single source of truth** that runs in the cloud and keeps every user's phone synchronized.

| Flutter Concept | Backend Equivalent | Where It Lives in `backend/` |
|---|---|---|
| Screen / API Client (`http.post`, `WebSocket`) | **Router** (receives HTTP/WebSocket calls & checks auth) | `app/routers/*.py` and `app/modules/*/router.py` |
| State / Controller (`WalletController`) | **Service** (runs business rules & database queries) | `app/services/*.py` and `app/modules/*/service.py` |
| Dart DTO / `fromJson` & `toJson` | **Pydantic Schema** (validates JSON in & formats JSON out) | `app/schemas/*.py` and `app/modules/*/schemas.py` |
| Local Model + `SharedPreferences` | **SQLAlchemy Model -> MySQL InnoDB Table** (persistent storage) | `app/models/*.py` and `app/modules/*/models.py` |
| `Stream` / `StreamController` | **Realtime Connection Manager** (pushes live WebSocket JSON events) | `app/realtime/connection_manager.py` |
| `api_config.dart` / `.env` | **Settings** (loads secrets & URLs from `.env`) | `app/core/config.py` |

### How One Request Travels Through the Backend

```text
Flutter App (HTTP + Bearer JWT)
   │
   ▼
FastAPI App (app/main.py)
   ├─► CORS Middleware & Exception Handlers (app/core/exceptions.py)
   ├─► Router (matches URL, e.g. POST /api/gifts/send)
   │      ├─► Depends(get_current_user)  ──► Decodes JWT & loads User from MySQL
   │      ├─► Depends(get_db)            ──► Opens a scoped MySQL Session
   │      └─► Pydantic Schema            ──► Validates request JSON types & ranges
   ▼
Service Layer (business logic + SQLAlchemy queries inside a DB transaction)
   │
   ├─► MySQL Database (26 InnoDB tables in `tivoo`)
   └─► Optional side effects after commit:
          ├─► RealtimeConnectionManager ──► Pushes WebSocket events (/ws/live, /ws/pk, /ws/dm)
          └─► NotificationService       ──► Persists alert & dispatches FCM push
```

---

## 2. Core Application Wiring (`app/main.py` & `app/core/config.py`)

### Startup & Lifecycle (`app/main.py`)
`create_app()` builds the `FastAPI` instance and wires everything together:

1. **Lifespan (`lifespan`)**:
   - Ensures local media storage directory exists (if `STORAGE_BACKEND=local`).
   - Calls `init_db()` (`app/db/session.py`), which imports all ORM models and runs `Base.metadata.create_all(bind=engine)` so all 26 MySQL tables exist.
   - Binds the running async event loop to `realtime_hub.set_event_loop(...)` so synchronous service functions can safely push WebSocket messages.
   - On server shutdown, cleanly shuts down `transcoder_service` (FFmpeg worker pool).
2. **Middleware & Static Mounts**:
   - **CORS Middleware**: Configured from `ALLOWED_ORIGINS`.
   - **Global Exception Handlers**: Converts app errors (`BadRequestError`, `NotFoundError`, `ForbiddenError`, etc.) into consistent JSON error responses.
   - **Static Mounts**: `/static` serves web portal assets (`backend/static`), and `/media` serves locally stored avatars, covers, and videos when `storage_backend == "local"`.
3. **Router Registration**:
   Registers 19 `APIRouter` objects covering Web/Health, Auth, Profiles, Users, Follows, Videos, Feed, Comments, Live Gateway, PK Battle, Wallet, Gifts, Webhooks, Live Chat, DMs, WebSockets, Leaderboards, VIP, and Notifications.

### Configuration (`app/core/config.py`)
`Settings` uses `pydantic-settings` to read `backend/.env` (case-insensitive) into strongly typed attributes, cached via `@lru_cache` in `get_settings()`:

- **App & Server**: `app_name`, `app_env`, `app_debug`, `api_host`, `api_port`, `public_base_url`, `allowed_origins`.
- **MySQL Database**: `db_host`, `db_port` (`3306`), `db_name`, `db_user`, `db_password`, `db_charset` (`utf8mb4`), `db_pool_size`, `db_max_overflow`. Computed `database_url` builds `mysql+pymysql://...`.
- **Security & JWT**: `jwt_secret_key` (min 32 chars), `jwt_algorithm` (`HS256`), `access_token_expire_minutes` (`43200` = 30 days), `refresh_token_expire_days` (`180` days), OTP expiry/length/attempt limits.
- **Email & SMS OTP**: Gmail SMTP (`mail_sender`, `mail_app_password`), `resend_api_key`, `brevo_api_key`; SMS (`sms_provider`: `none | twilio | webhook`).
- **Storage & FFmpeg Transcoding**: `storage_backend` (`local | s3 | r2`), upload limits (`max_video_upload_mb=500`, `max_image_upload_mb=15`), S3/R2 bucket credentials, `cdn_public_base_url`, `ffmpeg_bin`, `ffprobe_bin`, `hls_segment_seconds`, `enable_auto_transcode`.
- **Live Streaming Gateway**: `live_media_provider` (`livekit | agora | rtmp`), LiveKit (`livekit_url`, `livekit_api_key`, `livekit_api_secret`), Agora (`agora_app_id`, `agora_app_certificate`), RTMP/HLS URLs & webhook secret, `rtc_token_expire_seconds`.
- **PK Battle Engine**: `pk_default_round_seconds` (`300`), `pk_min_round_seconds` (`30`), `pk_max_round_seconds` (`3600`).
- **Wallet, Gifts, Payments & Payouts**: `gift_coin_to_diamond_rate` (`0.70`), `diamond_to_currency_rate` (`0.50`), `payout_currency` (`INR`), `min_withdrawal_diamonds` (`100`), plus Stripe, Google Play, and Apple IAP keys/secrets.
- **Push Notifications (FCM HTTP v1)**: `fcm_project_id`, `fcm_service_account_path`, `fcm_service_account_json`, `fcm_http_timeout_seconds`.
- **Admin Access**: `admin_emails` (comma-separated emails granted admin access alongside users with `"admin"` in `User.roles`).

---

## 3. Authentication & Security Basics (`app/core/security.py`)

When a user logs in on Flutter, the backend returns an `accessToken` (JWT) and a `refreshToken`:

- Flutter sends `Authorization: Bearer <accessToken>` on protected REST requests.
- Protected endpoints use FastAPI dependencies:
  - `Depends(get_current_user)` — requires a valid access JWT and active user; otherwise returns HTTP `401 Unauthorized`.
  - `Depends(get_optional_current_user)` — returns `User` if logged in, or `None` for anonymous browsing (e.g., public video feeds or profiles).
  - `Depends(require_admin_user)` — checks `is_admin_user()` (`"admin"` role or email in `ADMIN_EMAILS`), returning `403 Forbidden` otherwise.
- Passwords are hashed with **bcrypt** (`rounds=12`). OTPs and refresh tokens are stored as **HMAC-SHA256** hashes keyed with `jwt_secret_key` (never plain text).

---

## 4. Modules, Endpoints & Database Tables

The backend tracks **26 MySQL InnoDB tables** (`utf8mb4_unicode_ci`) organized into the web portal plus 8 core domain modules.

---

### Module 0: Web Portal & Health Diagnostics
- **Router**: `app/routers/web.py` (`router`)
- **Purpose**: Serves the creator web portal HTML page and a live diagnostics endpoint so you can verify DB, FFmpeg, email OTP, streaming provider, payments, and FCM status in one call.
- **Tables**: None (checks DB health with `SELECT 1` in `app/db/session.py`).

| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/` | Public | Renders `templates/index.html` creator portal. |
| `GET` | `/api/health` | Public | Returns live status for MySQL, storage, FFmpeg/FFprobe, Email OTP provider (`resend`/`brevo`/`smtp`), LiveKit/Agora/RTMP, Stripe/Google/Apple IAP, and FCM. |

---

### Module 1: Authentication, Profiles & Social Graph
- **Routers**:
  - `app/routers/auth.py` (`/api/auth`)
  - `app/routers/profiles.py` (`/api/profiles`, `/api/users`, `/api/follows`)
- **Services**: `app/services/auth_service.py`, `app/services/profile_service.py`, `app/services/email_service.py`, `app/services/sms_service.py`
- **Models (`app/models/user.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `users` | Account credentials & profile: `id` (UUID PK), `name`, `username` (unique), `email` (unique), `phone_number` (unique), `password_hash`, `bio`, `about_me`, `links` (JSON), `gender`, `date_of_birth`, `category`, `avatar_url`, `cover_background_url`, `roles` (JSON, e.g. `["Creator"]`), verification & privacy flags (`is_verified`, `is_email_verified`, `is_phone_verified`, `is_private`, `is_online`, `is_active`), cached counters (`following_count`, `followers_count`, `likes_count`, `live_streams_count`, `total_views`), timestamps. |
| `otp_codes` | Hashed 6-digit OTPs: `id`, `user_id` (FK -> `users.id`), `channel` (`email` \| `phone`), `target`, `purpose` (`login` \| `verify_email` \| `verify_phone` \| `reset_password`), `code_hash`, `attempts`, `max_attempts`, `is_used`, `expires_at`. |
| `refresh_tokens` | Persistent login sessions: `id` (JTI), `user_id` (FK -> `users.id`), `token_hash` (unique), `device_info`, `is_revoked`, `expires_at`. |
| `follows` | Directed follower graph (`uq_follow_pair` on `follower_id`, `following_id`): `status` (`requested` \| `following` \| `blocked`), `is_close_friend`, `is_muted`, `requested_at`, `followed_at`. |
| `user_settings` | One row per account: `preferences` (JSON), `tokens_valid_after` (older access tokens are rejected), `deactivated_at`. |

#### Endpoints — Authentication (`/api/auth`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `POST` | `/api/auth/register` | Public | Creates a `users` row, optionally sends email verification OTP, returns JWT `TokenResponse`. |
| `POST` | `/api/auth/login` | Public | Authenticates via email, username, or phone + password; issues access & refresh tokens. |
| `POST` | `/api/auth/email/send-otp` | Public | Generates 6-digit OTP, stores hash in `otp_codes`, emails via Resend/Brevo/SMTP. |
| `POST` | `/api/auth/email/verify-otp` | Public | Validates email OTP, marks email verified / logs user in, returns `TokenResponse`. |
| `POST` | `/api/auth/phone/send-otp` | Public | Generates and sends SMS OTP via configured `sms_provider`. |
| `POST` | `/api/auth/phone/verify-otp` | Public | Validates phone OTP and returns `TokenResponse`. |
| `POST` | `/api/auth/reset-password` | Public | Resets password using a verified email/phone OTP. |
| `POST` | `/api/auth/refresh` | Public | Validates & rotates `refreshToken` in `refresh_tokens`, returns new token pair. |
| `POST` | `/api/auth/logout` | Bearer | Revokes the supplied refresh token (or all active tokens for the user). |
| `GET` | `/api/auth/me` | Bearer | Returns authenticated user's profile with private email/phone fields. |
| `POST` | `/api/auth/change-password` | Bearer | Checks `currentPassword`, sets `newPassword`, ends every other session, returns a new `TokenResponse`. |
| `POST` | `/api/auth/logout-others` | Bearer | Ends every other session and returns a new `TokenResponse`. |
| `POST` | `/api/auth/deactivate` | Bearer | Hides the account and its content until the owner logs in again. |
| `POST` | `/api/auth/delete-account` | Bearer | Checks `password`, erases content and personal data, keeps financial records. 409 while a withdrawal is pending. |
| `GET`/`PATCH` | `/api/settings/me` | Bearer | Reads or partially updates account preferences (notifications, activity status, live, gifts). |

#### Endpoints — Profiles & Follows (`/api/profiles`, `/api/users`, `/api/follows`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/profiles/me` and `/api/users/me` | Bearer | Returns the signed-in user's full profile (two route aliases to the same handler). |
| `PATCH` | `/api/profiles/me` | Bearer | Updates name, username, bio, `about_me`, links, gender, `dateOfBirth`, category, roles, privacy, or online status. |
| `POST` | `/api/profiles/me/avatar` | Bearer | Uploads avatar image (multipart `file`, max `max_image_upload_mb`) to storage & updates `avatar_url`. |
| `DELETE` | `/api/profiles/me/avatar` | Bearer | Clears `avatar_url` and deletes the stored avatar object/file if present. |
| `POST` | `/api/profiles/me/cover` | Bearer | Uploads cover image (multipart `file`) to storage & updates `cover_background_url`. |
| `DELETE` | `/api/profiles/me/cover` | Bearer | Clears `cover_background_url` and deletes the stored cover object/file if present. |
| `GET` | `/api/profiles/check-username` | Optional | Validates handle syntax and returns `available` status (excluding signed-in user). |
| `GET` | `/api/profiles/search` | Optional | Searches active creators in `users` by `q` (name/username, excluding viewer) and `limit`. |
| `GET` | `/api/profiles/{identifier}` | Optional | Fetches a profile by UUID `id` or `username`. |
| `GET` | `/api/follows/requests` | Bearer | Lists pending incoming follow requests (for private accounts). |
| `POST` | `/api/follows/{user_id}` | Bearer | Follows a user immediately, or creates a `requested` entry if target `is_private`. |
| `DELETE` | `/api/follows/followers/{follower_id}` | Bearer | Removes an accepted incoming follower from the signed-in user's followers list and decrements counts. |
| `DELETE` | `/api/follows/{user_id}` | Bearer | Unfollows a user or cancels a pending follow request. |
| `POST`/`DELETE` | `/api/follows/{user_id}/block` | Bearer | Blocks or unblocks a user. Blocking removes follows in both directions. |
| `GET` | `/api/follows/blocked` | Bearer | Lists the accounts the signed-in user has blocked. |
| `POST` | `/api/follows/{requester_id}/accept` | Bearer | Accepts a pending incoming follow request. |
| `POST` | `/api/follows/{requester_id}/decline` | Bearer | Declines and deletes a pending incoming follow request. |
| `GET` | `/api/follows/{user_id}/followers` | Optional | Lists accepted followers for `user_id`. |
| `GET` | `/api/follows/{user_id}/following` | Optional | Lists accepted accounts followed by `user_id`. |

---

### Module 2: Reels Video Hosting & Algorithmic Feed
- **Routers**: `app/routers/videos.py` (`/api/videos`, `/api/feed`, `/api/comments`)
- **Services**: `app/services/feed_service.py`, `app/services/storage_service.py`, `app/services/transcoder_service.py`
- **Models (`app/models/video.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `videos` | Reel metadata & playback URLs: `id`, `author_id` (FK -> `users.id`), `caption`, `category`, `hashtags` (JSON), `audience`, `allow_comments`, `allow_downloads`, `allow_share`, `location`, `music_title`, `snap_lens_name`, storage keys (`storage_backend`, `raw_storage_key`, `video_storage_key`, `hls_storage_prefix`, `thumbnail_storage_key`), URLs (`video_url`, `hls_url`, `thumbnail_url`), media metadata (`duration_seconds`, `width`, `height`, `file_size_bytes`), `transcoding_status` (`pending` \| `processing` \| `ready` \| `failed`), counters (`likes_count`, `comments_count`, `views_count`, `shares_count`). |
| `video_likes` | Unique (`video_id`, `user_id`) join table tracking likes on reels. |
| `video_comments` | Comments & replies: `id`, `video_id`, `user_id`, `parent_comment_id` (self-FK for nested replies), `text`, `likes_count`, `created_at`. |
| `comment_likes` | Unique (`comment_id`, `user_id`) join table tracking likes on comments. |

#### Endpoints (`/api/videos`, `/api/feed`, `/api/comments`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/videos` | Optional | Lists reels filtered by `feed_type` (`for_you` \| `following`), `category`, `q`, `author_id`, paginated. |
| `POST` | `/api/videos` | Optional | Multipart upload (`video`, optional `thumbnail`, form metadata). Saves raw file and queues FFmpeg H.264/HLS transcoding. |
| `GET` | `/api/videos/{video_id}` | Optional | Fetches single reel metadata, URLs, and current transcoding status. |
| `DELETE` | `/api/videos/{video_id}` | Bearer | Deletes reel owned by current user from storage and MySQL. |
| `POST` | `/api/videos/{video_id}/like` | Bearer | Toggles like in `video_likes` and updates `videos.likes_count`. |
| `POST` | `/api/videos/{video_id}/view` | Public | Increments `videos.views_count`. |
| `GET` | `/api/videos/{video_id}/comments` | Optional | Lists comments for a reel ordered newest-first. |
| `POST` | `/api/videos/{video_id}/comments` | Bearer | Adds a top-level comment or reply (`parent_comment_id`). |
| `GET` | `/api/feed/for-you` | Optional | For You feed: engagement, recency and follows, reels under 24 h boosted, your own reel pinned first for 15 min. Pass a new random `seed` on each refresh to mix the order, and the same seed for every page of it. |
| `GET` | `/api/feed/following` | Bearer | Chronological feed of reels from accounts the current user follows. |
| `DELETE` | `/api/comments/{comment_id}` | Bearer | Deletes a comment (allowed for comment author or video owner). |
| `POST` | `/api/comments/{comment_id}/like` | Bearer | Toggles like state on a comment in `comment_likes`. |

---

### Module 3: Live Streaming Gateway
- **Router**: `app/modules/live_gateway/router.py` (`/api/live`)
- **Service & Media Tokens**: `app/modules/live_gateway/service.py`, `app/modules/live_gateway/media_tokens.py`
- **Models (`app/modules/live_gateway/models.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `live_rooms` | Live stream room session: `id`, `host_id` (FK -> `users.id`), `room_key` (unique), `title`, `category`, `cover_url`, `provider` (`livekit` \| `agora` \| `rtmp`), `status` (`scheduled` \| `live` \| `ended`), `stream_key_hash`, `stream_key_masked`, `rtmp_ingest_url`, `playback_hls_url`, toggles (`allow_chat`, `allow_gifts`, `allow_pk`), `active_filter` (colour filter/frame everyone sees, default `none`), stats (`viewer_count`, `peak_viewers`, `likes_count`, `total_gifts_diamonds`), `started_at`, `ended_at`. |
| `live_participants` | Active/historical room attendees (`uq_live_participant` on `room_id`, `user_id`): `role` (`host` \| `cohost` \| `viewer`), `is_active`, `joined_at`, `last_heartbeat_at`, `left_at`. |
| `live_room_bans` | Viewers the host removed from one room (`uq_live_room_ban` on `room_id`, `user_id`): `banned_by` (the host, from the token), `created_at`. Banned users can't rejoin or comment in that room. |

#### Endpoints (`/api/live`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/live/rooms` | Optional Bearer | Lists live rooms filtered by `status_filter` (`live` \| `scheduled` \| `ended` \| `all`), `category`, `q`. Signed in: hosts you follow first, blocked hosts hidden. |
| `POST` | `/api/live/rooms/cover` | Bearer | Uploads custom stream cover image (`file`), returns `{"coverUrl": ...}`. |
| `POST` | `/api/live/rooms` | Bearer | Creates a `live_rooms` row and returns unmasked RTMP stream key + ingest/playback URLs. |
| `GET` | `/api/live/rooms/{room_id}` | Public | Gets room metadata, playback URL, live viewer count, `activeFilter` and `pinnedMessage`. |
| `POST` | `/api/live/rooms/{room_id}/start` | Bearer | Marks room `status = "live"` and triggers FCM "went live" push notifications to followers. |
| `POST` | `/api/live/rooms/{room_id}/end` | Bearer | Ends broadcast (`status = "ended"`), closes participant sessions, broadcasts room-end event. |
| `POST` | `/api/live/rooms/{room_id}/rotate-key` | Bearer | Generates a new private RTMP stream key for the room. |
| `POST` | `/api/live/rooms/{room_id}/host-token` | Bearer | Issues publisher WebRTC token (LiveKit JWT or Agora 007) for the room host. |
| `POST` | `/api/live/rooms/{room_id}/join` | Bearer | Refuses blocked or removed users; marks viewer active in `live_participants`, updates `viewer_count`, returns a watch-only RTC token (no publish, no data). |
| `POST` | `/api/live/rooms/{room_id}/leave` | Bearer | Marks viewer inactive and decrements `viewer_count`. |
| `POST` | `/api/live/rooms/{room_id}/like` | Bearer | Increments room `likes_count` and broadcasts heart event over WebSocket. |
| `PATCH` | `/api/live/rooms/{room_id}/settings` | Bearer (host) | `{allowChat?, activeFilter?}`: turn comments on/off, change the filter. Broadcasts `room_settings_updated`. |
| `POST` | `/api/live/rooms/{room_id}/pin` | Bearer (host) | `{messageId \| null}`: pin one comment (or unpin). Broadcasts `live_pinned`. |
| `GET` | `/api/live/rooms/{room_id}/viewers` | Bearer | People watching now (newest first, blocked people hidden). |
| `POST` | `/api/live/rooms/{room_id}/viewers/{user_id}/remove` | Bearer (host) | Removes a viewer (adds `live_room_bans`, disconnects them from LiveKit). Broadcasts `viewer_removed`. |
| `GET` | `/api/live/rooms/{room_id}/summary` | Bearer (host) | Duration, peak/total viewers, likes, comments, new followers, gift diamonds. |
| `POST` | `/api/live/livekit/webhook` | LiveKit signature | LiveKit `participant_joined`/`participant_left`/`room_finished`; JWT signed with `LIVEKIT_API_SECRET` carrying the body's sha256. Keeps viewer counts true, broadcasts `host_connection`. |
| `POST` | `/api/live/rtmp/webhook` | Header Secret | Receives Nginx-RTMP / SRS / MediaMTX `on_publish` and `on_done` hooks (verified via `X-Rtmp-Secret`). |

---

### Module 4: Real-Time PK Battle Engine
- **Router**: `app/modules/pk_battle/router.py` (`/api/pk`)
- **Service**: `app/modules/pk_battle/service.py`
- **Models (`app/modules/pk_battle/models.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `pk_queue_entries` | Auto-matchmaking queue (`host_id` unique): `room_id` (FK -> `live_rooms.id`), `preferred_duration_seconds`, `status` (`waiting` \| `matched` \| `cancelled`), `matched_battle_id`. |
| `pk_battles` | PK battle state: `id`, `host_a_id`, `host_b_id`, `room_a_id`, `room_b_id`, `status` (`pending` \| `active` \| `ended` \| `declined`), `duration_seconds`, `host_a_score`, `host_b_score`, `winner_id`, `is_draw`, `started_at`, `ends_at`, `ended_at`. |
| `pk_score_events` | Audit log of every score jump: `id`, `battle_id` (FK -> `pk_battles.id`), `target_host_id`, `sender_id`, `gift_transaction_id`, `points_added`, `host_a_score_after`, `host_b_score_after`. |

#### Endpoints (`/api/pk`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `POST` | `/api/pk/queue/join` | Bearer | Enters atomic matchmaking queue (`SELECT ... FOR UPDATE`); pairs immediately if a waiting opponent exists. |
| `DELETE` | `/api/pk/queue/leave` | Bearer | Cancels waiting status in `pk_queue_entries`. |
| `POST` | `/api/pk/challenges` | Bearer | Sends a direct PK challenge (`pending`) to another host. |
| `POST` | `/api/pk/battles/{battle_id}/accept` | Bearer | Accepts pending challenge, sets `status = "active"`, starts timer (`started_at`/`ends_at`), notifies hosts/followers. |
| `POST` | `/api/pk/battles/{battle_id}/decline` | Bearer | Declines or withdraws a pending PK challenge. |
| `POST` | `/api/pk/battles/{battle_id}/score` | Bearer | Adds points directly to Host A or Host B in an active PK battle and broadcasts score bar update. |
| `POST` | `/api/pk/battles/{battle_id}/end` | Bearer | Settles battle and computes `winner_id` or `is_draw` from MySQL scores. |
| `GET` | `/api/pk/battles` | Public | Lists battles filtered by `status_filter` (`active` \| `pending` \| `ended` \| `all`) and auto-settles expired battles. |
| `GET` | `/api/pk/battles/{battle_id}` | Public | Fetches current PK battle scores, remaining countdown seconds, and outcome. |

---

### Module 5: Virtual Gifts, Wallet Ledger, IAP & Creator Payouts
- **Routers**: `app/modules/wallet_gifts/router.py` (`/api/wallet`, `/api/gifts`, `/api/webhooks`)
- **Service & Webhooks**: `app/modules/wallet_gifts/service.py`, `app/modules/wallet_gifts/webhooks.py`
- **Models (`app/modules/wallet_gifts/models.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `user_wallets` | One wallet per user (`user_id` PK & FK -> `users.id`): `coins_balance` (CHECK `>= 0`), `diamonds_balance` (CHECK `>= 0`), `total_coins_spent`, `total_diamonds_earned`, `vip_level`, `updated_at`. |
| `coin_packages` | Coin top-up SKUs: `id`, `code` (unique), `title`, `coins_amount`, `bonus_coins`, `price_cents`, `currency`, `store_product_id` (Google/Apple SKU), `is_popular`, `is_active`. |
| `gift_catalog` | Virtual gifts: `id`, `code` (unique), `name`, `category`, `icon`, `animation_url`, `coin_cost`, `diamond_value`, `tagline`, `sort_order`, `is_active`. |
| `gift_transactions` | Immutable gift send records: `id`, `idempotency_key` (unique nullable), `sender_id`, `receiver_id`, `gift_id`, `live_room_id`, `pk_battle_id`, `quantity`, `total_coins`, `diamonds_credited`, `combo_streak`, `created_at`. |
| `wallet_ledger_entries` | Double-entry financial ledger: `id`, `user_id`, `entry_type` (e.g. `gift_sent`, `gift_received`, `diamond_convert_debit`, `coin_convert_credit`), `currency` (`coins` \| `diamonds`), `delta_amount` (+/-), `balance_after`, `reference_type`, `reference_id`, `description`. |
| `payment_orders` | IAP & Stripe top-up orders: `id`, `user_id`, `package_id`, `provider` (`stripe` \| `google_play` \| `apple_iap`), `provider_order_id`, `provider_event_id` (unique idempotency), `amount_cents`, `currency`, `coins_credited`, `status`, `raw_payload` (JSON). |
| `payout_requests` | Creator diamond withdrawals: `id`, `user_id`, `diamonds_amount`, `payout_amount` (`Numeric(12,2)`), `currency`, `payout_method` (`bank_transfer` \| `upi` \| `paypal`), `account_details` (JSON), `status` (`pending` \| `paid` \| `rejected`), `admin_note`, `reviewed_by_id`, `reviewed_at`. |

#### Endpoints — Gifts (`/api/gifts`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/gifts` | Public | Lists active gifts in `gift_catalog` (optional `category` filter). |
| `POST` | `/api/gifts` | Admin | Creates a new virtual gift in `gift_catalog`. |
| `POST` | `/api/gifts/send` | Bearer | Executes an ACID gift transfer (see Section 5 for full step-by-step flow). |

#### Endpoints — Wallet & Payouts (`/api/wallet`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/wallet/me` | Bearer | Fetches user's Coins, Diamonds, total spent/earned, and VIP level (auto-creates wallet if missing). |
| `GET` | `/api/wallet/ledger` | Bearer | Paginated ledger entries (`wallet_ledger_entries`) newest-first. |
| `GET` | `/api/wallet/packages` | Public | Lists active coin top-up packages. |
| `POST` | `/api/wallet/packages` | Admin | Adds a new coin recharge package. |
| `POST` | `/api/wallet/convert-diamonds` | Bearer | Atomically converts creator Diamonds into Coins (1:1) with ledger entries. |
| `POST` | `/api/wallet/topup/stripe-session` | Bearer | Creates a pending `PaymentOrder` and Stripe Checkout session URL. |
| `POST` | `/api/wallet/topup/google-play/verify` | Bearer | Verifies Google Play `purchaseToken` with Google Publisher API and credits Coins. |
| `POST` | `/api/wallet/topup/apple/verify` | Bearer | Verifies Apple App Store receipt with Apple servers and credits Coins. |
| `POST` | `/api/wallet/payouts` | Bearer | Locks creator wallet, deducts (escrows) Diamonds, creates `pending` `PayoutRequest`. |
| `GET` | `/api/wallet/payouts/me` | Bearer | Lists the signed-in creator's payout requests. |
| `POST` | `/api/wallet/payouts/{payout_id}/review` | Admin | Approves (`paid`) or rejects (refunds escrowed Diamonds) a payout request. |

#### Endpoints — Payment Webhooks (`/api/webhooks`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `POST` | `/api/webhooks/stripe` | `Stripe-Signature` | Verifies Stripe HMAC signature and idempotently credits Coins. |
| `POST` | `/api/webhooks/google-play` | `X-Google-Play-Secret` | Processes Google Play Real-Time Developer Notifications (RTDN). |
| `POST` | `/api/webhooks/apple-iap` | `X-Apple-Webhook-Secret` | Processes signed App Store Server Notification v2 JWS payloads. |

---

### Module 6: Live Chat, Bullet Barrage, Direct Messaging & WebSockets
- **Routers**: `app/modules/chat_realtime/router.py` (`chat_router` `/api/chat`, `dm_router` `/api/dm`, `ws_router` `/ws/*`)
- **Service & Hub**: `app/modules/chat_realtime/service.py`, `app/realtime/connection_manager.py`
- **Models (`app/modules/chat_realtime/models.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `live_chat_messages` | Persisted live stream chat: `id`, `room_id` (FK -> `live_rooms.id`), `sender_id` (FK -> `users.id`), `message_type` (`chat` \| `barrage` \| `system` \| `heart`), `content`, `color_hex`, `is_pinned`, `created_at`. |
| `dm_conversations` | 1-on-1 DM threads (`uq_dm_participant_pair` on `participant_a_id`, `participant_b_id`): `last_message_text`, `last_message_at`, `created_at`. |
| `dm_messages` | Individual DMs: `id`, `conversation_id` (FK -> `dm_conversations.id`), `sender_id`, `recipient_id`, `message_type` (`text` \| `image` \| `heart`), `content`, `media_url`, `is_read`, `read_at`, `created_at`. |

#### Endpoints — REST Chat & DMs (`/api/chat`, `/api/dm`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/chat/live/{room_id}/messages` | Public | Fetches recent persisted chat & barrage messages for a live room. |
| `POST` | `/api/chat/live/{room_id}/messages` | Bearer | Saves a live chat/barrage message in MySQL and broadcasts via `/ws/live/{room_id}`. |
| `GET` | `/api/dm/conversations` | Bearer | Lists the user's DM inbox threads ordered by `last_message_at`. |
| `GET` | `/api/dm/with/{peer_id}/messages` | Bearer | Fetches paginated DM history with `peer_id` and marks incoming messages read. |
| `POST` | `/api/dm/with/{peer_id}/messages` | Bearer | Persists DM, pushes via `/ws/dm`, and dispatches an FCM notification. `messageType: "reel"` with `videoId` shares a reel the sender can watch (refused if the creator turned sharing off); replies carry a `reel` preview only for viewers allowed to watch it. |
| `POST` | `/api/dm/conversations/{conversation_id}/read` | Bearer | Marks all unread incoming messages in a conversation as read. |

#### Endpoints — Real-Time WebSockets (`ws_router`)
| Protocol & Path | Auth | Client Frames -> Server Events |
|---|---|---|
| `WS /ws/live/{room_id}` | Optional (`?token=` or `Authorization: Bearer ...`; required to send chat) | Accepts `{"type": "ping"}` (-> `pong`) and `{"type": "chat" \| "barrage" \| "heart", "content": "...", "colorHex": "..."}`. Receives `chat`, `gift_sent`, viewer count updates, `pk_score_updated`, etc. |
| `WS /ws/pk/{battle_id}` | Public | Subscribes to channel `pk:{battle_id}`. Accepts `{"type": "ping"}` (-> `pong`). Receives `pk_score_updated` and battle settlement events. |
| `WS /ws/dm` | Required (`?token=` or `Bearer`; closes with `4401` if invalid) | Accepts `{"type": "ping"}` and `{"type": "send_dm", "recipientId": "...", "messageType": "text", "content": "...", "mediaUrl": ...}`. Receives real-time DMs and alerts. |

---

### Module 7: Leaderboards & VIP Gifter Levels
- **Routers**: `app/modules/leaderboards_vip/router.py` (`/api/leaderboards`, `/api/vip`)
- **Service**: `app/modules/leaderboards_vip/service.py`
- **Model (`app/modules/leaderboards_vip/models.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `vip_level_configs` | VIP tier thresholds & perks: `level` (integer PK, not auto-increment), `name`, `tier_bracket` (e.g. `bronze`), `min_coins_spent` (unique, indexed), `badge_color_hex`, `frame_url`, `perks` (JSON list), `is_active`. |

*(Note: Leaderboards compute rankings directly via SQL aggregations over `gift_transactions` joined with `users` and `user_wallets`, filtered by `daily`, `weekly`, or `monthly` UTC time windows.)*

#### Endpoints (`/api/leaderboards`, `/api/vip`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `GET` | `/api/leaderboards/gifters` | Public | Ranks top gifters by `total_coins` spent (`period=daily\|weekly\|monthly`, `limit`). |
| `GET` | `/api/leaderboards/streamers` | Public | Ranks top streamers by `diamonds_credited` earned (`period=daily\|weekly\|monthly`, `limit`). |
| `GET` | `/api/vip/tiers` | Public | Lists all configured VIP tiers and coin thresholds from `vip_level_configs`. |
| `POST` | `/api/vip/tiers` | Admin | Creates or updates a VIP tier milestone. |
| `GET` | `/api/vip/me` | Bearer | Returns the signed-in user's current VIP level, spent coins, and progress to next tier. |
| `GET` | `/api/vip/users/{user_id}` | Public | Returns any user's computed VIP gifter level and badge status. |

---

### Module 8: Push Notifications (FCM HTTP v1)
- **Router**: `app/modules/notifications_fcm/router.py` (`/api/notifications`)
- **Service & Client**: `app/modules/notifications_fcm/service.py`, `app/modules/notifications_fcm/fcm_client.py` (uses Google Service Account RS256 OAuth2 -> FCM HTTP v1 API)
- **Models (`app/modules/notifications_fcm/models.py`)**:

| Table | Purpose & Key Columns |
|---|---|
| `device_push_tokens` | Mobile push tokens: `id`, `user_id` (FK -> `users.id`), `platform` (`android` \| `ios` \| `web`), `fcm_token` (unique), `device_id`, `is_active`, `last_seen_at`. |
| `push_notifications` | In-app notification inbox: `id`, `user_id` (recipient), `actor_id` (triggering user, nullable), `notification_type`, `title`, `body`, `data_payload` (JSON), `fcm_status` (`pending` etc.), `fcm_error`, `is_read`, `read_at`, `created_at`. |

#### Endpoints (`/api/notifications`)
| Method | Path | Auth | What It Does |
|---|---|---|---|
| `POST` | `/api/notifications/devices` | Bearer | Registers or refreshes an Android/iOS/Web FCM token for the signed-in user. |
| `DELETE` | `/api/notifications/devices` | Bearer | Deactivates an `fcmToken` (typically called on logout). |
| `GET` | `/api/notifications` | Bearer | Lists paginated notifications for the current user (`unread_only` filter supported). |
| `POST` | `/api/notifications/{notification_id}/read` | Bearer | Marks a single notification as read. |
| `POST` | `/api/notifications/read-all` | Bearer | Marks all unread notifications for the user as read. |

---

## 5. Deep Dive: Request Flow for Sending a Gift (`POST /api/gifts/send`)

Sending a virtual gift is the most important workflow in Tivoo because **real virtual currency, creator payouts, VIP rank, PK scores, live room animations, and push notifications** all depend on it never double-charging or corrupting balances.

### End-to-End Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant Flutter as Flutter Client
    participant Router as wallet_gifts/router.py
    participant Sec as core/security.py
    participant Svc as WalletGiftsService.send_gift
    participant DB as MySQL (InnoDB Row Locks)
    participant Hub as RealtimeConnectionManager
    participant FCM as NotificationService

    Flutter->>Router: POST /api/gifts/send (Bearer JWT + SendGiftRequest)
    Router->>Sec: Depends(get_current_user)
    Sec->>DB: Load active User by JWT `sub`
    Router->>Svc: send_gift(db, sender, payload)

    Svc->>Svc: Reject if receiverId == sender.id
    alt payload.idempotencyKey provided & already exists
        Svc->>DB: Query GiftTransaction by idempotency_key
        Svc-->>Flutter: Return existing SendGiftResponse (no double charge!)
    end

    Svc->>DB: Validate active GiftCatalog & active receiver User
    opt payload.liveRoomId provided
        Svc->>DB: SELECT live_rooms ... FOR UPDATE (check not ended & allow_gifts)
    end
    opt payload.pkBattleId provided
        Svc->>DB: SELECT pk_battles ... FOR UPDATE (auto-settle if expired, verify active & host)
    end

    Note over Svc,DB: Deadlock-free locking: sort [sender.id, receiver.id] ascending
    Svc->>DB: SELECT user_wallets WHERE user_id IN (...) ORDER BY user_id ASC FOR UPDATE
    Svc->>Svc: Verify sender.coins_balance >= gift.coin_cost * quantity

    Svc->>DB: Debit sender coins, increment total_coins_spent, recompute VIP level
    Svc->>DB: Credit receiver diamonds, increment total_diamonds_earned
    Svc->>DB: INSERT gift_transactions & 2x wallet_ledger_entries
    Svc->>DB: Update live_rooms.total_gifts_diamonds & pk_battles / pk_score_events (if active)
    Svc->>DB: COMMIT TRANSACTION (ACID boundary)

    opt Inside Live Room
        Svc->>Hub: broadcast_room_sync(room.id, "gift_sent", gift_event)
        Hub-->>Flutter: WebSocket event to all viewers in /ws/live/{room_id}
    end
    opt Inside PK Battle
        Svc->>Hub: broadcast_room_sync("pk:{battle_id}", "pk_score_updated", ...)
        Hub-->>Flutter: WebSocket score update to /ws/pk/{battle_id} & host rooms
    end

    Svc->>FCM: notify_gift_received(...) -> save push_notifications + FCM push
    Svc-->>Flutter: 201 Created (SendGiftResponse with updated balances & PK scores)
```

### Step-by-Step Breakdown (Plain English)

1. **Flutter Sends HTTP Request**:
   - The app sends `POST /api/gifts/send` with header `Authorization: Bearer <accessToken>` and JSON body (`SendGiftRequest`):
     - `giftId`, `receiverId`, `quantity` (1–999), optional `liveRoomId`, optional `pkBattleId`, `comboStreak`, and optional `idempotencyKey`.
2. **Router & Dependency Injection (`wallet_gifts/router.py`)**:
   - FastAPI runs `get_current_user` (verifies JWT signature/expiry and confirms `sender.is_active == True`) and `get_db` (opens a MySQL session).
   - Pydantic validates `SendGiftRequest` types and bounds before entering the handler.
3. **Self-Gift & Idempotency Guard (`WalletGiftsService.send_gift`)**:
   - Rejects `payload.receiverId == sender.id` (`400 Bad Request`).
   - If `idempotencyKey` matches an existing row in `gift_transactions`, it immediately returns the previous `SendGiftResponse`. *Why?* Mobile networks often retry after timeouts; idempotency guarantees tapping "Send" once never charges the user twice.
4. **Catalog, Recipient, Live Room & PK Validation**:
   - Confirms `gift` exists in `gift_catalog` with `is_active = True`, and `receiver` exists in `users` with `is_active = True`.
   - If `liveRoomId` is supplied, locks the `live_rooms` row (`WITH FOR UPDATE`), verifying the room isn't `"ended"` and has `allow_gifts = True`.
   - If `pkBattleId` is supplied, locks the `pk_battles` row (`WITH FOR UPDATE`), calls `auto_finalize_if_expired()` in case the round timer just ran out, confirms `status == "active"`, and checks that `receiver.id` is either `host_a_id` or `host_b_id`.
5. **Deadlock-Free Wallet Row Locking (`_lock_wallets`)**:
   - Ensures both `user_wallets` rows exist (`_ensure_wallet_exists`).
   - Sorts `[sender.id, receiver.id]` alphabetically (`sorted(set(user_ids))`) and runs `SELECT ... FROM user_wallets ... ORDER BY user_id ASC FOR UPDATE`.
   - *Why sort user IDs?* If User A gifts User B at the exact same millisecond User B gifts User A, locking in a consistent global order prevents MySQL deadlocks.
6. **Balance Check & Atomic Mutation**:
   - Computes `total_coins = gift.coin_cost * quantity` and `diamonds_credited = gift.diamond_value * quantity`.
   - If `sender_wallet.coins_balance < total_coins`, raises `BadRequestError` and rolls back.
   - Otherwise:
     - Deducts `total_coins` from `sender_wallet.coins_balance` and adds to `total_coins_spent`.
     - Recomputes `sender_wallet.vip_level` by querying `MAX(level)` in `vip_level_configs` where `min_coins_spent <= total_coins_spent`.
     - Adds `diamonds_credited` to `receiver_wallet.diamonds_balance` and `total_diamonds_earned`.
7. **Audit Trail, Double-Entry Ledger & Live/PK Updates**:
   - Inserts 1 row into `gift_transactions` and flushes to get `tx.id`.
   - Inserts **2 rows** into `wallet_ledger_entries` (one negative `gift_sent` entry in `coins` for sender, one positive `gift_received` entry in `diamonds` for receiver).
   - If in a live room, increments `live_rooms.total_gifts_diamonds`.
   - If in an active PK battle, adds `total_coins` to `host_a_score` or `host_b_score` and inserts an audit row in `pk_score_events`.
8. **ACID Commit (`db.commit()`)**:
   - All updates (wallets, transaction, 2 ledger rows, live room total, PK score) commit together as a single atomic unit. If anything failed earlier, MySQL rolls everything back cleanly so coins are never lost without crediting diamonds.
9. **Post-Commit Real-Time WebSocket Broadcasts (`realtime_hub`)**:
   - *Only after* `db.commit()` succeeds:
     - If in a live room, `realtime_hub.broadcast_room_sync(room.id, "gift_sent", gift_event)` pushes the gift animation/combo data to every viewer connected to `/ws/live/{room_id}`.
     - If in a PK battle, `realtime_hub.broadcast_room_sync(...)` pushes `pk_score_updated` to `/ws/pk/{battle_id}` and both hosts' live rooms so the PK score bar animates immediately.
10. **Notification & HTTP Response**:
    - Calls `notification_service.notify_gift_received(...)` to record a `push_notifications` row and send an FCM alert if configured.
    - Returns `201 Created` with `SendGiftResponse` containing `transactionId`, updated `senderCoinsBalance`, `senderVipLevel`, `receiverDiamondsBalance`, and updated `pkHostAScore` / `pkHostBScore` so Flutter can immediately reconcile UI state.

---

## 6. Quick Glossary for Backend Terms

- **ACID Transaction**: Database guarantee that a group of writes (debit sender + credit receiver + write ledger + update PK score) either **all succeed together** or **all roll back together** on error.
- **Row Lock (`SELECT ... FOR UPDATE`)**: Tells MySQL "nobody else can modify this user's wallet row until my transaction commits," preventing race conditions like double-spending when tapping fast.
- **Idempotency Key**: A unique client-generated ID per user action so retrying a failed/timed-out HTTP request returns the original result instead of executing the charge a second time.
- **Double-Entry Ledger (`wallet_ledger_entries`)**: Instead of only mutating a single balance number, every Coin or Diamond movement appends an immutable history row with `delta_amount` and `balance_after` for full financial traceability.
- **Bearer JWT**: A cryptographically signed JSON Web Token sent in `Authorization: Bearer <token>`. The server verifies the signature with `jwt_secret_key` to know who is making the request without storing session state in RAM.
