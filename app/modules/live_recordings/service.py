"""Saving lives: the host turns on "Save this live", LiveKit Egress records their camera and mic,
and the MP4 waits privately for the host (download, post as a reel, or delete).

- Recordings live in RECORDINGS_DIR, outside the public /media folder, and are only reachable
  through short-lived signed links made for their host.
- Unposted recordings are deleted after LIVE_RECORDING_KEEP_DAYS.
- Posting copies the file into the normal reel pipeline, then deletes the recording.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.core.security import utc_now
from app.models.user import User
from app.modules.live_recordings import egress
from app.modules.live_recordings.models import LiveRecording
from app.modules.live_recordings.schemas import LiveRecordingListResponse, LiveRecordingResponse

if TYPE_CHECKING:
    from app.modules.live_gateway.models import LiveRoom

_logger = logging.getLogger(__name__)
LINK_SECONDS = 300
THUMB_LINK_SECONDS = 3600
_FAILED_KEEP = timedelta(days=1)
_STUCK_AFTER = timedelta(hours=2)
_DONE = {"EGRESS_COMPLETE", "EGRESS_LIMIT_REACHED"}
_BAD = {"EGRESS_FAILED", "EGRESS_ABORTED"}


def _key() -> bytes:
    return hashlib.sha256(b"tivoo-live-recording:" + get_settings().jwt_secret_key.encode()).digest()


def _sign(rec_id: str, kind: str, user_id: str, exp: int) -> str:
    mac = hmac.new(_key(), f"{rec_id}:{kind}:{user_id}:{exp}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def _signed_url(rec: LiveRecording, kind: str, seconds: int) -> tuple[str, datetime]:
    exp = int(time.time()) + seconds
    sig = _sign(rec.id, kind, rec.host_id, exp)
    url = f"/api/live/recordings/{rec.id}/{kind}?u={rec.host_id}&exp={exp}&sig={sig}"
    return url, datetime.fromtimestamp(exp, tz=timezone.utc)


def _path(key: str) -> Path | None:
    if not key:
        return None
    root = get_settings().recordings_path.resolve()
    path = (root / key).resolve()
    return path if path.is_relative_to(root) else None


def _remove_files(rec: LiveRecording) -> None:
    for key in (rec.file_key, rec.thumb_key):
        path = _path(key)
        if path is not None:
            path.unlink(missing_ok=True)


def _nanos_to_seconds(value) -> float:
    try:
        return round(int(value) / 1_000_000_000, 2)
    except (TypeError, ValueError):
        return 0.0


class LiveRecordingService:
    # ---------------------------------------------------------------- live lifecycle

    def enabled(self) -> bool:
        return get_settings().live_recording_enabled

    def request(self, db: Session, room: LiveRoom) -> None:
        """The host asked to save this live (called when the room is created; not committed)."""
        if not self.enabled():
            return
        db.add(LiveRecording(room_id=room.id, host_id=room.host_id, title=(room.title or "")[:150]))

    def on_room_started(self, db: Session, room: LiveRoom) -> None:
        rec = db.scalar(select(LiveRecording).where(LiveRecording.room_id == room.id))
        if rec is None or rec.status != "waiting":
            return
        # Straight in RECORDINGS_DIR: Egress runs as its own (non-root) user and owns that
        # folder, so it can't write into subfolders the API would create as root.
        rec.file_key = f"{rec.id}.mp4"
        target = _path(rec.file_key)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            _logger.exception("Could not create the recordings folder.")
        egress_id = egress.start_participant_recording(room.room_key, room.host_id, str(target))
        rec.started_at = utc_now()
        if egress_id:
            rec.egress_id = egress_id
            rec.status = "recording"
        else:
            self._fail(rec, "Recording could not start.")
        db.commit()

    def on_room_ended(self, db: Session, room: LiveRoom) -> None:
        """Called while the end is being saved (the caller commits)."""
        rec = db.scalar(select(LiveRecording).where(LiveRecording.room_id == room.id))
        if rec is None:
            return
        if rec.status == "waiting":  # the live never really started
            db.delete(rec)
            return
        if rec.ended_at is None:
            rec.ended_at = utc_now()
        if rec.status == "recording" and rec.egress_id:
            # Closing the LiveKit room also stops it; this makes sure, without waiting.
            threading.Thread(target=egress.stop_recording, args=(rec.egress_id,), daemon=True).start()

    def handle_egress_event(self, db: Session, event: dict) -> str:
        info = event.get("egressInfo") or event.get("egress_info") or {}
        egress_id = str(info.get("egressId") or info.get("egress_id") or "")
        if not egress_id:
            return "ignored"
        rec = db.scalar(select(LiveRecording).where(LiveRecording.egress_id == egress_id).with_for_update())
        if rec is None or rec.status not in ("recording",):
            return "ignored"
        status = str(info.get("status") or "")
        if str(event.get("event") or "") != "egress_ended" and status not in _DONE | _BAD:
            return "ignored"
        if status in _DONE:
            results = info.get("fileResults") or info.get("file_results") or []
            first = results[0] if results else (info.get("file") or {})
            self._finish(rec, _nanos_to_seconds(first.get("duration")), int(first.get("size") or 0))
        else:
            self._fail(rec, str(info.get("error") or "Recording failed."))
        db.commit()
        return rec.status

    def _finish(self, rec: LiveRecording, duration: float = 0.0, size: int = 0) -> None:
        from app.services.transcoder_service import transcoder_service

        path = _path(rec.file_key)
        if path is None or not path.is_file() or path.stat().st_size == 0:
            self._fail(rec, "The recording file is missing.")
            return
        if not duration:
            duration = transcoder_service.probe_video(path).duration_seconds
        thumb = path.with_suffix(".jpg")
        if transcoder_service.extract_thumbnail(path, thumb):
            rec.thumb_key = str(Path(rec.file_key).with_suffix(".jpg"))
        rec.status = "ready"
        rec.duration_seconds = float(duration or 0.0)
        rec.size_bytes = size or path.stat().st_size
        rec.ended_at = rec.ended_at or utc_now()
        rec.expires_at = utc_now() + timedelta(days=get_settings().live_recording_keep_days)

    def _fail(self, rec: LiveRecording, error: str) -> None:
        _remove_files(rec)
        rec.status = "failed"
        rec.error = error[:500]
        rec.expires_at = utc_now() + _FAILED_KEEP

    def cleanup(self, db: Session) -> int:
        """Deletes expired recordings and settles ones Egress never reported back on."""
        now = utc_now()
        changed = 0
        for rec in db.scalars(select(LiveRecording).where(LiveRecording.expires_at <= now)).all():
            _remove_files(rec)
            db.delete(rec)
            changed += 1
        stuck = db.scalars(
            select(LiveRecording).where(
                LiveRecording.status == "recording", LiveRecording.ended_at <= now - _STUCK_AFTER
            )
        ).all()
        for rec in stuck:
            self._finish(rec)
            changed += 1
        if changed:
            db.commit()
        return changed

    # ---------------------------------------------------------------- the host's recordings

    def _serialize(self, rec: LiveRecording) -> LiveRecordingResponse:
        settings = get_settings()
        thumb = _signed_url(rec, "thumbnail", THUMB_LINK_SECONDS)[0] if rec.status == "ready" and rec.thumb_key else ""
        return LiveRecordingResponse(
            id=rec.id,
            roomId=rec.room_id,
            title=rec.title,
            status=rec.status,
            durationSeconds=rec.duration_seconds,
            sizeBytes=rec.size_bytes,
            thumbnailUrl=thumb,
            canPostAsReel=rec.status == "ready" and 0 < rec.duration_seconds <= settings.live_recording_max_reel_seconds,
            maxReelSeconds=settings.live_recording_max_reel_seconds,
            error=rec.error or "",
            startedAt=rec.started_at,
            endedAt=rec.ended_at,
            expiresAt=rec.expires_at,
            createdAt=rec.created_at,
        )

    def _own(self, db: Session, host: User, rec_id: str) -> LiveRecording:
        rec = db.get(LiveRecording, rec_id)
        if rec is None or rec.host_id != host.id:
            raise NotFoundError("Recording not found")
        return rec

    def list_mine(self, db: Session, host: User) -> LiveRecordingListResponse:
        rows = db.scalars(
            select(LiveRecording)
            .where(LiveRecording.host_id == host.id, LiveRecording.status != "waiting")
            .order_by(LiveRecording.created_at.desc())
        ).all()
        return LiveRecordingListResponse(
            recordings=[self._serialize(r) for r in rows],
            keepDays=get_settings().live_recording_keep_days,
            enabled=self.enabled(),
        )

    def for_room(self, db: Session, room_id: str) -> LiveRecording | None:
        return db.scalar(select(LiveRecording).where(LiveRecording.room_id == room_id))

    def get_mine(self, db: Session, host: User, rec_id: str) -> LiveRecordingResponse:
        return self._serialize(self._own(db, host, rec_id))

    def download_link(self, db: Session, host: User, rec_id: str) -> tuple[str, datetime]:
        rec = self._own(db, host, rec_id)
        if rec.status != "ready":
            raise BadRequestError("This recording isn't ready yet.")
        return _signed_url(rec, "file", LINK_SECONDS)

    def open_signed(self, db: Session, rec_id: str, kind: str, user_id: str, exp: int, sig: str) -> Path:
        if kind not in ("file", "thumbnail"):
            raise NotFoundError("Not found")
        if exp < time.time() or not hmac.compare_digest(sig.encode(), _sign(rec_id, kind, user_id, exp).encode()):
            raise ForbiddenError("This link has expired.")
        rec = db.get(LiveRecording, rec_id)
        if rec is None or rec.host_id != user_id or rec.status != "ready":
            raise NotFoundError("Recording not found")
        path = _path(rec.file_key if kind == "file" else rec.thumb_key)
        if path is None or not path.is_file():
            raise NotFoundError("Recording not found")
        return path

    def delete(self, db: Session, host: User, rec_id: str) -> None:
        rec = self._own(db, host, rec_id)
        if rec.status == "recording":
            raise BadRequestError("This live is still being saved. Try again in a minute.")
        _remove_files(rec)
        db.delete(rec)
        db.commit()

    def post_as_reel(self, db: Session, host: User, rec_id: str, caption: str, audience: str):
        """Turns the recording into a normal reel (same checks and processing as an upload)."""
        from fastapi import UploadFile

        from app.services.feed_service import feed_service

        rec = self._own(db, host, rec_id)
        if rec.status != "ready":
            raise BadRequestError("This recording isn't ready yet.")
        limit = get_settings().live_recording_max_reel_seconds
        if rec.duration_seconds > limit:
            raise BadRequestError(f"Only lives up to {limit // 60} minutes can be posted as a reel. You can still download it.")
        path = _path(rec.file_key)
        if path is None or not path.is_file():
            raise NotFoundError("Recording not found")
        with path.open("rb") as fh:
            reel = feed_service.upload_video(
                db,
                host,
                UploadFile(file=fh, filename="live.mp4"),
                None,
                caption=caption,
                category="Live",
                audience=audience,
                allow_comments=True,
                allow_downloads=True,
                allow_share=True,
                location=None,
                music_title=None,
                snap_lens_name=None,
            )
        rec = db.get(LiveRecording, rec_id)
        if rec is not None:
            _remove_files(rec)
            db.delete(rec)
            db.commit()
        return reel


live_recording_service = LiveRecordingService()

