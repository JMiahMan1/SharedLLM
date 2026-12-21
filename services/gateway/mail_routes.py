"""Mail client proxy for the Gateway (docs/MAIL_PLATFORM_PLAN.md, Phase 1).

Every route belongs to the caller's own mailbox. The Gateway resolves the
authenticated user from their Bearer token and forwards ONLY that username to
the mail service (``services/mail``, port 8013); admin and role headers are
deliberately not forwarded, because strict owner-only privacy means a parent or
admin reading someone else's mail would have to be that person.

Nothing secret reaches a browser: the mail service never returns mail
passwords, tokens or server addresses, and this proxy additionally drops
known secret keys from any body and never puts the upstream URL (or an
exception that might name it) into an error.
"""
from __future__ import annotations

import json as _json
import logging
import re
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request, Response

from services.gateway.config import INTERNAL_SECRET, MAIL_SVC

log = logging.getLogger("gateway.mail_routes")

router = APIRouter(prefix="/api/mail", tags=["mail"])

_TIMEOUT = aiohttp.ClientTimeout(total=35)

#: Response keys that must never reach a browser, whatever the upstream says.
_SECRET_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "credential",
        "credentials",
        "imap_password",
        "pass",
        "passwd",
        "password",
        "refresh_token",
        "secret",
        "smtp_password",
        "token",
        "access_token",
    }
)

#: What a failed upstream call may say instead of its real error. It never
#: names a host, port or container: those are the household's private network.
_UPSTREAM_DOWN = "The mail service did not answer"

#: A URL, an IPv4 address or a host:port inside an upstream detail. Our mail
#: service writes none of these, so one appearing means the text is not safe.
_ADDRESSISH = re.compile(
    r"[a-z][a-z0-9+.-]*://\S+"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}\b"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)+:\d{2,5}\b",
    re.IGNORECASE,
)


def _scrub(value: Any) -> Any:
    """The same JSON with every known secret key removed, at any depth."""
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items() if str(key).lower() not in _SECRET_KEYS}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _safe_detail(text: Any) -> str:
    """An upstream detail a browser may read: short and free of addresses."""
    clean = " ".join(str(text or "").split())
    if not clean or _ADDRESSISH.search(clean):
        return _UPSTREAM_DOWN
    return clean[:300]


def _safe_setting(value: Any) -> str | None:
    """A setting key worth showing ("mail_imap_port"), or None."""
    setting = str(value or "").strip()
    return setting if re.fullmatch(r"[a-z0-9_]{1,80}", setting) else None


async def _verified_user(request: Request) -> str:
    """The authenticated caller's username; 401 for anyone else.

    The identity is resolved server-side from the Bearer token. A client
    header is never believed: no X-User-Id from a browser is forwarded.
    """
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(ident["user"])


async def _call(
    method: str,
    path: str,
    *,
    user: str,
    params: dict | None = None,
    json: Any = None,
) -> Any:
    """One request to the mail service, as exactly this user."""
    from services.gateway.main import shared_http_client

    headers = {"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": user}
    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{MAIL_SVC.rstrip('/')}{path}",
            params=params,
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
        # Only the type: the exception text can carry the host and port.
        log.warning("mail service unreachable (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail=_UPSTREAM_DOWN) from None

    if 200 <= status < 300:
        return _scrub(body if body is not None else {})

    detail = _UPSTREAM_DOWN
    setting = None
    if isinstance(body, dict):
        detail = _safe_detail(body.get("detail"))
        setting = _safe_setting(body.get("setting"))
    payload: dict[str, Any] = {"detail": detail}
    if setting:
        payload["setting"] = setting
    return Response(
        content=_json.dumps(payload),
        status_code=status if status >= 400 else 502,
        media_type="application/json",
    )


@router.get("/account")
async def mail_account(request: Request):
    """Whether the caller's own mailbox is linked (address and provider only)."""
    return await _call("GET", "/account", user=await _verified_user(request))


@router.get("/folders")
async def mail_folders(request: Request):
    """The caller's own folders."""
    return await _call("GET", "/folders", user=await _verified_user(request))


@router.get("/messages")
async def mail_messages(request: Request, folder: str = "INBOX", page: int = 1, page_size: int = 25):
    """One page of the caller's own messages in a folder."""
    return await _call(
        "GET",
        "/messages",
        user=await _verified_user(request),
        params={"folder": folder, "page": max(1, page), "page_size": max(1, min(page_size, 50))},
    )


@router.get("/messages/{uid}")
async def mail_message(uid: int, request: Request, folder: str = "INBOX"):
    """One message of the caller's own, with its HTML body already sanitized."""
    return await _call(
        "GET",
        f"/messages/{int(uid)}",
        user=await _verified_user(request),
        params={"folder": folder},
    )


@router.get("/search")
async def mail_search(request: Request, q: str, folder: str = "INBOX"):
    """Search the caller's own folder."""
    return await _call(
        "GET",
        "/search",
        user=await _verified_user(request),
        params={"q": q, "folder": folder},
    )


@router.post("/connection/test")
async def mail_connection_test(request: Request):
    """Can the caller's own linked mailbox be reached right now?"""
    return await _call("POST", "/connection/test", user=await _verified_user(request))
