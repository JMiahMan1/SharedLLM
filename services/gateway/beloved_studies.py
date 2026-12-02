"""Daily marriage studies from the couple's own Calibre books and the Bible.

Beloved keeps only sealed records. This module keeps two small, non-secret
files beside them: the books a couple chose (``study_sources.json``) and the
study generated for one day (``daily_study.json``). Both spouses read the same
cached study, and neither file contains anything a spouse wrote.

The book text is never stored here. Each study is built from a live excerpt
from the household Calibre library, a live check of the Scripture reference
against the household Bible service, and one call to the household model with
``prompts/beloved_calibre_study.md``. When any of those is unavailable the
route says so plainly and the Today tab keeps its ordinary devotion.
"""
from __future__ import annotations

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
DEFAULT_STUDY_SOURCES = {"enabled": False, "books": [], "section_index": 0}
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


class StudyUnavailable(Exception):
    """A study could not be built now; the reason is safe to show the couple."""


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
    index = data.get("section_index", 0)
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        index = 0
    return {
        "enabled": bool(data.get("enabled", False)),
        "books": books,
        "section_index": min(index, 100_000),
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
    sources["section_index"] = max(0, index)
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
            raise StudyUnavailable(str(detail or "The library could not do that.")[:300])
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


def _prompt() -> str:
    try:
        return PROMPT_PATH.read_text()
    except OSError as exc:
        log.warning("[beloved] study prompt missing: %s", exc)
        raise StudyUnavailable("The daily study prompt is missing on this server.") from exc


async def _llm_json(messages: list[dict[str, str]]) -> dict[str, Any]:
    """One plain completion from the household model, parsed as a JSON object."""
    from services.gateway.llm_providers import get_provider, strip_thinking_blocks
    from services.gateway.main import _parse_llm_json_object, get_assistant_model, get_llm_settings

    try:
        settings = await get_llm_settings()
        provider = await get_provider(settings)
        model = await get_assistant_model()
        text = await provider.generate(model, messages,
                                       options={"temperature": 0.35, "num_predict": 1800})
    except Exception as exc:
        log.warning("[beloved] study model call failed: %s: %s", type(exc).__name__, exc)
        raise StudyUnavailable("The household model could not write the study just now.") from exc
    content = strip_thinking_blocks(text or "").strip()
    if not content:
        raise StudyUnavailable("The household model returned an empty study.")
    try:
        parsed = _parse_llm_json_object(content)
    except (ValueError, TypeError) as exc:
        raise StudyUnavailable("The household model's study was not readable.") from exc
    if not isinstance(parsed, dict):
        raise StudyUnavailable("The household model's study was not readable.")
    return parsed


async def _scripture_exists(ref: str) -> bool:
    """Whether the household Bible service can read this reference."""
    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as client,
            client.get(f"{BIBLE_SVC}/passages", params={"ref": ref},
                       headers={"X-Internal-Secret": INTERNAL_SECRET}) as resp,
        ):
            if resp.status != 200:
                return False
            body = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return False
    verses = body.get("verses") if isinstance(body, dict) else None
    return isinstance(verses, list) and bool(verses)


# --- Generating and caching one day ------------------------------------------


def _section_book(books: list[dict[str, Any]], index: int) -> tuple[dict[str, Any], int]:
    """The book and chapter a global section index names (books take turns)."""
    book = books[index % len(books)]
    return book, index // len(books) + 1


async def generate(token: str, day: str, *, advance: bool = False, force: bool = False) -> dict[str, Any]:
    """Build today's study from the selected book, the Bible and the model, then cache it."""
    if not _DAY.match(day):
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD.")
    sources = load_sources(token)
    if not sources["enabled"]:
        raise HTTPException(status_code=409, detail="Calibre book studies are turned off for this couple.")
    books = sources["books"]
    if not books:
        raise HTTPException(status_code=409, detail="Choose at least one Calibre book first.")

    if not force and not advance:
        cached = load_for_day(token, day)
        if cached:
            return cached

    index = sources["section_index"] + (1 if advance else 0)
    book, section = _section_book(books, index)

    library_path = await _library_path()
    if not library_path:
        raise StudyUnavailable("No Calibre library is configured for this household yet.")
    try:
        excerpt, section_label = await _calibre_excerpt(library_path, book, section)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        raise StudyUnavailable("The Calibre library could not be reached just now.") from exc

    try:
        suggestion = beloved_catalog.devotion_for_day(date.fromisoformat(day))
        suggested_ref = str(suggestion.get("ref") or "").strip()
    except Exception:
        suggested_ref = ""

    prompt = _prompt()
    for key, value in {
        "book_title": book["title"],
        "book_author": book["authors"] or "Unknown author",
        "section_label": section_label,
        "suggested_ref": suggested_ref or "Choose a fitting passage.",
        "day": day,
        "excerpt": excerpt,
    }.items():
        prompt = prompt.replace("{{" + key + "}}", value)
    answer = await _llm_json([
        {"role": "system", "content": prompt},
        {"role": "user", "content": "Write today's marriage study now. Return only the JSON object."},
    ])

    ref = str(answer.get("scripture_ref") or "").strip()[:160]
    if not ref or not await _scripture_exists(ref):
        fallback = suggested_ref
        if not fallback:
            raise StudyUnavailable("No valid Scripture reference could be found for today's study.")
        log.info("[beloved] %s: study ref %r not in the Bible service; using %r", token, ref, fallback)
        ref = fallback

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
        raise StudyUnavailable("The household model's study was incomplete. Try again.")

    if advance:
        _update_section(token, index)
    _save_daily(token, study)
    return study


async def today(token: str, day: str) -> dict[str, Any]:
    """Today's cached study and the couple's current settings, never blocking on a model."""
    sources = load_sources(token)
    cached = load_for_day(token, day) if sources["enabled"] else None
    return {"study": cached, "enabled": sources["enabled"], "books_count": len(sources["books"])}
