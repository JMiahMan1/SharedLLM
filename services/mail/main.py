"""The Jarvis mail service: one person's mailbox, read-only (Phase 1) plus
generic IMAP/SMTP accounts, compose/draft/reply/forward, and attachments (Phase 2).

Every request is the owner's, and only the owner's. The service asks Identity
who the caller is (``X-User-Id``) and resolves that user's own linked mailbox;
admin headers are ignored, so a parent reading a child's mail would have to be
that child. Mail bodies are sanitized here, before anything crosses the
gateway toward a browser.

Credentials and server addresses arrive from Identity at request time and are
never stored, logged, or echoed.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from services.common.secrets import secret_matches
from services.mail import mailbox as _mailbox
from services.mail import setup_routes as _setup_routes
from services.mail.adapter import (
    MailError,
    MailProviderAdapter,
    build_message,
    send_smtp_message,
    test_smtp_connection,
)
from services.mail.sanitize import sanitize_html
from services.shared.info_endpoint import info_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
log = logging.getLogger("mail")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("mail")

from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()

_START_TIME = time.time()
app = FastAPI(title="Jarvis Mail Service")
app.include_router(info_router)
app.include_router(_setup_routes.router)
app.state.adapter = None  # overridable in tests; None resolves per request
app.state.account = None  # the account that belongs to an injected adapter


def _internal_secret() -> str:
    return os.getenv("INTERNAL_SECRET", "")


@app.middleware("http")
async def require_internal_secret_middleware(request: Request, call_next):
    """Only the gateway and sibling services may call this service."""
    if request.url.path.rstrip("/") in ("/health", ""):
        return await call_next(request)
    if not secret_matches(request.headers.get("X-Internal-Secret"), _internal_secret()):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    return await call_next(request)


def _user(request: Request) -> str:
    """The one user whose mailbox this request may touch: the caller."""
    user = (request.headers.get("X-User-Id") or "").strip().lower()
    if not user:
        raise HTTPException(status_code=401, detail="Identify yourself")
    return user


def _account_id(request: Request) -> str | None:
    # query param preferred; header fallback for internal callers
    aid = (request.query_params.get("account_id") or request.headers.get("X-Mail-Account-Id") or "").strip()
    return aid or None


async def _adapter_or_none(username: str, account_id: str | None = None) -> tuple[MailProviderAdapter | None, object]:
    """Resolve the caller's mailbox through Identity, or None when unlinked."""
    if app.state.adapter is not None:
        return app.state.adapter, app.state.account
    try:
        try:
            config = await _mailbox.load_account(username, account_id)
        except TypeError:
            # Backward compat with monkeypatches/tests that accept only (username).
            config = await _mailbox.load_account(username)
    except _mailbox.MailboxNotLinked:
        return None, None
    return _mailbox.build_adapter(config), config


async def _require_adapter(username: str, account_id: str | None = None) -> tuple[MailProviderAdapter, object]:
    adapter, config = await _adapter_or_none(username, account_id)
    if adapter is None:
        raise _mailbox.MailboxNotLinked()
    return adapter, config


def _account_payload(config: Any) -> dict[str, Any]:
    if config is None:
        return {"linked": False, "address": None, "provider": None, "account_id": None}
    return {
        "linked": True,
        "address": getattr(config, "address", None),
        "provider": getattr(config, "provider", None),
        "account_id": getattr(config, "account_id", "primary"),
    }


@app.get("/health")
async def health():
    return {"service": "mail", "status": "ok", "uptime_s": round(time.time() - _START_TIME, 1)}


@app.get("/accounts")
async def accounts(request: Request):
    """List the caller's mail accounts (primary MailCow + external)."""
    user = _user(request)
    rows = await _mailbox.list_accounts(user)
    return {"accounts": rows}


@app.get("/account")
async def account(request: Request):
    """Link status for the caller's own mailbox; the gateway passes it through."""
    user = _user(request)
    _adapter, config = await _adapter_or_none(user, _account_id(request))
    return _account_payload(config)


@app.get("/folders")
async def folders(request: Request):
    user = _user(request)
    adapter, _config = await _require_adapter(user, _account_id(request))
    return {"folders": await asyncio.to_thread(adapter.list_folders)}


@app.get("/messages")
async def messages(request: Request, folder: str = "INBOX", page: int = 1, page_size: int = 25):
    user = _user(request)
    adapter, _config = await _require_adapter(user, _account_id(request))
    page = max(1, page)
    page_size = max(1, min(page_size, 50))
    result = await asyncio.to_thread(adapter.list_messages, folder, page, page_size)
    rows = result.get("messages", []) if isinstance(result, dict) else []
    return {
        "folder": result.get("folder", folder),
        "page": result.get("page", max(1, page)),
        "page_size": result.get("page_size", page_size),
        "total": result.get("total", len(rows)),
        "messages": rows,
    }


