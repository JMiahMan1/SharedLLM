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
import secrets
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
#: How many other selected books may contribute related theme passages.
MAX_COMPANION_BOOKS = 3
#: How many other selected books to scan per generation (keeps large lists fast).
MAX_COMPANION_SCAN_BOOKS = 6
#: Concise matching passage budget per companion book.
MAX_COMPANION_EXCERPT_CHARS = 1_200
#: How many related Bible passages may accompany the primary Scripture.
MAX_RELATED_SCRIPTURES = 3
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
    related_books: list[dict[str, Any]] = []
    for item in (raw.get("related_books") if isinstance(raw.get("related_books"), list) else []):
        if not isinstance(item, dict):
            continue
        rb_title = str(item.get("book_title") or "").strip()[:300]
        if not rb_title:
            continue
        related_books.append({
            "book_id": item.get("book_id"),
            "book_title": rb_title,
            "book_author": str(item.get("book_author") or "").strip()[:300],
            "section_label": str(item.get("section_label") or "").strip()[:200],
        })
        if len(related_books) >= MAX_COMPANION_BOOKS:
            break
    related_scriptures: list[dict[str, str]] = []
    seen_refs: set[str] = {ref.casefold()}
    for item in (raw.get("related_scriptures") if isinstance(raw.get("related_scriptures"), list) else []):
        if not isinstance(item, dict):
            continue
        rs_ref = str(item.get("ref") or "").strip()[:160]
        rs_text = str(item.get("text") or "").strip()[:1500]
        if not (rs_ref and rs_text) or rs_ref.casefold() in seen_refs:
            continue
        seen_refs.add(rs_ref.casefold())
        related_scriptures.append({"ref": rs_ref, "text": rs_text})
        if len(related_scriptures) >= MAX_RELATED_SCRIPTURES:
            break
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
        "related_books": related_books,
        "related_scriptures": related_scriptures,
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


_THEME_STOPWORDS = frozenset({
    "about", "after", "again", "against", "almost", "already", "also", "always",
    "another", "around", "because", "become", "before", "being", "between", "book",
    "books", "both", "came", "cannot", "chapter", "come", "could", "does", "doing",
    "done", "down", "during", "each", "either", "enough", "even", "ever", "every",
    "feel", "find", "first", "from", "gave", "give", "goes", "going", "good", "great",
    "have", "having", "here", "herself", "himself", "into", "just", "keep", "know",
    "last", "less", "life", "like", "little", "long", "look", "made", "make", "many",
    "maybe", "might", "more", "most", "much", "must", "myself", "need", "never",
    "next", "nothing", "often", "only", "other", "others", "ours", "ourselves",
    "over", "page", "part", "people", "person", "place", "point", "rather", "read",
    "really", "right", "said", "same", "saying", "says", "section", "seem", "seen",
    "should", "show", "since", "some", "someone", "something", "sometimes", "still",
    "story", "such", "sure", "take", "tell", "than", "that", "their", "them", "then",
    "there", "these", "they", "thing", "things", "think", "this", "those", "though",
    "three", "through", "time", "times", "today", "together", "told", "toward",
    "towards", "true", "turn", "under", "until", "upon", "used", "very", "want",
    "ways", "well", "went", "were", "what", "when", "where", "whether", "which",
    "while", "will", "with", "within", "without", "word", "words", "work", "world",
    "would", "year", "years", "your", "yourself", "yourselves",
})
_GENERIC_SECTION_RE = re.compile(r"^(?:chapter|section|part|day)\s+\d+\b", re.IGNORECASE)
_WORD_RE = re.compile(r"[A-Za-z]{4,}")


def _extract_theme_terms(section_label: str, excerpt: str, *, limit: int = 5) -> list[str]:
    """Extract distinctive theme words from the primary chapter title and excerpt."""
    scores: dict[str, int] = {}
    if section_label and not _GENERIC_SECTION_RE.match(section_label.strip()):
        for word in _WORD_RE.findall(section_label.lower()):
            if word not in _THEME_STOPWORDS:
                scores[word] = scores.get(word, 0) + 5
    for word in _WORD_RE.findall((excerpt or "")[:6000].lower()):
        if word not in _THEME_STOPWORDS:
            scores[word] = scores.get(word, 0) + 1
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _score in ranked[:limit]]


