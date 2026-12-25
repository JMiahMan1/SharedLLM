"""Family chat proxy routes (gateway -> chat service).

These routes expose the new internal family chat service behind the gateway.
They resolve the authenticated user and forward identity context to the chat
service, which enforces room/membership/role rules.
"""
from __future__ import annotations

import json as _json
import logging
from typing import Any
from urllib.parse import quote, unquote

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from services.common.chat_files import FILE_HEADERS, TOO_LARGE, declared_size, max_bytes, max_mb
from services.gateway.config import CHAT_SVC, IDENTITY_SVC, INTERNAL_SECRET, LLM_URL

log = logging.getLogger("gateway.chat_routes")

router = APIRouter(prefix="/api/chat", tags=["chat"])

_TIMEOUT = aiohttp.ClientTimeout(total=35)
# A file takes as long as it takes; only silence ends it.
_FILE_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=120)


async def _identity(request: Request) -> dict[str, str]:
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    raw_role = str(ident.get("family_role") or "").strip().lower()
    if not raw_role:
        raw_role = "admin" if ident.get("is_admin") else "other"
    user = str(ident["user"]).strip().lower()
    if user.startswith("guest:"):  # Guests come in through guest_routes only, with a session of their own.
        raise HTTPException(status_code=403, detail="Not for guests")
    return {"user": user, "family_role": raw_role}


async def _household_role_map() -> dict[str, str]:
    """Fetch authoritative username -> family_role mapping from Identity."""
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client, client.get(
            f"{IDENTITY_SVC}/api/internal/household-users",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status != 200:
                raise HTTPException(status_code=502, detail="Could not resolve household member roles")
            data = await resp.json(content_type=None)
    except HTTPException:
        raise
    except Exception as e:
        log.warning("identity household-users lookup failed: %s", e)
        raise HTTPException(status_code=502, detail="Could not resolve household member roles") from e

    users = data.get("users") if isinstance(data, dict) else []
    roles: dict[str, str] = {}
    for entry in users if isinstance(users, list) else []:
        if not isinstance(entry, dict):
            continue
        uname = str(entry.get("username") or "").strip().lower()
        if not uname:
            continue
        role = str(entry.get("family_role") or "").strip().lower()
        if not role:
            role = "admin" if entry.get("is_admin") else "other"
        roles[uname] = role
    return roles


def _q(segment: str) -> str:
    return quote(str(segment), safe="")


def _headers(ident: dict[str, str]) -> dict[str, str]:
    return {
        "X-Internal-Secret": INTERNAL_SECRET,
        "X-User-Id": ident["user"],
        "X-Family-Role": ident["family_role"],
    }


async def _call(
    method: str,
    path: str,
    *,
    ident: dict[str, str],
    params: dict | None = None,
    json: Any = None,
    data: Any = None,
    headers: dict[str, str] | None = None,
    timeout: aiohttp.ClientTimeout = _TIMEOUT,
) -> Any:
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{CHAT_SVC}{path}",
            headers={**(headers or {}), **_headers(ident)},
            params=params,
            json=json,
            data=data,
            timeout=timeout,
        ) as resp:
            text = await resp.text()
            if resp.status >= 400:
                detail = text
                try:
                    payload = _json.loads(text)
                    if isinstance(payload, dict) and payload.get("detail"):
                        detail = payload["detail"]
                except Exception:
                    pass
                raise HTTPException(status_code=resp.status, detail=detail)
            if not text:
                return {}
            try:
                return _json.loads(text)
            except Exception:
                return {"raw": text}
    except HTTPException:
        raise
    except Exception as e:
        log.warning("chat service call failed: %s %s: %s", method, path, e)
        raise HTTPException(status_code=502, detail="Chat service unavailable") from e


@router.get("/health")
async def chat_health():
    # No auth needed; gateway health probes should be able to call this.
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client, client.get(f"{CHAT_SVC}/health", timeout=_TIMEOUT) as resp:
            return await resp.json(content_type=None)
    except Exception as e:
        raise HTTPException(status_code=502, detail="Chat service unavailable") from e


@router.get("/rooms")
async def list_rooms(request: Request):
    ident = await _identity(request)
    return await _call("GET", "/rooms", ident=ident)


@router.post("/rooms")
async def create_room(request: Request):
    ident = await _identity(request)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    raw_members = body.get("members") or []
    if not isinstance(raw_members, list):
        raise HTTPException(status_code=400, detail="members must be a list")
    # Never trust client-supplied family_role; resolve authoritatively from Identity.
    role_map = await _household_role_map()
    resolved_members = []
    for item in raw_members:
        if isinstance(item, str):
            uname = item.strip().lower()
        elif isinstance(item, dict):
            uname = str(item.get("username") or "").strip().lower()
        else:
            continue
        if not uname:
            continue
        resolved_members.append({"username": uname, "family_role": role_map.get(uname, "guest")})
    safe_body = {**body, "members": resolved_members}
    return await _call("POST", "/rooms", ident=ident, json=safe_body)


