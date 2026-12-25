"""Guests of the family chat at the gateway.

``/api/chat/guests`` is for parents, signed in as always. ``/api/guest`` is for the guests: they
have a cookie that only these routes read and only the chat service understands. To every other
route of the gateway a guest is a stranger without a login, so nothing has to be locked for them.
"""

from __future__ import annotations

import json as jsonlib
import logging
import time
from typing import Any
from urllib.parse import quote

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from services.gateway import chat_routes

log = logging.getLogger("gateway.guest_routes")

#: Read here and nowhere else.
COOKIE = "jarvis_guest"
COOKIE_PATH = "/api/guest"
COOKIE_DAYS = 30
_MAX_BODY = 32 * 1024
_NAMES_FOR_S = 300.0

parents = APIRouter(prefix="/api/chat/guests", tags=["chat"])
guest_side = APIRouter(prefix=COOKIE_PATH, tags=["guest"])


async def _body(request: Request) -> dict[str, Any]:
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > _MAX_BODY:
            raise HTTPException(status_code=413, detail="That is too long")
    try:
        body = jsonlib.loads(raw or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    return body


def _q(value: str) -> str:
    return quote(value, safe="")


# --- Parents -----------------------------------------------------------------


@parents.get("")
async def list_guests(request: Request):
    return await chat_routes._call("GET", "/guests", ident=await chat_routes._identity(request))


@parents.post("")
async def invite(request: Request):
    ident = await chat_routes._identity(request)
    return await chat_routes._call("POST", "/guests", ident=ident, json=await _body(request))


@parents.post("/{username}/link")
async def new_link(username: str, request: Request):
    return await chat_routes._call("POST", f"/guests/{_q(username)}/link", ident=await chat_routes._identity(request))


@parents.patch("/{username}")
async def pause(username: str, request: Request):
    ident = await chat_routes._identity(request)
    return await chat_routes._call("PATCH", f"/guests/{_q(username)}", ident=ident, json=await _body(request))


@parents.put("/{username}/children/{child}")
async def allow_child(username: str, child: str, request: Request):
    """Private messages between one guest and one child. Who is a child is what Identity says."""
    ident = await chat_routes._identity(request)
    body = await _body(request)
    roles = await chat_routes._household_role_map()
    return await chat_routes._call(
        "PUT", f"/guests/{_q(username)}/children/{_q(child)}", ident=ident,
        json={"allowed": body.get("allowed") is True, "family_role": roles.get(child.strip().lower(), "other")},
    )


@parents.delete("/{username}")
async def remove(username: str, request: Request, delete_messages: bool = False):
    return await chat_routes._call(
        "DELETE", f"/guests/{_q(username)}", ident=await chat_routes._identity(request),
        params={"delete_messages": "true" if delete_messages else "false"},
    )


# --- Guests ------------------------------------------------------------------

_names: dict[str, str] = {}
_names_at = 0.0


async def _household_names() -> dict[str, str]:
    """What the people are called. A guest never sees a name somebody logs in with."""
    global _names, _names_at
    from services.gateway.main import shared_http_client

    if _names and time.monotonic() - _names_at < _NAMES_FOR_S:
        return _names
    try:
        async with shared_http_client() as client, client.get(
            f"{chat_routes.IDENTITY_SVC}/api/internal/household-users",
            headers={"X-Internal-Secret": chat_routes.INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            users = (await resp.json(content_type=None)).get("users") if resp.status == 200 else []
        found = {
            str(u["username"]).lower(): str(u["display_name"])
            for u in users or [] if u.get("display_name") and u["display_name"] != u["username"]
        }
        _names, _names_at = found, time.monotonic()
    except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError) as err:
        log.warning("the names for a guest could not be read: %s", err)
    return _names


def _named(message: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """With names put in place of logins. ``household`` marks those the chat service has no name for."""
    out = dict(message)
    if out.pop("household", False):
        out["sender"] = names.get(str(message["sender"]), "Family")
    return out


async def _guest(method: str, path: str, request: Request, json: Any = None, params: dict[str, Any] | None = None) -> Any:
    """Ask the chat service as this guest. Nothing else the browser sent is passed on."""
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client, client.request(
            method, f"{chat_routes.CHAT_SVC}/guest{path}", json=json, params=params, timeout=chat_routes._TIMEOUT,
            headers={"X-Internal-Secret": chat_routes.INTERNAL_SECRET, "X-Guest-Token": request.cookies.get(COOKIE, "")},
        ) as resp:
            data = await resp.json(content_type=None)
            if resp.status < 400:
                return data
            detail = data.get("detail") if isinstance(data, dict) else None
            raise HTTPException(status_code=resp.status, detail=detail if isinstance(detail, str) else "That did not work")
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        log.warning("the chat service did not answer for a guest: %s", err)
        raise HTTPException(status_code=502, detail="The chat does not answer right now") from err


def _private(data: Any) -> JSONResponse:
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


def _secure(request: Request) -> bool:
    return (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip() == "https"


@guest_side.post("/accept")
async def accept(request: Request):
    """Open an invitation link. The session goes into a cookie no script can read."""
    body = await _body(request)
    data = await _guest("POST", "/accept", request, json={"token": str(body.get("token") or "")})
    answer = _private({"name": data["name"]})
    answer.set_cookie(
        COOKIE, data["token"], max_age=COOKIE_DAYS * 86400, path=COOKIE_PATH, httponly=True, samesite="strict", secure=_secure(request),
    )
    return answer


@guest_side.post("/sign-out")
async def sign_out(request: Request):
    await _guest("POST", "/sign-out", request)
    answer = _private({"status": "ok"})
    answer.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, samesite="strict", secure=_secure(request))
    return answer


def _keep(answer: JSONResponse, request: Request) -> JSONResponse:
    """The browser forgets the cookie 30 days after the last visit, not after the first."""
    answer.set_cookie(
        COOKIE, request.cookies[COOKIE], max_age=COOKIE_DAYS * 86400, path=COOKIE_PATH, httponly=True, samesite="strict", secure=_secure(request),
    )
    return answer


@guest_side.get("/rooms")
async def rooms(request: Request):
    data = await _guest("GET", "/rooms", request)
    names = await _household_names()
    for room in data["rooms"]:
        room["people"] = [person["name"] or names.get(person["login"], "Family") for person in room["people"]]
    return _keep(_private(data), request)


@guest_side.get("/rooms/{room_id}/messages")
async def messages(room_id: str, request: Request, before: str = "", limit: int = 50):
    params: dict[str, Any] = {"limit": str(limit), **({"before": before} if before else {})}
    data = await _guest("GET", f"/rooms/{_q(room_id)}/messages", request, params=params)
    names = await _household_names()
    return _private({"messages": [_named(message, names) for message in data["messages"]]})


@guest_side.post("/rooms/{room_id}/messages")
async def say(room_id: str, request: Request):
    body = await _body(request)
    data = await _guest("POST", f"/rooms/{_q(room_id)}/messages", request, json={k: body[k] for k in ("body", "reply_to_id") if k in body})
    return _private(_named(data, {}))


@guest_side.put("/rooms/{room_id}/messages/{message_id}/reaction")
async def react(room_id: str, message_id: str, request: Request):
    body = await _body(request)
    path = f"/rooms/{_q(room_id)}/messages/{_q(message_id)}/reaction"
    return _private(_named(await _guest("PUT", path, request, json={"emoji": body.get("emoji")}), await _household_names()))


@guest_side.post("/rooms/{room_id}/read")
async def read(room_id: str, request: Request):
    body = await _body(request)
    return _private(await _guest("POST", f"/rooms/{_q(room_id)}/read", request, json={"message_id": body.get("message_id")}))


@guest_side.get("/rooms/{room_id}/files/{file_id}")
async def look_at_file(room_id: str, file_id: str, request: Request, preview: bool = False):
    """A picture, video or recording to look at. The address works with this guest's cookie only."""
    from services.gateway.main import shared_http_client

    headers = {"X-Internal-Secret": chat_routes.INTERNAL_SECRET, "X-Guest-Token": request.cookies.get(COOKIE, "")}
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{chat_routes.CHAT_SVC}/guest/rooms/{_q(room_id)}/files/{_q(file_id)}", headers=headers,
                params={"preview": "true"} if preview else None, timeout=chat_routes._FILE_TIMEOUT,
            )
    except (aiohttp.ClientError, TimeoutError) as err:
        log.warning("a file for a guest could not be read: %s", err)
        raise HTTPException(status_code=502, detail="The chat does not answer right now") from err
    return chat_routes.pass_on(resp)
