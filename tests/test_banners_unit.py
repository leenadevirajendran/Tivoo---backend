"""Home banners: admins manage them; the app gets only the active ones, in order, with live numbers."""
from __future__ import annotations

from datetime import timedelta
import io

from PIL import Image
import pytest

from app.core.security import utc_now
from app.models.video import Video
from app.modules.banners.models import HomeBanner
from app.modules.live_gateway.models import LiveRoom
from app.services.storage_service import storage_service
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture()
def files(monkeypatch):
    saved, deleted = {}, []
    monkeypatch.setattr(storage_service, "save_bytes",
                        lambda data, key, content_type=None: saved.__setitem__(key, data) or f"/media/{key}")
    monkeypatch.setattr(storage_service, "delete_key", lambda key: deleted.append(key))
    return saved, deleted


def _png(w=1320, h=600) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (255, 200, 0)).save(buf, format="PNG")
    return buf.getvalue()


def _admin(db):
    boss = _user(db, "boss")
    boss.roles = ["Creator", "Admin"]
    db.commit()
    return boss


def _create(client, boss, status=201, image=True, **form):
    data = {"tag": "PK BATTLE", "title": "Tonight", "highlight": "Clash of Stars", "subtitle": "{lives} lives now",
            "ctaText": "Join PK", "linkType": "pk", **{k: str(v) for k, v in form.items()}}
    res = client.post("/api/admin/banners", data=data, headers=_auth(boss),
                      files={"image": ("b.png", _png(), "image/png")} if image else None)
    assert res.status_code == status, res.text
    return res.json()


def _shown(client) -> list[dict]:
    res = client.get("/api/home/banners")
    assert res.status_code == 200
    return res.json()["banners"]


def test_only_admins_manage_banners(client, db, files):
    anna = _user(db, "anna")
    _admin(db)
    assert client.get("/api/admin/banners", headers=_auth(anna)).status_code == 403
    res = client.post("/api/admin/banners", data={"title": "x"}, headers=_auth(anna),
                      files={"image": ("b.png", _png(), "image/png")})
    assert res.status_code == 403
    assert files[0] == {}


def test_create_shows_in_the_app_with_live_numbers(client, db, files):
    boss, anna = _admin(db), _user(db, "anna")
    db.add(LiveRoom(id="r1", host_id=anna.id, room_key="k", title="t", status="live", stream_key_hash="h",
                    stream_key_masked="m", rtmp_ingest_url="r", playback_hls_url="p", viewer_count=12))
    db.commit()
    made = _create(client, boss)
    assert made["state"] == "live" and made["imageUrl"].startswith("/media/banners/")
    key = next(iter(files[0]))
    with Image.open(io.BytesIO(files[0][key])) as img:
        assert img.format == "JPEG" and img.width <= 1600  # re-encoded, never the raw upload

    shown = _shown(client)
    assert [b["title"] for b in shown] == ["Tonight"]
    assert shown[0]["subtitle"] == "1 lives now" and shown[0]["linkType"] == "pk"
    log = client.get("/api/admin/actions", headers=_auth(boss)).json()["actions"]
    assert log[0]["action"] == "banner.create"


def test_dates_switch_and_order(client, db, files):
    boss = _admin(db)
    now = utc_now()
    _create(client, boss, title="Later", startsAt=(now + timedelta(days=1)).isoformat() + "Z")
    _create(client, boss, title="Over", endsAt=(now - timedelta(hours=1)).isoformat() + "Z")
    _create(client, boss, title="Off", isActive="false")
    _create(client, boss, title="Second", sortOrder=2)
    _create(client, boss, title="First", sortOrder=1)
    assert [b["title"] for b in _shown(client)] == ["First", "Second"]
    states = {b["title"]: b["state"] for b in client.get("/api/admin/banners", headers=_auth(boss)).json()["banners"]}
    assert states == {"Later": "scheduled", "Over": "ended", "Off": "off", "Second": "live", "First": "live"}


def test_links_are_checked(client, db, files):
    boss, anna = _admin(db), _user(db, "anna")
    db.add(Video(id="v1", author_id=anna.id, caption="", audience="Public", video_url="/m/v1.mp4"))
    db.commit()
    assert _create(client, boss, linkType="profile", linkValue="@anna")["linkValue"] == anna.id
    assert _create(client, boss, linkType="reel", linkValue="https://tivoo.in/r/v1")["linkValue"] == "v1"
    assert _create(client, boss, linkType="url", linkValue="https://tivoo.in/offer")["linkValue"] == "https://tivoo.in/offer"
    assert _create(client, boss, linkType="wallet", linkValue="ignored")["linkValue"] == ""
    _create(client, boss, status=400, linkType="url", linkValue="javascript:alert(1)")
    _create(client, boss, status=400, linkType="url", linkValue="http://plain.example")
    _create(client, boss, status=400, linkType="profile", linkValue="nobody")
    _create(client, boss, status=400, linkType="reel", linkValue="v404")
    _create(client, boss, status=400, title="x" * 41)
    _create(client, boss, status=422, image=False)
    res = client.post("/api/admin/banners", data={"title": "x"}, headers=_auth(boss),
                      files={"image": ("b.png", b"not an image", "image/png")})
    assert res.status_code == 400


def test_edit_and_delete_clean_up_images(client, db, files):
    boss = _admin(db)
    made = _create(client, boss)
    first_key = next(iter(files[0]))
    res = client.patch(f"/api/admin/banners/{made['id']}", data={"title": "Changed", "endsAt": ""},
                       headers=_auth(boss))
    assert res.status_code == 200 and res.json()["title"] == "Changed" and res.json()["highlight"] == "Clash of Stars"
    res = client.patch(f"/api/admin/banners/{made['id']}", headers=_auth(boss),
                       files={"image": ("c.png", _png(), "image/png")})
    assert res.status_code == 200 and files[1] == [first_key]  # old image removed

    assert client.delete(f"/api/admin/banners/{made['id']}", headers=_auth(boss)).status_code == 200
    assert db.query(HomeBanner).count() == 0 and len(files[1]) == 2
    assert _shown(client) == []
