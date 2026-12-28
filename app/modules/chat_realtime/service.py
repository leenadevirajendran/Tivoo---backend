from __future__ import annotations
import io
import uuid

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import AppError, BadRequestError, ForbiddenError, NotFoundError
from app.core.config import get_settings
from app.core.security import utc_now
from app.models.user import User
from app.models.video import Video
from app.modules.chat_realtime.models import DmConversation, DmMessage, LiveChatMessage
from app.modules.chat_realtime.schemas import (
    DmMediaUploadResponse,
    DmConversationResponse,
    DmInboxResponse,
    DmMessageResponse,
    DmReelPreview,
    DmRoomInvite,
    DmSendRequest,
    DmThreadListResponse,
    LiveChatCreateRequest,
    LiveChatListResponse,
    LiveChatMessageResponse,
)
from app.modules.live_gateway.models import LiveRoom, LiveRoomBan
from app.modules.notifications_fcm.service import notification_service
from app.realtime.connection_manager import realtime_hub
from app.services.settings_service import settings_service
from app.services.storage_service import storage_service


def _muted_message(until) -> str:
    """'The host muted you for 4 more minutes' / '... for the rest of this live'."""
    if until is None:
        return "The host muted you for the rest of this live"
    from app.core.security import utc_now

    minutes = max(1, int((until - utc_now()).total_seconds() + 59) // 60)
    if minutes >= 60:
        return "The host muted you for about an hour"
    return f"The host muted you for {minutes} more minute{'s' if minutes != 1 else ''}"


class ChatRealtimeService:
    """Persists and broadcasts live stream chat/barrage comments and 1-on-1 DMs."""

    @staticmethod
    def _serialize_live_msg(row: LiveChatMessage) -> LiveChatMessageResponse:
        sender = row.sender
        return LiveChatMessageResponse(
            id=row.id,
            roomId=row.room_id,
            senderId=row.sender_id,
            senderName=sender.name if sender else "Viewer",
            senderUsername=sender.username if sender else "viewer",
            senderAvatar=sender.avatar_url if sender else "",
            messageType=row.message_type,
            content=row.content,
            colorHex=row.color_hex,
            isPinned=row.is_pinned,
            createdAt=row.created_at,
        )

    @staticmethod
    def _reel_previews(db: Session, rows: list[DmMessage], viewer_id: str) -> dict[str, DmReelPreview]:
        """Previews for the reels shared in `rows`, keyed by video id.

        A reel is left out when it was deleted or when `viewer_id` may not watch it (private
        account, followers only, blocked), so a share never leaks a thumbnail or caption.
        """
        from app.services.feed_service import feed_service

        video_ids = {r.content for r in rows if r.message_type == "reel" and r.content}
        if not video_ids:
            return {}
        viewer = db.get(User, viewer_id)
        videos = db.scalars(
            select(Video).options(joinedload(Video.author)).where(Video.id.in_(video_ids))
        ).all()
        previews: dict[str, DmReelPreview] = {}
        for video in videos:
            try:
                feed_service._ensure_can_view(db, video, viewer)
            except AppError:
                continue
            author = video.author
            previews[video.id] = DmReelPreview(
                videoId=video.id,
                thumbnailUrl=video.thumbnail_url,
                caption=video.caption[:200],
                authorId=video.author_id,
                authorName=author.name if author else "Tivoo Creator",
                authorUsername=author.username if author else "creator",
                authorAvatar=author.avatar_url if author else "",
            )
        return previews

    @staticmethod
    def _room_invites(db: Session, rows: list[DmMessage]) -> dict[str, DmRoomInvite]:
        """Details for the chat room invites in `rows`, keyed by room id."""
        from app.modules.party_rooms.models import PartyRoom

        room_ids = {r.content for r in rows if r.message_type == "room_invite" and r.content}
        if not room_ids:
            return {}
        found = db.execute(
            select(LiveRoom, PartyRoom)
            .join(PartyRoom, PartyRoom.room_id == LiveRoom.id)
            .options(joinedload(LiveRoom.host))
            .where(LiveRoom.id.in_(room_ids))
        ).all()
        invites: dict[str, DmRoomInvite] = {}
        for room, party in found:
            host = room.host
            invites[room.id] = DmRoomInvite(
                roomId=room.id,
                topic=party.topic,
                hostId=room.host_id,
                hostName=host.name if host else "Host",
                hostAvatar=host.avatar_url if host else "",
                isOpen=room.status != "ended",
            )
        return invites

    @staticmethod
    def _serialize_dm_msg(
        row: DmMessage,
        previews: dict[str, DmReelPreview] | None = None,
        invites: dict[str, DmRoomInvite] | None = None,
    ) -> DmMessageResponse:
        sender = row.sender
        is_reel = row.message_type == "reel"
        is_invite = row.message_type == "room_invite"
        return DmMessageResponse(
            id=row.id,
            conversationId=row.conversation_id,
            senderId=row.sender_id,
            recipientId=row.recipient_id,
            senderName=sender.name if sender else "Creator",
            senderUsername=sender.username if sender else "creator",
            senderAvatar=sender.avatar_url if sender else "",
            messageType=row.message_type,
            content="Shared a reel" if is_reel else ("Chat room invite" if is_invite else row.content),
            mediaUrl=None if (is_reel or is_invite) else row.media_url,
            reel=(previews or {}).get(row.content) if is_reel else None,
            roomInvite=(invites or {}).get(row.content) if is_invite else None,
            isRead=row.is_read,
            readAt=row.read_at,
            createdAt=row.created_at,
        )

    def send_live_message(
        self,
        db: Session,
        room_id: str,
        sender: User,
        payload: LiveChatCreateRequest,
    ) -> LiveChatMessageResponse:
        room = db.get(LiveRoom, room_id)
        if not room or room.status == "ended":
            raise NotFoundError("Active live room not found")
        if not room.allow_chat:
            raise ForbiddenError("Chat is disabled in this live room")
        if sender.id != room.host_id:
            if settings_service.is_blocked(db, sender.id, room.host_id):
                raise ForbiddenError("You can't chat in this live room")
            if not settings_service.get_preferences(db, room.host_id).liveAllowComments:
                raise ForbiddenError("The host has turned off live comments")
            if db.scalar(
                select(LiveRoomBan.id).where(
                    and_(LiveRoomBan.room_id == room.id, LiveRoomBan.user_id == sender.id)
                )
            ):
                raise ForbiddenError("The host removed you from this live")
            if payload.messageType != "heart":
                from app.modules.live_gateway.service import live_gateway_service

                mute = live_gateway_service.active_mute(db, room.id, sender.id)
                if mute is not None:
                    raise ForbiddenError(_muted_message(mute.muted_until))

        msg = LiveChatMessage(
            room_id=room.id,
            sender_id=sender.id,
            message_type=payload.messageType,
            content=payload.content.strip(),
            color_hex=payload.colorHex,
        )
        db.add(msg)
        db.commit()
        loaded = db.scalar(
            select(LiveChatMessage)
            .options(joinedload(LiveChatMessage.sender))
            .where(LiveChatMessage.id == msg.id)
        )
        serialized = self._serialize_live_msg(loaded)
        event_name = "live_barrage" if payload.messageType == "barrage" else "live_chat"
        data = serialized.model_dump(mode="json")
        realtime_hub.broadcast_room_sync(room.id, event_name, data)
        # During a PK battle both lives share one comment feed.
        from app.modules.pk_battle.service import pk_battle_service

        other_room_id = pk_battle_service.opponent_room_id(db, room.id)
        if other_room_id:
            realtime_hub.broadcast_room_sync(other_room_id, event_name, data)
        return serialized

    def list_live_messages(
        self,
        db: Session,
        room_id: str,
        limit: int = 50,
    ) -> LiveChatListResponse:
        room = db.get(LiveRoom, room_id)
        if not room:
            raise NotFoundError("Live room not found")
        rows = list(
            db.scalars(
                select(LiveChatMessage)
                .options(joinedload(LiveChatMessage.sender))
                .where(LiveChatMessage.room_id == room.id)
                .order_by(LiveChatMessage.created_at.desc())
                .limit(limit)
            ).all()
        )
        rows.reverse()
        return LiveChatListResponse(
            messages=[self._serialize_live_msg(r) for r in rows],
            total=len(rows),
        )

    @staticmethod
    def _get_or_create_conversation(db: Session, user_one_id: str, user_two_id: str) -> DmConversation:
        a, b = sorted((user_one_id, user_two_id))
        conv = db.scalar(
            select(DmConversation).where(
                and_(DmConversation.participant_a_id == a, DmConversation.participant_b_id == b)
            )
        )
        if conv:
            return conv
        try:
            with db.begin_nested():
                conv = DmConversation(participant_a_id=a, participant_b_id=b)
                db.add(conv)
                db.flush()
            return conv
        except IntegrityError:
            conv = db.scalar(
                select(DmConversation).where(
                    and_(DmConversation.participant_a_id == a, DmConversation.participant_b_id == b)
                )
            )
            if not conv:
                raise
            return conv

    def send_dm(
        self,
        db: Session,
        sender: User,
        recipient_id: str,
        payload: DmSendRequest,
    ) -> DmMessageResponse:
        if recipient_id == sender.id:
            raise BadRequestError("You cannot send a direct message to yourself")
        recipient = db.get(User, recipient_id)
        if not recipient or not recipient.is_active:
            raise NotFoundError("Recipient user not found")
        if settings_service.is_blocked(db, sender.id, recipient.id):
            raise ForbiddenError("You can't message this user")

        shared_video: Video | None = None
        if payload.messageType == "reel":
            from app.services.feed_service import feed_service

            # Raises unless the sender may watch it; the recipient's access is checked when shown.
            shared_video = feed_service._get_viewable_video(db, (payload.videoId or "").strip(), sender)
            if not shared_video.allow_share and shared_video.author_id != sender.id:
                raise ForbiddenError("The creator turned off sharing for this reel")

        invite_topic = ""
        if payload.messageType == "room_invite":
            from app.modules.party_rooms.models import PartyRoom

            invited = db.execute(
                select(LiveRoom, PartyRoom)
                .join(PartyRoom, PartyRoom.room_id == LiveRoom.id)
                .where(LiveRoom.id == (payload.roomId or "").strip())
            ).first()
            if invited is None:
                raise NotFoundError("Chat room not found")
            if invited[0].status == "ended":
                raise BadRequestError("This chat room has ended")
            invite_topic = invited[1].topic

        conv = self._get_or_create_conversation(db, sender.id, recipient.id)
        now = utc_now()
        if invite_topic:
            # The room id is stored as the content; the card is built when the message is read.
            stored_content = (payload.roomId or "").strip()
            media_url = None
            clean_text = "🎉 Chat room invite"
        elif shared_video is not None:
            # The video id is stored as the content; the preview is built when the message is read.
            stored_content = shared_video.id
            media_url = None
            clean_text = "Sent a reel"
            shared_video.shares_count += 1
        elif payload.messageType == "image":
            media_url = (payload.mediaUrl or "").strip()
            # Only photos this sender uploaded for chats, never an outside link.
            if not media_url.startswith(storage_service.build_public_url(f"dm/{sender.id}/")):
                raise BadRequestError("Upload the photo first")
            stored_content = payload.content.strip()
            clean_text = stored_content or "📷 Photo"
        else:
            stored_content = payload.content.strip()
            media_url = None
            clean_text = stored_content

        msg = DmMessage(
            conversation_id=conv.id,
            sender_id=sender.id,
            recipient_id=recipient.id,
            message_type=payload.messageType,
            content=stored_content,
            media_url=media_url,
            created_at=now,
        )
        db.add(msg)
        conv.last_message_text = clean_text[:300]
        conv.last_message_at = now
        db.commit()

        loaded = db.scalar(
            select(DmMessage)
            .options(joinedload(DmMessage.sender))
            .where(DmMessage.id == msg.id)
        )
        invites = self._room_invites(db, [loaded])
        serialized = self._serialize_dm_msg(loaded, self._reel_previews(db, [loaded], sender.id), invites)
        for_recipient = self._serialize_dm_msg(loaded, self._reel_previews(db, [loaded], recipient.id), invites)

        realtime_hub.send_to_user_sync(recipient.id, "dm_message", for_recipient.model_dump(mode="json"))
        realtime_hub.send_to_user_sync(sender.id, "dm_message", serialized.model_dump(mode="json"))
        if invite_topic:
            # Its own alert, which opens the room (not a "new message" one).
            notification_service.notify_chat_room_invite(
                db=db, sender=sender, recipient_id=recipient.id, room_id=stored_content, topic=invite_topic
            )
            return serialized
        unread_from_sender = int(
            db.scalar(
                select(func.count())
                .select_from(DmMessage)
                .where(
                    DmMessage.conversation_id == conv.id,
                    DmMessage.sender_id == sender.id,
                    DmMessage.is_read.is_(False),
                )
            )
            or 0
        )
        notification_service.notify_dm_received(
            db=db,
            sender=sender,
            recipient_id=recipient.id,
            conversation_id=conv.id,
            unread_from_sender=unread_from_sender,
        )
        return serialized

    _DM_PHOTO_MAX_SIDE = 1600

    def upload_dm_media(self, sender: User, raw_bytes: bytes) -> DmMediaUploadResponse:
        """Check it really is a picture, fix its rotation, shrink big photos and store it."""
        settings = get_settings()
        if not raw_bytes:
            raise BadRequestError("The photo is empty")
        if len(raw_bytes) > settings.max_image_upload_bytes:
            raise BadRequestError(f"Photos can be up to {settings.max_image_upload_mb} MB")
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                rgb = img.convert("RGB")
                rgb.thumbnail((self._DM_PHOTO_MAX_SIDE, self._DM_PHOTO_MAX_SIDE), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=85, optimize=True)
                width, height = rgb.size
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise BadRequestError("That file isn't a photo we can send") from exc
        key = f"dm/{sender.id}/{uuid.uuid4().hex}.jpg"
        url = storage_service.save_bytes(buf.getvalue(), key, content_type="image/jpeg")
        return DmMediaUploadResponse(mediaUrl=url, width=width, height=height)

    def list_conversations(self, db: Session, user: User) -> DmInboxResponse:
        rows = list(
            db.scalars(
                select(DmConversation)
                .options(
                    joinedload(DmConversation.participant_a),
                    joinedload(DmConversation.participant_b),
                )
                .where(
                    or_(
                        DmConversation.participant_a_id == user.id,
                        DmConversation.participant_b_id == user.id,
                    )
                )
                .order_by(DmConversation.last_message_at.desc())
            ).all()
        )
        if not rows:
            return DmInboxResponse(conversations=[], total=0)

        conv_ids = [r.id for r in rows]
        unread_rows = db.execute(
            select(DmMessage.conversation_id, func.count())
            .where(
                and_(
                    DmMessage.conversation_id.in_(conv_ids),
                    DmMessage.recipient_id == user.id,
                    DmMessage.is_read.is_(False),
                )
            )
            .group_by(DmMessage.conversation_id)
        ).all()
        unread_map = {cid: int(cnt) for cid, cnt in unread_rows}

        blocked = settings_service.blocked_ids(db, user.id)
        items: list[DmConversationResponse] = []
        for conv in rows:
            peer = conv.participant_b if conv.participant_a_id == user.id else conv.participant_a
            if not peer:
                continue
            peer_online = (
                peer.is_online
                and peer.id not in blocked
                and settings_service.get_preferences(db, peer.id).showActivityStatus
            )
            items.append(
                DmConversationResponse(
                    id=conv.id,
                    peerId=peer.id,
                    peerName=peer.name,
                    peerUsername=peer.username,
                    peerAvatar=peer.avatar_url,
                    peerVerified=peer.is_verified,
                    peerOnline=peer_online,
                    lastMessage=conv.last_message_text,
                    lastMessageTime=conv.last_message_at,
                    unreadCount=unread_map.get(conv.id, 0),
                )
            )
        return DmInboxResponse(conversations=items, total=len(items))

    def list_dm_messages(
        self,
        db: Session,
        user: User,
        peer_id: str,
        page: int = 1,
        page_size: int = 30,
    ) -> DmThreadListResponse:
        peer = db.get(User, peer_id)
        if not peer or not peer.is_active:
            raise NotFoundError("Peer user not found")

        a, b = sorted((user.id, peer.id))
        conv = db.scalar(
            select(DmConversation).where(
                and_(DmConversation.participant_a_id == a, DmConversation.participant_b_id == b)
            )
        )
        if not conv:
            return DmThreadListResponse(
                conversationId="",
                messages=[],
                total=0,
                page=page,
                pageSize=page_size,
                hasMore=False,
            )

        now = utc_now()
        marked = db.execute(
            update(DmMessage)
            .where(
                and_(
                    DmMessage.conversation_id == conv.id,
                    DmMessage.recipient_id == user.id,
                    DmMessage.is_read.is_(False),
                )
            )
            .values(is_read=True, read_at=now)
        )
        if marked.rowcount:
            db.commit()
            realtime_hub.send_to_user_sync(
                peer.id,
                "dm_read",
                {"conversationId": conv.id, "readerId": user.id, "readAt": now.isoformat()},
            )

        total = int(
            db.scalar(
                select(func.count())
                .select_from(DmMessage)
                .where(DmMessage.conversation_id == conv.id)
            )
            or 0
        )
        rows = list(
            db.scalars(
                select(DmMessage)
                .options(joinedload(DmMessage.sender))
                .where(DmMessage.conversation_id == conv.id)
                .order_by(DmMessage.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
        )
        rows.reverse()
        previews = self._reel_previews(db, rows, user.id)
        invites = self._room_invites(db, rows)
        return DmThreadListResponse(
            conversationId=conv.id,
            messages=[self._serialize_dm_msg(r, previews, invites) for r in rows],
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=(page * page_size) < total,
        )

    def mark_conversation_read(
        self,
        db: Session,
        user: User,
        conversation_id: str,
    ) -> dict[str, int | str]:
        conv = db.get(DmConversation, conversation_id)
        if not conv or user.id not in (conv.participant_a_id, conv.participant_b_id):
            raise NotFoundError("Conversation not found")

        now = utc_now()
        res = db.execute(
            update(DmMessage)
            .where(
                and_(
                    DmMessage.conversation_id == conv.id,
                    DmMessage.recipient_id == user.id,
                    DmMessage.is_read.is_(False),
                )
            )
            .values(is_read=True, read_at=now)
        )
        db.commit()
        peer_id = conv.participant_b_id if conv.participant_a_id == user.id else conv.participant_a_id
        if res.rowcount:
            realtime_hub.send_to_user_sync(
                peer_id,
                "dm_read",
                {"conversationId": conv.id, "readerId": user.id, "readAt": now.isoformat()},
            )
        return {"conversationId": conv.id, "markedRead": int(res.rowcount or 0)}


chat_realtime_service = ChatRealtimeService()
