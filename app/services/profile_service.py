from __future__ import annotations
from datetime import date
import io
import re
import uuid

from PIL import Image, UnidentifiedImageError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.security import utc_now
from app.models.user import Follow, User
from app.models.video import Video
from app.modules.notifications_fcm.service import notification_service
from app.schemas.profile import (
    FollowListResponse,
    FollowRelationshipResponse,
    UpdateProfileRequest,
    UsernameAvailabilityResponse,
    UserProfileResponse,
)
from app.services.presence_service import presence_service
from app.services.settings_service import settings_service
from app.services.storage_service import storage_service
from app.utils.helpers import format_compact_count, normalize_username
from app.modules.wallet_gifts.levels import gifter_level

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._]{3,50}$")


class ProfileService:
    """Profile management, media avatars, and persistent MySQL follow relationships."""

    def _extract_storage_key(self, url: str) -> str | None:
        raw = (url or "").strip()
        if not raw:
            return None
        if raw.startswith("/media/"):
            return raw.removeprefix("/media/").lstrip("/")
        if "/media/" in raw:
            return raw.split("/media/", 1)[1].lstrip("/")
        return None

    def _delete_old_media(self, url: str) -> None:
        key = self._extract_storage_key(url)
        if not key:
            return
        try:
            storage_service.delete_key(key)
        except Exception:
            pass

    def resolve_follow_status(self, db: Session, viewer_id: str | None, target_id: str) -> tuple[str, bool, Follow | None]:
        """Return (status_label, they_follow_me, outgoing_follow_row)."""
        if not viewer_id or viewer_id == target_id:
            return "notFollowing", False, None

        outgoing = db.scalar(
            select(Follow).where(
                and_(Follow.follower_id == viewer_id, Follow.following_id == target_id)
            )
        )
        incoming = db.scalar(
            select(Follow).where(
                and_(Follow.follower_id == target_id, Follow.following_id == viewer_id)
            )
        )
        they_follow_me = incoming is not None and incoming.status == "following"

        if not outgoing:
            return "notFollowing", they_follow_me, None
        if outgoing.status == "blocked":
            return "blocked", False, outgoing
        if outgoing.status == "requested":
            return "requested", they_follow_me, outgoing
        if outgoing.status == "following":
            return ("mutual" if they_follow_me else "following"), they_follow_me, outgoing
        return "notFollowing", they_follow_me, outgoing

    def _compute_follow_counts(self, db: Session, user_id: str) -> tuple[int, int]:
        """Calculate authoritative (followers_count, following_count) from follows (status='following')."""
        followers_count = int(
            db.scalar(
                select(func.count(Follow.id)).where(
                    and_(Follow.following_id == user_id, Follow.status == "following")
                )
            )
            or 0
        )
        following_count = int(
            db.scalar(
                select(func.count(Follow.id)).where(
                    and_(Follow.follower_id == user_id, Follow.status == "following")
                )
            )
            or 0
        )
        return followers_count, following_count

    def _compute_follower_counts_bulk(self, db: Session, user_ids: list[str]) -> dict[str, int]:
        if not user_ids:
            return {}
        rows = db.execute(
            select(Follow.following_id, func.count(Follow.id))
            .where(and_(Follow.following_id.in_(user_ids), Follow.status == "following"))
            .group_by(Follow.following_id)
        ).all()
        return {uid: int(cnt or 0) for uid, cnt in rows}

    def sync_follow_counts(self, db: Session, *users: User) -> None:
        """Reconcile stored counters on User rows against follows (status='following')."""
        seen: set[str] = set()
        for user in users:
            if not user or user.id in seen:
                continue
            seen.add(user.id)
            followers_count, following_count = self._compute_follow_counts(db, user.id)
            user.followers_count = followers_count
            user.following_count = following_count

    def serialize_profile(
        self,
        db: Session,
        user: User,
        viewer_id: str | None = None,
        include_private_contact: bool = False,
    ) -> UserProfileResponse:
        follow_status, _, outgoing = self.resolve_follow_status(db, viewer_id, user.id)
        is_owner = viewer_id == user.id or include_private_contact
        seen = None if is_owner else presence_service.status_for(db, viewer_id, user.id)
        posts_count = db.scalar(select(func.count(Video.id)).where(Video.author_id == user.id)) or 0
        followers_count, following_count = self._compute_follow_counts(db, user.id)
        return UserProfileResponse(
            id=user.id,
            name=user.name,
            username=user.username,
            bio=user.bio,
            aboutMe=user.about_me,
            links=list(user.links or []),
            gender=user.gender or "",
            dateOfBirth=user.date_of_birth,
            category=user.category or "",
            avatarUrl=user.avatar_url,
            coverBackgroundUrl=user.cover_background_url,
            email=(user.email or "") if is_owner else "",
            phoneNumber=(user.phone_number or "") if is_owner else "",
            roles=list(user.roles or ["Creator"]),
            isVerified=user.is_verified,
            gifterLevel=gifter_level(db, user),
            isEmailVerified=user.is_email_verified,
            isPhoneVerified=user.is_phone_verified,
            isPrivate=user.is_private,
            isOnline=is_owner or presence_service.is_active_now(seen),
            lastActiveAt=seen,
            postsCount=int(posts_count),
            followingCount=following_count,
            followersCount=format_compact_count(followers_count),
            followersCountNum=followers_count,
            likesCount=format_compact_count(user.likes_count),
            likesCountNum=user.likes_count,
            liveStreamsCount=user.live_streams_count,
            totalViews=format_compact_count(user.total_views),
            followStatus=follow_status,
            isCloseFriend=bool(outgoing and outgoing.is_close_friend),
            isMuted=bool(outgoing and outgoing.is_muted),
            createdAt=user.created_at,
        )

    def check_username_availability(
        self,
        db: Session,
        username: str,
        viewer_id: str | None = None,
    ) -> UsernameAvailabilityResponse:
        normalized = normalize_username(username)
        if len(normalized) < 3 or not _USERNAME_RE.match(normalized):
            return UsernameAvailabilityResponse(
                username=normalized,
                available=False,
                message="Use 3-50 letters, numbers, dots (.) or underscores (_).",
            )

        stmt = select(User.id).where(User.username == normalized)
        if viewer_id:
            stmt = stmt.where(User.id != viewer_id)
        existing_id = db.scalar(stmt)
        if existing_id is not None:
            return UsernameAvailabilityResponse(
                username=normalized,
                available=False,
                message="Username is already taken",
            )
        return UsernameAvailabilityResponse(
            username=normalized,
            available=True,
            message="Username is available",
        )

    def get_profile_by_id_or_username(
        self, db: Session, identifier: str, viewer_id: str | None = None
    ) -> User:
        user = db.scalar(
            select(User).where(
                or_(User.id == identifier, User.username == normalize_username(identifier))
            )
        )
        if not user or not user.is_active:
            raise NotFoundError("User profile not found")
        if viewer_id and self._has_blocked(db, user.id, viewer_id):
            raise NotFoundError("User profile not found")
        return user

    def _has_blocked(self, db: Session, blocker_id: str, blocked_id: str) -> bool:
        return (
            db.scalar(
                select(Follow.id).where(
                    and_(
                        Follow.follower_id == blocker_id,
                        Follow.following_id == blocked_id,
                        Follow.status == "blocked",
                    )
                )
            )
            is not None
        )

    def block_user(self, db: Session, current_user: User, target_user_id: str) -> FollowRelationshipResponse:
        """Block a user: both follows end and neither side sees or contacts the other."""
        if current_user.id == target_user_id:
            raise BadRequestError("You cannot block yourself")
        target = db.get(User, target_user_id)
        if not target:
            raise NotFoundError("Target user not found")

        rows = {
            row.follower_id: row
            for row in db.scalars(
                select(Follow).where(
                    or_(
                        and_(Follow.follower_id == current_user.id, Follow.following_id == target.id),
                        and_(Follow.follower_id == target.id, Follow.following_id == current_user.id),
                    )
                )
            ).all()
        }
        mine = rows.get(current_user.id)
        if mine is None:
            mine = Follow(follower_id=current_user.id, following_id=target.id)
            db.add(mine)
        mine.status = "blocked"
        mine.requested_at = None
        mine.followed_at = None
        theirs = rows.get(target.id)
        if theirs is not None and theirs.status != "blocked":
            db.delete(theirs)

        db.flush()
        self.sync_follow_counts(db, current_user, target)
        db.commit()
        return self._build_relationship_response(db, current_user.id, target)

    def unblock_user(self, db: Session, current_user: User, target_user_id: str) -> FollowRelationshipResponse:
        target = db.get(User, target_user_id)
        if not target:
            raise NotFoundError("Target user not found")
        row = db.scalar(
            select(Follow).where(
                and_(
                    Follow.follower_id == current_user.id,
                    Follow.following_id == target.id,
                    Follow.status == "blocked",
                )
            )
        )
        if row:
            db.delete(row)
            db.commit()
        return self._build_relationship_response(db, current_user.id, target)

    def list_blocked(self, db: Session, current_user: User) -> FollowListResponse:
        ids = db.scalars(
            select(Follow.following_id)
            .where(and_(Follow.follower_id == current_user.id, Follow.status == "blocked"))
            .order_by(Follow.created_at.desc())
        ).all()
        users = self._load_users_map(db, list(ids))
        items = [
            self._build_relationship_response(db, current_user.id, users[uid]) for uid in ids if uid in users
        ]
        return FollowListResponse(items=items, total=len(items))

    def _following_row(self, db: Session, current_user: User, target_user_id: str) -> tuple[Follow, User]:
        """My accepted follow of them; Close Friends and Mute are kept on it."""
        target = db.get(User, target_user_id)
        if target is None or not target.is_active:
            raise NotFoundError("User not found")
        row = db.scalar(
            select(Follow).where(
                and_(Follow.follower_id == current_user.id, Follow.following_id == target.id)
            )
        )
        if row is None or row.status != "following":
            raise BadRequestError("Follow them first")
        return row, target

    def set_close_friend(
        self, db: Session, current_user: User, target_user_id: str, enabled: bool
    ) -> FollowRelationshipResponse:
        row, target = self._following_row(db, current_user, target_user_id)
        row.is_close_friend = enabled
        db.commit()
        return self._build_relationship_response(db, current_user.id, target)

    def set_muted(
        self, db: Session, current_user: User, target_user_id: str, enabled: bool
    ) -> FollowRelationshipResponse:
        """Muted: their posts leave my feed and I'm not alerted when they go live."""
        row, target = self._following_row(db, current_user, target_user_id)
        row.is_muted = enabled
        db.commit()
        return self._build_relationship_response(db, current_user.id, target)

    def list_close_friends(self, db: Session, current_user: User) -> FollowListResponse:
        ids = db.scalars(
            select(Follow.following_id)
            .where(
                and_(
                    Follow.follower_id == current_user.id,
                    Follow.status == "following",
                    Follow.is_close_friend.is_(True),
                )
            )
            .order_by(Follow.created_at.desc())
        ).all()
        users = self._load_users_map(db, list(ids))
        items = [
            self._build_relationship_response(db, current_user.id, users[uid])
            for uid in ids
            if uid in users and users[uid].is_active
        ]
        return FollowListResponse(items=items, total=len(items))

    @staticmethod
    def muted_ids(db: Session, viewer_id: str | None) -> set[str]:
        """Accounts the viewer muted."""
        if not viewer_id:
            return set()
        return set(
            db.scalars(
                select(Follow.following_id).where(
                    and_(
                        Follow.follower_id == viewer_id,
                        Follow.status == "following",
                        Follow.is_muted.is_(True),
                    )
                )
            ).all()
        )

    def update_profile(self, db: Session, user: User, payload: UpdateProfileRequest) -> UserProfileResponse:
        if payload.username is not None:
            normalized = normalize_username(payload.username)
            if len(normalized) < 3 or not _USERNAME_RE.match(normalized):
                raise BadRequestError("Username must be 3-50 valid characters")
            existing = db.scalar(
                select(User).where(and_(User.username == normalized, User.id != user.id))
            )
            if existing:
                raise ConflictError("Username is already taken")
            user.username = normalized

        if payload.name is not None:
            user.name = payload.name.strip()
        if payload.bio is not None:
            user.bio = payload.bio.strip()
        if payload.aboutMe is not None:
            user.about_me = payload.aboutMe.strip()
        if payload.links is not None:
            cleaned_links: list[str] = []
            for raw in payload.links:
                item = raw.strip()
                if not item:
                    continue
                if not item.startswith(("http://", "https://")):
                    item = f"https://{item}"
                cleaned_links.append(item[:300])
                if len(cleaned_links) >= 5:
                    break
            user.links = cleaned_links
        if payload.gender is not None:
            user.gender = payload.gender.strip()[:32]
        if payload.dateOfBirth is not None:
            if payload.dateOfBirth == "":
                user.date_of_birth = None
            else:
                parsed_dob = date.fromisoformat(payload.dateOfBirth)
                if parsed_dob > utc_now().date():
                    raise BadRequestError("Date of birth cannot be in the future")
                user.date_of_birth = parsed_dob
        if payload.category is not None:
            user.category = payload.category.strip()[:64]
        if payload.roles is not None:
            user.roles = [r.strip() for r in payload.roles if r.strip()][:5] or ["Creator"]
        if payload.isPrivate is not None:
            user.is_private = payload.isPrivate
        if payload.isOnline is not None:
            user.is_online = payload.isOnline

        db.commit()
        db.refresh(user)
        return self.serialize_profile(db, user, viewer_id=user.id, include_private_contact=True)

    def update_profile_image(
        self,
        db: Session,
        user: User,
        raw_bytes: bytes,
        kind: str,
    ) -> UserProfileResponse:
        """Validate, resize, and upload avatar or cover photo cleanly."""
        settings = get_settings()
        if len(raw_bytes) == 0:
            raise BadRequestError("Uploaded image file is empty")
        if len(raw_bytes) > settings.max_image_upload_bytes:
            raise BadRequestError(f"Image exceeds max size of {settings.max_image_upload_mb} MB")

        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                rgb = img.convert("RGB")
                max_side = 512 if kind == "avatar" else 1440
                rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=88, optimize=True)
                optimized_bytes = buf.getvalue()
        except (UnidentifiedImageError, OSError) as exc:
            raise BadRequestError("Unsupported or corrupted image file") from exc

        key = f"profiles/{user.id}/{kind}_{uuid.uuid4().hex[:12]}.jpg"
        public_url = storage_service.save_bytes(optimized_bytes, key, content_type="image/jpeg")

        old_url = user.avatar_url if kind == "avatar" else user.cover_background_url
        if kind == "avatar":
            user.avatar_url = public_url
        else:
            user.cover_background_url = public_url

        db.commit()
        db.refresh(user)
        self._delete_old_media(old_url)
        return self.serialize_profile(db, user, viewer_id=user.id, include_private_contact=True)

    def delete_profile_image(self, db: Session, user: User, kind: str) -> UserProfileResponse:
        """Clear avatar or cover URL on the user record and delete any local/remote file."""
        old_url = user.avatar_url if kind == "avatar" else user.cover_background_url
        if kind == "avatar":
            user.avatar_url = ""
        else:
            user.cover_background_url = ""

        db.commit()
        db.refresh(user)
        self._delete_old_media(old_url)
        return self.serialize_profile(db, user, viewer_id=user.id, include_private_contact=True)

    def search_profiles(self, db: Session, query_text: str, viewer_id: str | None, limit: int = 20) -> list[UserProfileResponse]:
        term = f"%{query_text.strip()}%"
        conditions = [
            User.is_active.is_(True),
            or_(User.username.ilike(term), User.name.ilike(term)),
        ]
        if viewer_id:
            hidden = settings_service.blocked_ids(db, viewer_id) | {viewer_id}
            conditions.append(User.id.not_in(hidden))
        rows = db.scalars(
            select(User)
            .where(and_(*conditions))
            .order_by(User.followers_count.desc())
            .limit(limit)
        ).all()
        return [self.serialize_profile(db, u, viewer_id=viewer_id) for u in rows]

    def follow_user(self, db: Session, current_user: User, target_user_id: str) -> FollowRelationshipResponse:
        if current_user.id == target_user_id:
            raise BadRequestError("You cannot follow yourself")

        target = db.get(User, target_user_id)
        if not target or not target.is_active:
            raise NotFoundError("Target user not found")

        blocked_by_target = db.scalar(
            select(Follow).where(
                and_(
                    Follow.follower_id == target.id,
                    Follow.following_id == current_user.id,
                    Follow.status == "blocked",
                )
            )
        )
        if blocked_by_target:
            raise ForbiddenError("Unable to follow this user")

        row = db.scalar(
            select(Follow).where(
                and_(Follow.follower_id == current_user.id, Follow.following_id == target.id)
            )
        )

        now = utc_now()
        if row:
            if row.status == "following":
                return self._build_relationship_response(db, current_user.id, target)
            if row.status == "requested":
                return self._build_relationship_response(db, current_user.id, target)

        new_status = "requested" if target.is_private else "following"
        prior_status = row.status if row else None
        if row is None:
            row = Follow(
                follower_id=current_user.id,
                following_id=target.id,
                status=new_status,
                requested_at=now if new_status == "requested" else None,
                followed_at=now if new_status == "following" else None,
            )
            db.add(row)
        else:
            row.status = new_status
            row.requested_at = now if new_status == "requested" else None
            row.followed_at = now if new_status == "following" else None

        db.flush()
        self.sync_follow_counts(db, current_user, target)
        db.commit()
        db.refresh(target)

        if prior_status != new_status:
            if new_status == "following":
                notification_service.notify_new_follower(db, current_user, target.id)
            elif new_status == "requested":
                notification_service.notify_follow_request(db, current_user, target.id)

        return self._build_relationship_response(db, current_user.id, target)

    def unfollow_user(self, db: Session, current_user: User, target_user_id: str) -> FollowRelationshipResponse:
        target = db.get(User, target_user_id)
        if not target or not target.is_active:
            raise NotFoundError("Target user not found")

        row = db.scalar(
            select(Follow).where(
                and_(Follow.follower_id == current_user.id, Follow.following_id == target.id)
            )
        )
        if row and row.status != "blocked":
            db.delete(row)
            db.flush()
            self.sync_follow_counts(db, current_user, target)
            db.commit()
            db.refresh(target)

        return self._build_relationship_response(db, current_user.id, target)

    def accept_follow_request(self, db: Session, current_user: User, requester_id: str) -> FollowRelationshipResponse:
        requester = db.get(User, requester_id)
        if not requester or not requester.is_active:
            raise NotFoundError("Requester user not found")

        row = db.scalar(
            select(Follow).where(
                and_(
                    Follow.follower_id == requester.id,
                    Follow.following_id == current_user.id,
                    Follow.status == "requested",
                )
            )
        )
        if not row:
            raise NotFoundError("No pending follow request from this user")

        row.status = "following"
        row.followed_at = utc_now()
        db.flush()
        self.sync_follow_counts(db, requester, current_user)
        db.commit()
        notification_service.notify_follow_request_accepted(db, current_user, requester.id)
        return self._build_relationship_response(db, current_user.id, requester)

    def decline_follow_request(self, db: Session, current_user: User, requester_id: str) -> FollowRelationshipResponse:
        requester = db.get(User, requester_id)
        if not requester or not requester.is_active:
            raise NotFoundError("Requester user not found")

        row = db.scalar(
            select(Follow).where(
                and_(
                    Follow.follower_id == requester.id,
                    Follow.following_id == current_user.id,
                    Follow.status == "requested",
                )
            )
        )
        if not row:
            raise NotFoundError("No pending follow request from this user")

        db.delete(row)
        db.commit()
        return self._build_relationship_response(db, current_user.id, requester)

    def remove_follower(self, db: Session, current_user: User, follower_id: str) -> FollowRelationshipResponse:
        follower = db.get(User, follower_id)
        if not follower or not follower.is_active:
            raise NotFoundError("Follower user not found")

        row = db.scalar(
            select(Follow).where(
                and_(
                    Follow.follower_id == follower.id,
                    Follow.following_id == current_user.id,
                    Follow.status == "following",
                )
            )
        )
        if not row:
            raise NotFoundError("This user is not following you")

        db.delete(row)
        db.flush()
        self.sync_follow_counts(db, follower, current_user)
        db.commit()
        db.refresh(follower)
        return self._build_relationship_response(db, current_user.id, follower)

    def _ensure_can_see_lists(self, db: Session, target: User, viewer_id: str | None) -> None:
        """A private account's followers and following lists are only for its approved
        followers (and the owner). Everyone else sees just the counts on the profile."""
        if not target.is_private or viewer_id == target.id:
            return
        if viewer_id:
            row = db.scalar(
                select(Follow).where(
                    and_(Follow.follower_id == viewer_id, Follow.following_id == target.id)
                )
            )
            if row is not None and row.status == "following":
                return
        raise ForbiddenError("This account is private")

    def list_followers(self, db: Session, target_user_id: str, viewer_id: str | None) -> FollowListResponse:
        target = db.get(User, target_user_id)
        if not target or not target.is_active:
            raise NotFoundError("User not found")
        self._ensure_can_see_lists(db, target, viewer_id)

        rows = db.scalars(
            select(Follow)
            .where(and_(Follow.following_id == target.id, Follow.status == "following"))
            .order_by(Follow.followed_at.desc())
        ).all()
        user_ids = [r.follower_id for r in rows]
        users_by_id = self._load_users_map(db, user_ids)
        items = [
            self._build_relationship_response(db, viewer_id, users_by_id[uid])
            for uid in user_ids
            if uid in users_by_id
        ]
        return FollowListResponse(items=items, total=len(items))

    def list_following(self, db: Session, target_user_id: str, viewer_id: str | None) -> FollowListResponse:
        target = db.get(User, target_user_id)
        if not target or not target.is_active:
            raise NotFoundError("User not found")
        self._ensure_can_see_lists(db, target, viewer_id)

        rows = db.scalars(
            select(Follow)
            .where(and_(Follow.follower_id == target.id, Follow.status == "following"))
            .order_by(Follow.followed_at.desc())
        ).all()
        user_ids = [r.following_id for r in rows]
        users_by_id = self._load_users_map(db, user_ids)
        items = [
            self._build_relationship_response(db, viewer_id, users_by_id[uid])
            for uid in user_ids
            if uid in users_by_id
        ]
        return FollowListResponse(items=items, total=len(items))

    def list_pending_requests(self, db: Session, current_user: User) -> FollowListResponse:
        rows = db.scalars(
            select(Follow)
            .where(and_(Follow.following_id == current_user.id, Follow.status == "requested"))
            .order_by(Follow.requested_at.desc())
        ).all()
        user_ids = [r.follower_id for r in rows]
        users_by_id = self._load_users_map(db, user_ids)
        follower_counts = self._compute_follower_counts_bulk(db, user_ids)
        items = [
            FollowRelationshipResponse(
                userId=users_by_id[uid].id,
                userName=users_by_id[uid].username,
                userFullName=users_by_id[uid].name,
                userAvatar=users_by_id[uid].avatar_url,
                status="requested",
                theyFollowMe=False,
                isMutual=False,
                followerCount=follower_counts.get(uid, 0),
                requestedAt=next((r.requested_at for r in rows if r.follower_id == uid), None),
            )
            for uid in user_ids
            if uid in users_by_id
        ]
        return FollowListResponse(items=items, total=len(items))

    def _load_users_map(self, db: Session, user_ids: list[str]) -> dict[str, User]:
        if not user_ids:
            return {}
        users = db.scalars(select(User).where(User.id.in_(user_ids))).all()
        return {u.id: u for u in users}

    def _build_relationship_response(
        self,
        db: Session,
        viewer_id: str | None,
        target: User,
    ) -> FollowRelationshipResponse:
        status_str, they_follow_me, outgoing = self.resolve_follow_status(db, viewer_id, target.id)
        target_followers_count, _ = self._compute_follow_counts(db, target.id)
        return FollowRelationshipResponse(
            userId=target.id,
            userName=target.username,
            userFullName=target.name,
            userAvatar=target.avatar_url,
            status=status_str,  # type: ignore[arg-type]
            theyFollowMe=they_follow_me,
            isMutual=status_str == "mutual",
            followerCount=target_followers_count,
            isCloseFriend=outgoing.is_close_friend if outgoing else False,
            isMuted=outgoing.is_muted if outgoing else False,
            requestedAt=outgoing.requested_at if outgoing else None,
            followedAt=outgoing.followed_at if outgoing else None,
        )


profile_service = ProfileService()

