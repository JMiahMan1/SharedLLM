"""Daily marriage studies from the couple's own Calibre books and the Bible.

Beloved keeps only sealed records. This module keeps two small, non-secret
files beside them: the books a couple chose (``study_sources.json``) and the
study generated for one day (``daily_study.json``). Both spouses read the same
cached study, and neither file contains anything a spouse wrote.

The book text is never stored here. Each study is built from a live excerpt
from the household Calibre library, a verbatim passage from the household
Bible service, and the household's local model with
``prompts/beloved_calibre_study.md``. When any of those is unavailable the
route says so plainly and the Today tab keeps its ordinary devotion.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import aiohttp
from fastapi import HTTPException

from services.gateway import beloved_catalog, private_chat
from services.gateway.config import BIBLE_SVC, IDENTITY_SVC, INTERNAL_SECRET, STORAGE_SVC

log = logging.getLogger("gateway.beloved_studies")

#: What a couple starts with: no books, no studies, first section.
DEFAULT_STUDY_SOURCES = {"enabled": False, "books": [], "chapter_index": 0, "updated_at": 0}
#: A runaway client cannot select the whole library.
MAX_STUDY_BOOKS = 20
#: Enough of a chapter for a study, never the whole book.
MAX_EXCERPT_CHARS = 14_000
#: How many verses/questions are accepted from the model.
MAX_QUESTIONS = 8
#: The prompt is a repository file, never a string in Python.
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "beloved_calibre_study.md"

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_file_lock = threading.Lock()
_generation_locks: dict[str, asyncio.Lock] = {}


class StudyUnavailable(Exception):
    """A study could not be built now; the reason is safe to show the couple."""


class StudyModelUnavailable(StudyUnavailable):
    """The household model could not write the study.

    The route queues the request as a background job instead of answering
    with the model problem, because the model may come back.
    """


class _SectionMissing(StudyUnavailable):
    """The selected book does not have the requested chapter."""


class _ScriptureNotFound(Exception):
    """The Bible service rejected a reference or returned no verse text."""


# --- Where the two small files live -------------------------------------------


def _folder(token: str) -> Path:
    private_chat.get_store()._chat_path(token)
    return private_chat.get_store().root / "beloved" / token


def _sources_path(token: str) -> Path:
    return _folder(token) / "study_sources.json"


def _daily_path(token: str) -> Path:
    return _folder(token) / "daily_study.json"


def _read_json(path: Path, label: str, token: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("[beloved] %s: %s unreadable; starting empty", token, label)
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True))
    os.replace(tmp, path)


# --- The couple's chosen books ------------------------------------------------


def clean_book(raw: Any) -> dict[str, Any] | None:
    """One selected book, reduced to what the page needs: id, title, authors."""
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()[:300]
    if not title:
        return None
    authors = raw.get("authors")
    if isinstance(authors, list):
        authors = ", ".join(str(a).strip() for a in authors if str(a).strip())
    author = str(authors or "").strip()[:300]
    book_id = raw.get("id")
    if isinstance(book_id, bool):
        return None
    if isinstance(book_id, int):
        pass
    elif isinstance(book_id, str) and book_id.strip().isdigit():
        book_id = int(book_id.strip())
    else:
        return None
    return {"id": book_id, "title": title, "authors": author}


def normalize_sources(raw: Any) -> dict[str, Any]:
    """The saved shape, always complete and safe to show."""
    data = raw if isinstance(raw, dict) else {}
    books: list[dict[str, Any]] = []
    seen: set[int] = set()
    for entry in data.get("books") if isinstance(data.get("books"), list) else []:
        book = clean_book(entry)
        if book and book["id"] not in seen:
            seen.add(book["id"])
            books.append(book)
        if len(books) >= MAX_STUDY_BOOKS:
            break
    index = data.get("chapter_index", data.get("section_index", 0))
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        index = 0
    return {
        "enabled": bool(data.get("enabled", False)),
        "books": books,
        "chapter_index": min(index, 100_000),
        "updated_at": int(data.get("updated_at") or 0),
    }


def load_sources(token: str) -> dict[str, Any]:
    return normalize_sources(_read_json(_sources_path(token), "study_sources", token))


def save_sources(token: str, sources: dict[str, Any]) -> dict[str, Any]:
    clean = normalize_sources({**sources, "updated_at": int(time.time())})
    with _file_lock:
        _write_json(_sources_path(token), clean)
    return clean


def _update_section(token: str, index: int) -> None:
    sources = load_sources(token)
    sources["chapter_index"] = max(0, index)
    sources["updated_at"] = int(time.time())
    with _file_lock:
        _write_json(_sources_path(token), sources)


# --- The cached daily study ---------------------------------------------------


def load_daily(token: str) -> dict[str, Any]:
    data = _read_json(_daily_path(token), "daily_study", token)
    return normalize_study(data) or {}


def load_for_day(token: str, day: str) -> dict[str, Any] | None:
    """The cached study when it is for ``day``, otherwise nothing."""
    study = load_daily(token)
    return study if study and study.get("day") == day else None


def _save_daily(token: str, study: dict[str, Any]) -> None:
    with _file_lock:
        _write_json(_daily_path(token), study)


def normalize_study(raw: Any) -> dict[str, Any] | None:
    """One generated study, or None when the answer is unusable."""
    if not isinstance(raw, dict):
        return None
    day = str(raw.get("day") or "").strip()
    if not _DAY.match(day):
        return None
    title = str(raw.get("title") or "").strip()[:180]
    ref = str(raw.get("scripture_ref") or "").strip()[:160]
    reflection = str(raw.get("reflection") or "").strip()
    prayer = str(raw.get("prayer") or "").strip()[:2500]
    questions = [
        str(q).strip()[:600]
        for q in (raw.get("discussion_questions") if isinstance(raw.get("discussion_questions"), list) else [])
        if str(q).strip()
    ][:MAX_QUESTIONS]
    if not (title and ref and reflection and prayer and questions):
        return None
    return {
        "day": day,
        "title": title,
        "book_id": raw.get("book_id"),
        "book_title": str(raw.get("book_title") or "").strip()[:300],
        "book_author": str(raw.get("book_author") or "").strip()[:300],
        "section_label": str(raw.get("section_label") or "").strip()[:200],
        "scripture_ref": ref,
        "reflection": reflection[:8000],
        "discussion_questions": questions,
        "prayer": prayer,
        "generated_at": int(raw.get("generated_at") or 0),
    }


# --- Live library, Bible, prompt and model -----------------------------------


async def _identity_setting(key: str) -> str:
    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as client,
            client.get(f"{IDENTITY_SVC}/api/settings/{key}",
                       headers={"X-Internal-Secret": INTERNAL_SECRET}) as resp,
        ):
            if resp.status != 200:
                return ""
            body = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return ""
    return str(body.get("value") or "").strip() if isinstance(body, dict) else ""


async def _library_path() -> str:
    return await _identity_setting("calibre_library_path")


async def _storage_json(path: str, body: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as client,
        client.post(f"{STORAGE_SVC}{path}", json=body,
                    headers={"X-Internal-Secret": INTERNAL_SECRET}) as resp,
    ):
        try:
            data = await resp.json(content_type=None)
        except (aiohttp.ContentTypeError, ValueError):
            data = None
        if resp.status >= 400:
            detail = data.get("detail") if isinstance(data, dict) else None
            message = str(detail or "The library could not do that.")[:300]
            if resp.status == 404:
                raise _SectionMissing(message)
            raise StudyUnavailable(message)
    return data if isinstance(data, dict) else {}


def _books_from(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows = data.get("books") if isinstance(data.get("books"), list) else []
    out: list[dict[str, Any]] = []
    for row in rows:
        book = clean_book(row)
        if not book:
            continue
        tags = row.get("tags")
        out.append({**book, "tags": [str(t) for t in tags] if isinstance(tags, list) else []})
    return out


async def search_books(q: str = "", limit: int = 25) -> dict[str, Any]:
    """Search the household Calibre library, or say cleanly that it is unavailable."""
    library_path = await _library_path()
    if not library_path:
        return {"available": False, "books": [],
                "reason": "No Calibre library is configured for this household yet."}
    try:
        data = await _storage_json("/calibre/books", {
            "library_path": library_path, "q": q[:200], "limit": max(1, min(limit, 50)), "offset": 0,
        })
    except StudyUnavailable as exc:
        return {"available": False, "books": [], "reason": str(exc)}
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return {"available": False, "books": [],
                "reason": "The Calibre library could not be reached just now."}
    return {"available": True, "books": _books_from(data)}


async def _calibre_excerpt(library_path: str, book: dict[str, Any], section: int) -> tuple[str, str]:
    """One chapter of a selected book, live: the text and a short label."""
    try:
        data = await _storage_json(f"/calibre/books/{int(book['id'])}/chapters", {
            "library_path": library_path, "chapter": str(section), "part": 1,
            "max_chars": MAX_EXCERPT_CHARS,
        })
    except _SectionMissing:
        raise
    except StudyUnavailable as exc:
        raise StudyUnavailable(f"Could not read a section of {book['title']}: {exc}") from exc
    chapter = data.get("chapter") if isinstance(data.get("chapter"), dict) else {}
    text = str(chapter.get("text") or "").strip()
    if not text:
        raise StudyUnavailable(f"No readable text was found in {book['title']} for this section.")
    label = str(chapter.get("title") or "").strip()
    if not label:
        number = chapter.get("number") or section
        label = f"Chapter {number}" if isinstance(number, int) else f"Section {section}"
    return text[:MAX_EXCERPT_CHARS], label[:200]


def _prompt() -> tuple[str, str]:
    """Load both messages; no prompt text is duplicated in Python."""
    try:
        raw = PROMPT_PATH.read_text()
    except OSError as exc:
        log.warning("[beloved] study prompt missing: %s", exc)
        raise StudyUnavailable("The daily study prompt is missing on this server.") from exc
    system, marker, user = raw.partition("\n<!-- USER -->\n")
    if not marker or not system.strip() or not user.strip():
        raise StudyUnavailable("The daily study prompt is incomplete on this server.")
    return system.strip(), user.strip()


def _messages(
    *,
    book: dict[str, Any],
    section_label: str,
    day: str,
    excerpt: str,
    scripture_ref: str,
    scripture_text: str,
) -> list[dict[str, str]]:
    """Render the file's system and user templates without recursive substitution."""
    values = {
        "book_title": book["title"],
        "book_author": book["authors"] or "Unknown author",
        "section_label": section_label,
        "scripture_ref": scripture_ref,
        "scripture_text": scripture_text,
        "day": day,
        "excerpt": excerpt,
    }

    def render(template: str) -> str:
        return re.sub(
            r"\{\{([a-z_]+)\}\}",
            lambda match: str(values.get(match.group(1), match.group(0))),
            template,
        )

    system, user = _prompt()
    return [
        {"role": "system", "content": render(system)},
        {"role": "user", "content": render(user)},
    ]


