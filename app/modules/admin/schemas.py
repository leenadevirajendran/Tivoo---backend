from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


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
