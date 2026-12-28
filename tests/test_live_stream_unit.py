"""Live Stream: tokens, host controls, viewer list, summary and LiveKit webhooks, on in-memory SQLite."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password, utc_now
from app.db.session import Base, get_db
from app.main import app
from app.models.user import Follow, User
from app.modules.chat_realtime.models import LiveChatMessage
from app.modules.live_gateway import livekit_admin
from app.modules.live_gateway.models import LiveParticipant, LiveRoom, LiveRoomBan
from app.modules.wallet_gifts.models import GiftCatalog, GiftTransaction

PASSWORD_HASH = hash_password("Passw0rd!")
LK_KEY = "APItestkey"
LK_SECRET = "test-secret-that-is-long-enough-for-hs256"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(conn, _record) -> None:
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def livekit(monkeypatch):
    """Pretend LiveKit is configured, and record server calls instead of making them."""
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_url", "wss://live.example.test")
    monkeypatch.setattr(settings, "livekit_api_key", LK_KEY)
    monkeypatch.setattr(settings, "livekit_api_secret", LK_SECRET)
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        livekit_admin, "_in_background", lambda method, room_key, body: calls.append((method, body))
    )
    return calls


@pytest.fixture()
def client(db, livekit):
    # Not used as a context manager: startup would touch the real database.
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _user(db: Session, username: str) -> User:
    user = User(
        id=f"u_{username}",
        name=username.title(),
        username=username,
        email=f"{username}@example.com",
        password_hash=PASSWORD_HASH,
    )
    db.add(user)
    db.commit()
    return user


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)[0]}"}


def _room(db: Session, host: User, room_id: str = "room1", minutes_live: float = 10, **extra) -> LiveRoom:
    room = LiveRoom(
        id=room_id,
        host_id=host.id,
        room_key=f"live_{room_id}",
        title=f"{host.name} live",
        provider="livekit",
        status=extra.pop("status", "live"),
        stream_key_hash="x",
        stream_key_masked="tk_...x",
        rtmp_ingest_url="rtmp://localhost/live",
        playback_hls_url="",
        started_at=utc_now() - timedelta(minutes=minutes_live),
        last_heartbeat_at=utc_now(),
        **extra,
    )
    db.add(room)
    db.commit()
    db.add(LiveParticipant(room_id=room_id, user_id=host.id, role="host", is_active=True))
    db.commit()
    return room


def _block(db: Session, blocker: User, blocked: User) -> None:
    db.add(Follow(follower_id=blocker.id, following_id=blocked.id, status="blocked"))
    db.commit()


def _follow(db: Session, follower: User, target: User, at: datetime | None = None) -> None:
    db.add(
        Follow(follower_id=follower.id, following_id=target.id, status="following", followed_at=at or utc_now())
    )
    db.commit()


def _signed(body: dict, secret: str = LK_SECRET, key: str = LK_KEY) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "iss": key,
            "nbf": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "sha256": base64.b64encode(hashlib.sha256(raw).digest()).decode(),
        },
        secret,
        algorithm="HS256",
    )
    return raw, {"Authorization": token, "Content-Type": "application/webhook+json"}


# ── Tokens and joining ──────────────────────────────────────────────────────


def test_viewer_token_is_watch_only_and_host_token_can_publish(client, db):
    host, viewer = _user(db, "host"), _user(db, "viewer")
    _room(db, host)

    joined = client.post("/api/live/rooms/room1/join", headers=_auth(viewer))
    assert joined.status_code == 200, joined.text
    body = joined.json()
    assert body["role"] == "viewer" and body["serverUrl"] == "wss://live.example.test"
    grant = jwt.decode(body["token"], LK_SECRET, algorithms=["HS256"])["video"]
    assert grant["room"] == "live_room1"
    assert grant["canPublish"] is False and grant["canPublishData"] is False
    assert grant["canSubscribe"] is True

    hosted = client.post("/api/live/rooms/room1/host-token", headers=_auth(host))
    grant = jwt.decode(hosted.json()["token"], LK_SECRET, algorithms=["HS256"])["video"]
    assert grant["canPublish"] is True and grant["canPublishData"] is True
    assert client.get("/api/live/rooms/room1").json()["viewerCount"] == 1


def test_blocked_people_cannot_join(client, db):
    host, viewer, other = _user(db, "host"), _user(db, "viewer"), _user(db, "other")
    _room(db, host)
    _block(db, host, viewer)  # host blocked viewer
    _block(db, other, host)  # other blocked host

    for person in (viewer, other):
        res = client.post("/api/live/rooms/room1/join", headers=_auth(person))
        assert res.status_code == 403
    assert client.get("/api/live/rooms/room1").json()["viewerCount"] == 0


# ── Removing a viewer ───────────────────────────────────────────────────────


def test_host_removes_viewer_who_then_cannot_rejoin_or_comment(client, db, livekit):
    host, viewer = _user(db, "host"), _user(db, "viewer")
    _room(db, host)
    client.post("/api/live/rooms/room1/join", headers=_auth(viewer))

    removed = client.post("/api/live/rooms/room1/viewers/u_viewer/remove", headers=_auth(host))
    assert removed.status_code == 200, removed.text
    assert removed.json()["viewerCount"] == 0
    assert db.scalar(select(LiveRoomBan).where(LiveRoomBan.user_id == "u_viewer")).banned_by == host.id
    assert ("RemoveParticipant", {"room": "live_room1", "identity": "u_viewer"}) in livekit

    assert client.post("/api/live/rooms/room1/join", headers=_auth(viewer)).status_code == 403
    chat = client.post(
        "/api/chat/live/room1/messages", json={"content": "let me back"}, headers=_auth(viewer)
    )
    assert chat.status_code == 403

    # Removing twice is harmless and keeps one ban row.
    assert client.post("/api/live/rooms/room1/viewers/u_viewer/remove", headers=_auth(host)).status_code == 200
    assert len(db.scalars(select(LiveRoomBan)).all()) == 1


def test_only_the_host_can_remove_and_not_themselves(client, db):
    host, viewer, other = _user(db, "host"), _user(db, "viewer"), _user(db, "other")
    _room(db, host)
    assert client.post("/api/live/rooms/room1/viewers/u_other/remove", headers=_auth(viewer)).status_code == 403
    assert client.post("/api/live/rooms/room1/viewers/u_host/remove", headers=_auth(host)).status_code == 400
    assert client.post("/api/live/rooms/room1/viewers/u_ghost/remove", headers=_auth(host)).status_code == 404


# ── Comments switch and filter ──────────────────────────────────────────────


def test_host_turns_comments_off_and_on(client, db):
    host, viewer = _user(db, "host"), _user(db, "viewer")
    _room(db, host)

    off = client.patch("/api/live/rooms/room1/settings", json={"allowChat": False}, headers=_auth(host))
    assert off.status_code == 200 and off.json() == {"roomId": "room1", "allowChat": False, "activeFilter": "none"}
    chat = client.post("/api/chat/live/room1/messages", json={"content": "hi"}, headers=_auth(viewer))
    assert chat.status_code == 403

    client.patch("/api/live/rooms/room1/settings", json={"allowChat": True}, headers=_auth(host))
    chat = client.post("/api/chat/live/room1/messages", json={"content": "hi"}, headers=_auth(viewer))
    assert chat.status_code == 201, chat.text


def test_filter_is_stored_validated_and_host_only(client, db):
    host, viewer = _user(db, "host"), _user(db, "viewer")
    _room(db, host)

    res = client.patch("/api/live/rooms/room1/settings", json={"activeFilter": "warm"}, headers=_auth(host))
    assert res.status_code == 200 and res.json()["allowChat"] is True
    assert client.get("/api/live/rooms/room1").json()["activeFilter"] == "warm"

    assert client.patch(
        "/api/live/rooms/room1/settings", json={"activeFilter": "bunny_ears"}, headers=_auth(host)
    ).status_code == 422
    assert client.patch("/api/live/rooms/room1/settings", json={}, headers=_auth(host)).status_code == 422
    assert client.patch(
        "/api/live/rooms/room1/settings", json={"activeFilter": "mono"}, headers=_auth(viewer)
    ).status_code == 403


# ── Pinned comment ──────────────────────────────────────────────────────────


def _comment(db: Session, room_id: str, sender: User, msg_id: str, kind: str = "chat") -> None:
    db.add(LiveChatMessage(id=msg_id, room_id=room_id, sender_id=sender.id, message_type=kind, content="hello"))
    db.commit()


def test_pin_one_comment_at_a_time(client, db):
    host, viewer = _user(db, "host"), _user(db, "viewer")
    _room(db, host)
    _room(db, viewer, room_id="room2")
    _comment(db, "room1", viewer, "m1")
    _comment(db, "room1", viewer, "m2")
    _comment(db, "room1", viewer, "h1", kind="heart")
    _comment(db, "room2", viewer, "other")

    first = client.post("/api/live/rooms/room1/pin", json={"messageId": "m1"}, headers=_auth(host))
    assert first.status_code == 200 and first.json()["pinnedMessage"]["id"] == "m1"
    client.post("/api/live/rooms/room1/pin", json={"messageId": "m2"}, headers=_auth(host))
    assert client.get("/api/live/rooms/room1").json()["pinnedMessage"]["id"] == "m2"
    assert db.get(LiveChatMessage, "m1").is_pinned is False

    assert client.post("/api/live/rooms/room1/pin", json={"messageId": "h1"}, headers=_auth(host)).status_code == 404
    assert client.post("/api/live/rooms/room1/pin", json={"messageId": "other"}, headers=_auth(host)).status_code == 404
    assert client.post("/api/live/rooms/room1/pin", json={"messageId": "m1"}, headers=_auth(viewer)).status_code == 403

    cleared = client.post("/api/live/rooms/room1/pin", json={"messageId": None}, headers=_auth(host))
    assert cleared.json()["pinnedMessage"] is None
    assert client.get("/api/live/rooms/room1").json()["pinnedMessage"] is None


# ── Viewer list and summary ─────────────────────────────────────────────────


def test_viewer_list_hides_host_and_blocked_people(client, db):
    host, a, b = _user(db, "host"), _user(db, "anna"), _user(db, "bala")
    _room(db, host)
    for person in (a, b):
        client.post("/api/live/rooms/room1/join", headers=_auth(person))
    _block(db, a, b)  # anna and bala blocked each other's view after joining

    seen_by_host = client.get("/api/live/rooms/room1/viewers", headers=_auth(host)).json()
    assert {v["username"] for v in seen_by_host["viewers"]} == {"anna", "bala"}
    seen_by_anna = client.get("/api/live/rooms/room1/viewers", headers=_auth(a)).json()
    assert [v["username"] for v in seen_by_anna["viewers"]] == ["anna"]


def test_summary_counts_for_the_host(client, db):
    host, a, b = _user(db, "host"), _user(db, "anna"), _user(db, "bala")
    _room(db, host, minutes_live=30)
    _follow(db, b, host, at=utc_now() - timedelta(days=3))  # followed before the live
    for person in (a, b):
        client.post("/api/live/rooms/room1/join", headers=_auth(person))
    client.post("/api/live/rooms/room1/leave", headers=_auth(a))
    client.post("/api/chat/live/room1/messages", json={"content": "wow"}, headers=_auth(a))
    client.post("/api/live/rooms/room1/like", headers=_auth(a))
    _follow(db, a, host)  # followed during the live
    client.post("/api/live/rooms/room1/end", headers=_auth(host))

    summary = client.get("/api/live/rooms/room1/summary", headers=_auth(host))
    assert summary.status_code == 200, summary.text
    data = summary.json()
    assert data["status"] == "ended"
    assert 29 * 60 <= data["durationSeconds"] <= 31 * 60
    assert data["peakViewers"] == 2 and data["totalViewers"] == 2
    assert data["likesCount"] == 1 and data["commentsCount"] == 1 and data["newFollowers"] == 1
    assert client.get("/api/live/rooms/room1/summary", headers=_auth(a)).status_code == 403


def test_summary_adds_up_stars_spent_in_the_room(client, db):
    host, a, b = _user(db, "host"), _user(db, "anna"), _user(db, "bala")
    _room(db, host)
    _room(db, b, room_id="room2")
    rose = GiftCatalog(code="rose", name="Rose", coin_cost=10, diamond_value=5)
    db.add(rose)
    db.flush()
    for room_id, receiver, quantity in (("room1", host, 3), ("room1", b, 2), ("room2", b, 7)):
        db.add(
            GiftTransaction(
                sender_id=a.id,
                receiver_id=receiver.id,
                gift_id=rose.id,
                live_room_id=room_id,
                quantity=quantity,
                total_coins=rose.coin_cost * quantity,
                diamonds_credited=rose.diamond_value * quantity,
            )
        )
    db.commit()

    data = client.get("/api/live/rooms/room1/summary", headers=_auth(host)).json()
    # Gifts to anyone in room1 count; room2's gift doesn't.
    assert data["totalGiftsStars"] == 50


def test_ending_closes_the_livekit_room(client, db, livekit):
    host = _user(db, "host")
    _room(db, host)
    client.post("/api/live/rooms/room1/end", headers=_auth(host))
    assert ("DeleteRoom", {"room": "live_room1"}) in livekit


def test_start_and_end_tell_every_open_app_the_live_list_changed(client, db, monkeypatch):
    from app.realtime.connection_manager import realtime_hub

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(realtime_hub, "broadcast_all_users_sync", lambda event, data: sent.append((event, data)))
    host = _user(db, "host")
    _room(db, host, status="created")

    client.post("/api/live/rooms/room1/start", headers=_auth(host))
    client.post("/api/live/rooms/room1/end", headers=_auth(host))
    client.post("/api/live/rooms/room1/end", headers=_auth(host))  # already ended: no second message

    assert sent == [
        ("live_rooms_changed", {"roomId": "room1", "status": "live"}),
        ("live_rooms_changed", {"roomId": "room1", "status": "ended"}),
    ]


# ── Live list ───────────────────────────────────────────────────────────────


def test_live_list_puts_followed_hosts_first_and_hides_blocked(client, db):
    me, busy, friend, blocked = (_user(db, n) for n in ("me", "busy", "friend", "blocked"))
    _room(db, busy, room_id="r_busy", viewer_count=50)
    _room(db, friend, room_id="r_friend", viewer_count=1)
    _room(db, blocked, room_id="r_blocked", viewer_count=99)
    _follow(db, me, friend)
    _block(db, blocked, me)

    rooms = client.get("/api/live/rooms", headers=_auth(me)).json()["rooms"]
    assert [r["id"] for r in rooms] == ["r_friend", "r_busy"]
    anonymous = client.get("/api/live/rooms").json()["rooms"]
    assert [r["id"] for r in anonymous] == ["r_blocked", "r_busy", "r_friend"]


# ── LiveKit webhooks ────────────────────────────────────────────────────────


def test_webhook_rejects_bad_signatures(client, db):
    host = _user(db, "host")
    _room(db, host)
    event_body = {"event": "room_finished", "room": {"name": "live_room1"}}

    raw, headers = _signed(event_body, secret="wrong-secret-that-is-also-long-enough")
    assert client.post("/api/live/livekit/webhook", content=raw, headers=headers).status_code == 401
    raw, headers = _signed(event_body)
    tampered = raw.replace(b"room_finished", b"room_started")
    assert client.post("/api/live/livekit/webhook", content=tampered, headers=headers).status_code == 401
    assert client.post("/api/live/livekit/webhook", content=raw).status_code == 401
    assert db.get(LiveRoom, "room1").status == "live"


def test_webhook_keeps_viewer_count_true_when_an_app_is_killed(client, db):
    host, viewer, stranger = _user(db, "host"), _user(db, "viewer"), _user(db, "stranger")
    _room(db, host)
    client.post("/api/live/rooms/room1/join", headers=_auth(viewer))

    raw, headers = _signed(
        {"event": "participant_left", "room": {"name": "live_room1"}, "participant": {"identity": "u_viewer"}}
    )
    res = client.post("/api/live/livekit/webhook", content=raw, headers=headers)
    assert res.json() == {"result": "viewer"}
    db.expire_all()
    assert db.get(LiveRoom, "room1").viewer_count == 0

    # Someone who never joined through the API is not counted.
    raw, headers = _signed(
        {"event": "participant_joined", "room": {"name": "live_room1"}, "participant": {"identity": "u_stranger"}}
    )
    assert client.post("/api/live/livekit/webhook", content=raw, headers=headers).json() == {"result": "ignored"}

    raw, headers = _signed(
        {"event": "participant_left", "room": {"name": "live_room1"}, "participant": {"identity": "u_host"}}
    )
    assert client.post("/api/live/livekit/webhook", content=raw, headers=headers).json() == {"result": "host"}
    db.expire_all()
    assert db.get(LiveRoom, "room1").status == "live"  # host may reconnect; heartbeat cleanup decides


def test_webhook_room_finished_ends_the_live(client, db):
    host = _user(db, "host")
    _room(db, host)
    raw, headers = _signed({"event": "room_finished", "room": {"name": "live_room1"}})
    assert client.post("/api/live/livekit/webhook", content=raw, headers=headers).json() == {"result": "ended"}
    db.expire_all()
    assert db.get(LiveRoom, "room1").status == "ended"


# ── Muting a viewer in live chat ────────────────────────────────────────────


def test_host_mutes_and_unmutes_a_viewer_in_chat(client, db):
    host, anna = _user(db, "host"), _user(db, "anna")
    _room(db, host)
    client.post("/api/live/rooms/room1/join", headers=_auth(anna))

    muted = client.post(
        "/api/live/rooms/room1/viewers/u_anna/mute", json={"minutes": 5}, headers=_auth(host)
    )
    assert muted.status_code == 200, muted.text
    assert muted.json()["isMuted"] is True and muted.json()["mutedUntil"]

    blocked = client.post("/api/chat/live/room1/messages", json={"content": "hi"}, headers=_auth(anna))
    assert blocked.status_code == 403
    assert "muted you" in blocked.text
    # Hearts still work while muted.
    heart = client.post(
        "/api/chat/live/room1/messages", json={"content": "heart", "messageType": "heart"}, headers=_auth(anna)
    )
    assert heart.status_code == 201, heart.text

    viewers = client.get("/api/live/rooms/room1/viewers", headers=_auth(host)).json()["viewers"]
    assert viewers[0]["isMuted"] is True

    assert client.delete("/api/live/rooms/room1/viewers/u_anna/mute", headers=_auth(host)).status_code == 200
    again = client.post("/api/chat/live/room1/messages", json={"content": "back"}, headers=_auth(anna))
    assert again.status_code == 201, again.text


def test_mute_runs_out_and_only_the_host_can_mute(client, db):
    host, anna = _user(db, "host"), _user(db, "anna")
    _room(db, host)
    # Only 5 / 60 minutes or the whole live.
    assert client.post(
        "/api/live/rooms/room1/viewers/u_anna/mute", json={"minutes": 7}, headers=_auth(host)
    ).status_code == 400
    assert client.post(
        "/api/live/rooms/room1/viewers/u_host/mute", json={"minutes": None}, headers=_auth(anna)
    ).status_code in (403, 404)

    client.post("/api/live/rooms/room1/viewers/u_anna/mute", json={"minutes": None}, headers=_auth(host))
    from app.modules.live_gateway.models import LiveRoomMute

    mute = db.scalar(select(LiveRoomMute))
    assert mute.muted_until is None  # rest of the live
    mute.muted_until = utc_now() - timedelta(seconds=1)  # pretend it ran out
    db.commit()
    ok = client.post("/api/chat/live/room1/messages", json={"content": "free"}, headers=_auth(anna))
    assert ok.status_code == 201, ok.text


# ── Close Friends and Mute on people you follow ─────────────────────────────


def test_close_friends_and_mute_are_saved_for_people_you_follow(client, db):
    me, anna, bala = _user(db, "me"), _user(db, "anna"), _user(db, "bala")
    _follow(db, me, anna)

    cf = client.put("/api/follows/u_anna/close-friend", json={"enabled": True}, headers=_auth(me))
    assert cf.status_code == 200, cf.text
    assert cf.json()["isCloseFriend"] is True
    listed = client.get("/api/follows/close-friends", headers=_auth(me)).json()
    assert [i["userId"] for i in listed["items"]] == ["u_anna"]

    mute = client.put("/api/follows/u_anna/mute", json={"enabled": True}, headers=_auth(me))
    assert mute.status_code == 200 and mute.json()["isMuted"] is True
    # The flags come back with their profile relationship.
    rel = client.put("/api/follows/u_anna/close-friend", json={"enabled": False}, headers=_auth(me)).json()
    assert rel["isCloseFriend"] is False and rel["isMuted"] is True

    # Only for people you follow.
    assert client.put("/api/follows/u_bala/mute", json={"enabled": True}, headers=_auth(me)).status_code == 400


def test_profile_tells_only_the_viewer_about_their_close_friend_and_mute(client, db):
    me, anna = _user(db, "me"), _user(db, "anna")
    _follow(db, me, anna)
    client.put("/api/follows/u_anna/close-friend", json={"enabled": True}, headers=_auth(me))
    client.put("/api/follows/u_anna/mute", json={"enabled": True}, headers=_auth(me))

    mine = client.get("/api/profiles/u_anna", headers=_auth(me)).json()
    assert mine["isCloseFriend"] is True and mine["isMuted"] is True
    # Anna looking at her own profile sees nothing about my lists.
    hers = client.get("/api/profiles/u_anna", headers=_auth(anna)).json()
    assert hers["isCloseFriend"] is False and hers["isMuted"] is False


def test_muted_accounts_leave_the_feed_and_live_alerts(db):
    from app.models.video import Video
    from app.modules.notifications_fcm.service import notification_service
    from app.services.feed_service import feed_service

    me, anna, bala = _user(db, "me"), _user(db, "anna"), _user(db, "bala")
    _follow(db, me, anna)
    _follow(db, me, bala)
    for vid, author in (("v_anna", anna), ("v_bala", bala)):
        db.add(Video(id=vid, author_id=author.id, caption=vid, audience="Public", video_url=f"/m/{vid}.mp4"))
    db.commit()
    db.scalar(select(Follow).where(Follow.follower_id == me.id, Follow.following_id == anna.id)).is_muted = True
    db.commit()

    following = feed_service.get_feed(db, me, feed_type="following")
    assert [v.id for v in following.videos] == ["v_bala"]
    # Their own profile still shows their posts.
    profile = feed_service.get_feed(db, me, author_id=anna.id)
    assert [v.id for v in profile.videos] == ["v_anna"]

    silenced = notification_service.dispatch_notification(
        db, me.id, "live_started", "anna is live", "Join now", actor_id=anna.id
    )
    assert silenced is None
    liked = notification_service.dispatch_notification(
        db, me.id, "video_like", "anna liked your reel", "", actor_id=anna.id
    )
    assert liked is not None


def test_private_account_lists_are_only_for_approved_followers(client, db):
    me, anna, bala = _user(db, "me"), _user(db, "anna"), _user(db, "bala")
    anna.is_private = True
    db.commit()
    _follow(db, bala, anna)

    # Not a follower: only the counts on the profile, no lists.
    for path in ("/api/follows/u_anna/followers", "/api/follows/u_anna/following"):
        res = client.get(path, headers=_auth(me))
        assert res.status_code == 403, res.text
        assert client.get(path).status_code == 403  # signed out
    assert client.get("/api/profiles/u_anna", headers=_auth(me)).json()["followersCountNum"] == 1

    # An approved follower and the owner can see them.
    assert client.get("/api/follows/u_anna/followers", headers=_auth(bala)).status_code == 200
    own = client.get("/api/follows/u_anna/followers", headers=_auth(anna))
    assert [i["userId"] for i in own.json()["items"]] == ["u_bala"]

    # Public accounts stay open.
    assert client.get("/api/follows/u_bala/following", headers=_auth(me)).status_code == 200


def test_live_cover_accepts_only_pictures_and_stores_a_jpeg(client, db, monkeypatch):
    import io as _io

    from PIL import Image

    from app.services.storage_service import storage_service

    me = _user(db, "me")
    saved: dict[str, bytes] = {}

    def fake_save(data: bytes, key: str, content_type: str | None = None) -> str:
        saved[key] = data
        return storage_service.build_public_url(key)

    monkeypatch.setattr(storage_service, "save_bytes", fake_save)

    buf = _io.BytesIO()
    Image.new("RGB", (2400, 1600), (10, 120, 200)).save(buf, format="PNG")
    res = client.post(
        "/api/live/rooms/cover",
        files={"file": ("frame.png", buf.getvalue(), "image/png")},
        headers=_auth(me),
    )
    assert res.status_code == 200, res.text
    (key, data), = saved.items()
    assert key.startswith(f"live_covers/{me.id}/") and key.endswith(".jpg")
    with Image.open(_io.BytesIO(data)) as stored:
        assert stored.format == "JPEG" and max(stored.size) == 1280

    # A web page pretending to be a picture is refused and nothing is stored.
    bad = client.post(
        "/api/live/rooms/cover",
        files={"file": ("evil.html", b"<script>alert(1)</script>", "text/html")},
        headers=_auth(me),
    )
    assert bad.status_code == 400 and len(saved) == 1
    assert client.post("/api/live/rooms/cover", files={"file": ("a.jpg", b"x", "image/jpeg")}).status_code == 401
