from __future__ import annotations

import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import Base
from app.models.user import User
from app.models.video import Video
from app.services.feed_service import feed_service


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
