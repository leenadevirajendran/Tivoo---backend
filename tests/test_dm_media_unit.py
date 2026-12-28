"""Chat photos: upload checks, only your own uploads can be sent, and read receipts."""
from __future__ import annotations

import io

import pytest
from PIL import Image

from app.services.storage_service import storage_service
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture()
def stored(monkeypatch):
    """Keep uploads in memory instead of writing files."""
    saved: dict[str, bytes] = {}

    def fake_save(data: bytes, key: str, content_type: str | None = None) -> str:
        saved[key] = data
        return storage_service.build_public_url(key)

    monkeypatch.setattr(storage_service, "save_bytes", fake_save)
    return saved


def _png(width: int = 2400, height: int = 1200) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 90)).save(buf, format="PNG")
    return buf.getvalue()


def test_photo_upload_is_shrunk_and_sent(client, db, stored):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    up = client.post("/api/dm/media", files={"file": ("p.png", _png(), "image/png")}, headers=_auth(anna))
    assert up.status_code == 201, up.text
    body = up.json()
    assert max(body["width"], body["height"]) == 1600
    assert "/dm/u_anna/" in body["mediaUrl"]
    key = next(iter(stored))
    assert key.startswith("dm/u_anna/") and key.endswith(".jpg")

    sent = client.post(
        "/api/dm/with/u_bala/messages",
        json={"messageType": "image", "mediaUrl": body["mediaUrl"]},
        headers=_auth(anna),
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["messageType"] == "image"
    assert sent.json()["mediaUrl"] == body["mediaUrl"]

    inbox = client.get("/api/dm/conversations", headers=_auth(bala)).json()
    assert inbox["conversations"][0]["lastMessage"] == "📷 Photo"


def test_not_a_photo_is_refused(client, db, stored):
    anna = _user(db, "anna")
    bad = client.post("/api/dm/media", files={"file": ("x.png", b"not an image", "image/png")}, headers=_auth(anna))
    assert bad.status_code == 400
    assert not stored


def test_only_your_own_uploads_can_be_sent(client, db, stored):
    anna, _bala = _user(db, "anna"), _user(db, "bala")
    for url in ("https://evil.example/x.jpg", storage_service.build_public_url("dm/u_bala/other.jpg")):
        res = client.post(
            "/api/dm/with/u_bala/messages",
            json={"messageType": "image", "mediaUrl": url},
            headers=_auth(anna),
        )
        assert res.status_code == 400, url
    # A text message can't carry a picture link.
    text = client.post(
        "/api/dm/with/u_bala/messages",
        json={"messageType": "text", "content": "hi", "mediaUrl": "https://evil.example/x.jpg"},
        headers=_auth(anna),
    )
    assert text.status_code == 201 and text.json()["mediaUrl"] is None


def test_opening_the_chat_marks_messages_seen(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    client.post("/api/dm/with/u_bala/messages", json={"content": "hello"}, headers=_auth(anna))
    before = client.get("/api/dm/with/u_bala/messages", headers=_auth(anna)).json()["messages"]
    assert before[0]["isRead"] is False
    client.get("/api/dm/with/u_anna/messages", headers=_auth(bala))  # bala opens the chat
    after = client.get("/api/dm/with/u_bala/messages", headers=_auth(anna)).json()["messages"]
    assert after[0]["isRead"] is True


def test_messages_never_show_in_notifications_and_phone_alerts_hide_the_text(client, db, monkeypatch):
    from app.modules.notifications_fcm.fcm_client import FcmDispatchOutcome, fcm_client
    from app.modules.notifications_fcm.models import DevicePushToken, PushNotification

    anna, bala = _user(db, "anna"), _user(db, "bala")
    db.add(DevicePushToken(user_id=bala.id, platform="android", fcm_token="tok-bala"))
    # An old message alert from before this change stays hidden.
    db.add(PushNotification(user_id=bala.id, actor_id=anna.id, notification_type="dm_received",
                            title="anna", body="secret old text", data_payload={}))
    db.commit()
    pushed: list[dict] = []
    monkeypatch.setattr(
        fcm_client, "send_to_tokens",
        lambda tokens, title, body, data: pushed.append({"title": title, "body": body}) or FcmDispatchOutcome("sent"),
    )

    for text in ("my secret", "second one"):
        res = client.post(f"/api/dm/with/{bala.id}/messages", json={"content": text}, headers=_auth(anna))
        assert res.status_code == 201, res.text

    assert [p["body"] for p in pushed] == ["1 new message", "2 new messages"]
    assert all("secret" not in p["body"] for p in pushed)
    alerts = client.get("/api/notifications", headers=_auth(bala)).json()
    assert alerts["notifications"] == [] and alerts["unreadCount"] == 0


def test_follow_requests_stay_out_of_the_notifications_list(client, db):
    from app.modules.notifications_fcm.models import PushNotification

    anna, bala = _user(db, "anna"), _user(db, "bala")
    db.add_all([
        PushNotification(user_id=bala.id, actor_id=anna.id, notification_type="follow_request",
                         title="requested to follow you", body="", data_payload={}),
        PushNotification(user_id=bala.id, actor_id=anna.id, notification_type="follow_request_accepted",
                         title="accepted your request", body="", data_payload={}),
    ])
    db.commit()

    alerts = client.get("/api/notifications", headers=_auth(bala)).json()
    assert [n["notificationType"] for n in alerts["notifications"]] == ["follow_request_accepted"]
    assert alerts["unreadCount"] == 1
