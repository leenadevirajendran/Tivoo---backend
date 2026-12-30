"""The gifter level and verified tick reach profiles, live rooms and live chat (server values only)."""
from __future__ import annotations

import pytest

from app.modules.wallet_gifts.models import UserWallet
from app.realtime.connection_manager import realtime_hub
from tests.test_live_stream_unit import _auth, _room, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(realtime_hub, "send_to_user_sync", lambda *a, **k: None)
    monkeypatch.setattr(realtime_hub, "broadcast_room_sync", lambda *a, **k: None)


def test_levels_and_ticks_are_sent_with_people(client, db):
    host, fan, newbie = _user(db, "host"), _user(db, "fan"), _user(db, "newbie")
    host.is_verified = True
    db.add_all([UserWallet(user_id=host.id, vip_level=15), UserWallet(user_id=fan.id, vip_level=5)])
    db.commit()
    room = _room(db, host)

    assert client.get(f"/api/profiles/{fan.id}").json()["gifterLevel"] == 5
    assert client.get(f"/api/profiles/{newbie.id}").json()["gifterLevel"] == 0  # no wallet yet

    live = client.get(f"/api/live/rooms/{room.id}").json()
    assert (live["hostVerified"], live["hostGifterLevel"]) == (True, 15)

    res = client.post(f"/api/chat/live/{room.id}/messages", json={"messageType": "chat", "content": "hi"},
                      headers=_auth(fan))
    assert res.status_code == 201, res.text
    assert (res.json()["senderGifterLevel"], res.json()["senderVerified"]) == (5, False)
    listed = client.get(f"/api/chat/live/{room.id}/messages").json()["messages"]
    assert listed[-1]["senderGifterLevel"] == 5
