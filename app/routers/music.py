from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.music import MusicListResponse
from app.services.music_service import music_service

router = APIRouter(prefix="/api/music", tags=["Music"])


@router.get("", response_model=MusicListResponse)
def list_music(
    q: str | None = Query(default=None, max_length=100),
    mood: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=200),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MusicListResponse:
    """Free songs for the video editor (search by title or artist, or pick a mood)."""
    return music_service.list_tracks(db, query_text=q, mood=mood, limit=limit)