@router.get("/rooms/{room_id}")
async def get_room(room_id: str, request: Request):
    ident = await _identity(request)
    return await _call("GET", f"/rooms/{_q(room_id)}", ident=ident)


@router.post("/rooms/{room_id}/members")
async def add_room_member(room_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    uname = str(body.get("username") or "").strip().lower()
    if not uname:
        raise HTTPException(status_code=400, detail="username is required")
    role_map = await _household_role_map()
    safe_body = {"username": uname, "family_role": role_map.get(uname, "guest")}
    return await _call("POST", f"/rooms/{_q(room_id)}/members", ident=ident, json=safe_body)


@router.delete("/rooms/{room_id}/members/{username}")
async def remove_room_member(room_id: str, username: str, request: Request):
    ident = await _identity(request)
    return await _call("DELETE", f"/rooms/{_q(room_id)}/members/{_q(username)}", ident=ident)


@router.post("/rooms/{room_id}/files")
async def send_file(room_id: str, request: Request):
    """Send a file: its bytes are the body, X-File-Name and X-Caption are percent-encoded."""
    ident = await _identity(request)
    too_large = HTTPException(status_code=413, detail=TOO_LARGE.format(mb=max_mb()))
    size = declared_size(request.headers.get("content-length"))
    if size > max_bytes():
        raise too_large
    refused = False

    async def body():
        nonlocal refused
        sent = 0
        async for chunk in request.stream():
            sent += len(chunk)
            if sent > max_bytes():
                refused = True
                raise ConnectionError("file too large")
            yield chunk

    headers = {"Content-Type": request.headers.get("content-type", "application/octet-stream")}
    for name in ("X-File-Name", "X-Caption"):
        # Encoded again, so whatever a client sends stays one plain header line.
        headers[name] = quote(unquote(request.headers.get(name, "")), safe="")[:20000]
    if size:
        headers["Content-Length"] = str(size)
    try:
        return await _call(
            "POST", f"/rooms/{_q(room_id)}/files", ident=ident, data=body(), headers=headers, timeout=_FILE_TIMEOUT
        )
    except HTTPException:
        if refused:
            raise too_large from None
        raise


@router.get("/rooms/{room_id}/files/{file_id}")
async def get_file(room_id: str, file_id: str, request: Request, preview: bool = False):
    from services.gateway.main import shared_http_client

    ident = await _identity(request)
    headers = _headers(ident)
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{CHAT_SVC}/rooms/{_q(room_id)}/files/{_q(file_id)}",
                headers=headers, params={"preview": "true"} if preview else None, timeout=_FILE_TIMEOUT,
            )
    except (aiohttp.ClientError, TimeoutError) as e:
        log.warning("chat file could not be read: %s", e)
        raise HTTPException(status_code=502, detail="Chat service unavailable") from e
    return pass_on(resp)


def pass_on(resp: Any) -> StreamingResponse:
    """A stored file of the chat service, handed on as it comes in, with the headers a browser needs."""
    if resp.status >= 400 and resp.status != 416:
        resp.release()
        raise HTTPException(status_code=resp.status, detail="File not found" if resp.status == 404 else "The file could not be opened")

    async def pieces():
        try:
            async for chunk in resp.content.iter_chunked(256 * 1024):
                yield chunk
        finally:
            resp.close()

    return StreamingResponse(
        pieces(), status_code=resp.status, headers={name: resp.headers[name] for name in FILE_HEADERS if name in resp.headers}
    )


@router.get("/rooms/{room_id}/messages")
async def list_messages(room_id: str, request: Request, limit: int = 50, before: str | None = None):
    ident = await _identity(request)
    params: dict[str, Any] = {"limit": limit}
    if before:
        params["before"] = before
    return await _call("GET", f"/rooms/{_q(room_id)}/messages", ident=ident, params=params)


