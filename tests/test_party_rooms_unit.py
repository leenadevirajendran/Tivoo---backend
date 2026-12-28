"""Chat (party) room rules on an in-memory SQLite database (never the real one)."""
from __future__ import annotations

import jwt
import pytest

from app.modules.party_rooms.models import PartySeat
from app.modules.wallet_gifts.models import GiftCatalog, UserWallet
from app.realtime.connection_manager import realtime_hub
from tests.test_live_stream_unit import (  # noqa: F401  (pytest fixtures)
    LK_SECRET,
    _auth,
    _block,
    _follow,
    _room,
    _user,
    client,
    db,
    livekit,
)


@pytest.fixture()
def events(monkeypatch):
    sent: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(realtime_hub, "broadcast_room_sync", lambda room, ev, data: sent.append((room, ev, data)))
    monkeypatch.setattr(realtime_hub, "send_to_user_sync", lambda user, ev, data: sent.append((f"user:{user}", ev, data)))
    monkeypatch.setattr(realtime_hub, "broadcast_all_users_sync", lambda ev, data: sent.append(("all", ev, data)))
    return sent


def _can_speak(token: str) -> bool:
    return jwt.decode(token, LK_SECRET, algorithms=["HS256"])["video"]["canPublish"]


def _create(client, host, topic="Night chat") -> dict:
    res = client.post("/api/party/rooms", json={"topic": topic}, headers=_auth(host))
    assert res.status_code == 201, res.text
    return res.json()


def _join(client, user, room_id) -> dict:
    res = client.post(f"/api/party/rooms/{room_id}/join", headers=_auth(user))
    assert res.status_code == 200, res.text
    return res.json()


def _seat_someone(client, host, user, room_id) -> int:
    _join(client, user, room_id)
    assert client.post(f"/api/party/rooms/{room_id}/seat-requests", json={}, headers=_auth(user)).status_code == 200
    res = client.post(f"/api/party/rooms/{room_id}/seat-requests/{user.id}/approve", json={}, headers=_auth(host))
    assert res.status_code == 200, res.text
    return next(s["index"] for s in res.json()["seats"] if s["userId"] == user.id)


# ── Rooms ───────────────────────────────────────────────────────────────────


def test_host_opens_a_room_on_seat_one_and_it_is_listed_apart_from_lives(client, db, events):
    host = _user(db, "host")
    _room(db, _user(db, "streamer"), room_id="normal_live")
    body = _create(client, host)
    room = body["room"]
    assert room["isHost"] and room["topic"] == "Night chat"
    assert room["seats"] == [
        {"userId": host.id, "name": "Host", "username": "host", "avatarUrl": "", "isVerified": False,
         "index": 0, "isHost": True, "micOn": True}
    ]
    assert _can_speak(body["rtc"]["token"])
    assert ("all", "party_rooms_changed", {"roomId": room["id"], "status": "live"}) in events

    party_ids = [r["id"] for r in client.get("/api/party/rooms").json()["rooms"]]
    live_ids = [r["id"] for r in client.get("/api/live/rooms").json()["rooms"]]
    assert party_ids == [room["id"]]
    assert live_ids == ["normal_live"]


def test_listeners_cannot_speak_until_the_host_approves_their_seat(client, db, events, livekit):
    host, fan = _user(db, "host"), _user(db, "fan")
    room_id = _create(client, host)["room"]["id"]

    # Must be in the room to ask.
    res = client.post(f"/api/party/rooms/{room_id}/seat-requests", json={}, headers=_auth(fan))
    assert res.status_code == 400
    joined = _join(client, fan, room_id)
    assert not _can_speak(joined["rtc"]["token"])
    assert joined["room"]["mySeatIndex"] is None

    res = client.post(f"/api/party/rooms/{room_id}/seat-requests", json={"seatIndex": 4}, headers=_auth(fan))
    assert res.json()["myRequestStatus"] == "pending"
    assert any(r == f"user:{host.id}" and e == "party_seat_request" for r, e, _ in events)
    host_view = client.get(f"/api/party/rooms/{room_id}", headers=_auth(host)).json()
    assert [p["userId"] for p in host_view["pendingRequests"]] == [fan.id]

    # Only the host decides.
    assert client.post(f"/api/party/rooms/{room_id}/seat-requests/{fan.id}/approve", json={}, headers=_auth(fan)).status_code == 403
    res = client.post(f"/api/party/rooms/{room_id}/seat-requests/{fan.id}/approve", json={}, headers=_auth(host))
    assert res.status_code == 200
    assert {s["index"]: s["userId"] for s in res.json()["seats"]} == {0: host.id, 4: fan.id}
    assert ("UpdateParticipant", {"room": livekit_room_key(db, room_id), "identity": fan.id,
            "permission": {"canSubscribe": True, "canPublish": True, "canPublishData": True}}) in livekit
    assert any(r == f"user:{fan.id}" and e == "party_seat_request_updated" and d["status"] == "approved"
               for r, e, d in events)
    assert any(e == "party_seats_updated" for _, e, _ in events)
    token = client.post(f"/api/party/rooms/{room_id}/token", headers=_auth(fan)).json()["token"]
    assert _can_speak(token)


