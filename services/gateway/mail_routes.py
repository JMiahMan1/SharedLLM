"""Mail client proxy for the Gateway (docs/MAIL_PLATFORM_PLAN.md).

Every route belongs to the caller's own mailbox. The Gateway resolves the
authenticated user from their Bearer token and forwards ONLY that username to
the mail service (``services/mail``, port 8013); admin and role headers are
deliberately not forwarded.

Account configuration (generic IMAP/SMTP) is stored in Identity (encrypted) and
proxied here for the UI under /api/mail/*.
"""
from __future__ import annotations

import difflib
import json as _json
import logging
import re
from collections import Counter
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request, Response

from services.gateway import local_ai
from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET, MAIL_SVC
from services.gateway.llm_providers import get_provider, strip_thinking_blocks
from services.gateway.messaging import PRIORITY_LOW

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
    """Improve the selected or whole text the person wrote.

    Asks the household's local language model (never a cloud model) to improve
    the text while keeping meaning, tone, language and length. Returns the
    improved text plus marked changes so the UI can show it beside the original
    with "Use this"/"Keep mine"/undo. Nothing changes or is sent by itself.
    Names, numbers, dates and links that are missing or changed make the server
    refuse with 422. Text is never logged or stored. Model busy or down: 503
    with a plain "Try again" sentence.
    """
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    text = payload.get("text", "")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="No text to improve")

    # Refuse text that is too long for the model with a plain sentence.
    if len(text) > 3000:
        raise HTTPException(
            status_code=422,
            detail="The text is too long to improve right now. Try a shorter passage.",
        )

    user = await _verified_user(request)
    from services.gateway.main import get_assistant_model, get_llm_settings

    settings = await get_llm_settings()

    # Writing help stays on the local model: text is never sent to a cloud model.
    if not local_ai.uses_local_llm(settings):
        raise HTTPException(
            status_code=503,
            detail="Choose a local model in Admin > LLM Settings before improving text.",
        )

    provider = await get_provider(settings)
    model = await get_assistant_model()

    # Prompt the model to improve while keeping meaning/tone/language/length.
    messages = [
        {
            "role": "system",
            "content": (
                "You improve text while preserving the writer's meaning, tone, "
                "language and length. Never change names, numbers, dates, links, "
                "quoted mail, code or signatures. Return only the improved text, "
                "no analysis, no conversation, no prefixes."
            ),
        },
        {"role": "user", "content": text},
    ]

    try:
        # Scale the token budget to the text's length so the improvement is not
        # silently cut off by the model's output limit.
        num_predict = min(4000, max(512, len(text) * 2))
        improved = await provider.generate(
            model=model,
            messages=messages,
            options={
                "temperature": 0.35,
                "num_predict": num_predict,
                "priority": PRIORITY_LOW,
                "queue_timeout": 60.0,
                "request_source": "shared-llm/mail",
            },
        )
    except Exception as exc:
        # Never log the text being improved: log only the exception type name.
        log.warning("improve LLM call failed: %s", type(exc).__name__)
        detail = str(exc).strip()
        transient = (
            isinstance(exc, TimeoutError)
            or re.search(r"\bHTTP\s+(?:429|502|503|504)\b", detail) is not None
            or any(
                token in detail.lower()
                for token in (
                    "benchmark_busy",
                    "queue_timeout",
                    "no slots available",
                    "no llama-server slots",
                    "temporarily unavailable",
                    "waiting for model",
                    "model is currently loading",
                )
            )
        )
        from services.gateway.llm_providers import SlotBusyError

        if isinstance(exc, SlotBusyError) or transient:
            raise HTTPException(
                status_code=503,
                detail="The model is busy or unavailable right now. Try again.",
            ) from exc
        raise HTTPException(
            status_code=503,
            detail="The model is busy or unavailable right now. Try again.",
        ) from exc

    improved_text = strip_thinking_blocks(improved or "").strip()
    if not improved_text:
        raise HTTPException(
            status_code=503,
            detail="The model did not answer. Try again.",
        )

    # When the answer stopped because of the output limit, refuse with 503.
    done_reason = getattr(provider, "last_done_reason", None) or getattr(
        provider, "last_finish_reason", None
    )
    if done_reason == "length":
        raise HTTPException(
            status_code=503,
            detail="The improvement was cut off by the model limit. Try again.",
        )

    # --- Protected elements must survive unchanged ---------------------------
    changed = _changed_fact(text, improved_text)
    if changed:
        raise HTTPException(
            status_code=422,
            detail=f'The suggestion changed "{changed}", so it was thrown away. Try again.',
        )

    # Marked changes so the UI can show the answer beside the original.
    marked = _marked_changes(text, improved_text)

    return {
        "ok": True,
        "improved": improved_text,
        "marked": marked,
        "notes": [],
    }


