from __future__ import annotations
import uuid

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.core.security import utc_now
from app.models.user import Follow, User
from app.models.video import Video
from app.modules.notifications_fcm.fcm_client import fcm_client
from app.modules.notifications_fcm.models import DevicePushToken, PushNotification
from app.modules.notifications_fcm.schemas import (
    DeviceTokenResponse,
    HideNotificationsResponse,
    MarkNotificationsReadResponse,
    NotificationListResponse,
    NotificationResponse,
    RegisterDeviceRequest,
)
from app.realtime.connection_manager import realtime_hub
from app.services.settings_service import settings_service

# Which preference controls push alerts for each notification type.
_PUSH_PREFERENCE = {
    "video_like": "notifyLikes",
    "video_comment": "notifyComments",
    "video_tag": "notifyComments",
    "new_follower": "notifyFollowers",
    "follow_request": "notifyFollowers",
    "follow_request_accepted": "notifyFollowers",
    "dm_received": "notifyMessages",
    "chat_room_invite": "notifyMessages",
    "live_started": "notifyLive",
    "pk_started": "notifyLive",
    "gift_received": "notifyGifts",
}

# Alerts about someone's own activity that muting them silences (likes, comments,
# messages and gifts aimed at you still come through, like Instagram).
_MUTABLE_TYPES = {"live_started", "pk_started"}

# Private messages are announced only on the phone ("2 new messages") and through the
# Messages badge, never stored in the Notifications list. Old rows of this type are hidden.
# Kept out of the Notifications list and its unread count: messages have the inbox, and
# follow requests have their own "Follow requests" row. Push alerts still go out.
_INBOX_ONLY_TYPES = ("dm_received", "follow_request")


def push_title(title: str, actor: User | None) -> str:
    """The phone alert's title. Titles written for the Notifications list, where the name
    shows beside them ("liked your post"), get the person's name in front of them:
    "Asha liked your post". Titles that already say who it is stay as they are."""
    if actor and actor.name and title[:1].islower():
        return f"{actor.name} {title}"
    return title


