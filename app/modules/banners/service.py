"""Home banners: admins create them in the panel; the app shows the active ones."""
from __future__ import annotations

from datetime import datetime, timezone
import io
import uuid

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.security import utc_now
from app.models.user import User
from app.models.video import Video
from app.modules.admin.service import admin_service
from app.modules.banners.models import HomeBanner
from app.modules.banners.schemas import (
    AdminBannerListResponse,
    AdminBannerResponse,
    HomeBannerListResponse,
    HomeBannerResponse,
)
from app.modules.live_gateway.models import LiveRoom
from app.services.storage_service import storage_service

MAX_SHOWN = 10
_LIMITS = {"tag": 24, "title": 40, "highlight": 40, "subtitle": 80, "cta_text": 20}
_NO_VALUE_LINKS = {"none", "live", "pk", "chat_room", "wallet"}


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(microsecond=0)


class BannerService:
    # ------------------------------------------------------------------ app
    def list_active(self, db: Session) -> HomeBannerListResponse:
        now = utc_now()
        rows = db.scalars(
            select(HomeBanner)
            .where(
                HomeBanner.is_active.is_(True),
                or_(HomeBanner.starts_at.is_(None), HomeBanner.starts_at <= now),
                or_(HomeBanner.ends_at.is_(None), HomeBanner.ends_at > now),
            )
            .order_by(HomeBanner.sort_order.asc(), HomeBanner.created_at.desc())
            .limit(MAX_SHOWN)
        ).all()
        fill = self._live_numbers(db) if rows else {}
        return HomeBannerListResponse(
            banners=[
                HomeBannerResponse(
                    id=b.id,
                    imageUrl=b.image_url,
                    tag=self._fill(b.tag, fill),
                    title=self._fill(b.title, fill),
                    highlight=self._fill(b.highlight, fill),
                    subtitle=self._fill(b.subtitle, fill),
                    ctaText=b.cta_text,
                    linkType=b.link_type,
                    linkValue=b.link_value,
                )
                for b in rows
            ]
        )

    @staticmethod
    def _live_numbers(db: Session) -> dict[str, str]:
        lives, viewers = db.execute(
            select(func.count(), func.coalesce(func.sum(LiveRoom.viewer_count), 0)).where(LiveRoom.status == "live")
        ).one()
        return {"{lives}": f"{int(lives):,}", "{viewers}": f"{int(viewers):,}"}

    @staticmethod
    def _fill(text: str, fill: dict[str, str]) -> str:
        for token, value in fill.items():
            text = text.replace(token, value)
        return text

    # ------------------------------------------------------------------ admins
    def list_all(self, db: Session) -> AdminBannerListResponse:
        rows = db.scalars(select(HomeBanner).order_by(HomeBanner.sort_order.asc(), HomeBanner.created_at.desc())).all()
        profile_ids = {b.link_value for b in rows if b.link_type == "profile" and b.link_value}
        names = (
            dict(db.execute(select(User.id, User.username).where(User.id.in_(profile_ids))).all()) if profile_ids else {}
        )
        return AdminBannerListResponse(banners=[self._admin_view(b, names) for b in rows])

    def _admin_view(self, b: HomeBanner, names: dict[str, str] | None = None) -> AdminBannerResponse:
        now = utc_now()
        if not b.is_active:
            state = "off"
        elif b.ends_at and b.ends_at <= now:
            state = "ended"
        elif b.starts_at and b.starts_at > now:
            state = "scheduled"
        else:
            state = "live"
        label = (names or {}).get(b.link_value, "") if b.link_type == "profile" else ""
        return AdminBannerResponse(
            id=b.id,
            imageUrl=b.image_url,
            tag=b.tag,
            title=b.title,
            highlight=b.highlight,
            subtitle=b.subtitle,
            ctaText=b.cta_text,
            linkType=b.link_type,
            linkValue=b.link_value,
            linkLabel=label,
            sortOrder=b.sort_order,
            isActive=b.is_active,
            startsAt=b.starts_at,
            endsAt=b.ends_at,
            state=state,
            updatedAt=b.updated_at,
        )

    def create(self, db: Session, admin: User, fields: dict, image: bytes | None) -> AdminBannerResponse:
        if not image:
            raise BadRequestError("Choose a banner image.")
        banner = HomeBanner(id=str(uuid.uuid4()), created_by=admin.id, image_url="", image_key="")
        self._apply(db, banner, fields)
        self._store_image(banner, image)
        db.add(banner)
        admin_service.log(db, admin, "banner.create", "banner", banner.id, {"title": banner.title or banner.tag})
        db.commit()
        return self._admin_view(banner, self._label_for(db, banner))

    def update(
        self, db: Session, admin: User, banner_id: str, fields: dict, image: bytes | None
    ) -> AdminBannerResponse:
        banner = db.get(HomeBanner, banner_id)
        if not banner:
            raise NotFoundError("Banner not found")
        self._apply(db, banner, fields)
        old_key = None
        if image:
            old_key = banner.image_key
            self._store_image(banner, image)
        banner.updated_at = utc_now()
        admin_service.log(
            db, admin, "banner.update", "banner", banner.id,
            {"title": banner.title or banner.tag, **({"image": "replaced"} if image else {})},
        )
        db.commit()
        if old_key:
            self._delete_image(old_key)
        return self._admin_view(banner, self._label_for(db, banner))

    def delete(self, db: Session, admin: User, banner_id: str) -> dict[str, str]:
        banner = db.get(HomeBanner, banner_id)
        if not banner:
            raise NotFoundError("Banner not found")
        key = banner.image_key
        admin_service.log(db, admin, "banner.delete", "banner", banner.id, {"title": banner.title or banner.tag})
        db.delete(banner)
        db.commit()
        self._delete_image(key)
        return {"message": "Banner deleted"}

    def _label_for(self, db: Session, banner: HomeBanner) -> dict[str, str]:
        if banner.link_type != "profile" or not banner.link_value:
            return {}
        user = db.get(User, banner.link_value)
        return {user.id: user.username} if user else {}

    def _apply(self, db: Session, banner: HomeBanner, fields: dict) -> None:
        """Checks and copies the form fields that were sent onto the banner."""
        for name, limit in _LIMITS.items():
            if name in fields and fields[name] is not None:
                value = str(fields[name]).strip()
                if len(value) > limit:
                    raise BadRequestError(f"{name.replace('_', ' ').capitalize()} is too long (max {limit} characters).")
                setattr(banner, name, value)
        if fields.get("sort_order") is not None:
            banner.sort_order = int(fields["sort_order"])
        if fields.get("is_active") is not None:
            banner.is_active = bool(fields["is_active"])
        if "starts_at" in fields:
            banner.starts_at = _naive_utc(fields["starts_at"])
        if "ends_at" in fields:
            banner.ends_at = _naive_utc(fields["ends_at"])
        if banner.starts_at and banner.ends_at and banner.ends_at <= banner.starts_at:
            raise BadRequestError("The end time must be after the start time.")
        if fields.get("link_type") is not None:
            banner.link_type, banner.link_value = self._check_link(
                db, fields["link_type"], str(fields.get("link_value") or "").strip()
            )

    @staticmethod
    def _check_link(db: Session, link_type: str, value: str) -> tuple[str, str]:
        if link_type in _NO_VALUE_LINKS:
            return link_type, ""
        if link_type == "url":
            if not value.lower().startswith("https://") or len(value) > 500 or " " in value:
                raise BadRequestError("Links must be a full https:// address.")
            return link_type, value
        if link_type == "profile":
            handle = value.lstrip("@").strip()
            user = db.get(User, handle) if handle else None
            if user is None and handle:
                user = db.scalar(select(User).where(User.username == handle.lower()))
            if user is None:
                raise BadRequestError("No user with that username.")
            return link_type, user.id
        if link_type == "reel":
            reel_id = value.rstrip("/").rsplit("/", 1)[-1]  # a share link or the reel id
            if not reel_id or not db.get(Video, reel_id):
                raise BadRequestError("No reel with that id or link.")
            return link_type, reel_id
        raise BadRequestError("Unknown link type.")

    @staticmethod
    def _store_image(banner: HomeBanner, raw: bytes) -> None:
        settings = get_settings()
        if len(raw) > settings.max_image_upload_bytes:
            raise BadRequestError(f"Image exceeds max size of {settings.max_image_upload_mb} MB")
        try:
            with Image.open(io.BytesIO(raw)) as img:
                rgb = img.convert("RGB")
                rgb.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=86, optimize=True)
        except (UnidentifiedImageError, OSError) as exc:
            raise BadRequestError("That file is not an image we can use (try JPG or PNG).") from exc
        key = f"banners/{banner.id}_{uuid.uuid4().hex[:10]}.jpg"
        banner.image_url = storage_service.save_bytes(buf.getvalue(), key, content_type="image/jpeg")
        banner.image_key = key

    @staticmethod
    def _delete_image(key: str) -> None:
        try:
            storage_service.delete_key(key)
        except Exception:
            pass


banner_service = BannerService()
