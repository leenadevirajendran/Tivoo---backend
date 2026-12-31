"""Checks the sign-in proof (ID token) that "Sign in with Google" gives the app.

The app never tells the server who signed in; it hands over Google's signed token and the
server checks it against Google's public keys: genuine signature, issued by Google, made
for Tivoo's client ID, not expired, and the email verified by Google.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt

from app.core.config import get_settings
from app.core.exceptions import ServiceUnavailableError, UnauthorizedError

GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    name: str
    picture: str


def allowed_client_ids() -> list[str]:
    """GOOGLE_WEB_CLIENT_ID, comma separated (the iOS client ID joins it later)."""
    raw = get_settings().google_web_client_id
    return [part.strip() for part in raw.split(",") if part.strip()]


@lru_cache(maxsize=1)
def _jwks_client() -> jwt.PyJWKClient:
    # Caches Google's keys and refetches when a token names a key it doesn't have yet.
    return jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_keys=True, lifespan=3600, timeout=10)


def _signing_key(id_token: str) -> Any:
    return _jwks_client().get_signing_key_from_jwt(id_token).key


def verify_google_id_token(id_token: str) -> GoogleIdentity:
    client_ids = allowed_client_ids()
    if not client_ids:
        raise ServiceUnavailableError("Google sign-in is not set up on the server yet")
    try:
        key = _signing_key(id_token)
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=client_ids,
            issuer=GOOGLE_ISSUERS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=60,
        )
    except jwt.PyJWKClientConnectionError as exc:
        raise ServiceUnavailableError("Couldn't reach Google. Please try again.") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Google sign-in failed. Please try again.") from exc

    email = str(claims.get("email") or "").strip().lower()
    verified = claims.get("email_verified") in (True, "true")
    if not email or not verified:
        raise UnauthorizedError("Your Google account's email isn't verified")
    return GoogleIdentity(
        subject=str(claims["sub"]),
        email=email,
        name=str(claims.get("name") or "").strip(),
        picture=str(claims.get("picture") or "").strip(),
    )
