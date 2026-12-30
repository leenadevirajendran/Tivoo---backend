from __future__ import annotations

import io
import uuid

from fastapi import UploadFile
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import Base
from app.models.user import User
from app.models.video import Video
from app.modules.notifications_fcm.models import PushNotification
from app.schemas.video import CommentCreateRequest
from app.services import feed_service as feed_service_module
from app.services.feed_service import feed_service
from app.services.transcoder_service import VideoProbeResult


def _uid() -> str:
    return uuid.uuid4().hex[:10]


def test_cross_account_like_count_and_drift_reconciliation():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)

    db = TestingSession()
    try:
        creator = User(
            id=f"u_{_uid()}",
            name="Leena Raj",
            username="leenaraj",
            email="leena@example.com",
            password_hash="x",
        )
        account_a = User(
            id=f"u_{_uid()}",
            name="Account A",
            username="acc_a",
            email="a@example.com",
            password_hash="x",
        )
        account_b = User(
            id=f"u_{_uid()}",
            name="Account B",
            username="acc_b",
            email="b@example.com",
            password_hash="x",
        )
        video = Video(
            id=f"v_{_uid()}",
            author_id=creator.id,
            caption="#Dance",
            category="Dance",
            audience="Public",
            video_url="/media/videos/v1/video.mp4",
            likes_count=0,
        )
        db.add_all([creator, account_a, account_b, video])
        db.commit()

        # Account A likes -> count = 1; Account B feed sees likes=1, isLiked=False
        res_a = feed_service.toggle_like(db, account_a, video.id)
        assert res_a.isLiked is True
        assert res_a.likesCount == 1

        feed_b = feed_service.get_feed(db, viewer=account_b, feed_type="for_you")
        assert len(feed_b.videos) == 1
        assert feed_b.videos[0].likes == 1
        assert feed_b.videos[0].isLiked is False

        # Even if stored video.likes_count drifts, get_feed and toggle_like stay authoritative
        video.likes_count = 999
        db.commit()
        feed_a_drift = feed_service.get_feed(db, viewer=account_a, feed_type="for_you")
        assert feed_a_drift.videos[0].likes == 1

        res_b = feed_service.toggle_like(db, account_b, video.id)
        assert res_b.isLiked is True
        assert res_b.likesCount == 2

        feed_a_after = feed_service.get_feed(db, viewer=account_a, feed_type="for_you")
        assert feed_a_after.videos[0].likes == 2
        assert feed_a_after.videos[0].isLiked is True
    finally:
        db.close()
        engine.dispose()


def test_upload_video_notifies_tagged_and_mentioned_users(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)

    monkeypatch.setattr(
        feed_service_module.transcoder_service,
        "probe_video",
        lambda _path: VideoProbeResult(duration_seconds=5.0, width=1080, height=1920, has_audio=True),
    )
    monkeypatch.setattr(
        feed_service_module.transcoder_service,
        "extract_thumbnail",
        lambda _src, _dst: False,
    )
    monkeypatch.setattr(
        feed_service_module.transcoder_service,
        "enqueue_transcode",
        lambda _vid, _path, _vol=1.0, _edits=None: None,
    )
    monkeypatch.setattr(
        feed_service_module.storage_service,
        "save_local_file",
        lambda _src, key: f"/storage/{key}",
    )

    db = TestingSession()
    try:
        creator = User(
            id=f"u_{_uid()}",
            name="Leena Raj",
            username="leenaraj",
            email="leena@example.com",
            password_hash="x",
        )
        alice = User(
            id=f"u_{_uid()}",
            name="Alice",
            username="alice",
            email="alice@example.com",
            password_hash="x",
        )
        bob = User(
            id=f"u_{_uid()}",
            name="Bob",
            username="bob",
            email="bob@example.com",
            password_hash="x",
        )
        db.add_all([creator, alice, bob])
        db.commit()

        # Public upload with both caption @mention and explicit tagged_usernames (+ self-tag skipped)
        res = feed_service.upload_video(
            db=db,
            author=creator,
            video_file=UploadFile(filename="clip.mp4", file=io.BytesIO(b"fake-mp4-data")),
            thumbnail_file=None,
            caption="Check this out @alice and @leenaraj",
            category="Dance",
            audience="Public",
            allow_comments=True,
            allow_downloads=True,
            allow_share=True,
            location=None,
            music_title=None,
            snap_lens_name=None,
            tagged_usernames="bob,unknown_user,@alice",
        )

        tag_notifs = db.scalars(
            select(PushNotification).where(PushNotification.notification_type == "video_tag")
        ).all()
        notified_ids = {n.user_id for n in tag_notifs}
        assert notified_ids == {alice.id, bob.id}
        for notif in tag_notifs:
            assert notif.actor_id == creator.id
            assert notif.data_payload.get("videoId") == res.id

        # "Only Me" reels must not notify anyone
        feed_service.upload_video(
            db=db,
            author=creator,
            video_file=UploadFile(filename="private.mp4", file=io.BytesIO(b"fake-mp4-data")),
            thumbnail_file=None,
            caption="Private draft @alice",
            category="Dance",
            audience="Only Me",
            allow_comments=True,
            allow_downloads=True,
            allow_share=True,
            location=None,
            music_title=None,
            snap_lens_name=None,
            tagged_usernames="bob",
        )
        tag_notifs_after = db.scalars(
            select(PushNotification).where(PushNotification.notification_type == "video_tag")
        ).all()
        assert len(tag_notifs_after) == 2
    finally:
        db.close()
        engine.dispose()


def test_add_comment_updates_count_and_notifies_mentions():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, class_=Session, autocommit=False, autoflush=False)

    db = TestingSession()
    try:
        creator = User(
            id=f"u_{_uid()}",
            name="Leena Raj",
            username="leenaraj",
            email="leena@example.com",
            password_hash="x",
        )
        commenter = User(
            id=f"u_{_uid()}",
            name="Krish",
            username="krish",
            email="krish@example.com",
            password_hash="x",
        )
        bob = User(
            id=f"u_{_uid()}",
            name="Bob",
            username="bob",
            email="bob@example.com",
            password_hash="x",
        )
        video = Video(
            id=f"v_{_uid()}",
            author_id=creator.id,
            caption="#Dance",
            category="Dance",
            audience="Public",
            video_url="/media/videos/v1/video.mp4",
            comments_count=0,
        )
        db.add_all([creator, commenter, bob, video])
        db.commit()

        feed_service.add_comment(
            db=db,
            viewer=commenter,
            video_id=video.id,
            payload=CommentCreateRequest(text="Great energy @bob and @leenaraj!"),
        )

        db.refresh(video)
        assert video.comments_count == 1

        notifs = db.scalars(select(PushNotification)).all()
        by_type = {(n.notification_type, n.user_id): n for n in notifs}
        assert ("video_comment", creator.id) in by_type
        assert ("video_tag", bob.id) in by_type
        # Video author should not receive a duplicate video_tag alert on top of video_comment
        assert ("video_tag", creator.id) not in by_type
        assert by_type[("video_tag", bob.id)].data_payload.get("videoId") == video.id
    finally:
        db.close()
        engine.dispose()
