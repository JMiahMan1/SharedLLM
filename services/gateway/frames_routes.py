"""Gateway proxy for Frameo picture frames (services/frames).

Signed-in family members may list frames, see the queue, and send pictures.
Pairing, renaming and forgetting are for parents and admins only.

Sending from Memories fetches the picture the same way the Memories routes do:
always with the caller's own account, so nobody can send a picture they cannot
see.  Only the Memories sources ("family" and "mine") are accepted here.
"""
from __future__ import annotations

import json as _json
import logging
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from services.common.task_permissions import is_household
from services.gateway.config import EXECUTION_SVC, FRAMES_SVC, INTERNAL_SECRET

log = logging.getLogger("gateway.frames_routes")

router = APIRouter(prefix="/api/frames", tags=["frames"])

_TIMEOUT = aiohttp.ClientTimeout(total=150)
_FETCH_TIMEOUT = aiohttp.ClientTimeout(total=180)
_UPSTREAM_DOWN = "The picture frame service did not answer"


async def _acting_identity(request: Request) -> dict[str, Any]:
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    if is_household(str(ident.get("user") or "")):
        raise HTTPException(status_code=401, detail="Authentication required")
    return ident


async def _require_family_member(request: Request) -> dict[str, Any]:
    return await _acting_identity(request)


async def _require_parent_or_admin(request: Request) -> dict[str, Any]:
    from services.gateway.calls import is_parent

    ident = await _acting_identity(request)
    if not is_parent(ident):
        raise HTTPException(status_code=403, detail="Only parents and admins can manage picture frames")
    return ident


def _safe_detail(body: Any, default: str = _UPSTREAM_DOWN) -> str:
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str) and detail.strip():
            clean = " ".join(detail.split())
            # Do not leak internal addresses/tokens.
            if "://" not in clean and "token" not in clean.lower():
                return clean[:300]
    return default


async def _call(method: str, path: str, *, json: Any = None) -> Any:
    from services.gateway.main import shared_http_client

    headers = {"X-Internal-Secret": INTERNAL_SECRET}
    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{FRAMES_SVC.rstrip('/')}{path}",
            json=json,
            headers=headers,
            timeout=_TIMEOUT,
        ) as resp:
            status = resp.status
            try:
                body = await resp.json(content_type=None)
            except Exception:
                body = None
    except Exception as err:
        log.warning("frames service unreachable (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail=_UPSTREAM_DOWN) from None

    if 200 <= status < 300:
        return body if body is not None else {}
    raise HTTPException(status_code=status if status >= 400 else 502, detail=_safe_detail(body))


async def _call_stream(method: str, path: str, *, data: bytes, params: dict[str, str] | None = None) -> Response:
    from services.gateway.main import shared_http_client

    headers = {"X-Internal-Secret": INTERNAL_SECRET, "Content-Type": "application/octet-stream"}
    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{FRAMES_SVC.rstrip('/')}{path}",
            params=params,
            data=data,
            headers=headers,
            timeout=_TIMEOUT,
        ) as resp:
            status = resp.status
            raw = await resp.read()
            ctype = resp.headers.get("Content-Type", "application/json")
    except Exception as err:
        log.warning("frames service unreachable (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail=_UPSTREAM_DOWN) from None

    if ctype.startswith("application/json"):
        try:
            body = _json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        except Exception:
            body = None
        if 200 <= status < 300:
            return JSONResponse(content=body if body is not None else {}, status_code=status)
        raise HTTPException(status_code=status if status >= 400 else 502, detail=_safe_detail(body))

    return Response(content=raw, status_code=status, media_type=ctype)


@router.get("")
async def list_frames(request: Request):
    await _require_family_member(request)
    return await _call("GET", "/frames")


@router.post("")
async def pair_frame(request: Request):
    await _require_parent_or_admin(request)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="A name and the code shown on the frame are needed.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="A name and the code shown on the frame are needed.")
    return await _call("POST", "/frames", json=payload)


@router.patch("/{frame_id}")
async def rename_frame(frame_id: str, request: Request):
    await _require_parent_or_admin(request)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="A new name is required.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="A new name is required.")
    return await _call("PATCH", f"/frames/{frame_id}", json=payload)


@router.delete("/{frame_id}")
async def delete_frame(frame_id: str, request: Request):
    await _require_parent_or_admin(request)
    return await _call("DELETE", f"/frames/{frame_id}")


@router.get("/{frame_id}/queue")
async def frame_queue(frame_id: str, request: Request):
    await _require_family_member(request)
    return await _call("GET", f"/frames/{frame_id}/queue")


@router.post("/{frame_id}/pictures")
async def send_picture_upload(frame_id: str, request: Request, caption: str = ""):
    await _require_family_member(request)
    # Enforce the 30 MB cap while receiving, not after buffering the whole body.
    limit = 30 * 1024 * 1024
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=400, detail="This picture is too large. The limit is 30 MB.")
        chunks.append(chunk)
    body = b"".join(chunks)
    if not body:
        raise HTTPException(status_code=400, detail="No picture was received.")
    params = {"caption": caption} if caption else None
    return await _call_stream("POST", f"/frames/{frame_id}/pictures", data=body, params=params)


