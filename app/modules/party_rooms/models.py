"""Party (chat) rooms: an audio live room with nine speaker seats.

A party room is a normal LiveRoom plus a PartyRoom row, so LiveKit audio, comments,
gifts, viewer counts, cleanup and private-account rules all come from the live gateway.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utc_now
from app.db.session import Base
from app.models.user import MYSQL_TABLE_ARGS


class PartyRoom(Base):
    __tablename__ = "party_rooms"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("live_rooms.id", ondelete="CASCADE"), primary_key=True
    )
    topic: Mapped[str] = mapped_column(String(180), nullable=False)
    tag: Mapped[str] = mapped_column(String(40), default="Audio Party", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class PartySeat(Base):
    """Someone sitting on one of the nine seats (seat 0 is always the host)."""

    __tablename__ = "party_seats"
    __table_args__ = (
        UniqueConstraint("room_id", "seat_index", name="uq_party_seat_index"),
        UniqueConstraint("room_id", "user_id", name="uq_party_seat_user"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("live_rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seat_index: Mapped[int] = mapped_column(Integer, nullable=False)
    mic_on: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class PartySeatRequest(Base):
    """A listener asking the host for a seat."""

    __tablename__ = "party_seat_requests"
    __table_args__ = (
        Index("ix_party_seat_requests_room_status", "room_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("live_rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seat_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # pending | approved | rejected | cancelled
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
