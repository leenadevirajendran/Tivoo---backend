"""PK battle rules on an in-memory SQLite database (never the real one)."""
from __future__ import annotations

from datetime import timedelta

import jwt
import pytest

from app.core.security import utc_now
from app.models.user import User
from app.modules.pk_battle.models import PkBattle, PkQueueEntry
from app.modules.pk_battle.service import pk_battle_service
from app.modules.wallet_gifts.models import GiftCatalog, UserWallet
from app.realtime.connection_manager import realtime_hub
from tests.test_live_stream_unit import (  # noqa: F401  (pytest fixtures)
    LK_SECRET,
    _auth,
    _block,
    _room,
    _user,
    client,
    db,
    livekit,
)


@pytest.fixture()
def events(monkeypatch):
    """Records realtime messages instead of sending them."""
    sent: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(realtime_hub, "broadcast_room_sync", lambda room, ev, data: sent.append((room, ev, data)))
    monkeypatch.setattr(realtime_hub, "send_to_user_sync", lambda user, ev, data: sent.append((f"user:{user}", ev, data)))
    monkeypatch.setattr(realtime_hub, "broadcast_all_users_sync", lambda ev, data: sent.append(("all", ev, data)))
    return sent


def _two_live_hosts(db):
    a, b = _user(db, "alpha"), _user(db, "bravo")
    _room(db, a, room_id="ra")
    _room(db, b, room_id="rb")
    return a, b


def _invite(client, a: User, b: User, **extra):
    body = {"opponentUserId": b.id, "roomId": "ra", "durationSeconds": 300, **extra}
    return client.post("/api/pk/challenges", json=body, headers=_auth(a))


def _start_battle(client, a: User, b: User) -> str:
    battle_id = _invite(client, a, b).json()["id"]
    res = client.post(f"/api/pk/battles/{battle_id}/accept", json={}, headers=_auth(b))
    assert res.status_code == 200, res.text
    return battle_id