def _is_transient_model_error(exc: BaseException) -> bool:
    """Return True when the model is temporarily busy/offline and should be queued."""
    from services.common.backend_health import BackendUnavailable
    from services.gateway.llm_providers import SlotBusyError

    if isinstance(exc, (SlotBusyError, BackendUnavailable, TimeoutError, aiohttp.ClientError)):
        return True
    msg = str(exc)
    if re.search(r"\bHTTP\s+(?:429|502|503|504)\b", msg):
        return True
    lower = msg.lower()
    return any(
        token in lower
        for token in (
            "benchmark_busy",
            "running a benchmark",
            "queue_timeout",
            "no slots available",
            "no llama-server slots",
            "temporarily unavailable",
            "waiting for model",
            "model is currently loading",
        )
    )


def _clean_model_error(exc: BaseException) -> str:
    """Extract a concise, human-readable upstream error message (safe for UI)."""
    raw = str(exc).strip()
    if not raw:
        return type(exc).__name__
    prefix = ""
    body = raw
    match = re.match(r"^(?:Ollama|OpenAI|Anthropic)\s+(HTTP\s+\d+):\s*(.*)$", raw, re.DOTALL)
    if match:
        prefix = f"{match.group(1)}: "
        body = match.group(2).strip()
    if body.startswith("{"):
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict) and err.get("message"):
                    body = str(err["message"])
                elif parsed.get("detail"):
                    body = str(parsed["detail"])
                elif isinstance(err, str) and err:
                    body = err
        except ValueError:
            pass
    cleaned = re.sub(r"\s+", " ", f"{prefix}{body}").strip()
    return cleaned[:240]


