"""Share links on tivoo.in: small public pages with link previews and an "Open in Tivoo" button.

https://tivoo.in/live/{id}, /room/{id}, /reel/{id} and /u/{username} show only what anyone
may see: a private account's live, room or reel shows a plain card without details.
/.well-known/assetlinks.json lets Android open these links straight in the app.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.user import User
from app.models.video import Video
from app.modules.live_gateway.models import LiveRoom
from app.modules.party_rooms.models import PartyRoom
from app.routers.web import templates

router = APIRouter(tags=["Share links"], include_in_schema=False)

_DEFAULT_IMAGE = "/static/share/card.png"


@dataclass
class SharePage:
    kind: str  # live | room | reel | profile | home
    path: str  # path inside the app link, e.g. live/123
    title: str
    heading: str
    subtitle: str = ""
    image: str = ""
    status: str = ""  # small badge: LIVE, Ended, Private...
    found: bool = True


def _base_url() -> str:
    return get_settings().share_base_url.strip().rstrip("/") or "https://tivoo.in"


def _absolute(url: str | None) -> str:
    url = (url or "").strip()
    if not url:
        return f"{_base_url()}{_DEFAULT_IMAGE}"
    if url.startswith(("http://", "https://")):
        return url
    return f"{_base_url()}/{url.lstrip('/')}"


def _visible_user(db: Session, user_id: str) -> User | None:
    user = db.get(User, user_id)
    return user if user and user.is_active else None


def _render(request: Request, page: SharePage) -> HTMLResponse:
    settings = get_settings()
    base = _base_url()
    url = f"{base}/{page.path}" if page.path else f"{base}/"
    host = base.split("://", 1)[-1]
    fallback = quote(settings.app_download_url.strip() or url, safe="")
    intent_url = (
        f"intent://{host}/{page.path}#Intent;scheme=https;"
        f"package={settings.android_package_name};"
        f"S.browser_fallback_url={fallback};end"
    )
    return templates.TemplateResponse(
        request=request,
        name="share/page.html",
        context={
            "page": page,
            "url": url,
            "image": _absolute(page.image),
            "intent_url": intent_url,
            "download_url": settings.app_download_url.strip(),
        },
        status_code=200 if page.found else 404,
        headers={"Cache-Control": "public, max-age=60"},
    )


def is_share_host(request: Request) -> bool:
    host = (request.headers.get("host") or "").split(":", 1)[0].lower()
    hosts = {h.strip().lower() for h in get_settings().share_hosts.split(",") if h.strip()}
    return host in hosts


def render_home(request: Request) -> HTMLResponse:
    return _render(
        request,
        SharePage(
            kind="home",
            path="",
            title="Tivoo – Live, Reels and Chat rooms",
            heading="Tivoo",
            subtitle="Go live, share reels and hang out in chat rooms with friends.",
        ),
    )


@router.get("/.well-known/assetlinks.json")
def asset_links() -> JSONResponse:
    settings = get_settings()
    prints = [p.strip().upper() for p in settings.android_sha256_fingerprints.split(",") if p.strip()]
    return JSONResponse(
        [
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": settings.android_package_name,
                    "sha256_cert_fingerprints": prints,
                },
            }
        ],
        headers={"Cache-Control": "public, max-age=3600"},
    )


def _room_page(db: Session, room_id: str, kind: str) -> SharePage:
    room = db.get(LiveRoom, room_id)
    party = db.get(PartyRoom, room_id) if room else None
    if party:
        kind = "room"
    noun = "chat room" if kind == "room" else "live"
    path = f"{kind}/{room_id}"
    host = _visible_user(db, room.host_id) if room else None
    if not room or not host:
        return SharePage(
            kind=kind, path=path, found=False,
            title=f"This {noun} isn't available · Tivoo",
            heading=f"This {noun} isn't available",
            subtitle="It may have been removed.",
        )
    if host.is_private:
        return SharePage(
            kind=kind, path=path, status="Private",
            title=f"A private {noun} on Tivoo",
            heading=f"A private {noun}",
            subtitle="Open Tivoo to see if you can join.",
        )
    if room.status == "ended":
        return SharePage(
            kind=kind, path=path, status="Ended",
            title=f"{host.name}'s {noun} has ended · Tivoo",
            heading=f"This {noun} has ended",
            subtitle=f"Follow @{host.username} on Tivoo to catch the next one.",
            image=host.avatar_url,
        )
    topic = party.topic if party else room.title
    is_live = room.status == "live"
    return SharePage(
        kind=kind, path=path, status="LIVE" if is_live else "",
        title=f"{topic} · {host.name} on Tivoo",
        heading=topic,
        subtitle=(
            f"@{host.username} is live now" if is_live else f"@{host.username} is starting soon"
        ) + (f" · {room.viewer_count} watching" if is_live and room.viewer_count else ""),
        image=room.cover_url or host.avatar_url,
    )


@router.get("/live/{room_id}", response_class=HTMLResponse)
def share_live(room_id: str, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    return _render(request, _room_page(db, room_id[:36], "live"))


@router.get("/room/{room_id}", response_class=HTMLResponse)
def share_room(room_id: str, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    return _render(request, _room_page(db, room_id[:36], "room"))


@router.get("/reel/{video_id}", response_class=HTMLResponse)
def share_reel(video_id: str, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    video_id = video_id[:36]
    path = f"reel/{video_id}"
    video = db.get(Video, video_id)
    author = _visible_user(db, video.author_id) if video else None
    if not video or not author or video.audience == "Only Me":
        return _render(request, SharePage(
            kind="reel", path=path, found=False,
            title="This reel isn't available · Tivoo",
            heading="This reel isn't available",
            subtitle="It may have been removed.",
        ))
    if author.is_private or video.audience != "Public":
        return _render(request, SharePage(
            kind="reel", path=path, status="Private",
            title="A private reel on Tivoo",
            heading="A private reel",
            subtitle="Open Tivoo to see if you can watch it.",
        ))
    caption = (video.caption or "").strip()
    short = caption if len(caption) <= 120 else caption[:117].rstrip() + "…"
    return _render(request, SharePage(
        kind="reel", path=path,
        title=f"{author.name} on Tivoo" + (f": {short}" if short else ""),
        heading=short or f"A reel by {author.name}",
        subtitle=f"@{author.username} · {video.likes_count} likes",
        image=video.thumbnail_url or author.avatar_url,
    ))


@router.get("/video/{video_id}")
def old_video_link(video_id: str) -> RedirectResponse:
    return RedirectResponse(f"/reel/{quote(video_id[:36])}", status_code=301)


@router.get("/u/{username}", response_class=HTMLResponse)
def share_profile(username: str, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    username = username.lstrip("@")[:50]
    path = f"u/{quote(username)}"
    user = db.scalar(select(User).where(User.username == username, User.is_active.is_(True)))
    if not user:
        return _render(request, SharePage(
            kind="profile", path=path, found=False,
            title="This account isn't available · Tivoo",
            heading="This account isn't available",
        ))
    counts = f"{user.followers_count} followers · {user.following_count} following"
    bio = "" if user.is_private else (user.bio or "").strip()
    return _render(request, SharePage(
        kind="profile", path=path, status="Private" if user.is_private else "",
        title=f"{user.name} (@{user.username}) · Tivoo",
        heading=user.name,
        subtitle=f"@{user.username} · {counts}" + (f" — {bio}" if bio else ""),
        image=user.avatar_url,
    ))


@router.get("/profile/{username}")
def old_profile_link(username: str) -> RedirectResponse:
    return RedirectResponse(f"/u/{quote(username[:50])}", status_code=301)
