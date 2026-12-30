"""Saving lives: Egress records the host, the MP4 stays private to them, they download, post or delete it."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.config import get_settings
from app.core.security import utc_now
from app.models.video import Video
from app.modules.live_recordings import egress
from app.modules.live_recordings.models import LiveRecording
from app.modules.live_recordings.service import live_recording_service
from app.realtime.connection_manager import realtime_hub
from app.services.transcoder_service import VideoProbeResult, transcoder_service
from tests.test_live_stream_unit import _auth, _signed, _user, client, db, livekit  # noqa: F401 (fixtures)


@pytest.fixture()
def rec_env(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "live_recording_enabled", True)
    monkeypatch.setattr(settings, "recordings_dir", str(tmp_path / "rec"))
    monkeypatch.setattr(settings, "local_storage_dir", str(tmp_path / "media"))
    monkeypatch.setattr(settings, "enable_auto_transcode", False)
    for name in ("send_to_user_sync", "broadcast_room_sync", "broadcast_all_users_sync"):
        monkeypatch.setattr(realtime_hub, name, lambda *a, **k: None)
    started, stopped = [], []

    def start(room_key, identity, filepath):
        started.append((room_key, identity, filepath))
        return f"EG_{len(started)}"

    monkeypatch.setattr(egress, "start_participant_recording", start)
    monkeypatch.setattr(egress, "stop_recording", lambda egress_id: stopped.append(egress_id))
    monkeypatch.setattr(transcoder_service, "probe_video",
                        lambda path: VideoProbeResult(duration_seconds=0.0, width=720, height=1280, has_audio=True))

    def thumb(src, out):
        out.write_bytes(b"JPEG")
        return True

    monkeypatch.setattr(transcoder_service, "extract_thumbnail", thumb)
    return started, stopped


def _live(client, host, save=True):
    res = client.post("/api/live/rooms", json={"title": "Evening chat", "saveRecording": save}, headers=_auth(host))
    assert res.status_code == 201, res.text
    room_id = res.json()["id"]
    assert client.post(f"/api/live/rooms/{room_id}/start", headers=_auth(host)).status_code == 200
    return res.json()


def _egress_done(client, egress_id, status="EGRESS_COMPLETE", seconds=120):
    body = {"event": "egress_ended", "egressInfo": {
        "egressId": egress_id, "status": status, "error": "" if status == "EGRESS_COMPLETE" else "encoder died",
        "fileResults": [{"duration": str(seconds * 1_000_000_000), "size": "7"}]}}
    raw, headers = _signed(body)
    res = client.post("/api/live/livekit/webhook", content=raw, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["result"]


def _write_file(started, index=0, data=b"MP4DATA"):
    from pathlib import Path

    path = Path(started[index][2])
    path.write_bytes(data)
    return path


def test_saved_live_is_private_to_its_host(client, db, rec_env):
    started, stopped = rec_env
    host, other = _user(db, "host"), _user(db, "other")
    room = _live(client, host)
    assert started[0][:2] == (room["roomKey"], host.id)
    root = get_settings().recordings_path
    assert started[0][2].startswith(str(root)) and "media" not in started[0][2]

    assert client.post(f"/api/live/rooms/{room['id']}/end", headers=_auth(host)).status_code == 200
    assert stopped == ["EG_1"] or stopped == []  # stopped in the background
    summary = client.get(f"/api/live/rooms/{room['id']}/summary", headers=_auth(host)).json()
    assert summary["recordingStatus"] == "recording"

    path = _write_file(started)
    assert _egress_done(client, "EG_1") == "ready"
    mine = client.get("/api/live/recordings", headers=_auth(host)).json()
    assert mine["enabled"] is True and mine["keepDays"] == 30
    rec = mine["recordings"][0]
    assert (rec["status"], rec["durationSeconds"], rec["canPostAsReel"], rec["title"]) == ("ready", 120.0, True, "Evening chat")
    assert client.get(rec["thumbnailUrl"]).content == b"JPEG"

    assert client.get("/api/live/recordings", headers=_auth(other)).json()["recordings"] == []
    assert client.get(f"/api/live/recordings/{rec['id']}/download-link", headers=_auth(other)).status_code == 404
    url = client.get(f"/api/live/recordings/{rec['id']}/download-link", headers=_auth(host)).json()["url"]
    got = client.get(url)
    assert got.status_code == 200 and got.content == b"MP4DATA" and "attachment" in got.headers["content-disposition"]
    assert client.get(url.replace(f"u={host.id}", f"u={other.id}")).status_code == 403

    assert client.delete(f"/api/live/recordings/{rec['id']}", headers=_auth(other)).status_code == 404
    assert client.delete(f"/api/live/recordings/{rec['id']}", headers=_auth(host)).status_code == 200
    assert not path.exists() and db.query(LiveRecording).count() == 0


def test_post_as_reel_only_up_to_the_limit(client, db, rec_env):
    started, _ = rec_env
    host = _user(db, "host")
    room = _live(client, host)
    client.post(f"/api/live/rooms/{room['id']}/end", headers=_auth(host))
    path = _write_file(started)
    _egress_done(client, "EG_1", seconds=1000)
    rec_id = db.query(LiveRecording).one().id
    res = client.post(f"/api/live/recordings/{rec_id}/post", json={"caption": "hi"}, headers=_auth(host))
    assert res.status_code == 400 and "15 minutes" in res.text

    db.query(LiveRecording).one().duration_seconds = 600
    db.commit()
    res = client.post(f"/api/live/recordings/{rec_id}/post", json={"caption": "Best of my live #fun",
                                                                    "audience": "Followers Only"}, headers=_auth(host))
    assert res.status_code == 201, res.text
    video = db.get(Video, res.json()["id"])
    assert (video.author_id, video.audience, video.caption) == (host.id, "Followers Only", "Best of my live #fun")
    assert not path.exists() and db.query(LiveRecording).count() == 0


def test_off_switch_and_lives_that_never_started(client, db, rec_env, monkeypatch):
    started, _ = rec_env
    host = _user(db, "host")
    res = client.post("/api/live/rooms", json={"title": "Not saved"}, headers=_auth(host))
    client.post(f"/api/live/rooms/{res.json()['id']}/start", headers=_auth(host))
    assert started == [] and db.query(LiveRecording).count() == 0

    res = client.post("/api/live/rooms", json={"title": "Never started", "saveRecording": True}, headers=_auth(host))
    assert db.query(LiveRecording).count() == 1
    client.post(f"/api/live/rooms/{res.json()['id']}/end", headers=_auth(host))
    assert db.query(LiveRecording).count() == 0

    monkeypatch.setattr(get_settings(), "live_recording_enabled", False)
    _live(client, host)
    assert started == [] and db.query(LiveRecording).count() == 0
    assert client.get("/api/live/recordings", headers=_auth(host)).json()["enabled"] is False


def test_failures_expiry_and_stuck_recordings(client, db, rec_env, monkeypatch):
    started, _ = rec_env
    host = _user(db, "host")
    room = _live(client, host)
    client.post(f"/api/live/rooms/{room['id']}/end", headers=_auth(host))
    path = _write_file(started)
    assert _egress_done(client, "EG_1", status="EGRESS_FAILED") == "failed"
    rec = db.query(LiveRecording).one()
    assert not path.exists() and rec.error == "encoder died"
    assert _egress_done(client, "EG_1") == "ignored"  # a late message changes nothing

    monkeypatch.setattr(egress, "start_participant_recording", lambda *a: None)
    room2 = _live(client, host)
    rec2 = db.query(LiveRecording).filter_by(room_id=room2["id"]).one()
    assert rec2.status == "failed"

    # Egress never reported back: two hours after the end, the file on disk is used.
    monkeypatch.setattr(egress, "start_participant_recording", lambda *a: "EG_9")
    room3 = _live(client, host)
    client.post(f"/api/live/rooms/{room3['id']}/end", headers=_auth(host))
    rec3 = db.query(LiveRecording).filter_by(room_id=room3["id"]).one()
    (get_settings().recordings_path / rec3.file_key).write_bytes(b"X")
    rec3.ended_at = utc_now() - timedelta(hours=3)
    db.commit()
    live_recording_service.cleanup(db)
    assert db.query(LiveRecording).filter_by(room_id=room3["id"]).one().status == "ready"

    for row in db.query(LiveRecording).all():
        row.expires_at = utc_now() - timedelta(seconds=1)
    db.commit()
    live_recording_service.cleanup(db)
    assert db.query(LiveRecording).count() == 0
    assert not (get_settings().recordings_path / rec3.file_key).exists()


def test_egress_request_shape(monkeypatch, livekit):  # noqa: F811 (fixture)
    import httpx
    import jwt

    from tests.test_live_stream_unit import LK_SECRET

    sent = []

    class Res:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"egressId": "EG_abc", "status": "EGRESS_STARTING"}

    def fake_post(url, json, headers, timeout):
        sent.append((url, json, headers))
        return Res()

    monkeypatch.setattr(httpx, "post", fake_post)
    assert egress.start_participant_recording("live_x", "u_host", "/opt/tivoo-recordings/u_host/r1.mp4") == "EG_abc"
    url, body, headers = sent[0]
    assert url == "https://live.example.test/twirp/livekit.Egress/StartParticipantEgress"
    assert body["room_name"] == "live_x" and body["identity"] == "u_host"
    assert body["preset"] == "PORTRAIT_H264_720P_30"
    assert body["file_outputs"] == [{"file_type": "MP4", "filepath": "/opt/tivoo-recordings/u_host/r1.mp4"}]
    claims = jwt.decode(headers["Authorization"][7:], LK_SECRET, algorithms=["HS256"])
    assert claims["video"] == {"roomRecord": True}
    egress.stop_recording("EG_abc")
    assert sent[1][0].endswith("/StopEgress") and sent[1][1] == {"egress_id": "EG_abc"}
