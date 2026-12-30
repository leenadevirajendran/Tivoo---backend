from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

TargetType = Literal["user", "reel", "comment", "live", "live_comment", "message", "problem"]
CONTENT_REASONS = (
    "spam", "nudity", "harassment", "hate", "violence", "self_harm", "scam", "underage",
    "false_info", "ip", "other",
)
PROBLEM_REASONS = ("bug", "account", "payment", "live", "other")
Reason = Literal[
    "spam", "nudity", "harassment", "hate", "violence", "self_harm", "scam", "underage",
    "false_info", "ip", "other", "bug", "account", "payment", "live",
]
AdminAction = Literal["dismiss", "remove_content", "end_live", "ban_user"]


class ReportCreateRequest(BaseModel):
    targetType: TargetType
    targetId: str = Field(default="", max_length=36)
    reason: Reason
    details: str = Field(default="", max_length=1000)


class ReportCreateResponse(BaseModel):
    id: str
    status: str


class ReportUser(BaseModel):
    id: str
    name: str
    username: str
    avatarUrl: str = ""
    isActive: bool = True


class AdminReportResponse(BaseModel):
    id: str
    targetType: str
    targetId: str
    reason: str
    details: str
    snapshot: dict
    status: str
    actionTaken: str
    adminNote: str
    reporter: ReportUser | None = None
    targetUser: ReportUser | None = None
    # Open reports on the same item, this one included.
    openReportsOnTarget: int = 1
    createdAt: datetime
    reviewedAt: datetime | None = None


class AdminReportListResponse(BaseModel):
    reports: list[AdminReportResponse]
    total: int
    page: int
    pageSize: int
    hasMore: bool


class AdminResolveRequest(BaseModel):
    action: AdminAction
    note: str = Field(default="", max_length=500)


class AdminResolveResponse(BaseModel):
    status: str
    actionTaken: str
    closedReports: int
