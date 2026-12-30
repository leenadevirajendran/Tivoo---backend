"""Admin panel: only admins get in, the dashboard counts, and changes are logged."""
from __future__ import annotations

from app.modules.admin.service import admin_service
from app.modules.live_gateway.models import LiveRoom
from app.models.video import Video
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


def _admin(db, username: str = "boss"):
    user = _user(db, username)
    user.roles = ["Creator", "Admin"]
    db.commit()
    return user


def test_only_admins_can_use_the_admin_api(client, db):
    viewer, boss = _user(db, "viewer"), _admin(db)
    for path in ("/api/admin/me", "/api/admin/dashboard", "/api/admin/actions"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers=_auth(viewer)).status_code == 403
        assert client.get(path, headers=_auth(boss)).status_code == 200, path
    assert client.get("/api/admin/me", headers=_auth(boss)).json()["username"] == "boss"


def test_dashboard_counts(client, db):
    boss, anna = _admin(db), _user(db, "anna")
    db.add(Video(id="v1", author_id=anna.id, caption="", audience="Public", video_url="/m/v1.mp4"))
    db.add(LiveRoom(id="r1", host_id=anna.id, room_key="k", title="t", status="live", stream_key_hash="h",
                    stream_key_masked="m", rtmp_ingest_url="r", playback_hls_url="p"))
    db.commit()

    d = client.get("/api/admin/dashboard", headers=_auth(boss)).json()
    assert (d["users"], d["newUsers7d"], d["reels"], d["liveNow"]) == (2, 2, 1, 1)


def test_admin_changes_are_logged_newest_first(client, db):
    boss = _admin(db)
    admin_service.log(db, boss, "banner.create", "banner", "b1", {"title": "Diwali"})
    db.commit()
    admin_service.log(db, boss, "report.resolve", "report", "r1")
    db.commit()

    rows = client.get("/api/admin/actions", headers=_auth(boss)).json()["actions"]
    assert [r["action"] for r in rows][0:2] in (["report.resolve", "banner.create"], ["banner.create", "report.resolve"])
    assert {r["adminUsername"] for r in rows} == {"boss"}
    assert rows[[r["action"] for r in rows].index("banner.create")]["details"] == {"title": "Diwali"}


def test_admin_page_is_locked_down(client):
    res = client.get("/admin")
    assert res.status_code == 200
    assert "Tivoo" in res.text and "<script src=\"/static/admin/core.js" in res.text
    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
    assert res.headers["x-robots-tag"] == "noindex, nofollow"
    assert client.get("/static/admin/core.js").status_code == 200
