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
from pydantic import BaseModel, Field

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


async def _ask(what: str, body: dict) -> dict:
    from services.gateway.main import shared_http_client

    async with shared_http_client() as client:
        answer = await client.post(f"{EXECUTION_SVC}/execute/photos/{what}", json=body,
                                   headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=60))
        if answer.status == 404:
            raise HTTPException(status_code=404, detail="No such photo")
        if answer.status != 200:
            raise HTTPException(status_code=502, detail="That did not work right now. Please try again.")
        return await answer.json()


@router.get("/stories")
async def stories(request: Request) -> dict:
    """Today's stories: on this day, a holiday through the years, a month, a year."""
    return await _ask("stories", {"user_context": await _caller(request)})


class Hidden(BaseModel):
    kind: Literal["photo", "day"]
    what: str = Field(max_length=60)


@router.post("/hidden/bring-back")
async def bring_back(request: Request, body: Hidden) -> dict:
    """Let a hidden picture or day come up as a memory again."""
    return await _ask("unhide", {"user_context": await _caller(request), **body.model_dump()})


class Words(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class Hide(BaseModel):
    what: Literal["photo", "day"]
    #: Counts for parents only; others hide for themselves.
    everyone: bool = False


async def _mark(request: Request, source: Source, file_id: int, action: str, **more: object) -> dict:
    """Do it, and answer with the hearts and words the picture has now, under the names people go by."""
    from services.gateway.main import _household_users

    who = await _caller(request)
    found = await _ask("mark", {"user_context": who, "source": source, "file_id": file_id, "action": action, **more})
    names = {str(u.get("username", "")).lower(): u.get("display_name") for u in await _household_users("memories")}
    me = str(who["user"]).strip().lower()
    parent = bool(who.get("is_admin")) or who.get("family_role") in ("father", "mother")
    return {
        "hearts": [names.get(p) or p.capitalize() for p in found["hearts"]],
        "hearted": me in found["hearts"],
        "words": [
            {"id": w["id"], "text": w["text"], "at": w["at"], "name": names.get(w["person"]) or w["person"].capitalize(),
             "may_erase": parent or w["person"] == me}
            for w in found["words"]
        ],
    }


@router.get("/photos/{source}/{file_id}/marks")
async def marks(request: Request, source: Source, file_id: int) -> dict:
    return await _mark(request, source, file_id, "look")


@router.put("/photos/{source}/{file_id}/heart")
async def heart(request: Request, source: Source, file_id: int) -> dict:
    return await _mark(request, source, file_id, "heart", on=True)


@router.delete("/photos/{source}/{file_id}/heart")
async def take_heart_back(request: Request, source: Source, file_id: int) -> dict:
    return await _mark(request, source, file_id, "heart", on=False)


@router.post("/photos/{source}/{file_id}/words")
async def write(request: Request, source: Source, file_id: int, body: Words) -> dict:
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Please write something first")
    return await _mark(request, source, file_id, "write", text=body.text.strip())


@router.delete("/photos/{source}/{file_id}/words/{number}")
async def erase(request: Request, source: Source, file_id: int, number: int) -> dict:
    return await _mark(request, source, file_id, "erase", number=number)


@router.post("/photos/{source}/{file_id}/hide")
async def hide(request: Request, source: Source, file_id: int, body: Hide) -> dict:
    """Keep this picture, or everything of its day, out of the stories. The picture itself stays."""
    return await _mark(request, source, file_id, f"hide_{body.what}", everyone=body.everyone)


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
