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


settings_service = SettingsService()
