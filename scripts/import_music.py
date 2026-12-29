"""Download the editor's songs (app/data/music_catalog.json) into storage and the `music_tracks` table.

Run on the server after deploying:

    .venv/bin/python scripts/import_music.py

Each song is downloaded once, re-encoded to 128 kbps AAC (smaller, quick to preview) with the
index at the front of the file ("faststart", so phones can start playing before the whole file
has arrived), and saved under `music/<slug>.m4a`. Safe to run again: songs already imported are
only updated (title, mood, credit), older copies with the index at the end are fixed in place
without downloading again, and songs removed from the catalogue are hidden, not deleted.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import SessionLocal, init_db  # noqa: E402
from app.models.music import MusicTrack  # noqa: E402
from app.services.music_service import load_catalog  # noqa: E402
from app.services.storage_service import storage_service  # noqa: E402
from app.services.transcoder_service import transcoder_service  # noqa: E402

USER_AGENT = "TivooMusicImport/1.0"


def storage_key_for(slug: str) -> str:
    return f"music/{slug}.m4a"


def download(url: str, dest: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as resp, dest.open("wb") as out:
        while chunk := resp.read(1024 * 256):
            out.write(chunk)


def reencode(ffmpeg_bin: str, source: Path, dest: Path) -> None:
    cmd = [
        ffmpeg_bin, "-y", "-i", str(source), "-vn", "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
        "-movflags", "+faststart", str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not dest.exists():
        raise RuntimeError((proc.stderr or "ffmpeg failed")[-300:])


def needs_faststart(path: Path) -> bool:
    """True when the MP4 index ('moov') comes after the audio data ('mdat')."""
    with path.open("rb") as f:
        while True:
            header = f.read(8)
            if len(header) < 8:
                return False
            size = int.from_bytes(header[:4], "big")
            kind = header[4:8]
            if kind == b"moov":
                return False
            if kind == b"mdat":
                return True
            if size == 1:  # 64-bit box size follows
                size = int.from_bytes(f.read(8), "big")
                f.seek(size - 16, 1)
            elif size < 8:
                return False
            else:
                f.seek(size - 8, 1)


def make_faststart(ffmpeg_bin: str, path: Path) -> None:
    """Move the index to the front without re-encoding (replaces the file in place)."""
    tmp = path.with_suffix(".faststart.m4a")
    cmd = [ffmpeg_bin, "-y", "-i", str(path), "-c", "copy", "-movflags", "+faststart", str(tmp)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError((proc.stderr or "ffmpeg failed")[-300:])
    tmp.replace(path)


def already_stored(key: str) -> bool:
    if get_settings().storage_backend != "local":
        return False
    path = storage_service.resolve_local_path(key)
    return path.exists() and path.stat().st_size > 0


def main() -> int:
    settings = get_settings()
    init_db()
    catalog = load_catalog()
    db = SessionLocal()
    imported = updated = failed = fixed = 0
    try:
        existing = {t.slug: t for t in db.scalars(select(MusicTrack)).all()}
        wanted = set()
        for order, entry in enumerate(catalog):
            slug = entry["slug"]
            wanted.add(slug)
            key = storage_key_for(slug)
            track = existing.get(slug)
            try:
                duration = track.duration_seconds if track else 0.0
                url = track.audio_url if track else ""
                if track is None or not already_stored(key):
                    with tempfile.TemporaryDirectory(prefix="tivoo_music_") as tmp:
                        raw = Path(tmp) / "source.mp3"
                        out = Path(tmp) / f"{slug}.m4a"
                        download(entry["sourceUrl"], raw)
                        reencode(settings.ffmpeg_bin, raw, out)
                        duration = transcoder_service.probe_video(out).duration_seconds
                        url = storage_service.save_local_file(out, key)
                    imported += 1
                    print(f"  + {entry['title']} ({duration:.0f}s)")
                else:
                    updated += 1
                    local = storage_service.resolve_local_path(key)
                    if needs_faststart(local):
                        make_faststart(settings.ffmpeg_bin, local)
                        fixed += 1
                        print(f"  ~ {entry['title']}: moved index to the front")
                if track is None:
                    track = MusicTrack(slug=slug, storage_key=key, audio_url=url)
                    db.add(track)
                track.title = entry["title"]
                track.artist = entry["artist"]
                track.mood = entry["mood"]
                track.source = entry.get("source", "incompetech")
                track.source_url = entry["sourceUrl"]
                track.license_url = entry.get("licenseUrl", "")
                track.credit = entry.get("credit", "")
                track.storage_key = key
                track.audio_url = url
                track.duration_seconds = duration
                track.sort_order = order
                track.is_active = True
                db.commit()
            except Exception as exc:  # keep going: one bad song must not stop the rest
                db.rollback()
                failed += 1
                print(f"  ! {entry.get('title', slug)}: {exc}")
        hidden = 0
        for slug, track in existing.items():
            if slug not in wanted and track.is_active:
                track.is_active = False
                hidden += 1
        db.commit()
    finally:
        db.close()
    print(
        f"Songs: {imported} downloaded, {updated} already there ({fixed} fixed for quick start), "
        f"{failed} failed, {hidden} hidden."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