def _bible_theme_query(section_label: str, excerpt: str, terms: list[str]) -> str:
    """Build a concise natural-language theme query for Bible meaning search."""
    parts: list[str] = []
    label = (section_label or "").strip()
    if label and not _GENERIC_SECTION_RE.match(label):
        parts.append(label)
    clean_excerpt = re.sub(r"\s+", " ", (excerpt or "").strip())
    if clean_excerpt:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_excerpt) if len(s.strip()) >= 25]
        if sentences:
            parts.append(" ".join(sentences[:2]))
        else:
            parts.append(clean_excerpt[:180])
    query = ". ".join(parts).strip()
    if not query:
        query = " ".join(terms[:5])
    return query[:240]


async def _find_in_book(
    library_path: str,
    book: dict[str, Any],
    terms: list[str],
) -> dict[str, Any] | None:
    """Search one companion book for a passage matching any of today's themes."""
    for term in terms[:3]:
        try:
            data = await _storage_json(
                f"/calibre/books/{int(book['id'])}/find",
                {
                    "library_path": library_path,
                    "text": term,
                    "limit": 1,
                    "max_chars": MAX_EXCERPT_CHARS,
                },
                timeout=12.0,
            )
        except Exception:
            continue
        matches = data.get("matches") if isinstance(data, dict) else None
        if not isinstance(matches, list) or not matches:
            continue
        first = matches[0]
        if not isinstance(first, dict):
            continue
        passage = str(first.get("passage") or "").strip()
        if not passage:
            continue
        label = str(first.get("title") or "").strip()
        if not label:
            number = first.get("number")
            label = f"Chapter {number}" if isinstance(number, int) else "Related passage"
        return {
            "book_id": book["id"],
            "book_title": book["title"],
            "book_author": book.get("authors") or "",
            "section_label": label[:200],
            "passage": passage[:MAX_COMPANION_EXCERPT_CHARS],
            "theme": term,
        }
    return None


async def _companion_book_passages(
    library_path: str,
    primary_book: dict[str, Any],
    books: list[dict[str, Any]],
    terms: list[str],
) -> list[dict[str, Any]]:
    """Find matching theme passages from the couple's other selected Calibre books."""
    other_books = [b for b in books if b.get("id") != primary_book.get("id")][:MAX_COMPANION_SCAN_BOOKS]
    if not other_books or not terms:
        return []
    found = await asyncio.gather(
        *(_find_in_book(library_path, book, terms) for book in other_books),
        return_exceptions=True,
    )
    companions: list[dict[str, Any]] = []
    for item in found:
        if isinstance(item, dict) and item.get("passage"):
            companions.append(item)
        if len(companions) >= MAX_COMPANION_BOOKS:
            break
    return companions


async def _bible_search_once(params: dict[str, Any]) -> list[dict[str, Any]]:
    """Run one read-only GET /search call against the household Bible service."""
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8.0, sock_connect=2.0)) as client,
        client.get(
            f"{BIBLE_SVC}/search",
            params=params,
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        ) as resp,
    ):
        if resp.status != 200:
            return []
        body = await resp.json(content_type=None)
    rows = body.get("results") if isinstance(body, dict) else None
    return rows if isinstance(rows, list) else []


async def _related_bible_passages(
    query: str,
    terms: list[str],
    *,
    exclude_ref: str = "",
) -> list[dict[str, str]]:
    """Search the household Bible for verses matching today's chapter themes.

    Tries semantic meaning search first (match=meaning) and falls back to ranked
    keyword search (match=any) when meaning search is unavailable or empty.
    Never raises: a missing search index simply leaves the study with the primary verse.
    """
    rows: list[dict[str, Any]] = []
    try:
        if len(query.strip()) >= 4:
            rows = await _bible_search_once({"q": query.strip(), "match": "meaning", "limit": 6})
        if not rows and terms:
            kw_query = " ".join(terms[:4]).strip()
            if len(kw_query) >= 2:
                rows = await _bible_search_once({"q": kw_query, "match": "any", "sort": "rank", "limit": 6})
    except Exception as exc:
        log.debug("[beloved] related Bible search skipped: %s", exc)
        return []

    out: list[dict[str, str]] = []
    seen: set[str] = {exclude_ref.strip().casefold()} if exclude_ref.strip() else set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        ref = str(row.get("reference") or "").strip()[:160]
        text = str(row.get("text") or "").strip()[:1500]
        if not (ref and text):
            continue
        key = ref.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append({"ref": ref, "text": text})
        if len(out) >= MAX_RELATED_SCRIPTURES:
            break
    return out


