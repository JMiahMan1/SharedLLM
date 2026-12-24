"""The household's latest information, for phones that cannot reach the server.

An online phone asks ``GET /api/offline/snapshot`` now and then. The answer is
a small set of items for **every** family member, each one built by asking this
gateway's own routes *as that member* (so every existing sharing rule decides
what is in it: location sharing, Bible sharing, whose calendar...), then
compressed and sealed with that member's offline seal key (the private chat's
AES-256-GCM envelope, under the key derived from their own API key, as in
offline_relay). The filtering happens here, before anything leaves the server:
an item is only ever made for a member who may see it, and only that member's
phone can open it.

Phones pass the sealed items to each other over Bluetooth (FamilyMesh), newest
first by the server's version, so the freshest phone updates the rest hop by
hop whether or not any of them is online. A relay carries other members' items
as ciphertext it cannot read, and cannot make or alter one (AES-GCM under a key
only the server and that member hold).

Each item's ``version`` is the time (ms) the server first produced its current
content, so it changes only when the content does and newest wins everywhere.
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request

from services.gateway import offline_relay

log = logging.getLogger(__name__)

router = APIRouter()

#: Largest item kept (after compression); anything bigger is left out, never cut.
ITEM_MAX_BYTES = 12 * 1024
#: Items are offered again after this long even if unchanged (their age then shows how fresh).
VERSION_TTL_S = 30 * 86400
#: A member's items, once built, serve every phone asking within this long.
BUILD_CACHE_S = 60
#: A source's last good sealed item is kept this long, so a source that fails or is
#: late answers from it until a rebuild succeeds (and is built again next request).
LAST_GOOD_TTL_S = 86400
#: Maximum source calls at once over all members of a snapshot (parallelism limit).
MAX_PARALLEL_BUILDS = 6
#: Maximum time (s) to wait for building a single source before keeping its last good item.
BUILD_TIMEOUT_S = 5


def _today_window(now: float) -> tuple[str, str]:
    start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return start.isoformat(), (start + timedelta(days=1)).isoformat()


def sources(now: float) -> dict[str, tuple[str, str, dict | None]]:
    """Item key -> (method, path, body) of the route that fills it, asked as the member."""
    start, end = _today_window(now)
    return {
        "locations": ("GET", "/api/users/location/all", None),
        "near": ("GET", "/api/geo/proximity/near", None),
        "trips": ("GET", "/api/geo/trips?limit=10", None),
        "shopping": ("POST", "/api/communication/notes/read", dict(offline_relay.SHOPPING_NOTE)),
        "calendars": ("GET", "/api/communication/calendar/calendars", None),
        "calendar": ("GET", f"/api/communication/calendar/events?start={start}&end={end}", None),
        "reminders": ("GET", "/api/communication/timers", None),
        "bible": ("GET", "/api/bible/daily", None),
        "recipes": ("POST", "/api/recipes/cookbook/list", {}),
    }


def trim(key: str, data: Any) -> Any:
    """Only what an offline screen shows, so items stay small."""
    if key == "trips" and isinstance(data, dict):
        keep = ("id", "user_id", "user_name", "start_time", "end_time", "start_location", "end_location",
                "vehicle_name", "vehicle_source", "together", "distance_miles")
        return {"trips": [{k: t.get(k) for k in keep} for t in (data.get("trips") or [])[:10] if isinstance(t, dict)]}
    if key == "shopping" and isinstance(data, dict):
        return {"text": str(data.get("message") or "") if data.get("status") == "SUCCESS" else ""}
    if key == "calendars" and isinstance(data, dict):
        # Keep the calendar list; cap size by trimming entries.
        source = data
        calendars = data.get("calendars")
        if not isinstance(calendars, list) and isinstance(data.get("detail"), dict):
            source = data["detail"]
            calendars = source.get("calendars")
        if isinstance(calendars, list):
            keep = ("name", "id", "color", "type", "slug", "source", "displayName", "display_name",
                    "integration", "owner", "owner_label", "can_edit", "can_delete", "read_only")
            trimmed = []
            for c in calendars[:50]:
                if isinstance(c, dict):
                    trimmed.append({k: c[k] for k in keep if k in c})
                elif isinstance(c, str):
                    trimmed.append(c)
            return {"calendars": trimmed}
        return data
    if key == "recipes" and isinstance(data, dict):
        # Cookbook list: keep only the recipe shelf entries (path/title/category/image) for offline browsing.
        detail = data.get("detail")
        notes = detail.get("notes") if isinstance(detail, dict) else None
        if isinstance(notes, list):
            keep = ("path", "title", "category", "image")
            trimmed = []
            for n in notes[:100]:
                if isinstance(n, dict):
                    trimmed.append({k: n[k] for k in keep if k in n})
            return {"recipes": trimmed}
        return data
    return data


def pack(data: Any) -> str | None:
    """Compressed JSON, base64, or None when too big to carry."""
    raw = gzip.compress(json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8"), mtime=0)
    return base64.b64encode(raw).decode() if len(raw) <= ITEM_MAX_BYTES else None


async def version_of(conn, member: str, key: str, digest: str, now_ms: int) -> int:
    """When the server first produced this content (ms): unchanged content keeps its version."""
    rkey = f"offline_cache:ver:{member}:{key}"
    stored = await conn.get(rkey)
    if stored:
        old_digest, _, old_version = stored.partition("|")
        if old_digest == digest and old_version.isdigit():
            return int(old_version)
    await conn.set(rkey, f"{digest}|{now_ms}", ex=VERSION_TTL_S)
    return now_ms


class SourceDown(Exception):
    """A source that was late or broken: it says nothing about what the member may see."""


async def _build_one_source(
    conn, member: str, api_key: str, now: float, key: str,
    method: str, path: str, body: dict | None,
) -> dict | None:
    """One sealed item, or None when there is nothing for this member (not allowed, or too big).

    The item carries only the sealed envelope beside its addressee: the content
    rides inside the seal, which only that member's phone can open.
    """
    _, seal_key = offline_relay.derive_keys(api_key)
    try:
        code, data = await asyncio.wait_for(
            offline_relay._call_self(method, path, api_key, body or {}),
            timeout=BUILD_TIMEOUT_S,
        )
    except Exception as e:
        raise SourceDown(type(e).__name__) from e
    if code >= 500:
        raise SourceDown(f"HTTP {code}")
    if code != 200 or data is None:
        return None
    packed = pack(trim(key, data))
    if packed is None:
        return None
    digest = hashlib.sha256(packed.encode()).hexdigest()
    version = await version_of(conn, member, key, digest, int(now * 1000))
    sealed = offline_relay.seal(seal_key, {"to": member, "key": key, "version": version, "data": packed})
    return {"to": member, "key": key, "version": version, "env": sealed}


async def build_for(conn, member: str, api_key: str, now: float,
                    semaphore: asyncio.Semaphore | None = None,
                    only: set[str] | None = None) -> tuple[list[dict], set[str]]:
    """Every item ``member`` may see, sealed for them, plus the keys whose source was down.

    The sources are asked at the same time (the caller shares one semaphore over
    all members). One that is down answers with the last good item of that member
    for up to a day. One that says no answers with nothing, and its old item is
    forgotten: whoever stops sharing something must not be seen for another day.
    ``only`` builds just those keys, for a retry of what was down.
    """
    sem = semaphore if semaphore is not None else asyncio.Semaphore(MAX_PARALLEL_BUILDS)
    failed: set[str] = set()

    async def _one(key: str, method: str, path: str, body: dict | None) -> dict | None:
        kept = f"offline_cache:last_good:{member}:{key}"
        async with sem:
            try:
                item = await _build_one_source(conn, member, api_key, now, key, method, path, body)
            except SourceDown as e:
                log.info(f"[offline-cache] {key} is down: {e}")
                failed.add(key)
                last = await conn.get(kept)
                return json.loads(last) if last else None
        if item is None:
            await conn.delete(kept)
        else:
            await conn.set(kept, json.dumps(item), ex=LAST_GOOD_TTL_S)
        return item

    wanted = {k: v for k, v in sources(now).items() if only is None or k in only}
    built = await asyncio.gather(*(_one(k, m, p, b) for k, (m, p, b) in wanted.items()))
    return [item for item in built if item is not None], failed


async def _member_items(conn, member: str, now: float, semaphore: asyncio.Semaphore) -> list[dict]:
    """A member's items: built once a minute at most, what was down is asked again each time."""
    api_key = await offline_relay._sender_key(member)
    if not api_key:
        return []
    cache_key = f"offline_cache:items:{member}"
    cached = await conn.get(cache_key)
    entry = json.loads(cached) if cached else None
    if not isinstance(entry, dict) or now - entry.get("built_at", 0) >= BUILD_CACHE_S:
        items, failed = await build_for(conn, member, api_key, now, semaphore)
        built_at = now
    elif not entry["failed"]:
        return entry["items"]
    else:
        retry = set(entry["failed"])
        again, failed = await build_for(conn, member, api_key, now, semaphore, only=retry)
        items = [i for i in entry["items"] if i["key"] not in retry] + again
        # Its age stays: a source that stays down must not keep the others from being renewed.
        built_at = entry["built_at"]
    await conn.set(cache_key, json.dumps({"items": items, "failed": sorted(failed), "built_at": built_at}), ex=BUILD_CACHE_S)
    return items


async def _household() -> list[str]:
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, shared_http_client

    async with shared_http_client() as client:
        resp = await client.get(f"{IDENTITY_SVC}/api/internal/activity-sharing",
                                headers={"X-Internal-Secret": INTERNAL_SECRET})
        if resp.status != 200:
            return []
        data = await resp.json()
    return sorted({str(u.get("username") or "").lower() for u in (data or {}).get("users", []) if u.get("username")})


@router.get("/api/offline/snapshot")
async def snapshot(request: Request):
    """The household's latest information, sealed per member, for a phone to carry."""
    from services.gateway.main import _require_authenticated
    from services.gateway.notices import _redis

    me = str(await _require_authenticated(request)).split(".")[-1].lower()
    now = time.time()
    members = await _household()
    if me not in members:
        members.append(me)
    # At most this many source calls at once over all members of this answer.
    semaphore = asyncio.Semaphore(MAX_PARALLEL_BUILDS)
    async with _redis() as conn:
        per_member = await asyncio.gather(*(_member_items(conn, member, now, semaphore) for member in members))
    items = [item for member_items in per_member for item in member_items]
    return {"generated_at": int(now * 1000), "items": items}
