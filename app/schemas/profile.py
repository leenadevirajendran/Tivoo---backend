from __future__ import annotations
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class UserProfileResponse(BaseModel):
    id: str
    name: str
    username: str
    bio: str = ""
    aboutMe: str = ""
    links: list[str] = Field(default_factory=list)
    gender: str = ""
    dateOfBirth: date | None = None
    category: str = ""
    avatarUrl: str = ""
    coverBackgroundUrl: str = ""
    email: str = ""
    phoneNumber: str = ""
    roles: list[str] = Field(default_factory=list)
    isVerified: bool = False
    # Gifter level from coins spent on gifts (0 = none yet); set by the server only.
    gifterLevel: int = 0
    isEmailVerified: bool = False
    isPhoneVerified: bool = False
    isPrivate: bool = False
    isOnline: bool = False
    # When they last had the app open (null = hidden or more than 24 h ago). isOnline = within 2 min.
    lastActiveAt: datetime | None = None
    postsCount: int = 0
    followingCount: int = 0
    followersCount: str = "0"
    followersCountNum: int = 0
    likesCount: str = "0"
    likesCountNum: int = 0
    liveStreamsCount: int = 0
    totalViews: str = "0"
    followStatus: str = "notFollowing"
    # Only for the person viewing: they put this account on Close Friends / muted it.
    isCloseFriend: bool = False
    isMuted: bool = False
    createdAt: datetime


class UpdateProfileRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    username: str | None = Field(default=None, min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9._]+$")
    bio: str | None = Field(default=None, max_length=300)
    aboutMe: str | None = Field(default=None, max_length=2000)
    links: list[str] | None = Field(default=None, max_length=5)
    gender: str | None = Field(default=None, max_length=32)
    dateOfBirth: str | None = Field(default=None, max_length=20)
    category: str | None = Field(default=None, max_length=64)
    roles: list[str] | None = Field(default=None, max_length=5)
    isPrivate: bool | None = None
    isOnline: bool | None = None

    @field_validator("dateOfBirth")
    @classmethod
    def validate_date_of_birth(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if cleaned == "":
            return ""
        date.fromisoformat(cleaned)
        return cleaned


class UsernameAvailabilityResponse(BaseModel):
    username: str
    available: bool
    message: str = ""


class FollowRelationshipResponse(BaseModel):
    userId: str
    userName: str
    userFullName: str = ""
    userAvatar: str = ""
    status: Literal["notFollowing", "requested", "following", "mutual", "blocked"]
    theyFollowMe: bool = False
    isMutual: bool = False
    followerCount: int = 0
    isCloseFriend: bool = False
    isMuted: bool = False
    requestedAt: datetime | None = None
    followedAt: datetime | None = None


class ToggleRequest(BaseModel):
    enabled: bool


class FollowListResponse(BaseModel):
    items: list[FollowRelationshipResponse]
    total: int

