"""Hiding notifications like Instagram: hide one, or Clear all. Only your own rows."""
from __future__ import annotations

from app.modules.notifications_fcm.models import PushNotification
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


def _note(db, user, kind: str = "video_liked", read: bool = False) -> PushNotification:
    row = PushNotification(
        user_id=user.id, notification_type=kind, title="t", body="b", data_payload={}, is_read=read
    )
    db.add(row)
    db.commit()
    return row


def _ids(client, user) -> list[str]:
    res = client.get("/api/notifications", headers=_auth(user))
    assert res.status_code == 200, res.text
    return [n["id"] for n in res.json()["notifications"]]


def test_hide_one_notification(client, db):
    anna = _user(db, "anna")
    keep, gone = _note(db, anna), _note(db, anna)

    res = client.delete(f"/api/notifications/{gone.id}", headers=_auth(anna))
    assert res.status_code == 200, res.text
    assert res.json() == {"deletedCount": 1, "unreadCount": 1}
    assert _ids(client, anna) == [keep.id]


def test_cannot_hide_someone_elses_notification(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    theirs = _note(db, bala)

    res = client.delete(f"/api/notifications/{theirs.id}", headers=_auth(anna))
    assert res.status_code == 404
    assert _ids(client, bala) == [theirs.id]


def test_clear_all_keeps_messages_follow_requests_and_other_people(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _note(db, anna)
    _note(db, anna, read=True)
    dm = _note(db, anna, kind="dm_received")
    request = _note(db, anna, kind="follow_request")
    other = _note(db, bala)

    res = client.delete("/api/notifications", headers=_auth(anna))
    assert res.status_code == 200, res.text
    assert res.json() == {"deletedCount": 2, "unreadCount": 0}
    assert _ids(client, anna) == []
    left = {r.id for r in db.query(PushNotification).all()}
    assert left == {dm.id, request.id, other.id}
