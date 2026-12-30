"""Reports: users report people and content; admins review and act. Reporter comes from the token."""
from __future__ import annotations

import pytest

from app.models.user import User
from app.models.video import Video, VideoComment
from app.modules.chat_realtime.models import DmMessage, LiveChatMessage
from app.modules.live_gateway.models import LiveRoom
from app.modules.reports.models import Report
from app.realtime.connection_manager import realtime_hub
from app.services.storage_service import storage_service
from tests.test_live_stream_unit import _auth, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(realtime_hub, "send_to_user_sync", lambda *a, **k: None)
    monkeypatch.setattr(realtime_hub, "broadcast_room_sync", lambda *a, **k: None)
    monkeypatch.setattr(storage_service, "delete_key", lambda *a, **k: None)
    monkeypatch.setattr(storage_service, "delete_prefix", lambda *a, **k: None)


def _admin(db):
    boss = _user(db, "boss")
    boss.roles = ["Creator", "Admin"]
    db.commit()
    return boss


def _report(client, who, kind, target_id, reason="spam", details="", status=201):
    res = client.post("/api/reports", json={"targetType": kind, "targetId": target_id, "reason": reason,
                                            "details": details}, headers=_auth(who))
    assert res.status_code == status, res.text
    return res.json()


def _resolve(client, boss, report_id, action, status=200):
    res = client.post(f"/api/admin/reports/{report_id}/resolve", json={"action": action, "note": "checked"},
                      headers=_auth(boss))
    assert res.status_code == status, res.text
    return res.json()


def _dm(client, sender, to_id, text):
    res = client.post(f"/api/dm/with/{to_id}/messages", json={"content": text}, headers=_auth(sender))
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _video(db, author, vid="v1"):
    db.add(Video(id=vid, author_id=author.id, caption="buy cheap coins", audience="Public", video_url="/m/x.mp4"))
    db.commit()


def _room(db, host, rid="r1"):
    db.add(LiveRoom(id=rid, host_id=host.id, room_key=rid, title="My live", status="live", stream_key_hash="h",
                    stream_key_masked="m", rtmp_ingest_url="r", playback_hls_url="p"))
    db.commit()


def test_report_saves_who_and_what_from_the_server(client, db):
    anna, bala = _user(db, "anna"), _user(db, "bala")
    _video(db, bala)
    rid = _report(client, anna, "reel", "v1", details="scam link")["id"]

    row = db.get(Report, rid)
    assert (row.reporter_id, row.target_user_id, row.status) == (anna.id, bala.id, "open")
    assert row.snapshot["caption"] == "buy cheap coins" and row.snapshot["username"] == "bala"
    # The same open report again is not a new one.
    assert _report(client, anna, "reel", "v1")["id"] == rid
    assert db.query(Report).count() == 1


def test_report_rules(client, db):
    anna, bala, cara = _user(db, "anna"), _user(db, "bala"), _user(db, "cara")
    _video(db, anna)
    assert client.post("/api/reports", json={"targetType": "user", "targetId": bala.id, "reason": "spam"}).status_code == 401
    _report(client, anna, "reel", "v1", status=400)  # own content
    _report(client, anna, "user", anna.id, status=400)  # yourself
    _report(client, anna, "user", "nobody", status=404)
    _report(client, anna, "user", bala.id, reason="bug", status=400)  # problem reason for a person
    # A private message can only be reported by the two people in the chat.
    m1 = _dm(client, bala, anna.id, "hey")
    _report(client, cara, "message", m1, status=404)
    _report(client, bala, "message", m1, status=400)  # your own message
    _report(client, anna, "message", m1, reason="harassment")
    # Problem reports need a few words.
    _report(client, anna, "problem", "", reason="bug", details="short", status=400)
    _report(client, anna, "problem", "", reason="bug", details="The app closes when I open Live")


