"""Signed reel download links: 5 minutes, one viewer, rules checked again when opened."""
from __future__ import annotations

import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.core.config import get_settings
from app.models.video import Video
from app.services import reel_download_service as rds
from app.services.storage_service import storage_service
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture()
def media(tmp_path, monkeypatch):
    file = tmp_path / "videos" / "v1.mp4"
    file.parent.mkdir()
    file.write_bytes(b"MP4DATA")
    real = get_settings()
    monkeypatch.setattr(rds, "get_settings",
                        lambda: SimpleNamespace(jwt_secret_key=real.jwt_secret_key, local_storage_path=tmp_path))
    monkeypatch.setattr(storage_service, "resolve_local_path", lambda key: (tmp_path / key).resolve())
    return file


def _video(db, author, **extra):
    db.add(Video(id="v1", author_id=author.id, caption="", audience="Public", video_url="/media/videos/v1.mp4",
                 video_storage_key="videos/v1.mp4", storage_backend="local", **extra))
    db.commit()


def _allow(client, user, on=True):
    assert client.patch("/api/settings/me", json={"allowReelDownloads": on}, headers=_auth(user)).status_code == 200


def _link(client, user, status=200):
    res = client.get("/api/videos/v1/download-link", headers=_auth(user))
    assert res.status_code == status, res.text
    return res.json().get("url")


def test_owner_and_allowed_viewers_get_a_working_link(client, db, media):
    anna, bob = _user(db, "anna"), _user(db, "bob")
    _video(db, anna)
    assert client.get("/api/videos/v1/download-link").status_code == 401
    _link(client, bob, status=403)  # downloads are off by default
    url = _link(client, anna)  # the owner can always save
    res = client.get(url)
    assert res.status_code == 200 and res.content == b"MP4DATA"
    assert "attachment" in res.headers["content-disposition"]

    _allow(client, anna)
    assert client.get(_link(client, bob)).content == b"MP4DATA"


def test_links_are_checked_when_opened(client, db, media):
    anna, bob, eve = _user(db, "anna"), _user(db, "bob"), _user(db, "eve")
    _video(db, anna)
    _allow(client, anna)
    url = _link(client, bob)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}

    assert client.get(url.replace(q["sig"], q["sig"][:-2] + "AA")).status_code == 403  # tampered
    assert client.get(url.replace(f"u={bob.id}", f"u={eve.id}")).status_code == 403  # someone else
    old = int(time.time()) - 1
    assert client.get(f"/api/videos/v1/download?u={bob.id}&exp={old}&sig={rds._sign('v1', bob.id, old)}").status_code == 403

    _allow(client, anna, on=False)  # turned off after the link was made
    assert client.get(url).status_code == 403


def test_private_reels_and_reels_without_the_flag(client, db, media):
    anna, bob = _user(db, "anna"), _user(db, "bob")
    _video(db, anna, allow_downloads=False)
    _allow(client, anna)
    _link(client, bob, status=403)
    db.get(Video, "v1").allow_downloads, db.get(Video, "v1").audience = True, "Only Me"
    db.commit()
    _link(client, bob, status=403)
