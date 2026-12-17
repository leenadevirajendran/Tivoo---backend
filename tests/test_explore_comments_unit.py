"""Explore feed privacy, search and cross-account comment rules on in-memory SQLite."""
from __future__ import annotations

from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ForbiddenError
from app.db.session import Base
from app.models.user import Follow, User
from app.models.video import Video
from app.modules.notifications_fcm.service import notification_service
from app.schemas.video import CommentCreateRequest
from app.services.feed_service import feed_service


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(conn, _record) -> None:
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _user(db: Session, username: str, **extra) -> User:
    user = User(
        id=f"u_{username}",
        name=extra.pop("name", username.title()),
        username=username,
        email=f"{username}@example.com",
        password_hash="x",
        **extra,
    )
    db.add(user)
    db.commit()
    return user


def _video(db: Session, author: User, video_id: str, audience: str = "Public", **extra) -> Video:
    video = Video(
        id=video_id,
        author_id=author.id,
        caption=extra.pop("caption", ""),
        audience=audience,
        video_url=f"/media/{video_id}.mp4",
        **extra,
    )
    db.add(video)
    db.commit()
    return video


def _follow(db: Session, follower: User, target: User, status: str = "following") -> None:
    db.add(Follow(follower_id=follower.id, following_id=target.id, status=status))
    db.commit()


def _feed_ids(db: Session, viewer: User | None, **kwargs) -> set[str]:
    return {v.id for v in feed_service.get_feed(db, viewer=viewer, **kwargs).videos}


def test_only_me_reels_never_reach_followers(db):
    creator, follower = _user(db, "creator"), _user(db, "follower")
    _follow(db, follower, creator)
    for video_id, audience in (("pub", "Public"), ("fol", "Followers Only"), ("me", "Only Me")):
        _video(db, creator, video_id, audience)

    assert _feed_ids(db, follower) == {"pub", "fol"}
    assert _feed_ids(db, None) == {"pub"}
    assert _feed_ids(db, creator) == {"pub", "fol", "me"}


def test_search_matches_creator_and_treats_wildcards_literally(db):
    viewer, maya = _user(db, "viewer"), _user(db, "maya_live", name="Maya Rao")
    _video(db, maya, "v1", caption="Sunset")

    for query in ("maya_live", "@maya", "Rao", "sunset"):
        assert _feed_ids(db, viewer, query_text=query) == {"v1"}, query
    assert _feed_ids(db, viewer, query_text="%") == set()


def test_every_account_sees_and_can_add_comments_on_a_public_reel(db):
    creator, a, b = _user(db, "creator"), _user(db, "a_user"), _user(db, "b_user")
    video = _video(db, creator, "v1")

    for user in (creator, a, b):
        feed_service.add_comment(db, user, video.id, CommentCreateRequest(text=f"hi from {user.username}"))

    for viewer in (creator, a, b, None):
        listed = feed_service.list_comments(db, video.id, viewer)
        assert listed.total == 3
        mine = [c.userId for c in listed.comments if c.isMine]
        assert mine == ([viewer.id] if viewer else [])


@pytest.mark.parametrize("audience,private", [("Only Me", False), ("Followers Only", False), ("Public", True)])
def test_restricted_reels_block_strangers(db, audience, private):
    creator = _user(db, "creator", is_private=private)
    stranger, requester = _user(db, "stranger"), _user(db, "requester")
    _follow(db, requester, creator, status="requested")
    video = _video(db, creator, "v1", audience)
    payload = CommentCreateRequest(text="hello")
    own = feed_service.add_comment(db, creator, video.id, payload)

    for viewer in (stranger, requester):
        for action in (
            lambda: feed_service.get_video_by_id(db, video.id, viewer),
            lambda: feed_service.list_comments(db, video.id, viewer),
            lambda: feed_service.add_comment(db, viewer, video.id, payload),
            lambda: feed_service.toggle_like(db, viewer, video.id),
            lambda: feed_service.toggle_comment_like(db, viewer, own.id),
        ):
            with pytest.raises(ForbiddenError):
                action()
    with pytest.raises(ForbiddenError):
        feed_service.list_comments(db, video.id, None)


def test_follower_can_comment_on_followers_only_reel(db):
    creator, follower = _user(db, "creator"), _user(db, "follower")
    _follow(db, follower, creator)
    video = _video(db, creator, "v1", "Followers Only")
    feed_service.add_comment(db, follower, video.id, CommentCreateRequest(text="hello"))
    assert feed_service.list_comments(db, video.id, follower).total == 1


def test_deleting_a_parent_comment_recounts_replies(db):
    creator, fan = _user(db, "creator"), _user(db, "fan")
    video = _video(db, creator, "v1")
    parent = feed_service.add_comment(db, fan, video.id, CommentCreateRequest(text="parent"))
    feed_service.add_comment(
        db, creator, video.id, CommentCreateRequest(text="reply", parentCommentId=parent.id)
    )
    feed_service.add_comment(db, fan, video.id, CommentCreateRequest(text="other"))

    feed_service.delete_comment(db, fan, parent.id)

    db.refresh(video)
    assert video.comments_count == 1
    assert [c.text for c in feed_service.list_comments(db, video.id, fan).comments] == ["other"]


def test_comment_and_like_succeed_when_notification_fails(db, monkeypatch):
    creator, fan = _user(db, "creator"), _user(db, "fan")
    video = _video(db, creator, "v1")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("FCM is down")

    monkeypatch.setattr(notification_service, "dispatch_notification", _boom)

    saved = feed_service.add_comment(db, fan, video.id, CommentCreateRequest(text="hi @creator"))
    assert saved.text == "hi @creator"
    assert feed_service.list_comments(db, video.id, creator).total == 1
    assert feed_service.toggle_like(db, fan, video.id).likesCount == 1


def test_blank_comment_is_rejected():
    with pytest.raises(ValidationError):
        CommentCreateRequest(text="   \n ")
    assert CommentCreateRequest(text="  hi ").text == "hi"
