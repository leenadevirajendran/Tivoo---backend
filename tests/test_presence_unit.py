"""Real "Active now": from the app's check-ins, 2 minutes, hidden like Instagram."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.security import utc_now
from app.models.user import UserPresence
from app.services.presence_service import presence_service
from app.services.profile_service import profile_service
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def fresh_presence():
    presence_service._saved.clear()
    yield
    presence_service._saved.clear()


def _seen(db, user, ago: timedelta) -> None:
    presence_service.touch(db, user.id, force=True)
    row = db.get(UserPresence, user.id)
    row.last_active_at = utc_now() - ago
    db.commit()


def _prefs(client, user, **values):
    res = client.patch("/api/settings/me", json=values, headers=_auth(user))
    assert res.status_code == 200, res.text


def _peer(client, viewer) -> dict:
    return client.get("/api/dm/conversations", headers=_auth(viewer)).json()["conversations"][0]


def _chat(client, a, b):
    res = client.post(f"/api/dm/with/{b.id}/messages", json={"content": "hi"}, headers=_auth(a))
    assert res.status_code == 201, res.text


def test_nobody_is_active_just_for_being_logged_in(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _chat(client, anna, bala)
    peer = _peer(client, bala)
    assert peer["peerOnline"] is False and peer["peerLastActiveAt"] is None
    assert profile_service.serialize_profile(db, anna, viewer_id=bala.id).isOnline is False


def test_active_now_within_two_minutes_then_active_ago(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _chat(client, anna, bala)

    _seen(db, anna, timedelta(seconds=90))
    peer = _peer(client, bala)
    assert peer["peerOnline"] is True and peer["peerLastActiveAt"] is not None

    _seen(db, anna, timedelta(minutes=12))
    peer = _peer(client, bala)
    assert peer["peerOnline"] is False and peer["peerLastActiveAt"] is not None  # "Active 12m ago"
    prof = profile_service.serialize_profile(db, anna, viewer_id=bala.id)
    assert prof.isOnline is False and prof.lastActiveAt is not None

    _seen(db, anna, timedelta(hours=25))
    peer = _peer(client, bala)
    assert peer["peerOnline"] is False and peer["peerLastActiveAt"] is None  # too long ago to show


def test_hidden_status_like_instagram(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _chat(client, anna, bala)
    _seen(db, anna, timedelta(seconds=10))
    _seen(db, bala, timedelta(seconds=10))

    _prefs(client, anna, showActivityStatus=False)
    assert _peer(client, bala)["peerOnline"] is False  # anna hides hers
    assert _peer(client, anna)["peerOnline"] is False  # and so she sees nobody's
    assert profile_service.serialize_profile(db, anna, viewer_id=bala.id).lastActiveAt is None
    assert profile_service.serialize_profile(db, bala, viewer_id=anna.id).lastActiveAt is None

    _prefs(client, anna, showActivityStatus=True)
    assert _peer(client, bala)["peerOnline"] is True
    assert _peer(client, anna)["peerOnline"] is True


def test_check_ins_are_saved_at_most_once_a_minute(db):
    anna = _user(db, "anna")
    presence_service.touch(db, anna.id, force=True)
    row = db.get(UserPresence, anna.id)
    row.last_active_at = utc_now() - timedelta(minutes=5)
    db.commit()
    presence_service.touch(db, anna.id)  # 20 s later: not saved again
    assert utc_now() - db.get(UserPresence, anna.id).last_active_at > timedelta(minutes=4)
    presence_service._saved[anna.id] = utc_now() - timedelta(seconds=61)
    presence_service.touch(db, anna.id)
    assert utc_now() - db.get(UserPresence, anna.id).last_active_at < timedelta(seconds=5)


def test_dm_connection_check_ins_mark_active(client, db, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from app.core.security import create_access_token
    from app.modules.chat_realtime import router as chat_router

    monkeypatch.setattr(chat_router, "SessionLocal", sessionmaker(bind=db.get_bind()))
    anna = _user(db, "anna")
    token = create_access_token(anna.id)[0]
    with client.websocket_connect(f"/ws/dm?token={token}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["event"] == "pong"
    db.expire_all()
    row = db.get(UserPresence, anna.id)
    assert row is not None and utc_now() - row.last_active_at < timedelta(seconds=30)


def test_background_check_ins_do_not_count_and_away_saves_the_leave_time(client, db, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from app.core.security import create_access_token
    from app.modules.chat_realtime import router as chat_router

    monkeypatch.setattr(chat_router, "SessionLocal", sessionmaker(bind=db.get_bind()))
    anna = _user(db, "anna")
    token = create_access_token(anna.id)[0]
    with client.websocket_connect(f"/ws/dm?token={token}") as ws:
        # Connecting from the background, and its check-ins, never count.
        ws.send_json({"type": "ping", "active": False})
        assert ws.receive_json()["event"] == "pong"
        db.expire_all()
        assert db.get(UserPresence, anna.id) is None

        ws.send_json({"type": "ping", "active": True})
        assert ws.receive_json()["event"] == "pong"
        db.expire_all()
        row = db.get(UserPresence, anna.id)
        row.last_active_at = utc_now() - timedelta(seconds=40)
        db.commit()

        ws.send_json({"type": "away"})  # left the screen: saved straight away
        ws.send_json({"type": "ping", "active": False})
        assert ws.receive_json()["event"] == "pong"
    db.expire_all()
    assert utc_now() - db.get(UserPresence, anna.id).last_active_at < timedelta(seconds=5)
