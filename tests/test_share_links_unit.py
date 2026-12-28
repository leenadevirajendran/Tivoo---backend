"""Share links on tivoo.in: preview pages, privacy, home page and Android app links (in-memory SQLite)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password, utc_now
from app.db.session import Base, get_db
from app.main import app
from app.models.user import User
from app.models.video import Video
from app.modules.live_gateway.models import LiveRoom
from app.modules.party_rooms.models import PartyRoom


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _fk(conn, _record) -> None:
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "share_base_url", "https://tivoo.in")
    monkeypatch.setattr(settings, "share_hosts", "tivoo.in,www.tivoo.in")
    monkeypatch.setattr(settings, "android_package_name", "com.example.tivoo")
    monkeypatch.setattr(settings, "android_sha256_fingerprints", "aa:bb, CC:DD")
    monkeypatch.setattr(settings, "app_download_url", "")
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _user(db: Session, username: str, **extra) -> User:
    user = User(
        id=f"u_{username}", name=username.title(), username=username,
        email=f"{username}@example.com", password_hash=hash_password("Passw0rd!"),
        bio=f"{username} bio", avatar_url=f"/media/avatars/{username}.jpg", **extra,
    )
    db.add(user)
    db.commit()
    return user


def _room(db: Session, host: User, room_id: str, status: str = "live", party_topic: str | None = None) -> LiveRoom:
    room = LiveRoom(
        id=room_id, host_id=host.id, room_key=f"live_{room_id}", title="Late night songs",
        status=status, stream_key_hash="x", stream_key_masked="x", rtmp_ingest_url="rtmp://x",
        playback_hls_url="", cover_url=f"/media/live_covers/{room_id}.jpg", viewer_count=12,
        started_at=utc_now(),
    )
    db.add(room)
    db.commit()
    if party_topic:
        db.add(PartyRoom(room_id=room_id, topic=party_topic))
        db.commit()
    return room


def test_asset_links_lists_package_and_fingerprints(client):
    res = client.get("/.well-known/assetlinks.json")
    assert res.status_code == 200
    target = res.json()[0]["target"]
    assert target["package_name"] == "com.example.tivoo"
    assert target["sha256_cert_fingerprints"] == ["AA:BB", "CC:DD"]


def test_live_page_has_preview_tags_and_open_in_app(client, db):
    anna = _user(db, "anna")
    _room(db, anna, "room1")
    res = client.get("/live/room1")
    assert res.status_code == 200
    html = res.text
    assert '<meta property="og:title" content="Late night songs · Anna on Tivoo">' in html
    assert 'content="https://tivoo.in/media/live_covers/room1.jpg"' in html
    assert 'content="https://tivoo.in/live/room1"' in html
    assert "intent://tivoo.in/live/room1#Intent;scheme=https;package=com.example.tivoo;" in html
    assert "12 watching" in html and ">LIVE<" in html


def test_party_room_link_uses_topic_and_room_path(client, db):
    anna = _user(db, "anna")
    _room(db, anna, "party1", party_topic="Tamil karaoke")
    html = client.get("/live/party1").text
    assert "Tamil karaoke" in html
    assert "https://tivoo.in/room/party1" in html


def test_private_and_ended_and_missing_rooms(client, db):
    priv = _user(db, "priv", is_private=True)
    anna = _user(db, "anna")
    _room(db, priv, "secret")
    _room(db, anna, "over", status="ended")

    html = client.get("/room/secret").text
    assert "A private chat room" in html or "A private live" in html
    assert "Late night songs" not in html and "priv" not in html.lower().replace("private", "")

    ended = client.get("/live/over").text
    assert "This live has ended" in ended and "@anna" in ended

    missing = client.get("/live/nope")
    assert missing.status_code == 404
    assert "isn&#39;t available" in missing.text


def test_reel_page_respects_audience_and_escapes_caption(client, db):
    anna = _user(db, "anna")
    priv = _user(db, "priv", is_private=True)
    db.add_all([
        Video(id="v1", author_id=anna.id, caption='<script>alert(1)</script> fun', audience="Public",
              video_url="/media/v1.mp4", thumbnail_url="https://cdn.example/v1.jpg", likes_count=7),
        Video(id="v2", author_id=anna.id, caption="followers secret", audience="Followers Only", video_url="/m"),
        Video(id="v3", author_id=anna.id, caption="only me", audience="Only Me", video_url="/m"),
        Video(id="v4", author_id=priv.id, caption="private author", audience="Public", video_url="/m"),
    ])
    db.commit()

    html = client.get("/reel/v1").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert 'content="https://cdn.example/v1.jpg"' in html and "7 likes" in html

    assert "followers secret" not in client.get("/reel/v2").text
    assert client.get("/reel/v3").status_code == 404
    assert "private author" not in client.get("/reel/v4").text

    old = client.get("/video/v1", follow_redirects=False)
    assert old.status_code == 301 and old.headers["location"] == "/reel/v1"


def test_profile_page_hides_bio_of_private_account(client, db):
    _user(db, "anna")
    _user(db, "priv", is_private=True)
    assert "anna bio" in client.get("/u/anna").text
    priv = client.get("/u/@priv").text
    assert "priv bio" not in priv and ">Private<" in priv
    assert client.get("/u/ghost").status_code == 404


def test_home_page_only_on_tivoo_domain(client):
    home = client.get("/", headers={"host": "tivoo.in"})
    assert home.status_code == 200
    assert "Go live, share reels" in home.text
    portal = client.get("/", headers={"host": "72.62.66.99"})
    assert "Go live, share reels" not in portal.text