async def _study_model() -> tuple[str, str]:
    """Use the local Librarian model (Admin -> LLM Settings -> Librarian / RAG),
    falling back to Assistant only when Librarian is unset."""
    from services.gateway.main import get_assistant_model, get_librarian_model

    try:
        return await get_librarian_model(), "Librarian"
    except RuntimeError:
        pass
    try:
        return await get_assistant_model(), "Assistant"
    except RuntimeError as exc:
        raise StudyUnavailable(
            "No local Librarian model is configured. Set Librarian / RAG in Admin -> LLM Settings."
        ) from exc


async def _llm_json(messages: list[dict[str, str]]) -> dict[str, Any]:
    """One plain completion from the local Librarian model, parsed as JSON."""
    from services.gateway import local_ai
    from services.gateway.llm_providers import get_provider, strip_thinking_blocks
    from services.gateway.main import _parse_llm_json_object, get_llm_settings

    model = ""
    role = "Librarian"
    try:
        settings = await get_llm_settings()
        if not local_ai.uses_local_llm(settings):
            raise StudyUnavailable(
                "Choose a local model in Admin -> LLM Settings before generating a study; "
                "book excerpts are never sent to a cloud model."
            )
        provider = await get_provider(settings)
        model, role = await _study_model()
        text = await provider.generate(
            model,
            messages,
            options={
                "temperature": 0.35,
                "num_predict": 1800,
                "queue_timeout": 120.0,
                "request_source": "shared-llm/beloved",
            },
        )
    except StudyUnavailable:
        raise
    except Exception as exc:
        detail = _clean_model_error(exc)
        label = f"{role} model ({model})" if model else f"{role} model"
        log.warning("[beloved] %s call failed: %s: %s", label, type(exc).__name__, exc)
        if _is_transient_model_error(exc):
            raise StudyModelUnavailable(f"{label} is busy or unavailable ({detail}).") from exc
        raise StudyUnavailable(f"{label} failed: {detail}") from exc

    label = f"{role} model ({model})" if model else f"{role} model"
    content = strip_thinking_blocks(text or "").strip()
    if not content:
        raise StudyUnavailable(f"{label} returned an empty study.")
    try:
        parsed = _parse_llm_json_object(content)
    except (ValueError, TypeError) as exc:
        raise StudyUnavailable(f"{label} returned an unreadable study.") from exc
    if not isinstance(parsed, dict):
        raise StudyUnavailable(f"{label} returned an unreadable study.")
    return parsed


