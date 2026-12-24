"""Party (chat) rooms: nine-seat audio rooms built on live rooms.

Who may speak is decided here: only people on a seat get a LiveKit pass that can
publish, and seat changes update their LiveKit permission at once (no reconnect).
"""
from __future__ import annotations

import secrets

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.security import utc_now
from app.models.user import User
from app.modules.live_gateway import livekit_admin
from app.modules.live_gateway.media_tokens import (
    build_rtmp_urls,
    generate_stream_key,
    issue_rtc_credentials,
)
from app.modules.live_gateway.models import LiveParticipant, LiveRoom
from app.modules.live_gateway.schemas import RtcTokenResponse
from app.modules.live_gateway.service import live_gateway_service
from app.modules.party_rooms.models import PartyRoom, PartySeat, PartySeatRequest
from app.modules.party_rooms.schemas import (
    PARTY_SEAT_COUNT,
    CreatePartyRoomRequest,
    PartyJoinResponse,
    PartyRoomDetailResponse,
    PartyRoomListResponse,
    PartyRoomResponse,
    PartySeatRequestResponse,
    PartySeatResponse,
    PartyUser,
)
from app.realtime.connection_manager import realtime_hub
from app.services.settings_service import settings_service

HOST_SEAT = 0


def _user(u: User) -> PartyUser:
    return PartyUser(
        userId=u.id,
        name=u.name,
        username=u.username,
        avatarUrl=u.avatar_url or "",
        isVerified=bool(u.is_verified),
    )


