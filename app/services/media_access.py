"""Who may open a reel's files under /media/videos/<reel id>/.

- Public reels of active, public accounts: anyone (fast, nothing to check per viewer).
- Private reels ("Only Me", "Followers only", or any reel of a private account): only people
  allowed to watch the reel, proven by the app's login token sent with each file request.
  The same rules as the API (feed_service._ensure_can_view).
- The original upload (raw.*) is only served while the reel is still being processed (it is
  the reel's video until then). After that it is never served: the editor cut parts out of it.

Answers are remembered for a short time, because a reel streams as many small files.
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time

from app.core.security import get_user_from_access_token
from app.db.session import SessionLocal
from app.models.user import User
from app.models.video import Video

CACHE_SECONDS = 60.0
_MAX_ENTRIES = 5000


@dataclass(frozen=True)
class _ReelInfo:
    open_to_all: bool
    raw_is_playback: bool


_reels: dict[str, tuple[float, _ReelInfo | None]] = {}
_viewers: dict[tuple[str, str], tuple[float, bool]] = {}
_users: dict[str, tuple[float, str | None]] = {}
_lock = threading.Lock()


def _new_session():
    return SessionLocal()


def _cached(store: dict, key):
    with _lock:
        hit = store.get(key)
        if hit and hit[0] > time.monotonic():
            return True, hit[1]
    return False, None


def _remember(store: dict, key, value) -> None:
    with _lock:
        if len(store) >= _MAX_ENTRIES:
            store.clear()
        store[key] = (time.monotonic() + CACHE_SECONDS, value)


def forget(video_id: str) -> None:
    """Drop what is remembered about a reel (call after changing who can see it)."""
    with _lock:
        _reels.pop(video_id, None)
        for key in [k for k in _viewers if k[0] == video_id]:
            _viewers.pop(key, None)


def clear() -> None:
    with _lock:
        _reels.clear()
        _viewers.clear()
        _users.clear()


def _reel_info(db, video_id: str) -> _ReelInfo | None:
    found, info = _cached(_reels, video_id)
    if found:
        return info
    video = db.get(Video, video_id)
    if video is None:
        info = None
    else:
        author = db.get(User, video.author_id)
        open_to_all = bool(
            video.audience == "Public" and author is not None and author.is_active and not author.is_private
        )
        info = _ReelInfo(
            open_to_all=open_to_all,
            raw_is_playback=bool(video.raw_storage_key) and video.video_storage_key == video.raw_storage_key,
        )
    _remember(_reels, video_id, info)
    return info


def _viewer_id(db, token: str | None) -> str | None:
    if not token:
        return None
    found, user_id = _cached(_users, token)
    if found:
        return user_id
    try:
        user_id = get_user_from_access_token(token, db).id
    except Exception:
        user_id = None
    _remember(_users, token, user_id)
    return user_id


def _viewer_may_watch(db, video_id: str, user_id: str) -> bool:
    found, allowed = _cached(_viewers, (video_id, user_id))
    if found:
        return bool(allowed)
    from app.services.feed_service import feed_service

    video = db.get(Video, video_id)
    viewer = db.get(User, user_id)
    allowed = False
    if video is not None and viewer is not None:
        try:
            feed_service._ensure_can_view(db, video, viewer)
            allowed = True
        except Exception:
            allowed = False
    _remember(_viewers, (video_id, user_id), allowed)
    return allowed


def may_open(rel_path: str, token: str | None) -> bool:
    """True when the file at `rel_path` (inside the media folder) may be sent.

    Only paths under videos/<reel id>/ are checked; other media is not this module's business.
    """
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if len(parts) < 3 or parts[0] != "videos":
        return True
    video_id, filename = parts[1], parts[-1]
    db = _new_session()
    try:
        info = _reel_info(db, video_id)
        if info is None:
            return False
        if filename.startswith("raw") and not info.raw_is_playback:
            return False
        if info.open_to_all:
            return True
        user_id = _viewer_id(db, token)
        return bool(user_id) and _viewer_may_watch(db, video_id, user_id)
    finally:
        db.close()
