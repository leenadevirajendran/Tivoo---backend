"""One saved recording of a live (LiveKit Egress), private to its host."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utc_now
from app.db.session import Base
from app.models.user import MYSQL_TABLE_ARGS


class LiveRecording(Base):
    __tablename__ = "live_recordings"
    __table_args__ = (
        Index("ix_live_recordings_host_created", "host_id", "created_at"),
        Index("ix_live_recordings_status_expires", "status", "expires_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("live_rooms.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    host_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(150), default="", nullable=False)
    egress_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    # waiting (live not started) | recording | ready | failed
    status: Mapped[str] = mapped_column(String(16), default="waiting", nullable=False)
    # Paths relative to RECORDINGS_DIR.
    file_key: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    thumb_key: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # Deleted (file and row) after this time; set when the recording is ready.
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
