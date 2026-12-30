"""Real "Active now", like Instagram.

The app's live connections (/ws/dm) check in every 20 seconds and say whether Tivoo is on
screen (`active`). Only on-screen check-ins (saved at most once a minute) move
`user_presence.last_active_at` forward, plus one "away" note when the app leaves the screen.
Connections may stay open in the background (PK, live) without counting. So:

- Active now: last active within 2 minutes.
- Active 12m ago / 3h ago: within 24 hours (the app shows the words from `lastActiveAt`).
- Nothing: longer ago.

Nobody sees the status of someone who turned off "Show activity status", and, like Instagram,
someone who turned theirs off doesn't see anyone else's. Blocked people never see it.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import utc_now
from app.models.user import UserPresence
from app.services.settings_service import settings_service

ACTIVE_NOW = timedelta(minutes=2)
SHOWN_FOR = timedelta(hours=24)
SAVE_EVERY = timedelta(seconds=60)


class PresenceService:
    def __init__(self) -> None:
        # Last time we saved each user, so a check-in every 20 s writes only once a minute.
        self._saved: dict[str, datetime] = {}

    def touch(self, db: Session, user_id: str, force: bool = False) -> None:
        """The app is open for `user_id` right now."""
        now = utc_now()
        last = self._saved.get(user_id)
        if not force and last is not None and now - last < SAVE_EVERY:
            return
        row = db.get(UserPresence, user_id)
        if row is None:
            try:
                with db.begin_nested():
                    db.add(UserPresence(user_id=user_id, last_active_at=now))
            except IntegrityError:
                row = db.get(UserPresence, user_id)
        if row is not None:
            row.last_active_at = now
        db.commit()
        self._saved[user_id] = now

    def last_active_map(self, db: Session, user_ids: list[str]) -> dict[str, datetime]:
        if not user_ids:
            return {}
        rows = db.execute(
            select(UserPresence.user_id, UserPresence.last_active_at).where(UserPresence.user_id.in_(user_ids))
        ).all()
        return {uid: at for uid, at in rows}

    def can_see(self, db: Session, viewer_id: str | None, subject_id: str) -> bool:
        """Whether `viewer_id` may see `subject_id`'s activity status at all."""
        if viewer_id and viewer_id == subject_id:
            return True
        if not viewer_id:
            return False
        if not settings_service.get_preferences(db, subject_id).showActivityStatus:
            return False
        if not settings_service.get_preferences(db, viewer_id).showActivityStatus:
            return False  # hid your own, so you see nobody's
        return not settings_service.is_blocked(db, viewer_id, subject_id)

    @staticmethod
    def shown(last_active: datetime | None) -> datetime | None:
        """The time to show, or None when it is too long ago to mention."""
        if last_active is None or utc_now() - last_active > SHOWN_FOR:
            return None
        return last_active

    @staticmethod
    def is_active_now(last_active: datetime | None) -> bool:
        return last_active is not None and utc_now() - last_active <= ACTIVE_NOW

    def status_for(self, db: Session, viewer_id: str | None, subject_id: str) -> datetime | None:
        """Last active time `viewer_id` may see for `subject_id` (None = show nothing)."""
        if not self.can_see(db, viewer_id, subject_id):
            return None
        return self.shown(self.last_active_map(db, [subject_id]).get(subject_id))


presence_service = PresenceService()