def livekit_room_key(db, room_id: str) -> str:
    from app.modules.live_gateway.models import LiveRoom

    return db.get(LiveRoom, room_id).room_key


def test_reject_and_cancel(client, db, events):
    host, fan, other = _user(db, "host"), _user(db, "fan"), _user(db, "other")
    room_id = _create(client, host)["room"]["id"]
    for u in (fan, other):
        _join(client, u, room_id)
        client.post(f"/api/party/rooms/{room_id}/seat-requests", json={}, headers=_auth(u))

    res = client.post(f"/api/party/rooms/{room_id}/seat-requests/{fan.id}/reject", headers=_auth(host))
    assert res.status_code == 200
    assert client.get(f"/api/party/rooms/{room_id}", headers=_auth(fan)).json()["myRequestStatus"] == "rejected"

    res = client.delete(f"/api/party/rooms/{room_id}/seat-requests", headers=_auth(other))
    assert res.json()["myRequestStatus"] == "cancelled"
    assert client.get(f"/api/party/rooms/{room_id}", headers=_auth(host)).json()["pendingRequests"] == []


def test_all_seats_full(client, db, events):
    host = _user(db, "host")
    room_id = _create(client, host)["room"]["id"]
    for i in range(8):
        _seat_someone(client, host, _user(db, f"guest{i}"), room_id)
    late = _user(db, "late")
    _join(client, late, room_id)
    res = client.post(f"/api/party/rooms/{room_id}/seat-requests", json={}, headers=_auth(late))
    assert res.status_code == 409


# ── Seats and mics ──────────────────────────────────────────────────────────


def test_mics_leave_seat_and_host_removal(client, db, events, livekit):
    host, fan = _user(db, "host"), _user(db, "fan")
    room_id = _create(client, host)["room"]["id"]
    seat = _seat_someone(client, host, fan, room_id)

    # The host may mute someone, but only they can unmute themselves.
    assert client.post(f"/api/party/rooms/{room_id}/seats/{seat}/mic", json={"micOn": False}, headers=_auth(host)).status_code == 200
    assert client.post(f"/api/party/rooms/{room_id}/seats/{seat}/mic", json={"micOn": True}, headers=_auth(host)).status_code == 403
    res = client.post(f"/api/party/rooms/{room_id}/seats/{seat}/mic", json={"micOn": True}, headers=_auth(fan))
    assert next(s for s in res.json()["seats"] if s["userId"] == fan.id)["micOn"] is True
    # Listeners can't touch other people's mics.
    stranger = _user(db, "stranger")
    _join(client, stranger, room_id)
    assert client.post(f"/api/party/rooms/{room_id}/seats/0/mic", json={"micOn": False}, headers=_auth(stranger)).status_code == 403

    # Step down: back to listening, LiveKit permission taken away.
    res = client.post(f"/api/party/rooms/{room_id}/seats/leave", headers=_auth(fan))
    assert res.json()["mySeatIndex"] is None
    assert livekit[-1][1]["permission"]["canPublish"] is False

    seat = _seat_someone(client, host, fan, room_id)
    res = client.post(f"/api/party/rooms/{room_id}/seats/{seat}/remove", headers=_auth(host))
    assert [s["userId"] for s in res.json()["seats"]] == [host.id]
    assert any(r == f"user:{fan.id}" and d.get("status") == "removed" for r, _, d in events)
    assert client.post(f"/api/party/rooms/{room_id}/seats/0/remove", headers=_auth(host)).status_code == 400
    assert client.post(f"/api/party/rooms/{room_id}/seats/leave", headers=_auth(host)).status_code == 400


def test_leaving_or_being_removed_frees_the_seat(client, db, events):
    host, fan, troll = _user(db, "host"), _user(db, "fan"), _user(db, "troll")
    room_id = _create(client, host)["room"]["id"]
    _seat_someone(client, host, fan, room_id)
    _seat_someone(client, host, troll, room_id)

    client.post(f"/api/live/rooms/{room_id}/leave", headers=_auth(fan))
    client.post(f"/api/live/rooms/{room_id}/viewers/{troll.id}/remove", headers=_auth(host))
    db.expire_all()
    assert [s.user_id for s in db.query(PartySeat).filter_by(room_id=room_id)] == [host.id]
    # Removed people can't come back in.
    assert client.post(f"/api/party/rooms/{room_id}/join", headers=_auth(troll)).status_code == 403


def test_ending_the_room_clears_seats_and_the_list(client, db, events):
    host, fan = _user(db, "host"), _user(db, "fan")
    room_id = _create(client, host)["room"]["id"]
    _seat_someone(client, host, fan, room_id)
    assert client.post(f"/api/party/rooms/{room_id}/end", headers=_auth(fan)).status_code == 403
    res = client.post(f"/api/party/rooms/{room_id}/end", headers=_auth(host))
    assert res.status_code == 200 and res.json()["status"] == "ended" and res.json()["seats"] == []
    assert ("all", "party_rooms_changed", {"roomId": room_id, "status": "ended"}) in events
    assert client.get("/api/party/rooms").json()["rooms"] == []
    assert client.post(f"/api/party/rooms/{room_id}/join", headers=_auth(fan)).status_code == 400


