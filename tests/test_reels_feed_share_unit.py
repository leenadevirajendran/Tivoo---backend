"""For You ranking and sharing reels in direct messages, on in-memory SQLite."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password, utc_now
from app.db.session import Base, get_db
from app.main import app
from app.models.user import Follow, User
from app.models.video import Video
from app.modules.chat_realtime.models import DmConversation

PASSWORD_HASH = hash_password("Passw0rd!")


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
        **extra,
    )
    db.add(user)
    db.commit()
    return user


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)[0]}"}


def _video(db: Session, author: User, video_id: str, hours_old: float = 48, **extra) -> Video:
    video = Video(
        id=video_id,
        author_id=author.id,
        caption=f"caption {video_id}",
        audience=extra.pop("audience", "Public"),
        video_url=f"/media/{video_id}.mp4",
        thumbnail_url=f"/media/{video_id}.jpg",
        created_at=utc_now() - timedelta(hours=hours_old),
        **extra,
    )
    db.add(video)
    db.commit()
    return video


def _feed_ids(client: TestClient, user: User | None, **params) -> list[str]:
    headers = _auth(user) if user else {}
    res = client.get("/api/feed/for-you", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return [v["id"] for v in res.json()["videos"]]


def _share(client: TestClient, sender: User, recipient: User, video_id: str):
    return client.post(
        f"/api/dm/with/{recipient.id}/messages",
        json={"messageType": "reel", "videoId": video_id},
        headers=_auth(sender),
    )


def _thread(client: TestClient, viewer: User, peer: User) -> list[dict]:
    res = client.get(f"/api/dm/with/{peer.id}/messages", headers=_auth(viewer))
    assert res.status_code == 200, res.text
    return res.json()["messages"]


# ---------------------------------------------------------------- For You ranking


def test_new_reel_outranks_popular_old_reel(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, alice, "old_hit", hours_old=72, likes_count=40, views_count=500)
    _video(db, alice, "fresh", hours_old=0.5)
    assert _feed_ids(client, bob)[0] == "fresh"


def test_own_new_reel_is_pinned_first_for_its_author_only(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, bob, "bobs_new", hours_old=0.2, likes_count=50, comments_count=20)
    _video(db, alice, "alices_new", hours_old=0.1)
    assert _feed_ids(client, alice, seed="any")[0] == "alices_new"
    # Nobody else gets Alice's reel forced to the top.
    assert _feed_ids(client, bob, seed="any")[0] == "bobs_new"


def test_seed_mixes_order_but_pages_stay_consistent(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    for i in range(12):
        _video(db, alice, f"v{i:02d}", hours_old=48 + i)

    orders = {tuple(_feed_ids(client, bob, seed=f"s{n}")) for n in range(6)}
    assert len(orders) > 1, "different refreshes should not always give the same order"

    full = _feed_ids(client, bob, seed="fixed", page_size=12)
    paged = _feed_ids(client, bob, seed="fixed", page_size=5, page=1)
    paged += _feed_ids(client, bob, seed="fixed", page_size=5, page=2)
    paged += _feed_ids(client, bob, seed="fixed", page_size=5, page=3)
    assert paged == full
    assert sorted(full) == sorted(f"v{i:02d}" for i in range(12))


def test_profile_grid_is_newest_first(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, alice, "older_hit", hours_old=30, likes_count=99)
    _video(db, alice, "newer", hours_old=5)
    res = client.get("/api/videos", params={"author_id": alice.id}, headers=_auth(bob))
    assert [v["id"] for v in res.json()["videos"]] == ["newer", "older_hit"]


# ---------------------------------------------------------------- sharing reels in DMs


def test_shared_reel_reaches_recipient_with_preview(client, db):
    alice, bob, carol = _user(db, "alice"), _user(db, "bob"), _user(db, "carol")
    _video(db, carol, "clip")

    res = _share(client, alice, bob, "clip")
    assert res.status_code == 201, res.text
    sent = res.json()
    assert sent["messageType"] == "reel"
    assert sent["reel"]["videoId"] == "clip"
    assert sent["reel"]["authorUsername"] == "carol"
    assert sent["reel"]["thumbnailUrl"] == "/media/clip.jpg"

    received = _thread(client, bob, alice)
    assert len(received) == 1
    assert received[0]["reel"]["videoId"] == "clip"
    assert received[0]["content"] == "Shared a reel"

    inbox = client.get("/api/dm/conversations", headers=_auth(bob)).json()["conversations"]
    assert inbox[0]["lastMessage"] == "Sent a reel"
    db.expire_all()
    assert db.get(Video, "clip").shares_count == 1


def test_reel_share_needs_a_video_and_text_needs_content(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    url = f"/api/dm/with/{bob.id}/messages"
    assert client.post(url, json={"messageType": "reel"}, headers=_auth(alice)).status_code == 422
    assert client.post(url, json={"content": "   "}, headers=_auth(alice)).status_code == 422
    assert _share(client, alice, bob, "missing").status_code == 404


def test_sharing_is_refused_when_creator_turned_it_off(client, db):
    alice, bob, carol = _user(db, "alice"), _user(db, "bob"), _user(db, "carol")
    _video(db, carol, "locked", allow_share=False)
    assert _share(client, alice, bob, "locked").status_code == 403
    # The creator can still send their own reel.
    assert _share(client, carol, bob, "locked").status_code == 201


def test_sender_cannot_share_a_reel_they_cannot_watch(client, db):
    alice, bob, carol = _user(db, "alice"), _user(db, "bob"), _user(db, "carol", is_private=True)
    _video(db, carol, "private_clip")
    assert _share(client, alice, bob, "private_clip").status_code == 403
    assert db.query(DmConversation).count() == 0


def test_recipient_without_access_sees_no_preview(client, db):
    alice, bob, carol = _user(db, "alice"), _user(db, "bob"), _user(db, "carol")
    _video(db, carol, "fans_only", audience="Followers Only")
    db.add(Follow(follower_id=alice.id, following_id=carol.id, status="following"))
    db.commit()

    assert _share(client, alice, bob, "fans_only").status_code == 201
    assert _thread(client, alice, bob)[0]["reel"]["videoId"] == "fans_only"
    bob_view = _thread(client, bob, alice)[0]
    assert bob_view["messageType"] == "reel"
    assert bob_view["reel"] is None


def test_deleted_reel_shows_as_unavailable(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _video(db, alice, "gone")
    assert _share(client, alice, bob, "gone").status_code == 201
    assert client.delete("/api/videos/gone", headers=_auth(alice)).status_code == 200
    message = _thread(client, bob, alice)[0]
    assert message["messageType"] == "reel"
    assert message["reel"] is None


def test_validator_errors_return_a_readable_422(client, db):
    alice, bob = _user(db, "alice"), _user(db, "bob")
    res = client.post(
        f"/api/dm/with/{bob.id}/messages", json={"messageType": "reel"}, headers=_auth(alice)
    )
    assert res.status_code == 422
    assert res.json()["error"] == "videoId is required to share a reel"
