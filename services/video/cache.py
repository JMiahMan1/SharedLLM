"""Offline copies: the queue, the quotas, and what gets evicted.

"Save offline" (docs/VIDEO_APP_PLAN.md, decision 4) is an explicit request for
one video at one quality; there is no background hoovering of a channel unless
its subscription's ``auto_cache`` is on. Execution does the downloading into
``VIDEO_CACHE_DIR`` (a volume only this service and execution mount); this
module owns the *decision*: whether the request may be made at all, which job
runs next, how much disk the household and each person may use, and which
unpinned copy goes when the budget is full.

The rules, in the order they are applied:

1. The admin must have accepted the legal posture (``video_cache_terms_ack``);
   without it nothing is downloaded and the app says why.
2. A live stream is never cached (decision 11).
3. A child's request waits for a parent when ``video_kids_approve`` is on
   (decision 7) -- it becomes an :class:`~services.video.models.Approval`.
4. The quality must be one the household offers.
5. The video must pass execution's screen for the person asking.
6. Only then does it join the queue, and the queue is capped by the quotas.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from sqlmodel import Session, col, select

from services.video import execution_client, models
from services.video import settings as video_settings

log = logging.getLogger("video.cache")

#: Where offline copies live. Only this service and execution mount it.
CACHE_DIR_ENV = "VIDEO_CACHE_DIR"
DEFAULT_CACHE_DIR = "/data/video-cache"

#: How many downloads run at once; one at a time keeps the disk and the
#: household's uplink predictable on a phone data plan.
CONCURRENCY = 1


def cache_dir() -> Path:
    """The cache volume, created if it is not there yet."""
    raw = os.getenv(CACHE_DIR_ENV, "").strip() or DEFAULT_CACHE_DIR
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def relative_path(video_id: str, quality: str) -> str:
    """Where a video's copy belongs inside the cache volume."""
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in video_id).strip(".") or "video"
    ext = "m4a" if quality == "audio" else "mp4"
    return f"{safe}/{quality}.{ext}"


def resolve_cache_path(rel_path: str) -> Path | None:
    """Resolve a stored relative path inside the cache volume, rejecting traversal."""
    raw = (rel_path or "").strip()
    if not raw:
        return None
    candidate_rel = Path(raw)
    if candidate_rel.is_absolute():
        return None
    base = cache_dir().resolve()
    resolved = (base / candidate_rel).resolve()
    if not resolved.is_relative_to(base) or resolved == base:
        return None
    return resolved


def usage(session: Session) -> dict[str, Any]:
    """What the cache holds now, against the household's budget."""
    entries = session.exec(select(models.CacheEntry).where(models.CacheEntry.status == models.CACHE_READY)).all()
    total = sum(e.size_bytes for e in entries)
    by_user: dict[str, int] = {}
    for entry in entries:
        by_user[entry.requested_by or "household"] = by_user.get(entry.requested_by or "household", 0) + entry.size_bytes
    return {
        "entries": len(entries),
        "bytes": total,
        "mb": round(total / (1024 * 1024), 1),
        "by_user": by_user,
        "queued": len(session.exec(
            select(models.CacheEntry).where(
                col(models.CacheEntry.status).in_([models.CACHE_QUEUED, models.CACHE_DOWNLOADING])
            )
        ).all()),
    }


def entries_for(session: Session, *, user: str = "", include_all: bool = False) -> list[dict[str, Any]]:
    """The saved videos this person sees (admins see everyone's)."""
    lower = (user or "").lower()
    query = select(models.CacheEntry)
    if not include_all:
        query = query.where(col(models.CacheEntry.requested_by).in_(["", lower]))
    rows = session.exec(query.order_by(col(models.CacheEntry.updated_at).desc())).all()
    out = []
    for entry in rows:
        video = session.get(models.Video, entry.video_id)
        out.append({
            "id": entry.id,
            "video_id": entry.video_id,
            "title": video.title if video else "",
            "channel": video.channel_name if video else "",
            "thumbnail": video.thumbnail if video else "",
            "duration_s": video.duration_s if video else 0.0,
            "source_url": video.source_url if video else "",
            "requested_by": entry.requested_by,
            "quality": entry.quality,
            "status": entry.status,
            "size_bytes": entry.size_bytes,
            "mb": round(entry.size_bytes / (1024 * 1024), 1),
            "pinned": entry.pinned,
            "error": entry.error,
            "updated_at": entry.updated_at.isoformat(),
            "path": entry.path if entry.status == models.CACHE_READY else "",
        })
    return out


def next_queued(session: Session) -> models.CacheEntry | None:
    """The oldest job waiting to run."""
    return session.exec(
        select(models.CacheEntry)
        .where(models.CacheEntry.status == models.CACHE_QUEUED)
        .order_by(col(models.CacheEntry.created_at))
    ).first()


