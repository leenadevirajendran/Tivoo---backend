from __future__ import annotations
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, object_session

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.security import utc_now
from app.models.user import User
from app.modules.live_gateway.media_tokens import issue_rtc_credentials
from app.modules.live_gateway.models import LiveRoom
from app.modules.notifications_fcm.service import notification_service
from app.modules.pk_battle.models import PkBattle, PkQueueEntry, PkScoreEvent
from app.modules.pk_battle.schemas import (
    PK_DURATIONS,
    PK_INVITE_SECONDS,
    PK_RESULT_SECONDS,
    PkAcceptRequest,
    PkBattleListResponse,
    PkBattleResponse,
    PkChallengeRequest,
    PkGifterSummary,
    PkHostSummary,
    PkMediaResponse,
    PkQueueJoinRequest,
    PkQueueMatchResponse,
)
from app.realtime.connection_manager import realtime_hub
from app.services.settings_service import settings_service

# A host waiting for a random match re-sends "join" while the search screen is open;
# an entry not refreshed for this long is dropped, so nobody is matched with a closed app.
QUEUE_STALE_SECONDS = 90
TOP_GIFTERS_PER_SIDE = 3


class PkBattleService:
    """PK battles between two hosts who are both live: invites, random match, timer and result.

    The server owns the clock and the score. Battles end on time from `tick()` (called every
    few seconds), a host ending their live forfeits, and gifts add points in wallet_gifts.
    """

    # ── Validation ──────────────────────────────────────────────────────────

    @staticmethod
    def _validate_duration(requested: int | None) -> int:
        duration = requested if requested is not None else 300
        if duration not in PK_DURATIONS:
            raise BadRequestError("Choose a 3, 5 or 10 minute battle")
        return duration

    @staticmethod
    def _require_live_room(db: Session, host_id: str, room_id: str | None, *, mine: bool) -> LiveRoom:
        """Both hosts must be live, in their own room, with PK allowed."""
        if not room_id:
            raise BadRequestError("Go live first to start a PK battle" if mine else "That creator isn't live right now")
        room = db.get(LiveRoom, room_id)
        if not room or room.host_id != host_id or room.status != "live":
            raise BadRequestError("Go live first to start a PK battle" if mine else "That creator isn't live right now")
        if not room.allow_pk:
            raise ForbiddenError("PK is turned off in this live" if mine else "That creator has PK turned off")
        return room

    def _ensure_not_battling(self, db: Session, host_id: str, *, mine: bool) -> None:
        active = db.scalar(
            select(PkBattle).where(
                and_(
                    PkBattle.status == "active",
                    or_(PkBattle.host_a_id == host_id, PkBattle.host_b_id == host_id),
                )
            )
        )
        if active:
            active = self.auto_finalize_if_expired(db, active)
            if active.status == "active":
                raise ConflictError(
                    "You're already in a PK battle" if mine else "That creator is already in a PK battle"
                )

    # ── Serialization ───────────────────────────────────────────────────────

    @staticmethod
    def _remaining_seconds(battle: PkBattle) -> int:
        if battle.status != "active" or not battle.ends_at:
            return 0
        return max(0, int((battle.ends_at - utc_now()).total_seconds()))

    @staticmethod
    def _top_gifters(db: Session, battle_id: str, host_id: str) -> list[PkGifterSummary]:
        points = func.sum(PkScoreEvent.points_added).label("points")
        rows = db.execute(
            select(User, points)
            .join(PkScoreEvent, PkScoreEvent.sender_id == User.id)
            .where(and_(PkScoreEvent.battle_id == battle_id, PkScoreEvent.target_host_id == host_id))
            .group_by(User.id)
            .order_by(points.desc())
            .limit(TOP_GIFTERS_PER_SIDE)
        ).all()
        return [
            PkGifterSummary(
                id=user.id,
                name=user.name,
                username=user.username,
                avatarUrl=user.avatar_url or "",
                points=int(total or 0),
            )
            for user, total in rows
        ]

    @classmethod
    def serialize_battle(cls, battle: PkBattle) -> PkBattleResponse:
        host_a = battle.host_a
        host_b = battle.host_b
        cover_a = (battle.room_a.cover_url if (battle.room_a and battle.room_a.cover_url) else "") or (host_a.avatar_url if host_a else "")
        cover_b = (battle.room_b.cover_url if (battle.room_b and battle.room_b.cover_url) else "") or (host_b.avatar_url if host_b else "")
        db = object_session(battle)
        with_gifters = db is not None and battle.status in ("active", "ended")
        gifters_a = cls._top_gifters(db, battle.id, battle.host_a_id) if with_gifters else []
        gifters_b = cls._top_gifters(db, battle.id, battle.host_b_id) if with_gifters else []
        ended_early = bool(
            battle.status == "ended"
            and battle.ended_at
            and battle.ends_at
            and battle.ended_at < battle.ends_at - timedelta(seconds=1)
        )
        return PkBattleResponse(
            id=battle.id,
            status=battle.status,
            durationSeconds=battle.duration_seconds,
            secondsLeft=cls._remaining_seconds(battle),
            coverUrl=cover_a or cover_b,
            hostA=PkHostSummary(
                id=battle.host_a_id,
                name=host_a.name if host_a else "Host A",
                username=host_a.username if host_a else "host_a",
                avatarUrl=host_a.avatar_url if host_a else "",
                coverUrl=cover_a,
                roomId=battle.room_a_id,
                score=battle.host_a_score,
                topGifters=gifters_a,
            ),
            hostB=PkHostSummary(
                id=battle.host_b_id,
                name=host_b.name if host_b else "Host B",
                username=host_b.username if host_b else "host_b",
                avatarUrl=host_b.avatar_url if host_b else "",
                coverUrl=cover_b,
                roomId=battle.room_b_id,
                score=battle.host_b_score,
                topGifters=gifters_b,
            ),
            winnerId=battle.winner_id,
            isDraw=battle.is_draw,
            startedAt=battle.started_at,
            endsAt=battle.ends_at,
            endedAt=battle.ended_at,
            createdAt=battle.created_at,
            inviteExpiresAt=(
                battle.created_at + timedelta(seconds=PK_INVITE_SECONDS) if battle.status == "pending" else None
            ),
            resultEndsAt=(
                battle.ended_at + timedelta(seconds=PK_RESULT_SECONDS)
                if battle.status == "ended" and battle.ended_at
                else None
            ),
            endedEarly=ended_early,
        )

    @staticmethod
    def _load(db: Session, battle_id: str, *, lock: bool = False) -> PkBattle | None:
        query = (
            select(PkBattle)
            .options(
                joinedload(PkBattle.host_a),
                joinedload(PkBattle.host_b),
                joinedload(PkBattle.room_a),
                joinedload(PkBattle.room_b),
            )
            .where(PkBattle.id == battle_id)
        )
        if lock:
            query = query.with_for_update()
        return db.scalar(query)

    # ── Realtime ────────────────────────────────────────────────────────────

    @staticmethod
    def _broadcast_battle_event(battle: PkBattle, event_type: str, data: dict) -> None:
        realtime_hub.broadcast_room_sync(f"pk:{battle.id}", event_type, data)
        if battle.room_a_id:
            realtime_hub.broadcast_room_sync(battle.room_a_id, event_type, data)
        if battle.room_b_id and battle.room_b_id != battle.room_a_id:
            realtime_hub.broadcast_room_sync(battle.room_b_id, event_type, data)

    @staticmethod
    def _notify_invite_update(battle: PkBattle) -> None:
        """Tells both hosts an invite is no longer waiting (declined, cancelled or expired)."""
        data = {"battleId": battle.id, "status": battle.status, "hostAId": battle.host_a_id, "hostBId": battle.host_b_id}
        realtime_hub.send_to_user_sync(battle.host_a_id, "pk_invite_updated", data)
        realtime_hub.send_to_user_sync(battle.host_b_id, "pk_invite_updated", data)

    # ── Ending ──────────────────────────────────────────────────────────────

    @classmethod
    def finalize_battle(cls, db: Session, battle: PkBattle, *, forfeit_by: str | None = None) -> PkBattle:
        """Settles the result from the server's scores. A host who leaves loses (forfeit)."""
        if battle.status == "ended":
            return battle

        battle.status = "ended"
        battle.ended_at = utc_now()
        if forfeit_by in (battle.host_a_id, battle.host_b_id):
            battle.winner_id = battle.host_b_id if forfeit_by == battle.host_a_id else battle.host_a_id
            battle.is_draw = False
        elif battle.host_a_score > battle.host_b_score:
            battle.winner_id = battle.host_a_id
            battle.is_draw = False
        elif battle.host_b_score > battle.host_a_score:
            battle.winner_id = battle.host_b_id
            battle.is_draw = False
        else:
            battle.winner_id = None
            battle.is_draw = True

        db.commit()
        db.refresh(battle)

        payload = cls.serialize_battle(battle).model_dump(mode="json")
        cls._broadcast_battle_event(battle, "pk_ended", payload)
        return battle

    @classmethod
    def auto_finalize_if_expired(cls, db: Session, battle: PkBattle) -> PkBattle:
        if battle.status == "active" and battle.ends_at and utc_now() >= battle.ends_at:
            return cls.finalize_battle(db, battle)
        return battle

    def tick(self, db: Session) -> int:
        """Runs every few seconds: ends battles whose time is up, expires unanswered invites
        and drops random-match searches from apps that went away. Returns how many changed."""
        now = utc_now()
        changed = 0

        due = list(
            db.scalars(
                select(PkBattle).where(and_(PkBattle.status == "active", PkBattle.ends_at <= now))
            ).all()
        )
        for battle in due:
            self.finalize_battle(db, battle)
            changed += 1

        expired = list(
            db.scalars(
                select(PkBattle).where(
                    and_(
                        PkBattle.status == "pending",
                        PkBattle.created_at <= now - timedelta(seconds=PK_INVITE_SECONDS),
                    )
                )
            ).all()
        )
        for battle in expired:
            battle.status = "expired"
            battle.ended_at = now
        stale_queue = list(
            db.scalars(
                select(PkQueueEntry).where(
                    and_(
                        PkQueueEntry.status == "waiting",
                        PkQueueEntry.updated_at <= now - timedelta(seconds=QUEUE_STALE_SECONDS),
                    )
                )
            ).all()
        )
        for entry in stale_queue:
            entry.status = "cancelled"
        if expired or stale_queue:
            db.commit()
        for battle in expired:
            self._notify_invite_update(battle)
        return changed + len(expired) + len(stale_queue)

    def forfeit_for_room(self, db: Session, room_id: str) -> None:
        """Called after a live ends: its host loses an active battle and its invites close."""
        battles = list(
            db.scalars(
                select(PkBattle).where(
                    and_(
                        PkBattle.status.in_(("active", "pending")),
                        or_(PkBattle.room_a_id == room_id, PkBattle.room_b_id == room_id),
                    )
                )
            ).all()
        )
        for battle in battles:
            if battle.status == "active":
                leaver = battle.host_a_id if battle.room_a_id == room_id else battle.host_b_id
                self.finalize_battle(db, battle, forfeit_by=leaver)
            else:
                battle.status = "cancelled"
                battle.ended_at = utc_now()
                db.commit()
                self._notify_invite_update(battle)
        entries = list(
            db.scalars(
                select(PkQueueEntry).where(
                    and_(PkQueueEntry.room_id == room_id, PkQueueEntry.status == "waiting")
                )
            ).all()
        )
        if entries:
            for entry in entries:
                entry.status = "cancelled"
            db.commit()

    # ── Starting ────────────────────────────────────────────────────────────

    def _start(self, db: Session, battle: PkBattle) -> PkBattleResponse:
        """Battle becomes active: other invites of both hosts close, both leave the queue."""
        now = utc_now()
        battle.status = "active"
        battle.started_at = now
        battle.ends_at = now + timedelta(seconds=battle.duration_seconds)
        hosts = (battle.host_a_id, battle.host_b_id)
        others = list(
            db.scalars(
                select(PkBattle).where(
                    and_(
                        PkBattle.status == "pending",
                        PkBattle.id != battle.id,
                        or_(PkBattle.host_a_id.in_(hosts), PkBattle.host_b_id.in_(hosts)),
                    )
                )
            ).all()
        )
        for other in others:
            other.status = "cancelled"
            other.ended_at = now
        for entry in db.scalars(
            select(PkQueueEntry).where(
                and_(PkQueueEntry.host_id.in_(hosts), PkQueueEntry.status == "waiting")
            )
        ).all():
            entry.status = "matched"
            entry.matched_battle_id = battle.id
        db.commit()

        loaded = self._load(db, battle.id)
        serialized = self.serialize_battle(loaded)
        payload = serialized.model_dump(mode="json")
        self._broadcast_battle_event(loaded, "pk_started", payload)
        # The hosts also hear it on their own socket, in case the live socket is reconnecting.
        realtime_hub.send_to_user_sync(loaded.host_a_id, "pk_started", payload)
        realtime_hub.send_to_user_sync(loaded.host_b_id, "pk_started", payload)
        for other in others:
            self._notify_invite_update(other)
        notification_service.notify_pk_started(
            db=db,
            battle_id=loaded.id,
            host_a=loaded.host_a,
            host_b=loaded.host_b,
        )
        return serialized

    def join_matchmaking_queue(
        self,
        db: Session,
        host: User,
        payload: PkQueueJoinRequest,
    ) -> PkQueueMatchResponse:
        duration = self._validate_duration(payload.durationSeconds)
        room = self._require_live_room(db, host.id, payload.roomId, mine=True)
        self._ensure_not_battling(db, host.id, mine=True)
        now = utc_now()

        my_entry = db.scalar(
            select(PkQueueEntry).where(PkQueueEntry.host_id == host.id).with_for_update()
        )
        if my_entry is None:
            my_entry = PkQueueEntry(host_id=host.id)
            db.add(my_entry)
        my_entry.room_id = room.id
        my_entry.preferred_duration_seconds = duration
        my_entry.status = "waiting"
        my_entry.matched_battle_id = None
        my_entry.updated_at = now

        candidates = list(
            db.scalars(
                select(PkQueueEntry)
                .where(
                    and_(
                        PkQueueEntry.status == "waiting",
                        PkQueueEntry.host_id != host.id,
                        PkQueueEntry.updated_at > now - timedelta(seconds=QUEUE_STALE_SECONDS),
                    )
                )
                .order_by(PkQueueEntry.created_at.asc())
                .limit(20)
                .with_for_update()
            ).all()
        )
        opponent_entry: PkQueueEntry | None = None
        for entry in candidates:
            their_room = db.get(LiveRoom, entry.room_id) if entry.room_id else None
            if not their_room or their_room.status != "live" or not their_room.allow_pk:
                entry.status = "cancelled"
                continue
            if settings_service.is_blocked(db, host.id, entry.host_id):
                continue
            opponent_entry = entry
            break

        if opponent_entry is None:
            db.commit()
            return PkQueueMatchResponse(matched=False, queueStatus="waiting", battle=None)

        battle = PkBattle(
            host_a_id=opponent_entry.host_id,
            host_b_id=host.id,
            room_a_id=opponent_entry.room_id,
            room_b_id=room.id,
            status="pending",
            duration_seconds=min(duration, opponent_entry.preferred_duration_seconds),
        )
        db.add(battle)
        db.flush()
        serialized = self._start(db, battle)
        return PkQueueMatchResponse(matched=True, queueStatus="matched", battle=serialized)

    def leave_matchmaking_queue(self, db: Session, host: User) -> PkQueueMatchResponse:
        entry = db.scalar(select(PkQueueEntry).where(PkQueueEntry.host_id == host.id))
        if entry and entry.status == "waiting":
            entry.status = "cancelled"
            db.commit()
        return PkQueueMatchResponse(matched=False, queueStatus="cancelled", battle=None)

    def create_challenge(
        self,
        db: Session,
        host_a: User,
        payload: PkChallengeRequest,
    ) -> PkBattleResponse:
        if payload.opponentUserId == host_a.id:
            raise BadRequestError("You cannot start a PK battle with yourself")
        opponent = db.get(User, payload.opponentUserId)
        if not opponent or not opponent.is_active:
            raise NotFoundError("Opponent creator not found")
        if (
            settings_service.is_blocked(db, host_a.id, opponent.id)
            or not settings_service.get_preferences(db, opponent.id).liveAllowInvitations
        ):
            raise ForbiddenError("This creator is not accepting invitations")

        duration = self._validate_duration(payload.durationSeconds)
        room_a = self._require_live_room(db, host_a.id, payload.roomId, mine=True)
        opponent_room_id = payload.opponentRoomId or db.scalar(
            select(LiveRoom.id)
            .where(and_(LiveRoom.host_id == opponent.id, LiveRoom.status == "live"))
            .order_by(LiveRoom.started_at.desc())
            .limit(1)
        )
        room_b = self._require_live_room(db, opponent.id, opponent_room_id, mine=False)
        self._ensure_not_battling(db, host_a.id, mine=True)
        self._ensure_not_battling(db, opponent.id, mine=False)

        # One invite at a time: a new invite replaces the host's earlier unanswered one.
        now = utc_now()
        replaced = list(
            db.scalars(
                select(PkBattle).where(and_(PkBattle.host_a_id == host_a.id, PkBattle.status == "pending"))
            ).all()
        )
        for old in replaced:
            old.status = "cancelled"
            old.ended_at = now

        battle = PkBattle(
            host_a_id=host_a.id,
            host_b_id=opponent.id,
            room_a_id=room_a.id,
            room_b_id=room_b.id,
            status="pending",
            duration_seconds=duration,
        )
        db.add(battle)
        db.commit()
        for old in replaced:
            self._notify_invite_update(old)
        loaded = self._load(db, battle.id)
        serialized = self.serialize_battle(loaded)
        realtime_hub.send_to_user_sync(opponent.id, "pk_challenge", serialized.model_dump(mode="json"))
        return serialized

    def accept_challenge(
        self,
        db: Session,
        host_b: User,
        battle_id: str,
        payload: PkAcceptRequest | None = None,
    ) -> PkBattleResponse:
        battle = self._load(db, battle_id, lock=True)
        if not battle:
            raise NotFoundError("PK battle not found")
        if battle.host_b_id != host_b.id:
            raise ForbiddenError("Only the invited host can accept this PK battle")
        if battle.status != "pending":
            raise BadRequestError("This invite is no longer available")
        if battle.created_at <= utc_now() - timedelta(seconds=PK_INVITE_SECONDS):
            battle.status = "expired"
            battle.ended_at = utc_now()
            db.commit()
            self._notify_invite_update(battle)
            raise BadRequestError("This invite has expired")

        if payload and payload.roomId:
            battle.room_b_id = self._require_live_room(db, host_b.id, payload.roomId, mine=True).id
        self._require_live_room(db, host_b.id, battle.room_b_id, mine=True)
        self._require_live_room(db, battle.host_a_id, battle.room_a_id, mine=False)
        self._ensure_not_battling(db, host_b.id, mine=True)
        self._ensure_not_battling(db, battle.host_a_id, mine=False)
        return self._start(db, battle)

    def decline_challenge(self, db: Session, actor: User, battle_id: str) -> PkBattleResponse:
        """The invited host declines, or the host who sent it cancels."""
        battle = self._load(db, battle_id, lock=True)
        if not battle:
            raise NotFoundError("PK battle not found")
        if actor.id not in (battle.host_a_id, battle.host_b_id):
            raise ForbiddenError("Only battle participants may decline or cancel")
        if battle.status != "pending":
            raise BadRequestError("This invite is no longer available")
        battle.status = "cancelled" if actor.id == battle.host_a_id else "declined"
        battle.ended_at = utc_now()
        db.commit()
        db.refresh(battle)
        self._notify_invite_update(battle)
        return self.serialize_battle(battle)

    def end_battle(self, db: Session, actor: User, battle_id: str) -> PkBattleResponse:
        battle = self._load(db, battle_id, lock=True)
        if not battle:
            raise NotFoundError("PK battle not found")
        if actor.id not in (battle.host_a_id, battle.host_b_id):
            raise ForbiddenError("Only the two hosts can end this battle")
        if battle.status == "pending":
            return self.decline_challenge(db, actor, battle_id)
        if battle.status != "active":
            return self.serialize_battle(battle)
        ended = self.finalize_battle(db, battle)
        return self.serialize_battle(ended)

    # ── Reading ─────────────────────────────────────────────────────────────

    def get_battle(self, db: Session, battle_id: str) -> PkBattleResponse:
        battle = self._load(db, battle_id)
        if not battle:
            raise NotFoundError("PK battle not found")
        battle = self.auto_finalize_if_expired(db, battle)
        return self.serialize_battle(battle)

    def get_media(self, db: Session, user: User, battle_id: str, room_id: str) -> PkMediaResponse:
        """A watch-only pass to the *other* host's live, for someone in `room_id`.

        The identity is prefixed with `pk_`, so it never counts as a viewer of that live.
        """
        battle = self._load(db, battle_id)
        if not battle:
            raise NotFoundError("PK battle not found")
        battle = self.auto_finalize_if_expired(db, battle)
        if battle.status != "active":
            raise BadRequestError("This PK battle is not running")
        if room_id == battle.room_a_id:
            other_room, other_host = battle.room_b, battle.host_b_id
        elif room_id == battle.room_b_id:
            other_room, other_host = battle.room_a, battle.host_a_id
        else:
            raise BadRequestError("This live is not part of the battle")
        if other_room is None or other_room.status != "live":
            raise BadRequestError("The other host isn't live right now")
        if user.id != other_host and settings_service.is_blocked(db, user.id, other_host):
            raise ForbiddenError("This live stream isn't available")
        if user.id not in (battle.host_a_id, battle.host_b_id) and not settings_service.can_watch_live(
            db, user.id, other_host
        ):
            raise ForbiddenError("This account is private")

        identity = f"pk_{user.id}"
        creds = issue_rtc_credentials(
            provider=other_room.provider,
            room_key=other_room.room_key,
            identity=identity,
            display_name=user.name,
            can_publish=False,
        )
        return PkMediaResponse(
            battleId=battle.id,
            provider=creds.provider,
            roomId=other_room.id,
            roomKey=other_room.room_key,
            hostId=other_host,
            identity=identity,
            token=creds.token,
            serverUrl=creds.server_url,
            expiresAt=creds.expires_at,
        )

    @staticmethod
    def opponent_room_id(db: Session, room_id: str) -> str | None:
        """The other live in this live's active battle, if it is in one."""
        row = db.execute(
            select(PkBattle.room_a_id, PkBattle.room_b_id).where(
                and_(
                    PkBattle.status == "active",
                    or_(PkBattle.room_a_id == room_id, PkBattle.room_b_id == room_id),
                )
            )
        ).first()
        if row is None:
            return None
        return row.room_b_id if row.room_a_id == room_id else row.room_a_id

    @staticmethod
    def active_battle_ids_for_rooms(db: Session, room_ids: list[str]) -> dict[str, str]:
        """room id -> active battle id, for the PK badge on live cards."""
        if not room_ids:
            return {}
        rows = db.execute(
            select(PkBattle.id, PkBattle.room_a_id, PkBattle.room_b_id).where(
                and_(
                    PkBattle.status == "active",
                    or_(PkBattle.room_a_id.in_(room_ids), PkBattle.room_b_id.in_(room_ids)),
                )
            )
        ).all()
        found: dict[str, str] = {}
        for battle_id, room_a, room_b in rows:
            for room_id in (room_a, room_b):
                if room_id in room_ids:
                    found[room_id] = battle_id
        return found

    def list_battles(
        self,
        db: Session,
        status_filter: str = "active",
        page: int = 1,
        page_size: int = 20,
        viewer_id: str | None = None,
    ) -> PkBattleListResponse:
        conditions = []
        if status_filter != "all":
            conditions.append(PkBattle.status == status_filter)
        hidden = settings_service.hidden_private_host_ids(db, viewer_id)
        if viewer_id:
            hidden |= settings_service.blocked_ids(db, viewer_id)
        if hidden:
            visible = and_(PkBattle.host_a_id.not_in(hidden), PkBattle.host_b_id.not_in(hidden))
            if viewer_id:
                # Your own battles always show, even against someone private you don't follow.
                visible = or_(visible, PkBattle.host_a_id == viewer_id, PkBattle.host_b_id == viewer_id)
            conditions.append(visible)

        total = int(
            db.scalar(select(func.count()).select_from(PkBattle).where(*conditions)) or 0
        )
        rows = list(
            db.scalars(
                select(PkBattle)
                .options(
                    joinedload(PkBattle.host_a),
                    joinedload(PkBattle.host_b),
                    joinedload(PkBattle.room_a),
                    joinedload(PkBattle.room_b),
                )
                .where(*conditions)
                .order_by(PkBattle.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
        )
        updated = [self.auto_finalize_if_expired(db, row) for row in rows]
        if status_filter == "active":
            updated = [b for b in updated if b.status == "active"]
            total = len(updated)
        return PkBattleListResponse(
            battles=[self.serialize_battle(b) for b in updated],
            total=total,
            page=page,
            pageSize=page_size,
            hasMore=(page * page_size) < total,
        )


pk_battle_service = PkBattleService()
