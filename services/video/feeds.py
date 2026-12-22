"""The feed, and the worker that keeps it full (docs/VIDEO_APP_PLAN.md).

A channel is read through execution's yt-dlp listing, never scraped here: this
module turns the entries execution returns into ``Video`` rows, remembers which
uploads have already been seen (``SubscriptionEvent``) so a refresh never
re-announces the same video, and builds each person's feed from the channels
they and the household follow.

New uploads are deduped on ``video_id`` in the event log, so the feed is
chronological, in-app, and the same for everyone who follows the channel;
whether a phone is also *pushed* is the household setting
``video_upload_notifications`` (off | digest | immediate).
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from services.video import execution_client, models, platforms, safety

log = logging.getLogger("video.feeds")

#: How many recent uploads one refresh reads from a channel.
DEFAULT_REFRESH_LIMIT = 15


def _parse_when(value: Any) -> datetime | None:
    """A published time from yt-dlp (an ISO string or an epoch) as aware UTC."""
    if value in (None, "", 0):
        return None
    if isinstance(value, (int, float)):
        return models.datetime_from_epoch(float(value))
    text = str(value).strip()
    if text.isdigit():
        return models.datetime_from_epoch(float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=models.UTC)


def video_from_entry(entry: dict[str, Any], *, channel: models.Channel | None = None,
                     source_target: str = "") -> models.Video:
    """One execution entry as a ``Video`` row (not yet added to a session)."""
    platform = str(entry.get("platform") or "youtube").strip().lower()
    external_id = str(entry.get("external_id") or entry.get("id") or "").strip()
    row = models.Video(
        id=models.video_row_id(platform, external_id),
        platform=platform,
        external_id=external_id,
        channel_id=channel.id if channel else str(entry.get("channel_id") or ""),
        channel_name=str(entry.get("channel") or (channel.name if channel else "") or ""),
        source_target=source_target,
        title=str(entry.get("title") or ""),
        description=str(entry.get("description") or ""),
        duration_s=float(entry.get("duration") or entry.get("duration_s") or 0.0),
        published_at=_parse_when(entry.get("published") or entry.get("timestamp")),
        thumbnail=str(entry.get("thumbnail") or ""),
        source_url=str(entry.get("url") or entry.get("webpage_url") or ""),
        is_live=bool(entry.get("is_live") or entry.get("live")),
        age_limit=entry.get("age_limit") if isinstance(entry.get("age_limit"), int) else None,
        fetched_at=models.utcnow(),
    )
    return row


async def refresh_target(
    session: Session,
    *,
    platform: str,
    target_type: str,
    target_id: str,
    target_url: str = "",
    limit: int = DEFAULT_REFRESH_LIMIT,
    user: str = "",
    source_target: str = "",
) -> tuple[models.Channel | None, list[models.Video], list[models.Video]]:
    """Read one channel (or playlist) and store what is new.

    Returns the channel row, every video seen, and the ones not seen before --
    the second list is what a notification is about. ``source_target`` is the
    ``"{platform}:{kind}:{id}"`` of the subscription that asked for it, which
    is what the feed matches a video against.
    """
    if not source_target:
        source_target = f"{platform}:{target_type}:{target_id}"
    ad = platforms.adapter(platform)
    if ad is None:
        log.warning("[video/feeds] no adapter for platform %r; skipping %s", platform, target_id)
        return None, [], []
    listing = platforms.playlist_listing_url(ad, target_id) if target_type == "playlist" else platforms.channel_listing_url(ad, target_id)
    if not listing:
        log.info("[video/feeds] %s has no listing for %s %s", platform, target_type, target_id)
        return None, [], []
    url = target_url or listing
    try:
        listed = await execution_client.channel(url, limit=limit, user=user)
    except execution_client.ExecutionError as exc:
        log.warning("[video/feeds] reading %s failed: %s", url, exc)
        return None, [], []

    channel = listed.get("channel") or {}
    channel_row: models.Channel | None = None
    if channel:
        channel_external = str(channel.get("external_id") or channel.get("id") or target_id)
        channel_id = models.channel_row_id(platform, channel_external)
        channel_row = session.get(models.Channel, channel_id)
        if channel_row is None:
            channel_row = models.Channel(
                id=channel_id, platform=platform, external_id=channel_external,
                name=str(channel.get("name") or channel.get("title") or ""),
                url=str(channel.get("url") or url), thumbnail=str(channel.get("thumbnail") or ""),
            )
            session.add(channel_row)
        elif channel.get("name") and channel_row.name != str(channel["name"]):
            channel_row.name = str(channel["name"])
            channel_row.updated_at = models.utcnow()
        channel_row.last_refreshed_at = models.utcnow()
        session.add(channel_row)

    seen: list[models.Video] = []
    fresh: list[models.Video] = []
    for entry in listed.get("videos") or []:
        row = video_from_entry({**entry, "platform": entry.get("platform") or platform},
                               channel=channel_row, source_target=source_target)
        if not row.external_id:
            continue
        existing = session.get(models.Video, row.id)
        if existing is not None:
            existing.source_target = existing.source_target or source_target
            # Refresh the parts the site may have changed; never resurrect a
            # video that was removed upstream.
            existing.title, existing.channel_name = row.title or existing.title, row.channel_name or existing.channel_name
            existing.duration_s = row.duration_s or existing.duration_s
            existing.thumbnail = row.thumbnail or existing.thumbnail
            existing.published_at = row.published_at or existing.published_at
            existing.age_limit = row.age_limit if row.age_limit is not None else existing.age_limit
            session.add(existing)
            seen.append(existing)
            continue
        session.add(row)
        seen.append(row)
        already = session.exec(
            select(models.SubscriptionEvent).where(models.SubscriptionEvent.video_id == row.id)
        ).first()
        if already is None:
            session.add(models.SubscriptionEvent(id=f"{row.id}:seen", video_id=row.id,
                                                 channel_id=row.channel_id))
            fresh.append(row)
    session.commit()
    return channel_row, seen, fresh


async def refresh_subscription(session: Session, sub: models.Subscription, *,
                               limit: int = DEFAULT_REFRESH_LIMIT, user: str = "") -> list[models.Video]:
    """One subscription's refresh; returns the uploads not seen before."""
    _, _, fresh = await refresh_target(
        session,
        platform=sub.platform,
        target_type=sub.target_type,
        target_id=sub.target_id,
        target_url=sub.target_url,
        limit=limit,
        user=user,
        source_target=f"{sub.platform}:{sub.target_type}:{sub.target_id}",
    )
    return fresh


