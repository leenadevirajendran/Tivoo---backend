"""The host's saved lives: list, download, post as a reel, delete."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.modules.live_recordings.schemas import (
    LiveRecordingListResponse,
    LiveRecordingResponse,
    PostRecordingRequest,
    RecordingLinkResponse,
)
from app.modules.live_recordings.service import live_recording_service
from app.schemas.video import VideoPostResponse

router = APIRouter(prefix="/api/live/recordings", tags=["Live recordings"])


@router.get("", response_model=LiveRecordingListResponse)
def list_my_recordings(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> LiveRecordingListResponse:
    """Your saved lives, newest first, and whether saving lives is available."""
    return live_recording_service.list_mine(db, current_user)


@router.get("/{recording_id}", response_model=LiveRecordingResponse)
def get_my_recording(
    recording_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> LiveRecordingResponse:
    return live_recording_service.get_mine(db, current_user, recording_id)


@router.get("/{recording_id}/download-link", response_model=RecordingLinkResponse)
def recording_download_link(
    recording_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> RecordingLinkResponse:
    """A link to the MP4 that works for 5 minutes."""
    url, expires_at = live_recording_service.download_link(db, current_user, recording_id)
    return RecordingLinkResponse(url=url, expiresAt=expires_at)


@router.post("/{recording_id}/post", response_model=VideoPostResponse, status_code=201)
def post_recording_as_reel(
    recording_id: str,
    payload: PostRecordingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VideoPostResponse:
    """Posts the recording as a reel (lives up to the length limit), then deletes the recording."""
    return live_recording_service.post_as_reel(
        db, current_user, recording_id, payload.caption, payload.audience
    )


@router.delete("/{recording_id}")
def delete_recording(
    recording_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict[str, str]:
    live_recording_service.delete(db, current_user, recording_id)
    return {"message": "Recording deleted"}


def _signed_file(recording_id: str, kind: str, u: str, exp: int, sig: str, db: Session, download: bool):
    path = live_recording_service.open_signed(db, recording_id, kind, u, exp, sig)
    return FileResponse(
        path,
        media_type="video/mp4" if kind == "file" else "image/jpeg",
        filename=f"tivoo_live_{recording_id}.mp4" if download else None,
        headers={"Cache-Control": "private, max-age=600" if kind == "thumbnail" else "no-store"},
    )


@router.get("/{recording_id}/file", include_in_schema=False)
def recording_file(
    recording_id: str,
    u: str = Query(..., max_length=36),
    exp: int = Query(...),
    sig: str = Query(..., max_length=64),
    db: Session = Depends(get_db),
):
    return _signed_file(recording_id, "file", u, exp, sig, db, download=True)


@router.get("/{recording_id}/thumbnail", include_in_schema=False)
def recording_thumbnail(
    recording_id: str,
    u: str = Query(..., max_length=36),
    exp: int = Query(...),
    sig: str = Query(..., max_length=64),
    db: Session = Depends(get_db),
):
    return _signed_file(recording_id, "thumbnail", u, exp, sig, db, download=False)