@app.get("/messages/{uid}")
async def message(request: Request, uid: int, folder: str = "INBOX"):
    user = _user(request)
    adapter, _config = await _require_adapter(user, _account_id(request))
    detail = await asyncio.to_thread(adapter.get_message, folder, uid)
    return {
        "uid": detail.uid,
        "subject": detail.subject,
        "sender": detail.sender,
        "date": detail.date,
        "seen": detail.seen,
        "flagged": detail.flagged,
        "size": detail.size,
        "text_body": detail.text_body,
        # Sanitized here: the gateway and the browser never see raw mail HTML.
        "html_body": sanitize_html(detail.html_body),
        "attachments": detail.attachments,
    }


@app.get("/messages/{uid}/attachments/{index}")
async def message_attachment(request: Request, uid: int, index: int, folder: str = "INBOX"):
    user = _user(request)
    adapter, _config = await _require_adapter(user, _account_id(request))
    if not hasattr(adapter, "get_attachment"):
        raise HTTPException(status_code=501, detail="Attachments are not supported for this account")
    att = await asyncio.to_thread(adapter.get_attachment, folder, uid, index)
    data = att.get("data") or b""
    if isinstance(data, str):
        data = base64.b64decode(data)
    filename = str(att.get("filename") or "attachment").replace("\r", "").replace("\n", "").replace('"', "").replace("\\", "")
    content_type = str(att.get("content_type") or "application/octet-stream")
    # Serve as attachment download; never inline executable HTML.
    safe_type = content_type if content_type.lower() != "text/html" else "text/plain"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content=data, media_type=safe_type, headers=headers)


@app.get("/search")
async def search(request: Request, q: str, folder: str = "INBOX"):
    user = _user(request)
    adapter, _config = await _require_adapter(user, _account_id(request))
    needle = (q or "")[:200]
    rows = await asyncio.to_thread(adapter.search_messages, folder, needle)
    return {"q": needle, "folder": folder, "total": len(rows), "messages": rows}


def _parse_uids(value: Any) -> list[int]:
    """UIDs from the body: a list of numbers, or one comma-separated string."""
    if isinstance(value, str):
        parts = value.split(",")
    elif isinstance(value, list):
        parts = value
    else:
        return []
    out: list[int] = []
    for part in parts:
        try:
            uid = int(str(part).strip())
        except ValueError:
            continue
        if uid > 0 and uid not in out:
            out.append(uid)
    return out


@app.post("/messages/actions")
async def act_on_messages(request: Request):
    """Act on the caller's own messages: mark, star, move, archive or delete.

    The answer says for each message whether the server did it, so a partial
    failure is visible instead of a page that quietly lies.
    """
    user = _user(request)
    adapter, _config = await _require_adapter(user, _account_id(request))
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    action = str(payload.get("action") or "").strip()
    uids = _parse_uids(payload.get("uids"))
    if not action:
        raise HTTPException(status_code=422, detail="Choose an action for the messages")
    if not uids:
        raise HTTPException(status_code=422, detail="No message was chosen")
    folder = str(payload.get("folder") or "INBOX")
    target = payload.get("target")
    target = str(target).strip() if isinstance(target, str) else None
    try:
        return await asyncio.to_thread(adapter.apply_action, folder, uids, action, target)
    except MailError as err:
        raise HTTPException(status_code=409, detail=str(err)) from None


def _parse_recipients(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace(";", ",").split(",")]
        return [p for p in parts if p]
    if isinstance(value, list):
        out = []
        for v in value:
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
        return out
    return []


async def _build_outbound_message(config: Any, payload: dict[str, Any]) -> tuple[list[str], bytes]:
    from_address = str(payload.get("from_address") or getattr(config, "address", "") or "").strip()
    if not from_address:
        raise HTTPException(status_code=422, detail="from_address is required")
    to = _parse_recipients(payload.get("to"))
    cc = _parse_recipients(payload.get("cc"))
    bcc = _parse_recipients(payload.get("bcc"))
    recipients = to + cc + bcc
    if not recipients:
        raise HTTPException(status_code=422, detail="At least one recipient is required")
    subject = str(payload.get("subject") or "")
    body_text = str(payload.get("body_text") or payload.get("text") or "")
    body_html = str(payload.get("body_html") or payload.get("html") or "")
    in_reply_to = str(payload.get("in_reply_to") or "")
    references = str(payload.get("references") or "")
    # Attachments: [{filename, content_type, data_base64}]
    atts = []
    for a in (payload.get("attachments") or []):
        if not isinstance(a, dict):
            continue
        data_b64 = a.get("data_base64") or a.get("content_base64") or ""
        try:
            data = base64.b64decode(data_b64) if data_b64 else b""
        except Exception:
            data = b""
        atts.append({
            "filename": str(a.get("filename") or "attachment"),
            "content_type": str(a.get("content_type") or "application/octet-stream"),
            "data": data,
        })
    msg_bytes = build_message(
        from_address=from_address,
        to=to,
        cc=cc,
        bcc=bcc,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        attachments=atts,
        in_reply_to=in_reply_to,
        references=references,
    )
    return recipients, msg_bytes


