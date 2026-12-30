from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class UserPreferences(BaseModel):
    """Account preferences. Stored as JSON, so a new field only needs a default here."""

    model_config = ConfigDict(extra="ignore")

    showActivityStatus: bool = True
    # Off until the creator turns it on: other people can't save their reels.
    allowReelDownloads: bool = False

    notifyMuteAll: bool = False
    notifyLikes: bool = True
    notifyComments: bool = True
    notifyFollowers: bool = True
    notifyMessages: bool = True
    notifyLive: bool = True
    notifyGifts: bool = True

    liveAllowComments: bool = True
    liveAllowInvitations: bool = True
    acceptGifts: bool = True

    filterMatureContent: bool = True
    contentLanguage: str = "English"


class UpdatePreferencesRequest(BaseModel):
    """Partial update: only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    showActivityStatus: bool | None = None
    allowReelDownloads: bool | None = None

    notifyMuteAll: bool | None = None
    notifyLikes: bool | None = None
    notifyComments: bool | None = None
    notifyFollowers: bool | None = None
    notifyMessages: bool | None = None
    notifyLive: bool | None = None
    notifyGifts: bool | None = None

    liveAllowComments: bool | None = None
    liveAllowInvitations: bool | None = None
    acceptGifts: bool | None = None

    filterMatureContent: bool | None = None
    contentLanguage: str | None = Field(default=None, min_length=1, max_length=40)