def _gift_catalog(db, coins: int = 100) -> GiftCatalog:
    gift = GiftCatalog(id="g_rose", code="rose", name="Rose", coin_cost=coins, diamond_value=coins // 2)
    db.add(gift)
    db.commit()
    return gift


def _fund(db, user: User, coins: int) -> None:
    db.add(UserWallet(user_id=user.id, coins_balance=coins))
    db.commit()


# ── Invites ─────────────────────────────────────────────────────────────────


def test_only_3_5_or_10_minute_battles(client, db, events):
    a, b = _two_live_hosts(db)
    assert _invite(client, a, b, durationSeconds=45).status_code == 400
    assert _invite(client, a, b, durationSeconds=600).status_code == 201


def test_both_hosts_must_be_live(client, db, events):
    a, b = _user(db, "alpha"), _user(db, "bravo")
    _room(db, a, room_id="ra")
    res = _invite(client, a, b)
    assert res.status_code == 400
    assert "isn't live" in res.json()["detail"]

    _room(db, b, room_id="rb", allow_pk=False)
    res = _invite(client, a, b)
    assert res.status_code == 403


def test_invite_finds_the_opponents_live_and_accept_starts_the_clock(client, db, events):
    a, b = _two_live_hosts(db)
    invite = _invite(client, a, b).json()
    assert invite["status"] == "pending"
    assert invite["hostB"]["roomId"] == "rb"
    assert invite["inviteExpiresAt"] is not None
    assert ("user:u_bravo", "pk_challenge") in [(r, e) for r, e, _ in events]

    started = client.post(f"/api/pk/battles/{invite['id']}/accept", json={}, headers=_auth(b)).json()
    assert started["status"] == "active"
    assert 295 <= started["secondsLeft"] <= 300
    rooms_told = {r for r, e, _ in events if e == "pk_started"}
    assert {"ra", "rb", "user:u_alpha", "user:u_bravo"} <= rooms_told

    cards = client.get("/api/live/rooms", headers=_auth(a)).json()["rooms"]
    assert {c["id"]: c["pkBattleId"] for c in cards} == {"ra": invite["id"], "rb": invite["id"]}


def test_decline_and_cancel_tell_both_hosts(client, db, events):
    a, b = _two_live_hosts(db)
    first = _invite(client, a, b).json()["id"]
    assert client.post(f"/api/pk/battles/{first}/decline", headers=_auth(b)).json()["status"] == "declined"
    second = _invite(client, a, b).json()["id"]
    assert client.post(f"/api/pk/battles/{second}/decline", headers=_auth(a)).json()["status"] == "cancelled"
    updates = [(r, d["status"]) for r, e, d in events if e == "pk_invite_updated"]
    assert ("user:u_alpha", "declined") in updates and ("user:u_bravo", "cancelled") in updates
    # Nobody else can answer an invite.
    third = _invite(client, a, b).json()["id"]
    outsider = _user(db, "charlie")
    assert client.post(f"/api/pk/battles/{third}/accept", json={}, headers=_auth(outsider)).status_code == 403


def test_a_new_invite_replaces_the_unanswered_one(client, db, events):
    a, b = _two_live_hosts(db)
    c = _user(db, "charlie")
    _room(db, c, room_id="rc")
    old = _invite(client, a, b).json()["id"]
    _invite(client, a, c)
    assert db.get(PkBattle, old).status == "cancelled"


def test_unanswered_invite_expires_after_30_seconds(client, db, events):
    a, b = _two_live_hosts(db)
    battle_id = _invite(client, a, b).json()["id"]
    battle = db.get(PkBattle, battle_id)
    battle.created_at = utc_now() - timedelta(seconds=31)
    db.commit()

    pk_battle_service.tick(db)
    assert db.get(PkBattle, battle_id).status == "expired"
    assert any(e == "pk_invite_updated" and d["status"] == "expired" for _, e, d in events)
    assert client.post(f"/api/pk/battles/{battle_id}/accept", json={}, headers=_auth(b)).status_code == 400


# ── Timer, result and leaving ───────────────────────────────────────────────


def test_timer_ends_the_battle_with_the_higher_score_winning(client, db, events):
    a, b = _two_live_hosts(db)
    battle_id = _start_battle(client, a, b)
    battle = db.get(PkBattle, battle_id)
    battle.host_b_score = 500
    battle.ends_at = utc_now() - timedelta(seconds=1)
    db.commit()

    pk_battle_service.tick(db)
    result = client.get(f"/api/pk/battles/{battle_id}").json()
    assert result["status"] == "ended"
    assert result["winnerId"] == b.id
    assert result["endedEarly"] is False
    assert result["resultEndsAt"] is not None
    assert {r for r, e, _ in events if e == "pk_ended"} >= {"ra", "rb"}


def test_host_who_ends_their_live_loses(client, db, events):
    a, b = _two_live_hosts(db)
    battle_id = _start_battle(client, a, b)
    db.get(PkBattle, battle_id).host_b_score = 900  # B leads, but leaves
    db.commit()

    client.post("/api/live/rooms/rb/end", headers=_auth(b))
    result = client.get(f"/api/pk/battles/{battle_id}").json()
    assert result["status"] == "ended"
    assert result["winnerId"] == a.id
    assert result["endedEarly"] is True


def test_cannot_be_in_two_battles(client, db, events):
    a, b = _two_live_hosts(db)
    c = _user(db, "charlie")
    _room(db, c, room_id="rc")
    _start_battle(client, a, b)
    res = client.post("/api/pk/challenges", json={"opponentUserId": a.id, "roomId": "rc"}, headers=_auth(c))
    assert res.status_code == 409
    assert "already in a PK battle" in res.json()["detail"]


# ── Gifts and score ─────────────────────────────────────────────────────────


def test_gift_to_either_side_scores_and_shows_in_both_lives(client, db, events):
    a, b = _two_live_hosts(db)
    fan = _user(db, "fan")
    _gift_catalog(db, coins=100)
    _fund(db, fan, 1000)
    battle_id = _start_battle(client, a, b)

    res = client.post(
        "/api/gifts/send",
        json={"giftId": "g_rose", "receiverId": b.id, "quantity": 2, "liveRoomId": "rb",
              "pkBattleId": battle_id, "idempotencyKey": "k1"},
        headers=_auth(fan),
    )
    assert res.status_code == 201, res.text
    battle = client.get(f"/api/pk/battles/{battle_id}").json()
    assert (battle["hostA"]["score"], battle["hostB"]["score"]) == (0, 200)
    assert battle["hostB"]["topGifters"] == [
        {"id": fan.id, "name": "Fan", "username": "fan", "avatarUrl": "", "points": 200}
    ]
    assert {r for r, e, _ in events if e == "gift_sent"} == {"ra", "rb"}
    db.expire_all()
    assert db.query(UserWallet).filter_by(user_id=fan.id).one().coins_balance == 800


def test_gifts_after_the_end_are_refused(client, db, events):
    a, b = _two_live_hosts(db)
    fan = _user(db, "fan")
    _gift_catalog(db)
    _fund(db, fan, 1000)
    battle_id = _start_battle(client, a, b)
    client.post(f"/api/pk/battles/{battle_id}/end", headers=_auth(a))
    res = client.post(
        "/api/gifts/send",
        json={"giftId": "g_rose", "receiverId": a.id, "liveRoomId": "ra", "pkBattleId": battle_id,
              "idempotencyKey": "k2"},
        headers=_auth(fan),
    )
    assert res.status_code == 400


# ── Seeing the opponent ─────────────────────────────────────────────────────


def test_media_pass_is_watch_only_for_the_other_live(client, db, livekit, events):
    a, b = _two_live_hosts(db)
    viewer = _user(db, "viewer")
    battle_id = _start_battle(client, a, b)

    res = client.get(f"/api/pk/battles/{battle_id}/media", params={"roomId": "ra"}, headers=_auth(viewer))
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["roomId"], body["hostId"], body["identity"]) == ("rb", b.id, f"pk_{viewer.id}")
    grant = jwt.decode(body["token"], LK_SECRET, algorithms=["HS256"])["video"]
    assert grant["room"] == "live_rb"
    assert grant["canPublish"] is False

    # Host A sees host B the same way.
    assert client.get(f"/api/pk/battles/{battle_id}/media", params={"roomId": "ra"}, headers=_auth(a)).json()["hostId"] == b.id
    # A live that isn't in the battle, or someone B blocked, gets nothing.
    assert client.get(f"/api/pk/battles/{battle_id}/media", params={"roomId": "zz"}, headers=_auth(viewer)).status_code == 400
    _block(db, b, viewer)
    assert client.get(f"/api/pk/battles/{battle_id}/media", params={"roomId": "ra"}, headers=_auth(viewer)).status_code == 403


