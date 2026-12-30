"""Calls to LiveKit Egress (start and stop recording a host's camera and mic).

Participant Egress records one person's camera and microphone into an MP4 without a browser,
so it is light on the server. Nothing happens when LiveKit isn't configured (tests, local dev).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
import jwt


_logger = logging.getLogger(__name__)
_TIMEOUT_SECONDS = 8.0


def _token(key: str, secret: str) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "iss": key,
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "video": {"roomRecord": True},
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def _post(method: str, body: dict) -> dict | None:
    # Imported here: live_gateway imports this module while it loads.
    from app.modules.live_gateway.livekit_admin import _credentials, _http_base

    creds = _credentials()
    if creds is None:
        return None
    url, key, secret = creds
    try:
        res = httpx.post(
            f"{_http_base(url)}/twirp/livekit.Egress/{method}",
            json=body,
            headers={"Authorization": f"Bearer {_token(key, secret)}"},
            timeout=_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        _logger.warning("LiveKit Egress %s failed: %s", method, exc.__class__.__name__)
        return None
    if res.status_code >= 400:
        _logger.warning("LiveKit Egress %s failed: HTTP %s %s", method, res.status_code, res.text[:200])
        return None
    try:
        data = res.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def start_participant_recording(room_key: str, identity: str, filepath: str) -> str | None:
    """Starts recording `identity` in `room_key` to `filepath` (on the Egress machine).

    Returns the egress id, or None when it could not start.
    """
    data = _post(
        "StartParticipantEgress",
        {
            "room_name": room_key,
            "identity": identity,
            "preset": "PORTRAIT_H264_720P_30",  # 720x1280: phones stream upright
            "file_outputs": [{"file_type": "MP4", "filepath": filepath}],
        },
    )
    if not data:
        return None
    egress_id = data.get("egress_id") or data.get("egressId")
    return str(egress_id) if egress_id else None


def stop_recording(egress_id: str) -> None:
    _post("StopEgress", {"egress_id": egress_id})
