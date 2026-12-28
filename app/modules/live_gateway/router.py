from __future__ import annotations
import io
import json
from typing import Literal
import uuid

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, File, Header, Query, Request, UploadFile, status
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, UnauthorizedError
from app.core.security import get_current_user, get_optional_current_user
from app.db.session import get_db
from app.models.user import User
from app.modules.live_gateway.schemas import (
    CreateLiveRoomRequest,
    LiveRoomCreatedResponse,
    LiveRoomListResponse,
    LiveRoomResponse,
    LiveRoomSettingsResponse,
    LiveRoomSettingsUpdate,
    LiveMuteRequest,
    LiveMuteResponse,
    LiveSummaryResponse,
    LiveViewerListResponse,
    PinLiveMessageRequest,
    PinLiveMessageResponse,
    RtcTokenResponse,
    RtmpWebhookRequest,
)
from app.modules.live_gateway import livekit_admin
from app.modules.live_gateway.service import live_gateway_service
from app.services.storage_service import storage_service

router = APIRouter(prefix="/api/live", tags=["Live Streaming Gateway"])


@router.get("/rooms", response_model=LiveRoomListResponse)
def list_live_rooms(
    status_filter: Literal["live", "scheduled", "ended", "all"] = Query(default="live"),
    category: str | None = Query(default=None, max_length=60),
    q: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> LiveRoomListResponse:
    """List live rooms. Signed in: people you follow come first and blocked people are hidden."""
    return live_gateway_service.list_rooms(
        db=db,
        status_filter=status_filter,
        category=category,
        q=q,
        page=page,
        page_size=page_size,
        viewer_id=current_user.id if current_user else None,
    )


@router.post("/rooms/cover")
async def upload_live_cover(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Upload a cover picture for a live (chosen, or taken from the camera).

    Only real pictures are kept: each is checked, turned upright, shrunk and saved as a
    JPEG, so no other kind of file can be stored or served from here.
    """
    settings = get_settings()
    raw_bytes = await file.read(settings.max_image_upload_bytes + 1)
    if not raw_bytes:
        raise BadRequestError("Uploaded file is empty")
    if len(raw_bytes) > settings.max_image_upload_bytes:
        raise BadRequestError(f"Covers can be up to {settings.max_image_upload_mb} MB")
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            rgb = ImageOps.exif_transpose(img).convert("RGB")
            rgb.thumbnail((_COVER_MAX_SIDE, _COVER_MAX_SIDE), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=85, optimize=True)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise BadRequestError("That file isn't a picture") from exc
    key = f"live_covers/{current_user.id}/{uuid.uuid4().hex}.jpg"
    url = storage_service.save_bytes(buf.getvalue(), key, content_type="image/jpeg")
    return {"coverUrl": url}


_COVER_MAX_SIDE = 1280


@router.post("/rooms", response_model=LiveRoomCreatedResponse, status_code=status.HTTP_201_CREATED)
def create_live_room(
    payload: CreateLiveRoomRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveRoomCreatedResponse:
    """Create a live broadcast room and issue a cryptographically random RTMP stream key."""
    return live_gateway_service.create_room(db, current_user, payload)


@router.get("/rooms/{room_id}", response_model=LiveRoomResponse)
def get_live_room(room_id: str, db: Session = Depends(get_db)) -> LiveRoomResponse:
    """Fetch metadata, playback URL, and viewer count for a live room."""
    return live_gateway_service.get_room(db, room_id)


@router.post("/rooms/{room_id}/start", response_model=LiveRoomResponse)
def start_live_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveRoomResponse:
    """Mark stream room LIVE in MySQL and send push notifications to followers."""
    return live_gateway_service.start_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/end", response_model=LiveRoomResponse)
def end_live_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveRoomResponse:
    """End an active live broadcast and close participant sessions."""
    return live_gateway_service.end_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/heartbeat")
def heartbeat_live_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Update last_heartbeat_at for an active live room (host only)."""
    return live_gateway_service.heartbeat_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/rotate-key", response_model=LiveRoomCreatedResponse)
def rotate_live_stream_key(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveRoomCreatedResponse:
    """Regenerate the private RTMP stream key for a room."""
    return live_gateway_service.rotate_stream_key(db, current_user, room_id)


@router.post("/rooms/{room_id}/host-token", response_model=RtcTokenResponse)
def get_host_rtc_token(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RtcTokenResponse:
    """Issue a publisher WebRTC token (LiveKit JWT or Agora 007) for the room host."""
    return live_gateway_service.issue_host_rtc_token(db, current_user, room_id)


@router.post("/rooms/{room_id}/join", response_model=RtcTokenResponse)
def join_live_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RtcTokenResponse:
    """Join a live room as a viewer and receive subscriber WebRTC token / HLS playback URL."""
    return live_gateway_service.join_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/leave")
def leave_live_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int | str]:
    """Leave a live room and decrement real active viewer count."""
    return live_gateway_service.leave_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/like")
def like_live_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int | str]:
    """Record a real heart tap on the live stream and broadcast via WebSocket."""
    return live_gateway_service.like_room(db, current_user, room_id)


@router.patch("/rooms/{room_id}/settings", response_model=LiveRoomSettingsResponse)
def update_live_room_settings(
    room_id: str,
    payload: LiveRoomSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveRoomSettingsResponse:
    """Host only: turn comments on/off or change the filter everyone sees."""
    return live_gateway_service.update_settings(db, current_user, room_id, payload)


@router.post("/rooms/{room_id}/pin", response_model=PinLiveMessageResponse)
def pin_live_message(
    room_id: str,
    payload: PinLiveMessageRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PinLiveMessageResponse:
    """Host only: pin a comment for everyone, or unpin with messageId null."""
    return live_gateway_service.pin_message(db, current_user, room_id, payload.messageId)


@router.get("/rooms/{room_id}/viewers", response_model=LiveViewerListResponse)
def list_live_viewers(
    room_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveViewerListResponse:
    """People watching right now."""
    return live_gateway_service.list_viewers(db, current_user, room_id, limit=limit)


@router.post("/rooms/{room_id}/viewers/{user_id}/remove")
def remove_live_viewer(
    room_id: str,
    user_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int | str]:
    """Host only: remove a viewer from this live. The host is taken from the token."""
    return live_gateway_service.remove_viewer(db, current_user, room_id, user_id)


@router.post("/rooms/{room_id}/viewers/{user_id}/mute", response_model=LiveMuteResponse)
def mute_viewer(
    room_id: str,
    user_id: str,
    payload: LiveMuteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveMuteResponse:
    """Host only: stop a viewer commenting (5 or 60 minutes, or null for the rest of the live)."""
    return live_gateway_service.mute_viewer(db, current_user, room_id, user_id, payload.minutes)


@router.delete("/rooms/{room_id}/viewers/{user_id}/mute", response_model=LiveMuteResponse)
def unmute_viewer(
    room_id: str,
    user_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveMuteResponse:
    """Host only: let a muted viewer comment again."""
    return live_gateway_service.unmute_viewer(db, current_user, room_id, user_id)


@router.get("/rooms/{room_id}/summary", response_model=LiveSummaryResponse)
def get_live_summary(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LiveSummaryResponse:
    """Host only: duration, peak and total viewers, likes, comments and new followers."""
    return live_gateway_service.get_summary(db, current_user, room_id)


@router.post("/livekit/webhook")
async def livekit_webhook(request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    """Called by our LiveKit server when people connect or disconnect. Signed with the API secret."""
    body = await request.body()
    if not livekit_admin.verify_webhook(body, request.headers.get("authorization", "")):
        raise UnauthorizedError("Invalid LiveKit webhook signature")
    try:
        event = json.loads(body)
    except ValueError as exc:
        raise BadRequestError("Invalid webhook body") from exc
    if not isinstance(event, dict):
        raise BadRequestError("Invalid webhook body")
    result = await run_in_threadpool(live_gateway_service.handle_livekit_event, db, event)
    return {"result": result}


@router.post("/rtmp/webhook", response_model=LiveRoomResponse)
def rtmp_ingest_webhook(
    payload: RtmpWebhookRequest,
    x_rtmp_secret: str = Header(default=""),
    db: Session = Depends(get_db),
) -> LiveRoomResponse:
    """Webhook endpoint for Nginx-RTMP / SRS / MediaMTX on_publish & on_done hooks."""
    return live_gateway_service.handle_rtmp_webhook(
        db=db,
        action=payload.action,
        room_key=payload.roomKey,
        stream_key=payload.streamKey,
        provided_secret=x_rtmp_secret,
    )
