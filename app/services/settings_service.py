from __future__ import annotations

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models.user import Follow, User, UserSettings
from app.schemas.settings import UpdatePreferencesRequest, UserPreferences


class SettingsService:
    """Account preferences and block rules shared by every module that must respect them."""

    def get_preferences(self, db: Session, user_id: str) -> UserPreferences:
        row = db.get(UserSettings, user_id)
        return UserPreferences.model_validate(row.preferences or {}) if row else UserPreferences()

    def get_or_create_row(self, db: Session, user_id: str) -> UserSettings:
        row = db.get(UserSettings, user_id)
        if row is None:
            row = UserSettings(user_id=user_id, preferences={})
            db.add(row)
            db.flush()
        return row

    def update_preferences(
        self, db: Session, user: User, payload: UpdatePreferencesRequest
    ) -> UserPreferences:
        row = self.get_or_create_row(db, user.id)
        row.preferences = {**(row.preferences or {}), **payload.model_dump(exclude_none=True)}
        db.commit()
        return UserPreferences.model_validate(row.preferences)

    def downloads_allowed_for(self, db: Session, user_ids: set[str]) -> set[str]:
        """The users in `user_ids` who let other people download their reels."""
        if not user_ids:
            return set()
        rows = db.scalars(select(UserSettings).where(UserSettings.user_id.in_(user_ids))).all()
        return {
            row.user_id
            for row in rows
            if UserPreferences.model_validate(row.preferences or {}).allowReelDownloads
        }

    def blocked_ids(self, db: Session, user_id: str | None) -> set[str]:
        """Everyone `user_id` has blocked, plus everyone who has blocked them."""
        if not user_id:
            return set()
        rows = db.execute(
            select(Follow.follower_id, Follow.following_id).where(
                and_(
                    Follow.status == "blocked",
                    or_(Follow.follower_id == user_id, Follow.following_id == user_id),
                )
            )
        ).all()
        return {other for row in rows for other in row if other != user_id}

    def is_blocked(self, db: Session, user_a_id: str | None, user_b_id: str) -> bool:
        """True when either user has blocked the other."""
        if not user_a_id or user_a_id == user_b_id:
            return False
        return (
            db.scalar(
                select(Follow.id)
                .where(
                    and_(
                        Follow.status == "blocked",
                        or_(
                            and_(Follow.follower_id == user_a_id, Follow.following_id == user_b_id),
                            and_(Follow.follower_id == user_b_id, Follow.following_id == user_a_id),
                        ),
                    )
                )
                .limit(1)
            )
            is not None
        )


    def can_watch_live(self, db: Session, viewer_id: str | None, host_id: str) -> bool:
        """Anyone can watch a public account's live; a private account's live is only for
        the host and approved followers (a pending request is not enough)."""
        if viewer_id == host_id:
            return True
        host = db.get(User, host_id)
        if host is None or not host.is_private:
            return True
        if not viewer_id:
            return False
        return (
            db.scalar(
                select(Follow.id)
                .where(
                    and_(
                        Follow.follower_id == viewer_id,
                        Follow.following_id == host_id,
                        Follow.status == "following",
                    )
                )
                .limit(1)
            )
            is not None
        )

    def hidden_private_host_ids(self, db: Session, viewer_id: str | None) -> set[str]:
        """Private accounts whose lives this viewer may not see (not an approved follower)."""
        private_ids = set(db.scalars(select(User.id).where(User.is_private.is_(True))).all())
        if not private_ids:
            return set()
        if viewer_id:
            private_ids.discard(viewer_id)
            followed = set(
                db.scalars(
                    select(Follow.following_id).where(
                        and_(
                            Follow.follower_id == viewer_id,
                            Follow.status == "following",
                            Follow.following_id.in_(private_ids),
                        )
                    )
                ).all()
            )
            private_ids -= followed
        return private_ids


settings_service = SettingsService()