# ── Random match ────────────────────────────────────────────────────────────


def test_random_match_pairs_two_waiting_hosts(client, db, events):
    a, b = _two_live_hosts(db)
    first = client.post("/api/pk/queue/join", json={"roomId": "ra", "durationSeconds": 600}, headers=_auth(a)).json()
    assert first == {"matched": False, "queueStatus": "waiting", "battle": None}
    second = client.post("/api/pk/queue/join", json={"roomId": "rb", "durationSeconds": 180}, headers=_auth(b)).json()
    assert second["matched"] is True
    assert second["battle"]["status"] == "active"
    assert second["battle"]["durationSeconds"] == 180  # the shorter choice wins
    assert ("user:u_alpha", "pk_started") in [(r, e) for r, e, _ in events]


def test_random_match_skips_blocked_people_and_closed_apps(client, db, events):
    a, b = _two_live_hosts(db)
    c = _user(db, "charlie")
    _room(db, c, room_id="rc")
    _block(db, a, b)
    client.post("/api/pk/queue/join", json={"roomId": "ra"}, headers=_auth(a))
    assert client.post("/api/pk/queue/join", json={"roomId": "rb"}, headers=_auth(b)).json()["matched"] is False

    # A's app went away: its search is too old to match.
    for entry in db.query(PkQueueEntry).all():
        entry.updated_at = utc_now() - timedelta(minutes=5)
    db.commit()
    assert client.post("/api/pk/queue/join", json={"roomId": "rc"}, headers=_auth(c)).json()["matched"] is False
    pk_battle_service.tick(db)
    assert {e.host_id: e.status for e in db.query(PkQueueEntry).all()}[a.id] == "cancelled"


# ── Comments and private accounts ───────────────────────────────────────────


def test_comments_are_shared_between_both_lives_during_a_battle(client, db, events):
    a, b = _two_live_hosts(db)
    fan = _user(db, "fan")  # follows nobody
    client.post("/api/chat/live/ra/messages", json={"messageType": "chat", "content": "before"}, headers=_auth(fan))
    assert {r for r, e, _ in events if e == "live_chat"} == {"ra"}

    _start_battle(client, a, b)
    events.clear()
    res = client.post("/api/chat/live/ra/messages", json={"messageType": "chat", "content": "go!"}, headers=_auth(fan))
    assert res.status_code == 201, res.text
    assert {r for r, e, _ in events if e == "live_chat"} == {"ra", "rb"}


def _make_private(db, user):
    user.is_private = True
    db.commit()


def test_private_accounts_live_is_only_for_approved_followers(client, db, events):
    from app.models.user import Follow

    host = _user(db, "secret")
    _make_private(db, host)
    _room(db, host, room_id="rp")
    stranger, pending, friend = _user(db, "stranger"), _user(db, "pending"), _user(db, "friend")
    db.add(Follow(follower_id=pending.id, following_id=host.id, status="requested"))
    db.add(Follow(follower_id=friend.id, following_id=host.id, status="following"))
    db.commit()

    def listed(user):
        headers = _auth(user) if user else {}
        return [r["id"] for r in client.get("/api/live/rooms", headers=headers).json()["rooms"]]

    assert listed(None) == [] and listed(stranger) == [] and listed(pending) == []
    assert listed(friend) == ["rp"] and listed(host) == ["rp"]

    res = client.post("/api/live/rooms/rp/join", headers=_auth(stranger))
    assert res.status_code == 403 and "private" in res.json()["detail"]
    assert client.post("/api/live/rooms/rp/join", headers=_auth(pending)).status_code == 403
    assert client.post("/api/live/rooms/rp/join", headers=_auth(friend)).status_code == 200


def test_pk_with_a_private_host_hides_that_side_from_strangers(client, db, events):
    a, b = _two_live_hosts(db)
    _make_private(db, b)
    stranger = _user(db, "stranger")
    battle_id = _start_battle(client, a, b)

    # The public host's viewers can't get the private host's video, but the hosts can.
    assert client.get(f"/api/pk/battles/{battle_id}/media", params={"roomId": "ra"}, headers=_auth(stranger)).status_code == 403
    assert client.get(f"/api/pk/battles/{battle_id}/media", params={"roomId": "ra"}, headers=_auth(a)).status_code == 200
    # And the battle isn't listed for them.
    assert client.get("/api/pk/battles", headers=_auth(stranger)).json()["battles"] == []
    assert len(client.get("/api/pk/battles", headers=_auth(a)).json()["battles"]) == 1
