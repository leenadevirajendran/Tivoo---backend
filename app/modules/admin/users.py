"""Admin panel: find users, see their details, verify or ban them.

Account states, as the panel shows them:
- active: can use the app.
- deactivated: the owner turned the account off; logging in turns it back on.
- banned: staff turned it off (is_active is false and no deactivated_at); logging in is refused.
- deleted: the owner deleted it; the row stays with a `deleted_...` username and no email.
"""
from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.core.security import is_admin_user
from app.models.user import User, UserSettings
from app.models.video import Video
from app.modules.admin.schemas import (
    AdminUserDetailResponse,
    AdminUserListResponse,
    AdminUserResponse,
)
from app.modules.admin.service import admin_service
from app.modules.live_gateway.models import LiveRoom
from app.modules.wallet_gifts.models import UserWallet

STATES = ("active", "deactivated", "banned", "deleted")


def account_state(user: User, settings_row: UserSettings | None) -> str:
    if user.email is None and user.password_hash is None and (user.username or "").startswith("deleted_"):
        return "deleted"
    if user.is_active:
        return "active"
    if settings_row is not None and settings_row.deactivated_at is not None:
        return "deactivated"
    return "banned"


def ban_account(db: Session, user: User) -> None:
    """Turns the account off for good: every token is refused, every session ends, lives end."""
    from app.modules.live_gateway.service import live_gateway_service
    from app.services.auth_service import auth_service
    from app.services.settings_service import settings_service

    user.is_active = False
    # Logging in brings back accounts their owner deactivated; a ban must not count as that.
    settings_service.get_or_create_row(db, user.id).deactivated_at = None
    auth_service._end_all_sessions(db, user)
    db.flush()
    live_ids = db.scalars(
        select(LiveRoom.id).where(LiveRoom.host_id == user.id, LiveRoom.status == "live")
    ).all()
    for room_id in live_ids:
        live_gateway_service.end_room(db, user, room_id)


class AdminUserService:
    def _get(self, db: Session, user_id: str) -> User:
        user = db.get(User, user_id)
        if user is None:
            raise NotFoundError("User not found")
        return user

    def _row(self, user: User, settings_row: UserSettings | None, wallet: UserWallet | None) -> AdminUserResponse:
        return AdminUserResponse(
            id=user.id,
            name=user.name or "",
            username=user.username or "",
            avatarUrl=user.avatar_url or "",
            isVerified=bool(user.is_verified),
            isAdmin=is_admin_user(user),
            state=account_state(user, settings_row),
            gifterLevel=int(wallet.vip_level) if wallet else 0,
            followersCount=int(user.followers_count or 0),
            createdAt=user.created_at,
        )

    def list(
        self, db: Session, q: str, status: str, page: int, page_size: int
    ) -> AdminUserListResponse:
        stmt = select(User)
        q = q.strip().lstrip("@")
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(
                or_(
                    User.id == q,
                    func.lower(User.username).like(like),
                    func.lower(User.name).like(like),
                    func.lower(User.email).like(like),
                )
            )
        if status == "verified":
            stmt = stmt.where(User.is_verified.is_(True))
        elif status == "inactive":
            stmt = stmt.where(User.is_active.is_(False))
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        users = db.scalars(
            stmt.order_by(User.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        ids = [u.id for u in users]
        settings_rows = {s.user_id: s for s in db.scalars(select(UserSettings).where(UserSettings.user_id.in_(ids)))}
        wallets = {w.user_id: w for w in db.scalars(select(UserWallet).where(UserWallet.user_id.in_(ids)))}
        return AdminUserListResponse(
            users=[self._row(u, settings_rows.get(u.id), wallets.get(u.id)) for u in users],
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=page * page_size < total,
        )

    def detail(self, db: Session, user_id: str) -> AdminUserDetailResponse:
        from app.modules.reports.models import Report

        user = self._get(db, user_id)
        wallet = db.get(UserWallet, user.id)
        base = self._row(user, db.get(UserSettings, user.id), wallet)
        reels = int(db.scalar(select(func.count()).select_from(Video).where(Video.author_id == user.id)) or 0)
        open_reports = int(
            db.scalar(
                select(func.count())
                .select_from(Report)
                .where(Report.target_user_id == user.id, Report.status == "open")
            )
            or 0
        )
        return AdminUserDetailResponse(
            **base.model_dump(),
            email=user.email or "",
            bio=user.bio or "",
            lastLoginAt=user.last_login_at,
            followingCount=int(user.following_count or 0),
            reelsCount=reels,
            coins=int(wallet.coins_balance) if wallet else 0,
            diamonds=int(wallet.diamonds_balance) if wallet else 0,
            totalCoinsSpent=int(wallet.total_coins_spent) if wallet else 0,
            openReports=open_reports,
        )

    def set_verified(
        self, db: Session, admin: User, user_id: str, verified: bool, note: str
    ) -> AdminUserDetailResponse:
        user = self._get(db, user_id)
        if account_state(user, db.get(UserSettings, user.id)) == "deleted":
            raise BadRequestError("This account was deleted.")
        if bool(user.is_verified) != verified:
            user.is_verified = verified
            admin_service.log(
                db, admin, "user.verify" if verified else "user.unverify", "user", user.id,
                {"username": user.username, "note": note},
            )
            db.commit()
        return self.detail(db, user_id)

    def set_banned(
        self, db: Session, admin: User, user_id: str, banned: bool, note: str
    ) -> AdminUserDetailResponse:
        user = self._get(db, user_id)
        state = account_state(user, db.get(UserSettings, user.id))
        if state == "deleted":
            raise BadRequestError("This account was deleted.")
        if banned:
            if user.id == admin.id:
                raise BadRequestError("You can't ban yourself.")
            if is_admin_user(user):
                raise BadRequestError("Admins can't be banned. Remove the Admin role first.")
            if state == "banned":
                return self.detail(db, user_id)
            ban_account(db, user)
            admin_service.log(db, admin, "user.ban", "user", user.id, {"username": user.username, "note": note})
        else:
            if state != "banned":
                raise BadRequestError("This account is not banned.")
            user.is_active = True
            admin_service.log(db, admin, "user.unban", "user", user.id, {"username": user.username, "note": note})
        db.commit()
        return self.detail(db, user_id)


admin_user_service = AdminUserService()
