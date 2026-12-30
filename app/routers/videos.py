from __future__ import annotations
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel
from datetime import datetime
from sqlalchemy.orm import Session

from app.core.security import get_current_user, get_optional_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.video import (
    CommentCreateRequest,
    CommentListResponse,
    CommentResponse,
    FeedListResponse,
    LikeToggleResponse,
    VideoPostResponse,
)
from app.services.feed_service import feed_service
from app.services.reel_download_service import reel_download_service
from app.services.video_edits import parse_edits

router = APIRouter(prefix="/api/videos", tags=["Videos & Reels"])
feed_router = APIRouter(prefix="/api/feed", tags=["Algorithmic Feed"])
comments_router = APIRouter(prefix="/api/comments", tags=["Comments"])


@router.get("", response_model=FeedListResponse)
def list_videos(
    feed_type: Literal["for_you", "following"] = Query(default="for_you"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    category: str | None = Query(default=None, max_length=60),
    q: str | None = Query(default=None, max_length=100),
    author_id: str | None = Query(default=None, max_length=36),
    seed: str | None = Query(default=None, max_length=32),
    viewer: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> FeedListResponse:
    """List public or permitted reels directly from MySQL with algorithmic ranking."""
    return feed_service.get_feed(
        db=db,
        viewer=viewer,
        feed_type=feed_type,
        page=page,
        page_size=page_size,
        category=category,
        query_text=q,
        author_id=author_id,
        seed=seed,
    )


@router.post("", response_model=VideoPostResponse, status_code=status.HTTP_201_CREATED)
def upload_video(
    video: UploadFile = File(...),
    thumbnail: UploadFile | None = File(default=None),
    caption: str = Form(default="", max_length=2000),
    category: str = Form(default="Entertainment", max_length=60),
    audience: str = Form(default="Public", max_length=20),
    allow_comments: bool = Form(default=True),
    allow_downloads: bool = Form(default=True),
    allow_share: bool = Form(default=True),
    location: str | None = Form(default=None, max_length=120),
    music_title: str | None = Form(default=None, max_length=160),
    music_id: str | None = Form(default=None, max_length=36),
    music_volume: float | None = Form(default=None, ge=0, le=1),
    original_volume: float | None = Form(default=None, ge=0, le=1),
    snap_lens_name: str | None = Form(default=None, max_length=120),
    tagged_usernames: str | None = Form(default=None, max_length=1000),
    trim_start_ms: int | None = Form(default=None, ge=0),
    trim_end_ms: int | None = Form(default=None, ge=0),
    speed: float | None = Form(default=None),
    color_matrix: str | None = Form(default=None, max_length=800),
    overlay: UploadFile | None = File(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VideoPostResponse:
    """Upload a recorded reel to configured storage and enqueue FFmpeg H.264/HLS transcoding.

    With `music_id` (a song from GET /api/music) the server mixes that song into the video,
    at `music_volume` over the video's own sound at `original_volume` (both 0..1).
    Without a song, `original_volume` still sets the video's own sound (0 = no sound).

    Editor changes the server bakes in: `trim_start_ms`/`trim_end_ms` (cut, in the original
    video's time), `speed` (0.5..2, sound too), `color_matrix` (the filter: JSON list of 20
    numbers, Flutter ColorFilter.matrix) and `overlay` (a PNG drawn for the 9:16 editor frame,
    such as the text, placed over the whole video).
    """
    return feed_service.upload_video(
        db=db,
        author=current_user,
        video_file=video,
        thumbnail_file=thumbnail,
        caption=caption,
        category=category,
        audience=audience,
        allow_comments=allow_comments,
        allow_downloads=allow_downloads,
        allow_share=allow_share,
        location=location,
        music_title=music_title,
        music_id=music_id,
        music_volume=music_volume,
        original_volume=original_volume,
        snap_lens_name=snap_lens_name,
        tagged_usernames=tagged_usernames,
        edits=parse_edits(trim_start_ms, trim_end_ms, speed, color_matrix),
        overlay_file=overlay,
    )


@router.get("/{video_id}", response_model=VideoPostResponse)
def get_video(
    video_id: str,
    viewer: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> VideoPostResponse:
    """Retrieve a single reel including current H.264/HLS transcoding status."""
    return feed_service.get_video_by_id(db, video_id, viewer)


class DownloadLinkResponse(BaseModel):
    url: str
    expiresAt: datetime


@router.get("/{video_id}/download-link", response_model=DownloadLinkResponse)
def get_download_link(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DownloadLinkResponse:
    """A download URL for this reel that works for 5 minutes, only for the signed-in viewer."""
    url, expires_at = reel_download_service.create_link(db, current_user, video_id)
    return DownloadLinkResponse(url=url, expiresAt=expires_at)


@router.get("/{video_id}/download", include_in_schema=False)
def download_video(
    video_id: str,
    u: str = Query(..., max_length=36),
    exp: int = Query(...),
    sig: str = Query(..., max_length=64),
    db: Session = Depends(get_db),
):
    """Opens a link from /download-link; the rules are checked again here."""
    path, url = reel_download_service.open_link(db, video_id, u, exp, sig)
    if path is not None:
        return FileResponse(
            path,
            media_type="video/mp4",
            filename=f"tivoo_reel_{video_id}.mp4",
            headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
        )
    return RedirectResponse(url, status_code=302)


@router.delete("/{video_id}")
def delete_video(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Delete a reel owned by the authenticated user from storage and MySQL."""
    return feed_service.delete_video(db, current_user, video_id)


@router.post("/{video_id}/like", response_model=LikeToggleResponse)
def toggle_video_like(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LikeToggleResponse:
    """Toggle like state for a reel and persist updated counts in MySQL."""
    return feed_service.toggle_like(db, current_user, video_id)


@router.post("/{video_id}/view")
def record_video_view(
    video_id: str,
    db: Session = Depends(get_db),
) -> dict[str, int | str]:
    """Increment reel view counter in MySQL."""
    return feed_service.record_view(db, video_id)


@router.get("/{video_id}/comments", response_model=CommentListResponse)
def list_video_comments(
    video_id: str,
    viewer: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> CommentListResponse:
    """List persisted comments for a reel ordered newest-first."""
    return feed_service.list_comments(db, video_id, viewer)


@router.post(
    "/{video_id}/comments",
    response_model=CommentResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_video_comment(
    video_id: str,
    payload: CommentCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentResponse:
    """Create a comment or reply on a reel."""
    return feed_service.add_comment(db, current_user, video_id, payload)


@feed_router.get("/for-you", response_model=FeedListResponse)
def get_for_you_feed(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    category: str | None = Query(default=None, max_length=60),
    q: str | None = Query(default=None, max_length=100),
    seed: str | None = Query(default=None, max_length=32),
    viewer: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> FeedListResponse:
    """For You feed: engagement, recency and follows, with fresh reels boosted.

    Send a new random `seed` on each refresh to mix the order, and the same seed for every page
    of that refresh.
    """
    return feed_service.get_feed(
        db=db,
        viewer=viewer,
        feed_type="for_you",
        page=page,
        page_size=page_size,
        category=category,
        query_text=q,
        seed=seed,
    )


@feed_router.get("/following", response_model=FeedListResponse)
def get_following_feed(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    category: str | None = Query(default=None, max_length=60),
    q: str | None = Query(default=None, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FeedListResponse:
    """Chronological feed of reels from creators followed by the authenticated user."""
    return feed_service.get_feed(
        db=db,
        viewer=current_user,
        feed_type="following",
        page=page,
        page_size=page_size,
        category=category,
        query_text=q,
    )


@comments_router.delete("/{comment_id}")
def delete_comment(
    comment_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Delete a comment authored by the current user or the reel owner."""
    return feed_service.delete_comment(db, current_user, comment_id)


@comments_router.post("/{comment_id}/like")
def toggle_comment_like(
    comment_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Toggle like state on a comment."""
    return feed_service.toggle_comment_like(db, current_user, comment_id)