class NotificationService:
    """Persistent notification inbox + real Firebase Cloud Messaging HTTP v1 dispatcher."""

    @staticmethod
    def _serialize(row: PushNotification, actor: User | None = None) -> NotificationResponse:
        payload = {str(k): str(v) for k, v in (row.data_payload or {}).items()}
        actor_name = actor.name if actor else payload.get("actorName", "")
        actor_username = actor.username if actor else payload.get("actorUsername", "")
        actor_avatar = actor.avatar_url if actor else payload.get("actorAvatar", "")
        if actor_name:
            payload.setdefault("actorName", actor_name)
        if actor_username:
            payload.setdefault("actorUsername", actor_username)
        if actor_avatar:
            payload.setdefault("actorAvatar", actor_avatar)

        return NotificationResponse(
            id=row.id,
            userId=row.user_id,
            actorId=row.actor_id,
            actorName=actor_name,
            actorUsername=actor_username,
            actorAvatar=actor_avatar,
            notificationType=row.notification_type,
            title=row.title,
            body=row.body,
            data=payload,
            fcmStatus=row.fcm_status,
            fcmError=row.fcm_error,
            isRead=row.is_read,
            readAt=row.read_at,
            createdAt=row.created_at,
        )

    def register_device(
        self,
        db: Session,
        user: User,
        payload: RegisterDeviceRequest,
    ) -> DeviceTokenResponse:
        now = utc_now()
        existing = db.scalar(
            select(DevicePushToken).where(DevicePushToken.fcm_token == payload.fcmToken)
        )
        if existing:
            existing.user_id = user.id
            existing.platform = payload.platform
            existing.device_id = payload.deviceId.strip()
            existing.is_active = True
            existing.last_seen_at = now
            token_row = existing
        else:
            token_row = DevicePushToken(
                user_id=user.id,
                platform=payload.platform,
                fcm_token=payload.fcmToken.strip(),
                device_id=payload.deviceId.strip(),
                is_active=True,
                last_seen_at=now,
            )
            db.add(token_row)

        db.commit()
        db.refresh(token_row)
        return DeviceTokenResponse(
            id=token_row.id,
            userId=token_row.user_id,
            platform=token_row.platform,
            deviceId=token_row.device_id,
            isActive=token_row.is_active,
            lastSeenAt=token_row.last_seen_at,
        )

    def unregister_device(self, db: Session, user: User, fcm_token: str) -> dict[str, str]:
        row = db.scalar(
            select(DevicePushToken).where(
                and_(
                    DevicePushToken.user_id == user.id,
                    DevicePushToken.fcm_token == fcm_token.strip(),
                )
            )
        )
        if row:
            row.is_active = False
            db.commit()
        return {"message": "Device push token removed"}

    def list_notifications(
        self,
        db: Session,
        user: User,
        page: int = 1,
        page_size: int = 20,
        unread_only: bool = False,
    ) -> NotificationListResponse:
        # Messages have their own inbox and badge; they never show in Notifications.
        base_filter = [
            PushNotification.user_id == user.id,
            PushNotification.notification_type.notin_(_INBOX_ONLY_TYPES),
        ]
        if unread_only:
            base_filter.append(PushNotification.is_read.is_(False))

        total = int(
            db.scalar(select(func.count()).select_from(PushNotification).where(*base_filter)) or 0
        )
        unread_count = int(
            db.scalar(
                select(func.count())
                .select_from(PushNotification)
                .where(
                    PushNotification.user_id == user.id,
                    PushNotification.is_read.is_(False),
                    PushNotification.notification_type.notin_(_INBOX_ONLY_TYPES),
                )
            )
            or 0
        )

        rows = list(
            db.scalars(
                select(PushNotification)
                .where(*base_filter)
                .order_by(PushNotification.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
        )
        actor_ids = list({r.actor_id for r in rows if r.actor_id})
        actors_map: dict[str, User] = {}
        if actor_ids:
            actors = db.scalars(select(User).where(User.id.in_(actor_ids))).all()
            actors_map = {u.id: u for u in actors}

        return NotificationListResponse(
            notifications=[
                self._serialize(row, actor=actors_map.get(row.actor_id) if row.actor_id else None)
                for row in rows
            ],
            unreadCount=unread_count,
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=(page * page_size) < total,
        )

    def mark_read(
        self,
        db: Session,
        user: User,
        notification_id: str | None = None,
    ) -> MarkNotificationsReadResponse:
        now = utc_now()
        if notification_id:
            row = db.get(PushNotification, notification_id)
            if not row or row.user_id != user.id:
                raise NotFoundError("Notification not found")
            updated = 0
            if not row.is_read:
                row.is_read = True
                row.read_at = now
                updated = 1
        else:
            result = db.execute(
                update(PushNotification)
                .where(
                    PushNotification.user_id == user.id,
                    PushNotification.is_read.is_(False),
                )
                .values(is_read=True, read_at=now)
            )
            updated = int(result.rowcount or 0)

        db.commit()
        unread_count = int(
            db.scalar(
                select(func.count())
                .select_from(PushNotification)
                .where(
                    PushNotification.user_id == user.id,
                    PushNotification.is_read.is_(False),
                    PushNotification.notification_type.notin_(_INBOX_ONLY_TYPES),
                )
            )
            or 0
        )
        return MarkNotificationsReadResponse(updatedCount=updated, unreadCount=unread_count)

    def _unread_count(self, db: Session, user_id: str) -> int:
        return int(
            db.scalar(
                select(func.count())
                .select_from(PushNotification)
                .where(
                    PushNotification.user_id == user_id,
                    PushNotification.is_read.is_(False),
                    PushNotification.notification_type.notin_(_INBOX_ONLY_TYPES),
                )
            )
            or 0
        )

    def hide(
        self,
        db: Session,
        user: User,
        notification_id: str | None = None,
    ) -> HideNotificationsResponse:
        """Removes one of the user's notifications, or all of them (Clear all).

        Only rows shown in the Notifications list are touched; messages and follow requests
        keep their own screens.
        """
        if notification_id:
            row = db.get(PushNotification, notification_id)
            if not row or row.user_id != user.id:
                raise NotFoundError("Notification not found")
            db.delete(row)
            deleted = 1
        else:
            result = db.execute(
                delete(PushNotification).where(
                    PushNotification.user_id == user.id,
                    PushNotification.notification_type.notin_(_INBOX_ONLY_TYPES),
                )
            )
            deleted = int(result.rowcount or 0)
        db.commit()
        return HideNotificationsResponse(
            deletedCount=deleted, unreadCount=self._unread_count(db, user.id)
        )

    def dispatch_notification(
        self,
        db: Session,
        recipient_id: str,
        notification_type: str,
        title: str,
        body: str,
        data: dict[str, str] | None = None,
        actor_id: str | None = None,
    ) -> NotificationResponse | None:
        """Save to the recipient's inbox and push to their devices unless they muted this type."""
        if settings_service.is_blocked(db, actor_id, recipient_id):
            return None
        if notification_type in _MUTABLE_TYPES and actor_id:
            from app.services.profile_service import profile_service

            if actor_id in profile_service.muted_ids(db, recipient_id):
                return None
        preferences = settings_service.get_preferences(db, recipient_id)
        push_key = _PUSH_PREFERENCE.get(notification_type)
        push_allowed = not preferences.notifyMuteAll and (
            push_key is None or getattr(preferences, push_key)
        )
        actor = db.get(User, actor_id) if actor_id else None
        payload_data = {str(k): str(v) for k, v in (data or {}).items()}
        payload_data.setdefault("type", notification_type)
        if actor:
            payload_data.setdefault("actorName", actor.name)
            payload_data.setdefault("actorUsername", actor.username)
            if actor.avatar_url:
                payload_data.setdefault("actorAvatar", actor.avatar_url)

        tokens: list[str] = []
        if push_allowed:
            tokens = list(
                db.scalars(
                    select(DevicePushToken.fcm_token).where(
                        and_(
                            DevicePushToken.user_id == recipient_id,
                            DevicePushToken.is_active.is_(True),
                        )
                    )
                ).all()
            )

        # The id is chosen now so the phone alert can carry it: tapping the alert marks
        # this notification as read.
        notification_id = str(uuid.uuid4())
        push_data = dict(payload_data)
        push_data["notificationId"] = notification_id
        if actor_id:
            push_data["actorId"] = actor_id
        outcome = fcm_client.send_to_tokens(
            tokens=tokens,
            title=push_title(title, actor)[:160],
            body=body[:500],
            data=push_data,
        )
        if outcome.invalid_tokens:
            db.execute(
                update(DevicePushToken)
                .where(DevicePushToken.fcm_token.in_(outcome.invalid_tokens))
                .values(is_active=False)
            )

        record = PushNotification(
            id=notification_id,
            user_id=recipient_id,
            actor_id=actor_id,
            notification_type=notification_type,
            title=title[:160],
            body=body[:500],
            data_payload=payload_data,
            fcm_status=outcome.status,
            fcm_error=outcome.error,
        )
        db.add(record)
        db.commit()
        db.refresh(record)

        serialized = self._serialize(record, actor=actor)
        realtime_hub.send_to_user_sync(
            recipient_id,
            "notification",
            serialized.model_dump(mode="json"),
        )
        return serialized

    def notify_new_follower(
        self,
        db: Session,
        follower: User,
        recipient_id: str,
    ) -> None:
        if recipient_id == follower.id:
            return
        self.dispatch_notification(
            db=db,
            recipient_id=recipient_id,
            notification_type="new_follower",
            title="started following you",
            body=f"@{follower.username} is now following you",
            data={"userId": follower.id, "username": follower.username},
            actor_id=follower.id,
        )

    def notify_follow_request(
        self,
        db: Session,
        requester: User,
        recipient_id: str,
    ) -> None:
        if recipient_id == requester.id:
            return
        self.dispatch_notification(
            db=db,
            recipient_id=recipient_id,
            notification_type="follow_request",
            title="requested to follow you",
            body=f"@{requester.username} wants to follow your private account",
            data={
                "requesterId": requester.id,
                "userId": requester.id,
                "username": requester.username,
            },
            actor_id=requester.id,
        )

    def notify_follow_request_accepted(
        self,
        db: Session,
        accepter: User,
        requester_id: str,
    ) -> None:
        if requester_id == accepter.id:
            return
        self.dispatch_notification(
            db=db,
            recipient_id=requester_id,
            notification_type="follow_request_accepted",
            title="accepted your follow request",
            body=f"You can now see posts from @{accepter.username}",
            data={"userId": accepter.id, "username": accepter.username},
            actor_id=accepter.id,
        )

    def notify_video_liked(
        self,
        db: Session,
        liker: User,
        video: Video,
    ) -> None:
        if video.author_id == liker.id:
            return
        self.dispatch_notification(
            db=db,
            recipient_id=video.author_id,
            notification_type="video_like",
            title="liked your post",
            body=(video.caption[:140] if video.caption else f"@{liker.username} liked your video"),
            data={"videoId": video.id, "userId": liker.id},
            actor_id=liker.id,
        )

    def notify_video_commented(
        self,
        db: Session,
        commenter: User,
        video: Video,
        comment_text: str,
        comment_id: str,
    ) -> None:
        if video.author_id == commenter.id:
            return
        preview = comment_text.strip()[:160] or f"@{commenter.username} commented on your post"
        self.dispatch_notification(
            db=db,
            recipient_id=video.author_id,
            notification_type="video_comment",
            title="commented on your post",
            body=preview,
            data={
                "videoId": video.id,
                "commentId": comment_id,
                "userId": commenter.id,
            },
            actor_id=commenter.id,
        )

    def notify_video_tagged(
        self,
        db: Session,
        tagger: User,
        recipient: User,
        video: Video,
    ) -> None:
        if recipient.id == tagger.id:
            return
        self.dispatch_notification(
            db=db,
            recipient_id=recipient.id,
            notification_type="video_tag",
            title="tagged you in a reel",
            body=(
                video.caption.strip()[:140]
                if video.caption and video.caption.strip()
                else f"@{tagger.username} tagged you in a reel"
            ),
            data={
                "videoId": video.id,
                "userId": tagger.id,
                "username": tagger.username,
            },
            actor_id=tagger.id,
        )

    def notify_followers_live_started(
        self,
        db: Session,
        host_user: User,
        room_id: str,
        room_title: str,
    ) -> int:
        follower_ids = list(
            db.scalars(
                select(Follow.follower_id).where(
                    and_(Follow.following_id == host_user.id, Follow.status == "following")
                )
            ).all()
        )
        count = 0
        for fid in follower_ids:
            self.dispatch_notification(
                db=db,
                recipient_id=fid,
                notification_type="live_started",
                title=f"{host_user.name} is LIVE now!",
                body=room_title or f"@{host_user.username} started a live stream",
                data={"roomId": room_id, "hostId": host_user.id},
                actor_id=host_user.id,
            )
            count += 1
        return count

    def notify_pk_started(
        self,
        db: Session,
        battle_id: str,
        host_a: User,
        host_b: User,
    ) -> None:
        self.dispatch_notification(
            db=db,
            recipient_id=host_b.id,
            notification_type="pk_started",
            title="PK Battle Started!",
            body=f"Your PK Battle against {host_a.name} (@{host_a.username}) is live now!",
            data={"battleId": battle_id, "opponentId": host_a.id},
            actor_id=host_a.id,
        )
        self.dispatch_notification(
            db=db,
            recipient_id=host_a.id,
            notification_type="pk_started",
            title="PK Battle Matched!",
            body=f"You are battling {host_b.name} (@{host_b.username}) right now!",
            data={"battleId": battle_id, "opponentId": host_b.id},
            actor_id=host_b.id,
        )

    def notify_dm_received(
        self,
        db: Session,
        sender: User,
        recipient_id: str,
        conversation_id: str,
        unread_from_sender: int,
    ) -> None:
        """Phone alert for a new message. It never contains the message itself, only
        "1 new message" / "3 new messages", and it is not added to Notifications."""
        if settings_service.is_blocked(db, sender.id, recipient_id):
            return
        preferences = settings_service.get_preferences(db, recipient_id)
        if preferences.notifyMuteAll or not preferences.notifyMessages:
            return
        count = max(1, unread_from_sender)
        tokens = list(
            db.scalars(
                select(DevicePushToken.fcm_token).where(
                    and_(DevicePushToken.user_id == recipient_id, DevicePushToken.is_active.is_(True))
                )
            ).all()
        )
        if not tokens:
            return
        outcome = fcm_client.send_to_tokens(
            tokens=tokens,
            title=sender.username or sender.name,
            body=f"{count} new message" if count == 1 else f"{count} new messages",
            data={
                "type": "dm_received",
                "conversationId": conversation_id,
                "senderId": sender.id,
                "senderUsername": sender.username,
                "count": str(count),
            },
        )
        if outcome.invalid_tokens:
            db.execute(
                update(DevicePushToken)
                .where(DevicePushToken.fcm_token.in_(outcome.invalid_tokens))
                .values(is_active=False)
            )
            db.commit()

    def notify_chat_room_invite(
        self,
        db: Session,
        sender: User,
        recipient_id: str,
        room_id: str,
        topic: str,
    ) -> None:
        """Tapping it opens the chat room itself."""
        self.dispatch_notification(
            db=db,
            recipient_id=recipient_id,
            notification_type="chat_room_invite",
            title=f"{sender.name} invited you to a chat room",
            body=topic[:180],
            data={"roomId": room_id, "senderId": sender.id, "senderUsername": sender.username},
            actor_id=sender.id,
        )

    def notify_gift_received(
        self,
        db: Session,
        sender: User,
        recipient_id: str,
        gift_name: str,
        quantity: int,
        diamonds_credited: int,
        room_id: str | None = None,
    ) -> None:
        self.dispatch_notification(
            db=db,
            recipient_id=recipient_id,
            notification_type="gift_received",
            title=f"{sender.name} sent {quantity}x {gift_name}",
            body=f"You earned +{diamonds_credited} Diamonds in your creator wallet!",
            data={
                "giftName": gift_name,
                "quantity": str(quantity),
                "diamonds": str(diamonds_credited),
                "roomId": room_id or "",
            },
            actor_id=sender.id,
        )


notification_service = NotificationService()
