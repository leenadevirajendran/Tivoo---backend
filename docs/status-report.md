# Tivoo Full-Stack Status Report

Read-only audit of the Flutter app (`/lib`, root repo `Tivoo`) and FastAPI backend (`/backend`, repo `Tivoo---backend`) performed on 2026-12-14. No code was modified, no migrations were run, and no `.env` files or secrets were read.

---

## 1. Connection Map

### 1a. Flutter Backend URLs, Android Network Config, and Hardcoded URLs

- **Primary URL (Hostinger VPS)**: `http://72.62.66.99` (constant `primaryVpsUrl`, overridable at build time via `--dart-define=TIVOO_API_URL=...`)
- **Secondary Failover URL (Render)**: `https://tivoo-backend.onrender.com` (constant `secondaryRenderUrl`, overridable at build time via `--dart-define=TIVOO_SECONDARY_API_URL=...`)

Verbatim from `lib/core/config/api_config.dart`:

```dart
/// Backend configuration with Primary Hostinger VPS and Secondary Render failover.
///
/// Always prefers [primaryBackendUrl] (`http://72.62.66.99` unless overridden via
/// `--dart-define=TIVOO_API_URL=...`) and falls back to [secondaryBackendUrl]
/// (`https://tivoo-backend.onrender.com`) only when the VPS fails or is unreachable.
/// Periodically probes Primary so traffic automatically returns to the VPS once it recovers.
class ApiConfig {
  ApiConfig._();

  static const String _envPrimaryUrl = String.fromEnvironment('TIVOO_API_URL');
  static const String _envSecondaryUrl =
      String.fromEnvironment('TIVOO_SECONDARY_API_URL');

  /// Primary production backend hosted on Hostinger VPS.
  static const String primaryVpsUrl = 'http://72.62.66.99';

  /// Secondary failover backend hosted on Render.
  static const String secondaryRenderUrl = 'https://tivoo-backend.onrender.com';

  static String get primaryBackendUrl =>
      _normalizeBase(_envPrimaryUrl.isNotEmpty ? _envPrimaryUrl : primaryVpsUrl);

