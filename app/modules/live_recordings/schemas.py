from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class LiveRecordingResponse(BaseModel):
    id: str
    roomId: str
    title: str = ""
    # waiting | recording | ready | failed
    status: str
    durationSeconds: float = 0.0
    sizeBytes: int = 0
    # Signed, works for about an hour; empty until the recording is ready.
    thumbnailUrl: str = ""
    # Ready and short enough to post as a reel (the limit is maxReelSeconds).
    canPostAsReel: bool = False
    maxReelSeconds: int = 900
    error: str = ""
    startedAt: datetime | None = None
    endedAt: datetime | None = None
    expiresAt: datetime | None = None
    createdAt: datetime


class LiveRecordingListResponse(BaseModel):
    recordings: list[LiveRecordingResponse]
    keepDays: int
    # False until LiveKit Egress runs on the server (the app hides "Save this live").
    enabled: bool = False


class RecordingLinkResponse(BaseModel):
    url: str
    expiresAt: datetime


class PostRecordingRequest(BaseModel):
    caption: str = Field(default="", max_length=2200)
    audience: Literal["Public", "Followers Only", "Only Me"] = "Public"
