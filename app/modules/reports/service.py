"""Reports: anyone can report a user or content; admins review them in the admin panel.

The reporter always comes from the login token. The reported person is worked out by the
server from the item itself, never taken from the request.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError, RateLimitError
from app.core.security import is_admin_user, utc_now
from app.models.user import User
from app.models.video import Video, VideoComment
from app.modules.admin.service import admin_service
from app.modules.chat_realtime.models import DmMessage, LiveChatMessage
from app.modules.live_gateway.models import LiveRoom
from app.modules.reports.models import Report
from app.modules.reports.schemas import (
    CONTENT_REASONS,
    PROBLEM_REASONS,
    AdminReportListResponse,
    AdminReportResponse,
    AdminResolveRequest,
    AdminResolveResponse,
    ReportCreateRequest,
    ReportCreateResponse,
    ReportUser,
)

MAX_REPORTS_PER_DAY = 30


class ReportService:
    # ------------------------------------------------------------------ users
    def create(self, db: Session, reporter: User, payload: ReportCreateRequest) -> ReportCreateResponse:
        kind = payload.targetType
        details = payload.details.strip()
        if kind == "problem":
            if payload.reason not in PROBLEM_REASONS:
                raise BadRequestError("Pick what the problem is about.")
            if len(details) < 10:
                raise BadRequestError("Please describe the problem in a few words (at least 10 characters).")
            target_id, target_user_id, snapshot = "", None, {}
        else:
            if payload.reason not in CONTENT_REASONS:
                raise BadRequestError("Pick a reason for this report.")
            target_id = payload.targetId.strip()
            if not target_id:
                raise BadRequestError("Missing the item to report.")
            target_user_id, snapshot = self._resolve_target(db, reporter, kind, target_id)
            existing = db.scalar(
                select(Report).where(
                    Report.reporter_id == reporter.id,
                    Report.target_type == kind,
                    Report.target_id == target_id,
                    Report.status == "open",
                )
            )
            if existing:  # reporting the same thing twice is not a new report
                return ReportCreateResponse(id=existing.id, status=existing.status)

        since = utc_now() - timedelta(days=1)
        sent_today = int(
            db.scalar(
                select(func.count())
                .select_from(Report)
                .where(Report.reporter_id == reporter.id, Report.created_at >= since)
            )
            or 0
        )
        if sent_today >= MAX_REPORTS_PER_DAY:
            raise RateLimitError("You've sent a lot of reports today. Please try again tomorrow.")

        report = Report(
            reporter_id=reporter.id,
            target_type=kind,
            target_id=target_id,
            target_user_id=target_user_id,
            reason=payload.reason,
            details=details,
            snapshot=snapshot,
        )
        db.add(report)
        db.commit()
        return ReportCreateResponse(id=report.id, status=report.status)

    def _resolve_target(self, db: Session, reporter: User, kind: str, target_id: str) -> tuple[str, dict]:
        """Who the report is about, and what the item said, read from the item itself."""
        def user_name(user_id: str) -> str:
            user = db.get(User, user_id)
            return user.username if user else ""

        if kind == "user":
            user = db.get(User, target_id)
            if not user:
                raise NotFoundError("User not found")
            owner, snapshot = user.id, {"username": user.username, "name": user.name, "bio": (user.bio or "")[:300]}
        elif kind == "reel":
            video = db.get(Video, target_id)
            if not video:
                raise NotFoundError("Reel not found")
            owner = video.author_id
            snapshot = {
                "caption": (video.caption or "")[:500],
                "videoUrl": video.hls_url or video.video_url or "",
                "thumbnailUrl": video.thumbnail_url or "",
                "username": user_name(owner),
            }
        elif kind == "comment":
            comment = db.get(VideoComment, target_id)
            if not comment:
                raise NotFoundError("Comment not found")
            owner = comment.user_id
            snapshot = {"text": comment.text[:1000], "videoId": comment.video_id, "username": user_name(owner)}
        elif kind == "live":
            room = db.get(LiveRoom, target_id)
            if not room:
                raise NotFoundError("Live not found")
            owner = room.host_id
            snapshot = {"title": room.title, "status": room.status, "username": user_name(owner)}
        elif kind == "live_comment":
            msg = db.get(LiveChatMessage, target_id)
            if not msg:
                raise NotFoundError("Comment not found")
            owner = msg.sender_id
            snapshot = {"text": msg.content, "roomId": msg.room_id, "username": user_name(owner)}
        else:  # message
            msg = db.get(DmMessage, target_id)
            # Only the two people in the chat know the message exists.
            if not msg or reporter.id not in (msg.sender_id, msg.recipient_id):
                raise NotFoundError("Message not found")
            owner = msg.sender_id
            snapshot = {
                "text": (msg.content or "")[:1000],
                "messageType": msg.message_type,
                "mediaUrl": msg.media_url or "",
                "username": user_name(owner),
            }
        if owner == reporter.id:
            raise BadRequestError("You can't report yourself or your own content.")
        return owner, snapshot

    # ------------------------------------------------------------------ admins
    def list_for_admin(
        self, db: Session, status: str, target_type: str | None, page: int, page_size: int
    ) -> AdminReportListResponse:
        conditions = []
        if status != "all":
            conditions.append(Report.status == status)
        if target_type:
            conditions.append(Report.target_type == target_type)
        total = int(db.scalar(select(func.count()).select_from(Report).where(*conditions)) or 0)
        rows = db.scalars(
            select(Report)
            .where(*conditions)
            .order_by(Report.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

        user_ids = {uid for r in rows for uid in (r.reporter_id, r.target_user_id) if uid}
        users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
        open_counts: dict[tuple[str, str], int] = {}
        keys = {(r.target_type, r.target_id) for r in rows if r.target_type != "problem"}
        if keys:
            counted = db.execute(
                select(Report.target_type, Report.target_id, func.count())
                .where(Report.status == "open", Report.target_id.in_({k[1] for k in keys}))
                .group_by(Report.target_type, Report.target_id)
            ).all()
            open_counts = {(t, i): int(n) for t, i, n in counted}

        def person(user_id: str | None) -> ReportUser | None:
            user = users.get(user_id) if user_id else None
            if not user:
                return None
            return ReportUser(
                id=user.id, name=user.name, username=user.username,
                avatarUrl=user.avatar_url or "", isActive=user.is_active,
            )

        return AdminReportListResponse(
            reports=[
                AdminReportResponse(
                    id=r.id,
                    targetType=r.target_type,
                    targetId=r.target_id,
                    reason=r.reason,
                    details=r.details,
                    snapshot=r.snapshot or {},
                    status=r.status,
                    actionTaken=r.action_taken,
                    adminNote=r.admin_note,
                    reporter=person(r.reporter_id),
                    targetUser=person(r.target_user_id),
                    openReportsOnTarget=max(1, open_counts.get((r.target_type, r.target_id), 0)),
                    createdAt=r.created_at,
                    reviewedAt=r.reviewed_at,
                )
                for r in rows
            ],
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=page * page_size < total,
        )

    def resolve(
        self, db: Session, admin: User, report_id: str, payload: AdminResolveRequest
    ) -> AdminResolveResponse:
        report = db.get(Report, report_id)
        if not report:
            raise NotFoundError("Report not found")
        if report.status != "open":
            raise BadRequestError("This report was already reviewed.")
        kind, target_id, action = report.target_type, report.target_id, payload.action
        target_user = db.get(User, report.target_user_id) if report.target_user_id else None

        outcome = action
        if action == "remove_content":
            outcome = self._remove_content(db, kind, target_id)
        elif action == "end_live":
            if kind != "live":
                raise BadRequestError("End live is only for reports about a live.")
            outcome = self._end_live(db, target_id)
        elif action == "ban_user":
            if not target_user:
                raise BadRequestError("This report is not about a person.")
            if target_user.id == admin.id or is_admin_user(target_user):
                raise BadRequestError("Admins can't be banned here.")
            self._ban(db, target_user)

        # Close every open report about the same item with the same decision.
        if kind == "problem":
            to_close = [report]
        else:
            to_close = list(
                db.scalars(
                    select(Report).where(
                        Report.target_type == kind, Report.target_id == target_id, Report.status == "open"
                    )
                ).all()
            )
        now = utc_now()
        status = "dismissed" if action == "dismiss" else "resolved"
        for r in to_close:
            r.status = status
            r.action_taken = outcome
            r.admin_note = payload.note.strip()
            r.reviewed_by = admin.id
            r.reviewed_at = now
        admin_service.log(
            db, admin, f"report.{action}", kind, target_id or report.id,
            {"reason": report.reason, "reports": len(to_close), **({"note": payload.note.strip()} if payload.note.strip() else {})},
        )
        db.commit()
        return AdminResolveResponse(status=status, actionTaken=outcome, closedReports=len(to_close))

    def _remove_content(self, db: Session, kind: str, target_id: str) -> str:
        """Deletes the reported item as its owner would. Already gone counts as removed."""
        from app.modules.chat_realtime.service import chat_realtime_service
        from app.services.feed_service import feed_service

        if kind == "reel":
            video = db.get(Video, target_id)
            if video:
                feed_service.delete_video(db, db.get(User, video.author_id), target_id)
        elif kind == "comment":
            comment = db.get(VideoComment, target_id)
            if comment:
                feed_service.delete_comment(db, db.get(User, comment.user_id), target_id)
        elif kind == "live_comment":
            msg = db.get(LiveChatMessage, target_id)
            if msg:
                db.delete(msg)
                db.flush()
        elif kind == "message":
            msg = db.get(DmMessage, target_id)
            if msg:
                chat_realtime_service.delete_message(db, db.get(User, msg.sender_id), target_id, "everyone")
        elif kind == "live":
            return self._end_live(db, target_id)
        else:
            raise BadRequestError("There is no content to remove for this report. Use Ban user or Dismiss.")
        return "remove_content"

    def _end_live(self, db: Session, room_id: str) -> str:
        from app.modules.live_gateway.service import live_gateway_service

        room = db.get(LiveRoom, room_id)
        if room and room.status != "ended":
            live_gateway_service.end_room(db, db.get(User, room.host_id), room_id)
        return "end_live"

    def _ban(self, db: Session, user: User) -> None:
        """Blocks the account (every request with its token is refused) and ends its lives."""
        from app.modules.live_gateway.service import live_gateway_service

        from app.services.settings_service import settings_service

        user.is_active = False
        # Logging in brings back accounts their owner deactivated; a ban must not count as that.
        settings_service.get_or_create_row(db, user.id).deactivated_at = None
        db.flush()
        live_ids = db.scalars(
            select(LiveRoom.id).where(LiveRoom.host_id == user.id, LiveRoom.status == "live")
        ).all()
        for room_id in live_ids:
            live_gateway_service.end_room(db, user, room_id)


report_service = ReportService()
