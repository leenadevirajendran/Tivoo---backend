from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class AdminMeResponse(BaseModel):
    id: str
    name: str
    username: str
    avatarUrl: str = ""


class AdminDashboardResponse(BaseModel):
    users: int
    newUsers7d: int
    reels: int
    liveNow: int
    openReports: int = 0


class AdminActionResponse(BaseModel):
    id: str
    adminUsername: str
    action: str
    targetType: str
    targetId: str
    details: dict
    createdAt: datetime


class AdminActionListResponse(BaseModel):
    actions: list[AdminActionResponse]
    total: int
    page: int
    pageSize: int
    hasMore: bool


class AdminUserResponse(BaseModel):
    id: str
    name: str
    username: str
    avatarUrl: str = ""
    isVerified: bool = False
    isAdmin: bool = False
    # active | deactivated (by the owner) | banned (by staff) | deleted
    state: str = "active"
    gifterLevel: int = 0
    followersCount: int = 0
    createdAt: datetime


class AdminUserListResponse(BaseModel):
    users: list[AdminUserResponse]
    total: int
    page: int
    pageSize: int
    hasMore: bool


class AdminUserDetailResponse(AdminUserResponse):
    email: str = ""
    bio: str = ""
    lastLoginAt: datetime | None = None
    followingCount: int = 0
    reelsCount: int = 0
    coins: int = 0
    diamonds: int = 0
    totalCoinsSpent: int = 0
    openReports: int = 0


class AdminVerifyRequest(BaseModel):
    verified: bool
    note: str = Field(default="", max_length=300)


class AdminBanRequest(BaseModel):
    banned: bool
    note: str = Field(default="", max_length=300)
