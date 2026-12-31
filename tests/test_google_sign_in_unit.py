"""Sign in with Google: the server checks Google's signed proof itself, then signs in the
account with that verified email or creates one."""
from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.config import get_settings
from app.models.user import User
from app.services import google_auth
from tests.test_live_stream_unit import _user, client, db, livekit  # noqa: F401 (fixtures)

CLIENT_ID = "tivoo-web.apps.googleusercontent.com"
GOOGLE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def _google(monkeypatch):
    monkeypatch.setattr(get_settings(), "google_web_client_id", CLIENT_ID)
    # Google's public key, instead of fetching it from googleapis.com.
    monkeypatch.setattr(google_auth, "_signing_key", lambda _token: GOOGLE_KEY.public_key())


def _proof(key=GOOGLE_KEY, **overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "google-123",
        "email": "Meera.K@gmail.com",
        "email_verified": True,
        "name": "Meera K",
        "picture": "https://lh3.googleusercontent.com/a/meera",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256")


def _sign_in(client, token: str):
    return client.post("/api/auth/google", json={"idToken": token, "deviceInfo": "android"})


def test_new_google_user_gets_an_account(client, db):
    res = _sign_in(client, _proof())
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["accessToken"] and body["refreshToken"]
    user = db.query(User).filter_by(email="meera.k@gmail.com").one()
    assert user.name == "Meera K"
    assert user.avatar_url == "https://lh3.googleusercontent.com/a/meera"
    assert user.is_email_verified is True
    assert user.password_hash is None


def test_same_email_signs_into_the_existing_account(client, db):
    anna = _user(db, "anna")  # anna@example.com
    res = _sign_in(client, _proof(email="anna@example.com", name="Someone Else"))
    assert res.status_code == 200, res.text
    assert db.query(User).filter_by(email="anna@example.com").count() == 1
    db.refresh(anna)
    assert anna.name == "Anna"  # Google doesn't overwrite the profile
    assert res.json()["user"]["id"] == anna.id


@pytest.mark.parametrize(
    "token",
    [
        _proof(exp=int(time.time()) - 600, iat=int(time.time()) - 4200),  # expired
        _proof(aud="someone-elses-app.apps.googleusercontent.com"),  # made for another app
        _proof(iss="https://evil.example.com"),  # not from Google
        _proof(key=OTHER_KEY),  # forged signature
        _proof(email_verified=False),  # unverified email
        "not-a-real-token-at-all-xyz",
    ],
    ids=["expired", "other-app", "not-google", "forged", "unverified", "garbage"],
)
def test_bad_proofs_are_refused(client, db, token):
    res = _sign_in(client, token)
    assert res.status_code == 401, res.text
    assert db.query(User).count() == 0


def test_not_set_up_on_the_server(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_web_client_id", "")
    res = _sign_in(client, _proof())
    assert res.status_code == 503
