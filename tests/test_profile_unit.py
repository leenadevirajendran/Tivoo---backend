from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ConflictError, ForbiddenError
from app.db.session import Base
from app.models.user import User
from app.models.video import Video  # noqa: F401 - ensures videos table is registered
from app.modules.notifications_fcm.service import notification_service
from app.schemas.profile import UpdateProfileRequest
from app.schemas.video import CommentCreateRequest
from app.services.feed_service import feed_service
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

    # Public follow is instant and reconciles counts with the follows table (ignoring stale 20/5)
    rel_pub = profile_service.follow_user(sqlite_db, viewer, pub.id)
    assert rel_pub.status == "following"
    assert rel_pub.followerCount == 1
    assert viewer.following_count == 1
    assert pub.followers_count == 1

    # Private follow is requested, then declined
    rel_priv = profile_service.follow_user(sqlite_db, viewer, priv.id)
    assert rel_priv.status == "requested"
    pending = profile_service.list_pending_requests(sqlite_db, priv)
    assert [p.userId for p in pending.items] == [viewer.id]

    declined = profile_service.decline_follow_request(sqlite_db, priv, viewer.id)
    assert declined.status == "notFollowing"
    assert profile_service.list_pending_requests(sqlite_db, priv).total == 0

    # Re-request -> accept -> remove follower keeps counts exact to follows(status='following')
    profile_service.follow_user(sqlite_db, viewer, priv.id)
    accepted = profile_service.accept_follow_request(sqlite_db, priv, viewer.id)
    assert accepted.theyFollowMe is True
    assert accepted.followerCount == 0  # viewer does not have priv following them
    assert priv.followers_count == 1
    assert viewer.following_count == 2

    removed = profile_service.remove_follower(sqlite_db, priv, viewer.id)
    assert removed.theyFollowMe is False
    assert priv.followers_count == 0
    assert viewer.following_count == 1


def test_private_account_posts_counts_and_notifications(sqlite_db: Session) -> None:
    alice = User(
        id="u_alice",
        name="Alice",
        username="alice",
        email="alice@example.com",
        avatar_url="/media/alice.jpg",
        followers_count=999,
        following_count=888,
    )
    bob = User(
        id="u_bob",
        name="Bob",
        username="bob",
        email="bob@example.com",
        avatar_url="/media/bob.jpg",
    )
    sqlite_db.add_all([alice, bob])
    sqlite_db.commit()

    # Stale cached counters (999/888) are ignored: serialized profile computes 0/0 from follows
    alice_prof = profile_service.serialize_profile(sqlite_db, alice, viewer_id=bob.id)
    assert alice_prof.followersCountNum == 0
    assert alice_prof.followingCount == 0

    # Alice toggles private account via PATCH /api/profiles/me handler
    updated = profile_service.update_profile(
        sqlite_db, alice, UpdateProfileRequest(isPrivate=True)
    )
    assert updated.isPrivate is True

    # Add a public video authored by Alice
    vid = Video(
        id="vid_1",
        author_id=alice.id,
        caption="Alice secret reel",
        category="Entertainment",
        audience="Public",
        storage_backend="local",
        raw_storage_key="videos/vid_1/raw.mp4",
        video_storage_key="videos/vid_1/raw.mp4",
        video_url="/media/videos/vid_1/raw.mp4",
    )
    sqlite_db.add(vid)
    sqlite_db.commit()

    # Non-follower Bob cannot see Alice's posts or fetch her video
    non_follower_feed = feed_service.get_feed(sqlite_db, viewer=bob, author_id=alice.id)
    assert non_follower_feed.total == 0
    try:
        feed_service.get_video_by_id(sqlite_db, vid.id, bob)
        assert False, "Expected ForbiddenError for private account video"
    except ForbiddenError:
        pass

    # Bob requests to follow Alice -> creates follow_request notification for Alice
    req_rel = profile_service.follow_user(sqlite_db, bob, alice.id)
    assert req_rel.status == "requested"
    # The request is saved (and pushed), but the app shows it in the "Follow requests" row,
    # not in the Notifications list or its badge.
    from app.modules.notifications_fcm.models import PushNotification
    saved = sqlite_db.query(PushNotification).filter_by(user_id=alice.id).one()
    assert saved.notification_type == "follow_request" and saved.actor_id == bob.id
    alice_notifs = notification_service.list_notifications(sqlite_db, alice)
    assert alice_notifs.unreadCount == 0 and alice_notifs.notifications == []

    # Alice accepts Bob's request -> creates follow_request_accepted notification for Bob
    profile_service.accept_follow_request(sqlite_db, alice, bob.id)
    bob_notifs = notification_service.list_notifications(sqlite_db, bob)
    assert bob_notifs.notifications[0].notificationType == "follow_request_accepted"
    assert bob_notifs.notifications[0].actorName == "Alice"
    assert bob_notifs.notifications[0].actorAvatar == "/media/alice.jpg"

    # Now approved follower Bob can see Alice's video, like it, and comment -> notifications created
    follower_feed = feed_service.get_feed(sqlite_db, viewer=bob, author_id=alice.id)
    assert follower_feed.total == 1
    feed_service.toggle_like(sqlite_db, bob, vid.id)
    feed_service.add_comment(sqlite_db, bob, vid.id, CommentCreateRequest(text="Nice!"))

    # Mark one read and check unreadCount updates
    alice_notifs = notification_service.list_notifications(sqlite_db, alice)
    types = [n.notificationType for n in alice_notifs.notifications]
    assert types[:2] == ["video_comment", "video_like"]
    assert alice_notifs.unreadCount == 2
    res_read = notification_service.mark_read(
        sqlite_db, alice, notification_id=alice_notifs.notifications[0].id
    )
    assert res_read.unreadCount == 1

    # Unfollow + public follow -> new_follower notification
    profile_service.unfollow_user(sqlite_db, bob, alice.id)
    profile_service.update_profile(sqlite_db, alice, UpdateProfileRequest(isPrivate=False))
    profile_service.follow_user(sqlite_db, bob, alice.id)
    alice_notifs_after = notification_service.list_notifications(sqlite_db, alice)
    assert alice_notifs_after.notifications[0].notificationType == "new_follower"
    assert alice_notifs_after.unreadCount == 2