#: Short greeting/closing words: a capitalized word right after one of these
#: followed by a comma is being addressed, not a mid-sentence name.
_GREETING_WORDS = frozenset({
    "hi", "hello", "hey", "dear", "good", "thanks", "thank", "regards",
    "best", "cheers", "sincerely", "yours", "morning", "evening", "afternoon",
})


def _char_before(text: str, pos: int) -> str:
    """The nearest non-space character before ``pos``, or ``''``."""
    i = pos - 1
    while i >= 0 and text[i] in " \t":
        i -= 1
    return text[i] if i >= 0 else ""


def _changed_fact(original: str, improved: str) -> str:
    """The first link, address, number or name the improved text lost, changed or made up, or ``""``.

    Links, addresses and numbers must be the same ones, equally often. A name must still be there; writing
    one the person wrote in small letters with a capital ("monday", "robin") is what they asked for.
    """
    before, after = _exact_facts(original), _exact_facts(improved)
    for fact in [*(before - after), *(after - before)]:
        return fact
    words_after = set(re.findall(r"\w+", improved))
    for name in _names(original):
        if name not in words_after:
            return name
    words_before = {word.casefold() for word in re.findall(r"\w+", original)}
    return next((name for name in _names(improved) if name.casefold() not in words_before), "")


def _exact_facts(text: str) -> Counter[str]:
    """Links, mail addresses and numbers (dates and times are numbers too)."""
    links = [link.rstrip(".,;:!?)\"'") for link in re.findall(r"https?://\S+|www\.\S+|\S+@\S+", text)]
    return Counter([*links, *re.findall(r"\d+", text)])


def _names(text: str) -> list[str]:
    """Capitalized words in the middle of a sentence, in any alphabet: not at its start, not after a line
    break or a greeting's comma, and not ``I`` or very short words."""
    tokens: list[str] = []
    for match in re.finditer(r"\b\w+\b", text, re.UNICODE):
        word = match.group(0)
        start = match.start()
        if start == 0:
            continue
        if word == "I" or len(word) <= 2:
            continue
        if not (word[0].isupper() and word[1:].islower()):
            continue
        prev = _char_before(text, start)
        if prev in ".!?:\n\r":
            continue
        if prev == ",":
            comma_pos = text.rfind(",", 0, start)
            if comma_pos >= 0:
                before = text[:comma_pos].rstrip()
                last_word = before.split()[-1] if before.split() else ""
                if last_word.lower() in _GREETING_WORDS:
                    continue
        tokens.append(word)
    return tokens


def _marked_changes(original: str, improved: str) -> list[dict[str, str | int]]:
    """Word-level change spans between original and improved text.

    Compares words and spaces so that one changed word is one change. Positions
    refer to the original text so the UI can mark the exact span.
    """

    def tokenize(s: str) -> list[tuple[int, int, str]]:
        return [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", s)]

    before, after = tokenize(original), tokenize(improved)
    matcher = difflib.SequenceMatcher(None, [t[2] for t in before], [t[2] for t in after], autojunk=False)
    marked: list[dict[str, str | int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        new = improved[after[j1][0]:after[j2 - 1][1]] if j2 > j1 else ""
        if i2 > i1:
            start, end = before[i1][0], before[i2 - 1][1]
        elif i1 < len(before):  # words added before an existing one
            start = end = before[i1][0]
            new += improved[after[j2 - 1][1]:after[j2][0]]
        else:  # words added at the end
            start = end = before[-1][1]
            new = improved[after[j1 - 1][1]:after[j1][0]] + new if j1 else new
        marked.append({"start": start, "end": end, "original": original[start:end], "improved": new})
    return marked