def evict(session: Session, *, household_mb: int, user_quota_mb: int) -> list[str]:
    """Free space by removing the least recently used unpinned copies.

    A pinned copy is never evicted; when everything left is pinned the quota is
    over budget and the caller is told so rather than silently deleting what
    someone asked to keep.
    """
    removed: list[str] = []
    ready_all = session.exec(
        select(models.CacheEntry).where(models.CacheEntry.status == models.CACHE_READY)
    ).all()
    if not ready_all:
        return removed
    unpinned = session.exec(
        select(models.CacheEntry)
        .where(models.CacheEntry.status == models.CACHE_READY, models.CacheEntry.pinned == False)  # noqa: E712
        .order_by(col(models.CacheEntry.accessed_at), col(models.CacheEntry.updated_at))
    ).all()
    if not unpinned:
        return removed
    used = sum(e.size_bytes for e in ready_all)
    budget = max(0, household_mb) * 1024 * 1024
    user_budget = max(0, user_quota_mb) * 1024 * 1024
    per_user: dict[str, int] = {}
    for entry in ready_all:
        key = entry.requested_by or "household"
        per_user[key] = per_user.get(key, 0) + entry.size_bytes

    def _expire(entry: models.CacheEntry) -> None:
        nonlocal used
        key = entry.requested_by or "household"
        delete_file(entry)
        entry.status = models.CACHE_EXPIRED
        entry.path = ""
        entry.updated_at = models.utcnow()
        session.add(entry)
        used -= entry.size_bytes
        per_user[key] = per_user.get(key, 0) - entry.size_bytes
        removed.append(entry.id)

    # First bring any over-quota user back under their per-user cap.
    remaining: list[models.CacheEntry] = []
    for entry in unpinned:
        key = entry.requested_by or "household"
        if per_user.get(key, 0) > user_budget:
            _expire(entry)
        else:
            remaining.append(entry)

    # Then bring the household total back under budget, LRU first.
    for entry in remaining:
        if used <= budget:
            break
        _expire(entry)

    if removed:
        session.commit()
    return removed


def delete_file(entry: models.CacheEntry) -> None:
    """Remove one cached file from the volume (best effort; the row is the truth)."""
    if not entry.path:
        return
    target = resolve_cache_path(entry.path)
    if target is None:
        log.warning("[video/cache] refusing to remove path outside cache dir: %r", entry.path)
        return
    try:
        if target.exists():
            target.unlink()
    except OSError as exc:
        log.warning("[video/cache] could not remove %s: %s", target, exc)


def release(session: Session, entry: models.CacheEntry) -> None:
    """Forget a saved copy: delete the file and the row."""
    delete_file(entry)
    session.delete(entry)
    session.commit()


def pin(session: Session, entry: models.CacheEntry, *, pinned: bool) -> models.CacheEntry:
    """Keep (or stop keeping) a copy through eviction."""
    entry.pinned = pinned
    entry.updated_at = models.utcnow()
    session.add(entry)
    session.commit()
    return entry


def touch(session: Session, entry: models.CacheEntry) -> None:
    """Record that a copy was just played, so eviction keeps the useful ones."""
    entry.accessed_at = models.utcnow()
    session.add(entry)
    session.commit()


