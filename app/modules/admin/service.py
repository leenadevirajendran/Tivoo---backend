"""Admin panel: dashboard numbers and the log of admin changes."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import utc_now
from app.models.user import User
from app.models.video import Video
from app.modules.admin.models import AdminAction
from app.modules.admin.schemas import (
    AdminActionListResponse,
    AdminActionResponse,
    AdminDashboardResponse,
    AdminMeResponse,
)
from app.modules.live_gateway.models import LiveRoom


class AdminService:
    def me(self, admin: User) -> AdminMeResponse:
        return AdminMeResponse(
            id=admin.id, name=admin.name or "", username=admin.username or "", avatarUrl=admin.avatar_url or ""
        )

    def log(
        self,
        db: Session,
        admin: User,
        action: str,
        target_type: str = "",
        target_id: str = "",
        details: dict | None = None,
    ) -> None:
        """Adds a log row to the caller's transaction; it is saved with the change it describes."""
        db.add(
            AdminAction(
                admin_id=admin.id,
                admin_username=admin.username or "",
                action=action,
                target_type=target_type,
                target_id=str(target_id)[:64],
                details=details or {},
            )
        )

    def dashboard(self, db: Session) -> AdminDashboardResponse:
        def count(stmt) -> int:
            return int(db.scalar(stmt) or 0)

        week_ago = utc_now() - timedelta(days=7)
        from app.modules.reports.models import Report

        open_reports = count(select(func.count()).select_from(Report).where(Report.status == "open"))
        return AdminDashboardResponse(
            users=count(select(func.count()).select_from(User)),
            newUsers7d=count(select(func.count()).select_from(User).where(User.created_at >= week_ago)),
            reels=count(select(func.count()).select_from(Video)),
            liveNow=count(select(func.count()).select_from(LiveRoom).where(LiveRoom.status == "live")),
            openReports=open_reports,
        )

    def list_actions(self, db: Session, page: int, page_size: int) -> AdminActionListResponse:
        total = int(db.scalar(select(func.count()).select_from(AdminAction)) or 0)
        rows = db.scalars(
            select(AdminAction)
            .order_by(AdminAction.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return AdminActionListResponse(
            actions=[
                AdminActionResponse(
                    id=r.id,
                    adminUsername=r.admin_username,
                    action=r.action,
                    targetType=r.target_type,
                    targetId=r.target_id,
                    details=r.details or {},
                    createdAt=r.created_at,
                )
                for r in rows
            ],
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=page * page_size < total,
        )


admin_service = AdminService()
