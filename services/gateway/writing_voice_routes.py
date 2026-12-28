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

import io
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException, Request

from services.gateway import local_ai
from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET, WORKSPACE_RUNTIME_SVC
from services.gateway.llm_providers import get_provider, strip_thinking_blocks
from services.gateway.messaging import PRIORITY_LOW
from services.gateway.writing_help import _names

log = logging.getLogger("gateway.writing_voice")

router = APIRouter(prefix="/api/writing", tags=["writing-voice"])

_TIMEOUT = aiohttp.ClientTimeout(total=35)
_MAX_DESC = 800
_MAX_MESSAGES = 30
_MIN_USABLE_WORDS = 150
_MIN_USABLE = 5
# Only this much of the cleaned sent-mail sample is given to the model.
_MAX_SAMPLE_CHARS = 12000
#: So that somebody who writes long mail is learned from many of them, too.
_MAX_ONE_MESSAGE = 600
_SUPPORTED_DOC_EXTS = ('.md', '.markdown', '.txt', '.docx', '.odt', '.html', '.htm')
#: Office files are fetched as raw bytes so the ZIP archive is not decoded as text.
_MAX_OFFICE_BYTES = 10 * 1024 * 1024
#: Cap the decompressed XML read from an office archive (protects against zip bombs).
_MAX_OFFICE_XML_BYTES = 2 * 1024 * 1024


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


