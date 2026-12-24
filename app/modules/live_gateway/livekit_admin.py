"""Server-side calls to a self-hosted LiveKit, and checks on the webhooks it sends.

LiveKit is optional at runtime: when LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET are
not set (local development, tests) the calls below do nothing.
"""
from __future__ import annotations
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import threading

import httpx
import jwt

from app.core.config import get_settings

_logger = logging.getLogger(__name__)
_TIMEOUT_SECONDS = 5.0


def _credentials() -> tuple[str, str, str] | None:
    settings = get_settings()
    url = settings.livekit_url.strip()
    key = settings.livekit_api_key.strip()
    secret = settings.livekit_api_secret.strip()
    if not (url and key and secret):
        return None
    return url, key, secret


def _http_base(url: str) -> str:
    """LIVEKIT_URL is the wss:// address apps use; the server API is the same host over https."""
    if url.startswith("wss://"):
        url = "https://" + url[len("wss://"):]
    elif url.startswith("ws://"):
        url = "http://" + url[len("ws://"):]
    return url.rstrip("/")


def _admin_token(key: str, secret: str, room_key: str) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "iss": key,
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "video": {"roomAdmin": True, "room": room_key},
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def _call(method: str, room_key: str, body: dict) -> None:
    creds = _credentials()
    if creds is None:
        return
    url, key, secret = creds
    try:
        response = httpx.post(
            f"{_http_base(url)}/twirp/livekit.RoomService/{method}",
            json=body,
            headers={"Authorization": f"Bearer {_admin_token(key, secret, room_key)}"},
            timeout=_TIMEOUT_SECONDS,
        )
        # 404 means the participant or room is already gone, which is what we wanted.
        if response.status_code >= 400 and response.status_code != 404:
            _logger.warning("LiveKit %s failed: HTTP %s", method, response.status_code)
    except httpx.HTTPError as exc:
        _logger.warning("LiveKit %s failed: %s", method, exc.__class__.__name__)


def _in_background(method: str, room_key: str, body: dict) -> None:
    if _credentials() is None:
        return
    threading.Thread(target=_call, args=(method, room_key, body), daemon=True).start()


def remove_participant(room_key: str, identity: str) -> None:
    """Disconnect one person from the LiveKit room (their app also gets viewer_removed)."""
    _in_background("RemoveParticipant", room_key, {"room": room_key, "identity": identity})


def close_room(room_key: str) -> None:
    """Disconnect everyone once the host ends the live."""
    _in_background("DeleteRoom", room_key, {"room": room_key})


def verify_webhook(body: bytes, authorization: str) -> bool:
    """LiveKit signs each webhook: a JWT made with our API secret that carries the body's sha256."""
    creds = _credentials()
    if creds is None or not authorization:
        return False
    _, key, secret = creds
    token = authorization.removeprefix("Bearer ").strip()
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={"verify_aud": False, "require": ["iss", "exp"]},
            leeway=30,
        )
    except jwt.PyJWTError:
        return False
    if claims.get("iss") != key:
        return False
    expected = base64.b64encode(hashlib.sha256(body).digest()).decode("ascii")
    return hmac.compare_digest(str(claims.get("sha256", "")), expected)


def set_can_publish(room_key: str, identity: str, can_publish: bool) -> None:
    """Let one person speak (or stop them) without reconnecting: used for party-room seats."""
    _in_background(
        "UpdateParticipant",
        room_key,
        {
            "room": room_key,
            "identity": identity,
            "permission": {
                "canSubscribe": True,
                "canPublish": can_publish,
                "canPublishData": can_publish,
            },
        },
    )
