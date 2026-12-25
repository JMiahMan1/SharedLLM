"""The Memories page's pictures: the household's shared Nextcloud account and the caller's own.

The browser never gets a Nextcloud login, so lists and pictures go through here to
``services/execution/photos.py``. The account is always the caller's: there is no way to name
another person, and no "view as".
"""
from __future__ import annotations

import contextlib
import json
import os
import re
from typing import Literal, Any

import aiohttp
from fastapi import APIRouter, HTTPException, Query, Request, Path as FPath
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
        return await _answer(answer)


async def _answer(answer) -> dict:
    """What the photo store said; its own words where they are meant for the person."""
    if answer.status == 200:
        return await answer.json()
    words = None
    if answer.status in (400, 403, 404, 409, 415, 502, 503, 507):
        with contextlib.suppress(Exception):
            words = (await answer.json()).get("detail")
    if isinstance(words, str) and words:
        raise HTTPException(status_code=answer.status, detail=words)
    raise HTTPException(status_code=404 if answer.status == 404 else 502,
                        detail="No such photo" if answer.status == 404 else "That did not work right now. Please try again.")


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


class ToSend(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(max_length=255)
    size: int = Field(ge=0)


class Known(BaseModel):
    pictures: list[ToSend] = Field(max_length=200)


@router.post("/photos/known")
async def known(request: Request, body: Known) -> dict:
    """Which of a phone's pictures its owner's Nextcloud has already."""
    return await _ask("known", {"user_context": await _caller(request), **body.model_dump()})


def _max_mb() -> int:
    """The largest picture or video, from ``PHOTO_UPLOAD_MAX_MB`` (default 1024)."""
    try:
        return max(1, int(os.getenv("PHOTO_UPLOAD_MAX_MB", "") or 1024))
    except ValueError:
        return 1024


@router.post("/photos/mine")
async def upload(request: Request, name: str = Query(min_length=1, max_length=255), taken: int = Query(ge=0),
                 sha256: str = Query("", pattern=r"^([0-9a-f]{64})?$")) -> dict:
    """A picture for the caller's own Nextcloud: its bytes are the body. Never the family's account."""
    from services.gateway.main import shared_http_client

    who, limit = await _caller(request), _max_mb() * 1024 * 1024
    too_large = HTTPException(status_code=413, detail=f"This file is too large. The limit is {_max_mb()} MB.")
    kind = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if not re.fullmatch(r"(image|video)/[a-z0-9.+-]+", kind):
        raise HTTPException(status_code=415, detail="Only pictures and videos can be added here.")
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > limit:
        raise too_large
    refused = False

    async def body():
        nonlocal refused
        sent = 0
        async for chunk in request.stream():
            sent += len(chunk)
            if sent > limit:
                refused = True
                raise ConnectionError("file too large")
            yield chunk

    form = aiohttp.FormData()
    for field, value in (("user_context", json.dumps(who)), ("name", name), ("taken", str(taken)), ("sha256", sha256)):
        form.add_field(field, value)
    form.add_field("file", body(), filename="picture", content_type=kind)
    try:
        async with shared_http_client() as client:
            answer = await client.post(f"{EXECUTION_SVC}/execute/photos/upload", data=form, headers={"X-Internal-Secret": INTERNAL_SECRET},
                                       timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=900))
            return await _answer(answer)
    except (aiohttp.ClientError, ConnectionError, TimeoutError) as exc:
        if refused:
            raise too_large from None
        raise HTTPException(status_code=502, detail="That did not work right now. Please try again.") from exc


@router.post("/photos/mine/{file_id}/share")
async def share(request: Request, file_id: int) -> dict:
    """Give the family a copy of one of one's own pictures."""
    return await _ask("share", {"user_context": await _caller(request), "file_id": file_id})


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


def _err(status_code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=detail)


async def _exec_json(path: str, body: dict, timeout: int = 60) -> dict:
    from services.gateway.main import shared_http_client

    async with shared_http_client() as client:
        answer = await client.post(
            f"{EXECUTION_SVC}{path}",
            json=body,
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=timeout),
        )
        if answer.status == 200:
            return await answer.json()
        try:
            payload = await answer.json()
            detail = payload.get("detail") or payload.get("error") or "Request failed"
        except Exception:
            detail = (await answer.text()).strip() or "Request failed"
        raise _err(answer.status, detail)


@router.get("/albums")
async def list_albums(request: Request) -> dict:
    """List all family albums (every signed-in family member can see them)."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/list", {"user_context": who})


class CreateAlbum(BaseModel):
    title: str = Field(min_length=1, max_length=80)


@router.post("/albums")
async def create_album(request: Request, body: CreateAlbum) -> dict:
    """Create a new album."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/create", {"user_context": who, "title": body.title})


class AddPhotoToAlbum(BaseModel):
    photo_id: int = Field(ge=1)
    source: Source = "family"


@router.post("/albums/{album_id}/photos")
async def add_photo_to_album(request: Request, album_id: int = FPath(ge=1), body: AddPhotoToAlbum = ...) -> dict:
    """Add a photo to an album. A personal photo answers 409 "Share it with the family first"."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/add_photo", {
        "user_context": who,
        "album_id": album_id,
        "photo_id": body.photo_id,
        "source": body.source,
    })


@router.delete("/albums/{album_id}/photos/{photo_id}")
async def remove_photo_from_album(request: Request, album_id: int = FPath(ge=1), photo_id: int = FPath(ge=1)) -> dict:
    """Remove a photo from an album (adder or parent)."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/remove_photo", {
        "user_context": who,
        "album_id": album_id,
        "photo_id": photo_id,
        "source": "family",
    })


@router.get("/albums/{album_id}/photos")
async def get_album_photos(request: Request, album_id: int = FPath(ge=1)) -> dict:
    """Get all photos in an album (missing Nextcloud photos are left out silently)."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/photos", {"user_context": who, "album_id": album_id})


class RenameAlbum(BaseModel):
    title: str = Field(min_length=1, max_length=80)


@router.put("/albums/{album_id}")
async def rename_album(request: Request, album_id: int = FPath(ge=1), body: RenameAlbum = ...) -> dict:
    """Rename an album (maker or parent)."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/rename", {"user_context": who, "album_id": album_id, "title": body.title})


@router.delete("/albums/{album_id}")
async def delete_album(request: Request, album_id: int = FPath(ge=1)) -> dict:
    """Delete an album (maker or parent). Never touches photos."""
    who = await _caller(request)
    return await _exec_json("/execute/photos/albums/delete", {"user_context": who, "album_id": album_id})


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
