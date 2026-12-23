"""New-upload notices (docs/VIDEO_APP_PLAN.md, decision 8).

The feed is always there and always chronological; what this module decides is
whether a *phone* also learns about an upload, and only for the channels whose
subscription has ``notify`` on. Three modes, from the household setting
``video_upload_notifications``:

* ``off`` (the default) -- in-app feed only, nothing is sent.
* ``digest`` -- one notice per person per refresh listing their new uploads.
* ``immediate`` -- one notice per upload.

Delivery goes through :mod:`services.common.notify`, the one way a service asks
telemetry to notify anyone, so quiet hours, per-person preferences, the
in-app outbox and web push all behave the same as every other Jarvis notice.
A notice without a target raises, so every notice here carries a ``videos``
link back to the feed (see ``services/common/notice_links.py`` ROUTES).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session, col, select

from services.common import notify
from services.common.notice_links import link
from services.video import models

log = logging.getLogger("video.notify")

#: The notice category every video upload notice uses.
CATEGORY = "video_uploads"
#: How many uploads one digest notice names before it says "and N more".
DIGEST_LIMIT = 5


def video_link(video: models.Video) -> dict[str, Any]:
    """Where a tap on an upload notice goes: the Videos app, at that video."""
    return link("videos", focus=f"video-{video.id}", video=video.external_id)


async def recipients(session: Session, video: models.Video) -> list[str]:
    """Who hears about this upload: the owners of notify-on subscriptions.

    A household (shared) subscription notifies the whole family; a personal one
    notifies only its owner. Someone who turned ``notify`` off hears nothing.
    """
    rows = session.exec(
        select(models.Subscription).where(
            col(models.Subscription.notify) == True,  # noqa: E712
        )
    ).all()
    people: set[str] = set()
    for sub in rows:
        if f"{sub.platform}:{sub.target_type}:{sub.target_id}" != video.source_target:
            continue
        if sub.owner:
            people.add(sub.owner.lower())
        else:
            people.update(await _family())
    return sorted(people)


async def _family() -> list[str]:
    """The household roster, or nobody when Identity cannot be reached."""
    try:
        return await notify.family()
    except Exception as exc:  # pragma: no cover - Identity outage is logged, not raised
        log.warning("[video/notify] could not read the family roster: %s", exc)
        return []


async def notify_uploads(session: Session, videos: list[models.Video], *, mode: str) -> int:
    """Send what the mode asks for; returns how many notices were taken.

    ``"off"`` sends nothing at all. Failures are logged and counted, never
    raised: a notice that cannot be delivered must not lose the upload from the
    feed, which is already stored by the time this runs.
    """
    if mode not in ("digest", "immediate") or not videos:
        return 0
    if mode == "immediate":
        return await _send_immediate(session, videos)
    return await _send_digest(session, videos)


async def _send_immediate(session: Session, videos: list[models.Video]) -> int:
    sent = 0
    for video in videos:
        for user in await recipients(session, video):
            try:
                payload = notify.notice(
                    user, CATEGORY,
                    f"New from {video.channel_name or 'a channel you follow'}",
                    video.title[:200],
                    link=video_link(video),
                    tag=f"video-upload-{video.id}",
                    kind="video_upload",
                    data={"video_id": video.id, "channel": video.channel_name},
                )
            except Exception as exc:
                log.warning("[video/notify] could not build a notice for %s: %s", video.id, exc)
                continue
            sent += int(await notify.send(payload))
    return sent


async def _send_digest(session: Session, videos: list[models.Video]) -> int:
    """One notice per person, naming up to :data:`DIGEST_LIMIT` uploads."""
    by_person: dict[str, list[models.Video]] = {}
    for video in videos:
        for user in await recipients(session, video):
            by_person.setdefault(user, []).append(video)
    sent = 0
    for user, items in by_person.items():
        first = items[0]
        named = ", ".join(v.title for v in items[:DIGEST_LIMIT])
        more = len(items) - DIGEST_LIMIT
        body = named + (f" and {more} more" if more > 0 else "")
        try:
            payload = notify.notice(
                user, CATEGORY,
                f"{len(items)} new video{'s' if len(items) != 1 else ''} to watch",
                body,
                link=video_link(first),
                tag="video-uploads-digest",
                kind="video_upload_digest",
                data={"count": len(items)},
            )
        except Exception as exc:
            log.warning("[video/notify] could not build a digest for %s: %s", user, exc)
            continue
        sent += int(await notify.send(payload))
    return sent