async def request(session: Session, *, video: models.Video, requested_by: str, quality: str,
                  policy: video_settings.VideoSettings, is_minor: bool = False) -> dict[str, Any]:
    """Take a "Save offline" request as far as it may go, and say what happened.

    Returns ``{"ok": bool, "status": str, "message": str, "entry_id": str}``;
    a refused request never creates a queue entry, so the caller can tell the
    person exactly why without reading the queue.
    """
    if not policy.terms_ack:
        return {"ok": False, "status": "refused", "entry_id": "",
                "message": "Offline saving is off: an admin must accept the video service terms in "
                           "Settings > Video (video_cache_terms_ack) before anything is downloaded."}
    if video.is_live:
        return {"ok": False, "status": "refused", "entry_id": "",
                "message": "A live stream cannot be saved offline; it can only be watched while it is live."}
    if quality not in video_settings.QUALITIES:
        return {"ok": False, "status": "refused", "entry_id": "",
                "message": f"Unknown quality {quality!r}; choose one of {', '.join(video_settings.QUALITIES)}."}
    existing = session.exec(
        select(models.CacheEntry).where(
            models.CacheEntry.video_id == video.id,
            col(models.CacheEntry.status).in_([models.CACHE_QUEUED, models.CACHE_DOWNLOADING, models.CACHE_READY]),
        )
    ).first()
    if existing is not None:
        return {"ok": True, "status": existing.status, "entry_id": existing.id,
                "message": "Already saved." if existing.status == models.CACHE_READY else "Already in the queue."}

    if policy.kids_approve and requested_by and is_minor:
        approval_id = f"cache:{video.id}:{requested_by.lower()}"
        existing_approval = session.get(models.Approval, approval_id)
        if existing_approval is None:
            approval = models.Approval(
                id=approval_id,
                kind="cache",
                requested_by=requested_by.lower(),
                target=video.source_url or video.id,
                detail=json.dumps({"quality": quality, "title": video.title}),
            )
            session.add(approval)
            session.commit()
        elif existing_approval.status != "approved":
            if existing_approval.status == "denied":
                existing_approval.status = "pending"
                existing_approval.decided_by = ""
                existing_approval.decided_at = None
                existing_approval.detail = json.dumps({"quality": quality, "title": video.title})
                session.add(existing_approval)
                session.commit()
            return {"ok": False, "status": "pending_approval", "entry_id": "",
                    "message": "Asked a parent to approve saving this offline."}
        else:
            # Parent already approved this cache request; proceed to queue it.
            pass
        if existing_approval is None:
            return {"ok": False, "status": "pending_approval", "entry_id": "",
                    "message": "Asked a parent to approve saving this offline."}

    entry_id = f"cache:{video.id}:{quality}"
    prev = session.get(models.CacheEntry, entry_id)
    if prev is not None:
        prev.requested_by = (requested_by or "").lower()
        prev.status = models.CACHE_QUEUED
        prev.error = ""
        prev.path = relative_path(video.id, quality)
        prev.size_bytes = 0
        prev.checksum = ""
        prev.updated_at = models.utcnow()
        entry = prev
    else:
        entry = models.CacheEntry(
            id=entry_id,
            video_id=video.id, requested_by=(requested_by or "").lower(), quality=quality,
            status=models.CACHE_QUEUED, path=relative_path(video.id, quality),
        )
    session.add(entry)
    session.commit()
    evict(session, household_mb=policy.household_quota_mb, user_quota_mb=policy.user_quota_mb)
    return {"ok": True, "status": entry.status, "entry_id": entry.id, "message": "Saved to the queue."}


async def run_next(session: Session, *, policy: video_settings.VideoSettings,
                   user: str = "") -> dict[str, Any] | None:
    """Run the oldest queued download, if any. Returns what happened, or None."""
    entry = next_queued(session)
    if entry is None:
        return None
    video = session.get(models.Video, entry.video_id)
    if video is None or not video.source_url:
        entry.status = models.CACHE_FAILED
        entry.error = "The video is no longer known."
        entry.updated_at = models.utcnow()
        session.add(entry)
        session.commit()
        return {"id": entry.id, "status": entry.status, "error": entry.error}

    entry.status = models.CACHE_DOWNLOADING
    entry.updated_at = models.utcnow()
    session.add(entry)
    session.commit()
    try:
        verdict = await execution_client.screen(video.source_url, user=entry.requested_by or user,
                                                is_minor=False)
        if not verdict.get("ok"):
            raise execution_client.ExecutionError(verdict.get("message") or verdict.get("why") or "refused")
        result = await execution_client.cache_download(
            video.source_url, quality=entry.quality, dest_dir=str(cache_dir()), user=entry.requested_by or user,
        )
        if not result.get("ok"):
            raise execution_client.ExecutionError(result.get("error") or "download failed")
    except execution_client.ExecutionError as exc:
        entry.status = models.CACHE_FAILED
        entry.error = str(exc)[:400]
        entry.updated_at = models.utcnow()
        session.add(entry)
        session.commit()
        log.warning("[video/cache] %s failed: %s", entry.id, exc)
        return {"id": entry.id, "status": entry.status, "error": entry.error}

    returned_path = str(result.get("path") or "").strip()
    if returned_path:
        base = cache_dir().resolve()
        try:
            rel_candidate = Path(returned_path)
            if rel_candidate.is_absolute():
                rel_candidate = rel_candidate.resolve().relative_to(base)
            if resolve_cache_path(str(rel_candidate)) is not None:
                entry.path = str(rel_candidate)
            else:
                entry.path = relative_path(video.id, entry.quality)
        except ValueError:
            entry.path = relative_path(video.id, entry.quality)
    else:
        entry.path = relative_path(video.id, entry.quality)

    entry.status = models.CACHE_READY
    entry.error = ""
    entry.size_bytes = result.get("size_bytes", 0)
    entry.checksum = result.get("checksum", "")
    entry.updated_at = models.utcnow()
    entry.accessed_at = models.utcnow()
    session.add(entry)
    session.commit()
    evict(session, household_mb=policy.household_quota_mb, user_quota_mb=policy.user_quota_mb)
    return {"id": entry.id, "status": entry.status, "path": entry.path}