async def _fetch_memory_photo(request: Request, *, source: str, file_id: int) -> tuple[bytes, str]:
    """Fetch a Memories photo the same way memories_routes does: caller's own account."""
    from services.gateway.main import _identity_cred_dict, _resolve_identity_from_request, shared_http_client

    who = _identity_cred_dict(await _resolve_identity_from_request(request))
    if not who.get("user") or is_household(who["user"]):
        raise HTTPException(status_code=401, detail="Please sign in")

    # Only the Memories sources are allowed. Beloved/private chat have no path here.
    if source not in {"family", "mine"}:
        raise HTTPException(status_code=400, detail="This picture cannot be sent to a frame.")

    body = {"user_context": who, "source": source, "file_id": file_id, "size": 2048, "original": True}
    async with shared_http_client() as client:
        answer = await client.post(
            f"{EXECUTION_SVC}/execute/photos/file",
            json=body,
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=_FETCH_TIMEOUT,
        )
        if answer.status == 404:
            raise HTTPException(status_code=404, detail="No such photo")
        kind = (answer.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if kind.startswith("image/svg"):
            await answer.release()
            raise HTTPException(status_code=404, detail="No such photo")
        if answer.status != 200 or not kind.startswith("image/"):
            await answer.release()
            raise HTTPException(status_code=502, detail="The photo could not be read right now.")

        # Enforce the 30 MB cap while receiving, not after buffering the whole body.
        limit = 30 * 1024 * 1024
        chunks: list[bytes] = []
        total = 0
        async for chunk in answer.content.iter_chunked(1024 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > limit:
                raise HTTPException(status_code=400, detail="This picture is too large. The limit is 30 MB.")
            chunks.append(chunk)
        content = b"".join(chunks)

    if not content:
        raise HTTPException(status_code=502, detail="The photo could not be read right now.")
    return content, kind


@router.post("/{frame_id}/memories")
async def send_memory_to_frame(frame_id: str, request: Request):
    """Send a Memories photo to a frame (caller must be able to see the photo)."""
    await _require_family_member(request)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="A picture to send is required.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="A picture to send is required.")

    source = str(payload.get("source") or "").strip().lower()
    file_id = payload.get("file_id")
    caption = str(payload.get("caption") or "")
    if not isinstance(file_id, int) or isinstance(file_id, bool) or file_id <= 0:
        raise HTTPException(status_code=400, detail="A picture to send is required.")

    content, _kind = await _fetch_memory_photo(request, source=source, file_id=file_id)
    params = {"caption": caption.strip()[:300]} if caption and caption.strip() else None
    return await _call_stream("POST", f"/frames/{frame_id}/pictures", data=content, params=params)
