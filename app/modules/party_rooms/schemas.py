from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.live_gateway.schemas import RtcTokenResponse

PARTY_SEAT_COUNT = 9


class CreatePartyRoomRequest(BaseModel):
    topic: str = Field(default="", max_length=180)
    tag: str = Field(default="Audio Party", max_length=40)


class PartySeatRequestBody(BaseModel):
    """Optional seat the listener would like (0 is the host's)."""

    seatIndex: int | None = Field(default=None, ge=1, le=PARTY_SEAT_COUNT - 1)


class PartyApproveBody(BaseModel):
    seatIndex: int | None = Field(default=None, ge=1, le=PARTY_SEAT_COUNT - 1)


class PartyMicBody(BaseModel):
    micOn: bool


class PartyUser(BaseModel):
    userId: str
    name: str
    username: str
    avatarUrl: str = ""
    isVerified: bool = False


class PartySeatResponse(PartyUser):
    index: int
    isHost: bool = False
    micOn: bool = True


class PartySeatRequestResponse(PartyUser):
    id: str
    seatIndex: int | None = None
    status: Literal["pending", "approved", "rejected", "cancelled"]
    createdAt: datetime


class PartyRoomResponse(BaseModel):
    id: str  # the live room id: use it for comments, gifts, likes, viewers and heartbeat
    host: PartyUser
    topic: str
    tag: str
    status: str
    seatCount: int = PARTY_SEAT_COUNT
    seats: list[PartySeatResponse]
    listenerCount: int
    startedAt: datetime | None = None
    allowChat: bool = True
    allowGifts: bool = True


class PartyRoomDetailResponse(PartyRoomResponse):
    """The room as the asker sees it."""

    isHost: bool = False
    mySeatIndex: int | None = None
    myRequestStatus: str | None = None
    pendingRequests: list[PartySeatRequestResponse] = []  # host only


class PartyRoomListResponse(BaseModel):
    rooms: list[PartyRoomResponse]


class PartyJoinResponse(BaseModel):
    room: PartyRoomDetailResponse
    rtc: RtcTokenResponse