@router.post("/rooms/{room_id}/messages")
async def send_message(room_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    return await _call("POST", f"/rooms/{_q(room_id)}/messages", ident=ident, json=body)


@router.patch("/rooms/{room_id}/messages/{message_id}")
async def edit_message(room_id: str, message_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    return await _call("PATCH", f"/rooms/{_q(room_id)}/messages/{_q(message_id)}", ident=ident, json=body)


@router.delete("/rooms/{room_id}/messages/{message_id}")
async def delete_message(room_id: str, message_id: str, request: Request):
    ident = await _identity(request)
    return await _call("DELETE", f"/rooms/{_q(room_id)}/messages/{_q(message_id)}", ident=ident)


@router.get("/rooms/{room_id}/search")
async def search_room_messages(room_id: str, request: Request, q: str = "", limit: int = 25):
    ident = await _identity(request)
    return await _call("GET", f"/rooms/{_q(room_id)}/search", ident=ident, params={"q": q, "limit": limit})


@router.get("/search")
async def search_messages(request: Request, q: str = "", limit: int = 25):
    ident = await _identity(request)
    return await _call("GET", "/search", ident=ident, params={"q": q, "limit": limit})


@router.post("/rooms/{room_id}/messages/{message_id}/reactions")
async def add_reaction(room_id: str, message_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    return await _call("POST", f"/rooms/{_q(room_id)}/messages/{_q(message_id)}/reactions", ident=ident, json=body)


@router.delete("/rooms/{room_id}/messages/{message_id}/reactions")
async def remove_reaction(room_id: str, message_id: str, request: Request, emoji: str):
    ident = await _identity(request)
    return await _call(
        "DELETE",
        f"/rooms/{_q(room_id)}/messages/{_q(message_id)}/reactions",
        ident=ident,
        params={"emoji": emoji},
    )


@router.post("/rooms/{room_id}/read")
async def mark_read(room_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    return await _call("POST", f"/rooms/{_q(room_id)}/read", ident=ident, json=body)


@router.post("/rooms/{room_id}/polls")
async def create_poll(room_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    return await _call("POST", f"/rooms/{_q(room_id)}/polls", ident=ident, json=body)


@router.get("/rooms/{room_id}/polls/{poll_id}")
async def get_poll(room_id: str, poll_id: str, request: Request):
    ident = await _identity(request)
    return await _call("GET", f"/rooms/{_q(room_id)}/polls/{_q(poll_id)}", ident=ident)


@router.post("/rooms/{room_id}/polls/{poll_id}/vote")
async def vote_poll(room_id: str, poll_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    return await _call("POST", f"/rooms/{_q(room_id)}/polls/{_q(poll_id)}/vote", ident=ident, json=body)


@router.post("/rooms/{room_id}/messages/{message_id}/translate")
async def translate_message(room_id: str, message_id: str, request: Request):
    ident = await _identity(request)
    body = await request.json()
    target_lang = str((body or {}).get("target_language") or "").strip().lower()
    if not target_lang:
        raise HTTPException(status_code=400, detail="target_language is required")

    target_msg = await _call(
        "GET",
        f"/rooms/{_q(room_id)}/messages/{_q(message_id)}",
        ident=ident,
    )
    if not isinstance(target_msg, dict) or not target_msg.get("id"):
        raise HTTPException(status_code=404, detail="Message not found")
    if target_msg.get("deleted_at") is not None:
        raise HTTPException(status_code=400, detail="Cannot translate a deleted message")

    source_text = str(target_msg.get("body") or "")
    source_lang = str(target_msg.get("language") or "en").strip().lower()

    if source_lang == target_lang or not source_text.strip():
        return {
            "translated_text": source_text,
            "source_language": source_lang,
            "target_language": target_lang,
            "original_text": source_text,
        }

    from services.gateway.main import select_model_for_query, shared_http_client

    selected_model = await select_model_for_query(f"translate to {target_lang}")
    prompt = (
        f"Translate the following text from {source_lang} to {target_lang}. "
        f"Only return the translation, no explanations:\n\n{source_text}"
    )

    try:
        async with shared_http_client() as client, client.post(
            f"{LLM_URL}/api/chat",
            json={
                "model": selected_model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
            },
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status != 200:
                raise HTTPException(status_code=502, detail="Translation service unavailable")
            data = await resp.json(content_type=None)
            translated = (data.get("message") or {}).get("content", "") or data.get("response", "")
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Translation failed: %s", exc)
        raise HTTPException(status_code=502, detail="Translation failed") from exc

    return {
        "translated_text": str(translated).strip(),
        "source_language": source_lang,
        "target_language": target_lang,
        "original_text": source_text,
    }


@router.post("/import/talk")
async def start_talk_import(request: Request):
    """Copy the old Nextcloud Talk chats (admins only). ``dry_run`` only counts; it is the default."""
    from services.gateway import talk_import
    from services.gateway.main import _require_admin

    await _require_admin(request)
    body = await request.json()
    return talk_import.start(dry_run=not (isinstance(body, dict) and body.get("dry_run") is False))


@router.post("/import/talk/files")
async def start_talk_files_import(request: Request):
    """Second step: bring over the files of the old Talk chats (admins only).

    ``dry_run`` only counts; it is the default. Progress is numbers and reasons only. One run
    at a time; started again it goes on where it stopped and never stores a file twice. Missing
    or refused files are counted with the reason and stay as they are. Private chats never come
    through here, and nothing in Talk or in anybody's own folder is changed.
    """
    from services.gateway import talk_import
    from services.gateway.main import _require_admin

    await _require_admin(request)
    body = await request.json()
    return talk_import.start_files(dry_run=not (isinstance(body, dict) and body.get("dry_run") is False))


@router.get("/import/talk")
async def talk_import_status(request: Request):
    """How far the copying is: numbers and reasons, never names or text."""
    from services.gateway import talk_import
    from services.gateway.main import _require_admin

    await _require_admin(request)
    return talk_import.status()
