"""Settings, account security, blocking and account removal on in-memory SQLite."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.exceptions import ForbiddenError
from app.core.security import create_access_token, hash_password
from app.db.session import Base, get_db
from app.main import app
from app.models.user import Follow, OTPCode, User, UserSettings
from app.models.video import Video, VideoComment
from app.modules.chat_realtime.schemas import DmSendRequest, LiveChatCreateRequest
from app.modules.chat_realtime.service import chat_realtime_service as chat_service
from app.modules.live_gateway.models import LiveRoom
from app.modules.notifications_fcm import service as notifications_module
from app.modules.notifications_fcm.fcm_client import FcmDispatchOutcome
from app.modules.notifications_fcm.models import DevicePushToken, PushNotification
from app.modules.notifications_fcm.service import notification_service
from app.modules.pk_battle.schemas import PkChallengeRequest
from app.modules.pk_battle.service import pk_battle_service
from app.modules.wallet_gifts.models import GiftCatalog, PayoutRequest, UserWallet
from app.modules.wallet_gifts.schemas import SendGiftRequest
from app.modules.wallet_gifts.service import wallet_gifts_service
from app.schemas.video import CommentCreateRequest
from app.services import auth_service as auth_module
from app.services.feed_service import feed_service
from app.services.profile_service import profile_service

PASSWORD = "Old-passw0rd"
PASSWORD_HASH = hash_password(PASSWORD)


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
def client(db):
    # Not used as a context manager: startup would touch the real database.
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _user(db: Session, username: str, **extra) -> User:
    user = User(
        id=f"u_{username}",
        name=username.title(),
        username=username,
        email=f"{username}@example.com",
        password_hash=PASSWORD_HASH,
        is_email_verified=True,
        **extra,
    )
    db.add(user)
    db.commit()
    return user


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)[0]}"}


def _login(client: TestClient, username: str, password: str = PASSWORD):
    return client.post("/api/auth/login", json={"identifier": username, "password": password})


def _set(client: TestClient, user: User, **prefs) -> None:
    assert client.patch("/api/settings/me", json=prefs, headers=_auth(user)).status_code == 200


def _age_sessions(db: Session, user_id: str) -> None:
    """Make every token issued until now look older than the last session reset."""
    row = db.get(UserSettings, user_id)
    row.tokens_valid_after = row.tokens_valid_after.replace(year=row.tokens_valid_after.year + 1)
    db.commit()


def _video(db: Session, author: User, video_id: str) -> Video:
    video = Video(id=video_id, author_id=author.id, caption="", audience="Public", video_url="/media/x.mp4")
    db.add(video)
    db.commit()
    return video


def _room(db: Session, host: User) -> LiveRoom:
    room = LiveRoom(
        id="room1",
        host_id=host.id,
        room_key="k",
        title="t",
        status="live",
        stream_key_hash="h",
        stream_key_masked="m",
        rtmp_ingest_url="r",
        playback_hls_url="p",
    )
    db.add(room)
    db.commit()
    return room


# ---------------------------------------------------------------- preferences


def test_preferences_default_save_and_stay_separate(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    assert client.get("/api/settings/me").status_code == 401
    assert client.get("/api/settings/me", headers=_auth(alice)).json()["acceptGifts"] is True

    _set(client, alice, acceptGifts=False)
    _set(client, alice, notifyLikes=False)

    saved = client.get("/api/settings/me", headers=_auth(alice)).json()
    assert (saved["acceptGifts"], saved["notifyLikes"], saved["notifyComments"]) == (False, False, True)
    assert client.get("/api/settings/me", headers=_auth(bob)).json()["acceptGifts"] is True
    assert client.patch("/api/settings/me", json={"x": 1}, headers=_auth(bob)).status_code == 422


def test_activity_status_is_hidden_from_others_only(client, db):
    from app.services.presence_service import presence_service

    alice, bob = _user(db, "alice"), _user(db, "bob")
    presence_service.touch(db, alice.id, force=True)  # alice has the app open
    assert profile_service.serialize_profile(db, alice, viewer_id=bob.id).isOnline is True
    _set(client, alice, showActivityStatus=False)
    assert profile_service.serialize_profile(db, alice, viewer_id=bob.id).isOnline is False
    assert profile_service.serialize_profile(db, alice, viewer_id=alice.id).isOnline is True


def test_reel_downloads_are_off_until_the_creator_allows_them(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, alice, "v1")
    locked = _video(db, alice, "v2")
    locked.allow_downloads = False  # turned off for this one reel
    db.commit()

    def flags(viewer) -> dict[str, bool]:
        res = client.get(f"/api/videos?feed_type=for_you&author_id={alice.id}", headers=_auth(viewer))
        assert res.status_code == 200, res.text
        return {v["id"]: v["allowDownloads"] for v in res.json()["videos"]}

    def one(viewer, vid: str) -> bool:
        return client.get(f"/api/videos/{vid}", headers=_auth(viewer)).json()["allowDownloads"]

    assert client.get("/api/settings/me", headers=_auth(alice)).json()["allowReelDownloads"] is False
    assert flags(bob) == {"v1": False, "v2": False}
    assert one(bob, "v1") is False
    assert flags(alice) == {"v1": True, "v2": False}  # the owner can always save their own

    _set(client, alice, allowReelDownloads=True)
    assert flags(bob) == {"v1": True, "v2": False}
    assert one(bob, "v1") is True


@pytest.mark.parametrize(
    "prefs,pushed", [({}, True), ({"notifyLikes": False}, False), ({"notifyMuteAll": True}, False)]
)
def test_muted_notification_stays_in_inbox_without_push(client, db, monkeypatch, prefs, pushed):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    db.add(DevicePushToken(user_id=alice.id, fcm_token="t" * 20, platform="android"))
    db.commit()
    _set(client, alice, **prefs)
    sent: list[list[str]] = []

    def fake_send(tokens=(), **_kwargs):
        sent.append(list(tokens))
        return FcmDispatchOutcome(status="sent")

    monkeypatch.setattr(
        notifications_module,
        "fcm_client",
        SimpleNamespace(send_to_tokens=fake_send),
    )

    notification_service.dispatch_notification(
        db, recipient_id=alice.id, notification_type="video_like", title="t", body="b", actor_id=bob.id
    )

    assert any(sent) is pushed
    assert db.scalar(select(func.count(PushNotification.id))) == 1


def test_creator_switches_are_enforced(client, db):
    host, fan = _user(db, "host"), _user(db, "fan")
    room = _room(db, host)
    gift = GiftCatalog(
        id="gift1", code="rose", name="Rose", coin_cost=10, diamond_value=5, category="basic"
    )
    db.add_all([gift, UserWallet(user_id=fan.id, coins_balance=100)])
    db.commit()
    _set(client, host, liveAllowComments=False, liveAllowInvitations=False, acceptGifts=False)

    with pytest.raises(ForbiddenError):
        chat_service.send_live_message(db, room.id, fan, LiveChatCreateRequest(content="hi"))
    chat_service.send_live_message(db, room.id, host, LiveChatCreateRequest(content="hi"))
    with pytest.raises(ForbiddenError):
        pk_battle_service.create_challenge(db, fan, PkChallengeRequest(opponentUserId=host.id))
    with pytest.raises(ForbiddenError):
        wallet_gifts_service.send_gift(
            db, fan, SendGiftRequest(giftId="gift1", receiverId=host.id, idempotencyKey="g1")
        )
    assert db.scalar(select(UserWallet.coins_balance).where(UserWallet.user_id == fan.id)) == 100


# ---------------------------------------------------------------- login codes


def _otp_settings(monkeypatch, debug: bool) -> None:
    real = auth_module.get_settings()
    monkeypatch.setattr(
        auth_module,
        "get_settings",
        lambda: real.model_copy(update={"app_debug": debug, "mail_app_password": ""}),
    )


@pytest.mark.parametrize("code", ["123456", "000000", "154545", "987654"])
@pytest.mark.parametrize("requested_first", [True, False])
def test_made_up_codes_never_log_in(client, db, monkeypatch, code, requested_first):
    _user(db, "alice")
    _otp_settings(monkeypatch, debug=False)
    monkeypatch.setattr(auth_module, "generate_otp_code", lambda *a, **k: "555555")
    monkeypatch.setattr(auth_module.email_service, "send_otp_email", lambda *a, **k: True)
    if requested_first:
        sent = client.post("/api/auth/email/send-otp", json={"email": "alice@example.com", "purpose": "login"})
        assert sent.status_code == 200
        assert "555555" not in sent.text
    body = {"email": "alice@example.com", "otp": code, "purpose": "login"}
    assert client.post("/api/auth/email/verify-otp", json=body).status_code in (400, 401)
    if requested_first:
        assert client.post("/api/auth/email/verify-otp", json={**body, "otp": "555555"}).status_code == 200


def test_failed_email_does_not_reveal_the_code(client, db, monkeypatch):
    _user(db, "alice")
    _otp_settings(monkeypatch, debug=False)
    monkeypatch.setattr(auth_module, "generate_otp_code", lambda *a, **k: "555555")
    monkeypatch.setattr(auth_module.email_service, "send_otp_email", lambda *a, **k: False)
    res = client.post("/api/auth/email/send-otp", json={"email": "alice@example.com", "purpose": "login"})
    assert res.status_code == 503
    assert "555555" not in res.text
    assert db.scalar(select(func.count(OTPCode.id))) == 0


# ---------------------------------------------------------------- password and sessions


def test_change_password_ends_other_sessions(client, db):
    _user(db, "alice")
    other_device = _login(client, "alice").json()
    headers = {"Authorization": f"Bearer {_login(client, 'alice').json()['accessToken']}"}

    def change(current, new):
        return client.post(
            "/api/auth/change-password",
            json={"currentPassword": current, "newPassword": new},
            headers=headers,
        )

    assert change("wrong-pass", "New-passw0rd").status_code == 400
    assert change(PASSWORD, PASSWORD).status_code == 400
    assert _login(client, "alice").status_code == 200

    changed = change(PASSWORD, "New-passw0rd")
    assert changed.status_code == 200
    fresh = {"Authorization": f"Bearer {changed.json()['accessToken']}"}
    assert client.get("/api/auth/me", headers=fresh).status_code == 200
    assert _login(client, "alice").status_code == 401
    assert _login(client, "alice", "New-passw0rd").status_code == 200
    refreshed = client.post("/api/auth/refresh", json={"refreshToken": other_device["refreshToken"]})
    assert refreshed.status_code == 401

    _age_sessions(db, "u_alice")
    old = {"Authorization": f"Bearer {other_device['accessToken']}"}
    assert client.get("/api/auth/me", headers=old).status_code == 401


# ---------------------------------------------------------------- blocking


def test_block_hides_both_sides_until_unblocked(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, alice, "va")
    _video(db, bob, "vb")
    db.add_all(
        [
            Follow(follower_id=alice.id, following_id=bob.id, status="following"),
            Follow(follower_id=bob.id, following_id=alice.id, status="following"),
        ]
    )
    db.commit()
    feed_service.add_comment(db, bob, "va", CommentCreateRequest(text="hello"))

    assert client.post(f"/api/follows/{alice.id}/block", headers=_auth(alice)).status_code == 400
    assert client.post(f"/api/follows/{bob.id}/block", headers=_auth(alice)).status_code == 200

    db.expire_all()
    assert (alice.followers_count, alice.following_count) == (0, 0)
    assert (bob.followers_count, bob.following_count) == (0, 0)
    for viewer, hidden in ((alice, "vb"), (bob, "va")):
        assert hidden not in {v.id for v in feed_service.get_feed(db, viewer=viewer).videos}
        assert client.get(f"/api/videos/{hidden}", headers=_auth(viewer)).status_code == 404
    assert client.get("/api/videos/va/comments", headers=_auth(alice)).json()["comments"] == []
    assert client.get("/api/profiles/alice", headers=_auth(bob)).status_code == 404
    assert client.get("/api/profiles/bob", headers=_auth(alice)).status_code == 200
    for sender, target in ((alice, bob), (bob, alice)):
        with pytest.raises(ForbiddenError):
            chat_service.send_dm(db, sender, target.id, DmSendRequest(content="hi"))

    # Neither following nor unfollowing may remove the block.
    client.post(f"/api/follows/{alice.id}", headers=_auth(bob))
    client.delete(f"/api/follows/{bob.id}", headers=_auth(alice))
    blocked = client.get("/api/follows/blocked", headers=_auth(alice)).json()
    assert [item["userId"] for item in blocked["items"]] == [bob.id]
    assert client.get("/api/follows/blocked", headers=_auth(bob)).json()["total"] == 0
    # The blocked side cannot lift it either.
    client.delete(f"/api/follows/{alice.id}/block", headers=_auth(bob))
    assert client.get("/api/follows/blocked", headers=_auth(alice)).json()["total"] == 1

    assert client.delete(f"/api/follows/{bob.id}/block", headers=_auth(alice)).status_code == 200
    assert client.get("/api/profiles/alice", headers=_auth(bob)).status_code == 200
    assert client.get("/api/videos/va", headers=_auth(bob)).status_code == 200


# ---------------------------------------------------------------- deactivate and delete


def test_deactivate_hides_account_until_login(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, alice, "va")
    assert client.post("/api/auth/deactivate", headers=_auth(alice)).status_code == 200
    assert client.get("/api/profiles/alice", headers=_auth(bob)).status_code == 404
    assert client.get("/api/videos/va", headers=_auth(bob)).status_code == 404
    assert feed_service.get_feed(db, viewer=bob).videos == []

    assert _login(client, "alice").status_code == 200
    assert client.get("/api/profiles/alice", headers=_auth(bob)).status_code == 200
    assert len(feed_service.get_feed(db, viewer=bob).videos) == 1


def test_account_disabled_by_staff_cannot_log_back_in(client, db):
    _user(db, "alice", is_active=False)
    assert _login(client, "alice").status_code == 401


def test_delete_erases_personal_data_and_keeps_money_records(client, db):
    alice, bob = _user(db, "alice", phone_number="+911234567890"), _user(db, "bob")
    _video(db, alice, "va")
    _video(db, bob, "vb")
    feed_service.add_comment(db, alice, "vb", CommentCreateRequest(text="from alice"))
    feed_service.toggle_like(db, alice, "vb")
    chat_service.send_dm(db, alice, bob.id, DmSendRequest(content="hi"))
    payout = PayoutRequest(user_id=alice.id, diamonds_amount=10, payout_amount=1, payout_method="upi")
    db.add_all([UserWallet(user_id=alice.id, coins_balance=7), payout])
    db.commit()
    headers = _auth(alice)

    def delete(password):
        return client.post("/api/auth/delete-account", json={"password": password}, headers=headers)

    assert delete("wrong-pass").status_code == 400
    assert delete(PASSWORD).status_code == 409
    payout.status = "paid"
    db.commit()
    assert db.get(Video, "va") is not None
    assert delete(PASSWORD).status_code == 200

    db.expire_all()
    ghost = db.get(User, "u_alice")
    assert (ghost.email, ghost.phone_number, ghost.password_hash, ghost.is_active) == (None, None, None, False)
    assert "alice" not in ghost.username
    assert db.get(Video, "va") is None
    assert db.scalar(select(func.count(VideoComment.id))) == 0
    other = db.get(Video, "vb")
    assert (other.comments_count, other.likes_count) == (0, 0)
    assert db.scalar(select(UserWallet.coins_balance).where(UserWallet.user_id == "u_alice")) == 7
    assert db.scalar(select(func.count(PayoutRequest.id))) == 1
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert _login(client, "alice").status_code == 401
    assert chat_service.list_conversations(db, bob).conversations == []
    _user(db, "alice2")  # the old email and username are free again
