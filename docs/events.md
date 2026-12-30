# Tivoo Real-Time WebSocket Events Contract

All WebSocket event names are `snake_case` and match the exact event strings emitted by `realtime_hub` (`app/realtime/connection_manager.py`) and handled in `app/modules/chat_realtime/router.py`.

Every server-pushed `realtime_hub` message uses the standard envelope:

```json
{
  "event": "<event_name>",
  "data": { ... },
  "timestamp": "2026-12-01T00:00:00.000000+00:00"
}
```

---

## 1. Live Stream Channel: `/ws/live/{room_id}`

- **Auth**: Optional (`?token=<jwt>` or `Authorization: Bearer <jwt>`). Anonymous clients may listen; sending chat/barrage/heart frames requires a valid token.
- **Room Key**: `{room_id}` (UUID from `live_rooms.id`).

### Client -> Server Frames

| Frame `type` | Payload Fields | Auth Required | Backend Behavior |
|---|---|---|---|
| `ping` | `{ "type": "ping" }` | No | Replies directly with `{ "event": "pong", "data": {} }`. |
| `chat` | `{ "type": "chat", "content": "...", "colorHex": "#FFFFFF" }` | Yes | Persists `LiveChatMessage` (`messageType="chat"`) and broadcasts `live_chat`. |
| `barrage` | `{ "type": "barrage", "content": "...", "colorHex": "#FFFFFF" }` | Yes | Persists `LiveChatMessage` (`messageType="barrage"`) and broadcasts `live_barrage`. |
| `heart` | `{ "type": "heart", "content": "heart", "colorHex": "#FFFFFF" }` | Yes | Persists `LiveChatMessage` (`messageType="heart"`) and broadcasts `live_chat`. |

### Server -> Client Events

