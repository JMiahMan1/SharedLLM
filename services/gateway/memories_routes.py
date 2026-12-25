"""The Memories page's pictures: the household's shared Nextcloud account and the caller's own.

The browser never gets a Nextcloud login, so lists and pictures go through here to
``services/execution/photos.py``. The account is always the caller's: there is no way to name
another person, and no "view as".
"""
from __future__ import annotations

from typing import Literal

import aiohttp
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from services.common.task_permissions import is_household
from services.gateway.config import EXECUTION_SVC, INTERNAL_SECRET

router = APIRouter(prefix="/api/memories")

Source = Literal["family", "mine"]


async def _caller(request: Request) -> dict:
    from services.gateway.main import _identity_cred_dict, _resolve_identity_from_request

    who = _identity_cred_dict(await _resolve_identity_from_request(request))
    # Family pictures are for the family: a request nobody is recognised in gets none.
    if not who.get("user") or is_household(who["user"]):
        raise HTTPException(status_code=401, detail="Please sign in")
    return who


@router.get("/photos")
async def photos(request: Request, source: Source | None = None,
                 month: str = Query("", pattern=r"^(\d{4}-\d{2})?$"),
                 offset: int = Query(0, ge=0), limit: int = Query(120, ge=1, le=300)) -> dict:
    """One page of pictures, newest first; ``month`` starts at that month."""
    from services.gateway.main import shared_http_client

    body = {"user_context": await _caller(request), "source": source or "", "month": month, "offset": offset, "limit": limit}
    async with shared_http_client() as client:
        answer = await client.post(f"{EXECUTION_SVC}/execute/photos/list", json=body,
                                   headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=60))
        if answer.status != 200:
            raise HTTPException(status_code=502, detail="The photos could not be read right now.")
        return await answer.json()


@router.get("/photos/{source}/{file_id}")
async def photo(request: Request, source: Source, file_id: int, size: int = Query(512, ge=32, le=2560),
                original: bool = False) -> Response:
    """A thumbnail of one picture, or the original to keep."""
    from services.gateway.main import shared_http_client

    body = {"user_context": await _caller(request), "source": source, "file_id": file_id, "size": size, "original": original}
    async with shared_http_client() as client:
        answer = await client.post(f"{EXECUTION_SVC}/execute/photos/file", json=body,
                                   headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=180))
        content = await answer.read()
        kind = answer.headers.get("Content-Type", "")
    if answer.status == 404:
        raise HTTPException(status_code=404, detail="No such photo")
    if kind.startswith("image/svg"):  # a drawing can carry scripts; it is not a photo
        raise HTTPException(status_code=404, detail="No such photo")
    if answer.status != 200 or not kind.startswith("image/"):
        raise HTTPException(status_code=502, detail="The photo could not be read right now.")
    return Response(content=content, media_type=kind,
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})
