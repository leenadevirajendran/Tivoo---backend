from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

LinkType = Literal["none", "live", "pk", "chat_room", "wallet", "profile", "reel", "url"]


class HomeBannerResponse(BaseModel):
    """What the app shows. {viewers} and {lives} in texts are already filled in."""

    id: str
    imageUrl: str
    tag: str
    title: str
    highlight: str
    subtitle: str
    ctaText: str
    linkType: LinkType
    linkValue: str


class HomeBannerListResponse(BaseModel):
    banners: list[HomeBannerResponse]


class AdminBannerResponse(BaseModel):
    id: str
    imageUrl: str
    tag: str
    title: str
    highlight: str
    subtitle: str
    ctaText: str
    linkType: LinkType
    linkValue: str
    # For profile links: the username, so the panel shows who it opens.
    linkLabel: str = ""
    sortOrder: int
    isActive: bool
    startsAt: datetime | None
    endsAt: datetime | None
    # "live", "scheduled", "ended" or "off", worked out from the switch and the dates.
    state: str
    updatedAt: datetime


class AdminBannerListResponse(BaseModel):
    banners: list[AdminBannerResponse]