def test_opening_a_new_room_closes_your_old_one(client, db, events):
    host = _user(db, "host")
    first = _create(client, host)["room"]["id"]
    second = _create(client, host, topic="Round two")["room"]["id"]
    assert [r["id"] for r in client.get("/api/party/rooms").json()["rooms"]] == [second]
    assert client.get(f"/api/party/rooms/{first}", headers=_auth(host)).json()["status"] == "ended"


# ── Who may see a room ──────────────────────────────────────────────────────


def test_private_and_blocked_hosts(client, db, events):
    host, fan, follower = _user(db, "host"), _user(db, "fan"), _user(db, "follower")
    room_id = _create(client, host)["room"]["id"]
    host.is_private = True
    db.commit()
    _follow(db, follower, host)

    assert client.get("/api/party/rooms", headers=_auth(fan)).json()["rooms"] == []
    assert client.post(f"/api/party/rooms/{room_id}/join", headers=_auth(fan)).status_code == 403
    assert [r["id"] for r in client.get("/api/party/rooms", headers=_auth(follower)).json()["rooms"]] == [room_id]
    assert client.post(f"/api/party/rooms/{room_id}/join", headers=_auth(follower)).status_code == 200

    host.is_private = False
    db.commit()
    _block(db, host, fan)
    assert client.get("/api/party/rooms", headers=_auth(fan)).json()["rooms"] == []
    assert client.post(f"/api/party/rooms/{room_id}/join", headers=_auth(fan)).status_code == 403


# ── Gifts ───────────────────────────────────────────────────────────────────


def test_gifts_go_to_the_host_or_someone_on_a_seat(client, db, events):
    host, speaker, listener, fan = (_user(db, n) for n in ("host", "speaker", "listener", "fan"))
    room_id = _create(client, host)["room"]["id"]
    _seat_someone(client, host, speaker, room_id)
    _join(client, listener, room_id)
    _join(client, fan, room_id)
    db.add(GiftCatalog(id="g_rose", code="rose", name="Rose", coin_cost=10, diamond_value=5))
    db.add(UserWallet(user_id=fan.id, coins_balance=100))
    db.commit()

    def gift(to, key):
        return client.post(
            "/api/gifts/send",
            json={"giftId": "g_rose", "receiverId": to.id, "liveRoomId": room_id, "idempotencyKey": key},
            headers=_auth(fan),
        )

    assert gift(host, "k1").status_code == 201
    assert gift(speaker, "k2").status_code == 201
    res = gift(listener, "k3")
    assert res.status_code == 400 and "not on a seat" in res.json()["detail"]
    db.expire_all()
    assert db.query(UserWallet).filter_by(user_id=fan.id).one().coins_balance == 80
    assert db.query(UserWallet).filter_by(user_id=speaker.id).one().diamonds_balance == 5


def test_party_rooms_cannot_join_pk_battles(client, db, events):
    host, other = _user(db, "host"), _user(db, "other")
    room_id = _create(client, host)["room"]["id"]
    _room(db, other, room_id="ro")
    res = client.post(
        "/api/pk/challenges",
        json={"opponentUserId": other.id, "roomId": room_id, "durationSeconds": 300},
        headers=_auth(host),
    )
    assert res.status_code in (400, 403)


def test_chat_room_invite_is_a_card_and_its_alert_opens_the_room(client, db, events):
    host, friend = _user(db, "host"), _user(db, "friend")
    room_id = _create(client, host, topic="Night chat")["room"]["id"]

    res = client.post(
        f"/api/dm/with/{friend.id}/messages",
        json={"messageType": "room_invite", "roomId": room_id},
        headers=_auth(host),
    )
    assert res.status_code == 201, res.text
    invite = res.json()["roomInvite"]
    assert invite["roomId"] == room_id and invite["topic"] == "Night chat" and invite["isOpen"] is True

    # The friend's alert is an invite with the room, not a "new message" one.
    alerts = client.get("/api/notifications", headers=_auth(friend)).json()
    items = alerts["notifications"]
    kinds = [(n["notificationType"], n["data"].get("roomId")) for n in items]
    assert ("chat_room_invite", room_id) in kinds
    assert all(kind != "dm_received" for kind, _ in kinds)

    # After the room ends the card says so, and new invites are refused.
    client.post(f"/api/party/rooms/{room_id}/end", headers=_auth(host))
    thread = client.get(f"/api/dm/with/{host.id}/messages", headers=_auth(friend)).json()
    assert thread["messages"][-1]["roomInvite"]["isOpen"] is False
    again = client.post(
        f"/api/dm/with/{friend.id}/messages",
        json={"messageType": "room_invite", "roomId": room_id},
        headers=_auth(host),
    )
    assert again.status_code == 400
