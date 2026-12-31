from __future__ import annotations
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import mimetypes

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.config import BACKEND_ROOT, get_settings
from app.core.exceptions import register_exception_handlers
from app.db.session import SessionLocal, init_db
from app.modules.admin import admin_page_router, admin_router
from app.modules.banners import banners_admin_router, banners_router
from app.modules.chat_realtime import chat_router, dm_router, ws_router
from app.modules.leaderboards_vip import leaderboard_router, vip_router
from app.modules.live_gateway import router as live_router
from app.modules.live_gateway.service import live_gateway_service
from app.modules.notifications_fcm import router as notifications_router
from app.modules.party_rooms.router import router as party_router
from app.modules.reports import reports_admin_router, reports_router
from app.modules.live_recordings import live_recordings_router
from app.modules.live_recordings.service import live_recording_service
from app.modules.pk_battle import router as pk_router
from app.modules.pk_battle.service import pk_battle_service
from app.modules.wallet_gifts import gifts_router, wallet_router, webhooks_router
from app.realtime.connection_manager import realtime_hub
from app.routers import (
    auth_router,
    comments_router,
    feed_router,
    follows_router,
    music_router,
    profiles_router,
    settings_router,
    share_router,
    users_router,
    videos_router,
    web_router,
)
from app.services.transcoder_service import transcoder_service


class GuardedMediaFiles(StaticFiles):
    """The media folder, with reel files checked first (see app.services.media_access).

    Private reels need the login token of someone allowed to watch them; a reel's original
    upload is not served once processed. Refused files answer 404, like missing ones.
    """

    async def get_response(self, path: str, scope):
        from starlette.concurrency import run_in_threadpool
        from starlette.exceptions import HTTPException as StarletteHTTPException

        from app.services import media_access

        token = None
        for name, value in scope.get("headers") or []:
            if name == b"authorization":
                raw = value.decode("latin-1")
                if raw[:7].lower() == "bearer ":
                    token = raw[7:].strip()
                break
        if not await run_in_threadpool(media_access.may_open, path, token):
            raise StarletteHTTPException(status_code=404)
        return await super().get_response(path, scope)


def _register_media_mime_types() -> None:
    """Ensure HLS playlists, MPEG-TS segments, and MP4 assets serve proper MIME headers."""
    mimetypes.add_type("application/vnd.apple.mpegurl", ".m3u8")
    mimetypes.add_type("video/mp2t", ".ts")
    mimetypes.add_type("video/mp4", ".mp4")
    mimetypes.add_type("image/webp", ".webp")


_logger = logging.getLogger(__name__)
_CLEANUP_INTERVAL_SECONDS = 60
_STALE_ROOM_SECONDS = 90


def _run_stale_live_cleanup() -> int:
    with SessionLocal() as db:
        ended = live_gateway_service.cleanup_stale_rooms(db, stale_seconds=_STALE_ROOM_SECONDS)
    try:
        with SessionLocal() as db:
            live_recording_service.cleanup(db)
    except Exception:
        _logger.exception("Live recording cleanup failed.")
    return ended


async def _stale_live_cleanup_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=_CLEANUP_INTERVAL_SECONDS)
            break
        except asyncio.TimeoutError:
            pass
        try:
            ended_count = await asyncio.to_thread(_run_stale_live_cleanup)
            if ended_count:
                _logger.info("Ended %s stale live room(s) after missed heartbeat.", ended_count)
        except Exception:
            _logger.exception("Stale live room cleanup failed.")


_PK_TICK_SECONDS = 2


def _run_pk_tick() -> int:
    with SessionLocal() as db:
        return pk_battle_service.tick(db)


async def _pk_tick_loop(stop_event: asyncio.Event) -> None:
    """Ends PK battles on time and expires unanswered invites, even when nobody is sending gifts."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=_PK_TICK_SECONDS)
            break
        except asyncio.TimeoutError:
            pass
        try:
            await asyncio.to_thread(_run_pk_tick)
        except Exception:
            _logger.exception("PK battle tick failed.")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize MySQL schema, bind WebSocket event loop, and clean up workers on shutdown."""
    settings = get_settings()
    if settings.storage_backend == "local":
        settings.local_storage_path.mkdir(parents=True, exist_ok=True)
    init_db()
    realtime_hub.set_event_loop(asyncio.get_running_loop())
    stop_event = asyncio.Event()
    cleanup_task = asyncio.create_task(_stale_live_cleanup_loop(stop_event))
    pk_task = asyncio.create_task(_pk_tick_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        for task in (cleanup_task, pk_task):
            try:
                await task
            except asyncio.CancelledError:
                pass
        transcoder_service.shutdown()


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()
    _register_media_mime_types()

    app = FastAPI(
        title=settings.app_name,
        version="2.0.0",
        description=(
            "Tivoo Creator Backend — MySQL (tivoo) Authentication, OTP, Profiles, Reels HLS, "
            "Live Streaming Gateway (LiveKit/Agora/RTMP), PK Battle Engine, ACID Virtual Gift "
            "& Wallet Ledger, Real-Time Chat/Barrage/DM WebSockets, Leaderboards/VIP, and FCM Push."
        ),
        lifespan=lifespan,
    )

    cors_origins = settings.cors_origin_list
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=cors_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    static_dir = BACKEND_ROOT / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    if settings.storage_backend == "local":
        settings.local_storage_path.mkdir(parents=True, exist_ok=True)
        app.mount(
            "/media",
            GuardedMediaFiles(directory=str(settings.local_storage_path)),
            name="media",
        )

    app.include_router(web_router)
    app.include_router(auth_router)
    app.include_router(profiles_router)
    app.include_router(users_router)
    app.include_router(settings_router)
    app.include_router(follows_router)
    app.include_router(videos_router)
    app.include_router(feed_router)
    app.include_router(comments_router)
    app.include_router(live_router)
    app.include_router(pk_router)
    app.include_router(party_router)
    app.include_router(wallet_router)
    app.include_router(gifts_router)
    app.include_router(webhooks_router)
    app.include_router(chat_router)
    app.include_router(dm_router)
    app.include_router(ws_router)
    app.include_router(leaderboard_router)
    app.include_router(vip_router)
    app.include_router(notifications_router)
    app.include_router(share_router)
    app.include_router(music_router)
    app.include_router(admin_router)
    app.include_router(reports_router)
    app.include_router(banners_router)
    app.include_router(banners_admin_router)
    app.include_router(reports_admin_router)
    app.include_router(admin_page_router)
    app.include_router(live_recordings_router)

    return app


app = create_app()

