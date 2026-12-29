"""Songs offered in the video editor, and which song each video uses.

Both are new tables, so `init_db` (create_all) adds them on start-up: no change to `videos`.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.security import utc_now
from app.db.session import Base
from app.models.user import MYSQL_TABLE_ARGS


class MusicTrack(Base):
    __tablename__ = "music_tracks"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    artist: Mapped[str] = mapped_column(String(120), nullable=False)
    mood: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    audio_url: Mapped[str] = mapped_column(String(700), nullable=False)

    # Licence details, shown in the app (CC BY needs the credit).
    source: Mapped[str] = mapped_column(String(40), default="incompetech", nullable=False)
    source_url: Mapped[str] = mapped_column(String(700), default="", nullable=False)
    license_url: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    credit: Mapped[str] = mapped_column(Text, default="", nullable=False)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uses_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class VideoMusic(Base):
    """The song mixed into a video, with the volumes the creator chose."""

    __tablename__ = "video_music"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    video_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True
    )
    track_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("music_tracks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    music_volume: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
    original_volume: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    start_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    track = relationship("MusicTrack")
