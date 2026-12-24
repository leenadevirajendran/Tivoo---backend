from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.security import get_current_user, get_optional_current_user
from app.db.session import get_db
from app.models.user import User
from app.modules.live_gateway.schemas import RtcTokenResponse
from app.modules.party_rooms.schemas import (
    CreatePartyRoomRequest,
    PartyApproveBody,
    PartyJoinResponse,
    PartyMicBody,
    PartyRoomDetailResponse,
    PartyRoomListResponse,
    PartyRoomResponse,
    PartySeatRequestBody,
)
from app.modules.party_rooms.service import party_room_service

router = APIRouter(prefix="/api/party", tags=["Party (Chat) Rooms"])


@router.get("/rooms", response_model=PartyRoomListResponse)
def list_party_rooms(
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomListResponse:
    """Open chat rooms (private hosts only for their followers; blocked people left out)."""
    return party_room_service.list_rooms(db, current_user.id if current_user else None)


@router.post("/rooms", response_model=PartyJoinResponse, status_code=status.HTTP_201_CREATED)
def create_party_room(
    payload: CreatePartyRoomRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyJoinResponse:
    """Open a room: you take seat 1 and get a pass that can speak."""
    return party_room_service.create_room(db, current_user, payload)


@router.get("/rooms/{room_id}", response_model=PartyRoomDetailResponse)
def get_party_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.get_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/join", response_model=PartyJoinResponse)
def join_party_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyJoinResponse:
    """Join as a listener (or back on your seat). Leave with POST /api/live/rooms/{id}/leave."""
    return party_room_service.join_room(db, current_user, room_id)


@router.post("/rooms/{room_id}/token", response_model=RtcTokenResponse)
def party_room_token(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RtcTokenResponse:
    return party_room_service.issue_token(db, current_user, room_id)


@router.post("/rooms/{room_id}/seat-requests", response_model=PartyRoomDetailResponse)
def request_party_seat(
    room_id: str,
    payload: PartySeatRequestBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.request_seat(db, current_user, room_id, payload.seatIndex)


@router.delete("/rooms/{room_id}/seat-requests", response_model=PartyRoomDetailResponse)
def cancel_party_seat_request(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.cancel_request(db, current_user, room_id)


@router.post("/rooms/{room_id}/seat-requests/{user_id}/approve", response_model=PartyRoomDetailResponse)
def approve_party_seat_request(
    room_id: str,
    user_id: str,
    payload: PartyApproveBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.approve(db, current_user, room_id, user_id, payload.seatIndex)


@router.post("/rooms/{room_id}/seat-requests/{user_id}/reject", response_model=PartyRoomDetailResponse)
def reject_party_seat_request(
    room_id: str,
    user_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.reject(db, current_user, room_id, user_id)


@router.post("/rooms/{room_id}/seats/leave", response_model=PartyRoomDetailResponse)
def leave_party_seat(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    """Step down from your seat and keep listening."""
    return party_room_service.leave_seat(db, current_user, room_id)


@router.post("/rooms/{room_id}/seats/{seat_index}/remove", response_model=PartyRoomDetailResponse)
def remove_from_party_seat(
    room_id: str,
    seat_index: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.remove_from_seat(db, current_user, room_id, seat_index)


@router.post("/rooms/{room_id}/seats/{seat_index}/mic", response_model=PartyRoomDetailResponse)
def set_party_mic(
    room_id: str,
    seat_index: int,
    payload: PartyMicBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomDetailResponse:
    return party_room_service.set_mic(db, current_user, room_id, seat_index, payload.micOn)


@router.post("/rooms/{room_id}/end", response_model=PartyRoomResponse)
def end_party_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PartyRoomResponse:
    """Host only. End-of-room numbers: GET /api/live/rooms/{id}/summary."""
    return party_room_service.end_room(db, current_user, room_id)
