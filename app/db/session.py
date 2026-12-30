from __future__ import annotations
from collections.abc import Generator
import logging

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()
_logger = logging.getLogger(__name__)

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    echo=settings.app_debug,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy MySQL models."""


def get_db() -> Generator[Session, None, None]:
    """Provide a scoped MySQL database session per HTTP request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def import_all_models() -> None:
    """Load every ORM model so `Base.metadata` knows all tables (app start-up, Alembic, tests)."""
    import app.models.music  # noqa: F401
    import app.models.user  # noqa: F401
    import app.models.video  # noqa: F401
    import app.modules.admin.models  # noqa: F401
    import app.modules.banners.models  # noqa: F401
    import app.modules.chat_realtime.models  # noqa: F401
    import app.modules.leaderboards_vip.models  # noqa: F401
    import app.modules.live_gateway.models  # noqa: F401
    import app.modules.live_recordings.models  # noqa: F401
    import app.modules.notifications_fcm.models  # noqa: F401
    import app.modules.party_rooms.models  # noqa: F401
    import app.modules.pk_battle.models  # noqa: F401
    import app.modules.reports.models  # noqa: F401
    import app.modules.wallet_gifts.models  # noqa: F401


def init_db() -> None:
    """Load the models and warn if the database is behind the newest Alembic migration.

    Tables are created and changed only by migrations: `alembic upgrade head` runs in the
    deploy command, before the restart (see docs/VPS_DEPLOY.md).
    """
    import_all_models()
    try:
        from app.db.migrations_check import pending_migrations

        pending = pending_migrations(engine)
        if pending:
            _logger.warning("Database is behind: run `alembic upgrade head` (%s).", ", ".join(pending))
    except Exception:
        _logger.exception("Could not check database migrations.")


def check_db_health() -> bool:
    """Verify live MySQL database connectivity."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False