class PartyRoomService:
    # ── Reading ─────────────────────────────────────────────────────────────

    @staticmethod
    def _seats(db: Session, room: LiveRoom) -> list[PartySeatResponse]:
        rows = db.execute(
            select(PartySeat, User)
            .join(User, User.id == PartySeat.user_id)
            .where(PartySeat.room_id == room.id)
            .order_by(PartySeat.seat_index)
        ).all()
        return [
            PartySeatResponse(
                **_user(u).model_dump(),
                index=seat.seat_index,
                isHost=u.id == room.host_id,
                micOn=seat.mic_on,
            )
            for seat, u in rows
        ]

    def _serialize(self, db: Session, room: LiveRoom, party: PartyRoom) -> PartyRoomResponse:
        return PartyRoomResponse(
            id=room.id,
            host=_user(room.host),
            topic=party.topic,
            tag=party.tag,
            status=room.status,
            seats=self._seats(db, room),
            listenerCount=room.viewer_count,
            startedAt=room.started_at,
            allowChat=room.allow_chat,
            allowGifts=room.allow_gifts,
        )

    def _detail(self, db: Session, room: LiveRoom, party: PartyRoom, viewer: User) -> PartyRoomDetailResponse:
        base = self._serialize(db, room, party)
        is_host = room.host_id == viewer.id
        my_seat = next((s.index for s in base.seats if s.userId == viewer.id), None)
        my_request = db.scalar(
            select(PartySeatRequest)
            .where(and_(PartySeatRequest.room_id == room.id, PartySeatRequest.user_id == viewer.id))
            .order_by(PartySeatRequest.created_at.desc())
            .limit(1)
        )
        pending: list[PartySeatRequestResponse] = []
        if is_host:
            pending = self._pending_requests(db, room.id)
        return PartyRoomDetailResponse(
            **base.model_dump(),
            isHost=is_host,
            mySeatIndex=my_seat,
            myRequestStatus=my_request.status if my_request else None,
            pendingRequests=pending,
        )

    @staticmethod
    def _request_response(req: PartySeatRequest, u: User) -> PartySeatRequestResponse:
        return PartySeatRequestResponse(
            **_user(u).model_dump(),
            id=req.id,
            seatIndex=req.seat_index,
            status=req.status,  # type: ignore[arg-type]
            createdAt=req.created_at,
        )

    def _pending_requests(self, db: Session, room_id: str) -> list[PartySeatRequestResponse]:
        rows = db.execute(
            select(PartySeatRequest, User)
            .join(User, User.id == PartySeatRequest.user_id)
            .where(and_(PartySeatRequest.room_id == room_id, PartySeatRequest.status == "pending"))
            .order_by(PartySeatRequest.created_at)
        ).all()
        return [self._request_response(r, u) for r, u in rows]

    def _load(self, db: Session, room_id: str, *, lock: bool = False) -> tuple[LiveRoom, PartyRoom]:
        query = select(LiveRoom).options(joinedload(LiveRoom.host)).where(LiveRoom.id == room_id)
        if lock:
            query = query.with_for_update()
        room = db.scalar(query)
        party = db.get(PartyRoom, room_id) if room else None
        if not room or not party:
            raise NotFoundError("Chat room not found")
        return room, party

    def _load_open(self, db: Session, room_id: str, *, lock: bool = False) -> tuple[LiveRoom, PartyRoom]:
        room, party = self._load(db, room_id, lock=lock)
        if room.status == "ended":
            raise BadRequestError("This chat room has ended")
        return room, party

    @staticmethod
    def _require_host(room: LiveRoom, user: User) -> None:
        if room.host_id != user.id:
            raise ForbiddenError("Only the host can do this")

    @staticmethod
    def _check_can_view(db: Session, room: LiveRoom, user: User) -> None:
        if room.host_id == user.id:
            return
        if settings_service.is_blocked(db, user.id, room.host_id):
            raise ForbiddenError("This chat room isn't available")
        if not settings_service.can_watch_live(db, user.id, room.host_id):
            raise ForbiddenError("This account is private. Follow them to join their rooms.")

    def list_rooms(self, db: Session, viewer_id: str | None) -> PartyRoomListResponse:
        conditions = [LiveRoom.status == "live"]
        hidden_private = settings_service.hidden_private_host_ids(db, viewer_id)
        if hidden_private:
            conditions.append(LiveRoom.host_id.not_in(hidden_private))
        if viewer_id:
            blocked = settings_service.blocked_ids(db, viewer_id)
            if blocked:
                conditions.append(LiveRoom.host_id.not_in(blocked))
        rows = db.execute(
            select(LiveRoom, PartyRoom)
            .join(PartyRoom, PartyRoom.room_id == LiveRoom.id)
            .options(joinedload(LiveRoom.host))
            .where(*conditions)
            .order_by(LiveRoom.viewer_count.desc(), LiveRoom.created_at.desc())
            .limit(100)
        ).all()
        return PartyRoomListResponse(rooms=[self._serialize(db, r, p) for r, p in rows])

    def get_room(self, db: Session, viewer: User, room_id: str) -> PartyRoomDetailResponse:
        room, party = self._load(db, room_id)
        self._check_can_view(db, room, viewer)
        return self._detail(db, room, party, viewer)

    # ── Create, join, passes ───────────────────────────────────────────────

    def create_room(self, db: Session, host: User, payload: CreatePartyRoomRequest) -> PartyJoinResponse:
        # One open room per host: a forgotten one is closed first.
        for old in db.scalars(
            select(LiveRoom)
            .join(PartyRoom, PartyRoom.room_id == LiveRoom.id)
            .where(and_(LiveRoom.host_id == host.id, LiveRoom.status != "ended"))
        ).all():
            live_gateway_service.end_room(db, host, old.id)

        room_key = f"party_{secrets.token_hex(8)}"
        keys = generate_stream_key()
        ingest, hls, _ = build_rtmp_urls(room_key, keys.raw_key)
        now = utc_now()
        topic = payload.topic.strip() or "Let's party together 💕"
        room = LiveRoom(
            host_id=host.id,
            room_key=room_key,
            title=topic,
            category="Party",
            provider="livekit",
            status="live",
            stream_key_hash=keys.digest,
            stream_key_masked=keys.masked_key,
            rtmp_ingest_url=ingest,
            playback_hls_url=hls,
            allow_chat=True,
            allow_gifts=True,
            allow_pk=False,
            started_at=now,
            last_heartbeat_at=now,
        )
        db.add(room)
        db.flush()
        db.add(PartyRoom(room_id=room.id, topic=topic, tag=(payload.tag.strip() or "Audio Party")[:40]))
        db.add(LiveParticipant(room_id=room.id, user_id=host.id, role="host", is_active=True))
        db.add(PartySeat(room_id=room.id, user_id=host.id, seat_index=HOST_SEAT, mic_on=True))
        db.commit()
        room, party = self._load(db, room.id)
        self._announce_list(room.id, "live")
        return PartyJoinResponse(room=self._detail(db, room, party, host), rtc=self._token(room, host, True))

    def join_room(self, db: Session, user: User, room_id: str) -> PartyJoinResponse:
        room, _ = self._load_open(db, room_id)
        self._check_can_view(db, room, user)
        # Shared checks (removed by host, private, blocked), viewer count and presence.
        live_gateway_service.join_room(db, user, room_id)
        room, party = self._load(db, room_id)
        seated = self._seat_of(db, room.id, user.id) is not None
        return PartyJoinResponse(room=self._detail(db, room, party, user), rtc=self._token(room, user, seated))

    def issue_token(self, db: Session, user: User, room_id: str) -> RtcTokenResponse:
        """A fresh pass (e.g. after a reconnect); it can speak only while on a seat."""
        room, _ = self._load_open(db, room_id)
        self._check_can_view(db, room, user)
        seated = self._seat_of(db, room.id, user.id) is not None
        return self._token(room, user, seated)

    @staticmethod
    def _token(room: LiveRoom, user: User, can_speak: bool) -> RtcTokenResponse:
        creds = issue_rtc_credentials(
            provider=room.provider,
            room_key=room.room_key,
            identity=user.id,
            display_name=user.name,
            can_publish=can_speak,
        )
        return RtcTokenResponse(
            provider=creds.provider,
            roomId=room.id,
            roomKey=room.room_key,
            identity=user.id,
            role="host" if room.host_id == user.id else ("cohost" if can_speak else "viewer"),
            token=creds.token,
            serverUrl=creds.server_url,
            appId=creds.app_id,
            playbackHlsUrl=room.playback_hls_url,
            expiresAt=creds.expires_at,
        )

    # ── Seats ───────────────────────────────────────────────────────────────

    @staticmethod
    def _seat_of(db: Session, room_id: str, user_id: str) -> PartySeat | None:
        return db.scalar(
            select(PartySeat).where(and_(PartySeat.room_id == room_id, PartySeat.user_id == user_id))
        )

    @staticmethod
    def _free_seat(db: Session, room_id: str, wanted: int | None) -> int | None:
        taken = set(db.scalars(select(PartySeat.seat_index).where(PartySeat.room_id == room_id)).all())
        if wanted is not None and wanted not in taken:
            return wanted
        return next((i for i in range(1, PARTY_SEAT_COUNT) if i not in taken), None)

    @staticmethod
    def _is_present(db: Session, room_id: str, user_id: str) -> bool:
        return (
            db.scalar(
                select(LiveParticipant.id).where(
                    and_(
                        LiveParticipant.room_id == room_id,
                        LiveParticipant.user_id == user_id,
                        LiveParticipant.is_active.is_(True),
                    )
                )
            )
            is not None
        )

    def request_seat(self, db: Session, user: User, room_id: str, seat_index: int | None) -> PartyRoomDetailResponse:
        room, party = self._load_open(db, room_id, lock=True)
        if room.host_id == user.id:
            raise BadRequestError("You're the host: you already have a seat")
        if not self._is_present(db, room.id, user.id):
            raise BadRequestError("Join the room first")
        if self._seat_of(db, room.id, user.id):
            raise ConflictError("You're already on a seat")
        existing = db.scalar(
            select(PartySeatRequest).where(
                and_(
                    PartySeatRequest.room_id == room.id,
                    PartySeatRequest.user_id == user.id,
                    PartySeatRequest.status == "pending",
                )
            )
        )
        if existing is None:
            if self._free_seat(db, room.id, None) is None:
                raise ConflictError("All seats are taken")
            existing = PartySeatRequest(room_id=room.id, user_id=user.id, seat_index=seat_index)
            db.add(existing)
        else:
            existing.seat_index = seat_index
        db.commit()
        realtime_hub.send_to_user_sync(
            room.host_id,
            "party_seat_request",
            {"roomId": room.id, "request": self._request_response(existing, user).model_dump(mode="json")},
        )
        return self._detail(db, room, party, user)

    def cancel_request(self, db: Session, user: User, room_id: str) -> PartyRoomDetailResponse:
        room, party = self._load(db, room_id, lock=True)
        changed = self._close_requests(db, room.id, user.id, "cancelled")
        db.commit()
        if changed:
            self._notify_request(room, user.id, "cancelled", None)
        return self._detail(db, room, party, user)

    @staticmethod
    def _close_requests(db: Session, room_id: str, user_id: str, status: str) -> bool:
        rows = db.scalars(
            select(PartySeatRequest).where(
                and_(
                    PartySeatRequest.room_id == room_id,
                    PartySeatRequest.user_id == user_id,
                    PartySeatRequest.status == "pending",
                )
            )
        ).all()
        for r in rows:
            r.status = status
            r.decided_at = utc_now()
        return bool(rows)

    def approve(self, db: Session, host: User, room_id: str, user_id: str, seat_index: int | None) -> PartyRoomDetailResponse:
        room, party = self._load_open(db, room_id, lock=True)
        self._require_host(room, host)
        req = db.scalar(
            select(PartySeatRequest).where(
                and_(
                    PartySeatRequest.room_id == room.id,
                    PartySeatRequest.user_id == user_id,
                    PartySeatRequest.status == "pending",
                )
            )
        )
        if req is None:
            raise NotFoundError("No pending request from this person")
        if not self._is_present(db, room.id, user_id):
            req.status = "cancelled"
            req.decided_at = utc_now()
            db.commit()
            raise BadRequestError("They already left the room")
        index = self._free_seat(db, room.id, seat_index if seat_index is not None else req.seat_index)
        if index is None:
            raise ConflictError("All seats are taken")
        req.status = "approved"
        req.decided_at = utc_now()
        db.add(PartySeat(room_id=room.id, user_id=user_id, seat_index=index, mic_on=True))
        db.commit()
        livekit_admin.set_can_publish(room.room_key, user_id, True)
        self._notify_request(room, user_id, "approved", index)
        self._broadcast_seats(db, room)
        return self._detail(db, room, party, host)

    def reject(self, db: Session, host: User, room_id: str, user_id: str) -> PartyRoomDetailResponse:
        room, party = self._load(db, room_id, lock=True)
        self._require_host(room, host)
        if not self._close_requests(db, room.id, user_id, "rejected"):
            raise NotFoundError("No pending request from this person")
        db.commit()
        self._notify_request(room, user_id, "rejected", None)
        return self._detail(db, room, party, host)

    def leave_seat(self, db: Session, user: User, room_id: str) -> PartyRoomDetailResponse:
        room, party = self._load(db, room_id, lock=True)
        if room.host_id == user.id:
            raise BadRequestError("The host keeps seat 1. End the room to leave.")
        seat = self._seat_of(db, room.id, user.id)
        if seat is None:
            raise BadRequestError("You're not on a seat")
        db.delete(seat)
        db.commit()
        livekit_admin.set_can_publish(room.room_key, user.id, False)
        self._broadcast_seats(db, room)
        return self._detail(db, room, party, user)

    def remove_from_seat(self, db: Session, host: User, room_id: str, seat_index: int) -> PartyRoomDetailResponse:
        room, party = self._load(db, room_id, lock=True)
        self._require_host(room, host)
        if seat_index == HOST_SEAT:
            raise BadRequestError("You can't remove yourself from your seat")
        seat = db.scalar(
            select(PartySeat).where(and_(PartySeat.room_id == room.id, PartySeat.seat_index == seat_index))
        )
        if seat is None:
            raise NotFoundError("That seat is empty")
        user_id = seat.user_id
        db.delete(seat)
        db.commit()
        livekit_admin.set_can_publish(room.room_key, user_id, False)
        realtime_hub.send_to_user_sync(
            user_id, "party_seat_request_updated", {"roomId": room.id, "userId": user_id, "status": "removed", "seatIndex": None}
        )
        self._broadcast_seats(db, room)
        return self._detail(db, room, party, host)

    def set_mic(self, db: Session, user: User, room_id: str, seat_index: int, mic_on: bool) -> PartyRoomDetailResponse:
        """Your own mic on/off; the host may also mute (not unmute) someone else."""
        room, party = self._load_open(db, room_id, lock=True)
        seat = db.scalar(
            select(PartySeat).where(and_(PartySeat.room_id == room.id, PartySeat.seat_index == seat_index))
        )
        if seat is None:
            raise NotFoundError("That seat is empty")
        if seat.user_id != user.id:
            if room.host_id != user.id:
                raise ForbiddenError("You can only change your own mic")
            if mic_on:
                raise ForbiddenError("Only they can turn their mic back on")
        seat.mic_on = mic_on
        db.commit()
        self._broadcast_seats(db, room)
        return self._detail(db, room, party, user)

    def end_room(self, db: Session, host: User, room_id: str) -> PartyRoomResponse:
        room, party = self._load(db, room_id)
        self._require_host(room, host)
        live_gateway_service.end_room(db, host, room.id)  # calls on_room_ended
        room, party = self._load(db, room_id)
        return self._serialize(db, room, party)

    # ── Hooks from the live gateway ────────────────────────────────────────

    def is_party_room(self, db: Session, room_id: str) -> bool:
        return db.get(PartyRoom, room_id) is not None

    def is_seated(self, db: Session, room_id: str, user_id: str) -> bool:
        return self._seat_of(db, room_id, user_id) is not None

    def on_user_left(self, db: Session, room: LiveRoom, user_id: str) -> None:
        """Someone left or was removed: free their seat and drop their request."""
        if db.get(PartyRoom, room.id) is None or user_id == room.host_id:
            return
        seat = self._seat_of(db, room.id, user_id)
        had_request = self._close_requests(db, room.id, user_id, "cancelled")
        if seat is not None:
            db.delete(seat)
        if seat is None and not had_request:
            return
        db.commit()
        if had_request:
            self._notify_request(room, user_id, "cancelled", None)
        if seat is not None:
            self._broadcast_seats(db, room)

    def on_room_ended(self, db: Session, room_id: str) -> None:
        if db.get(PartyRoom, room_id) is None:
            return
        for seat in db.scalars(select(PartySeat).where(PartySeat.room_id == room_id)).all():
            db.delete(seat)
        for req in db.scalars(
            select(PartySeatRequest).where(
                and_(PartySeatRequest.room_id == room_id, PartySeatRequest.status == "pending")
            )
        ).all():
            req.status = "cancelled"
            req.decided_at = utc_now()
        db.commit()
        self._announce_list(room_id, "ended")

    # ── Realtime ────────────────────────────────────────────────────────────

    def _broadcast_seats(self, db: Session, room: LiveRoom) -> None:
        realtime_hub.broadcast_room_sync(
            room.id,
            "party_seats_updated",
            {"roomId": room.id, "seats": [s.model_dump(mode="json") for s in self._seats(db, room)]},
        )

    @staticmethod
    def _notify_request(room: LiveRoom, user_id: str, status: str, seat_index: int | None) -> None:
        payload = {"roomId": room.id, "userId": user_id, "status": status, "seatIndex": seat_index}
        realtime_hub.send_to_user_sync(user_id, "party_seat_request_updated", payload)
        realtime_hub.send_to_user_sync(room.host_id, "party_seat_request_updated", payload)

    @staticmethod
    def _announce_list(room_id: str, status: str) -> None:
        realtime_hub.broadcast_all_users_sync("party_rooms_changed", {"roomId": room_id, "status": status})


party_room_service = PartyRoomService()
