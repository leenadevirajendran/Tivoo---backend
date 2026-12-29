from __future__ import annotations

from pydantic import BaseModel


class MusicTrackResponse(BaseModel):
    id: str
    title: str
    artist: str
    mood: str
    durationSeconds: float
    url: str
    credit: str
    licenseUrl: str


class MusicListResponse(BaseModel):
    items: list[MusicTrackResponse]
    moods: list[str]