async def _workspace_call(method: str, path: str, *, user: str, json: dict | None = None) -> Any:
    """Call the workspace runtime service for one person's files."""
    from services.gateway.main import shared_http_client
    headers = {"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": user}
    try:
        async with shared_http_client() as client, client.request(
            method,
            f"{WORKSPACE_RUNTIME_SVC.rstrip('/')}{path}",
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
        log.warning("workspace runtime unreachable for writing voice learn (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail="The workspace service did not answer") from None
    if 200 <= status < 300:
        return body if body is not None else {}
    detail = "The workspace service did not answer as expected"
    if isinstance(body, dict) and body.get("detail"):
        detail = str(body.get("detail"))[:300]
    raise HTTPException(status_code=status if status >= 400 else 502, detail=detail)


def _safe_document_path(path: str) -> str:
    """Refuse paths that escape the workspace (absolute or traversal)."""
    p = str(path or "").strip().replace("\\", "/")
    if not p or p.startswith("/") or ".." in p.split("/"):
        raise HTTPException(status_code=400, detail="Invalid file path")
    return p


async def _require_workspace_access(user: str, workspace_id: str) -> None:
    """Same access check as gateway file-read routes: workspace must be in caller's list."""
    from urllib.parse import quote

    from services.gateway import workspace_api
    try:
        status, body = await workspace_api.request(
            f"/workspaces?rag_user={quote(user, safe='')}",
            {},
            method="GET",
        )
    except Exception as exc:
        log.warning("workspace listing failed for writing voice: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="The workspace service did not answer") from exc
    if status >= 400 or not isinstance(body, dict):
        raise HTTPException(status_code=502, detail="The workspace service did not answer")
    items = body.get("workspaces") or []
    target = next((w for w in items if isinstance(w, dict) and str(w.get("id")) == str(workspace_id)), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Workspace not found")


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

_LINK = re.compile(r"https?://\S+|www\.\S+|\S+@\S+", re.IGNORECASE)
_NUMBER = re.compile(r"[+(]?\d[\d\s:./()-]*\d|\d")
#: What stands below these lines was written by somebody else (Outlook, Apple Mail, Gmail and others).
_FORWARDED = re.compile(r"^\s*(-{2,}\s*(original|forwarded) message|begin forwarded message|_{5,}\s*$)", re.IGNORECASE)
_HEADER = re.compile(r"^\s*\*?(from|sent|date|to|cc|subject):\*?\s", re.IGNORECASE)
_WROTE = re.compile(r"\bwrote:\s*$", re.IGNORECASE)
_GREETING = re.compile(r"^(hi|hello|hey|dear|good (?:morning|afternoon|evening))((?:\s+(?!there\b|all\b|everyone\b|both\b|again\b)[^\s,!.:]+){1,4})(?=\s*[,!.:]|$)", re.IGNORECASE)
_CLOSING = re.compile(r"^(?:(?:many |with )?thanks(?: again| so much)?|thank you(?: so much)?|(?:kind |best |warm )?regards|(?:all the )?best|cheers|sincerely|yours(?: truly| sincerely)?|love|blessings|in christ|talk soon|see you(?: soon)?|take care)\s*[,.!]*$", re.IGNORECASE)


def _own_words(text: str) -> str:
    """What the person wrote in one mail themselves: no quoted or forwarded mail, no signature.

    Links, addresses, numbers and names become placeholders, so the greeting ("Hi [name],"), the closing
    and the shape of the sentences stay visible without saying whom or what it was about.
    """
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    kept: list[str] = []
    for number, line in enumerate(lines):
        if _FORWARDED.match(line) or line == "--":
            break
        if _HEADER.match(line) and sum(bool(_HEADER.match(one)) for one in lines[number:number + 6]) >= 2:
            break
        if _WROTE.search(line):
            if kept and re.match(r"on\b", kept[-1], re.IGNORECASE) and not re.match(r"on\b", line, re.IGNORECASE):
                kept.pop()  # "On Monday ..., somebody" was broken over two lines.
            if not next((one for one in lines[number + 1:] if one), "").startswith(">"):
                break
            continue
        if line.startswith(">") or line.lower().startswith("sent from my"):
            continue
        kept.append(line)
        if _CLOSING.match(line):
            break  # Below it stand only the name and the signature.
    words = "\n".join(kept)
    words = _NUMBER.sub("[number]", _LINK.sub("[link]", words))
    words = "\n".join(_GREETING.sub(r"\1 [name]", line) for line in words.split("\n"))
    for name in set(_names(words)):
        words = re.sub(rf"\b{re.escape(name)}\b", "[name]", words)
    words = re.sub(r"\n{3,}", "\n\n", words).strip()
    if len(words) > _MAX_ONE_MESSAGE:  # The beginning and the end show the most: greeting and closing.
        words = f"{words[:_MAX_ONE_MESSAGE - 200].rstrip()}\n[...]\n{words[-190:].lstrip()}"
    return words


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
            continue
        cleaned = _own_words(text)
        if len(re.findall(r"\w+", re.sub(r"\[\w+\]", "", cleaned))) < 5:
            continue
        samples.append(cleaned)
        total += len(cleaned)
        if len(samples) >= _MAX_MESSAGES or total >= _MAX_SAMPLE_CHARS:
            break
    return samples


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"


async def _workspace_raw(user: str, workspace_id: str, path: str) -> bytes:
    """Fetch one file's raw bytes (for ZIP-based office documents)."""
    from services.gateway.main import shared_http_client

    headers = {"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": user}
    try:
        async with shared_http_client() as client, client.post(
            f"{WORKSPACE_RUNTIME_SVC.rstrip('/')}/files/raw",
            json={
                "workspace_id": workspace_id,
                "relative_path": path,
                "user_context": {"user": user},
            },
            headers=headers,
            timeout=_TIMEOUT,
        ) as resp:
            status = resp.status
            if not (200 <= status < 300):
                body = None
                try:
                    body = await resp.json(content_type=None)
                except Exception:
                    body = None
                detail = "The workspace service did not answer as expected"
                if isinstance(body, dict) and body.get("detail"):
                    detail = str(body.get("detail"))[:300]
                raise HTTPException(status_code=status if status >= 400 else 502, detail=detail)
            declared = resp.content_length
            if declared is not None and declared > _MAX_OFFICE_BYTES:
                raise HTTPException(status_code=413, detail="That document is too large to learn from")
            buffer = bytearray()
            async for chunk in resp.content.iter_chunked(1 << 16):
                buffer += chunk
                if len(buffer) > _MAX_OFFICE_BYTES:
                    raise HTTPException(status_code=413, detail="That document is too large to learn from")
    except HTTPException:
        raise
    except Exception as err:
        log.warning("workspace runtime unreachable for writing voice learn (%s)", type(err).__name__)
        raise HTTPException(status_code=503, detail="The workspace service did not answer") from None
    return bytes(buffer)


def _office_member(raw: bytes, member: str, prefix: str) -> ET.Element:
    """Read one XML member from an office ZIP archive with size and entity guards."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            info = archive.getinfo(member)
            if info.file_size > _MAX_OFFICE_XML_BYTES:
                raise HTTPException(status_code=422, detail="That document is too large to learn from")
            with archive.open(info) as stream:
                data = stream.read(_MAX_OFFICE_XML_BYTES + 1)
        if len(data) > _MAX_OFFICE_XML_BYTES:
            raise HTTPException(status_code=422, detail="That document is too large to learn from")
        upper = data.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise ValueError("office XML with a document type declaration")
        return ET.fromstring(data)
    except HTTPException:
        raise
    except (zipfile.BadZipFile, KeyError, OSError, ET.ParseError, ValueError):
        raise HTTPException(
            status_code=422,
            detail=f"That {prefix} file could not be read. Open it, save it again and try again.",
        ) from None


def _office_text(raw: bytes, filename: str) -> str:
    """Extract plain paragraph text from a .docx or .odt file's raw ZIP bytes."""
    lower = filename.lower()
    if lower.endswith(".docx"):
        root = _office_member(raw, "word/document.xml", "Word")
        paragraphs = []
        for paragraph in root.iter(f"{{{_W_NS}}}p"):
            text = "".join(node.text or "" for node in paragraph.iter(f"{{{_W_NS}}}t")).strip()
            if text:
                paragraphs.append(text)
        return "\n\n".join(paragraphs)
    if lower.endswith(".odt"):
        root = _office_member(raw, "content.xml", "OpenDocument")
        paragraphs = []
        for node in root.iter():
            if node.tag not in (f"{{{_TEXT_NS}}}p", f"{{{_TEXT_NS}}}h"):
                continue
            text = "".join(node.itertext()).strip()
            if text:
                paragraphs.append(text)
        return "\n\n".join(paragraphs)
    raise HTTPException(status_code=400, detail="Unsupported document type")


async def _gather_document_samples(user: str, workspace_id: str, file_paths: list[str]) -> list[str]:
    """Read the person's chosen documents and clean them for learning."""
    samples: list[str] = []
    total_chars = 0
    for path in file_paths[:_MAX_MESSAGES]:
        if path.lower().endswith((".docx", ".odt")):
            try:
                raw = await _workspace_raw(user, workspace_id, path)
            except HTTPException as err:
                # A per-file problem (missing/unreadable file) is skipped, but a
                # service outage or auth failure means nothing can be read at all,
                # so re-raise it instead of pretending there were no usable words.
                if err.status_code in (401, 403, 503):
                    raise
                continue
            text = _office_text(raw, path)
            cleaned = _own_words(text)
        else:
            try:
                detail = await _workspace_call(
                    "POST",
                    "/files/read",
                    user=user,
                    json={
                        "workspace_id": workspace_id,
                        "relative_path": path,
                        "max_bytes": 200000,
                        "user_context": {"user": user},
                    },
                )
            except HTTPException as err:
                # A per-file problem (missing/unreadable file) is skipped, but a
                # service outage or auth failure means nothing can be read at all,
                # so re-raise it instead of pretending there were no usable words.
                if err.status_code in (401, 403, 503):
                    raise
                continue
            if not isinstance(detail, dict):
                continue
            text = str(detail.get("content") or detail.get("text") or "").strip()
            if not text:
                continue
            cleaned = _own_words(text)
        if not cleaned:
            continue
        # Each paragraph is one sample; count total characters across all of them.
        for para in re.split(r"\n\s*\n", cleaned):
            para = para.strip()
            if not para:
                continue
            words = len(re.findall(r"\w+", re.sub(r"\[\w+\]", "", para)))
            if words < 5:
                continue
            samples.append(para)
            total_chars += len(para)
            if len(samples) >= _MAX_MESSAGES or total_chars >= _MAX_SAMPLE_CHARS:
                break
        if len(samples) >= _MAX_MESSAGES or total_chars >= _MAX_SAMPLE_CHARS:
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
                "These are examples of my sent messages. [name], [number] and [link] stand for what was taken out. "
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


# --- learn from documents ------------------------------------------------------

@router.post("/voice/learn-documents")
async def learn_writing_voice_from_documents(request: Request):
    """Draft a writing-voice description from documents the person chose.

    The draft is only returned; it is saved when the person chooses Save.
    """
    from services.gateway import main as gateway
    from services.gateway.main import get_assistant_model, get_llm_settings

    ident = await gateway._acting_identity(request)
    username = _refuse_shared_default(ident)

    try:
        payload = await request.json()
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    workspace_id = str(payload.get("workspace_id") or "").strip()
    file_paths = payload.get("file_paths")
    if not workspace_id or not isinstance(file_paths, list) or not file_paths:
        raise HTTPException(status_code=400, detail="Provide workspace_id and a non-empty file_paths list")
    # Enforce same workspace access as gateway file-read routes (not just user_context).
    await _require_workspace_access(username, workspace_id)
    safe_paths: list[str] = []
    for raw in file_paths[:_MAX_MESSAGES]:
        if not isinstance(raw, str):
            continue
        sp = _safe_document_path(raw)
        if not sp.lower().endswith(_SUPPORTED_DOC_EXTS):
            raise HTTPException(status_code=400, detail=f"Unsupported document type: {sp}")
        safe_paths.append(sp)
    if not safe_paths:
        raise HTTPException(status_code=400, detail="Provide at least one supported document path")
    file_paths = safe_paths

    settings = await get_llm_settings()
    # Writing help stays on the local model: text never leaves to a cloud model.
    if not local_ai.uses_local_llm(settings):
        raise HTTPException(
            status_code=503,
            detail="Choose a local model in Admin > LLM Settings before learning your writing voice.",
        )

    samples = await _gather_document_samples(username, workspace_id, file_paths)
    total_words = sum(len(re.findall(r"\w+", re.sub(r"\[\w+\]", "", s))) for s in samples)
    if total_words < _MIN_USABLE_WORDS:
        missing = _MIN_USABLE_WORDS - total_words
        raise HTTPException(
            status_code=422,
            detail=f"Not enough usable words in those documents yet ({total_words} of {_MIN_USABLE_WORDS}). Add about {missing} more words of your own writing, or choose more documents.",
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
                "You describe how a person writes, based on examples of their own documents. "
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
                "These are examples of my documents. [name], [number] and [link] stand for what was taken out. "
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
                "request_source": "shared-llm/writing-voice-learn-documents",
            },
        )
    except Exception as exc:
        log.warning("writing voice learn-documents LLM call failed: %s", type(exc).__name__)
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
