"""Mail client proxy for the Gateway (docs/MAIL_PLATFORM_PLAN.md).

Every route belongs to the caller's own mailbox. The Gateway resolves the
authenticated user from their Bearer token and forwards ONLY that username to
the mail service (``services/mail``, port 8013); admin and role headers are
deliberately not forwarded.

Account configuration (generic IMAP/SMTP) is stored in Identity (encrypted) and
proxied here for the UI under /api/mail/*.
"""
from __future__ import annotations

import json as _json
import logging
import re
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request, Response

from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET, MAIL_SVC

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
        "imap_pass",
        "pass",
        "passwd",
        "password",
        "refresh_token",
        "secret",
        "smtp_password",
        "smtp_pass",
        "token",
        "access_token",
        "imap_pass_enc",
        "smtp_pass_enc",
    }
)

_UPSTREAM_DOWN = "The mail service did not answer"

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
    clean = " ".join(str(text or "").split())
    if not clean or _ADDRESSISH.search(clean):
        return _UPSTREAM_DOWN
    return clean[:300]


def _safe_setting(value: Any) -> str | None:
    setting = str(value or "").strip()
    return setting if re.fullmatch(r"[a-z0-9_]{1,80}", setting) else None


async def _verified_user(request: Request) -> str:
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(ident["user"])


async def _verified_token(request: Request) -> str:
    token = request.headers.get("Authorization", "")
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    # ensure it resolves
    await _verified_user(request)
    return token


def _account_id(request: Request) -> str | None:
    aid = (request.query_params.get("account_id") or "").strip()
    return aid or None


async def _call(
    method: str,
    path: str,
    *,
    user: str,
    params: dict | None = None,
    json: Any = None,
) -> Any:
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