async def refresh_all(session: Session, *, limit: int = DEFAULT_REFRESH_LIMIT,
                      user: str = "") -> dict[str, Any]:
    """Refresh every followed channel once (one refresh per channel, not per follower)."""
    subs = session.exec(select(models.Subscription)).all()
    targets: dict[tuple[str, str, str], models.Subscription] = {}
    for sub in subs:
        targets.setdefault((sub.platform, sub.target_type, sub.target_id), sub)
    channels = 0
    fresh: list[models.Video] = []
    for (platform, target_type, target_id), sub in targets.items():
        _, seen, new = await refresh_target(
            session, platform=platform, target_type=target_type, target_id=target_id,
            target_url=sub.target_url, limit=limit, user=user or sub.created_by,
            source_target=f"{platform}:{target_type}:{target_id}",
        )
        if seen:
            channels += 1
        fresh.extend(new)
    return {"channels": channels, "new": len(fresh), "video_ids": [v.id for v in fresh]}


def subscribed_channels(session: Session, user: str) -> set[tuple[str, str, str]]:
    """The channel (or playlist) ids this person's feed is built from: the
    household's list plus their own."""
    rows = session.exec(
        select(models.Subscription).where(
            col(models.Subscription.owner).in_(["", user.lower()])
        )
    ).all()
    return {(sub.platform, sub.target_type, sub.target_id) for sub in rows}


def feed(session: Session, *, user: str, limit: int = 30, offset: int = 0,
         words: list[str] | None = None, minor: bool = False) -> list[dict[str, Any]]:
    """What is new from the channels this person follows, newest first.

    Each row carries the person's own watched state and resume position, and
    the cached copy's status when there is one, so the app can offer "Save
    offline" and "Continue at 4:12" without a second round trip.
    """
    targets = subscribed_channels(session, user)
    if not targets:
        return []
    keys = [f"{platform}:{kind}:{target_id}" for platform, kind, target_id in targets]
    rows = session.exec(
        select(models.Video)
        .where(col(models.Video.source_target).in_(keys))
        .order_by(col(models.Video.published_at).desc(), col(models.Video.fetched_at).desc())
    ).all()
    out: list[dict[str, Any]] = []
    lower = (user or "").lower()
    for row in rows:
        if not safety.listing_ok(row.title, row.channel_name, row.age_limit, words=words or [], minor=minor):
            continue
        state = session.exec(
            select(models.UserVideoState).where(
                models.UserVideoState.user == lower, models.UserVideoState.video_id == row.id
            )
        ).first()
        cached = session.exec(
            select(models.CacheEntry)
            .where(models.CacheEntry.video_id == row.id, models.CacheEntry.status == models.CACHE_READY)
        ).first()
        out.append({
            "id": row.id,
            "platform": row.platform,
            "external_id": row.external_id,
            "title": row.title,
            "channel": row.channel_name,
            "channel_id": row.channel_id,
            "duration_s": row.duration_s,
            "published_at": row.published_at.isoformat() if row.published_at else None,
            "thumbnail": row.thumbnail,
            "source_url": row.source_url,
            "is_live": row.is_live,
            "age_limit": row.age_limit,
            "watched": bool(state.watched) if state else False,
            "position_s": state.position_s if state else 0.0,
            "cached": cached is not None,
            "cache_id": cached.id if cached else "",
        })
    return out[offset:offset + limit]


def subscriptions_for(session: Session, user: str) -> list[dict[str, Any]]:
    """The channels this person follows, with the household's list marked."""
    lower = (user or "").lower()
    rows = session.exec(
        select(models.Subscription)
        .where(col(models.Subscription.owner).in_(["", lower]))
        .order_by(col(models.Subscription.title), col(models.Subscription.created_at))
    ).all()
    return [
        {
            "id": sub.id,
            "owner": sub.owner,
            "shared": not sub.owner,
            "platform": sub.platform,
            "platform_name": (platforms.adapter(sub.platform).display_name
                              if platforms.adapter(sub.platform) else sub.platform),
            "target_type": sub.target_type,
            "target_id": sub.target_id,
            "target_url": sub.target_url,
            "title": sub.title,
            "notify": sub.notify,
            "auto_cache": sub.auto_cache,
            "created_at": sub.created_at.isoformat(),
        }
        for sub in rows
    ]