  static String get secondaryBackendUrl => _normalizeBase(
    _envSecondaryUrl.isNotEmpty ? _envSecondaryUrl : secondaryRenderUrl,
  );
...
  /// Currently selected backend URL (defaults to Primary Hostinger VPS).
  static String get baseUrl => _activeBaseUrl;
```

`ApiConfig.wsBaseUrl` converts `https://...` -> `wss://...` and `http://...` -> `ws://...` (`ws://72.62.66.99` on VPS, `wss://tivoo-backend.onrender.com` on failover).

**Android cleartext/HTTP config (`android/app/src/main/AndroidManifest.xml` & `android/app/src/main/res/xml/network_security_config.xml`)**:
- **Yes**, Android allows HTTP (`cleartextTrafficPermitted="true"`) specifically for `72.62.66.99`, `localhost`, `127.0.0.1`, and `10.0.2.2`, while blocking cleartext elsewhere (`<base-config cleartextTrafficPermitted="false" />`):

```xml
<network-security-config>
    <base-config cleartextTrafficPermitted="false" />
    <domain-config cleartextTrafficPermitted="true">
        <domain includeSubdomains="false">72.62.66.99</domain>
        <domain includeSubdomains="false">localhost</domain>
        <domain includeSubdomains="false">127.0.0.1</domain>
        <domain includeSubdomains="false">10.0.2.2</domain>
    </domain-config>
</network-security-config>
```

**Hardcoded non-`ApiConfig` URLs elsewhere in `/lib`**:
- No hardcoded backend API/VPS/Render server URLs exist outside `lib/core/config/api_config.dart`.
- Static third-party/placeholder URLs found in `/lib`:
  - `https://images.unsplash.com/photo-...` mock avatars/covers in:
    - `lib/features/settings/domain/models/app_settings_model.dart` (lines 30, 36, 42)
    - `lib/features/activity/data/mock_activity_data.dart` (lines 35, 41, 51, 56, 65, 84, 89, 109, 113)
    - `lib/features/activity/presentation/widgets/top_gifter_banner.dart` (lines 119, 121, 127, 134)
    - `lib/features/video_creator/presentation/widgets/video_filters.dart` (13 filter cover URLs, lines 54-217)
    - `lib/features/live_stream/data/mock_live_comments.dart` (13 mock comment/viewer avatar URLs, lines 12-114)
  - `https://tivoo.app/...` share deep-link URLs in:
    - `lib/features/family/presentation/screens/family_team_screen.dart` (line 20) & `view_family_details_screen.dart` (line 39) (`family_join_link_screen.dart` comment line 10)
    - `lib/features/pk_battle/sheets/pk_sheets.dart` (line 227) & `pk_more_options_sheet.dart` (line 169)
    - `lib/features/live_stream/presentation/screens/live_stream_screen.dart` (line 918) & `viewer_more_options_sheet.dart` (line 156)
    - `lib/features/explore/presentation/screens/video_post_viewer_screen.dart` (line 353) & `explore_reel_card.dart` (line 93)
    - `lib/features/profile/presentation/screens/profile_screen.dart` (line 795)
    - `lib/features/chat_room/chat_room_party_screen.dart` (lines 845-846), `widgets/room_stage_view.dart` (lines 1377-1378), `widgets/room_dialogs.dart` (lines 1353-1354)
  - `https://developers.snap.com/lens-studio/home` in comments only (`video_camera_screen.dart` line 74, `snap_lens_studio_sheet.dart` line 9).

### 1b. Live `/api/health` Checks (`curl -s -m 10`)

1. **Primary Hostinger VPS (`curl -s -m 10 -i http://72.62.66.99/api/health`)**:
   - **Status**: `HTTP/1.1 200 OK` (Nginx `1.28.3 (Ubuntu)`)
   - **Body**:
     ```json
     {"status":"ok","app":"Tivoo API","environment":"production","database":{"connected":true,"host":"srv1995.hstgr.io","port":3306,"name":"u230801302_tivoo"},"storage":{"backend":"local","bucket":null},"transcoding":{"enabled":true,"ffmpegAvailable":true,"ffprobeAvailable":true},"emailOtp":{"sender":"tivoo5477@gmail.com","smtpHost":"smtp.gmail.com","smtpPort":587,"configured":true,"provider":"brevo"},"liveStreaming":{"defaultProvider":"livekit","livekitConfigured":false,"agoraConfigured":false,"rtmpIngestBase":"rtmp://localhost/live"},"payments":{"stripeConfigured":false,"googlePlayConfigured":false,"appleIapConfigured":false},"fcm":{"configured":false}}
     ```
   - **Database status**: `connected: true`, host `srv1995.hstgr.io`, port `3306`, schema `u230801302_tivoo`.

2. **Secondary Render (`curl -s -m 10 -i https://tivoo-backend.onrender.com/api/health`)**:
   - **Initial cold-start attempt (with `-m 10`)**: Timed out (`curl` exit code `28`, HTTP status `000`) because the Render free-tier web service was spun down and took longer than 10 seconds to cold-start.
   - **After Render woke up (`curl -s -m 10 -i` re-run)**:
     - **Status**: `HTTP/2 200` (`server: cloudflare`, `x-render-origin-server: uvicorn`)
     - **Body**:
       ```json
       {"status":"ok","app":"Tivoo API","environment":"production","database":{"connected":true,"host":"srv1995.hstgr.io","port":3306,"name":"u230801302_tivoo"},"storage":{"backend":"local","bucket":null},"transcoding":{"enabled":true,"ffmpegAvailable":true,"ffprobeAvailable":true},"emailOtp":{"sender":"Tivoo5477@gmail.com","smtpHost":"smtp.gmail.com","smtpPort":587,"configured":true,"provider":"brevo"},"liveStreaming":{"defaultProvider":"livekit","livekitConfigured":false,"agoraConfigured":false,"rtmpIngestBase":"rtmp://localhost/live"},"payments":{"stripeConfigured":false,"googlePlayConfigured":false,"appleIapConfigured":false},"fcm":{"configured":false}}
       ```
     - **Database status**: `connected: true`, host `srv1995.hstgr.io`, port `3306`, schema `u230801302_tivoo` (same Hostinger MySQL database as VPS).

### 1c. OpenAPI Path Comparison (`vps_openapi.json` and `render_openapi.json` vs `/backend/app`)

Local FastAPI (`app.main.app.routes`) defines **97 HTTP method+path pairs** and **3 WebSocket routes** (`WS /ws/dm`, `WS /ws/live/{room_id}`, `WS /ws/pk/{battle_id}`), for **100 routes total** (excluding `HEAD`/`OPTIONS`). OpenAPI documents HTTP paths only:
- Local repo HTTP method+path count: **97**
- VPS `/openapi.json` HTTP method+path count: **97**
- Render `/openapi.json` HTTP method+path count: **97**
- Full JSON equality between VPS and Render `/openapi.json`: **`True` (byte-for-byte identical JSON structure)**

Exact comparison results:
1. **(i) Paths in repo missing on VPS**: **None (`[]`)**. Every HTTP route in `/backend/app` is present on the VPS. (Render also misses none: `[]`.)
2. **(ii) Paths on VPS not in repo**: **None (`[]`)**. (Render also has no extra paths: `[]`.)
3. **(iii) Explicit endpoint verification on BOTH VPS and Render**:
   - `DELETE /api/profiles/me/avatar`: **Present** on Repo, VPS, and Render.
   - `GET /api/profiles/check-username`: **Present** on Repo, VPS, and Render.
   - `POST /api/live/rooms/{room_id}/heartbeat`: **Present** on Repo, VPS, and Render.
   - `POST /api/pk/battles/{battle_id}/score`: **Absent (`False`)** on Repo, VPS, and Render.

**Deployment freshness verdict**:
- **VPS (`72.62.66.99`)**: Runs the **latest backend API commit** (`86e7240` routes/schemas such as `NotificationListResponse.unreadCount` are present in its OpenAPI spec; `c6a72aa` added only VPS deploy scripts/docs without changing app routes).
- **Render (`tivoo-backend.onrender.com`)**: **NOT outdated** on API routes/schemas — its OpenAPI JSON is identical to the VPS and the repo (`97/97` HTTP routes and matching schemas). Its only operational issue is free-tier spin-down causing >10s cold starts (first `-m 10` request failed with `curl` exit 28).

### 1d. Database Location and Controlling `DB_*` Setting Names

Per `backend/app/core/config.py`, `backend/.env.example`, `backend/docs/VPS_DEPLOY.md`, and `backend/deploy/setup_vps.sh`:
- The database is supposed to be hosted on **Hostinger MySQL Database Hosting** (external to the VPS, shared by both VPS and Render — confirmed in `VPS_DEPLOY.md`: *"DB_HOST, DB_PORT=3306, DB_NAME, DB_USER, DB_PASSWORD (Hostinger MySQL — same DB as Render!)"* and in `/api/health` reporting `"host": "srv1995.hstgr.io"`, `"name": "u230801302_tivoo"`).
- **Controlling setting names in `backend/app/core/config.py`** (which build `Settings.database_url` -> `mysql+pymysql://...`):
  - `DB_HOST` (required; database hostname, e.g. Hostinger MySQL host)
  - `DB_PORT` (default `3306`)
  - `DB_NAME` (required; schema/database name)
  - `DB_USER` (required; database username)
  - `DB_PASSWORD` (default `""`)
  - `DB_CHARSET` (default `"utf8mb4"`)
  - `DB_POOL_SIZE` (default `10`)
  - `DB_MAX_OVERFLOW` (default `20`)

---

## 2. Endpoint Inventory (All 100 Backend Routes: 97 HTTP + 3 WebSocket)

After scanning every `/api/` and `/ws/` reference in `/lib`, **0 App-only endpoints** remain (the previously removed `POST /api/pk/battles/{battle_id}/score` call was already deleted from Flutter).

| Path | Method | Feature | Called by Flutter App | Backend Test | Status |
|---|---|---|---|---|---|
| `/` | `GET` | Root upload/debug page | No | Yes (`test_api.py`) | `Backend only` |
| `/api/health` | `GET` | Health & readiness check | Yes (`lib/core/config/api_config.dart`, `lib/core/network/tivoo_http_client.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/auth/register` | `POST` | Auth — Account registration | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | Yes (`test_api.py`, `test_modules_3_to_8.py`) | `Connected` |
| `/api/auth/login` | `POST` | Auth — Password login | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/auth/logout` | `POST` | Auth — Revoke refresh token | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/auth/refresh` | `POST` | Auth — Rotate JWT tokens | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/auth/me` | `GET` | Auth — Current user payload | No | Yes (`test_api.py`) | `Backend only` |
| `/api/auth/email/send-otp` | `POST` | Auth — Send email OTP | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/auth/email/verify-otp` | `POST` | Auth — Verify email OTP | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/auth/reset-password` | `POST` | Auth — Reset password with OTP | Yes (`lib/features/auth/presentation/controllers/auth_controller.dart`) | No | `Connected` |
| `/api/auth/phone/send-otp` | `POST` | Auth — Send SMS OTP | No (phone login hidden; no SMS provider) | No | `Backend only` |
| `/api/auth/phone/verify-otp` | `POST` | Auth — Verify SMS OTP | No (phone login hidden; no SMS provider) | No | `Backend only` |
| `/api/users/me` | `GET` | Users — Alias for current profile | No | No | `Backend only` |
| `/api/profiles/me` | `GET` | Profile — Own profile | Yes (`auth_controller.dart`, `profile_controller.dart`) | No | `Connected` |
| `/api/profiles/me` | `PATCH` | Profile — Update profile / privacy | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | Yes (`test_api.py`; service test `test_profile_unit.py`) | `Connected` |
| `/api/profiles/me/avatar` | `POST` | Profile — Upload avatar | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/profiles/me/avatar` | `DELETE` | Profile — Remove avatar | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | Yes (`test_api.py`, `test_profile_unit.py`) | `Connected` |
| `/api/profiles/me/cover` | `POST` | Profile — Upload cover photo | No | No (service test `test_profile_unit.py`) | `Backend only` |
| `/api/profiles/me/cover` | `DELETE` | Profile — Remove cover photo | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | No (service test `test_profile_unit.py`) | `Connected` |
| `/api/profiles/check-username` | `GET` | Profile — Live username check | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/profiles/search` | `GET` | Profile — Search / suggested users | Yes (`profile_controller.dart`, `lib/features/messages/presentation/widgets/new_chat_sheet.dart`) | No | `Connected` |
| `/api/profiles/{identifier}` | `GET` | Profile — Public/private profile view | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | No | `Connected` |
| `/api/follows/requests` | `GET` | Follows — Pending follow requests | Yes (`lib/features/profile/presentation/controllers/follow_requests_controller.dart`) | No | `Connected` |
| `/api/follows/{requester_id}/accept` | `POST` | Follows — Accept follow request | Yes (`lib/features/profile/presentation/controllers/follow_controller.dart`) | No (service test `test_profile_unit.py`) | `Connected` |
| `/api/follows/{requester_id}/decline` | `POST` | Follows — Decline follow request | Yes (`lib/features/profile/presentation/controllers/follow_controller.dart`) | No (service test `test_profile_unit.py`) | `Connected` |
| `/api/follows/followers/{follower_id}` | `DELETE` | Follows — Remove follower | Yes (`lib/features/profile/presentation/controllers/follow_controller.dart`) | No (service test `test_profile_unit.py`) | `Connected` |
| `/api/follows/{user_id}` | `POST` | Follows — Follow / send request | Yes (`lib/features/profile/presentation/controllers/follow_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/follows/{user_id}` | `DELETE` | Follows — Unfollow / cancel request | Yes (`lib/features/profile/presentation/controllers/follow_controller.dart`) | No | `Connected` |
| `/api/follows/{user_id}/followers` | `GET` | Follows — Followers list | Yes (`profile_controller.dart`, `tivoo_share_sheet.dart`, `profile_photo_sheet.dart`) | No | `Connected` |
| `/api/follows/{user_id}/following` | `GET` | Follows — Following list | Yes (`lib/features/profile/presentation/controllers/profile_controller.dart`) | No | `Connected` |
| `/api/videos` | `GET` | Videos — List videos / creator posts | Yes (`remote_posts_repository.dart`, `profile_controller.dart`) | No | `Connected` |
| `/api/videos` | `POST` | Videos — Multipart upload + HLS | Yes (`lib/features/explore/data/remote_posts_repository.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/videos/{video_id}` | `GET` | Videos — Single video details | No | Yes (`test_api.py`) | `Backend only` |
| `/api/videos/{video_id}` | `DELETE` | Videos — Delete own video | Yes (`remote_posts_repository.dart`, `profile_controller.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/videos/{video_id}/like` | `POST` | Videos — Toggle video like | Yes (`lib/features/explore/data/remote_posts_repository.dart`, `video_post_viewer_screen.dart`) | Yes (`test_api.py`) | `Mismatch` |
| `/api/videos/{video_id}/view` | `POST` | Videos — Increment view count | Yes (`lib/features/explore/data/remote_posts_repository.dart`, `video_post_viewer_screen.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/videos/{video_id}/comments` | `GET` | Comments — List video comments | Yes (`lib/features/explore/data/remote_posts_repository.dart`) | Yes (`test_api.py`) | `Mismatch` |
| `/api/videos/{video_id}/comments` | `POST` | Comments — Add video comment | Yes (`lib/features/explore/data/remote_posts_repository.dart`) | Yes (`test_api.py`) | `Mismatch` |
| `/api/feed/for-you` | `GET` | Feed — For You feed | Yes (`lib/features/explore/data/remote_posts_repository.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/feed/following` | `GET` | Feed — Following feed | Yes (`lib/features/explore/data/remote_posts_repository.dart`) | Yes (`test_api.py`) | `Connected` |
| `/api/comments/{comment_id}` | `DELETE` | Comments — Delete comment | No | Yes (`test_api.py`) | `Backend only` |
| `/api/comments/{comment_id}/like` | `POST` | Comments — Toggle comment like | No | Yes (`test_api.py`) | `Backend only` |
| `/api/live/rooms` | `GET` | Live — List active live rooms | Yes (`home_controller.dart`, `lib/features/chat_room/chat_room_party_screen.dart`) | No | `Mismatch` |
| `/api/live/rooms` | `POST` | Live — Create live room | Yes (`lib/features/broadcast/presentation/screens/go_live_broadcast_screen.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/cover` | `POST` | Live — Upload room cover | Yes (`lib/features/broadcast/presentation/screens/go_live_broadcast_screen.dart`) | No | `Connected` |
| `/api/live/rooms/{room_id}` | `GET` | Live — Get room details | Yes (`lib/features/live_stream/presentation/controllers/live_stream_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/{room_id}/start` | `POST` | Live — Transition room to live | Yes (`lib/features/broadcast/presentation/screens/go_live_broadcast_screen.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/{room_id}/end` | `POST` | Live — End live room | Yes (`lib/features/broadcast/presentation/screens/go_live_broadcast_screen.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/{room_id}/heartbeat` | `POST` | Live — Host heartbeat keepalive | Yes (`lib/features/broadcast/presentation/screens/go_live_broadcast_screen.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/{room_id}/join` | `POST` | Live — Viewer join + subscriber RTC token | Yes (`lib/features/live_stream/presentation/screens/live_stream_screen.dart`) | Yes (`test_modules_3_to_8.py`) | `Mismatch` |
| `/api/live/rooms/{room_id}/leave` | `POST` | Live — Viewer leave room | Yes (`lib/features/live_stream/presentation/screens/live_stream_screen.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/{room_id}/like` | `POST` | Live — Send room hearts | Yes (`lib/features/live_stream/presentation/controllers/live_stream_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/live/rooms/{room_id}/host-token` | `POST` | Live — Host publisher RTC token | Yes (`lib/features/broadcast/presentation/screens/go_live_broadcast_screen.dart`) | No | `Mismatch` |
| `/api/live/rooms/{room_id}/rotate-key` | `POST` | Live — Rotate RTMP stream key | No | Yes (`test_modules_3_to_8.py`) | `Backend only` |
| `/api/live/rtmp/webhook` | `POST` | Live — RTMP ingest callback | No (server-to-server webhook) | No | `Backend only` |
| `/api/pk/battles` | `GET` | PK — List active/pending battles | Yes (`lib/features/pk_battle/controllers/pk_battle_controller.dart`) | No | `Connected` |
| `/api/pk/battles/{battle_id}` | `GET` | PK — Get battle details | No | Yes (`test_modules_3_to_8.py`) | `Backend only` |
| `/api/pk/battles/{battle_id}/accept` | `POST` | PK — Accept battle challenge | No | No | `Backend only` |
| `/api/pk/battles/{battle_id}/decline` | `POST` | PK — Decline battle challenge | No | No | `Backend only` |
| `/api/pk/battles/{battle_id}/end` | `POST` | PK — End & settle PK battle | Yes (`lib/features/pk_battle/controllers/pk_battle_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/pk/challenges` | `POST` | PK — Send 1v1 challenge | No | No | `Backend only` |
| `/api/pk/queue/join` | `POST` | PK — Enter matchmaking queue | Yes (`lib/features/pk_battle/controllers/pk_battle_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Mismatch` |
| `/api/pk/queue/leave` | `DELETE` | PK — Leave matchmaking queue | Yes (`lib/features/pk_battle/controllers/pk_battle_controller.dart`) | No | `Connected` |
| `/api/gifts` | `GET` | Gifts — Gift catalog | Yes (`wallet_controller.dart`, `gift_sheet_screen.dart`, `gift_options.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/gifts` | `POST` | Gifts — Admin create/upsert gift | No | Yes (`test_modules_3_to_8.py`) | `Backend only` |
| `/api/gifts/send` | `POST` | Gifts — Send gift (ACID wallet/PK) | Yes (`lib/features/wallet/controllers/wallet_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/wallet/me` | `GET` | Wallet — Balances (coins/diamonds) | Yes (`lib/features/wallet/controllers/wallet_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/wallet/ledger` | `GET` | Wallet — Ledger transaction history | Yes (`lib/features/wallet/controllers/wallet_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/wallet/packages` | `GET` | Wallet — Coin top-up packages | Yes (`lib/features/wallet/controllers/wallet_controller.dart`) | No | `Connected` |
| `/api/wallet/packages` | `POST` | Wallet — Admin upsert coin package | No | No | `Backend only` |
| `/api/wallet/convert-diamonds` | `POST` | Wallet — Convert diamonds to coins | Yes (`lib/features/wallet/controllers/wallet_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/wallet/payouts` | `POST` | Wallet — Request diamond payout | Yes (`lib/features/wallet/controllers/wallet_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/wallet/payouts/me` | `GET` | Wallet — List own payout requests | No | No | `Backend only` |
| `/api/wallet/payouts/{payout_id}/review` | `POST` | Wallet — Admin review payout | No | Yes (`test_modules_3_to_8.py`) | `Backend only` |
| `/api/wallet/topup/stripe-session` | `POST` | Payments — Create Stripe checkout | No | No | `Backend only` |
| `/api/wallet/topup/google-play/verify` | `POST` | Payments — Verify Google Play receipt | No | No | `Backend only` |
| `/api/wallet/topup/apple/verify` | `POST` | Payments — Verify Apple IAP receipt | No | No | `Backend only` |
| `/api/webhooks/stripe` | `POST` | Payments — Stripe webhook | No (server-to-server webhook) | No | `Backend only` |
| `/api/webhooks/google-play` | `POST` | Payments — Google Play RTDN webhook | No (server-to-server webhook) | No | `Backend only` |
| `/api/webhooks/apple-iap` | `POST` | Payments — Apple App Store webhook | No (server-to-server webhook) | No | `Backend only` |
| `/api/chat/live/{room_id}/messages` | `GET` | Live Chat — Message history | Yes (`lib/features/live_stream/presentation/controllers/live_stream_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/chat/live/{room_id}/messages` | `POST` | Live Chat — Send chat/barrage | Yes (`lib/features/live_stream/presentation/controllers/live_stream_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/dm/conversations` | `GET` | DM — Conversation inbox list | Yes (`lib/features/messages/presentation/controllers/messages_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/dm/conversations/{conversation_id}/read` | `POST` | DM — Mark conversation read | No | No | `Backend only` |
| `/api/dm/with/{peer_id}/messages` | `GET` | DM — Thread message history | Yes (`lib/features/messages/presentation/controllers/messages_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/dm/with/{peer_id}/messages` | `POST` | DM — Send direct message | Yes (`lib/features/messages/presentation/controllers/messages_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/ws/live/{room_id}` | `WS` | Realtime — Live room WebSocket | Yes (`live_stream_controller.dart`, `go_live_broadcast_screen.dart`) | No | `Connected` |
| `/ws/pk/{battle_id}` | `WS` | Realtime — PK battle WebSocket | Yes (`lib/features/pk_battle/controllers/pk_battle_controller.dart`) | No | `Mismatch` |
| `/ws/dm` | `WS` | Realtime — DM & notifications socket | Yes (`lib/features/messages/presentation/controllers/messages_controller.dart`) | No | `Mismatch` |
| `/api/leaderboards/gifters` | `GET` | Leaderboards — Top gifters | Yes (`lib/features/leaderboard/presentation/controllers/leaderboard_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Mismatch` |
| `/api/leaderboards/streamers` | `GET` | Leaderboards — Top streamers | Yes (`lib/features/leaderboard/presentation/controllers/leaderboard_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Mismatch` |
| `/api/vip/me` | `GET` | VIP — Current user VIP level | Yes (`lib/features/leaderboard/presentation/controllers/leaderboard_controller.dart`) | No | `Mismatch` |
| `/api/vip/tiers` | `GET` | VIP — Tier definitions | Yes (`lib/features/leaderboard/presentation/controllers/leaderboard_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Mismatch` |
| `/api/vip/tiers` | `POST` | VIP — Admin upsert tier | No | Yes (`test_modules_3_to_8.py`) | `Backend only` |
| `/api/vip/users/{user_id}` | `GET` | VIP — Other user's VIP level | No | No | `Backend only` |
| `/api/notifications` | `GET` | Notifications — Activity list & unread count | Yes (`lib/features/activity/presentation/controllers/activity_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/notifications/devices` | `POST` | Notifications — Register FCM token | Yes (`lib/features/activity/presentation/controllers/activity_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/notifications/devices` | `DELETE` | Notifications — Unregister FCM token | No | Yes (`test_modules_3_to_8.py`) | `Backend only` |
| `/api/notifications/read-all` | `POST` | Notifications — Mark all read | Yes (`lib/features/activity/presentation/controllers/activity_controller.dart`) | Yes (`test_modules_3_to_8.py`) | `Connected` |
| `/api/notifications/{notification_id}/read` | `POST` | Notifications — Mark single read | Yes (`lib/features/activity/presentation/controllers/activity_controller.dart`) | No | `Connected` |

### Mismatch Details Observed in Code

1. **Reels likes (`POST /api/videos/{video_id}/like`)**: `lib/features/explore/presentation/screens/video_post_viewer_screen.dart` line 223 reads `res['liked']`; backend returns `isLiked`.
2. **Reels comments (`GET`/`POST /api/videos/{video_id}/comments`)**: `lib/features/explore/domain/models/post_comment.dart` lines 41-42 read `likesCount` and `liked`; backend `CommentResponse` returns `likes` and `isLiked`.
3. **Audio/Party rooms (`GET /api/live/rooms`)**: `lib/features/chat_room/chat_room_party_screen.dart` reads `r['viewers']` instead of backend `viewerCount` (documented in `backend/docs/contract-mismatches.md`; `HomeController` already reads `viewerCount`).
4. **Live video RTC (`POST /api/live/rooms/{room_id}/host-token` & `/join`)**: `go_live_broadcast_screen.dart` awaits `/host-token` without reading its JSON payload, and neither host nor viewer connects to LiveKit/Agora media streams.
5. **PK queue & WS (`/api/pk/queue/join`, `/ws/pk/{battle_id}`)**: `PkBattleController.joinQueue` sends `{'hostLiveRoomId', 'category', 'minDiamonds'}` instead of `{'roomId', 'durationSeconds'}`; `connectBattleWebSocket` listens for `'pk.score'` / `'pk.update'` and top-level `hostAScore` / `hostBScore` instead of `'pk_started'` / `'pk_score_updated'` / `'pk_ended'` and nested `hostA.score` / `hostB.score`. Also `fetchActiveBattles` falls back to `PkDemoData.featured` when `serverBattles` is empty.
6. **Direct Messaging WS (`/ws/dm`)**: `MessagesController._initDmWebSocket` listens for `'dm.message'` instead of server `'dm_message'` / `'dm_read'`, and does not call `POST /api/dm/conversations/{conversation_id}/read`.
7. **Leaderboards & VIP (`GET /api/leaderboards/*`, `GET /api/vip/me`, `GET /api/vip/tiers`)**: `LeaderboardController` reads `data['items']` (backend sends `entries`); `UserVipStatus.fromJson` reads `currentVipLevel`, `currentVipName`, `currentLevelMinSpent`, `nextLevelThreshold`, `badgeUrl` (backend sends `currentLevel`, `currentTierName`, `nextLevelMinCoins`, `coinsToNextLevel`, `badgeColorHex`, `unlockedPerks`); `VipTier.fromJson` reads `colorHex`, `benefits`, `badgeUrl` (backend sends `badgeColorHex`, `perks`, `frameUrl`).

---

## 3. Third-Party Needs & SDK Readiness

| Feature | Required Backend `.env` Setting Names (`config.py`) | Flutter Package in `pubspec.yaml` | What Is Missing |
|---|---|---|---|
| **Email (OTP & transactional)** | `RESEND_API_KEY`, or `BREVO_API_KEY` + `MAIL_SENDER` + `MAIL_SENDER_NAME`, or Gmail SMTP (`MAIL_SMTP_HOST`, `MAIL_SMTP_PORT`, `MAIL_USE_TLS`, `MAIL_APP_PASSWORD`); OTP behavior uses `OTP_EXPIRE_MINUTES`, `OTP_LENGTH`, `OTP_MAX_ATTEMPTS`, `OTP_RESEND_COOLDOWN_SECONDS` | None required (handled via HTTP `http: ^1.6.0` to `/api/auth/email/*`) | Backend reports Brevo configured on `/api/health`; ensure end-to-end delivery of verification/reset OTP emails is tested on real inboxes (Resend/Gmail SMTP optional if Brevo quota is reached). |
| **SMS / Phone OTP** | `SMS_PROVIDER` (`none` / `twilio` / `webhook`), Twilio (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`), Webhook (`SMS_WEBHOOK_URL`, `SMS_WEBHOOK_API_KEY`) | None required for OTP API calls | No SMS provider configured (`SMS_PROVIDER` defaults to `"none"`); Flutter phone login UI was disabled because there is no active SMS gateway. Need Twilio/MSG91/webhook credentials + re-enabling Flutter phone OTP screens if required. |
| **LiveKit / Agora / RTMP Live Video** | `LIVE_MEDIA_PROVIDER` (`livekit` / `agora` / `rtmp`), LiveKit (`LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`), Agora (`AGORA_APP_ID`, `AGORA_APP_CERTIFICATE`), RTMP/HLS (`RTMP_INGEST_BASE_URL`, `HLS_LIVE_BASE_URL`, `RTMP_WEBHOOK_SECRET`), `RTC_TOKEN_EXPIRE_SECONDS` | **Missing** (`pubspec.yaml` has `camera: ^0.12.1` and `video_player: ^2.14.0`, **no** `livekit_client` or `agora_rtc_engine` SDK) | 1. LiveKit/Agora server credentials & media server (`/api/health` shows `livekitConfigured: false`, `agoraConfigured: false`, `rtmpIngestBase: "rtmp://localhost/live"`). 2. Add `livekit_client` or `agora_rtc_engine` to `pubspec.yaml` and wire `go_live_broadcast_screen.dart` & `live_stream_screen.dart` to publish/subscribe using `/host-token` and `/join` credentials. |
| **FCM Push Notifications** | `FCM_PROJECT_ID`, `FCM_SERVICE_ACCOUNT_PATH` (or `FCM_SERVICE_ACCOUNT_JSON`), `FCM_HTTP_TIMEOUT_SECONDS` | **Missing** (`pubspec.yaml` has **no** `firebase_core` or `firebase_messaging`) | 1. Firebase project & service account JSON on backend (`/api/health` shows `fcm.configured: false`). 2. Android `google-services.json` / iOS `GoogleService-Info.plist` + `firebase_core` & `firebase_messaging` in Flutter to obtain real device tokens and pass them to `POST /api/notifications/devices`. |
| **Google Play / Apple IAP / Stripe Purchases** | Stripe (`STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_SUCCESS_URL`, `STRIPE_CANCEL_URL`), Google Play (`GOOGLE_PLAY_PACKAGE_NAME`, `GOOGLE_PLAY_WEBHOOK_SECRET`, `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`), Apple IAP (`APPLE_BUNDLE_ID`, `APPLE_SHARED_SECRET`, `APPLE_IAP_WEBHOOK_SECRET`) | **Missing** (`pubspec.yaml` has **no** `in_app_purchase`, `flutter_stripe`, or WebView/custom tab flow wired; `url_launcher: ^6.3.3` exists but is unused for wallet top-up) | 1. Merchant accounts & env credentials (`/api/health` shows `stripeConfigured: false`, `googlePlayConfigured: false`, `appleIapConfigured: false`). 2. Add `in_app_purchase` / Stripe Checkout launch in `WalletController.buyStars` calling `/api/wallet/topup/google-play/verify`, `/apple/verify`, or `/stripe-session`. 3. Seed/maintain real `coin_packages`. |
| **File Storage (Media / Videos / Avatars)** | `STORAGE_BACKEND` (`local` / `s3` / `r2`), `LOCAL_STORAGE_DIR`, `S3_BUCKET_NAME`, `S3_REGION`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `CDN_PUBLIC_BASE_URL`, `MAX_VIDEO_UPLOAD_MB`, `MAX_IMAGE_UPLOAD_MB` | Covered (`image_picker: ^1.2.4`, `file_picker: ^13.1.0`, `http: ^1.6.0`, `video_compress: ^3.1.4`) | Currently `"backend": "local"` on both VPS and Render. Persistent on VPS disk `/opt/tivoo-backend/storage` for single-node demo, **but** Render free tier wipes local files on restart/redeploy, and VPS vs Render do not share local files. Needs Cloudflare R2 or AWS S3 (`STORAGE_BACKEND=r2` or `s3` + `CDN_PUBLIC_BASE_URL`) if both servers must serve the same uploads persistently. |

---

## 4. Prioritized TODO (Ordered for Fastest Working Demo)

1. **Fix Flutter API/WebSocket Contract Mismatches (PK, DM, Leaderboards/VIP, Reels, Chat Rooms)** — Effort: **Small**
   - Finish Commits 3, 4, 5, and 6 listed in `backend/docs/contract-mismatches.md`:
     - `PkBattleController`: listen to `pk_started` / `pk_score_updated` / `pk_ended`, parse `hostA.score`/`hostB.score`, fix `joinQueue` body (`roomId`, `durationSeconds`), remove `PkDemoData.featured` fallback when desired.
     - `MessagesController`: listen to `dm_message` and `dm_read` on `/ws/dm`, and call `POST /api/dm/conversations/{conversation_id}/read`.
     - `VideoPostViewerScreen` & `PostComment`: use `isLiked` / `likes`.
     - `LeaderboardController` & `leaderboard_models.dart`: parse `entries`, `currentLevel`, `currentTierName`, `nextLevelMinCoins`, `coinsToNextLevel`, `badgeColorHex`, `perks`.
     - `ChatRoomPartyScreen`: read `viewerCount` instead of `viewers`.
2. **Verify Existing Backend Test Suite Against Database + Fix Missing Route Coverage** — Effort: **Small**
   - Run `pytest` inside `/backend` against a test/local MySQL DB, confirm all suites pass cleanly (notice `test_profile_unit.py` runs unit checks directly against services rather than HTTP routes for `/accept`, `/decline`, `/followers/{id}`, `/cover`).
3. **Seed Production/Demo Catalog Data & Smoke-Test Two Accounts on VPS (`72.62.66.99`)** — Effort: **Small**
   - Confirm `gift_catalog`, `coin_packages`, and `vip_tiers` rows exist in `u230801302_tivoo`, then end-to-end test signup, email OTP/password reset, profile/private toggle, follow/requests, Reels upload + HLS playback, likes/comments, DMs, live chat, gifts, and notifications on two real devices.
4. **Integrate Real-Time Video Streaming (LiveKit Cloud or Agora)** — Effort: **Large**
   - Configure `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` (or Agora credentials), add `livekit_client` (or `agora_rtc_engine`) to `pubspec.yaml`, and connect `go_live_broadcast_screen.dart` & `live_stream_screen.dart` using `/host-token` and `/join` so viewers actually see/hear the host live stream (currently only metadata/chat/gifts work without real video relay).
5. **Switch Media Storage to Shared S3 / Cloudflare R2 + HTTPS Domain** — Effort: **Medium**
   - Configure `STORAGE_BACKEND=r2` (or `s3`) + `CDN_PUBLIC_BASE_URL` so uploads survive Render restarts and stay identical whether traffic hits VPS or Render failover; add TLS/domain (`https://api....`) in front of Nginx on VPS (`72.62.66.99`) so Android does not rely on cleartext IP allowlisting long term.
6. **Integrate Coin Recharge Purchases (Stripe Checkout + Google Play / Apple IAP)** — Effort: **Large**
   - Configure Stripe / store credentials and implement `WalletController.buyStars` checkout/verification against `/api/wallet/topup/stripe-session`, `/google-play/verify`, or `/apple/verify`.
7. **Enable FCM Push Notifications** — Effort: **Medium**
   - Add `firebase_core` + `firebase_messaging` + `google-services.json`, set `FCM_*` in backend `.env`, and register real device tokens via `POST /api/notifications/devices`.
8. **Optional: Enable SMS / Phone OTP** — Effort: **Small**
   - Add Twilio or webhook credentials (`SMS_PROVIDER`, `TWILIO_*`) and un-hide phone auth UI if SMS login is required for launch.

---

## 5. Summary of the 10 Most Important Findings

1. **Primary VPS (`72.62.66.99`) and Hostinger MySQL DB are live and healthy**: `/api/health` returns `200 OK` with `"connected": true` to `srv1995.hstgr.io:3306` (`u230801302_tivoo`), FFmpeg/FFprobe available, and Brevo Email OTP configured.
2. **Flutter is properly configured for VPS-primary with Render failover**: `lib/core/config/api_config.dart` defaults to `http://72.62.66.99`, falls back to `https://tivoo-backend.onrender.com`, and `network_security_config.xml` explicitly permits HTTP to `72.62.66.99`.
3. **VPS and Render expose the exact same 97 HTTP routes as `/backend/app`**: No routes are missing or stale (`VPS == Render` OpenAPI is 100% identical); Render's only issue is free-tier cold-start latency (`>10s` timeout on the first `-m 10` health probe before waking up).
4. **`POST /api/pk/battles/{battle_id}/score` is cleanly gone**: Absent from Repo, VPS OpenAPI, Render OpenAPI, and Flutter `/lib`.
5. **Key security & profile endpoints are deployed on both servers**: `DELETE /api/profiles/me/avatar`, `GET /api/profiles/check-username`, and `POST /api/live/rooms/{room_id}/heartbeat` all exist in OpenAPI on both VPS and Render.
6. **Live audio/video media streaming is NOT connected yet**: Backend `/api/health` reports `livekitConfigured: false` and `agoraConfigured: false`, `pubspec.yaml` lacks `livekit_client` / `agora_rtc_engine`, and `go_live_broadcast_screen.dart` discards the `/host-token` response.
7. **Wallet coin purchases are not wired to a payment gateway**: `/api/health` reports Stripe, Google Play, and Apple IAP all unconfigured (`false`), `pubspec.yaml` lacks `in_app_purchase` / `flutter_stripe`, and `WalletController.buyStars` never calls `/api/wallet/topup/*`.
8. **Push notifications are not wired on client or server**: `/api/health` reports `fcm.configured: false` and `pubspec.yaml` has no `firebase_core` or `firebase_messaging`.
9. **7 backend-connected features still have Flutter payload/event mismatches**: PK WebSocket (`pk.score` vs `pk_score_updated`), PK `/queue/join` keys, DM WebSocket (`dm.message` vs `dm_message`), Leaderboards (`items` vs `entries`), VIP DTO keys, Reels likes/comments (`liked`/`likesCount` vs `isLiked`/`likes`), and `ChatRoomPartyScreen` (`viewers` vs `viewerCount`).
10. **Storage is local on both servers (`STORAGE_BACKEND=local`)**: Works on single-VPS disk, but uploads on Render ephemeral disk vanish on restart and files uploaded to VPS vs Render failover are not shared until `s3`/`r2` is configured.

---

### Files Created
- `/backend/docs/status-report.md`
