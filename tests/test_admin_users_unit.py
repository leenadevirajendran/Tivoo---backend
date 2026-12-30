"""Admin Users screen: search, verified tick, ban and unban. All checked on the server."""
from __future__ import annotations

import pytest

from app.models.user import User
from app.models.video import Video
from app.modules.admin.models import AdminAction
from app.realtime.connection_manager import realtime_hub
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(realtime_hub, "send_to_user_sync", lambda *a, **k: None)
    monkeypatch.setattr(realtime_hub, "broadcast_room_sync", lambda *a, **k: None)


def _admin(db, username="boss"):
    user = _user(db, username)
    user.roles = ["Creator", "Admin"]
    db.commit()
    return user


def _post(client, boss, path, body, status=200):
    res = client.post(path, json=body, headers=_auth(boss))
    assert res.status_code == status, res.text
    return res.json()


def test_only_admins_and_search(client, db):
    boss, anna, _ = _admin(db), _user(db, "anna_k"), _user(db, "bob")
    assert client.get("/api/admin/users", headers=_auth(anna)).status_code == 403
    assert client.post("/api/admin/users/u_bob/verify", json={"verified": True}, headers=_auth(anna)).status_code == 403

    found = client.get("/api/admin/users?q=@ANNA", headers=_auth(boss)).json()
    assert [u["username"] for u in found["users"]] == ["anna_k"]
    assert found["users"][0]["state"] == "active"
    by_id = client.get(f"/api/admin/users?q={anna.id}", headers=_auth(boss)).json()["users"]
    assert [u["id"] for u in by_id] == [anna.id]
    assert client.get("/api/admin/users?status=weird", headers=_auth(boss)).status_code == 422
    detail = client.get(f"/api/admin/users/{anna.id}", headers=_auth(boss)).json()
    assert detail["email"] == "anna_k@example.com" and detail["coins"] == 0
    assert client.get("/api/admin/users/nobody", headers=_auth(boss)).status_code == 404


def test_verify_shows_the_tick_everywhere_and_is_logged(client, db):
    boss, anna = _admin(db), _user(db, "anna")
    db.add(Video(id="v1", author_id=anna.id, caption="", audience="Public", video_url="/m/v1.mp4"))
    db.commit()

    out = _post(client, boss, f"/api/admin/users/{anna.id}/verify", {"verified": True, "note": "real creator"})
    assert out["isVerified"] is True
    assert client.get(f"/api/profiles/{anna.id}").json()["isVerified"] is True
    assert client.get("/api/videos/v1").json()["authorVerified"] is True
    assert [u["id"] for u in client.get("/api/admin/users?status=verified", headers=_auth(boss)).json()["users"]] == [anna.id]

    _post(client, boss, f"/api/admin/users/{anna.id}/verify", {"verified": False})
    assert client.get(f"/api/profiles/{anna.id}").json()["isVerified"] is False
    actions = [a.action for a in db.query(AdminAction).order_by(AdminAction.created_at).all()]
    assert actions == ["user.verify", "user.unverify"]


def test_ban_locks_the_account_until_unbanned(client, db):
    boss, anna = _admin(db), _user(db, "anna")
    assert client.get("/api/users/me", headers=_auth(anna)).status_code == 200

    out = _post(client, boss, f"/api/admin/users/{anna.id}/ban", {"banned": True, "note": "scam"})
    assert out["state"] == "banned"
    assert client.get("/api/users/me", headers=_auth(anna)).status_code == 401
    login = client.post("/api/auth/login", json={"identifier": "anna@example.com", "password": "x"})
    assert login.status_code in (400, 401)

    out = _post(client, boss, f"/api/admin/users/{anna.id}/ban", {"banned": False})
    assert out["state"] == "active"
    db.expire_all()
    assert db.get(User, anna.id).is_active is True
    _post(client, boss, f"/api/admin/users/{anna.id}/ban", {"banned": False}, status=400)  # not banned now
    actions = [a.action for a in db.query(AdminAction).order_by(AdminAction.created_at).all()]
    assert actions == ["user.ban", "user.unban"]


def test_cannot_ban_admins_self_or_change_deleted_accounts(client, db):
    boss, other_admin, gone = _admin(db), _admin(db, "boss2"), _user(db, "gone")
    _post(client, boss, f"/api/admin/users/{boss.id}/ban", {"banned": True}, status=400)
    _post(client, boss, f"/api/admin/users/{other_admin.id}/ban", {"banned": True}, status=400)

    gone.username, gone.email, gone.password_hash, gone.is_active = "deleted_abc", None, None, False
    db.commit()
    assert client.get(f"/api/admin/users/{gone.id}", headers=_auth(boss)).json()["state"] == "deleted"
    _post(client, boss, f"/api/admin/users/{gone.id}/ban", {"banned": False}, status=400)
    _post(client, boss, f"/api/admin/users/{gone.id}/verify", {"verified": True}, status=400)