| Event Name | Emitter (`backend/app`) | `data` Payload |
|---|---|---|
| `room_started` | `live_gateway/service.py` (`start_room`) | `{ "roomId": str, "startedAt": str \| null }` |
| `room_ended` | `live_gateway/service.py` (`end_room`, `cleanup_stale_rooms`, `handle_livekit_event` on `room_finished`) | `{ "roomId": str, "endedAt": str }` |
| `viewer_count_updated` | `live_gateway/service.py` (`join_room`, `leave_room`, `remove_viewer`, `handle_livekit_event`) | `{ "roomId": str, "viewerCount": int }` |
| `live_like` | `live_gateway/service.py` (`like_room`) | `{ "roomId": str, "userId": str, "likesCount": int }` |
| `live_chat` | `chat_realtime/service.py` (`send_live_message`; during a PK battle also sent to the opponent's live, so both share one comment feed — `roomId` stays the live it was written in) | Serialized `LiveChatMessageResponse` (`id`, `roomId`, `senderId`, `senderName`, `senderUsername`, `senderAvatar`, `senderVerified`, `senderGifterLevel`, `messageType`, `content`, `colorHex`, `isPinned`, `createdAt`) |
| `live_barrage` | `chat_realtime/service.py` (`send_live_message` when `messageType == "barrage"`; shared with the PK opponent's live like `live_chat`) | Serialized `LiveChatMessageResponse` (same schema as `live_chat`) |
| `room_settings_updated` | `live_gateway/service.py` (`update_settings`) | `{ "roomId": str, "allowChat": bool, "activeFilter": str }` — `activeFilter` is one of `none`, `warm`, `cool`, `vintage`, `mono`, `glow`, `soft`, `frame_gold`, `frame_neon`. |
| `viewer_removed` | `live_gateway/service.py` (`remove_viewer`) | `{ "roomId": str, "userId": str }` — the app whose user matches `userId` leaves the live. |
| `viewer_muted` | `live_gateway/service.py` (`mute_viewer`, `unmute_viewer`) | `{ "roomId": str, "userId": str, "isMuted": bool, "mutedUntil": str \| null }` — `isMuted` with `mutedUntil: null` = muted for the rest of the live. The muted viewer keeps watching; the server refuses their comments (hearts still allowed) until it runs out. |
| `live_pinned` | `live_gateway/service.py` (`pin_message`) | `{ "roomId": str, "pinnedMessage": LiveChatMessageResponse \| null }` (`null` = unpinned). |
| `host_connection` | `live_gateway/service.py` (`handle_livekit_event`) | `{ "roomId": str, "connected": bool }` — `false` while the host's video connection drops; the room ends if they don't return within 90 s. |
| `gift_sent` | `wallet_gifts/service.py` (`send_gift`; during a PK battle it is sent to **both** battle lives) | `{ "transactionId", "giftId", "giftCode", "giftName", "icon", "animationUrl", "senderId", "senderName", "senderUsername", "senderVipLevel", "receiverId", "quantity", "comboStreak", "totalCoins", "diamondsCredited" }` |
| `pk_started` | `pk_battle/service.py` (`_start`: accepted invite or random match; broadcast to `room_a_id` & `room_b_id`) | Serialized `PkBattleResponse` (`id`, `status`, `durationSeconds`, `secondsLeft`, `coverUrl`, `hostA`, `hostB`, `winnerId`, `isDraw`, `startedAt`, `endsAt`, `endedAt`, `createdAt`, `inviteExpiresAt`, `resultEndsAt`, `endedEarly`). `hostA`/`hostB` are `{ id, name, username, avatarUrl, coverUrl, roomId, score, topGifters: [{ id, name, username, avatarUrl, points }] }` (top 3 per side). |
| `pk_score_updated` | `wallet_gifts/service.py` (`send_gift`, broadcast to `room_a_id` & `room_b_id`) | Serialized `PkBattleResponse` |
| `pk_ended` | `pk_battle/service.py` (`finalize_battle`: timer from `tick`, a host ending it, or a host ending their live = forfeit; broadcast to `room_a_id` & `room_b_id`) | Serialized `PkBattleResponse` (`status: "ended"`, `winnerId`, `isDraw`, `endedEarly`, `resultEndsAt` = `endedAt` + 15 s) |
| `party_seats_updated` | `party_rooms/service.py` (`approve`, `leave_seat`, `remove_from_seat`, `set_mic`, `on_user_left`) | `{ "roomId": str, "seats": [{ "index": int, "userId", "name", "username", "avatarUrl", "isVerified", "isHost": bool, "micOn": bool }] }` — every occupied seat of a chat room (seat 0 = host); empty seats are left out. Chat rooms are live rooms, so they also get `live_chat`, `gift_sent`, `viewer_count_updated`, `viewer_removed` and `room_ended` on this channel. |
| `pong` | `chat_realtime/router.py` | `{}` |
| `error` | `chat_realtime/router.py` | `{ "message": str }` |

---

## 2. PK Battle Channel: `/ws/pk/{battle_id}`

- **Auth**: Public (spectator / participant subscription).
- **Room Key**: `pk:{battle_id}` (`battle_id` from `pk_battles.id`).

### Client -> Server Frames

| Frame `type` | Payload Fields | Auth Required | Backend Behavior |
|---|---|---|---|
| `ping` | `{ "type": "ping" }` | No | Replies directly with `{ "event": "pong", "data": {} }`. |

### Server -> Client Events

| Event Name | Emitter (`backend/app`) | `data` Payload |
|---|---|---|
| `pk_started` | `pk_battle/service.py` (`_start`, from `join_matchmaking_queue` / `accept_challenge`) | Serialized `PkBattleResponse` |
| `pk_score_updated` | `wallet_gifts/service.py` (`send_gift`) | Serialized `PkBattleResponse` (`hostA.score`, `hostB.score`, `secondsLeft`, etc.) |
| `pk_ended` | `pk_battle/service.py` (`finalize_battle`) | Serialized `PkBattleResponse` (`status: "ended"`, `winnerId`, `isDraw`) |
| `pong` | `chat_realtime/router.py` | `{}` |

---

## 3. User / Direct Messaging Channel: `/ws/dm`

- **Auth**: Required (`?token=<jwt>` or `Authorization: Bearer <jwt>`). Closes with WebSocket code `4401` if missing or invalid.
- **Routing**: User-scoped delivery via `realtime_hub.connect_user(user_id, websocket)` and `realtime_hub.send_to_user_sync(...)`.

### Client -> Server Frames

| Frame `type` | Payload Fields | Auth Required | Backend Behavior |
|---|---|---|---|
| `ping` | `{ "type": "ping", "active": bool }` | Yes | Replies directly with `{ "event": "pong", "data": {} }`. Sent every 20 s (and once on connect). `active` says whether the app is on screen; only `active: true` (or no flag, from older app builds) counts for "Active now" (`user_presence`, saved at most once a minute). Other channels ignore `active`. |
| `away` | `{ "type": "away" }` | Yes | No reply. The app just left the screen; saves the time for "Active Xm ago". Only sent on `/ws/dm` (other channels would treat an unknown type as a comment). |
| `send_dm` | `{ "type": "send_dm", "recipientId": str, "messageType": "text" \| "image" \| "heart" \| "reel" \| "room_invite", "content": str, "mediaUrl": str \| null, "videoId": str \| null, "roomId": str \| null }` | Yes | Persists `DmMessage` and pushes `dm_message` to both recipient and sender. For `reel`, `videoId` is required and `content` is ignored. For `room_invite`, `roomId` must be an open chat room; the recipient gets a `chat_room_invite` notification (data `roomId`) instead of `dm_received`. For `image`, `mediaUrl` must be a photo the sender uploaded with `POST /api/dm/media` (`content` is an optional caption); other types ignore `mediaUrl`. |

### Server -> Client Events

| Event Name | Emitter (`backend/app`) | `data` Payload |
|---|---|---|
| `dm_message` | `chat_realtime/service.py` (`send_dm`) | Serialized `DmMessageResponse` (`id`, `conversationId`, `senderId`, `recipientId`, `senderName`, `senderUsername`, `senderAvatar`, `messageType`, `content`, `mediaUrl`, `reel`, `roomInvite`, `isRead`, `readAt`, `createdAt`). `roomInvite` is `{ roomId, topic, hostId, hostName, hostAvatar, isOpen }` for a chat room invite, otherwise `null`. `reel` is `{ videoId, thumbnailUrl, caption, authorId, authorName, authorUsername, authorAvatar }` for a shared reel the receiver may watch, otherwise `null`. Each side gets its own copy. |
| `dm_read` | `chat_realtime/service.py` (`list_dm_messages`, `mark_conversation_read`) | `{ "conversationId": str, "readerId": str, "readAt": str }` |
| `dm_unsent` | `chat_realtime/service.py` (`delete_message` with `scope=everyone`, from `DELETE /api/dm/messages/{id}`) | `{ "conversationId": str, "messageId": str }`. Sent to both people; remove that message from the chat. ("Delete for you" and deleting a whole chat send nothing: they only change what the signed-in user sees.) |
| `live_rooms_changed` | `live_gateway/service.py` (`start_room`, `end_room`, `cleanup_stale_rooms`, `handle_livekit_event` on `room_finished`) | `{ "roomId": str, "status": "live" \| "ended" }` — sent to **every** connected user socket after the change is saved; apps refetch `GET /api/live/rooms`. |
| `notification` | `notifications_fcm/service.py` (`dispatch_notification`) | Serialized `NotificationResponse` (`id`, `userId`, `actorId`, `notificationType`, `title`, `body`, `data`, `fcmStatus`, `fcmError`, `isRead`, `readAt`, `createdAt`) |
| `pk_challenge` | `pk_battle/service.py` (`create_challenge`) | Serialized `PkBattleResponse` (sent to `opponent.id`; `status: "pending"`, answer before `inviteExpiresAt`, 30 s) |
| `pk_invite_updated` | `pk_battle/service.py` (`decline_challenge`, `tick`, `create_challenge` replacing an older invite, `_start` closing other invites, `forfeit_for_room`) | `{ "battleId": str, "status": "declined" \| "cancelled" \| "expired", "hostAId": str, "hostBId": str }` — sent to both hosts. |
| `pk_started` | `pk_battle/service.py` (`_start`) | Serialized `PkBattleResponse` — also sent to both hosts' user sockets. |
| `party_rooms_changed` | `party_rooms/service.py` (`create_room`, `on_room_ended`) | `{ "roomId": str, "status": "live" \| "ended" }` — sent to every connected user; apps refetch `GET /api/party/rooms`. |
| `party_seat_request` | `party_rooms/service.py` (`request_seat`) | `{ "roomId": str, "request": { "id", "userId", "name", "username", "avatarUrl", "isVerified", "seatIndex": int \| null, "status": "pending", "createdAt" } }` — sent to the room's host. |
| `party_seat_request_updated` | `party_rooms/service.py` (`approve`, `reject`, `cancel_request`, `remove_from_seat`, `on_user_left`) | `{ "roomId": str, "userId": str, "status": "approved" \| "rejected" \| "cancelled" \| "removed", "seatIndex": int \| null }` — sent to that user and to the host. On `approved` the user may speak at once (LiveKit permission updated by the server). |
| `pong` | `chat_realtime/router.py` | `{}` |
| `error` | `chat_realtime/router.py` | `{ "message": str }` |
