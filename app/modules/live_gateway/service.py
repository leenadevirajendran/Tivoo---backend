from __future__ import annotations
from datetime import datetime, timedelta
import hmac
import secrets

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.security import utc_now, verify_secret_value
from app.models.user import Follow, User
from app.modules.chat_realtime.models import LiveChatMessage
from app.modules.live_gateway import livekit_admin
from app.modules.party_rooms.models import PartyRoom
from app.modules.live_gateway.media_tokens import (
    build_rtmp_urls,
    generate_stream_key,
    issue_rtc_credentials,
)
from app.modules.live_gateway.models import LiveParticipant, LiveRoom, LiveRoomBan, LiveRoomMute
from app.modules.live_gateway.schemas import (
    CreateLiveRoomRequest,
    LiveRoomCreatedResponse,
    LiveRoomListResponse,
    LiveRoomResponse,
    LiveRoomSettingsResponse,
    LiveRoomSettingsUpdate,
    LiveSummaryResponse,
    LiveMuteResponse,
    LiveViewerListResponse,
    LiveViewerResponse,
    PinLiveMessageResponse,
    RtcTokenResponse,
)
from app.modules.notifications_fcm.service import notification_service
from app.modules.wallet_gifts.models import GiftTransaction
from app.realtime.connection_manager import realtime_hub
from app.services.settings_service import settings_service
from app.modules.wallet_gifts.levels import gifter_level
from app.modules.live_recordings.service import live_recording_service


