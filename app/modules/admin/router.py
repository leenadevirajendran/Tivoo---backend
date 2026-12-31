"""Admin panel: the /admin page and the admin-only API under /api/admin.

Every /api/admin endpoint checks admin rights itself (require_admin_user), so the page holds
no secrets: without an admin account it can do nothing.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.config import BACKEND_ROOT
from app.core.security import require_admin_user
from app.db.session import get_db
from app.models.user import User
from app.modules.admin.schemas import (
    AdminActionListResponse,
    AdminBanRequest,
    AdminDashboardResponse,
    AdminMeResponse,
    AdminUserDetailResponse,
    AdminUserListResponse,
    AdminVerifyRequest,
)
from app.modules.admin.service import admin_service
from app.modules.admin.users import admin_user_service

router = APIRouter(prefix="/api/admin", tags=["Admin"])
page_router = APIRouter(tags=["Admin"], include_in_schema=False)

_PAGE = BACKEND_ROOT / "templates" / "admin" / "index.html"
_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob: https: http:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "Cache-Control": "no-store",
}


@page_router.get("/admin", response_class=HTMLResponse)
def admin_page() -> HTMLResponse:
    return HTMLResponse(_PAGE.read_text(encoding="utf-8"), headers=_PAGE_HEADERS)


@router.get("/me", response_model=AdminMeResponse)
def admin_me(admin: User = Depends(require_admin_user)) -> AdminMeResponse:
    """Who is signed in to the panel (403 when the account is not an admin)."""
    return admin_service.me(admin)


@router.get("/dashboard", response_model=AdminDashboardResponse)
def admin_dashboard(
    _: User = Depends(require_admin_user), db: Session = Depends(get_db)
) -> AdminDashboardResponse:
    return admin_service.dashboard(db)


@router.get("/server")
def admin_server(_: User = Depends(require_admin_user)) -> dict[str, object]:
    """How the server is set up: database, FFmpeg, storage, email, live video, payments, push.

    Only on/off facts and names, never keys or passwords. Admin-only: the public
    /api/health says just whether the server is up.
    """
    from app.routers.web import server_status

    return server_status()


@router.get("/actions", response_model=AdminActionListResponse)
def admin_actions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    _: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminActionListResponse:
    """The log of admin changes, newest first."""
    return admin_service.list_actions(db, page, page_size)


@router.get("/users", response_model=AdminUserListResponse)
def admin_users(
    q: str = Query(default="", max_length=100),
    status: str = Query(default="all", pattern="^(all|verified|inactive)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    _: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserListResponse:
    """Search by username, name, email or exact id; newest accounts first."""
    return admin_user_service.list(db, q, status, page, page_size)


@router.get("/users/{user_id}", response_model=AdminUserDetailResponse)
def admin_user_detail(
    user_id: str, _: User = Depends(require_admin_user), db: Session = Depends(get_db)
) -> AdminUserDetailResponse:
    return admin_user_service.detail(db, user_id)


@router.post("/users/{user_id}/verify", response_model=AdminUserDetailResponse)
def admin_user_verify(
    user_id: str,
    payload: AdminVerifyRequest,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserDetailResponse:
    """Give or take away the verified tick."""
    return admin_user_service.set_verified(db, admin, user_id, payload.verified, payload.note.strip())


@router.post("/users/{user_id}/ban", response_model=AdminUserDetailResponse)
def admin_user_ban(
    user_id: str,
    payload: AdminBanRequest,
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminUserDetailResponse:
    """Ban (signs out everywhere, ends lives, refuses logins) or lift a ban."""
    return admin_user_service.set_banned(db, admin, user_id, payload.banned, payload.note.strip())
