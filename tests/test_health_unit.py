"""The public health page says only "up or not"; the setup details are admin-only."""
from __future__ import annotations

import json

import pytest

import app.routers.web as web
from app.core.config import get_settings
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def db_up(monkeypatch):
    monkeypatch.setattr(web, "check_db_health", lambda: True)
    monkeypatch.setattr(get_settings(), "mail_sender", "sender@example.com")


def test_public_health_shows_nothing_about_the_setup(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "app": get_settings().app_name, "database": {"connected": True}}
    text = json.dumps(res.json())
    for secretish in ("sender@example.com", "host", "smtp", "livekit", "payments", "fcm", "environment"):
        assert secretish not in text.lower()


def test_health_says_degraded_without_the_database(client, monkeypatch):
    monkeypatch.setattr(web, "check_db_health", lambda: False)
    assert client.get("/api/health").json()["status"] == "degraded"


def test_server_details_are_for_admins_only(client, db):
    anna = _user(db, "anna")
    boss = _user(db, "boss")
    boss.roles = ["Creator", "Admin"]
    db.commit()

    assert client.get("/api/admin/server").status_code == 401
    assert client.get("/api/admin/server", headers=_auth(anna)).status_code == 403

    full = client.get("/api/admin/server", headers=_auth(boss)).json()
    assert full["database"]["connected"] is True and "name" in full["database"]
    assert full["emailOtp"]["sender"] == "sender@example.com"
    assert {"liveStreaming", "payments", "fcm", "transcoding", "storage"} <= set(full)


def test_api_home_page_does_not_show_the_email_sender(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "sender@example.com" not in page.text
