"""Link previews for the private chat, made once by the sender's device.

The private chat promises that the server cannot read a message, so a preview
follows Signal's model: the *sender's* app asks for one while composing, puts
it inside the sealed message, and the other parent's app only ever draws what
it decrypted. Nothing is fetched when a message is read, so no site (and no
video host) learns that a message was opened.

A browser cannot fetch another site's page itself (CORS), so the sender's app
asks this route (``POST /api/private-chat/chats/<token>/link-preview``) to do
it. The general part of a preview (the address checks, the fetch, the page
parse, the thumbnail and the assembled preview) is shared with the family
chat in ``services/common/link_preview.py``; this module keeps only the
private chat's own route and rate limit, and behaves exactly as before.

* Only a member of that private chat who is still a parent may ask, at most
  ``RATE_LIMIT`` times per ``RATE_WINDOW_S``.
* The page's address is never logged and nothing is stored: the answer goes
  back to the device and is forgotten. Errors are logged by type only (an
  aiohttp error's text contains the address).

The answer is ``{url, title, description, site_name, kind, image, embed}``:
``kind`` is ``"link"``, ``"video"`` or ``"audio"``; ``image`` is a small JPEG
thumbnail as a data URL (re-encoded here, so the receiver never decodes a
stranger's file format); ``embed`` says how the receiver may play it once
tapped: ``{"provider": "youtube", "id"}``, ``{"provider": "vimeo", "id",
"hash"?}`` or ``{"provider": "file", "src", "mime"}``.
"""
from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from services.common.link_preview import MAX_URL_CHARS, FetchFailed, Refused, build_preview
from services.gateway import private_chat

log = logging.getLogger("gateway.private_chat_preview")

router = APIRouter(prefix="/api/private-chat")

#: Previews per person per window.
RATE_LIMIT = 30
RATE_WINDOW_S = 60


# --- Who may ask, and how often -----------------------------------------------


def _now() -> float:
    """The clock the window is counted on. A seam, so a test cannot straddle a boundary."""
    return time.time()


def _claim(user: str, now: float | None = None) -> bool:
    """Count one preview for ``user``; False once ``RATE_LIMIT`` are used in this window."""
    from services.gateway.cache import get_redis

    window = int((now if now is not None else _now()) // RATE_WINDOW_S)
    key = f"private-chat:link-preview:{user}:{window}"
    r = get_redis()
    count = r.incr(key)
    if count == 1:
        r.expire(key, RATE_WINDOW_S * 2)
    return int(count) <= RATE_LIMIT


@router.post("/chats/{token}/link-preview")
async def link_preview(token: str, request: Request):
    """Fetch one page for its preview, for the sender to seal into the message. Nothing is logged or kept."""
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="A JSON body is required.") from exc
    url = body.get("url") if isinstance(body, dict) else None
    if not isinstance(url, str) or not url.strip() or len(url) > MAX_URL_CHARS:
        raise HTTPException(status_code=422, detail="url is required.")
    url = url.strip()
    user, _chat, _people = await private_chat._member_chat(request, token)
    try:
        allowed = await asyncio.to_thread(_claim, user)
    except Exception as exc:
        log.warning("[private-chat] link preview limit unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Link previews are unavailable right now.") from exc
    if not allowed:
        return JSONResponse(status_code=429, content={"detail": "Too many link previews; try again in a minute."},
                            headers={"Retry-After": str(RATE_WINDOW_S)})
    try:
        preview = await build_preview(url)
    except Refused:
        raise HTTPException(status_code=422, detail="That address cannot be previewed.") from None
    except FetchFailed:
        raise HTTPException(status_code=502, detail="The page could not be read.") from None
    except Exception as exc:
        log.warning("[private-chat] link preview failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="The page could not be read.") from None
    if preview is None:
        raise HTTPException(status_code=404, detail="Nothing to preview.")
    return preview
