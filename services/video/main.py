"""Jarvis Videos service -- subscriptions, feed, watch progress and offline cache.

Port 8014. Bridge network only: the gateway (``/api/videos/*``) is the only
caller, so this service is never published and needs no Caddy block.

Authentication: every request but ``/health`` and ``/info`` carries
``X-Internal-Secret`` (checked against ``INTERNAL_SECRET`` in constant time)
and the acting user as ``X-User-Id``, with ``X-User-Role`` / ``X-Is-Admin`` /
``X-User-Is-Minor`` forwarded by the gateway after it has authenticated the
caller. This service never trusts a header it was not given by the gateway:
the internal secret is what makes the headers meaningful.

Ownership (docs/VIDEO_APP_PLAN.md, decision 2): a subscription with ``owner``
empty belongs to the whole household and shows in everyone's feed; a
subscription with an owner belongs to that one person. Videos, watch progress
and the offline cache follow the same split -- progress is always per person,
the cache is per requester with a household quota on top.

Background work (both disabled under pytest, like every other Jarvis loop):

* the refresh worker reads each followed channel every ``video_feed_interval_s``
  seconds and records new uploads;
* the cache worker runs one queued "Save offline" download at a time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, SQLModel, col, select

from services.common.secrets import secret_matches
from services.common.sqlite import add_missing_columns, apply_sqlite_pragmas
from services.config import INTERNAL_SECRET
from services.shared.info_endpoint import info_router
from services.video import cache, execution_client, feeds, models, notify, platforms, safety
from services.video import settings as video_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
log = logging.getLogger("video")

try:  # the household's central log, when this service runs in the stack
    from services.common.central_log import install_central_logging

    install_central_logging("video")
except Exception as exc:  # pragma: no cover - a missing central log must not stop the service
    log.warning("[video] central logging unavailable: %s", exc)

_DEFAULT_DATABASE_URL = "sqlite:////data/videos.db"
_START_TIME = time.time()

#: Roles allowed to change household-wide settings or another person's list.
ADMIN_ROLES = frozenset({"admin", "mother", "father"})


def _database_url() -> str:
    return os.getenv("VIDEO_DATABASE_URL") or os.getenv("VIDEO_DB_PATH") or _DEFAULT_DATABASE_URL


def _engine():
    from sqlalchemy import create_engine

    url = _database_url()
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        path = url.split("///", 1)[-1]
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
    engine = create_engine(url, **kwargs)
    apply_sqlite_pragmas(engine)
    return engine


async def _refresh_loop(interval_s: int) -> None:
    """Read every followed channel on the household's schedule."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    while True:
        try:
            await asyncio.sleep(interval_s)
            policy = await video_settings.load()
            with Session(_db()) as session:
                result = await feeds.refresh_all(session, user="")
                fresh = [v for v in (_video_by_id(session, vid) for vid in result["video_ids"]) if v]
                if fresh and policy.notifications != "off":
                    await notify.notify_uploads(session, fresh, mode=policy.notifications)
            if result["new"]:
                log.info("[video] refresh found %s new upload(s) from %s channel(s)",
                         result["new"], result["channels"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("[video] refresh loop failed: %s", exc)


async def _cache_loop() -> None:
    """Run queued offline downloads one at a time."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    while True:
        try:
            await asyncio.sleep(5)
            policy = await video_settings.load()
            with Session(_db()) as session:
                outcome = await cache.run_next(session, policy=policy)
            if outcome:
                log.info("[video] cache job %s -> %s", outcome.get("id"), outcome.get("status"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("[video] cache loop failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from services.config import resolve_runtime_config

        await resolve_runtime_config(max_retries=2, retry_delay=1.0, timeout=5.0)
    except Exception as exc:
        log.warning("[video] could not resolve runtime config from Identity: %s", exc)
    engine = _db()
    SQLModel.metadata.create_all(engine)
    added = add_missing_columns(engine, SQLModel.metadata)
    if added:
        log.info("[video] added missing columns: %s", added)
    log.info("[video] ready db=%s cache=%s", _database_url(), cache.cache_dir())

    policy = await video_settings.load()
    refresh_task = asyncio.create_task(_refresh_loop(policy.feed_interval_s))
    cache_task = asyncio.create_task(_cache_loop())
    try:
        yield
    finally:
        refresh_task.cancel()
        cache_task.cancel()
        for task in (refresh_task, cache_task):
            with suppress(asyncio.CancelledError, Exception):
                await task


app = FastAPI(title="Jarvis Videos Service", lifespan=lifespan)
app.include_router(info_router)
app.state.engine = None


def _db():
    if app.state.engine is None:
        app.state.engine = _engine()
    return app.state.engine


def get_session() -> Iterator[Session]:
    with Session(_db()) as session:
        yield session


# --------------------------------------------------------------------------- auth


@app.middleware("http")
async def require_internal_secret(request: Request, call_next):
    """Only the gateway and sibling services may call this service."""
    if request.url.path.rstrip("/") in ("/health", "/info", ""):
        return await call_next(request)
    if not secret_matches(request.headers.get("X-Internal-Secret"), INTERNAL_SECRET):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    return await call_next(request)


def _user(request: Request) -> str:
    """The acting username, forwarded by the gateway after authentication."""
    user = (request.headers.get("X-User-Id") or "").strip().lower()
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _role(request: Request) -> str:
    return (request.headers.get("X-User-Role") or "").strip().lower()


def _is_admin(request: Request) -> bool:
    if _role(request) in ADMIN_ROLES:
        return True
    return (request.headers.get("X-Is-Admin") or "").lower() in ("1", "true", "yes")


def _is_minor(request: Request) -> bool:
    return safety.is_minor({"role": _role(request), "is_minor": _is_minor_header(request)})


def _is_minor_header(request: Request) -> bool:
    return (request.headers.get("X-User-Is-Minor") or "").lower() in ("1", "true", "yes")


def _require_admin(request: Request) -> str:
    user = _user(request)
    if not _is_admin(request):
        raise HTTPException(status_code=403, detail="An admin must change this")
    return user


async def _words(policy: video_settings.VideoSettings | None = None) -> list[str]:
    """The household's blocklist words, for the listing gate.

    Read from the Identity settings already cached by ``video_settings.load()``
    so this container does not need execution's handler dependencies.
    """
    from services.execution import video_safety

    try:
        loaded = policy or await video_settings.load()
        raw = loaded.raw.get(video_safety.BLOCKLIST_SETTING, "")
        return video_safety.parse_blocklist(raw)
    except Exception as exc:
        log.warning("[video] could not read the blocklist: %s", exc)
        return []


def _video_by_id(session: Session, video_id: str) -> models.Video | None:
    return session.get(models.Video, video_id)


# --------------------------------------------------------------------------- requests


class SubscribeRequest(BaseModel):
    """Follow a channel or playlist, by URL or by the parts of one."""

    url: str = ""
    platform: str = ""
    target_type: str = ""
    target_id: str = ""
    owner: str = ""
    notify: bool = False
    auto_cache: bool = False


class ProgressRequest(BaseModel):
    """Where someone got to in a video."""

    position_s: float = Field(default=0.0, ge=0)
    duration_s: float = Field(default=0.0, ge=0)
    watched: bool = False


class SaveRequest(BaseModel):
    """Save one video offline, at one of the offered qualities."""

    quality: str = ""


class NotifyRequest(BaseModel):
    """Change what a subscription does about new uploads and offline copies."""

    notify: bool | None = None
    auto_cache: bool | None = None


class ApprovalRequest(BaseModel):
    """A parent's answer to a child's request."""

    approve: bool


class PlaylistRequest(BaseModel):
    """A new list of this person's own."""

    name: str = Field(min_length=1, max_length=120)


class PlaylistItemRequest(BaseModel):
    """Add one video to a list."""

    video_id: str = Field(min_length=1)


# --------------------------------------------------------------------------- health


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"service": "video", "status": "ok", "uptime_s": round(time.time() - _START_TIME, 1)}


# --------------------------------------------------------------------------- settings


@app.get("/settings")
async def app_settings(request: Request) -> dict[str, Any]:
    """What the app will do, so the UI can offer only what is allowed."""
    _user(request)
    policy = await video_settings.load()
    with _db_session() as session:
        usage = cache.usage(session)
    return {
        "platforms": [
            {"key": a.key, "name": a.display_name, "enabled": a.key in policy.platform_keys}
            for a in platforms.ADAPTERS.values()
        ],
        "enabled_platforms": list(policy.platform_keys),
        "qualities": list(video_settings.QUALITIES),
        "quality": policy.quality,
        "notifications": policy.notifications,
        "terms_ack": policy.terms_ack,
        "kids_approve": policy.kids_approve,
        "household_quota_mb": policy.household_quota_mb,
        "user_quota_mb": policy.user_quota_mb,
        "cache": usage,
        "is_admin": _is_admin(request),
    }


def _db_session() -> Session:
    """A session for helpers that only read (the request session is per-route)."""
    return Session(_db())


# --------------------------------------------------------------------------- search


@app.get("/search")
async def search(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    platform: str = "youtube",
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    """Search the platforms an admin has enabled, screened for the caller."""
    user = _user(request)
    minor = _is_minor(request)
    policy = await video_settings.load()
    if not policy.allows(platform):
        raise HTTPException(status_code=400, detail=(
            f"{platform} is not enabled. An admin can turn it on in Settings > Video (video_platforms)."))
    ad = platforms.adapter(platform)
    try:
        results = await execution_client.search(q, platform=platform, limit=limit, user=user,
                                                is_minor=minor, safe_search="")
    except execution_client.ExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    kept = safety.filter_results(results, words=await _words(policy), minor=minor)
    return {"query": q, "platform": platform, "platform_name": ad.display_name if ad else platform,
            "results": kept}


# --------------------------------------------------------------------------- feed


@app.get("/feed")
async def feed(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """What is new from the channels this person and the household follow."""
    user = _user(request)
    with _db_session() as session:
        rows = feeds.feed(session, user=user, limit=limit, offset=offset, words=await _words(),
                          minor=_is_minor(request))
    return {"videos": rows, "limit": limit, "offset": offset}


@app.post("/feed/refresh")
async def refresh_now(request: Request) -> dict[str, Any]:
    """Read every channel now instead of waiting for the worker (admins)."""
    _require_admin(request)
    policy = await video_settings.load()
    with _db_session() as session:
        result = await feeds.refresh_all(session, user="")
        fresh = [v for v in (_video_by_id(session, vid) for vid in result["video_ids"]) if v]
        if fresh and policy.notifications != "off":
            await notify.notify_uploads(session, fresh, mode=policy.notifications)
    return result


# --------------------------------------------------------------------------- subscriptions


@app.get("/subscriptions")
async def subscriptions(request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        return {"subscriptions": feeds.subscriptions_for(session, user)}


@app.post("/subscriptions", status_code=201)
async def subscribe(body: SubscribeRequest, request: Request) -> dict[str, Any]:
    """Follow a channel or a playlist, for the household or for oneself."""
    user = _user(request)
    minor = _is_minor(request)
    policy = await video_settings.load()
    target, problem = _resolve_target(body, policy)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    owner = (body.owner or "").strip().lower()
    if owner and owner != user and not _is_admin(request):
        raise HTTPException(status_code=403, detail="Only an admin can follow for someone else")
    if not owner:
        owner = ""  # the household's shared list
    if minor and policy.kids_approve:
        approval_id = f"subscription:{target.platform}:{target.kind}:{target.external_id}:{user}"
        with _db_session() as session:
            existing_approval = session.get(models.Approval, approval_id)
            if existing_approval is None:
                approval = models.Approval(
                    id=approval_id,
                    kind="subscription", requested_by=user, target=target.url,
                    detail=json.dumps({"platform": target.platform, "kind": target.kind}),
                )
                session.add(approval)
                session.commit()
                return {"ok": False, "status": "pending_approval",
                        "message": "Asked a parent to approve this subscription."}
            if existing_approval.status != "approved":
                if existing_approval.status == "denied":
                    existing_approval.status = "pending"
                    existing_approval.decided_by = ""
                    existing_approval.decided_at = None
                    session.add(existing_approval)
                    session.commit()
                return {"ok": False, "status": "pending_approval",
                        "message": "Asked a parent to approve this subscription."}

    with _db_session() as session:
        row_id = models.subscription_id(owner, target.platform, target.kind, target.external_id)
        existing = session.get(models.Subscription, row_id)
        if existing is not None:
            return {"ok": True, "status": "exists", "id": existing.id, "message": "Already following."}
        sub = models.Subscription(
            id=row_id, owner=owner, created_by=user, platform=target.platform,
            target_type=target.kind, target_id=target.external_id, target_url=target.url,
            title=target.external_id, notify=body.notify, auto_cache=body.auto_cache,
        )
        session.add(sub)
        session.commit()
        # Fill in what the site calls it, and the first page of uploads, so the
        # feed is useful the moment someone presses Subscribe.
        _, _, fresh = await feeds.refresh_target(
            session, platform=target.platform, target_type=target.kind, target_id=target.external_id,
            target_url=target.url, user=user,
            source_target=f"{target.platform}:{target.kind}:{target.external_id}",
        )
        channel = session.exec(
            select(models.Channel).where(
                models.Channel.platform == target.platform,
                models.Channel.external_id == target.external_id,
            )
        ).first()
        if channel is not None and channel.name:
            sub.title = channel.name
            session.add(sub)
            session.commit()
        if fresh and sub.notify and policy.notifications != "off":
            await notify.notify_uploads(session, fresh, mode=policy.notifications)
    return {"ok": True, "status": "subscribed", "id": row_id, "message": "Following."}


def _resolve_target(body: SubscribeRequest, policy: video_settings.VideoSettings) -> tuple[Any, str]:
    """The URL (or the parts) as a platform target, or the reason it cannot be."""
    if body.url.strip():
        target = platforms.parse_target(body.url)
        if target is None:
            return None, "That does not look like a video site Jarvis knows. Paste a full link."
    elif body.platform and body.target_id:
        ad = platforms.adapter(body.platform)
        if ad is None:
            return None, f"Unknown platform {body.platform!r}."
        target = platforms.Target(body.platform, body.target_type or "channel", body.target_id, "")
    else:
        return None, "Give a link, or a platform and an id."
    if not policy.allows(target.platform):
        return None, (f"{target.platform} is not enabled. An admin can turn it on in "
                      f"Settings > Video (video_platforms).")
    if target.kind == "video":
        return None, "Subscribe to a channel or a playlist, not to one video."
    if not target.external_id:
        return None, "That link does not name a channel or a playlist."
    return target, ""


@app.patch("/subscriptions/{sub_id:path}")
async def update_subscription(sub_id: str, body: NotifyRequest, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        sub = session.get(models.Subscription, sub_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="No such subscription")
        if sub.owner != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="Only an admin or owner can change this subscription")
        if body.notify is not None:
            sub.notify = body.notify
        if body.auto_cache is not None:
            sub.auto_cache = body.auto_cache
        session.add(sub)
        session.commit()
        return {"ok": True, "id": sub.id, "notify": sub.notify, "auto_cache": sub.auto_cache}


@app.delete("/subscriptions/{sub_id:path}")
async def unsubscribe(sub_id: str, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        sub = session.get(models.Subscription, sub_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="No such subscription")
        if sub.owner != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="Only an admin or owner can remove this subscription")
        session.delete(sub)
        session.commit()
    return {"ok": True, "id": sub_id}


@app.get("/channels")
async def channel(
    request: Request,
    platform: str = "youtube",
    target_id: str = Query(min_length=1),
    target_type: str = "channel",
    limit: int = Query(default=15, ge=1, le=50),
) -> dict[str, Any]:
    """A channel's (or playlist's) recent uploads, screened for the caller."""
    user = _user(request)
    minor = _is_minor(request)
    policy = await video_settings.load()
    if not policy.allows(platform):
        raise HTTPException(status_code=400, detail=f"{platform} is not enabled.")
    try:
        listed = await execution_client.channel(
            _listing_url(platform, target_type, target_id), limit=limit, user=user)
    except execution_client.ExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    videos = safety.filter_results(listed.get("videos") or [], words=await _words(policy), minor=minor)
    return {"channel": listed.get("channel") or {}, "videos": videos}


def _listing_url(platform: str, target_type: str, target_id: str) -> str:
    ad = platforms.adapter(platform)
    if ad is None:
        raise HTTPException(status_code=400, detail=f"Unknown platform {platform!r}.")
    url = (platforms.playlist_listing_url(ad, target_id) if target_type == "playlist"
           else platforms.channel_listing_url(ad, target_id))
    if not url:
        raise HTTPException(status_code=400, detail=f"{platform} has no {target_type} listing to read.")
    return url


# --------------------------------------------------------------------------- videos


@app.get("/videos/{video_id:path}")
async def video_detail(video_id: str, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        video = _video_by_id(session, video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="No such video")
        state = session.exec(
            select(models.UserVideoState).where(
                models.UserVideoState.user == user, models.UserVideoState.video_id == video.id)
        ).first()
        saved = cache.entries_for(session, user=user)
        return {
            "id": video.id,
            "platform": video.platform,
            "title": video.title,
            "channel": video.channel_name,
            "description": video.description,
            "duration_s": video.duration_s,
            "published_at": video.published_at.isoformat() if video.published_at else None,
            "thumbnail": video.thumbnail,
            "source_url": video.source_url,
            "is_live": video.is_live,
            "age_limit": video.age_limit,
            "captions": video.captions,
            "watched": bool(state.watched) if state else False,
            "position_s": state.position_s if state else 0.0,
            "saved": [s for s in saved if s["video_id"] == video.id],
        }


@app.post("/videos/{video_id:path}/progress")
async def progress(video_id: str, body: ProgressRequest, request: Request) -> dict[str, Any]:
    """Remember where someone got to, so another device can continue."""
    user = _user(request)
    with _db_session() as session:
        video = _video_by_id(session, video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="No such video")
        state = session.exec(
            select(models.UserVideoState).where(
                models.UserVideoState.user == user, models.UserVideoState.video_id == video.id)
        ).first()
        if state is None:
            state = models.UserVideoState(id=f"{user}:{video.id}", user=user, video_id=video.id)
        state.position_s = body.position_s
        state.duration_s = body.duration_s or video.duration_s
        state.watched = bool(body.watched) or (
            state.duration_s > 0 and body.position_s >= state.duration_s * 0.95)
        state.last_viewed_at = models.utcnow()
        session.add(state)
        session.commit()
        return {"ok": True, "video_id": video.id, "position_s": state.position_s, "watched": state.watched}


@app.post("/videos/{video_id:path}/save")
async def save_offline(video_id: str, body: SaveRequest, request: Request) -> dict[str, Any]:
    """Save one video offline, if the household allows it and this person may."""
    user = _user(request)
    minor = _is_minor(request)
    policy = await video_settings.load()
    quality = (body.quality or policy.quality).strip().lower()
    with _db_session() as session:
        video = _video_by_id(session, video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="No such video")
        verdict = await safety.screen(video.source_url, user=user, minor=minor)
        if not verdict.get("ok"):
            message = await safety.refusal_message(verdict.get("why", ""))
            return JSONResponse(
                status_code=403,
                content={"ok": False, "status": "refused", "message": message or verdict.get("why", "")},
            )
        outcome = await cache.request(session, video=video, requested_by=user, quality=quality,
                                      policy=policy, is_minor=minor)
    status = 202 if outcome["ok"] else 409
    return JSONResponse(status_code=status, content=outcome)


# --------------------------------------------------------------------------- cache


@app.get("/cache")
async def saved(request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        return {"entries": cache.entries_for(session, user=user, include_all=_is_admin(request)),
                "usage": cache.usage(session)}


@app.get("/cache/stream/{entry_id:path}")
async def stream_saved(entry_id: str, request: Request) -> FileResponse:
    """Play a saved video from the household server, with HTTP Range support."""
    user = _user(request)
    with _db_session() as session:
        entry = session.get(models.CacheEntry, entry_id)
        if entry is None or entry.status != models.CACHE_READY or not entry.path:
            raise HTTPException(status_code=404, detail="That video is not saved")
        if entry.requested_by and entry.requested_by != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="That is someone else's saved video")
        path = cache.resolve_cache_path(entry.path)
        if path is None:
            raise HTTPException(status_code=403, detail="Invalid cache path")
        if not path.is_file():
            entry.status = models.CACHE_FAILED
            entry.error = "The file is gone from the cache volume."
            entry.updated_at = models.utcnow()
            session.add(entry)
            session.commit()
            raise HTTPException(status_code=410, detail="The saved file is gone; save it again.")
        cache.touch(session, entry)
        media_type = mimetypes.guess_type(str(path))[0] or (
            "audio/mp4" if entry.quality == "audio" else "video/mp4"
        )
        return FileResponse(path=str(path), media_type=media_type,
                            headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})


@app.post("/cache/{entry_id:path}/pin")
async def pin_saved(entry_id: str, request: Request, pinned: bool = True) -> dict[str, Any]:
    """Keep a saved video through quota eviction (or stop keeping it)."""
    user = _user(request)
    with _db_session() as session:
        entry = session.get(models.CacheEntry, entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="No such saved video")
        if entry.requested_by and entry.requested_by != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="That is someone else's saved video")
        cache.pin(session, entry, pinned=pinned)
    return {"ok": True, "id": entry_id, "pinned": pinned}


@app.delete("/cache/{entry_id:path}")
async def drop_saved(entry_id: str, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        entry = session.get(models.CacheEntry, entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="No such saved video")
        if entry.requested_by and entry.requested_by != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="That is someone else's saved video")
        cache.release(session, entry)
    return {"ok": True, "id": entry_id}


# --------------------------------------------------------------------------- playlists


@app.get("/playlists")
async def playlists(request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        rows = session.exec(
            select(models.Playlist).where(col(models.Playlist.owner).in_(["", user]))
            .order_by(col(models.Playlist.name))
        ).all()
        out = []
        for row in rows:
            items = session.exec(
                select(models.PlaylistItem).where(models.PlaylistItem.playlist_id == row.id)
                .order_by(col(models.PlaylistItem.position))
            ).all()
            out.append({
                "id": row.id, "name": row.name, "owner": row.owner,
                "videos": [
                    {"id": item.video_id,
                     "title": (_video_by_id(session, item.video_id).title
                               if _video_by_id(session, item.video_id) else "")}
                    for item in items
                ],
            })
    return {"playlists": out}


@app.post("/playlists", status_code=201)
async def create_playlist(body: PlaylistRequest, request: Request) -> dict[str, Any]:
    user = _user(request)
    name = body.name.strip()
    with _db_session() as session:
        row_id = f"{user}:{name.lower()}"
        if session.get(models.Playlist, row_id) is not None:
            return {"ok": True, "id": row_id, "message": "You already have that list."}
        row = models.Playlist(id=row_id, owner=user, name=name)
        session.add(row)
        session.commit()
    return {"ok": True, "id": row_id, "name": name}


@app.delete("/playlists/{playlist_id:path}/items/{video_id:path}")
async def remove_from_playlist(playlist_id: str, video_id: str, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        row = session.get(models.Playlist, playlist_id)
        if row is None:
            raise HTTPException(status_code=404, detail="No such list")
        if row.owner != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="That is someone else's list")
        item = session.exec(select(models.PlaylistItem).where(
            models.PlaylistItem.playlist_id == row.id,
            models.PlaylistItem.video_id == video_id)).first()
        if item is None:
            raise HTTPException(status_code=404, detail="That video is not on the list")
        session.delete(item)
        session.commit()
    return {"ok": True, "playlist_id": playlist_id, "video_id": video_id}


@app.delete("/playlists/{playlist_id:path}")
async def delete_playlist(playlist_id: str, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        row = session.get(models.Playlist, playlist_id)
        if row is None:
            raise HTTPException(status_code=404, detail="No such list")
        if row.owner != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="That is someone else's list")
        for item in session.exec(select(models.PlaylistItem).where(
                models.PlaylistItem.playlist_id == row.id)).all():
            session.delete(item)
        session.delete(row)
        session.commit()
    return {"ok": True, "id": playlist_id}


@app.post("/playlists/{playlist_id:path}/items", status_code=201)
async def add_to_playlist(playlist_id: str, body: PlaylistItemRequest, request: Request) -> dict[str, Any]:
    user = _user(request)
    with _db_session() as session:
        row = session.get(models.Playlist, playlist_id)
        if row is None:
            raise HTTPException(status_code=404, detail="No such list")
        if row.owner != user and not _is_admin(request):
            raise HTTPException(status_code=403, detail="That is someone else's list")
        if _video_by_id(session, body.video_id) is None:
            raise HTTPException(status_code=404, detail="No such video")
        if session.exec(select(models.PlaylistItem).where(
                models.PlaylistItem.playlist_id == row.id,
                models.PlaylistItem.video_id == body.video_id)).first() is not None:
            return {"ok": True, "playlist_id": row.id, "message": "Already on the list."}
        last = session.exec(
            select(models.PlaylistItem).where(models.PlaylistItem.playlist_id == row.id)
            .order_by(col(models.PlaylistItem.position).desc())
        ).first()
        pid = row.id
        session.add(models.PlaylistItem(
            id=f"{pid}:{body.video_id}", playlist_id=pid, video_id=body.video_id,
            position=(last.position + 1) if last else 0,
        ))
        session.commit()
    return {"ok": True, "playlist_id": pid, "video_id": body.video_id}


# --------------------------------------------------------------------------- approvals


@app.get("/approvals")
async def approvals(request: Request) -> dict[str, Any]:
    """A parent's queue: what the children have asked for."""
    _user(request)
    if not _is_admin(request):
        raise HTTPException(status_code=403, detail="Only a parent can see these")
    with _db_session() as session:
        rows = session.exec(
            select(models.Approval).order_by(col(models.Approval.created_at).desc())).all()
        return {"approvals": [
            {"id": row.id, "kind": row.kind, "requested_by": row.requested_by, "target": row.target,
             "detail": row.detail, "status": row.status, "decided_by": row.decided_by,
             "created_at": row.created_at.isoformat()}
            for row in rows
        ]}


@app.post("/approvals/{approval_id:path}")
async def decide_approval(approval_id: str, body: ApprovalRequest, request: Request) -> dict[str, Any]:
    """Answer one request: approve it, or say no."""
    user = _require_admin(request)
    with _db_session() as session:
        row = session.get(models.Approval, approval_id)
        if row is None:
            raise HTTPException(status_code=404, detail="No such request")
        if row.status != "pending":
            return {"ok": True, "id": row.id, "status": row.status, "message": "Already answered."}
        row.status = "approved" if body.approve else "denied"
        row.decided_by = user
        row.decided_at = models.utcnow()
        session.add(row)
        session.commit()
        if not body.approve:
            return {"ok": True, "id": row.id, "status": row.status}
        if row.kind == "subscription":
            return {"ok": True, "id": row.id, "status": row.status,
                    "message": "Approved. Ask again to follow it, or add it from the channel page."}
        return {"ok": True, "id": row.id, "status": row.status, "message": "Approved."}


# --------------------------------------------------------------------------- family purge


@app.post("/internal/users/{username}/purge")
async def purge_user(username: str) -> dict[str, Any]:
    """The family purge fan-out: this person's subscriptions, progress and cache."""
    clean = username.strip().lower()
    removed = {"subscriptions": 0, "progress": 0, "cache": 0, "playlists": 0}
    with _db_session() as session:
        for sub in session.exec(select(models.Subscription).where(
                col(models.Subscription.owner) == clean)).all():
            session.delete(sub)
            removed["subscriptions"] += 1
        for state in session.exec(select(models.UserVideoState).where(
                models.UserVideoState.user == clean)).all():
            session.delete(state)
            removed["progress"] += 1
        for entry in session.exec(select(models.CacheEntry).where(
                models.CacheEntry.requested_by == clean)).all():
            cache.delete_file(entry)
            session.delete(entry)
            removed["cache"] += 1
        for row in session.exec(select(models.Playlist).where(
                col(models.Playlist.owner) == clean)).all():
            for item in session.exec(select(models.PlaylistItem).where(
                    models.PlaylistItem.playlist_id == row.id)).all():
                session.delete(item)
            session.delete(row)
            removed["playlists"] += 1
        session.commit()
    return {"service": "video", "username": clean, "removed": removed}


@app.post("/internal/orphans")
async def orphans(body: dict[str, Any]) -> dict[str, Any]:
    """Saved videos whose video row is gone, and cache rows with no file."""
    cleaned = 0
    with _db_session() as session:
        for entry in session.exec(select(models.CacheEntry)).all():
            video = _video_by_id(session, entry.video_id)
            if video is None:
                cache.delete_file(entry)
                session.delete(entry)
                cleaned += 1
                continue
            if entry.status == models.CACHE_READY and entry.path:
                resolved = cache.resolve_cache_path(entry.path)
                if resolved is None or not resolved.is_file():
                    entry.status = models.CACHE_FAILED
                    entry.error = "The file is gone from the cache volume."
                    entry.updated_at = models.utcnow()
                    session.add(entry)
                    cleaned += 1
        session.commit()
    return {"service": "video", "orphans": {"cache": cleaned}, "cleaned": cleaned}
