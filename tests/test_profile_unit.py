from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ConflictError
from app.db.session import Base
from app.models.user import User
from app.models.video import Video  # noqa: F401 - ensures videos table is registered
from app.schemas.profile import UpdateProfileRequest
from app.services.profile_service import profile_service


@pytest.fixture()
def sqlite_db() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_local()
    try:
        yield db
    finally:
        db.close()


def _make_png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), color=(255, 200, 40)).save(buf, format="PNG")
    return buf.getvalue()


def test_profile_extended_fields_and_username_check(sqlite_db: Session) -> None:
    user1 = User(id="u1", name="Leena", username="leena_live", email="leena@example.com")
    user2 = User(id="u2", name="Other", username="taken_name", email="other@example.com")
    sqlite_db.add_all([user1, user2])
    sqlite_db.commit()

    payload = UpdateProfileRequest(
        name="Leena Raj",
        username="leena_new",
        bio="Creator bio",
        links=["tivoo.app", "https://youtube.com/@leena"],
        gender="Female",
        dateOfBirth="1998-04-15",
        category="Music",
    )
    updated = profile_service.update_profile(sqlite_db, user1, payload)
    assert updated.name == "Leena Raj"
    assert updated.username == "leena_new"
    assert updated.links == ["https://tivoo.app", "https://youtube.com/@leena"]
    assert updated.gender == "Female"
    assert updated.dateOfBirth == date(1998, 4, 15)
    assert updated.category == "Music"
    assert updated.postsCount == 0

    own_avail = profile_service.check_username_availability(sqlite_db, "leena_new", viewer_id="u1")
    assert own_avail.available is True

    taken = profile_service.check_username_availability(sqlite_db, "taken_name", viewer_id="u1")
    assert taken.available is False

    invalid = profile_service.check_username_availability(sqlite_db, "ab", viewer_id="u1")
    assert invalid.available is False

    with pytest.raises(ConflictError):
        profile_service.update_profile(sqlite_db, user1, UpdateProfileRequest(username="taken_name"))

    cleared = profile_service.update_profile(
        sqlite_db, user1, UpdateProfileRequest(dateOfBirth="", links=[])
    )
    assert cleared.dateOfBirth is None
    assert cleared.links == []


def test_avatar_and_cover_delete_clears_url_and_local_file(
    sqlite_db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        user = User(id="u1", name="Leena", username="leena_live", email="leena@example.com")
        sqlite_db.add(user)
        sqlite_db.commit()

        uploaded = profile_service.update_profile_image(
            sqlite_db, user, _make_png_bytes(), kind="avatar"
        )
        assert uploaded.avatarUrl.startswith("/media/profiles/u1/avatar_")
        rel = uploaded.avatarUrl.removeprefix("/media/")
        assert (tmp_path / rel).exists()

        deleted = profile_service.delete_profile_image(sqlite_db, user, kind="avatar")
        assert deleted.avatarUrl == ""
        assert not (tmp_path / rel).exists()

        # Deleting again when already empty / missing file on disk must still succeed cleanly
        deleted_again = profile_service.delete_profile_image(sqlite_db, user, kind="cover")
        assert deleted_again.coverBackgroundUrl == ""
    finally:
        get_settings.cache_clear()


def test_search_excludes_viewer_and_follow_decline_remove_flows(sqlite_db: Session) -> None:
    viewer = User(id="u_view", name="Viewer", username="viewer", email="v@example.com")
    pub = User(
        id="u_pub",
        name="Public Creator",
        username="pub_creator",
        email="p@example.com",
        is_private=False,
        followers_count=20,
    )
    priv = User(
        id="u_priv",
        name="Private Creator",
        username="priv_creator",
        email="pr@example.com",
        is_private=True,
        followers_count=5,
    )
    sqlite_db.add_all([viewer, pub, priv])
    sqlite_db.commit()

    # Empty search returns popular profiles excluding viewer
    suggested = profile_service.search_profiles(sqlite_db, query_text="", viewer_id=viewer.id)
    assert [u.id for u in suggested] == ["u_pub", "u_priv"]

    # Public follow is instant and increments counts
    rel_pub = profile_service.follow_user(sqlite_db, viewer, pub.id)
    assert rel_pub.status == "following"
    assert viewer.following_count == 1
    assert pub.followers_count == 21

    # Private follow is requested, then declined
    rel_priv = profile_service.follow_user(sqlite_db, viewer, priv.id)
    assert rel_priv.status == "requested"
    pending = profile_service.list_pending_requests(sqlite_db, priv)
    assert [p.userId for p in pending.items] == [viewer.id]

    declined = profile_service.decline_follow_request(sqlite_db, priv, viewer.id)
    assert declined.status == "notFollowing"
    assert profile_service.list_pending_requests(sqlite_db, priv).total == 0

    # Re-request -> accept -> remove follower decrements counts
    profile_service.follow_user(sqlite_db, viewer, priv.id)
    accepted = profile_service.accept_follow_request(sqlite_db, priv, viewer.id)
    assert accepted.theyFollowMe is True
    assert priv.followers_count == 6
    assert viewer.following_count == 2

    removed = profile_service.remove_follower(sqlite_db, priv, viewer.id)
    assert removed.theyFollowMe is False
    assert priv.followers_count == 5
    assert viewer.following_count == 1