def _bible_ref(ref: str) -> str:
    """Use the Bible service's canonical alias while preserving the display ref."""
    return re.sub(r"^Song of Solomon\b", "Song", ref.strip())


async def _scripture_passage(ref: str) -> str:
    """Fetch the actual verse text, never merely a model's memory of it."""
    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as client,
            client.get(f"{BIBLE_SVC}/passages", params={"ref": _bible_ref(ref)},
                       headers={"X-Internal-Secret": INTERNAL_SECRET}) as resp,
        ):
            if 400 <= resp.status < 500:
                raise _ScriptureNotFound(ref)
            if resp.status != 200:
                raise StudyUnavailable("The household Bible service could not be reached just now.")
            body = await resp.json(content_type=None)
    except _ScriptureNotFound:
        raise
    except StudyUnavailable:
        raise
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        raise StudyUnavailable("The household Bible service could not be reached just now.") from exc
    verses = body.get("verses") if isinstance(body, dict) else None
    if not isinstance(verses, list):
        raise StudyUnavailable("The household Bible service returned an unreadable passage.")
    text = " ".join(
        str(verse.get("text") or "").strip()
        for verse in verses
        if isinstance(verse, dict) and str(verse.get("text") or "").strip()
    )
    if not text:
        raise _ScriptureNotFound(ref)
    return text


# --- Generating and caching one day ------------------------------------------


def _section_book(books: list[dict[str, Any]], index: int) -> tuple[dict[str, Any], int]:
    """The book and chapter a global section index names (books take turns)."""
    book = books[index % len(books)]
    return book, index // len(books) + 1


