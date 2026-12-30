"""Home banners: GET /api/home/banners for the app; /api/admin/banners for admins."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError
from app.core.security import require_admin_user
from app.db.session import get_db
from app.models.user import User
from app.modules.banners.schemas import AdminBannerListResponse, AdminBannerResponse, HomeBannerListResponse
from app.modules.banners.service import banner_service

router = APIRouter(prefix="/api/home", tags=["Home"])
admin_router = APIRouter(prefix="/api/admin/banners", tags=["Admin"])


@router.get("/banners", response_model=HomeBannerListResponse)
def list_home_banners(db: Session = Depends(get_db)) -> HomeBannerListResponse:
    """Banners to show on Home now (switched on and inside their dates), in order."""
    return banner_service.list_active(db)


def _when(value: str | None, field: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError as exc:
        raise BadRequestError(f"{field} is not a valid date and time.") from exc


async def _image(upload: UploadFile | None) -> bytes | None:
    if upload is None or not upload.filename:
        return None
    return await upload.read()


def _fields(**form) -> dict:
    """Form fields that were sent. An empty start or end time clears it."""
    out = {k: v for k, v in form.items() if v is not None and k not in ("starts_at", "ends_at")}
    for key, label in (("starts_at", "Start time"), ("ends_at", "End time")):
        if form[key] is not None:
            out[key] = _when(form[key], label)
    return out


@admin_router.get("", response_model=AdminBannerListResponse)
def admin_list_banners(
    _: User = Depends(require_admin_user), db: Session = Depends(get_db)
) -> AdminBannerListResponse:
    return banner_service.list_all(db)


@admin_router.post("", response_model=AdminBannerResponse, status_code=status.HTTP_201_CREATED)
async def admin_create_banner(
    image: UploadFile = File(...),
    tag: str = Form(""),
    title: str = Form(""),
    highlight: str = Form(""),
    subtitle: str = Form(""),
    ctaText: str = Form(""),
    linkType: str = Form("none"),
    linkValue: str = Form(""),
    sortOrder: int = Form(0),
    isActive: bool = Form(True),
    startsAt: str | None = Form(None),
    endsAt: str | None = Form(None),
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminBannerResponse:
    fields = _fields(
        tag=tag, title=title, highlight=highlight, subtitle=subtitle, cta_text=ctaText, link_type=linkType,
        link_value=linkValue, sort_order=sortOrder, is_active=isActive, starts_at=startsAt, ends_at=endsAt,
    )
    return banner_service.create(db, admin, fields, await _image(image))


@admin_router.patch("/{banner_id}", response_model=AdminBannerResponse)
async def admin_update_banner(
    banner_id: str,
    image: UploadFile | None = File(None),
    tag: str | None = Form(None),
    title: str | None = Form(None),
    highlight: str | None = Form(None),
    subtitle: str | None = Form(None),
    ctaText: str | None = Form(None),
    linkType: str | None = Form(None),
    linkValue: str | None = Form(None),
    sortOrder: int | None = Form(None),
    isActive: bool | None = Form(None),
    startsAt: str | None = Form(None),
    endsAt: str | None = Form(None),
    admin: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
) -> AdminBannerResponse:
    """Change only the fields sent; a new image replaces the old one."""
    fields = _fields(
        tag=tag, title=title, highlight=highlight, subtitle=subtitle, cta_text=ctaText, link_type=linkType,
        link_value=linkValue, sort_order=sortOrder, is_active=isActive, starts_at=startsAt, ends_at=endsAt,
    )
    return banner_service.update(db, admin, banner_id, fields, await _image(image))


@admin_router.delete("/{banner_id}")
def admin_delete_banner(
    banner_id: str, admin: User = Depends(require_admin_user), db: Session = Depends(get_db)
) -> dict[str, str]:
    return banner_service.delete(db, admin, banner_id)
