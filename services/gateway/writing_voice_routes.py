"""Per-person writing voice for "Improve my text" (gateway side).

Routes (all for the signed-in person only, never a user id from the request):
  GET    /api/writing/voice        - read the person's writing voice
  PUT    /api/writing/voice        - save it (enabled + description)
  DELETE /api/writing/voice        - delete it
  POST   /api/writing/voice/learn  - draft a description from own sent mail

The description is stored in the identity service. Shared household or default
logins get 403. Text is never logged and never sent to an online model.
"""
from __future__ import annotations

import logging
import re
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request

from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET
from services.gateway import local_ai
from services.gateway.llm_providers import get_provider, strip_thinking_blocks
from services.gateway.messaging import PRIORITY_LOW
from services.gateway.writing_help import MAX_TOTAL

log = logging.getLogger("gateway.writing_voice")

router = APIRouter(prefix="/api/writing", tags=["writing-voice"])

_TIMEOUT = aiohttp.ClientTimeout(total=35)
_LEARN_TIMEOUT = aiohttp.ClientTimeout(total=120)
_MAX_DESC = 800
_MAX_MESSAGES = 30
_MIN_USABLE = 5
# Only this much of the cleaned sent-mail sample is given to the model.
_MAX_SAMPLE_CHARS = 6000


def _refuse_shared_default(ident: dict | None) -> str:
    """The signed-in person, or 401/403 for shared household/default logins."""
    if not ident:
        raise HTTPException(status_code=401, detail="Authentication required")
    username = str(ident.get("user") or "").strip().lower()
    if not username:
        raise HTTPException(status_code=401, detail="Authentication required")
    if username == "household" or bool(ident.get("is_system_default")) or username == "default":
        raise HTTPException(status_code=403, detail="This feature is not available for this account")
    return username


