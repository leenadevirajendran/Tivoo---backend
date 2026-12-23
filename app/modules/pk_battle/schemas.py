from __future__ import annotations
from datetime import datetime

from pydantic import BaseModel, Field

# A battle lasts 3, 5 or 10 minutes; 5 is the default.
PK_DURATIONS = (180, 300, 600)
# An invite waits this long for an answer, then expires.
PK_INVITE_SECONDS = 30
# After the result, both lives show the winner screen this long, then go back to solo.
PK_RESULT_SECONDS = 15


class PkQueueJoinRequest(BaseModel):
    roomId: str | None = None
    durationSeconds: int | None = Field(default=None, ge=30, le=3600)


class PkChallengeRequest(BaseModel):
    opponentUserId: str = Field(..., min_length=3, max_length=36)
    roomId: str | None = None
    opponentRoomId: str | None = None
    durationSeconds: int | None = Field(default=None, ge=30, le=3600)


class PkAcceptRequest(BaseModel):
    roomId: str | None = None


class PkGifterSummary(BaseModel):
    """Someone who sent gifts to one side of a battle, with the points they added."""

    id: str
    name: str
    username: str
    avatarUrl: str = ""
    points: int


class PkHostSummary(BaseModel):
    id: str
    name: str
    username: str
    avatarUrl: str = ""
    coverUrl: str = ""
    roomId: str | None = None
    score: int = 0
    topGifters: list[PkGifterSummary] = []


class PkBattleResponse(BaseModel):
    id: str
    status: str
    durationSeconds: int
    secondsLeft: int
    coverUrl: str = ""
    hostA: PkHostSummary
    hostB: PkHostSummary
    winnerId: str | None = None
    isDraw: bool = False
    startedAt: datetime | None = None
    endsAt: datetime | None = None
    endedAt: datetime | None = None
    createdAt: datetime
    # pending only: when the invite stops waiting for an answer.
    inviteExpiresAt: datetime | None = None
    # ended only: when the winner screen closes and both lives go back to solo.
    resultEndsAt: datetime | None = None
    # ended before the timer ran out (a host ended it or left the live).
    endedEarly: bool = False


class PkQueueMatchResponse(BaseModel):
    matched: bool
    queueStatus: str  # waiting | matched | cancelled
    battle: PkBattleResponse | None = None


class PkBattleListResponse(BaseModel):
    battles: list[PkBattleResponse]
    total: int
    page: int
    pageSize: int
    hasMore: bool


class PkMediaResponse(BaseModel):
    """A watch-only pass to the opponent's live, so a phone can show both hosts side by side."""

    battleId: str
    provider: str
    roomId: str
    roomKey: str
    hostId: str
    identity: str
    token: str | None = None
    serverUrl: str | None = None
    expiresAt: datetime | None = None