async def generate(token: str, day: str, *, advance: bool = False, force: bool = False) -> dict[str, Any]:
    """Build today's study from the selected book, the Bible and the model, then cache it."""
    if not _DAY.match(day):
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD.")
    sources = await asyncio.to_thread(load_sources, token)
    if not sources["enabled"]:
        raise HTTPException(status_code=409, detail="Calibre book studies are turned off for this couple.")
    books = sources["books"]
    if not books:
        raise HTTPException(status_code=409, detail="Choose at least one Calibre book first.")

    if not force and not advance:
        cached = await asyncio.to_thread(load_for_day, token, day)
        if cached:
            return cached

    # Both spouses may tap Generate together. The second cache check happens
    # only after the first caller has finished writing today's study.
    async with _generation_locks.setdefault(token, asyncio.Lock()):
        if not force and not advance:
            cached = await asyncio.to_thread(load_for_day, token, day)
            if cached:
                return cached

        index = sources["chapter_index"] + (1 if advance else 0)
        book, section = _section_book(books, index)

        library_path = await _library_path()
        if not library_path:
            raise StudyUnavailable("No Calibre library is configured for this household yet.")

        # A finished book starts again at chapter 1. If that book cannot be
        # read, try every other selected book at the same global position.
        start = index % len(books)
        for book in books[start:] + books[:start]:
            try:
                try:
                    excerpt, section_label = await _calibre_excerpt(library_path, book, section)
                except _SectionMissing:
                    if section == 1:
                        raise
                    excerpt, section_label = await _calibre_excerpt(library_path, book, 1)
            except StudyUnavailable:
                continue
            except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                raise StudyUnavailable("The Calibre library could not be reached just now.") from exc
            break
        else:
            raise StudyUnavailable("No readable section was found in the selected Calibre books.")

        try:
            suggestion = beloved_catalog.devotion_for_day(date.fromisoformat(day))
            suggested_ref = str(suggestion.get("ref") or "").strip()
        except Exception:
            suggested_ref = ""
        if not suggested_ref:
            raise StudyUnavailable("No Scripture reference could be found for today's study.")
        try:
            suggested_text = await _scripture_passage(suggested_ref)
        except _ScriptureNotFound as exc:
            raise StudyUnavailable("Today's Scripture passage is not available in the household Bible.") from exc

        def messages(ref: str, text: str) -> list[dict[str, str]]:
            return _messages(
                book=book,
                section_label=section_label,
                day=day,
                excerpt=excerpt,
                scripture_ref=ref,
                scripture_text=text,
            )

        # The first answer is grounded in the catalog passage. If the model names
        # another real passage, write again with that actual passage in view rather
        # than attaching a new reference to an unrelated reflection.
        answer = await _llm_json(messages(suggested_ref, suggested_text))
        ref = str(answer.get("scripture_ref") or "").strip()[:160]
        if ref and ref.casefold() != suggested_ref.casefold():
            try:
                selected_text = await _scripture_passage(ref)
            except _ScriptureNotFound:
                log.info("[beloved] %s: study ref %r not in the Bible service; using %r",
                         token, ref, suggested_ref)
                ref = suggested_ref
            else:
                answer = await _llm_json(messages(ref, selected_text))
        elif not ref:
            ref = suggested_ref

        study = normalize_study({
            "day": day,
            "title": answer.get("title"),
            "book_id": book["id"],
            "book_title": book["title"],
            "book_author": book["authors"],
            "section_label": section_label,
            "scripture_ref": ref,
            "reflection": answer.get("reflection"),
            "discussion_questions": answer.get("discussion_questions"),
            "prayer": answer.get("prayer"),
            "generated_at": int(time.time()),
        })
        if study is None:
            raise StudyUnavailable("The Librarian model's study was incomplete. Try again.")

        if advance:
            await asyncio.to_thread(_update_section, token, index)
        await asyncio.to_thread(_save_daily, token, study)
        return study


async def today(token: str, day: str) -> dict[str, Any]:
    """Today's cached study and the couple's current settings, never blocking on a model."""
    sources = await asyncio.to_thread(load_sources, token)
    cached = await asyncio.to_thread(load_for_day, token, day) if sources["enabled"] else None
    return {"study": cached, "enabled": sources["enabled"], "books_count": len(sources["books"])}
