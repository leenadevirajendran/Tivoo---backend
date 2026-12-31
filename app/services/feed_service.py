from __future__ import annotations
from collections.abc import Callable
from dataclasses import replace
import hashlib
import logging
from pathlib import Path
import shutil
import tempfile
import uuid

from fastapi import UploadFile
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.core.security import utc_now
from app.models.user import Follow, User
from app.models.music import VideoMusic
from app.models.video import CommentLike, Video, VideoComment, VideoLike
from app.modules.notifications_fcm.service import notification_service
from app.schemas.video import (
    CommentCreateRequest,
    CommentListResponse,
    CommentResponse,
    FeedListResponse,
    LikeToggleResponse,
    VideoPostResponse,
)
from app.services.settings_service import settings_service
from app.services.music_service import clamp_volume, display_title, music_service
from app.services.storage_service import storage_service
from app.services.transcoder_service import transcoder_service
from app.services.video_edits import MAX_OVERLAY_BYTES, VideoEdits, check_overlay
from app.utils.helpers import extract_hashtags, extract_mentions, safe_extension

_logger = logging.getLogger(__name__)

_ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".3gp"}


class FeedService:
    """Reels video hosting, algorithmic For You & Following feed, likes, views, and comments."""

    def _compute_algorithm_score(self, video: Video, is_following_author: bool) -> float:
        age_hours = max(0.0, (utc_now() - video.created_at).total_seconds() / 3600.0)
        engagement = (
            (video.likes_count * 3.0)
            + (video.comments_count * 4.5)
            + (video.shares_count * 5.0)
            + (video.views_count * 0.4)
            + 12.0
        )
        decay = (age_hours + 2.0) ** 1.25
        follow_boost = 1.25 if is_following_author else 1.0
        ready_boost = 1.1 if video.transcoding_status == "ready" else 0.9
        return round((engagement / decay) * follow_boost * ready_boost, 4)

    # Your own reel stays first for this long after posting, like Instagram shows your new post.
    OWN_FRESH_PIN_MINUTES = 15
    # Reels newer than this get extra reach so new uploads surface on the next refresh.
    FRESH_WINDOW_HOURS = 24.0

    def _rank_for_you(
        self, video: Video, is_following_author: bool, viewer_id: str | None, seed: str | None
    ) -> float:
        """Engagement score plus a freshness boost and a per-refresh shuffle.

        `seed` changes on every pull-to-refresh, so the order is mixed each time, but stays the
        same while paging through one refresh so no reel is skipped or repeated.
        """
        score = self._compute_algorithm_score(video, is_following_author)
        age_hours = max(0.0, (utc_now() - video.created_at).total_seconds() / 3600.0)
        if viewer_id and video.author_id == viewer_id and age_hours * 60 < self.OWN_FRESH_PIN_MINUTES:
            return 1_000_000.0 - age_hours
        if age_hours < self.FRESH_WINDOW_HOURS:
            score *= 1.0 + 1.5 * (1.0 - age_hours / self.FRESH_WINDOW_HOURS)
        if seed:
            digest = hashlib.sha256(f"{seed}:{video.id}".encode()).digest()
            score *= 0.6 + 0.8 * (int.from_bytes(digest[:4], "big") / 0xFFFFFFFF)
        return round(score, 4)

    def _serialize_video(
        self,
        video: Video,
        liked_video_ids: set[str],
        followed_author_ids: set[str],
        score: float = 0.0,
        like_counts: dict[str, int] | None = None,
        comment_counts: dict[str, int] | None = None,
        viewer_id: str | None = None,
        downloads_on: set[str] | None = None,
    ) -> VideoPostResponse:
        """`downloads_on` holds the authors who allow reel downloads; owners can always save."""
        author = video.author
        can_download = video.allow_downloads and (
            video.author_id == viewer_id or video.author_id in (downloads_on or set())
        )
        likes_val = like_counts.get(video.id, video.likes_count) if like_counts is not None else video.likes_count
        comments_val = (
            comment_counts.get(video.id, video.comments_count)
            if comment_counts is not None
            else video.comments_count
        )
        return VideoPostResponse(
            id=video.id,
            authorId=video.author_id,
            authorName=author.name if author else "Tivoo Creator",
            authorUsername=author.username if author else "creator",
            authorAvatar=author.avatar_url if author else "",
            authorVerified=author.is_verified if author else False,
            videoUrl=video.video_url,
            hlsUrl=video.hls_url,
            thumbnailUrl=video.thumbnail_url,
            caption=video.caption,
            category=video.category,
            hashtags=list(video.hashtags or []),
            audience=video.audience,
            allowComments=video.allow_comments,
            allowDownloads=can_download,
            allowShare=video.allow_share,
            location=video.location,
            musicTitle=video.music_title,
            snapLensName=video.snap_lens_name,
            durationSeconds=video.duration_seconds,
            width=video.width,
            height=video.height,
            fileSizeBytes=video.file_size_bytes,
            storageBackend=video.storage_backend,
            transcodingStatus=video.transcoding_status,
            transcodingError=video.transcoding_error,
            likes=likes_val,
            views=video.views_count,
            commentsCount=comments_val,
            sharesCount=video.shares_count,
            isLiked=video.id in liked_video_ids,
            isFollowingAuthor=video.author_id in followed_author_ids,
            algorithmScore=score,
            createdAt=video.created_at,
        )

    def _load_engagement_counts(
        self, db: Session, video_ids: list[str]
    ) -> tuple[dict[str, int], dict[str, int]]:
        if not video_ids:
            return {}, {}
        like_rows = db.execute(
            select(VideoLike.video_id, func.count(VideoLike.id))
            .where(VideoLike.video_id.in_(video_ids))
            .group_by(VideoLike.video_id)
        ).all()
        comment_rows = db.execute(
            select(VideoComment.video_id, func.count(VideoComment.id))
            .where(VideoComment.video_id.in_(video_ids))
            .group_by(VideoComment.video_id)
        ).all()
        return (
            {vid: int(cnt) for vid, cnt in like_rows},
            {vid: int(cnt) for vid, cnt in comment_rows},
        )

    def _load_viewer_context(
        self, db: Session, viewer: User | None, video_ids: list[str]
    ) -> tuple[set[str], set[str]]:
        if not viewer:
            return set(), set()

        liked_ids: set[str] = set()
        if video_ids:
            liked_rows = db.scalars(
                select(VideoLike.video_id).where(
                    and_(VideoLike.user_id == viewer.id, VideoLike.video_id.in_(video_ids))
                )
            ).all()
            liked_ids = set(liked_rows)

        followed_rows = db.scalars(
            select(Follow.following_id).where(
                and_(Follow.follower_id == viewer.id, Follow.status == "following")
            )
        ).all()
        return liked_ids, set(followed_rows)

    def _ensure_can_view(self, db: Session, video: Video, viewer: User | None) -> None:
        """Raise unless `viewer` may see `video` (same rules for playback, likes and comments)."""
        if viewer and viewer.id == video.author_id:
            return
        author = db.get(User, video.author_id)
        if (author and not author.is_active) or settings_service.is_blocked(
            db, viewer.id if viewer else None, video.author_id
        ):
            raise NotFoundError("Video not found")

        if video.audience == "Only Me":
            raise ForbiddenError("This video is private")

        author_is_private = bool(author and author.is_private)
        if video.audience != "Followers Only" and not author_is_private:
            return

        is_follower = bool(viewer) and db.scalar(
            select(Follow.id).where(
                and_(
                    Follow.follower_id == viewer.id,
                    Follow.following_id == video.author_id,
                    Follow.status == "following",
                )
            )
        ) is not None
        if is_follower:
            return
        if author_is_private:
            raise ForbiddenError("This account is private")
        raise ForbiddenError("This video is for followers only")

    def _get_viewable_video(self, db: Session, video_id: str, viewer: User | None) -> Video:
        video = db.get(Video, video_id)
        if not video:
            raise NotFoundError("Video not found")
        self._ensure_can_view(db, video, viewer)
        return video

    @staticmethod
    def _count_comments(db: Session, video_id: str) -> int:
        return int(
            db.scalar(select(func.count(VideoComment.id)).where(VideoComment.video_id == video_id))
            or 0
        )

    @staticmethod
    def _notify_safely(db: Session, action: Callable[[], object]) -> None:
        """Run a notification after the main change is committed.

        The reel, like or comment is already saved at this point, so a notification
        failure must never turn the request into an error.
        """
        try:
            action()
        except Exception:
            db.rollback()
            _logger.exception("Notification failed after the main change was saved.")

    def _notify_mentions(
        self,
        db: Session,
        actor: User,
        video: Video,
        text: str,
        explicit_usernames: list[str] | None = None,
        skip_user_ids: set[str] | None = None,
    ) -> list[str]:
        if video.audience == "Only Me":
            return []
        usernames = extract_mentions(text, explicit_usernames=explicit_usernames)
        if not usernames:
            return []
        recipients = list(
            db.scalars(
                select(User).where(func.lower(User.username).in_(usernames))
            ).all()
        )
        notified: list[str] = []
        skip = set(skip_user_ids or set())
        skip.add(actor.id)
        for recipient in recipients:
            if recipient.id in skip:
                continue
            notification_service.notify_video_tagged(
                db=db,
                tagger=actor,
                recipient=recipient,
                video=video,
            )
            notified.append(recipient.id)
        return notified

    def upload_video(
        self,
        db: Session,
        author: User,
        video_file: UploadFile,
        thumbnail_file: UploadFile | None,
        caption: str,
        category: str,
        audience: str,
        allow_comments: bool,
        allow_downloads: bool,
        allow_share: bool,
        location: str | None,
        music_title: str | None,
        snap_lens_name: str | None,
        tagged_usernames: str | None = None,
        music_id: str | None = None,
        music_volume: float | None = None,
        original_volume: float | None = None,
        edits: VideoEdits | None = None,
        overlay_file: UploadFile | None = None,
    ) -> VideoPostResponse:
        settings = get_settings()
        overlay_bytes = b""
        if overlay_file is not None and overlay_file.filename:
            overlay_bytes = overlay_file.file.read(MAX_OVERLAY_BYTES + 1)
            if overlay_bytes:
                check_overlay(overlay_bytes)
        track = None
        if music_id and music_id.strip():
            track = music_service.get_active(db, music_id.strip())
            if track is None:
                raise BadRequestError("That song is no longer available. Please pick another one.")
            # The reel shows the real song name, whatever the app sent.
            music_title = display_title(track)
        ext = safe_extension(video_file.filename, fallback=".mp4")
        if ext not in _ALLOWED_VIDEO_EXTS:
            raise BadRequestError(
                f"Unsupported video format '{ext}'. Allowed formats: {', '.join(sorted(_ALLOWED_VIDEO_EXTS))}"
            )

        video_id = str(uuid.uuid4())
        stage_dir = Path(tempfile.mkdtemp(prefix=f"tivoo_upload_{video_id}_"))
        raw_stage_path = stage_dir / f"raw{ext}"

        total_bytes = 0
        try:
            with raw_stage_path.open("wb") as out_f:
                while chunk := video_file.file.read(1024 * 1024):
                    total_bytes += len(chunk)
                    if total_bytes > settings.max_video_upload_bytes:
                        raise BadRequestError(
                            f"Video exceeds max upload limit of {settings.max_video_upload_mb} MB"
                        )
                    out_f.write(chunk)

            if total_bytes == 0:
                raise BadRequestError("Uploaded video file is empty")

            probe = transcoder_service.probe_video(raw_stage_path)

            raw_key = f"videos/{video_id}/raw{ext}"
            raw_url = storage_service.save_local_file(raw_stage_path, raw_key)

            thumb_key = ""
            thumb_url = None
            if thumbnail_file and thumbnail_file.filename:
                thumb_bytes = thumbnail_file.file.read()
                if thumb_bytes:
                    thumb_ext = safe_extension(thumbnail_file.filename, fallback=".jpg")
                    thumb_key = f"videos/{video_id}/thumb{thumb_ext}"
                    thumb_url = storage_service.save_bytes(
                        thumb_bytes,
                        thumb_key,
                        content_type=thumbnail_file.content_type or "image/jpeg",
                    )

            if not thumb_url:
                extracted_thumb = stage_dir / "thumb.jpg"
                if transcoder_service.extract_thumbnail(raw_stage_path, extracted_thumb):
                    thumb_key = f"videos/{video_id}/thumb.jpg"
                    thumb_url = storage_service.save_local_file(extracted_thumb, thumb_key)

            # Determine transcode staging source: local saved file or stage path kept for background job
            transcode_source = (
                storage_service.resolve_local_path(raw_key)
                if settings.storage_backend == "local"
                else raw_stage_path
            )

            status_value = "pending" if settings.enable_auto_transcode else "ready"
            video = Video(
                id=video_id,
                author_id=author.id,
                caption=caption.strip(),
                category=(category or "Entertainment").strip()[:64],
                hashtags=extract_hashtags(caption),
                audience=audience if audience in ("Public", "Followers Only", "Only Me") else "Public",
                allow_comments=allow_comments,
                allow_downloads=allow_downloads,
                allow_share=allow_share,
                location=location.strip()[:150] if location and location.strip() else None,
                music_title=music_title.strip()[:150] if music_title and music_title.strip() else None,
                snap_lens_name=snap_lens_name.strip()[:100] if snap_lens_name and snap_lens_name.strip() else None,
                storage_backend=settings.storage_backend,
                raw_storage_key=raw_key,
                video_storage_key=raw_key,
                video_url=raw_url,
                thumbnail_storage_key=thumb_key,
                thumbnail_url=thumb_url,
                duration_seconds=probe.duration_seconds,
                width=probe.width,
                height=probe.height,
                file_size_bytes=total_bytes,
                transcoding_status=status_value,
            )
            db.add(video)
            if track is not None:
                db.add(
                    VideoMusic(
                        video_id=video_id,
                        track_id=track.id,
                        music_volume=clamp_volume(music_volume, 0.8),
                        original_volume=clamp_volume(original_volume, 1.0),
                    )
                )
                track.uses_count = (track.uses_count or 0) + 1
            db.commit()
            db.refresh(video)

            explicit_tags = (
                [t.strip() for t in tagged_usernames.split(",") if t.strip()]
                if tagged_usernames
                else None
            )
            self._notify_safely(
                db,
                lambda: self._notify_mentions(
                    db=db,
                    actor=author,
                    video=video,
                    text=video.caption,
                    explicit_usernames=explicit_tags,
                ),
            )

            if settings.enable_auto_transcode:
                # If cloud storage is used, keep a copy outside temp dir cleaned by worker
                if settings.storage_backend != "local":
                    persistent_tmp = Path(tempfile.gettempdir()) / f"tivoo_job_{video_id}{ext}"
                    shutil.copy2(raw_stage_path, persistent_tmp)
                    transcode_source = persistent_tmp
                # Without a song, the creator's video-sound level (0 = muted) is applied here.
                own_volume = clamp_volume(original_volume, 1.0) if track is None else 1.0
                job_edits = edits
                if overlay_bytes:
                    # Kept outside the upload folder (removed below); the job deletes it.
                    overlay_path = Path(tempfile.gettempdir()) / f"tivoo_overlay_{video_id}.png"
                    overlay_path.write_bytes(overlay_bytes)
                    job_edits = replace(edits or VideoEdits(), overlay_path=overlay_path)
                transcoder_service.enqueue_transcode(video.id, transcode_source, own_volume, job_edits)

            return self._serialize_video(
                video, liked_video_ids=set(), followed_author_ids=set(), viewer_id=video.author_id
            )
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)

    def get_video_by_id(self, db: Session, video_id: str, viewer: User | None) -> VideoPostResponse:
        video = db.scalar(
            select(Video).options(joinedload(Video.author)).where(Video.id == video_id)
        )
        if not video:
            raise NotFoundError("Video not found")
        self._ensure_can_view(db, video, viewer)

        liked_ids, followed_ids = self._load_viewer_context(db, viewer, [video.id])
        like_counts, comment_counts = self._load_engagement_counts(db, [video.id])
        score = self._compute_algorithm_score(video, video.author_id in followed_ids)
        return self._serialize_video(
            video,
            liked_ids,
            followed_ids,
            score=score,
            like_counts=like_counts,
            comment_counts=comment_counts,
            viewer_id=viewer.id if viewer else None,
            downloads_on=settings_service.downloads_allowed_for(db, {video.author_id}),
        )

    def get_feed(
        self,
        db: Session,
        viewer: User | None,
        feed_type: str = "for_you",
        page: int = 1,
        page_size: int = 20,
        category: str | None = None,
        query_text: str | None = None,
        author_id: str | None = None,
        seed: str | None = None,
    ) -> FeedListResponse:
        followed_rows: list[str] = []
        if viewer:
            followed_rows = list(
                db.scalars(
                    select(Follow.following_id).where(
                        and_(Follow.follower_id == viewer.id, Follow.status == "following")
                    )
                ).all()
            )
        followed_set = set(followed_rows)

        stmt = select(Video).options(joinedload(Video.author))
        conditions = [Video.author.has(User.is_active.is_(True))]
        blocked = settings_service.blocked_ids(db, viewer.id if viewer else None)
        if blocked:
            conditions.append(Video.author_id.not_in(blocked))
        # Muted accounts leave the feeds, but their own profile still shows their posts.
        if not author_id and viewer:
            from app.services.profile_service import profile_service

            muted = profile_service.muted_ids(db, viewer.id)
            if muted:
                conditions.append(Video.author_id.not_in(muted))

        if author_id:
            target_author = db.get(User, author_id)
            is_owner = bool(viewer and viewer.id == author_id)
            if target_author and target_author.is_private and not is_owner and author_id not in followed_set:
                return FeedListResponse(
                    videos=[],
                    feedType=feed_type,
                    page=page,
                    pageSize=page_size,
                    total=0,
                    hasMore=False,
                )
            conditions.append(Video.author_id == author_id)
            if not is_owner:
                allowed = ["Public"] + (["Followers Only"] if author_id in followed_set else [])
                conditions.append(Video.audience.in_(allowed))
        elif feed_type == "following":
            if not viewer or not followed_set:
                return FeedListResponse(
                    videos=[],
                    feedType="following",
                    page=page,
                    pageSize=page_size,
                    total=0,
                    hasMore=False,
                )
            conditions.append(Video.author_id.in_(followed_set))
            conditions.append(Video.audience.in_(["Public", "Followers Only"]))
        else:
            public_author_filter = Video.author.has(User.is_private.is_(False))
            if viewer and followed_set:
                conditions.append(
                    or_(
                        and_(Video.audience == "Public", public_author_filter),
                        Video.author_id == viewer.id,
                        and_(
                            Video.author_id.in_(followed_set),
                            Video.audience.in_(["Public", "Followers Only"]),
                        ),
                    )
                )
            elif viewer:
                conditions.append(
                    or_(
                        and_(Video.audience == "Public", public_author_filter),
                        Video.author_id == viewer.id,
                    )
                )
            else:
                conditions.append(and_(Video.audience == "Public", public_author_filter))

        if category and category.strip().lower() not in ("all", "trending"):
            conditions.append(Video.category == category.strip())

        if query_text and query_text.strip():
            term = query_text.strip()
            creator_term = term.lstrip("@") or term
            conditions.append(
                or_(
                    Video.caption.icontains(term, autoescape=True),
                    Video.category.icontains(term, autoescape=True),
                    Video.author.has(
                        or_(
                            User.username.icontains(creator_term, autoescape=True),
                            User.name.icontains(creator_term, autoescape=True),
                        )
                    ),
                )
            )

        if conditions:
            stmt = stmt.where(and_(*conditions))

        candidates = list(db.scalars(stmt.order_by(Video.created_at.desc()).limit(300)).all())

        scored: list[tuple[float, Video]] = []
        for vid in candidates:
            if feed_type == "following" or author_id:
                score = float(vid.created_at.timestamp())
            else:
                score = self._rank_for_you(
                    vid, vid.author_id in followed_set, viewer.id if viewer else None, seed
                )
            scored.append((score, vid))

        if feed_type == "for_you" and not author_id:
            scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)
        else:
            scored.sort(key=lambda item: item[1].created_at, reverse=True)

        total = len(scored)
        start = (page - 1) * page_size
        end = start + page_size
        page_slice = scored[start:end]

        page_ids = [vid.id for _, vid in page_slice]
        liked_ids, _ = self._load_viewer_context(db, viewer, page_ids)
        like_counts, comment_counts = self._load_engagement_counts(db, page_ids)
        downloads_on = settings_service.downloads_allowed_for(
            db, {vid.author_id for _, vid in page_slice}
        )

        serialized = [
            self._serialize_video(
                vid,
                liked_ids,
                followed_set,
                score=score,
                like_counts=like_counts,
                comment_counts=comment_counts,
                viewer_id=viewer.id if viewer else None,
                downloads_on=downloads_on,
            )
            for score, vid in page_slice
        ]

        return FeedListResponse(
            videos=serialized,
            feedType=feed_type,
            page=page,
            pageSize=page_size,
            total=total,
            hasMore=end < total,
        )

    def toggle_like(self, db: Session, viewer: User, video_id: str) -> LikeToggleResponse:
        video = self._get_viewable_video(db, video_id, viewer)

        existing = db.scalar(
            select(VideoLike).where(
                and_(VideoLike.video_id == video.id, VideoLike.user_id == viewer.id)
            )
        )
        author = db.get(User, video.author_id)

        if existing:
            db.delete(existing)
            is_liked = False
        else:
            db.add(VideoLike(video_id=video.id, user_id=viewer.id))
            is_liked = True

        db.flush()
        actual_likes = int(
            db.scalar(select(func.count(VideoLike.id)).where(VideoLike.video_id == video.id)) or 0
        )
        video.likes_count = actual_likes
        if author:
            author_total = int(
                db.scalar(select(func.coalesce(func.sum(Video.likes_count), 0)).where(Video.author_id == author.id))
                or 0
            )
            author.likes_count = author_total

        db.commit()
        if is_liked:
            self._notify_safely(db, lambda: notification_service.notify_video_liked(db, viewer, video))
        return LikeToggleResponse(videoId=video.id, isLiked=is_liked, likesCount=actual_likes)

    def record_view(self, db: Session, video_id: str) -> dict[str, int | str]:
        video = db.get(Video, video_id)
        if not video:
            raise NotFoundError("Video not found")
        video.views_count += 1
        author = db.get(User, video.author_id)
        if author:
            author.total_views += 1
        db.commit()
        return {"videoId": video.id, "viewsCount": video.views_count}

    def list_comments(self, db: Session, video_id: str, viewer: User | None) -> CommentListResponse:
        video = self._get_viewable_video(db, video_id, viewer)

        blocked = settings_service.blocked_ids(db, viewer.id if viewer else None)
        rows = list(
            db.scalars(
                select(VideoComment)
                .options(joinedload(VideoComment.author))
                .where(VideoComment.video_id == video.id, VideoComment.user_id.not_in(blocked))
                .order_by(VideoComment.created_at.desc())
            ).all()
        )
        liked_comment_ids: set[str] = set()
        if viewer and rows:
            cids = [r.id for r in rows]
            liked_comment_ids = set(
                db.scalars(
                    select(CommentLike.comment_id).where(
                        and_(CommentLike.user_id == viewer.id, CommentLike.comment_id.in_(cids))
                    )
                ).all()
            )

        items = [
            CommentResponse(
                id=c.id,
                videoId=c.video_id,
                userId=c.user_id,
                authorName=c.author.username if c.author else "creator",
                authorFullName=c.author.name if c.author else "Tivoo Creator",
                authorAvatar=c.author.avatar_url if c.author else "",
                text=c.text,
                createdAt=c.created_at,
                likes=c.likes_count,
                isLiked=c.id in liked_comment_ids,
                isMine=bool(viewer and c.user_id == viewer.id),
                parentCommentId=c.parent_comment_id,
            )
            for c in rows
        ]
        return CommentListResponse(comments=items, total=len(items))

    def add_comment(
        self,
        db: Session,
        viewer: User,
        video_id: str,
        payload: CommentCreateRequest,
    ) -> CommentResponse:
        video = self._get_viewable_video(db, video_id, viewer)
        if not video.allow_comments:
            raise ForbiddenError("Comments are disabled for this video")

        if payload.parentCommentId:
            parent = db.get(VideoComment, payload.parentCommentId)
            if not parent or parent.video_id != video.id:
                raise NotFoundError("Parent comment not found")

        comment = VideoComment(
            video_id=video.id,
            user_id=viewer.id,
            parent_comment_id=payload.parentCommentId,
            text=payload.text,
        )
        db.add(comment)
        db.flush()
        video.comments_count = self._count_comments(db, video.id)
        db.commit()
        db.refresh(comment)
        response = CommentResponse(
            id=comment.id,
            videoId=comment.video_id,
            userId=viewer.id,
            authorName=viewer.username,
            authorFullName=viewer.name,
            authorAvatar=viewer.avatar_url,
            text=comment.text,
            createdAt=comment.created_at,
            likes=0,
            isLiked=False,
            isMine=True,
            parentCommentId=comment.parent_comment_id,
        )
        self._notify_safely(
            db,
            lambda: notification_service.notify_video_commented(
                db, viewer, video, response.text, response.id
            ),
        )
        self._notify_safely(
            db,
            lambda: self._notify_mentions(
                db=db,
                actor=viewer,
                video=video,
                text=response.text,
                skip_user_ids={video.author_id},
            ),
        )
        return response

    def delete_comment(self, db: Session, viewer: User, comment_id: str) -> dict[str, str]:
        comment = db.get(VideoComment, comment_id)
        if not comment:
            raise NotFoundError("Comment not found")
        video = db.get(Video, comment.video_id)
        if comment.user_id != viewer.id and (not video or video.author_id != viewer.id):
            raise ForbiddenError("You can only delete your own comments")

        # Replies are removed with their parent (ON DELETE CASCADE), so recount.
        db.delete(comment)
        db.flush()
        if video:
            video.comments_count = self._count_comments(db, video.id)
        db.commit()
        return {"message": "Comment deleted"}

    def toggle_comment_like(self, db: Session, viewer: User, comment_id: str) -> dict[str, object]:
        comment = db.get(VideoComment, comment_id)
        if not comment:
            raise NotFoundError("Comment not found")
        self._get_viewable_video(db, comment.video_id, viewer)

        existing = db.scalar(
            select(CommentLike).where(
                and_(CommentLike.comment_id == comment.id, CommentLike.user_id == viewer.id)
            )
        )
        if existing:
            db.delete(existing)
            comment.likes_count = max(0, comment.likes_count - 1)
            is_liked = False
        else:
            db.add(CommentLike(comment_id=comment.id, user_id=viewer.id))
            comment.likes_count += 1
            is_liked = True

        db.commit()
        return {"commentId": comment.id, "isLiked": is_liked, "likesCount": comment.likes_count}

    def delete_video(self, db: Session, viewer: User, video_id: str) -> dict[str, str]:
        video = db.get(Video, video_id)
        if not video:
            raise NotFoundError("Video not found")
        if video.author_id != viewer.id:
            raise ForbiddenError("You can only delete your own videos")

        storage_service.delete_key(video.raw_storage_key)
        storage_service.delete_key(video.video_storage_key)
        storage_service.delete_key(video.thumbnail_storage_key)
        storage_service.delete_prefix(video.hls_storage_prefix)
        storage_service.delete_prefix(f"videos/{video.id}")

        db.delete(video)
        db.commit()
        from app.services import media_access

        media_access.forget(video_id)
        return {"message": "Video deleted"}


feed_service = FeedService()

