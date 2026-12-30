from __future__ import annotations
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.modules.chat_realtime.schemas import LiveChatMessageResponse

# Filters the app knows how to draw. The host picks one; viewers apply the same one.
# Keep in step with LiveFilter in lib/features/broadcast/domain/models/live_filter.dart.
LIVE_FILTER_IDS: tuple[str, ...] = (
    "none",
    "warm",
    "cool",
    "vintage",
    "mono",
    "glow",
    "soft",
    "frame_gold",
    "frame_neon",
)
LiveFilterId = Literal[
    "none", "warm", "cool", "vintage", "mono", "glow", "soft", "frame_gold", "frame_neon"
]


class CreateLiveRoomRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=180)
    category: str = Field(default="Entertainment", max_length=60)
    coverUrl: str = Field(default="", max_length=512)
    provider: Literal["livekit", "agora", "rtmp"] | None = None
    allowChat: bool = True
    allowGifts: bool = True
    allowPk: bool = True
    # Record the host's camera and mic (only when saving lives is turned on on the server).
    saveRecording: bool = False


class LiveRoomResponse(BaseModel):
    id: str
    roomKey: str
    hostId: str
    hostName: str
    hostUsername: str
    hostAvatar: str = ""
    hostVerified: bool = False
    hostGifterLevel: int = 0
    title: str
    category: str
    coverUrl: str = ""
    provider: str
    status: str
    streamKeyMasked: str
    rtmpIngestUrl: str
    playbackHlsUrl: str
    allowChat: bool
    allowGifts: bool
    allowPk: bool
    activeFilter: str = "none"
    viewerCount: int
    peakViewers: int
    likesCount: int
    totalGiftsDiamonds: int
    startedAt: datetime | None = None
    endedAt: datetime | None = None
    createdAt: datetime
    pinnedMessage: LiveChatMessageResponse | None = None
    # Set while this live's host is in a PK battle (shows the PK badge and split screen).
    pkBattleId: str | None = None


class LiveRoomCreatedResponse(LiveRoomResponse):
    """Returned on creation or key rotation with one-time raw RTMP stream key."""

    streamKey: str
    rtmpPublishUrl: str


class LiveRoomListResponse(BaseModel):
    rooms: list[LiveRoomResponse]
    total: int
    page: int
    pageSize: int
    hasMore: bool


class RtcTokenResponse(BaseModel):
    provider: str
    roomId: str
    roomKey: str
    identity: str
    role: Literal["host", "cohost", "viewer"]
    token: str | None = None
    serverUrl: str | None = None
    appId: str | None = None
    playbackHlsUrl: str
    expiresAt: datetime | None = None


class RtmpWebhookRequest(BaseModel):
    action: Literal["on_publish", "on_done"]
    roomKey: str = Field(..., min_length=3, max_length=64)
    streamKey: str = Field(..., min_length=8, max_length=128)


class LiveRoomSettingsUpdate(BaseModel):
    """Host-only switches that change during a live. Fields left out stay as they are."""

    allowChat: bool | None = None
    activeFilter: LiveFilterId | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "LiveRoomSettingsUpdate":
        if self.allowChat is None and self.activeFilter is None:
            raise ValueError("Send allowChat or activeFilter")
        return self


class LiveRoomSettingsResponse(BaseModel):
    roomId: str
    allowChat: bool
    activeFilter: str


class PinLiveMessageRequest(BaseModel):
    """messageId of a comment in this room, or null to unpin."""

    messageId: str | None = Field(default=None, max_length=36)


class PinLiveMessageResponse(BaseModel):
    roomId: str
    pinnedMessage: LiveChatMessageResponse | None = None


class LiveViewerResponse(BaseModel):
    userId: str
    name: str
    username: str
    avatarUrl: str = ""
    isVerified: bool = False
    joinedAt: datetime
    # Muted in this live's chat (host view); mutedUntil null with isMuted = rest of the live.
    isMuted: bool = False
    mutedUntil: datetime | None = None


class LiveMuteRequest(BaseModel):
    """How long to mute: 5 or 60 minutes, or null for the rest of the live."""

    minutes: int | None = None


class LiveMuteResponse(BaseModel):
    roomId: str
    userId: str
    isMuted: bool
    mutedUntil: datetime | None = None


class LiveViewerListResponse(BaseModel):
    roomId: str
    viewerCount: int
    viewers: list[LiveViewerResponse]


class LiveSummaryResponse(BaseModel):
    """End-of-live numbers for the host."""

    roomId: str
    status: str
    durationSeconds: int
    peakViewers: int
    totalViewers: int
    likesCount: int
    commentsCount: int
    newFollowers: int
    totalGiftsDiamonds: int
    # Stars (coins) people spent on gifts in this room.
    totalGiftsStars: int = 0
    startedAt: datetime | None = None
    endedAt: datetime | None = None
    # The saved recording of this live, if the host turned on "Save this live".
    recordingId: str | None = None
    # recording | ready | failed (empty when the live wasn't saved)
    recordingStatus: str = ""