def _format_companion_books(companion_books: list[dict[str, Any]]) -> str:
    if not companion_books:
        return "None for this study."
    lines = ["--- BEGIN COMPANION BOOKS ---"]
    for item in companion_books:
        author = f" by {item['book_author']}" if item.get("book_author") else ""
        section = f" ({item['section_label']})" if item.get("section_label") else ""
        lines.append(f"- {item['book_title']}{author}{section}: {item['passage']}")
    lines.append("--- END COMPANION BOOKS ---")
    return "\n".join(lines)


def _format_related_scriptures(related_scriptures: list[dict[str, str]]) -> str:
    if not related_scriptures:
        return "None for this study."
    lines = ["--- BEGIN RELATED SCRIPTURE ---"]
    for item in related_scriptures:
        lines.append(f"- {item['ref']}: {item['text']}")
    lines.append("--- END RELATED SCRIPTURE ---")
    return "\n".join(lines)


async def _verify_related_scriptures(
    raw_refs: Any,
    fetched: list[dict[str, str]],
    primary_ref: str,
) -> list[dict[str, str]]:
    """Verify any related Scripture references named by the model against real Bible text."""
    by_key = {item["ref"].casefold(): item for item in fetched}
    seen: set[str] = {primary_ref.strip().casefold()}
    verified: list[dict[str, str]] = []
    if isinstance(raw_refs, list):
        for candidate in raw_refs:
            ref = str(candidate or "").strip()[:160]
            if not ref or ref.casefold() in seen:
                continue
            cached = by_key.get(ref.casefold())
            if cached:
                verified.append(cached)
                seen.add(ref.casefold())
            else:
                try:
                    text = await _scripture_passage(ref)
                except (_ScriptureNotFound, StudyUnavailable):
                    continue
                verified.append({"ref": ref, "text": text[:1500]})
                seen.add(ref.casefold())
            if len(verified) >= MAX_RELATED_SCRIPTURES:
                break
    if not verified:
        for item in fetched:
            if item["ref"].casefold() not in seen:
                verified.append(item)
                seen.add(item["ref"].casefold())
            if len(verified) >= MAX_RELATED_SCRIPTURES:
                break
    return verified


