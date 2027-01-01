"""The Memories page's pictures: the household's shared Nextcloud account and the caller's own.

The browser never gets a Nextcloud login, so lists and pictures go through here to
``services/execution/photos.py``. The account is always the caller's: there is no way to name
another person, and no "view as".
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import re
from typing import Literal
from urllib.parse import urlencode

import aiohttp
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from services.common.task_permissions import is_household
from services.gateway.config import EXECUTION_SVC, INTERNAL_SECRET
from services.shared.media_token import sign

router = APIRouter(prefix="/api/memories")

Source = Literal["family", "mine"]
#: How long a page may stay open before a video in it needs a new address.
VIDEO_ADDRESS_S = 6 * 3600
#: Giving the family a copy takes as long as the video is large.
COPY_S = 900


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
                 face: str = Query("", max_length=60),
                 offset: int = Query(0, ge=0), limit: int = Query(120, ge=1, le=300)) -> dict:
    """One page of pictures, newest first; ``month`` starts at that month and ``face`` filters to a named person."""
    from services.gateway.main import shared_http_client

    body = {"user_context": await _caller(request), "source": source or "", "month": month, "face": face.strip(),
            "offset": offset, "limit": limit}
    async with shared_http_client() as client:
        answer = await client.post(f"{EXECUTION_SVC}/execute/photos/list", json=body,
                                   headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=60))
        if answer.status != 200:
            raise HTTPException(status_code=502, detail="The photos could not be read right now.")
        return await answer.json()


async def _ask(what: str, body: dict, seconds: int = 60) -> dict:
    from services.gateway.main import shared_http_client

    async with shared_http_client() as client:
        answer = await client.post(f"{EXECUTION_SVC}/execute/photos/{what}", json=body,
                                   headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=seconds))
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


@router.get("/faces")
async def faces(request: Request, source: Source | None = None) -> dict:
    """Names already given to faces in the pictures the caller can see, for searching by person."""
    return await _ask("faces", {"user_context": await _caller(request), "source": source or ""})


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


async def _names() -> dict[str, str]:
    """What people are called, by their user name."""
    from services.gateway.main import _household_users

    return {str(u.get("username", "")).lower(): u.get("display_name") for u in await _household_users("memories")}


async def _mark(request: Request, source: Source, file_id: int, action: str, **more: object) -> dict:
    """Do it, and answer with the hearts and words the picture has now, under the names people go by."""
    who = await _caller(request)
    found = await _ask("mark", {"user_context": who, "source": source, "file_id": file_id, "action": action, **more})
    names = await _names()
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
        "faces": [
            {"id": f["id"], "name": f["name"], "at": f["at"], "added_by": names.get(f["by"]) or f["by"].capitalize()}
            for f in found.get("faces", [])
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
    """Which of a phone's pictures its owner's Nextcloud has already, and the largest file it may send (bytes)."""
    return await _ask("known", {"user_context": await _caller(request), **body.model_dump()}) | {"largest": _max_mb() * 1024 * 1024}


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
    return await _ask("share", {"user_context": await _caller(request), "file_id": file_id}, COPY_S)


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


class Face(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.post("/photos/{source}/{file_id}/faces")
async def add_face(request: Request, source: Source, file_id: int, body: Face) -> dict:
    """Name one more person in this picture."""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Please name the person first")
    return await _mark(request, source, file_id, "face_add", text=name)


@router.patch("/photos/{source}/{file_id}/faces/{number}")
async def rename_face(request: Request, source: Source, file_id: int, number: int, body: Face) -> dict:
    """Give a named person in this picture another name."""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Please name the person first")
    return await _mark(request, source, file_id, "face_rename", number=number, text=name)


@router.delete("/photos/{source}/{file_id}/faces/{number}")
async def remove_face(request: Request, source: Source, file_id: int, number: int) -> dict:
    """Take one named person back out of this picture."""
    return await _mark(request, source, file_id, "face_remove", number=number)


class RecognizeRef(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    images: list[str] = Field(min_length=1, max_length=16)


class Recognize(BaseModel):
    references: list[RecognizeRef] = Field(min_length=1, max_length=8)
    max_faces: int = Field(default=8, ge=1, le=32)


@router.post("/photos/{source}/{file_id}/recognize")
async def recognize(request: Request, source: Source, file_id: int, body: Recognize) -> dict:
    """Suggest who is in this picture: the saved portrait references are matched against its faces."""
    from services.gateway.agent_loop import sd_proxy_base_url
    from services.gateway.main import shared_http_client

    who = await _caller(request)
    photo_body = {"user_context": who, "source": source, "file_id": file_id, "size": 768, "original": False}
    async with shared_http_client() as client:
        answer = await client.post(f"{EXECUTION_SVC}/execute/photos/file", json=photo_body,
                                   headers={"X-Internal-Secret": INTERNAL_SECRET},
                                   timeout=aiohttp.ClientTimeout(total=180))
        if answer.status == 404:
            raise HTTPException(status_code=404, detail="No such photo")
        kind = answer.headers.get("Content-Type", "")
        if answer.status != 200 or not kind.startswith("image/"):
            raise HTTPException(status_code=502, detail="The photo could not be read right now.")
        image_data = "data:{};base64,{}".format(kind.split(";", 1)[0], base64.b64encode(await answer.read()).decode())
        try:
            proxy = await sd_proxy_base_url()
            named = await client.post(f"{proxy}/vision/faces",
                                      json={"image": image_data,
                                            "references": [{"name": ref.name.strip(), "images": ref.images}
                                                           for ref in body.references],
                                            "max_faces": body.max_faces},
                                      timeout=aiohttp.ClientTimeout(total=120))
        except Exception as err:
            raise HTTPException(status_code=503, detail="Portrait matching is not reachable right now.") from err
    if named.status == 503:
        raise HTTPException(status_code=503, detail="Portrait matching is not available right now.")
    if named.status != 200:
        raise HTTPException(status_code=502, detail="Portrait matching could not run right now.")
    return await named.json()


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


def _video_scope(source: str, file_id: int) -> str:
    return f"memories-video:{source}:{file_id}"


@router.post("/videos/{source}/{file_id}/address")
async def video_address(request: Request, source: Source, file_id: int) -> dict:
    """An address a ``<video>`` can open, which sends no login: for this person and this one video, for a few hours."""
    user = str((await _caller(request))["user"])
    token, _ = sign(user, ttl=VIDEO_ADDRESS_S, scope=_video_scope(source, file_id))
    return {"path": f"/api/memories/videos/{source}/{file_id}?{urlencode({'user': user, 'mt': token})}"}


@router.get("/videos/{source}/{file_id}")
async def video(request: Request, source: Source, file_id: int) -> StreamingResponse:
    """The video in pieces. ``Range`` goes through to Nextcloud, so a player can jump."""
    from services.gateway import main as gateway

    who = await gateway._resolve_identity_from_media_token(request, _video_scope(source, file_id))
    who = gateway._identity_cred_dict(who) if who else {}
    if not who.get("user") or is_household(who["user"]):
        raise HTTPException(status_code=401, detail="Please sign in")
    wanted = {name: request.headers[name] for name in ("range", "if-range") if name in request.headers}
    async with gateway.shared_http_client() as client:
        try:
            answer = await client.post(
                f"{EXECUTION_SVC}/execute/photos/video", json={"user_context": who, "source": source, "file_id": file_id},
                headers=wanted | {"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=150))
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise HTTPException(status_code=502, detail="The video could not be read right now.") from exc
    kind = answer.headers.get("Content-Type", "")
    if answer.status not in (200, 206, 416) or not kind.startswith("video/"):
        answer.close()
        raise HTTPException(status_code=404 if answer.status == 404 else 416 if answer.status == 416 else 502, detail="The video could not be read right now.")

    async def pieces():
        try:
            async for piece in answer.content.iter_chunked(256 * 1024):
                yield piece
        finally:
            answer.close()

    kept = {name: answer.headers[name] for name in ("Content-Length", "Content-Range", "Accept-Ranges", "ETag") if name in answer.headers}
    return StreamingResponse(pieces(), status_code=answer.status, media_type=kind,
                             headers=kept | {"Cache-Control": "private, no-store", "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"})


class AlbumTitle(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ForAlbum(BaseModel):
    source: Source
    id: int = Field(ge=1)


async def _album(request: Request, action: str, **more: object) -> dict:
    return await _ask("albums", {"user_context": await _caller(request), "action": action, **more}, COPY_S if action == "add" else 60)


def _made_by(album: dict, names: dict[str, str]) -> dict:
    maker = album.pop("maker", "")
    return album | {"made_by": names.get(maker) or maker.capitalize()}


@router.get("/albums")
async def albums(request: Request) -> dict:
    """The family's albums, newest first. Everybody in the family sees all of them."""
    found, names = await _album(request, "list"), await _names()
    return {"albums": [_made_by(album, names) for album in found["albums"]]}


@router.post("/albums")
async def make_album(request: Request, body: AlbumTitle) -> dict:
    return await _album(request, "make", title=body.title)


@router.get("/albums/{number}")
async def album(request: Request, number: int) -> dict:
    return _made_by(await _album(request, "look", album=number), await _names())


@router.put("/albums/{number}")
async def rename_album(request: Request, number: int, body: AlbumTitle) -> dict:
    return await _album(request, "rename", album=number, title=body.title)


@router.delete("/albums/{number}")
async def delete_album(request: Request, number: int) -> dict:
    """The album goes, its pictures stay."""
    return await _album(request, "delete", album=number)


@router.post("/albums/{number}/photos")
async def add_to_album(request: Request, number: int, body: ForAlbum) -> dict:
    """Add a picture. One of the caller's own is shared with the family for it."""
    return await _album(request, "add", album=number, source=body.source, file_id=body.id)


@router.delete("/albums/{number}/photos/{file_id}")
async def take_out_of_album(request: Request, number: int, file_id: int) -> dict:
    return await _album(request, "remove", album=number, file_id=file_id)
