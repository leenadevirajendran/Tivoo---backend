"""Short-lived, signed download links for reels.

The app asks for a link (signed in), the server checks the rules (the viewer may watch the
reel, the reel allows downloads, and its author lets other people download, unless the
viewer is the author), and returns a URL that works for 5 minutes and only for that viewer.
When the link is opened the rules are checked again, so turning downloads off takes effect
at once.

The playable video file itself stays public (the player streams it), so this protects the
download button, not the file.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.user import User
from app.models.video import Video
from app.services.settings_service import settings_service

LINK_SECONDS = 300


def _key() -> bytes:
    # A key of its own, derived from the server secret, so these signatures can't be reused elsewhere.
    return hashlib.sha256(b"tivoo-reel-download:" + get_settings().jwt_secret_key.encode()).digest()


def _sign(video_id: str, user_id: str, exp: int) -> str:
    mac = hmac.new(_key(), f"{video_id}:{user_id}:{exp}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


class ReelDownloadService:
    def _check(self, db: Session, video: Video | None, viewer: User | None) -> Video:
        from app.services.feed_service import feed_service

        if video is None or viewer is None or not viewer.is_active:
            raise NotFoundError("Video not found")
        feed_service._ensure_can_view(db, video, viewer)
        if video.author_id != viewer.id and not (
            video.allow_downloads and settings_service.downloads_allowed_for(db, {video.author_id})
        ):
            raise ForbiddenError("The creator doesn't allow downloads of this reel.")
        if not video.video_url or video.video_url.endswith(".m3u8"):
            raise NotFoundError("This reel is still processing. Try again in a minute.")
        return video

    def create_link(self, db: Session, viewer: User, video_id: str) -> tuple[str, datetime]:
        video = self._check(db, db.get(Video, video_id), viewer)
        exp = int(time.time()) + LINK_SECONDS
        url = f"/api/videos/{video.id}/download?u={viewer.id}&exp={exp}&sig={_sign(video.id, viewer.id, exp)}"
        return url, datetime.fromtimestamp(exp, tz=timezone.utc)

    def open_link(self, db: Session, video_id: str, user_id: str, exp: int, sig: str) -> tuple[Path | None, str]:
        """Returns (local file, "") or (None, url to redirect to). Raises when the link is bad."""
        if exp < time.time() or not hmac.compare_digest(sig.encode(), _sign(video_id, user_id, exp).encode()):
            raise ForbiddenError("This download link has expired. Tap Download again.")
        video = self._check(db, db.get(Video, video_id), db.get(User, user_id))
        if video.storage_backend == "local" and video.video_storage_key:
            from app.services.storage_service import storage_service

            root = get_settings().local_storage_path.resolve()
            path = storage_service.resolve_local_path(video.video_storage_key)
            if path.is_file() and path.is_relative_to(root):
                return path, ""
        return None, video.video_url


reel_download_service = ReelDownloadService()