def _messages(
    *,
    book: dict[str, Any],
    section_label: str,
    day: str,
    excerpt: str,
    scripture_ref: str,
    scripture_text: str,
    companion_books: list[dict[str, Any]] | None = None,
    related_scriptures: list[dict[str, str]] | None = None,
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
        "companion_books_block": _format_companion_books(companion_books or []),
        "related_scriptures_block": _format_related_scriptures(related_scriptures or []),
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

        theme_terms = _extract_theme_terms(section_label, excerpt)
        bible_query = _bible_theme_query(section_label, excerpt, theme_terms)
        companion_books, related_scriptures = await asyncio.gather(
            _companion_book_passages(library_path, book, books, theme_terms),
            _related_bible_passages(bible_query, theme_terms, exclude_ref=suggested_ref),
        )

        def messages(ref: str, text: str) -> list[dict[str, str]]:
            return _messages(
                book=book,
                section_label=section_label,
                day=day,
                excerpt=excerpt,
                scripture_ref=ref,
                scripture_text=text,
                companion_books=companion_books,
                related_scriptures=related_scriptures,
            )

        # The first answer is grounded in the catalog passage. If the model names
        # another real passage, write again with that actual passage in view rather
        # than attaching a new reference to an unrelated reflection.
        answer = await _llm_json(messages(suggested_ref, suggested_text))
        ref = str(answer.get("scripture_ref") or "").strip()[:160]
        if ref and ref.casefold() != suggested_ref.casefold():
            matched_related = next(
                (item["text"] for item in related_scriptures if item["ref"].casefold() == ref.casefold()),
                None,
            )
            if matched_related is not None:
                answer = await _llm_json(messages(ref, matched_related))
            else:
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

        verified_related_scriptures = await _verify_related_scriptures(
            answer.get("related_scriptures"),
            related_scriptures,
            ref,
        )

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
            "related_books": [
                {
                    "book_id": item["book_id"],
                    "book_title": item["book_title"],
                    "book_author": item["book_author"],
                    "section_label": item["section_label"],
                }
                for item in companion_books
            ],
            "related_scriptures": verified_related_scriptures,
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


# --- Couple Prayer/Devotion Plans -----------------------------------------------
#
# Three small, non-secret files beside the study files:
#   plan.json          - reading cadence, reminder time, book progress
#   prayer_pairs.json  - shared prayer prompts and answers
#   milestones.json    - anniversary and special-day milestones
#
# All are couple-readable, couple-writable metadata (never sealed).


_PLAN_DEFAULTS = {
    "cadence": "daily",
    "custom_days": [0, 1, 2, 3, 4, 5, 6],
    "reminder_hour": 8,
    "reminder_minute": 0,
    "current_book_index": 0,
    "chapter_offset": 0,
    "books": [],
    "start_date": "",
    "updated_at": 0,
}

_PRAYER_PAIRS_DEFAULTS = {"pairs": [], "updated_at": 0}

_MILESTONES_DEFAULTS = {"milestones": [], "updated_at": 0}

_MILESTONE_TYPES = frozenset({
    "anniversary", "engagement", "first_date", "first_kiss", "wedding", "birth",
    "adoption", "baptism", "dedication", "home_purchase", "move", "job_change",
    "graduation", "recovery", "other",
})


def _plan_path(token: str) -> Path:
    return _folder(token) / "plan.json"


def _prayer_pairs_path(token: str) -> Path:
    return _folder(token) / "prayer_pairs.json"


def _milestones_path(token: str) -> Path:
    return _folder(token) / "milestones.json"


def _valid_iso_day(value: str) -> bool:
    if not _DAY.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def normalize_plan(raw: Any) -> dict[str, Any]:
    """The saved plan shape, always complete and safe to show."""
    data = raw if isinstance(raw, dict) else {}
    cadence = str(data.get("cadence", "daily")).strip().lower()
    if cadence not in ("daily", "weekdays", "custom"):
        cadence = "daily"
    custom_days = data.get("custom_days")
    if not isinstance(custom_days, list):
        custom_days = list(range(7))
    custom_days = sorted({
        d for d in custom_days if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6
    })
    if not custom_days:
        custom_days = list(range(7))
    reminder_hour = data.get("reminder_hour", 8)
    if isinstance(reminder_hour, bool) or not isinstance(reminder_hour, int) or not 0 <= reminder_hour <= 23:
        reminder_hour = 8
    reminder_minute = data.get("reminder_minute", 0)
    if isinstance(reminder_minute, bool) or not isinstance(reminder_minute, int) or not 0 <= reminder_minute <= 59:
        reminder_minute = 0
    current_book_index = data.get("current_book_index", 0)
    if isinstance(current_book_index, bool) or not isinstance(current_book_index, int) or current_book_index < 0:
        current_book_index = 0
    chapter_offset = data.get("chapter_offset", 0)
    if isinstance(chapter_offset, bool) or not isinstance(chapter_offset, int) or chapter_offset < 0:
        chapter_offset = 0
    books: list[dict[str, Any]] = []
    seen: set[int] = set()
    for entry in data.get("books") if isinstance(data.get("books"), list) else []:
        book = clean_book(entry)
        if book and book["id"] not in seen:
            seen.add(book["id"])
            chapters_per_session = entry.get("chapters_per_session", 1)
            if isinstance(chapters_per_session, bool) or not isinstance(chapters_per_session, int) or chapters_per_session < 1:
                chapters_per_session = 1
            books.append({**book, "chapters_per_session": min(chapters_per_session, 10)})
            if len(books) >= MAX_STUDY_BOOKS:
                break
    start_date = str(data.get("start_date") or "").strip()
    if start_date and not _valid_iso_day(start_date):
        start_date = ""
    updated_at = int(data.get("updated_at") or 0)
    return {
        "cadence": cadence,
        "custom_days": custom_days,
        "reminder_hour": reminder_hour,
        "reminder_minute": reminder_minute,
        "current_book_index": current_book_index,
        "chapter_offset": chapter_offset,
        "books": books,
        "start_date": start_date,
        "updated_at": updated_at,
    }


def load_plan(token: str) -> dict[str, Any]:
    return normalize_plan(_read_json(_plan_path(token), "plan", token))


def save_plan(token: str, plan: dict[str, Any]) -> dict[str, Any]:
    clean = normalize_plan({**plan, "updated_at": int(time.time())})
    with _file_lock:
        _write_json(_plan_path(token), clean)
    return clean


def normalize_prayer_pairs(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    pairs: list[dict[str, Any]] = []
    for item in data.get("pairs") if isinstance(data.get("pairs"), list) else []:
        if not isinstance(item, dict):
            continue
        pair_id = str(item.get("id") or "").strip()
        if not pair_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pair_id):
            pair_id = secrets.token_hex(8)
        title = str(item.get("title") or "").strip()[:120]
        prompt = str(item.get("prompt") or "").strip()[:2000]
        by = str(item.get("by") or "").strip()
        for_whom = str(item.get("for") or "both").strip().lower()
        if for_whom not in ("husband", "wife", "both"):
            for_whom = "both"
        created_at = int(item.get("created_at") or 0)
        answered_at = item.get("answered_at")
        if answered_at is not None and (isinstance(answered_at, bool) or not isinstance(answered_at, int) or answered_at < 0):
            answered_at = None
        answers: list[dict[str, Any]] = []
        for ans in item.get("answers") if isinstance(item.get("answers"), list) else []:
            if not isinstance(ans, dict):
                continue
            ans_by = str(ans.get("by") or "").strip()
            ans_text = str(ans.get("text") or "").strip()[:3000]
            ans_at = int(ans.get("at") or 0)
            if ans_by and ans_text:
                answers.append({"by": ans_by, "text": ans_text, "at": ans_at})
        if not (title and prompt and by):
            continue
        pairs.append({
            "id": pair_id,
            "title": title,
            "prompt": prompt,
            "by": by,
            "for": for_whom,
            "created_at": created_at,
            "answered_at": answered_at,
            "answers": answers,
        })
    updated_at = int(data.get("updated_at") or 0)
    return {"pairs": pairs, "updated_at": updated_at}


def load_prayer_pairs(token: str) -> dict[str, Any]:
    return normalize_prayer_pairs(_read_json(_prayer_pairs_path(token), "prayer_pairs", token))


def save_prayer_pairs(token: str, pairs_data: dict[str, Any]) -> dict[str, Any]:
    clean = normalize_prayer_pairs({**pairs_data, "updated_at": int(time.time())})
    with _file_lock:
        _write_json(_prayer_pairs_path(token), clean)
    return clean


def add_prayer_pair(token: str, pair: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time())
    new_pair = {
        "id": pair.get("id") or secrets.token_hex(8),
        "title": str(pair.get("title") or "").strip()[:120],
        "prompt": str(pair.get("prompt") or "").strip()[:2000],
        "by": str(pair.get("by") or "").strip(),
        "for": str(pair.get("for") or "both").strip().lower(),
        "created_at": now,
        "answered_at": None,
        "answers": [],
    }
    if not (new_pair["title"] and new_pair["prompt"] and new_pair["by"]):
        raise ValueError("title, prompt, and by are required")
    if new_pair["for"] not in ("husband", "wife", "both"):
        new_pair["for"] = "both"
    with _file_lock:
        pairs_data = load_prayer_pairs(token)
        pairs_data["pairs"].insert(0, new_pair)
        pairs_data["updated_at"] = now
        _write_json(_prayer_pairs_path(token), normalize_prayer_pairs(pairs_data))
    return new_pair


def answer_prayer_pair(token: str, pair_id: str, by: str, text: str) -> dict[str, Any] | None:
    with _file_lock:
        pairs_data = load_prayer_pairs(token)
        for pair in pairs_data["pairs"]:
            if pair["id"] == pair_id:
                now = int(time.time())
                pair["answers"].append({"by": by, "text": text[:3000], "at": now})
                if pair["answered_at"] is None:
                    pair["answered_at"] = now
                pairs_data["updated_at"] = now
                _write_json(_prayer_pairs_path(token), normalize_prayer_pairs(pairs_data))
                return pair
    return None


def normalize_milestones(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    milestones: list[dict[str, Any]] = []
    for item in data.get("milestones") if isinstance(data.get("milestones"), list) else []:
        if not isinstance(item, dict):
            continue
        ms_id = str(item.get("id") or "").strip()
        if not ms_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ms_id):
            ms_id = secrets.token_hex(8)
        title = str(item.get("title") or "").strip()[:120]
        date_str = str(item.get("date") or "").strip()
        if not _valid_iso_day(date_str):
            continue
        ms_type = str(item.get("type") or "other").strip().lower()
        if ms_type not in _MILESTONE_TYPES:
            ms_type = "other"
        years = item.get("years")
        if isinstance(years, bool) or not isinstance(years, int) or years < 0:
            years = None
        description = str(item.get("description") or "").strip()[:500]
        created_at = int(item.get("created_at") or 0)
        celebrated = bool(item.get("celebrated", False))
        if not title:
            continue
        milestones.append({
            "id": ms_id,
            "title": title,
            "date": date_str,
            "type": ms_type,
            "years": years,
            "description": description,
            "created_at": created_at,
            "celebrated": celebrated,
        })
    # Sort by date ascending
    milestones.sort(key=lambda m: m["date"])
    updated_at = int(data.get("updated_at") or 0)
    return {"milestones": milestones, "updated_at": updated_at}


def load_milestones(token: str) -> dict[str, Any]:
    return normalize_milestones(_read_json(_milestones_path(token), "milestones", token))


def save_milestones(token: str, milestones_data: dict[str, Any]) -> dict[str, Any]:
    clean = normalize_milestones({**milestones_data, "updated_at": int(time.time())})
    with _file_lock:
        _write_json(_milestones_path(token), clean)
    return clean


def add_milestone(token: str, milestone: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time())
    new_ms = {
        "id": milestone.get("id") or secrets.token_hex(8),
        "title": str(milestone.get("title") or "").strip()[:120],
        "date": str(milestone.get("date") or "").strip(),
        "type": str(milestone.get("type") or "other").strip().lower(),
        "years": milestone.get("years"),
        "description": str(milestone.get("description") or "").strip()[:500],
        "created_at": now,
        "celebrated": False,
    }
    if not new_ms["title"] or not _valid_iso_day(new_ms["date"]):
        raise ValueError("title and valid date (YYYY-MM-DD) are required")
    if new_ms["type"] not in _MILESTONE_TYPES:
        new_ms["type"] = "other"
    if new_ms["years"] is not None and (isinstance(new_ms["years"], bool) or not isinstance(new_ms["years"], int) or new_ms["years"] < 0):
        new_ms["years"] = None
    with _file_lock:
        milestones_data = load_milestones(token)
        milestones_data["milestones"].append(new_ms)
        milestones_data["milestones"].sort(key=lambda m: m["date"])
        milestones_data["updated_at"] = now
        _write_json(_milestones_path(token), normalize_milestones(milestones_data))
    return new_ms


def update_milestone(token: str, ms_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    with _file_lock:
        milestones_data = load_milestones(token)
        for ms in milestones_data["milestones"]:
            if ms["id"] == ms_id:
                if "title" in updates:
                    title = str(updates["title"] or "").strip()[:120]
                    if title:
                        ms["title"] = title
                if "date" in updates:
                    date_str = str(updates["date"] or "").strip()
                    if _valid_iso_day(date_str):
                        ms["date"] = date_str
                if "type" in updates:
                    ms_type = str(updates["type"] or "").strip().lower()
                    if ms_type in _MILESTONE_TYPES:
                        ms["type"] = ms_type
                if "years" in updates:
                    years = updates["years"]
                    if years is None or (isinstance(years, int) and not isinstance(years, bool) and years >= 0):
                        ms["years"] = years
                if "description" in updates:
                    ms["description"] = str(updates["description"] or "").strip()[:500]
                if "celebrated" in updates:
                    ms["celebrated"] = bool(updates["celebrated"])
                milestones_data["milestones"].sort(key=lambda m: m["date"])
                milestones_data["updated_at"] = int(time.time())
                _write_json(_milestones_path(token), normalize_milestones(milestones_data))
                return ms
    return None


def delete_milestone(token: str, ms_id: str) -> bool:
    with _file_lock:
        milestones_data = load_milestones(token)
        original_len = len(milestones_data["milestones"])
        milestones_data["milestones"] = [m for m in milestones_data["milestones"] if m["id"] != ms_id]
        if len(milestones_data["milestones"]) < original_len:
            milestones_data["updated_at"] = int(time.time())
            _write_json(_milestones_path(token), normalize_milestones(milestones_data))
            return True
    return False