def test_only_admins_see_and_review_reports(client, db):
    anna, bala, boss = _user(db, "anna"), _user(db, "bala"), _admin(db)
    rid = _report(client, anna, "user", bala.id)["id"]
    assert client.get("/api/admin/reports", headers=_auth(anna)).status_code == 403
    _resolve(client, anna, rid, "dismiss", status=403)

    listed = client.get("/api/admin/reports", headers=_auth(boss)).json()
    assert listed["total"] == 1
    item = listed["reports"][0]
    assert item["reporter"]["username"] == "anna" and item["targetUser"]["username"] == "bala"
    assert client.get("/api/admin/dashboard", headers=_auth(boss)).json()["openReports"] == 1


def test_remove_reel_closes_every_report_on_it_and_is_logged(client, db):
    anna, bala, cara, boss = _user(db, "anna"), _user(db, "bala"), _user(db, "cara"), _admin(db)
    _video(db, bala)
    first = _report(client, anna, "reel", "v1")["id"]
    _report(client, cara, "reel", "v1", reason="nudity")
    assert client.get("/api/admin/reports", headers=_auth(boss)).json()["reports"][0]["openReportsOnTarget"] == 2

    out = _resolve(client, boss, first, "remove_content")
    assert out == {"status": "resolved", "actionTaken": "remove_content", "closedReports": 2}
    assert db.get(Video, "v1") is None
    assert {r.status for r in db.query(Report).all()} == {"resolved"}
    _resolve(client, boss, first, "dismiss", status=400)  # already reviewed
    log = client.get("/api/admin/actions", headers=_auth(boss)).json()["actions"]
    assert log[0]["action"] == "report.remove_content" and log[0]["details"]["reports"] == 2


def test_remove_comments_and_messages(client, db):
    anna, bala, boss = _user(db, "anna"), _user(db, "bala"), _admin(db)
    _video(db, anna)
    _room(db, anna)
    db.add(VideoComment(id="c1", video_id="v1", user_id=bala.id, text="rude"))
    db.add(LiveChatMessage(id="lc1", room_id="r1", sender_id=bala.id, content="rude live"))
    db.commit()
    m1 = _dm(client, bala, anna.id, "rude dm")
    for kind, tid in (("comment", "c1"), ("live_comment", "lc1"), ("message", m1)):
        _resolve(client, boss, _report(client, anna, kind, tid, reason="harassment")["id"], "remove_content")
    db.expire_all()
    assert db.get(VideoComment, "c1") is None and db.get(LiveChatMessage, "lc1") is None
    assert db.get(DmMessage, m1) is None


def test_end_live_and_ban(client, db):
    anna, bala, boss = _user(db, "anna"), _user(db, "bala"), _admin(db)
    _room(db, bala)
    rid = _report(client, anna, "live", "r1", reason="violence")["id"]
    _resolve(client, boss, rid, "end_live")
    db.expire_all()
    assert db.get(LiveRoom, "r1").status == "ended"

    _room(db, bala, "r2")
    rid = _report(client, anna, "user", bala.id, reason="scam")["id"]
    _resolve(client, boss, rid, "ban_user")
    db.expire_all()
    assert db.get(User, bala.id).is_active is False
    assert db.get(LiveRoom, "r2").status == "ended"
    assert client.get("/api/settings/me", headers=_auth(bala)).status_code == 401  # locked out
    # Admins can't be banned from a report.
    rid = _report(client, anna, "user", boss.id)["id"]
    _resolve(client, boss, rid, "ban_user", status=400)
    # Nothing to remove for a person.
    rid = _report(client, anna, "user", _user(db, "dina").id)["id"]
    _resolve(client, boss, rid, "remove_content", status=400)


def test_daily_limit(client, db, monkeypatch):
    from app.modules.reports import service

    monkeypatch.setattr(service, "MAX_REPORTS_PER_DAY", 2)
    anna = _user(db, "anna")
    targets = [_user(db, n).id for n in ("b1", "b2", "b3")]
    _report(client, anna, "user", targets[0])
    _report(client, anna, "user", targets[1])
    _report(client, anna, "user", targets[2], status=429)
