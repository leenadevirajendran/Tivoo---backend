"""Reel files: public reels open to all, private reels only with an allowed viewer's login,
and the original upload never once the reel is processed."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security import create_access_token
from app.main import GuardedMediaFiles
from app.models.user import Follow
from app.models.video import Video
from app.services import media_access
from tests.test_live_stream_unit import _user, db  # noqa: F401 (fixture)


class _Shared:
    """The test session, handed to the file check without being closed by it."""

    def __init__(self, session):
        self._s = session

    def __getattr__(self, name):
        return getattr(self._s, name)

    def close(self):
        pass


@pytest.fixture(autouse=True)
def wired(db, monkeypatch):
    media_access.clear()
    monkeypatch.setattr(media_access, "_new_session", lambda: _Shared(db))
    yield
    media_access.clear()


def _reel(db, vid, author, audience="Public", processed=True):
    raw = f"videos/{vid}/raw.mp4"
    db.add(Video(
        id=vid, author_id=author.id, caption="", audience=audience,
        raw_storage_key=raw, video_storage_key=f"videos/{vid}/video.mp4" if processed else raw,
        video_url=f"/media/videos/{vid}/video.mp4",
    ))
    db.commit()


def _token(user):
    return create_access_token(user.id)[0]


def test_public_reels_are_open_and_other_media_is_untouched(db):
    anna = _user(db, "anna")
    _reel(db, "pub", anna)
    assert media_access.may_open("videos/pub/video.mp4", None)
    assert media_access.may_open("videos/pub/hls/720p/seg_001.ts", None)
    assert media_access.may_open("profiles/u_anna/avatar.jpg", None)
    assert media_access.may_open("music/song.m4a", None)
    assert not media_access.may_open("videos/missing/video.mp4", None)


def test_original_upload_only_while_processing(db):
    anna = _user(db, "anna")
    _reel(db, "done", anna)
    _reel(db, "busy", anna, processed=False)
    assert not media_access.may_open("videos/done/raw.mp4", None)
    assert not media_access.may_open("videos/done/raw.mp4", _token(anna))
    assert media_access.may_open("videos/busy/raw.mp4", None)


def test_only_me_reel_needs_the_owner(db):
    anna, bob = _user(db, "anna"), _user(db, "bob")
    _reel(db, "mine", anna, audience="Only Me")
    assert not media_access.may_open("videos/mine/video.mp4", None)
    assert not media_access.may_open("videos/mine/video.mp4", _token(bob))
    assert not media_access.may_open("videos/mine/video.mp4", "not-a-token")
    assert media_access.may_open("videos/mine/video.mp4", _token(anna))
    assert media_access.may_open("videos/mine/thumb.jpg", _token(anna))


def test_followers_only_and_private_accounts_need_a_follower(db):
    anna, fan, stranger = _user(db, "anna"), _user(db, "fan"), _user(db, "stranger")
    db.add(Follow(follower_id=fan.id, following_id=anna.id, status="following"))
    db.commit()
    _reel(db, "fans", anna, audience="Followers Only")
    assert media_access.may_open("videos/fans/video.mp4", _token(fan))
    assert not media_access.may_open("videos/fans/video.mp4", _token(stranger))

    anna.is_private = True
    db.commit()
    _reel(db, "pubpriv", anna)
    assert not media_access.may_open("videos/pubpriv/video.mp4", None)
    assert media_access.may_open("videos/pubpriv/video.mp4", _token(fan))


def test_forget_applies_a_change_at_once(db):
    anna = _user(db, "anna")
    _reel(db, "flip", anna)
    assert media_access.may_open("videos/flip/video.mp4", None)
    db.get(Video, "flip").audience = "Only Me"
    db.commit()
    assert media_access.may_open("videos/flip/video.mp4", None)  # remembered for a minute
    media_access.forget("flip")
    assert not media_access.may_open("videos/flip/video.mp4", None)


def test_file_server_sends_or_hides_files(db, tmp_path):
    anna, bob = _user(db, "anna"), _user(db, "bob")
    _reel(db, "secret", anna, audience="Only Me")
    folder = tmp_path / "videos" / "secret"
    folder.mkdir(parents=True)
    (folder / "video.mp4").write_bytes(b"video-bytes")
    web = FastAPI()
    web.mount("/media", GuardedMediaFiles(directory=str(tmp_path)), name="media")
    client = TestClient(web)

    assert client.get("/media/videos/secret/video.mp4").status_code == 404
    bob_try = client.get("/media/videos/secret/video.mp4", headers={"Authorization": f"Bearer {_token(bob)}"})
    assert bob_try.status_code == 404
    ok = client.get("/media/videos/secret/video.mp4", headers={"Authorization": f"Bearer {_token(anna)}"})
    assert ok.status_code == 200 and ok.content == b"video-bytes"
    # Video players ask for parts of the file; that works with the login too.
    part = client.get(
        "/media/videos/secret/video.mp4",
        headers={"Authorization": f"Bearer {_token(anna)}", "Range": "bytes=0-4"},
    )
    assert part.status_code == 206 and part.content == b"video"