class LiveGatewayService:
    """Manages live stream rooms, stream keys, RTC tokens, and active viewer counts in MySQL."""

    @staticmethod
    def _serialize_room(room: LiveRoom, pk_battle_id: str | None = None) -> LiveRoomResponse:
        host = room.host
        return LiveRoomResponse(
            pkBattleId=pk_battle_id,
            id=room.id,
            roomKey=room.room_key,
            hostId=room.host_id,
            hostName=host.name if host else "Creator",
            hostUsername=host.username if host else "creator",
            hostAvatar=host.avatar_url if host else "",
            hostVerified=bool(host.is_verified) if host else False,
            hostGifterLevel=gifter_level(None, host),
            title=room.title,
            category=room.category,
            coverUrl=room.cover_url,
            provider=room.provider,
            status=room.status,
            streamKeyMasked=room.stream_key_masked,
            rtmpIngestUrl=room.rtmp_ingest_url,
            playbackHlsUrl=room.playback_hls_url,
            allowChat=room.allow_chat,
            allowGifts=room.allow_gifts,
            allowPk=room.allow_pk,
            activeFilter=room.active_filter or "none",
            viewerCount=room.viewer_count,
            peakViewers=room.peak_viewers,
            likesCount=room.likes_count,
            totalGiftsDiamonds=room.total_gifts_diamonds,
            startedAt=room.started_at,
            endedAt=room.ended_at,
            createdAt=room.created_at,
        )

    def create_room(
        self,
        db: Session,
        host: User,
        payload: CreateLiveRoomRequest,
    ) -> LiveRoomCreatedResponse:
        settings = get_settings()
        provider = payload.provider or settings.live_media_provider
        room_key = f"live_{secrets.token_hex(8)}"
        key_bundle = generate_stream_key()
        rtmp_ingest_url, playback_hls_url, publish_url = build_rtmp_urls(
            room_key, key_bundle.raw_key
        )

        room = LiveRoom(
            host_id=host.id,
            room_key=room_key,
            title=payload.title.strip(),
            category=payload.category.strip() or "Entertainment",
            cover_url=payload.coverUrl.strip(),
            provider=provider,
            status="scheduled",
            stream_key_hash=key_bundle.digest,
            stream_key_masked=key_bundle.masked_key,
            rtmp_ingest_url=rtmp_ingest_url,
            playback_hls_url=playback_hls_url,
            allow_chat=payload.allowChat,
            allow_gifts=payload.allowGifts,
            allow_pk=payload.allowPk,
        )
        db.add(room)
        db.flush()
        if payload.saveRecording:
            live_recording_service.request(db, room)
        db.commit()
        db.refresh(room)

        host_participant = LiveParticipant(
            room_id=room.id,
            user_id=host.id,
            role="host",
            is_active=True,
        )
        db.add(host_participant)
        db.commit()

        base = self._serialize_room(room)
        return LiveRoomCreatedResponse(
            **base.model_dump(),
            streamKey=key_bundle.raw_key,
            rtmpPublishUrl=publish_url or f"{rtmp_ingest_url}/{key_bundle.raw_key}",
        )

    def rotate_stream_key(self, db: Session, host: User, room_id: str) -> LiveRoomCreatedResponse:
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("Cannot rotate key for an ended live room")
        key_bundle = generate_stream_key()
        rtmp_ingest_url, playback_hls_url, publish_url = build_rtmp_urls(
            room.room_key, key_bundle.raw_key
        )
        room.stream_key_hash = key_bundle.digest
        room.stream_key_masked = key_bundle.masked_key
        room.rtmp_ingest_url = rtmp_ingest_url
        room.playback_hls_url = playback_hls_url
        db.commit()
        db.refresh(room)

        base = self._serialize_room(room)
        return LiveRoomCreatedResponse(
            **base.model_dump(),
            streamKey=key_bundle.raw_key,
            rtmpPublishUrl=publish_url or f"{rtmp_ingest_url}/{key_bundle.raw_key}",
        )

    def start_room(self, db: Session, host: User, room_id: str) -> LiveRoomResponse:
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("Live room has already ended")
        if room.status != "live":
            now = utc_now()
            room.status = "live"
            room.started_at = now
            room.last_heartbeat_at = now
            host.live_streams_count += 1
            db.commit()
            db.refresh(room)
            notification_service.notify_followers_live_started(
                db=db,
                host_user=host,
                room_id=room.id,
                room_title=room.title,
            )
            realtime_hub.broadcast_room_sync(
                room.id,
                "room_started",
                {"roomId": room.id, "startedAt": room.started_at.isoformat() if room.started_at else None},
            )
            self._announce_live_list(room.id, "live")
            if room.provider == "livekit":
                live_recording_service.on_room_started(db, room)
        return self._serialize_room(room)

    def _after_room_ended(self, db: Session, room_id: str) -> None:
        """After an end is saved: a PK battle in this live is lost by its host, and every
        open app refreshes its Live list."""
        from app.modules.pk_battle.service import pk_battle_service

        from app.modules.party_rooms.service import party_room_service

        try:
            pk_battle_service.forfeit_for_room(db, room_id)
        except Exception:
            db.rollback()
        try:
            party_room_service.on_room_ended(db, room_id)
        except Exception:
            db.rollback()
        self._announce_live_list(room_id, "ended")

    @staticmethod
    def _announce_live_list(room_id: str, status: str) -> None:
        """Tell every open app the Live list changed, so it refreshes without a pull.

        Sent only after the change is committed, so the refetch already sees it.
        """
        realtime_hub.broadcast_all_users_sync(
            "live_rooms_changed", {"roomId": room_id, "status": status}
        )

    @staticmethod
    def _finalize_room_ended(db: Session, room: LiveRoom, now: datetime) -> None:
        room.status = "ended"
        room.ended_at = now
        room.viewer_count = 0
        active_rows = list(
            db.scalars(
                select(LiveParticipant).where(
                    and_(LiveParticipant.room_id == room.id, LiveParticipant.is_active.is_(True))
                )
            ).all()
        )
        for row in active_rows:
            row.is_active = False
            row.left_at = now
        live_recording_service.on_room_ended(db, room)
        if room.provider == "livekit":
            livekit_admin.close_room(room.room_key)

    def end_room(self, db: Session, host: User, room_id: str) -> LiveRoomResponse:
        room = self._require_host_room(db, host, room_id)
        if room.status != "ended":
            now = utc_now()
            self._finalize_room_ended(db, room, now)
            db.commit()
            db.refresh(room)
            realtime_hub.broadcast_room_sync(
                room.id,
                "room_ended",
                {"roomId": room.id, "endedAt": now.isoformat()},
            )
            self._after_room_ended(db, room.id)
        return self._serialize_room(room)

    def heartbeat_room(self, db: Session, host: User, room_id: str) -> dict[str, str]:
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("Live room has already ended")
        now = utc_now()
        room.last_heartbeat_at = now
        host_participant = db.scalar(
            select(LiveParticipant).where(
                and_(LiveParticipant.room_id == room.id, LiveParticipant.user_id == host.id)
            )
        )
        if host_participant:
            host_participant.last_heartbeat_at = now
        db.commit()
        return {
            "roomId": room.id,
            "status": room.status,
            "lastHeartbeatAt": now.isoformat(),
        }

    def cleanup_stale_rooms(self, db: Session, stale_seconds: int = 90) -> int:
        now = utc_now()
        cutoff = now - timedelta(seconds=stale_seconds)
        last_seen = func.coalesce(
            LiveRoom.last_heartbeat_at,
            LiveRoom.started_at,
            LiveRoom.created_at,
        )
        stale_rooms = list(
            db.scalars(
                select(LiveRoom).where(
                    and_(LiveRoom.status == "live", last_seen < cutoff)
                )
            ).all()
        )
        if not stale_rooms:
            return 0
        for room in stale_rooms:
            self._finalize_room_ended(db, room, now)
        db.commit()
        for room in stale_rooms:
            realtime_hub.broadcast_room_sync(
                room.id,
                "room_ended",
                {"roomId": room.id, "endedAt": now.isoformat()},
            )
            self._after_room_ended(db, room.id)
        return len(stale_rooms)

    def issue_host_rtc_token(self, db: Session, host: User, room_id: str) -> RtcTokenResponse:
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("Cannot issue token for an ended live room")
        creds = issue_rtc_credentials(
            provider=room.provider,
            room_key=room.room_key,
            identity=host.id,
            display_name=host.name,
            can_publish=True,
        )
        return RtcTokenResponse(
            provider=creds.provider,
            roomId=room.id,
            roomKey=room.room_key,
            identity=host.id,
            role="host",
            token=creds.token,
            serverUrl=creds.server_url,
            appId=creds.app_id,
            playbackHlsUrl=room.playback_hls_url,
            expiresAt=creds.expires_at,
        )

    def join_room(self, db: Session, user: User, room_id: str) -> RtcTokenResponse:
        room = db.scalar(select(LiveRoom).where(LiveRoom.id == room_id).with_for_update())
        if not room:
            raise NotFoundError("Live room not found")
        if room.status == "ended":
            raise BadRequestError("This live stream has ended")
        if room.host_id != user.id:
            if settings_service.is_blocked(db, user.id, room.host_id):
                raise ForbiddenError("This live stream isn't available")
            if self._is_banned(db, room.id, user.id):
                raise ForbiddenError("The host removed you from this live")
            if not settings_service.can_watch_live(db, user.id, room.host_id):
                raise ForbiddenError("This account is private. Follow them to watch their lives.")

        role = "host" if room.host_id == user.id else "viewer"
        existing = db.scalar(
            select(LiveParticipant).where(
                and_(LiveParticipant.room_id == room.id, LiveParticipant.user_id == user.id)
            )
        )
        now = utc_now()
        if existing:
            existing.is_active = True
            existing.role = role
            existing.last_heartbeat_at = now
            existing.left_at = None
        else:
            db.add(
                LiveParticipant(
                    room_id=room.id,
                    user_id=user.id,
                    role=role,
                    is_active=True,
                    last_heartbeat_at=now,
                )
            )

        db.flush()
        active_viewers = self._count_active_viewers(db, room.id)
        room.viewer_count = active_viewers
        if active_viewers > room.peak_viewers:
            room.peak_viewers = active_viewers
        db.commit()

        realtime_hub.broadcast_room_sync(
            room.id,
            "viewer_count_updated",
            {"roomId": room.id, "viewerCount": room.viewer_count},
        )

        creds = issue_rtc_credentials(
            provider=room.provider,
            room_key=room.room_key,
            identity=user.id,
            display_name=user.name,
            can_publish=(role == "host"),
        )
        return RtcTokenResponse(
            provider=creds.provider,
            roomId=room.id,
            roomKey=room.room_key,
            identity=user.id,
            role=role,
            token=creds.token,
            serverUrl=creds.server_url,
            appId=creds.app_id,
            playbackHlsUrl=room.playback_hls_url,
            expiresAt=creds.expires_at,
        )

    def leave_room(self, db: Session, user: User, room_id: str) -> dict[str, int | str]:
        room = db.scalar(select(LiveRoom).where(LiveRoom.id == room_id).with_for_update())
        if not room:
            raise NotFoundError("Live room not found")

        participant = db.scalar(
            select(LiveParticipant).where(
                and_(LiveParticipant.room_id == room.id, LiveParticipant.user_id == user.id)
            )
        )
        if participant and participant.is_active:
            participant.is_active = False
            participant.left_at = utc_now()
            db.flush()

        active_viewers = self._count_active_viewers(db, room.id)
        room.viewer_count = active_viewers
        db.commit()
        self._party_left(db, room, user.id)

        realtime_hub.broadcast_room_sync(
            room.id,
            "viewer_count_updated",
            {"roomId": room.id, "viewerCount": room.viewer_count},
        )
        return {"roomId": room.id, "viewerCount": room.viewer_count}

    def like_room(self, db: Session, user: User, room_id: str) -> dict[str, int | str]:
        room = db.scalar(select(LiveRoom).where(LiveRoom.id == room_id).with_for_update())
        if not room or room.status == "ended":
            raise NotFoundError("Active live room not found")
        room.likes_count += 1
        db.commit()
        realtime_hub.broadcast_room_sync(
            room.id,
            "live_like",
            {"roomId": room.id, "userId": user.id, "likesCount": room.likes_count},
        )
        return {"roomId": room.id, "likesCount": room.likes_count}

    def list_rooms(
        self,
        db: Session,
        status_filter: str = "live",
        category: str | None = None,
        q: str | None = None,
        page: int = 1,
        page_size: int = 20,
        viewer_id: str | None = None,
    ) -> LiveRoomListResponse:
        # Party (chat) rooms are listed by /api/party/rooms, not with lives.
        conditions = [LiveRoom.id.not_in(select(PartyRoom.room_id))]
        followed: list[str] = []
        # Private accounts' lives are only listed for their approved followers.
        hidden_private = settings_service.hidden_private_host_ids(db, viewer_id)
        if hidden_private:
            conditions.append(LiveRoom.host_id.not_in(hidden_private))
        if viewer_id:
            hidden = settings_service.blocked_ids(db, viewer_id)
            if hidden:
                conditions.append(LiveRoom.host_id.not_in(hidden))
            followed = list(
                db.scalars(
                    select(Follow.following_id).where(
                        and_(Follow.follower_id == viewer_id, Follow.status == "following")
                    )
                ).all()
            )
        if status_filter != "all":
            conditions.append(LiveRoom.status == status_filter)
        if category and category.strip().lower() != "all":
            conditions.append(LiveRoom.category == category.strip())
        if q and q.strip():
            term = f"%{q.strip()}%"
            conditions.append(or_(LiveRoom.title.ilike(term), LiveRoom.category.ilike(term)))

        total = int(
            db.scalar(select(func.count()).select_from(LiveRoom).where(*conditions)) or 0
        )
        rows = list(
            db.scalars(
                select(LiveRoom)
                .options(joinedload(LiveRoom.host))
                .where(*conditions)
                .order_by(
                    # People you follow first, like Instagram's live row; then the busiest rooms.
                    *([case((LiveRoom.host_id.in_(followed), 0), else_=1)] if followed else []),
                    LiveRoom.viewer_count.desc(),
                    LiveRoom.created_at.desc(),
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
        )
        from app.modules.pk_battle.service import pk_battle_service

        in_battle = pk_battle_service.active_battle_ids_for_rooms(db, [r.id for r in rows])
        return LiveRoomListResponse(
            rooms=[self._serialize_room(r, in_battle.get(r.id)) for r in rows],
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=(page * page_size) < total,
        )

    def get_room(self, db: Session, room_id: str) -> LiveRoomResponse:
        room = db.scalar(
            select(LiveRoom).options(joinedload(LiveRoom.host)).where(LiveRoom.id == room_id)
        )
        if not room:
            raise NotFoundError("Live room not found")
        from app.modules.pk_battle.service import pk_battle_service

        in_battle = pk_battle_service.active_battle_ids_for_rooms(db, [room.id])
        result = self._serialize_room(room, in_battle.get(room.id))
        pinned = self._pinned_message(db, room.id)
        if pinned is not None:
            result.pinnedMessage = self._serialize_chat(pinned)
        return result

    def handle_rtmp_webhook(
        self,
        db: Session,
        action: str,
        room_key: str,
        stream_key: str,
        provided_secret: str,
    ) -> LiveRoomResponse:
        settings = get_settings()
        expected_secret = settings.rtmp_webhook_secret.strip()
        if not expected_secret or not hmac.compare_digest(provided_secret, expected_secret):
            raise UnauthorizedError("Invalid RTMP webhook secret")

        room = db.scalar(
            select(LiveRoom).options(joinedload(LiveRoom.host)).where(LiveRoom.room_key == room_key)
        )
        if not room:
            raise NotFoundError("Live room not found")
        if not verify_secret_value(stream_key, room.stream_key_hash):
            raise UnauthorizedError("Invalid stream key")

        if action == "on_publish":
            return self.start_room(db, room.host, room.id)
        return self.end_room(db, room.host, room.id)

    # ── Host controls during a live ─────────────────────────────────────────

    def update_settings(
        self, db: Session, host: User, room_id: str, payload: LiveRoomSettingsUpdate
    ) -> LiveRoomSettingsResponse:
        """Turn comments on/off or change the filter; every open app hears room_settings_updated."""
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("This live stream has ended")
        if payload.allowChat is not None:
            room.allow_chat = payload.allowChat
        if payload.activeFilter is not None:
            room.active_filter = payload.activeFilter
        db.commit()
        result = LiveRoomSettingsResponse(
            roomId=room.id,
            allowChat=room.allow_chat,
            activeFilter=room.active_filter or "none",
        )
        realtime_hub.broadcast_room_sync(room.id, "room_settings_updated", result.model_dump())
        return result

    def remove_viewer(self, db: Session, host: User, room_id: str, user_id: str) -> dict[str, int | str]:
        """Take a viewer out of this live; they can't rejoin or comment in it."""
        room = self._require_host_room(db, host, room_id)
        if user_id == host.id:
            raise BadRequestError("You can't remove yourself")
        if not db.get(User, user_id):
            raise NotFoundError("User not found")
        if not self._is_banned(db, room.id, user_id):
            db.add(LiveRoomBan(room_id=room.id, user_id=user_id, banned_by=host.id))
        participant = db.scalar(
            select(LiveParticipant).where(
                and_(LiveParticipant.room_id == room.id, LiveParticipant.user_id == user_id)
            )
        )
        if participant and participant.is_active:
            participant.is_active = False
            participant.left_at = utc_now()
        db.flush()
        room.viewer_count = self._count_active_viewers(db, room.id)
        db.commit()

        self._party_left(db, room, user_id)
        if room.provider == "livekit":
            livekit_admin.remove_participant(room.room_key, user_id)
        realtime_hub.broadcast_room_sync(
            room.id, "viewer_removed", {"roomId": room.id, "userId": user_id}
        )
        realtime_hub.broadcast_room_sync(
            room.id,
            "viewer_count_updated",
            {"roomId": room.id, "viewerCount": room.viewer_count},
        )
        return {"roomId": room.id, "userId": user_id, "viewerCount": room.viewer_count}

    _MUTE_MINUTES = (5, 60)

    def mute_viewer(
        self, db: Session, host: User, room_id: str, user_id: str, minutes: int | None
    ) -> LiveMuteResponse:
        """Stop a viewer commenting for 5 or 60 minutes, or (minutes=None) the rest of the live.
        They keep watching. Everyone in the live hears viewer_muted."""
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("This live stream has ended")
        if user_id == host.id:
            raise BadRequestError("You can't mute yourself")
        if minutes is not None and minutes not in self._MUTE_MINUTES:
            raise BadRequestError("Mute for 5 minutes, 1 hour or the rest of the live")
        if not db.get(User, user_id):
            raise NotFoundError("User not found")
        until = utc_now() + timedelta(minutes=minutes) if minutes else None
        mute = db.scalar(
            select(LiveRoomMute).where(
                and_(LiveRoomMute.room_id == room.id, LiveRoomMute.user_id == user_id)
            )
        )
        if mute is None:
            mute = LiveRoomMute(room_id=room.id, user_id=user_id, muted_by=host.id)
            db.add(mute)
        mute.muted_by = host.id
        mute.muted_until = until
        db.commit()
        return self._announce_mute(room.id, user_id, True, until)

    def unmute_viewer(self, db: Session, host: User, room_id: str, user_id: str) -> LiveMuteResponse:
        room = self._require_host_room(db, host, room_id)
        mute = db.scalar(
            select(LiveRoomMute).where(
                and_(LiveRoomMute.room_id == room.id, LiveRoomMute.user_id == user_id)
            )
        )
        if mute is not None:
            db.delete(mute)
            db.commit()
        return self._announce_mute(room.id, user_id, False, None)

    @staticmethod
    def _announce_mute(room_id: str, user_id: str, muted: bool, until: datetime | None) -> LiveMuteResponse:
        result = LiveMuteResponse(roomId=room_id, userId=user_id, isMuted=muted, mutedUntil=until)
        realtime_hub.broadcast_room_sync(room_id, "viewer_muted", result.model_dump(mode="json"))
        return result

    @staticmethod
    def active_mute(db: Session, room_id: str, user_id: str) -> LiveRoomMute | None:
        """The viewer's mute in this live if it hasn't run out yet."""
        mute = db.scalar(
            select(LiveRoomMute).where(
                and_(LiveRoomMute.room_id == room_id, LiveRoomMute.user_id == user_id)
            )
        )
        return mute if mute is not None and mute.is_active(utc_now()) else None

    def pin_message(
        self, db: Session, host: User, room_id: str, message_id: str | None
    ) -> PinLiveMessageResponse:
        """Pin one comment to the top for everyone (null unpins). Only one is pinned at a time."""
        room = self._require_host_room(db, host, room_id)
        if room.status == "ended":
            raise BadRequestError("This live stream has ended")
        target: LiveChatMessage | None = None
        if message_id:
            target = db.scalar(
                select(LiveChatMessage).where(
                    and_(LiveChatMessage.id == message_id, LiveChatMessage.room_id == room.id)
                )
            )
            if target is None or target.message_type == "heart":
                raise NotFoundError("Comment not found in this live")
        current = self._pinned_message(db, room.id)
        if current is not None and current is not target:
            current.is_pinned = False
        if target is not None:
            target.is_pinned = True
        db.commit()

        pinned = self._serialize_chat(target) if target is not None else None
        result = PinLiveMessageResponse(roomId=room.id, pinnedMessage=pinned)
        realtime_hub.broadcast_room_sync(room.id, "live_pinned", result.model_dump(mode="json"))
        return result

    def list_viewers(self, db: Session, viewer: User, room_id: str, limit: int = 100) -> LiveViewerListResponse:
        """People watching right now, newest first; blocked people are left out for the asker."""
        room = db.get(LiveRoom, room_id)
        if not room:
            raise NotFoundError("Live room not found")
        if room.host_id != viewer.id and settings_service.is_blocked(db, viewer.id, room.host_id):
            raise ForbiddenError("This live stream isn't available")
        hidden = settings_service.blocked_ids(db, viewer.id)
        conditions = [
            LiveParticipant.room_id == room.id,
            LiveParticipant.is_active.is_(True),
            LiveParticipant.role != "host",
        ]
        if hidden:
            conditions.append(LiveParticipant.user_id.not_in(hidden))
        rows = db.execute(
            select(LiveParticipant, User)
            .join(User, User.id == LiveParticipant.user_id)
            .where(and_(*conditions))
            .order_by(LiveParticipant.joined_at.desc())
            .limit(limit)
        ).all()
        # Only the host needs to know who is muted.
        mutes: dict[str, LiveRoomMute] = {}
        if viewer.id == room.host_id:
            now = utc_now()
            mutes = {
                m.user_id: m
                for m in db.scalars(select(LiveRoomMute).where(LiveRoomMute.room_id == room.id)).all()
                if m.is_active(now)
            }
        return LiveViewerListResponse(
            roomId=room.id,
            viewerCount=room.viewer_count,
            viewers=[
                LiveViewerResponse(
                    userId=user.id,
                    name=user.name,
                    username=user.username,
                    avatarUrl=user.avatar_url or "",
                    isVerified=bool(user.is_verified),
                    joinedAt=participant.joined_at,
                    isMuted=user.id in mutes,
                    mutedUntil=mutes[user.id].muted_until if user.id in mutes else None,
                )
                for participant, user in rows
            ],
        )

    def get_summary(self, db: Session, host: User, room_id: str) -> LiveSummaryResponse:
        """End-of-live numbers, worked out from what is already stored."""
        room = self._require_host_room(db, host, room_id)
        start = room.started_at
        end = room.ended_at or utc_now()
        duration = int((end - start).total_seconds()) if start else 0

        total_viewers = int(
            db.scalar(
                select(func.count(func.distinct(LiveParticipant.user_id))).where(
                    and_(LiveParticipant.room_id == room.id, LiveParticipant.role != "host")
                )
            )
            or 0
        )
        comments = int(
            db.scalar(
                select(func.count()).select_from(LiveChatMessage).where(
                    and_(
                        LiveChatMessage.room_id == room.id,
                        LiveChatMessage.message_type.in_(("chat", "barrage")),
                    )
                )
            )
            or 0
        )
        new_followers = 0
        if start:
            followed_at = func.coalesce(Follow.followed_at, Follow.created_at)
            new_followers = int(
                db.scalar(
                    select(func.count()).select_from(Follow).where(
                        and_(
                            Follow.following_id == host.id,
                            Follow.status == "following",
                            followed_at >= start,
                            followed_at <= end,
                        )
                    )
                )
                or 0
            )
        # Stars spent on every gift sent in this room, from the stored gift records.
        total_stars = int(
            db.scalar(
                select(func.coalesce(func.sum(GiftTransaction.total_coins), 0)).where(
                    GiftTransaction.live_room_id == room.id
                )
            )
            or 0
        )
        recording = live_recording_service.for_room(db, room.id)
        return LiveSummaryResponse(
            roomId=room.id,
            status=room.status,
            durationSeconds=max(duration, 0),
            peakViewers=room.peak_viewers,
            totalViewers=total_viewers,
            likesCount=room.likes_count,
            commentsCount=comments,
            newFollowers=new_followers,
            totalGiftsDiamonds=room.total_gifts_diamonds,
            totalGiftsStars=total_stars,
            startedAt=room.started_at,
            endedAt=room.ended_at,
            recordingId=recording.id if recording else None,
            recordingStatus=recording.status if recording and recording.status != "waiting" else "",
        )

    # ── LiveKit webhooks ────────────────────────────────────────────────────

    def handle_livekit_event(self, db: Session, event: dict) -> str:
        """Keep MySQL in step with who is really connected to the video room.

        participant_joined / participant_left fix viewer counts when an app is killed without
        calling /leave. When the host drops, viewers see "reconnecting" (host_connection); the
        heartbeat cleanup ends the room if the host doesn't return within 90 seconds.
        """
        kind = str(event.get("event") or "")
        if kind.startswith("egress_"):
            # Arrives after the live has ended, so it is handled before the checks below.
            return live_recording_service.handle_egress_event(db, event)
        room_key = str((event.get("room") or {}).get("name") or "")
        if not room_key:
            return "ignored"
        room = db.scalar(select(LiveRoom).where(LiveRoom.room_key == room_key).with_for_update())
        if room is None or room.status == "ended":
            return "ignored"

        if kind == "room_finished":
            if room.status == "live":
                now = utc_now()
                self._finalize_room_ended(db, room, now)
                db.commit()
                realtime_hub.broadcast_room_sync(
                    room.id, "room_ended", {"roomId": room.id, "endedAt": now.isoformat()}
                )
                self._after_room_ended(db, room.id)
                return "ended"
            return "ignored"

        if kind not in ("participant_joined", "participant_left"):
            return "ignored"
        identity = str((event.get("participant") or {}).get("identity") or "")
        if not identity:
            return "ignored"
        joined = kind == "participant_joined"

        if identity == room.host_id:
            if joined:
                room.last_heartbeat_at = utc_now()
                db.commit()
            realtime_hub.broadcast_room_sync(
                room.id, "host_connection", {"roomId": room.id, "connected": joined}
            )
            return "host"

        participant = db.scalar(
            select(LiveParticipant).where(
                and_(LiveParticipant.room_id == room.id, LiveParticipant.user_id == identity)
            )
        )
        # Only people who joined through our API (and weren't removed) are counted.
        if participant is None or (joined and self._is_banned(db, room.id, identity)):
            return "ignored"
        now = utc_now()
        participant.is_active = joined
        participant.last_heartbeat_at = now
        participant.left_at = None if joined else now
        db.flush()
        room.viewer_count = self._count_active_viewers(db, room.id)
        if room.viewer_count > room.peak_viewers:
            room.peak_viewers = room.viewer_count
        db.commit()
        if not joined:
            self._party_left(db, room, identity)
        realtime_hub.broadcast_room_sync(
            room.id,
            "viewer_count_updated",
            {"roomId": room.id, "viewerCount": room.viewer_count},
        )
        return "viewer"

    # ── Helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _party_left(db: Session, room: LiveRoom, user_id: str) -> None:
        """In a party room, someone leaving also frees their seat and drops their seat request."""
        from app.modules.party_rooms.service import party_room_service

        try:
            party_room_service.on_user_left(db, room, user_id)
        except Exception:
            db.rollback()

    @staticmethod
    def _count_active_viewers(db: Session, room_id: str) -> int:
        return int(
            db.scalar(
                select(func.count())
                .select_from(LiveParticipant)
                .where(
                    and_(
                        LiveParticipant.room_id == room_id,
                        LiveParticipant.is_active.is_(True),
                        LiveParticipant.role != "host",
                    )
                )
            )
            or 0
        )

    @staticmethod
    def _is_banned(db: Session, room_id: str, user_id: str) -> bool:
        return (
            db.scalar(
                select(LiveRoomBan.id).where(
                    and_(LiveRoomBan.room_id == room_id, LiveRoomBan.user_id == user_id)
                )
            )
            is not None
        )

    @staticmethod
    def _pinned_message(db: Session, room_id: str) -> LiveChatMessage | None:
        return db.scalar(
            select(LiveChatMessage)
            .where(and_(LiveChatMessage.room_id == room_id, LiveChatMessage.is_pinned.is_(True)))
            .order_by(LiveChatMessage.created_at.desc())
            .limit(1)
        )

    @staticmethod
    def _serialize_chat(row: LiveChatMessage):
        from app.modules.chat_realtime.service import chat_realtime_service

        return chat_realtime_service._serialize_live_msg(row)

    @staticmethod
    def _require_host_room(db: Session, host: User, room_id: str) -> LiveRoom:
        room = db.scalar(
            select(LiveRoom).options(joinedload(LiveRoom.host)).where(LiveRoom.id == room_id)
        )
        if not room:
            raise NotFoundError("Live room not found")
        if room.host_id != host.id:
            raise ForbiddenError("Only the room host may manage this live stream")
        return room


live_gateway_service = LiveGatewayService()
