"""Deleting chats like Instagram: unsend for both, delete a message for you, delete a whole chat."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.modules.chat_realtime.models import DmConversation, DmMessage
from app.realtime.connection_manager import realtime_hub
from app.services.storage_service import storage_service
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture()
def pushed(monkeypatch):
    sent: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(realtime_hub, "send_to_user_sync", lambda uid, event, data: sent.append((uid, event, data)))
    return sent


def _send(client, sender, to_id: str, text: str) -> dict:
    res = client.post(f"/api/dm/with/{to_id}/messages", json={"content": text}, headers=_auth(sender))
    assert res.status_code == 201, res.text
    return res.json()


def _thread(client, viewer, peer_id: str) -> list[str]:
    res = client.get(f"/api/dm/with/{peer_id}/messages", headers=_auth(viewer))
    assert res.status_code == 200, res.text
    return [m["content"] for m in res.json()["messages"]]


def _inbox(client, viewer) -> list[dict]:
    return client.get("/api/dm/conversations", headers=_auth(viewer)).json()["conversations"]


def _age_chat(db, seconds: int = 60) -> None:
    """Make every message so far older, so a new one is clearly after a chat delete."""
    for m in db.query(DmMessage).all():
        m.created_at = m.created_at - timedelta(seconds=seconds)
    for c in db.query(DmConversation).all():
        c.last_message_at = c.last_message_at - timedelta(seconds=seconds)
    db.commit()


def test_sender_can_unsend_for_both(client, db, pushed):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _send(client, anna, bala.id, "first")
    oops = _send(client, anna, bala.id, "oops")

    res = client.delete(f"/api/dm/messages/{oops['id']}?scope=everyone", headers=_auth(anna))
    assert res.status_code == 200, res.text
    assert _thread(client, anna, bala.id) == ["first"]
    assert _thread(client, bala, anna.id) == ["first"]
    # The inbox line goes back to the message before it, for both.
    assert _inbox(client, bala)[0]["lastMessage"] == "first"
    assert _inbox(client, anna)[0]["lastMessage"] == "first"
    unsent = [(uid, data) for uid, event, data in pushed if event == "dm_unsent"]
    assert {uid for uid, _ in unsent} == {anna.id, bala.id}
    assert all(d == {"conversationId": oops["conversationId"], "messageId": oops["id"]} for _, d in unsent)


def test_only_the_sender_can_unsend(client, db, pushed):
    anna, bala, cara = _user(db, "anna"), _user(db, "bala"), _user(db, "cara")
    msg = _send(client, anna, bala.id, "hi")
    assert client.delete(f"/api/dm/messages/{msg['id']}?scope=everyone", headers=_auth(bala)).status_code == 403
    # Someone outside the chat can't touch it at all.
    assert client.delete(f"/api/dm/messages/{msg['id']}?scope=me", headers=_auth(cara)).status_code == 404
    assert client.delete(f"/api/dm/messages/{msg['id']}?scope=everyone", headers=_auth(cara)).status_code == 404
    assert _thread(client, bala, anna.id) == ["hi"]


def test_delete_for_you_hides_it_only_for_you(client, db, pushed):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _send(client, anna, bala.id, "keep")
    msg = _send(client, anna, bala.id, "hide me")

    for _ in range(2):  # twice is fine
        res = client.delete(f"/api/dm/messages/{msg['id']}", headers=_auth(bala))
        assert res.status_code == 200, res.text
        assert res.json()["scope"] == "me"
    assert _thread(client, bala, anna.id) == ["keep"]
    assert _thread(client, anna, bala.id) == ["keep", "hide me"]
    assert _inbox(client, bala)[0]["lastMessage"] == "keep"
    assert _inbox(client, anna)[0]["lastMessage"] == "hide me"
    assert not [e for _, e, _ in pushed if e == "dm_unsent"]


def test_hidden_unread_message_is_not_counted(client, db, pushed):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _send(client, anna, bala.id, "one")
    two = _send(client, anna, bala.id, "two")
    assert _inbox(client, bala)[0]["unreadCount"] == 2
    client.delete(f"/api/dm/messages/{two['id']}", headers=_auth(bala))
    assert _inbox(client, bala)[0]["unreadCount"] == 1


def test_delete_chat_for_you_and_it_comes_back_with_new_messages(client, db, pushed):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    first = _send(client, anna, bala.id, "old one")
    _send(client, bala, anna.id, "old two")
    _send(client, anna, bala.id, "unread old")
    _age_chat(db)

    res = client.delete(f"/api/dm/conversations/{first['conversationId']}", headers=_auth(bala))
    assert res.status_code == 200, res.text
    assert _inbox(client, bala) == []
    assert _thread(client, bala, anna.id) == []
    # Anna still has everything.
    assert _thread(client, anna, bala.id) == ["old one", "old two", "unread old"]
    assert len(_inbox(client, anna)) == 1

    # A message after the delete brings the chat back, with only the new message.
    db.query(DmConversation).one()  # same chat
    from app.modules.chat_realtime.models import DmConversationClear

    clear = db.query(DmConversationClear).one()
    clear.cleared_at = clear.cleared_at - timedelta(seconds=5)  # the new message is clearly later
    db.commit()
    _send(client, anna, bala.id, "new hello")
    inbox = _inbox(client, bala)
    assert len(inbox) == 1
    assert inbox[0]["lastMessage"] == "new hello"
    assert inbox[0]["unreadCount"] == 1
    assert _thread(client, bala, anna.id) == ["new hello"]


def test_only_people_in_the_chat_can_delete_it(client, db, pushed):
    anna, bala, cara = _user(db, "anna"), _user(db, "bala"), _user(db, "cara")
    msg = _send(client, anna, bala.id, "hi")
    res = client.delete(f"/api/dm/conversations/{msg['conversationId']}", headers=_auth(cara))
    assert res.status_code == 404
    assert len(_inbox(client, bala)) == 1


def test_unsending_a_photo_deletes_the_file(client, db, pushed, monkeypatch):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    url = storage_service.build_public_url(f"dm/{anna.id}/abc.jpg")
    sent = client.post(
        f"/api/dm/with/{bala.id}/messages", json={"messageType": "image", "mediaUrl": url}, headers=_auth(anna)
    )
    assert sent.status_code == 201, sent.text
    deleted: list[str] = []
    monkeypatch.setattr(storage_service, "delete_key", lambda key: deleted.append(key))

    res = client.delete(f"/api/dm/messages/{sent.json()['id']}?scope=everyone", headers=_auth(anna))
    assert res.status_code == 200, res.text
    assert deleted == [f"dm/{anna.id}/abc.jpg"]
    assert _thread(client, bala, anna.id) == []
    assert _inbox(client, bala)[0]["lastMessage"] == ""
