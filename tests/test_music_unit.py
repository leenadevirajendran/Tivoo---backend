"""Editor songs: the catalogue, GET /api/music, choosing a song on upload, and the FFmpeg mix."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.session import Base, get_db
from app.main import app
from app.models.music import MusicTrack, VideoMusic
from app.models.user import User
from app.models.video import Video
from app.services.music_service import MOODS, MusicMix, build_mp4_command, load_catalog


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
def client(db, monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "local_storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "enable_auto_transcode", False)
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _user(db: Session, username: str) -> User:
    user = User(
        id=f"u_{username}", name=username.title(), username=username,
        email=f"{username}@example.com", password_hash=hash_password("Passw0rd!"),
    )
    db.add(user)
    db.commit()
    return user


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)[0]}"}


def _track(db: Session, slug: str, title: str, mood: str, order: int = 0, active: bool = True) -> MusicTrack:
    track = MusicTrack(
        id=f"t_{slug}", slug=slug, title=title, artist="Kevin MacLeod", mood=mood,
        duration_seconds=125.4, storage_key=f"music/{slug}.m4a", audio_url=f"/media/music/{slug}.m4a",
        credit=f'"{title}" Kevin MacLeod (incompetech.com)', license_url="https://creativecommons.org/licenses/by/4.0/",
        sort_order=order, is_active=active,
    )
    db.add(track)
    db.commit()
    return track


# ---------------------------------------------------------------- catalogue


def test_catalog_is_complete_and_licensed():
    tracks = load_catalog()
    assert len(tracks) == 64
    slugs = [t["slug"] for t in tracks]
    assert len(set(slugs)) == len(slugs)
    for t in tracks:
        assert t["mood"] in MOODS
        assert t["sourceUrl"].startswith("https://incompetech.com/")
        assert t["licenseUrl"] == "https://creativecommons.org/licenses/by/4.0/"
        # CC BY: every song carries its credit.
        assert t["title"] in t["credit"] and "Kevin MacLeod" in t["credit"]
    assert {t["mood"] for t in tracks} == set(MOODS)
    indian = [t["title"] for t in tracks if t["mood"] == "Indian"]
    assert "Vadodora" in indian and "Jalandhar" in indian


# ---------------------------------------------------------------- list


def test_music_list_needs_login(client):
    assert client.get("/api/music").status_code == 401


def test_music_list_filters_by_mood_and_search(client, db):
    me = _user(db, "anna")
    _track(db, "carefree", "Carefree", "Happy", order=1)
    _track(db, "vadodora", "Vadodora", "Indian", order=2)
    _track(db, "old", "Old Song", "Happy", order=3, active=False)

    res = client.get("/api/music", headers=_auth(me))
    assert res.status_code == 200
    body = res.json()
    assert [t["title"] for t in body["items"]] == ["Carefree", "Vadodora"]
    assert body["moods"] == ["Happy", "Indian"]
    first = body["items"][0]
    assert first["url"] == "/media/music/carefree.m4a"
    assert first["durationSeconds"] == 125.4
    assert "Kevin MacLeod" in first["credit"]

    indian = client.get("/api/music", params={"mood": "Indian"}, headers=_auth(me)).json()["items"]
    assert [t["title"] for t in indian] == ["Vadodora"]
    found = client.get("/api/music", params={"q": "CARE"}, headers=_auth(me)).json()["items"]
    assert [t["title"] for t in found] == ["Carefree"]


# ---------------------------------------------------------------- upload


def _upload(client, user, **form):
    return client.post(
        "/api/videos",
        headers=_auth(user),
        files={"video": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42fake-video-bytes", "video/mp4")},
        data={"caption": "Dance time", **form},
    )


def test_upload_with_song_records_choice_and_title(client, db):
    me = _user(db, "anna")
    track = _track(db, "pixelland", "Pixelland", "Dance")

    res = _upload(client, me, music_id=track.id, music_volume="0.6", original_volume="0.3", music_title="ignored")
    assert res.status_code == 201, res.text
    video_id = res.json()["id"]
    assert res.json()["musicTitle"] == "Pixelland – Kevin MacLeod"

    choice = db.get(VideoMusic, video_id)
    assert choice is not None and choice.track_id == track.id
    assert choice.music_volume == pytest.approx(0.6)
    assert choice.original_volume == pytest.approx(0.3)
    db.refresh(track)
    assert track.uses_count == 1


def test_upload_with_unknown_or_hidden_song_is_refused(client, db):
    me = _user(db, "anna")
    hidden = _track(db, "gone", "Gone", "Chill", active=False)
    for music_id in ("nope", hidden.id):
        res = _upload(client, me, music_id=music_id)
        assert res.status_code == 400
        assert "song" in res.json()["detail"].lower()
    assert db.query(Video).count() == 0


def test_upload_without_song_is_unchanged(client, db):
    me = _user(db, "anna")
    res = _upload(client, me, music_title="My own sound")
    assert res.status_code == 201
    assert res.json()["musicTitle"] == "My own sound"
    assert db.query(VideoMusic).count() == 0


def test_volumes_out_of_range_are_rejected(client, db):
    me = _user(db, "anna")
    track = _track(db, "cipher", "Cipher", "Dance")
    assert _upload(client, me, music_id=track.id, music_volume="1.5").status_code == 422


# ---------------------------------------------------------------- ffmpeg


def _args_after(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


def test_mp4_command_without_song_keeps_old_behaviour():
    cmd = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), has_audio=True, duration_seconds=12, mix=None)
    assert cmd[:4] == ["ffmpeg", "-y", "-i", "in.mp4"]
    assert _args_after(cmd, "-vf") == "scale='min(1080,iw)':-2"
    assert "-c:a" in cmd and "-filter_complex" not in cmd
    silent = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), has_audio=False, duration_seconds=12, mix=None)
    assert "-an" in silent and silent[-1] == "out.mp4"


def test_mp4_command_mixes_song_with_video_sound():
    mix = MusicMix(music_path=Path("song.m4a"), music_volume=0.6, original_volume=0.5, start_seconds=0)
    cmd = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), has_audio=True, duration_seconds=12.5, mix=mix)
    # Second input loops, so short songs cover long videos.
    song_input = cmd.index("song.m4a")
    assert cmd[song_input - 1] == "-i"
    assert cmd.index("-stream_loop") < song_input
    graph = _args_after(cmd, "-filter_complex")
    assert "[0:v]scale='min(1080,iw)':-2[vout]" in graph
    assert "[0:a]volume=1.000[a0]" in graph and "[1:a]volume=1.200[a1]" in graph
    assert "amix=inputs=2:duration=first" in graph
    assert cmd.count("-map") == 2 and "[aout]" in cmd and "[vout]" in cmd
    assert _args_after(cmd, "-t") == "12.50"
    assert "-vf" not in cmd and cmd[-1] == "out.mp4"


def test_mp4_command_song_only_when_video_is_silent_or_muted():
    mix = MusicMix(music_path=Path("song.m4a"), music_volume=0.8, original_volume=0.0)
    for has_audio in (False, True):
        cmd = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), has_audio=has_audio, duration_seconds=9, mix=mix)
        graph = _args_after(cmd, "-filter_complex")
        assert "amix" not in graph and "[0:a]" not in graph
        assert "[1:a]volume=0.800[aout]" in graph


def _box(kind: bytes, payload: bytes = b"") -> bytes:
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def test_faststart_check_reads_box_order(tmp_path):
    from scripts.import_music import needs_faststart

    slow = tmp_path / "slow.m4a"
    slow.write_bytes(_box(b"ftyp", b"M4A ") + _box(b"free") + _box(b"mdat", b"\0" * 64) + _box(b"moov", b"x"))
    quick = tmp_path / "quick.m4a"
    quick.write_bytes(_box(b"ftyp", b"M4A ") + _box(b"moov", b"x") + _box(b"mdat", b"\0" * 64))
    empty = tmp_path / "empty.m4a"
    empty.write_bytes(b"")

    assert needs_faststart(slow) is True
    assert needs_faststart(quick) is False
    assert needs_faststart(empty) is False


def test_reencode_asks_for_faststart(monkeypatch, tmp_path):
    import scripts.import_music as im

    seen: list[list[str]] = []

    class _Done:
        returncode = 0
        stderr = ""

    def fake_run(cmd, **_kw):
        seen.append(cmd)
        Path(cmd[-1]).write_bytes(b"ok")
        return _Done()

    monkeypatch.setattr(im.subprocess, "run", fake_run)
    im.reencode("ffmpeg", tmp_path / "in.mp3", tmp_path / "out.m4a")
    assert _args_after(seen[0], "-movflags") == "+faststart"


def test_mp4_command_without_song_can_mute_or_lower_the_video_sound():
    from app.services.music_service import build_mp4_command

    muted = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), True, 6.0, None, original_volume=0.0)
    assert "-an" in muted and "-af" not in muted

    half = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), True, 6.0, None, original_volume=0.5)
    assert _args_after(half, "-af") == "volume=0.500"
    assert "-an" not in half

    full = build_mp4_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), True, 6.0, None)
    assert "-af" not in full and "-an" not in full


@pytest.mark.parametrize(
    ("form", "expected"),
    [({"original_volume": "0"}, 0.0), ({"original_volume": "0.4"}, 0.4), ({}, 1.0)],
)
def test_upload_without_song_passes_the_video_sound_to_processing(client, db, monkeypatch, form, expected):
    from app.services.transcoder_service import transcoder_service

    seen: list[float] = []
    monkeypatch.setattr(get_settings(), "enable_auto_transcode", True)
    monkeypatch.setattr(
        transcoder_service, "enqueue_transcode", lambda _vid, _path, vol=1.0, _edits=None: seen.append(vol)
    )
    res = _upload(client, _user(db, "muter"), **form)
    assert res.status_code in (200, 201), res.text
    assert seen == [pytest.approx(expected)]
