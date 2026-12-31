"""Editor changes baked in on the server: checking the values, the FFmpeg step, and the upload."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.exceptions import BadRequestError
from app.core.security import create_access_token, hash_password
from app.db.session import Base, get_db
from app.main import app
from app.models.user import User
from app.services.video_edits import VideoEdits, build_edit_command, parse_edits

WARM = [1.1, 0, 0, 0, 12, 0, 1.0, 0, 0, 4, 0, 0, 0.9, 0, -6, 0, 0, 0, 1, 0]


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db, monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "local_storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "enable_auto_transcode", True)
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _png(w: int = 90, h: int = 160) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (w, h), (255, 215, 0, 128)).save(buf, format="PNG")
    return buf.getvalue()


def _upload(client, db, data: dict, overlay: bytes | None = None):
    user = User(id="u_ed", name="Ed", username="ed", email="ed@example.com", password_hash=hash_password("Passw0rd!"))
    db.add(user)
    db.commit()
    files = {"video": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42fake-video-bytes", "video/mp4")}
    if overlay is not None:
        files["overlay"] = ("layer.png", overlay, "image/png")
    return client.post(
        "/api/videos",
        headers={"Authorization": f"Bearer {create_access_token(user.id)[0]}"},
        files=files,
        data={"caption": "Edited", **data},
    )


# ---------------------------------------------------------------- values


def test_no_edits_means_nothing_to_do():
    edits = parse_edits(None, None, None, None)
    assert edits.is_empty
    # Speed 1x and the plain "Original" matrix are no change either.
    identity = [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0]
    assert parse_edits(0, None, 1.0, json.dumps(identity)).is_empty


def test_values_are_read_and_checked():
    edits = parse_edits(1500, 9000, 1.5, json.dumps(WARM))
    assert (edits.trim_start, edits.trim_end, edits.speed) == (1.5, 9.0, 1.5)
    assert edits.color_matrix == tuple(float(v) for v in WARM)

    for bad in [
        dict(trim_start_ms=5000, trim_end_ms=5200),  # too short
        dict(speed=3.0),
        dict(speed=0.1),
        dict(color_matrix="[1,2,3]"),
        dict(color_matrix="not json"),
        dict(color_matrix=json.dumps([9] * 20)),  # far out of range
    ]:
        args = dict(trim_start_ms=None, trim_end_ms=None, speed=None, color_matrix=None) | bad
        with pytest.raises(BadRequestError):
            parse_edits(**args)


# ---------------------------------------------------------------- ffmpeg


def test_command_with_every_edit():
    edits = VideoEdits(
        trim_start=1.5, trim_end=9.0, speed=2.0, color_matrix=tuple(WARM), overlay_path=Path("/tmp/layer.png")
    )
    cmd = build_edit_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), True, edits, frame_size=(544, 960))
    # Cut before reading (fast and exact with re-encoding), in the original video's time.
    assert cmd[:8] == ["ffmpeg", "-y", "-ss", "1.500", "-t", "7.500", "-i", "in.mp4"]
    assert cmd[8:10] == ["-i", "/tmp/layer.png"]
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.startswith("[0:v]setpts=PTS/2.0000,format=rgb24,colorchannelmixer=rr=1.1000:")
    assert "lutrgb=r='clip(val+12.00,0,255)':g='clip(val+4.00,0,255)':b='clip(val+-6.00,0,255)'" in graph
    # The layer is shrunk to the video's own frame (fit inside), then centred.
    assert "[1:v]scale=544:960:force_original_aspect_ratio=decrease[layer]" in graph
    assert "scale2ref" not in graph
    assert "overlay=x='(main_w-overlay_w)/2':y='(main_h-overlay_h)/2'" in graph
    assert graph.endswith(";[0:a]atempo=2.0000[a]")
    assert cmd[cmd.index("-map") + 1] == "[v]"
    assert "[a]" in cmd and "-c:a" in cmd and cmd[-1] == "out.mp4"


def test_layer_is_left_out_without_a_frame_size():
    edits = VideoEdits(speed=2.0, overlay_path=Path("/tmp/layer.png"))
    cmd = build_edit_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), True, edits)
    assert "/tmp/layer.png" not in cmd and "overlay" not in cmd[cmd.index("-filter_complex") + 1]


def test_turned_phone_videos_use_the_shown_size():
    from app.services.transcoder_service import VideoProbeResult, _stream_rotation

    turned = VideoProbeResult(duration_seconds=5, width=1920, height=1080, has_audio=True, rotation=-90)
    assert turned.display_size == (1080, 1920)
    assert VideoProbeResult(5, 544, 960, True).display_size == (544, 960)
    assert _stream_rotation({"side_data_list": [{"rotation": -90}]}) == -90
    assert _stream_rotation({"tags": {"rotate": "90"}}) == 90
    assert _stream_rotation({}) == 0


def test_command_trim_only_keeps_sound_untouched():
    cmd = build_edit_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), True, VideoEdits(trim_end=4.0))
    assert "-ss" not in cmd and cmd[cmd.index("-t") + 1] == "4.000"
    assert cmd[cmd.index("-filter_complex") + 1] == "[0:v]format=yuv420p[v]"
    assert "0:a?" in cmd and "atempo" not in " ".join(cmd)


def test_command_for_a_silent_video():
    cmd = build_edit_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), False, VideoEdits(speed=0.5))
    assert "-an" in cmd and "atempo" not in " ".join(cmd)


# ---------------------------------------------------------------- upload


def test_upload_passes_edits_and_layer_to_processing(client, db, monkeypatch):
    from app.services.transcoder_service import transcoder_service

    seen: list[VideoEdits | None] = []
    monkeypatch.setattr(transcoder_service, "enqueue_transcode", lambda _v, _p, _vol=1.0, edits=None: seen.append(edits))
    res = _upload(
        client,
        db,
        {"trim_start_ms": "1000", "trim_end_ms": "6000", "speed": "1.5", "color_matrix": json.dumps(WARM)},
        overlay=_png(),
    )
    assert res.status_code == 201, res.text
    (edits,) = seen
    assert (edits.trim_start, edits.trim_end, edits.speed) == (1.0, 6.0, 1.5)
    assert edits.overlay_path is not None and edits.overlay_path.read_bytes() == _png()
    edits.overlay_path.unlink()


def test_upload_without_edits_sends_none_to_do(client, db, monkeypatch):
    from app.services.transcoder_service import transcoder_service

    seen: list[VideoEdits | None] = []
    monkeypatch.setattr(transcoder_service, "enqueue_transcode", lambda _v, _p, _vol=1.0, edits=None: seen.append(edits))
    assert _upload(client, db, {}).status_code == 201
    assert seen[0] is not None and seen[0].is_empty


@pytest.mark.parametrize(
    ("data", "overlay"),
    [({"speed": "5"}, None), ({}, b"GIF89a-not-a-png"), ({"color_matrix": "[1]"}, None)],
)
def test_upload_with_bad_edits_is_refused(client, db, data, overlay):
    res = _upload(client, db, data, overlay=overlay)
    assert res.status_code == 400
