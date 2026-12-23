"""Everything the Videos app needs from execution, over its internal API.

Execution owns the pinned yt-dlp/ffmpeg toolchain, the safety screening and the
media file server (docs/VIDEO_APP_PLAN.md, "Services and ownership"), so this
service never shells out to yt-dlp itself: it asks execution to search, to read
a video's metadata, to screen a URL for the person asking, to list a channel's
recent uploads, and to download an offline copy into the cache volume.

Every call carries ``X-Internal-Secret`` and names the person on whose behalf
it runs, so execution screens as that person (a child always gets strict
screening) and the audit trail says who asked.
"""
from __future__ import annotations

import logging
from typing import Any

import aiohttp

from services.config import EXECUTION_SVC_URL, INTERNAL_SECRET

log = logging.getLogger("video.execution")

#: A metadata read is quick; a download is not, and gets its own longer budget.
_READ_TIMEOUT_S = 60.0
_DOWNLOAD_TIMEOUT_S = 1800.0


class ExecutionError(RuntimeError):
    """Execution could not do what was asked, with its reason."""


def _headers(user: str = "", is_minor: bool = False) -> dict[str, str]:
    return {
        "X-Internal-Secret": INTERNAL_SECRET,
        "X-User-Id": user or "",
        "X-User-Is-Minor": "true" if is_minor else "false",
    }


async def _post(path: str, payload: dict[str, Any], *, timeout: float = _READ_TIMEOUT_S) -> dict[str, Any]:
    url = f"{EXECUTION_SVC_URL.rstrip('/')}{path}"
    headers = _headers(str(payload.get("user") or ""), bool(payload.get("is_minor")))
    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as client,
            client.post(url, json=payload, headers=headers) as resp,
        ):
            body = await resp.json(content_type=None)
    except Exception as exc:
        raise ExecutionError(f"execution did not answer for {path}: {exc}") from exc
    if not isinstance(body, dict):
        raise ExecutionError(f"execution answered {path} with {type(body).__name__}, not an object")
    if _failed(body):
        raise ExecutionError(str(body.get("message") or body.get("error") or f"execution failed on {path}"))
    return body


def _failed(body: dict[str, Any]) -> bool:
    """Whether execution reported the call itself as failed.

    A refused screen or a download that could not finish is an *answer*
    (``ok: false`` with a reason), not a failed call, so those come back to the
    caller instead of raising here.
    """
    return str(body.get("status") or "").upper() in ("FAILURE", "ERROR")


async def search(query: str, *, platform: str = "youtube", limit: int = 20, user: str = "",
                 is_minor: bool = False, safe_search: str = "") -> list[dict[str, Any]]:
    """Search one enabled platform, screened for the person asking."""
    body = await _post("/execute/video/search", {
        "query": query,
        "platform": platform,
        "limit": limit,
        "user": user,
        "is_minor": is_minor,
        "safe_search": safe_search,
    })
    return list(body.get("results") or [])


async def info(url: str, *, user: str = "") -> dict[str, Any]:
    """A video's metadata as the site states it (title, channel, rating, live)."""
    body = await _post("/execute/video/info", {"url": url, "user": user})
    return dict(body.get("info") or {})


async def screen(url: str, *, user: str = "", is_minor: bool = False, shared: bool = True) -> dict[str, Any]:
    """Whether this person may play or keep ``url`` (execution's video_safety)."""
    body = await _post("/execute/video/screen", {
        "url": url, "user": user, "is_minor": is_minor, "shared": shared,
    })
    return {
        "ok": bool(body.get("ok")),
        "why": str(body.get("why") or ""),
        "title": str(body.get("title") or ""),
        "channel": str(body.get("channel") or ""),
        "age_limit": body.get("age_limit"),
        "message": str(body.get("message") or ""),
    }


async def channel(url: str, *, limit: int = 15, user: str = "") -> dict[str, Any]:
    """A channel's (or playlist's) recent uploads, newest first."""
    body = await _post("/execute/video/channel", {"url": url, "limit": limit, "user": user})
    return {"channel": dict(body.get("channel") or {}), "videos": list(body.get("videos") or [])}


async def cache_download(url: str, *, quality: str, dest_dir: str, user: str = "") -> dict[str, Any]:
    """Download an offline copy into the cache volume; returns where it landed."""
    body = await _post("/execute/video/cache", {
        "url": url, "quality": quality, "dest_dir": dest_dir, "user": user,
    }, timeout=_DOWNLOAD_TIMEOUT_S)
    return {
        "ok": bool(body.get("ok")),
        "path": str(body.get("path") or ""),
        "size_bytes": int(body.get("size_bytes") or 0),
        "checksum": str(body.get("checksum") or ""),
        "title": str(body.get("title") or ""),
        "duration_s": float(body.get("duration_s") or 0.0),
        "error": str(body.get("error") or body.get("message") or ""),
    }
