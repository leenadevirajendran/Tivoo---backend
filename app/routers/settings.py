from __future__ import annotations
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.settings import UpdatePreferencesRequest, UserPreferences
from app.services.settings_service import settings_service

router = APIRouter(prefix="/api/settings", tags=["Settings"])


@router.get("/me", response_model=UserPreferences)
def get_my_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserPreferences:
    """Return the authenticated user's saved preferences."""
    return settings_service.get_preferences(db, current_user.id)


@router.patch("/me", response_model=UserPreferences)
def update_my_preferences(
    payload: UpdatePreferencesRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserPreferences:
    """Change only the preferences that are sent."""
    return settings_service.update_preferences(db, current_user, payload)