@app.post("/messages/send")
async def send_message(request: Request):
    user = _user(request)
    _adapter, config = await _require_adapter(user, _account_id(request))
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    smtp_config = getattr(config, "smtp", None)
    if smtp_config is None:
        raise HTTPException(status_code=409, detail="No outgoing mail server is configured for this account")
    recipients, msg_bytes = await _build_outbound_message(config, payload)
    from_address = str(payload.get("from_address") or getattr(config, "address", "") or "").strip()
    await asyncio.to_thread(send_smtp_message, smtp_config, from_address, recipients, msg_bytes)
    # Optionally append to Sent
    sent_folder = str(payload.get("sent_folder") or "Sent")
    try:
        if hasattr(_adapter, "append_draft"):
            # Append as seen (not \Draft) to Sent; best-effort.
            try:
                await asyncio.to_thread(_adapter.append_draft, sent_folder, msg_bytes, "\\Seen")
            except TypeError:
                await asyncio.to_thread(_adapter.append_draft, sent_folder, msg_bytes)
    except Exception as err:
        log.warning("mail send succeeded but saving to Sent failed: %s", err)
    return {"ok": True}


@app.post("/drafts")
async def save_draft(request: Request):
    user = _user(request)
    adapter, config = await _require_adapter(user, _account_id(request))
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    # Build a draft message (recipients optional for drafts)
    from_address = str(payload.get("from_address") or getattr(config, "address", "") or "").strip() or "draft@localhost"
    to = _parse_recipients(payload.get("to"))
    cc = _parse_recipients(payload.get("cc"))
    bcc = _parse_recipients(payload.get("bcc"))
    subject = str(payload.get("subject") or "")
    body_text = str(payload.get("body_text") or payload.get("text") or "")
    body_html = str(payload.get("body_html") or payload.get("html") or "")
    msg_bytes = build_message(
        from_address=from_address,
        to=to,
        cc=cc,
        bcc=bcc,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        attachments=[],
        in_reply_to=str(payload.get("in_reply_to") or ""),
        references=str(payload.get("references") or ""),
    )
    folder = str(payload.get("folder") or "Drafts")
    if not hasattr(adapter, "append_draft"):
        raise HTTPException(status_code=501, detail="Drafts are not supported for this account")
    result = await asyncio.to_thread(adapter.append_draft, folder, msg_bytes)
    return {"ok": True, "folder": folder, **(result if isinstance(result, dict) else {})}


@app.post("/connection/test")
async def connection_test(request: Request):
    """Can this person's linked mailbox be reached right now?"""
    user = _user(request)
    adapter, config = await _require_adapter(user, _account_id(request))
    imap_result = await asyncio.to_thread(adapter.test_connection)
    smtp_config = getattr(config, "smtp", None)
    if smtp_config is None:
        smtp_result = {"configured": False, "ok": None, "error": "No outgoing mail server is configured for the household"}
    else:
        smtp_answer = await asyncio.to_thread(test_smtp_connection, smtp_config)
        smtp_result = {"configured": True, "ok": smtp_answer.get("ok"), "error": smtp_answer.get("error")}
    return {"imap": imap_result, "smtp": smtp_result}


@app.post("/internal/users/{username}/purge")
async def purge_user(username: str):
    """The family purge fan-out. Phase 1 stores nothing, so nothing is removed."""
    clean = (username or "").strip().lower()
    return {"service": "mail", "username": clean, "removed": {}}


@app.post("/internal/orphans")
async def orphans(body: dict):
    """Phase 1 keeps no per-user rows, so no username is ever an orphan."""
    usernames = body.get("usernames") if isinstance(body, dict) else None
    del usernames  # accepted for the shared contract; nothing to report
    return {"service": "mail", "orphans": {}, "cleaned": 0}


@app.exception_handler(_mailbox.MailboxNotLinked)
async def _not_linked_handler(_request: Request, _error: _mailbox.MailboxNotLinked):
    return JSONResponse(status_code=409, content={"detail": "No mailbox is linked to this account yet"})


@app.exception_handler(_mailbox.SettingsIncomplete)
async def _settings_handler(_request: Request, error: _mailbox.SettingsIncomplete):
    return JSONResponse(status_code=503, content={"detail": error.problem, "setting": error.setting})


@app.exception_handler(_mailbox.IdentityUnavailable)
async def _identity_handler(_request: Request, _error: _mailbox.IdentityUnavailable):
    return JSONResponse(status_code=502, content={"detail": str(_error)})


@app.exception_handler(MailError)
async def _mail_error_handler(_request: Request, error: MailError):
    return JSONResponse(status_code=502, content={"detail": str(error)})
