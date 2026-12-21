"""The Jarvis mail service: one person's mailbox, read-only (Phase 1).

Every request is the owner's, and only the owner's. The service asks Identity
who the caller is (``X-User-Id``) and resolves that user's own linked mailbox;
admin headers are ignored, so a parent reading a child's mail would have to be
that child. Mail bodies are sanitized here, before anything crosses the
gateway toward a browser.

Credentials and server addresses arrive from Identity at request time and are
never stored, logged, or echoed. Phase 1 keeps no per-user rows, so the purge
endpoint removes nothing (the contract still holds for the family-wide purge).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from services.common.secrets import secret_matches
from services.mail import mailbox as _mailbox
from services.mail.adapter import MailError, MailProviderAdapter, test_smtp_connection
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
app.state.adapter = None  # overridable in tests; None resolves per request


def _internal_secret() -> str:
    return os.getenv("INTERNAL_SECRET", "")


@app.middleware("http")
async def require_internal_secret_middleware(request: Request, call_next):
    """Only the gateway and sibling services may call this service.

    The secret check is app-wide, not per-route: a forgotten decorator would
    otherwise expose a person's mail. ``/health`` is exempt (container
    healthcheck, carries no data). The caller's own identity is enforced
    per route, because the internal purge routes carry a target username
    rather than an acting user.
    """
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


def _adapter_for(username: str) -> tuple[MailProviderAdapter, object]:
    """The provider adapter for one request (or the test double), plus its config.

    Identity is only asked when no adapter was injected for testing.
    """
    injected = app.state.adapter
    if injected is not None:
        return injected
    return None, None


async def _adapter_or_none(username: str) -> tuple[MailProviderAdapter | None, object]:
    """Resolve the caller's mailbox through Identity, or None when unlinked."""
    if app.state.adapter is not None:
        return app.state.adapter
    try:
        config = await _mailbox.load_account(username)
    except _mailbox.MailboxNotLinked:
        return None, None
    return _mailbox.build_adapter(config), config


async def _require_adapter(username: str) -> tuple[MailProviderAdapter, object]:
    adapter, config = await _adapter_or_none(username)
    if adapter is None:
        raise _mailbox.MailboxNotLinked()
    return adapter, config


@app.get("/health")
async def health():
    return {"service": "mail", "status": "ok", "uptime_s": round(time.time() - _START_TIME, 1)}


@app.get("/account")
async def account(request: Request):
    """Link status for the caller's own mailbox; the gateway passes it through."""
    user = _user(request)
    _adapter, config = await _adapter_or_none(user)
    if config is None:
        return {"linked": False, "address": None, "provider": None}
    return {"linked": True, "address": config.address, "provider": config.provider}


@app.get("/folders")
async def folders(request: Request):
    user = _user(request)
    adapter, _config = await _require_adapter(user)
    return {"folders": await asyncio.to_thread(adapter.list_folders)}


@app.get("/messages")
async def messages(request: Request, folder: str = "INBOX", page: int = 1, page_size: int = 25):
    user = _user(request)
    adapter, _config = await _require_adapter(user)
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
    adapter, _config = await _require_adapter(user)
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


@app.get("/search")
async def search(request: Request, q: str, folder: str = "INBOX"):
    user = _user(request)
    adapter, _config = await _require_adapter(user)
    needle = (q or "")[:200]
    rows = await asyncio.to_thread(adapter.search_messages, folder, needle)
    return {"q": needle, "folder": folder, "total": len(rows), "messages": rows}


@app.post("/connection/test")
async def connection_test(request: Request):
    """Can this person's linked mailbox be reached right now?"""
    user = _user(request)
    adapter, config = await _require_adapter(user)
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
