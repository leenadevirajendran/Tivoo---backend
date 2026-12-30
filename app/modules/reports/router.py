"""Reports: POST /api/reports for everyone; review under /api/admin/reports for admins."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.security import get_current_user, require_admin_user
from app.db.session import get_db
from app.models.user import User
from app.modules.reports.schemas import (
    AdminReportListResponse,
    AdminResolveRequest,
    AdminResolveResponse,
    ReportCreateRequest,
    ReportCreateResponse,
    TargetType,
)
from app.modules.reports.service import report_service

router = APIRouter(prefix="/api/reports", tags=["Reports"])
admin_router = APIRouter(prefix="/api/admin/reports", tags=["Admin"])


@router.post("", response_model=ReportCreateResponse, status_code=status.HTTP_201_CREATED)
def create_report(
    payload: ReportCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReportCreateResponse:
    """Report a user, reel, comment, live, live comment or message, or send a problem report."""
    return report_service.create(db, current_user, payload)


@admin_router.get("", response_model=AdminReportListResponse)
def list_reports(
    status_filter: Literal["open", "resolved", "dismissed", "all"] = Query(default="open", alias="status"),
    target_type: TargetType | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    _: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminReportListResponse:
    return report_service.list_for_admin(db, status_filter, target_type, page, page_size)


@admin_router.post("/{report_id}/resolve", response_model=AdminResolveResponse)
def resolve_report(
    report_id: str,
    payload: AdminResolveRequest,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminResolveResponse:
    """Dismiss, remove the content, end the live, or ban the account; closes all open reports on it."""
    return report_service.resolve(db, admin, report_id, payload)
