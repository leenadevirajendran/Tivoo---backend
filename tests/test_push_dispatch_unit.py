"""Phone alerts: the title names the person, and the alert carries the notification id."""
from __future__ import annotations

from app.modules.notifications_fcm import service as notif_module
from app.modules.notifications_fcm.fcm_client import FcmDispatchOutcome
from app.modules.notifications_fcm.models import DevicePushToken, PushNotification
from app.modules.notifications_fcm.service import notification_service, push_title
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


class _FakeFcm:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send_to_tokens(self, tokens, title, body, data):
        self.sent.append({"tokens": tokens, "title": title, "body": body, "data": data})
        return FcmDispatchOutcome(status="sent" if tokens else "no_device_tokens")


def test_push_title_puts_the_name_in_front():
    class _Actor:
        name = "Asha"

    assert push_title("liked your post", _Actor()) == "Asha liked your post"
    assert push_title("Asha is LIVE now!", _Actor()) == "Asha is LIVE now!"
    assert push_title("PK Battle Started!", None) == "PK Battle Started!"
    assert push_title("liked your post", None) == "liked your post"


def test_alert_has_name_and_notification_id(client, db, monkeypatch):
    fake = _FakeFcm()
    monkeypatch.setattr(notif_module, "fcm_client", fake)
    anna, bala = _user(db, "anna"), _user(db, "bala")
    db.add(DevicePushToken(user_id=anna.id, platform="android", fcm_token="tok-anna-123456"))
    db.commit()

    notification_service.notify_new_follower(db, follower=bala, recipient_id=anna.id)

    assert len(fake.sent) == 1
    alert = fake.sent[0]
    assert alert["tokens"] == ["tok-anna-123456"]
    assert alert["title"] == f"{bala.name} started following you"
    row = db.query(PushNotification).filter_by(user_id=anna.id).one()
    assert alert["data"]["notificationId"] == row.id
    assert alert["data"]["actorId"] == bala.id
    assert alert["data"]["type"] == "new_follower"
    # The Notifications list keeps its short title; the name shows beside it there.
    assert row.title == "started following you"
    assert "notificationId" not in row.data_payload


def test_register_and_remove_device(client, db):
    anna = _user(db, "anna")
    body = {"fcmToken": "phone-token-abcdef", "platform": "android"}

    res = client.post("/api/notifications/devices", json=body, headers=_auth(anna))
    assert res.status_code == 200, res.text
    assert res.json()["isActive"] is True

    res = client.request(
        "DELETE", "/api/notifications/devices", json={"fcmToken": body["fcmToken"]}, headers=_auth(anna)
    )
    assert res.status_code == 200, res.text
    row = db.query(DevicePushToken).filter_by(fcm_token=body["fcmToken"]).one()
    assert row.is_active is False