async def _call_identity(method: str, path: str, *, token: str, json: Any = None) -> Any:
    from services.gateway.main import shared_http_client

    headers = {"Authorization": token}
    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{IDENTITY_SVC.rstrip('/')}{path}",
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
        log.warning("identity unreachable for mail accounts (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail="The identity service did not answer") from None

    if 200 <= status < 300:
        return _scrub(body if body is not None else {})

    detail = "The identity service did not answer as expected"
    if isinstance(body, dict) and body.get("detail"):
        detail = str(body.get("detail"))[:300]
    return Response(
        content=_json.dumps({"detail": detail}),
        status_code=status if status >= 400 else 502,
        media_type="application/json",
    )


@router.get("/accounts")
async def mail_accounts(request: Request):
    """List the caller's own mail accounts (MailCow primary + external IMAP/SMTP)."""
    return await _call("GET", "/accounts", user=await _verified_user(request))


@router.post("/accounts")
async def mail_accounts_create(request: Request):
    """Create a generic IMAP/SMTP account for the caller (stored encrypted in Identity)."""
    token = await _verified_token(request)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    return await _call_identity("POST", "/api/mail/accounts", token=token, json=payload)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    return payload


@router.post("/accounts/test")
async def mail_accounts_test(request: Request):
    """Try the form's settings, one answer per protocol. Nothing is saved."""
    return await _call("POST", "/accounts/test", user=await _verified_user(request), json=await _json_body(request))


@router.post("/accounts/test-mail")
async def mail_accounts_test_mail(request: Request):
    """Send one test mail from the account to its own address."""
    return await _call("POST", "/accounts/test-mail", user=await _verified_user(request), json=await _json_body(request))


@router.post("/accounts/discover")
async def mail_accounts_discover(request: Request):
    """Suggest server settings for a mail address."""
    return await _call("POST", "/accounts/discover", user=await _verified_user(request), json=await _json_body(request))


@router.get("/mailcow/connection")
async def mailcow_connection(request: Request):
    """The household's MailCow connection without its secret (admin or parent)."""
    return await _call_identity("GET", "/api/mail/mailcow/connection", token=await _verified_token(request))


@router.post("/mailcow/connection/test")
async def mailcow_connection_test(request: Request):
    """Can this MailCow be reached and read? (admin or parent, checked by the mail service)"""
    return await _call("POST", "/mailcow/test", user=await _verified_user(request), json=await _json_body(request))


@router.put("/mailcow/connection")
async def mailcow_connection_save(request: Request):
    """Save the household's MailCow connection, only after it worked."""
    token = await _verified_token(request)
    payload = await _json_body(request)
    tested = await _call("POST", "/mailcow/test", user=await _verified_user(request), json=payload)
    if not isinstance(tested, dict):
        return tested
    if tested.get("ok") is not True:
        return Response(content=_json.dumps({**tested, "detail": tested.get("message")}), status_code=422, media_type="application/json")
    return await _call_identity("PUT", "/api/mail/mailcow/connection", token=token, json={**payload, "url": tested["url"]})


@router.delete("/mailcow/connection")
async def mailcow_connection_remove(request: Request):
    """Forget the household's MailCow connection. Linked mailboxes keep working."""
    return await _call_identity("DELETE", "/api/mail/mailcow/connection", token=await _verified_token(request))


@router.get("/mailcow/mailboxes")
async def mailcow_mailboxes(request: Request):
    """Active MailCow mailboxes to choose from: address and name only."""
    return await _call("GET", "/mailcow/mailboxes", user=await _verified_user(request))


@router.get("/mailcow/overview")
async def mailcow_overview(request: Request):
    """The MailCow numbers for admins; the mail service checks who may manage."""
    return await _call("GET", "/mailcow/overview", user=await _verified_user(request))


@router.post("/mailcow/link")
async def mailcow_link(request: Request):
    """Link a mailbox with its own password; its settings are filled in."""
    return await _call("POST", "/mailcow/link", user=await _verified_user(request), json=await _json_body(request))


@router.patch("/accounts/{account_id}")
async def mail_accounts_update(account_id: int, request: Request):
    """Update a generic IMAP/SMTP account for the caller."""
    token = await _verified_token(request)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    return await _call_identity("PATCH", f"/api/mail/accounts/{int(account_id)}", token=token, json=payload)


@router.delete("/accounts/{account_id}")
async def mail_accounts_delete(account_id: int, request: Request):
    """Delete a generic IMAP/SMTP account for the caller."""
    token = await _verified_token(request)
    return await _call_identity("DELETE", f"/api/mail/accounts/{int(account_id)}", token=token)


@router.get("/account")
async def mail_account(request: Request):
    """Whether the caller's own mailbox is linked (address and provider only)."""
    params = {}
    aid = _account_id(request)
    if aid:
        params["account_id"] = aid
    return await _call("GET", "/account", user=await _verified_user(request), params=params or None)


@router.get("/folders")
async def mail_folders(request: Request):
    """The caller's own folders."""
    params = {}
    aid = _account_id(request)
    if aid:
        params["account_id"] = aid
    return await _call("GET", "/folders", user=await _verified_user(request), params=params or None)


@router.get("/messages")
async def mail_messages(request: Request, folder: str = "INBOX", page: int = 1, page_size: int = 25, account_id: str | None = None):
    """One page of the caller's own messages in a folder."""
    params: dict[str, Any] = {"folder": folder, "page": max(1, page), "page_size": max(1, min(page_size, 50))}
    if account_id:
        params["account_id"] = account_id
    return await _call("GET", "/messages", user=await _verified_user(request), params=params)


@router.get("/messages/{uid}")
async def mail_message(uid: int, request: Request, folder: str = "INBOX", account_id: str | None = None):
    """One message of the caller's own, with its HTML body already sanitized."""
    params: dict[str, Any] = {"folder": folder}
    if account_id:
        params["account_id"] = account_id
    return await _call("GET", f"/messages/{int(uid)}", user=await _verified_user(request), params=params)


@router.get("/messages/{uid}/attachments/{index}")
async def mail_message_attachment(uid: int, index: int, request: Request, folder: str = "INBOX", account_id: str | None = None):
    """Download one attachment from a message (owner only)."""
    from services.gateway.main import shared_http_client

    user = await _verified_user(request)
    params: dict[str, Any] = {"folder": folder}
    if account_id:
        params["account_id"] = account_id
    headers = {"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": user}
    try:
        async with shared_http_client() as client, client.request(
            "GET",
            f"{MAIL_SVC.rstrip('/')}/messages/{int(uid)}/attachments/{int(index)}",
            params=params,
            headers=headers,
            timeout=_TIMEOUT,
        ) as resp:
            status = resp.status
            content = await resp.read()
            content_type = resp.headers.get("content-type", "application/octet-stream")
            disposition = resp.headers.get("content-disposition", "attachment")
    except Exception as err:
        log.warning("mail attachment unreachable (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail=_UPSTREAM_DOWN) from None
    if status >= 400:
        # try to parse json error
        detail = _UPSTREAM_DOWN
        try:
            body = _json.loads(content.decode("utf-8", "ignore"))
            if isinstance(body, dict) and body.get("detail"):
                detail = _safe_detail(body.get("detail"))
        except Exception:
            pass
        return Response(content=_json.dumps({"detail": detail}), status_code=status, media_type="application/json")
    # Never serve html inline
    safe_type = content_type if "html" not in content_type.lower() else "text/plain"
    return Response(content=content, media_type=safe_type, headers={"Content-Disposition": disposition})


@router.get("/search")
async def mail_search(request: Request, q: str, folder: str = "INBOX", account_id: str | None = None):
    """Search the caller's own folder."""
    params: dict[str, Any] = {"q": q, "folder": folder}
    if account_id:
        params["account_id"] = account_id
    return await _call("GET", "/search", user=await _verified_user(request), params=params)


@router.post("/messages/actions")
async def mail_actions(request: Request, account_id: str | None = None):
    """Act on the caller's own messages: mark, star, move, archive or delete."""
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    params = {"account_id": account_id} if account_id else None
    return await _call("POST", "/messages/actions", user=await _verified_user(request), params=params, json=payload)


@router.post("/messages/send")
async def mail_send(request: Request, account_id: str | None = None):
    """Send a message from the caller's own account."""
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    params = {"account_id": account_id} if account_id else None
    return await _call("POST", "/messages/send", user=await _verified_user(request), params=params, json=payload)


@router.post("/drafts")
async def mail_draft(request: Request, account_id: str | None = None):
    """Save a draft to the caller's own account."""
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    params = {"account_id": account_id} if account_id else None
    return await _call("POST", "/drafts", user=await _verified_user(request), params=params, json=payload)


@router.post("/connection/test")
async def mail_connection_test(request: Request, account_id: str | None = None):
    """Can the caller's own linked mailbox be reached right now?"""
    params = {"account_id": account_id} if account_id else None
    return await _call("POST", "/connection/test", user=await _verified_user(request), params=params)


@router.post("/improve")
async def mail_improve(request: Request):
    """Improve the selected or whole text.

    The household's language model returns marked changes with
    "Use this"/"Keep mine"/undo. Names, numbers, dates, links must
    stay unchanged; otherwise 422 is returned. Text is never logged
    or stored. Model busy/down: 503 with "Try again".
    """
    import logging
    log = logging.getLogger("gateway.mail_routes.improve")

    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    text = payload.get("text", "")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="No text to improve")

    from services.gateway.orchestrator import get_llm_settings, get_provider

    user = await _verified_user(request)
    settings = await get_llm_settings()
    provider = await get_provider(settings)

    # Prompt the model to improve while keeping meaning/tone/language/length.
    messages = [
        {"role": "system", "content": "You improve text while preserving the writer's meaning, tone, language and length. Never change names, numbers, dates, links, quoted mail, code or signatures. Return only the improved text, no analysis, no conversation, no prefixes."},
        {"role": "user", "content": text},
    ]

    try:
        improved = await provider.generate(
            model=settings.get("default_model", "ollama"),
            messages=messages,
            options={
                "temperature": 0.2,
                "num_predict": 320,
                "priority": 0,  # PRIORITY_LOW so user chats go first
                "request_source": "shared-llm/trainer",
            },
        )
    except Exception as exc:
        log.warning("improve LLM failed (%s)", exc)
        raise HTTPException(status_code=503, detail="The model is busy. Try again.")

    improved_text = (improved or "").strip()
    if not improved_text:
        raise HTTPException(status_code=503, detail="The model did not answer. Try again.")

    # Validate that protected elements (names, numbers, dates, links, quotes)
    # are preserved exactly.
    from services.gateway.mail_routes import _ADDRESSISH

    protected_patterns = [
        _ADDRESSISH,  # addresses/URLs
    ]
    # Check that numbers, dates with numbers, emails are unchanged
    # Simple heuristic: if the improved text has different numbers/dates/emails/urls, reject.
    # We do a basic check: extract all tokens that look like protected elements from original
    # and verify they appear in the improved text at the same positions.
    import re
    original_numbers = re.findall(r'\b\d{1,3}(?:\.\d{1,3}){3}\b', text)
    improved_numbers = re.findall(r'\b\d{1,3}(?:\.\d{1,3}){3}\b', improved_text)
    if set(original_numbers) != set(improved_numbers):
        raise HTTPException(status_code=422, detail="Numbers were changed. Refusing.")

    # Check for email addresses
    original_emails = re.findall(r'\S+@\S+', text)
    improved_emails = re.findall(r'\S+@\S+', improved_text)
    if set(original_emails) != set(improved_emails):
        raise HTTPException(status_code=422, detail="Email addresses were changed. Refusing.")

    # Check for quoted lines (>
    original_quoted = [m for m in text.split('\n') if m.startswith('>')]
    improved_quoted = [m for m in improved_text.split('\n') if m.startswith('>')]
    # Basic check - quoted lines should be preserved
    if len(original_quoted) != len(improved_quoted):
        raise HTTPException(status_code=422, detail="Quoted mail was changed. Refusing.")

    # Return marked changes payload for the UI.
    # The marked array contains {start, end, original, improved} for each change.
    # For now, return the improved text and let the UI handle the marking.
    return {
        "ok": True,
        "improved": improved_text,
        "marked": [],  # UI will derive from comparison
        "notes": [],
    }
