"""Home screen banners, managed in the admin panel."""
from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utc_now
from app.db.session import Base
from app.models.user import MYSQL_TABLE_ARGS


class HomeBanner(Base):
    __tablename__ = "home_banners"
    __table_args__ = (Index("ix_home_banners_active_sort", "is_active", "sort_order"), MYSQL_TABLE_ARGS)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    image_url: Mapped[str] = mapped_column(String(512), nullable=False)
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)
    tag: Mapped[str] = mapped_column(String(24), default="", nullable=False)  # small chip, e.g. "PK BATTLE"
    title: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    highlight: Mapped[str] = mapped_column(String(40), default="", nullable=False)  # gold script line
    subtitle: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    cta_text: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    # Where a tap goes: none | live | pk | chat_room | wallet | profile | reel | url
    link_type: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    link_value: Mapped[str] = mapped_column(String(500), default="", nullable=False)  # user id, reel id or https URL
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # UTC
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # UTC
    created_by: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