async def _identity_call(method: str, path: str, *, token: str, json: Any = None) -> Any:
    from services.gateway.main import shared_http_client

    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{IDENTITY_SVC.rstrip('/')}{path}",
            json=json,
            headers={"Authorization": token},
            timeout=_TIMEOUT,
        ) as resp:
            status = resp.status
            try:
                body = await resp.json(content_type=None)
            except Exception:
                body = None
    except Exception as err:
        log.warning("identity unreachable for writing voice (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail="The identity service did not answer") from None

    if 200 <= status < 300:
        return body if body is not None else {}
    detail = "The identity service did not answer as expected"
    if isinstance(body, dict) and body.get("detail"):
        detail = str(body.get("detail"))[:300]
    raise HTTPException(status_code=status if status >= 400 else 502, detail=detail)


async def _mail_call(method: str, path: str, *, user: str, params: dict | None = None) -> Any:
    from services.gateway.config import MAIL_SVC
    from services.gateway.main import shared_http_client

    headers = {"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": user}
    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{MAIL_SVC.rstrip('/')}{path}",
            params=params,
            headers=headers,
            timeout=_TIMEOUT,
        ) as resp:
            status = resp.status
            try:
                body = await resp.json(content_type=None)
            except Exception:
                body = None
    except Exception as err:
        log.warning("mail service unreachable for writing voice learn (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail="The mail service did not answer") from None
    if 200 <= status < 300:
        return body if body is not None else {}
    detail = "The mail service did not answer as expected"
    if isinstance(body, dict) and body.get("detail"):
        detail = str(body.get("detail"))[:300]
    raise HTTPException(status_code=status if status >= 400 else 502, detail=detail)


@router.get("/voice")
async def get_writing_voice(request: Request):
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    _refuse_shared_default(ident)
    token = request.headers.get("Authorization", "")
    return await _identity_call("GET", "/api/writing-voice", token=token)


@router.put("/voice")
async def put_writing_voice(request: Request):
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    _refuse_shared_default(ident)
    token = request.headers.get("Authorization", "")
    try:
        payload = await request.json()
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    # Never accept a user id from the request; only the signed-in person.
    body = {
        "enabled": payload.get("enabled"),
        "description": payload.get("description"),
    }
    return await _identity_call("PUT", "/api/writing-voice", token=token, json=body)


@router.delete("/voice")
async def delete_writing_voice(request: Request):
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    _refuse_shared_default(ident)
    token = request.headers.get("Authorization", "")
    return await _identity_call("DELETE", "/api/writing-voice", token=token)


# --- learn from sent mail ----------------------------------------------------

_LINK_RE = re.compile(r"https?://\S+|www\.\S+|\b\S+@\S+\b", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\b\d[\d:./-]*\b")
# Lines that look like quoted mail or forwarding headers.
_QUOTE_LINE_RE = re.compile(
    r"^\s*(>+|on .+ wrote:|from:|to:|cc:|bcc:|subject:|sent:|date:|-----\s*original message|begin forwarded message|[-_]{2,}\s*forwarded)",
    re.IGNORECASE,
)
# Common signature markers.
_SIGNATURE_RE = re.compile(r"^\s*(--\s*|thanks[,]?$|thank you[,]?$|regards[,]?$|best[,]?$|cheers[,]?$|sincerely[,]?$|kind regards[,]?$|best regards[,]?$|yours[,]?$|sent from .+)$", re.IGNORECASE)
def _is_signature_tail_line(line: str) -> bool:
    """A short name/contact-like line that belongs to a signature tail."""
    stripped = line.strip()
    if not stripped:
        return True
    without_contact = _LINK_RE.sub("", stripped)
    without_contact = _NUMBER_RE.sub("", without_contact)
    without_contact = re.sub(r"[^\w\s]", " ", without_contact).strip()
    words = without_contact.split()
    if not words:
        return True
    caps = sum(1 for w in words if re.match(r"^[A-Z][a-z]{1,}$", w) or re.match(r"^[A-Z]{2,}$", w))
    return len(words) <= 6 and caps >= max(1, len(words) - 1)


def _redact_for_learn(text: str) -> str:
    """Remove quoted/forwarded text, signatures, addresses, links, names and numbers.

    Best-effort sanitization before text is given to the local model. It keeps
    sentence shape (greetings, closings, sentence starts) so style can still be described.
    """
    if not text:
        return ""
    out: list[str] = []
    in_signature = False
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            if not in_signature:
                out.append("")
            continue
        if _QUOTE_LINE_RE.match(line):
            continue
        lower = line.lower()
        if lower.startswith("forwarded message") or "original message" in lower:
            in_signature = True
            continue
        if _SIGNATURE_RE.match(line):
            # Drop the closing marker but do not swallow the whole message body.
            in_signature = True
            continue
        if in_signature:
            # Drop signature/contact tail lines, but resume on normal prose.
            if _is_signature_tail_line(line):
                continue
            in_signature = False

        cleaned = _LINK_RE.sub("", line)
        cleaned = _NUMBER_RE.sub("", cleaned)
        # Redact names on signature/contact-like lines only; keep normal sentence
        # starts and greetings so writing style remains visible.
        if _is_signature_tail_line(line):
            cleaned = re.sub(r"\b[A-Z][a-z]{2,}\b", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
        cleaned = re.sub(r"([,;:])\s*,+", r"\1", cleaned)
        if not cleaned or not re.search(r"[A-Za-zÀ-ÿ]", cleaned):
            continue
        # Skip very short leftovers that carry no style signal.
        if len(cleaned) < 12:
            continue
        out.append(cleaned)
    # Collapse multiple blank lines.
    result = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return result


def _sent_folder_name(folders: list[dict[str, Any]]) -> str | None:
    """Pick the Sent folder from the mail service's folder list."""
    best = None
    for item in folders:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        special = str(item.get("special_use") or "").strip().lower()
        flags = [str(f).lower() for f in (item.get("flags") or []) if isinstance(f, (str, bytes))]
        if special == "sent" or "sent" in flags:
            return name
        lowered = name.lower()
        if lowered in ("sent", "sent mail", "sent items", "sent messages"):
            return name
        if best is None and "sent" in lowered:
            best = name
    return best


async def _gather_sent_samples(user: str) -> list[str]:
    folders_resp = await _mail_call("GET", "/folders", user=user)
    folders = folders_resp.get("folders") if isinstance(folders_resp, dict) else None
    if not isinstance(folders, list):
        folders = []
    sent = _sent_folder_name(folders)
    if not sent:
        # Try the common default name as a fallback.
        sent = "Sent"

    messages_resp = await _mail_call(
        "GET",
        "/messages",
        user=user,
        params={"folder": sent, "page": 1, "page_size": _MAX_MESSAGES},
    )
    rows = messages_resp.get("messages") if isinstance(messages_resp, dict) else None
    if not isinstance(rows, list):
        rows = []
    # Keep the newest messages (mail service returns newest-first; sort defensively).
    rows = [r for r in rows if isinstance(r, dict)]
    rows.sort(key=lambda r: int(r.get("uid") or 0), reverse=True)
    rows = rows[:_MAX_MESSAGES]

    samples: list[str] = []
    total = 0
    for row in rows:
        uid = row.get("uid")
        if uid is None:
            continue
        try:
            uid_int = int(uid)
        except (TypeError, ValueError):
            continue
        detail = await _mail_call(
            "GET",
            f"/messages/{uid_int}",
            user=user,
            params={"folder": sent},
        )
        if not isinstance(detail, dict):
            continue
        text = str(detail.get("text_body") or "").strip()
        if not text:
            # Fall back to html-derived text is not available here; text_body is
            # what the mail service already extracted.
            continue
        cleaned = _redact_for_learn(text)
        if not cleaned:
            continue
        samples.append(cleaned)
        total += len(cleaned)
        if len(samples) >= _MAX_MESSAGES or total >= _MAX_SAMPLE_CHARS:
            break
    return samples


@router.post("/voice/learn")
async def learn_writing_voice(request: Request):
    """Draft a writing-voice description from the person's own sent mail.

    The draft is only returned; it is saved when the person chooses Save.
    """
    from services.gateway import main as gateway
    from services.gateway.main import get_assistant_model, get_llm_settings

    ident = await gateway._acting_identity(request)
    username = _refuse_shared_default(ident)

    settings = await get_llm_settings()
    # Writing help stays on the local model: text never leaves to a cloud model.
    if not local_ai.uses_local_llm(settings):
        raise HTTPException(
            status_code=503,
            detail="Choose a local model in Admin > LLM Settings before learning your writing voice.",
        )

    samples = await _gather_sent_samples(username)
    if len(samples) < _MIN_USABLE:
        raise HTTPException(
            status_code=422,
            detail="There are not enough sent messages to learn from yet. Write a few more messages first.",
        )

    # Bound the sample size given to the model.
    sample_text = ""
    for s in samples:
        if sample_text:
            sample_text += "\n\n---\n\n"
        sample_text += s
        if len(sample_text) >= _MAX_SAMPLE_CHARS:
            sample_text = sample_text[:_MAX_SAMPLE_CHARS]
            break

    provider = await get_provider(settings)
    model = await get_assistant_model()

    messages = [
        {
            "role": "system",
            "content": (
                "You describe how a person writes, based on examples of their own sent messages. "
                "Describe only writing style: greeting, closing, sentence length, humour, formality, "
                "and favourite turns of phrase. Do not include any facts, names, numbers, addresses, "
                "links, or personal details. Do not judge the writing. Do not give advice. "
                "Write a short plain-text description in second person (e.g. 'You usually...'). "
                "Return only the description, no headings, no bullets, no analysis."
            ),
        },
        {
            "role": "user",
            "content": (
                "These are examples of my sent messages (personal details removed). "
                "Describe my writing style in at most 120 words:\n\n" + sample_text
            ),
        },
    ]

    try:
        draft = await provider.generate(
            model=model,
            messages=messages,
            options={
                "temperature": 0.2,
                "num_predict": 400,
                "priority": PRIORITY_LOW,
                "queue_timeout": 60.0,
                "request_source": "shared-llm/writing-voice-learn",
            },
        )
    except Exception as exc:
        log.warning("writing voice learn LLM call failed: %s", type(exc).__name__)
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
            raise HTTPException(status_code=503, detail="The model is busy or unavailable right now. Try again.") from exc
        raise HTTPException(status_code=503, detail="The model is not available right now. Try again.") from exc

    draft_text = strip_thinking_blocks(draft or "").strip()
    if not draft_text:
        raise HTTPException(status_code=503, detail="The model did not answer. Try again.")

    # Hard cap: keep it within the stored description limit.
    if len(draft_text) > _MAX_DESC:
        draft_text = draft_text[:_MAX_DESC].rstrip()

    return {"ok": True, "draft": draft_text, "samples_used": len(samples)}
