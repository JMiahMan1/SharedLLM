"""The family's Calibre library, for Jarvis as its librarian.

Reads -- ``list``, ``search``, ``get_book``, ``chapters``, ``find`` (words or
a phrase inside one book), ``fetch_text`` (one chapter of it in parts; without
a chapter, its contents and first page), ``tags``, ``by_tag``, ``audit`` -- and
one reversible write, ``tag``, for admins. This
codebase has no approval gate anywhere in the tool path (the seeded protocol
even instructs the agent never to seek one), and a Calibre deletion cannot be
undone, so no delete is offered at all: not offering the verb is the only
control that holds, and the Pydantic ``Literal`` refuses it at the schema
edge. The audit only *suggests* what the family may not need.

Everything interesting is delegated: the storage service owns WebDAV and the
Calibre schema rules, and the client owns caching and honest truncation. This
layer exists to turn their refusals into ``ExecutionResult`` failures the
model can read, never to swallow them.
"""

from __future__ import annotations

import logging

from services.execution.calibre_client import (
    CalibreAmbiguous,
    CalibreClient,
    CalibreLibraryError,
    CalibreUnavailable,
)
from services.execution.schemas import CalibreRequest, ExecutionResult

log = logging.getLogger("execution.calibre")

SERVICE = "calibre"

_MESSAGE_ROWS = 10


def _client() -> CalibreClient:
    from services.config import INTERNAL_SECRET, STORAGE_SVC_URL

    return CalibreClient(storage_url=STORAGE_SVC_URL, internal_secret=INTERNAL_SECRET)


async def handle_calibre(req: CalibreRequest) -> ExecutionResult:
    """Dispatch one read action, converting every refusal into a visible failure."""
    client = _client()
    try:
        if req.action == "list":
            return await _list(client, req)
        if req.action == "search":
            return await _search(client, req)
        if req.action == "get_book":
            return await _get_book(client, req)
        if req.action == "chapters":
            return await _chapters(client, req)
        if req.action == "find":
            return await _find(client, req)
        if req.action == "fetch_text":
            return await _fetch_text(client, req)
        if req.action == "tags":
            return await _tags(client)
        if req.action == "by_tag":
            return await _by_tag(client, req)
        if req.action == "audit":
            return await _audit(client)
        if req.action == "tag":
            return await _tag(client, req)
        return ExecutionResult.fail(
            f"Action {req.action!r} is not supported: list, search, get_book, "
            "chapters, find, fetch_text, tags, by_tag, audit, tag.",
            service=SERVICE,
        )
    except CalibreAmbiguous as exc:
        return ExecutionResult.fail(
            str(exc), service=SERVICE, detail={"needs_choice": True, "candidates": exc.candidates}
        )
    except (CalibreLibraryError, CalibreUnavailable) as exc:
        return ExecutionResult.fail(str(exc), service=SERVICE)
    except Exception as exc:  # a tool must answer, not 500
        log.exception("Calibre %s failed for user %s", req.action, req.user_context.user)
        return ExecutionResult.fail(
            f"Calibre {req.action} failed unexpectedly: {exc}", service=SERVICE
        )


def _line(book: dict) -> str:
    author = str(book.get("author") or book.get("authors") or "").strip() or "unknown author"
    book_id = book.get("book_id") or book.get("id")
    return f"{book.get('title') or 'Untitled'} by {author} (id {book_id})"


async def _list(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    books, total = await client.list_books(limit=req.limit)
    if total == 0:
        return ExecutionResult.ok(
            "The shelf is empty: the configured library has no books.",
            service=SERVICE,
            detail={"total": 0, "books": []},
        )
    shown = books[:_MESSAGE_ROWS]
    lines = "; ".join(_line(book) for book in shown)
    hidden = total - len(shown)
    more = ""
    if hidden > 0:
        hint = "; raise limit" if total > len(books) else ""
        more = f" ({hidden:,} more not shown{hint})"
    message = f"{total:,} books on the shelf. First {len(shown)}: {lines}{more}"
    return ExecutionResult.ok(
        message, service=SERVICE, detail={"total": total, "books": books}
    )


async def _search(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    query = str(req.query or "").strip()
    if not query:
        return ExecutionResult.fail(
            "action=search needs a query naming words from a title, author "
            "or tag (for example: wesley sermons).",
            service=SERVICE,
        )
    matches, total = await client.search(query=query, limit=req.limit)
    if not matches:
        return ExecutionResult.ok(
            f"No books on the shelf match {query!r}.",
            service=SERVICE,
            detail={"query": query, "total": 0, "books": []},
        )
    shown = "; ".join(_line(book) for book in matches[:_MESSAGE_ROWS])
    message = f"{total:,} books match {query!r}: {shown}"
    return ExecutionResult.ok(
        message, service=SERVICE, detail={"query": query, "total": total, "books": matches}
    )


async def _get_book(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    book = await client.get_book(book_id=req.book_id, path=req.path)
    formats = str(book.get("formats") or "unknown format")
    tags = str(book.get("tags") or "").strip()
    message = (
        f"{_line(book)}, {formats}"
        + (f"; tags: {tags}" if tags else "")
        + f"; shelf path {book.get('path')}"
        + ("; indexed for RAG search" if book.get("indexed") else "; not yet in the RAG index")
    )
    return ExecutionResult.ok(message, service=SERVICE, detail={"book": book})


def _chapter_max_chars() -> int:
    from services.config import CALIBRE_CHAPTER_MAX_CHARS

    return int(CALIBRE_CHAPTER_MAX_CHARS)


def _author_of(book: dict) -> str:
    authors = book.get("authors")
    author = " & ".join(authors) if isinstance(authors, list) else str(authors or "")
    return str(book.get("author") or author or "")


def _book_name(book: dict) -> str:
    return f"{book.get('title') or 'Book'} by {_author_of(book) or 'unknown author'}"


def _read_as(book: dict) -> str:
    """The book's name, and, when the closest book stood in for what was asked, both.

    "Read Wild at Heart by John Eldredge (asked for 'Wild and Park by John Elbridge')"
    lets the answer tell the person which book was actually read.
    """
    asked = str(book.get("asked_for") or "").strip()
    if not asked:
        return _book_name(book)
    return f"Read {_book_name(book)} (asked for '{asked}')"


def _chapter_name(chapter: dict) -> str:
    title = str(chapter.get("title") or chapter.get("label") or "").strip()
    if chapter.get("number") is None:
        return title or "untitled section"
    return f"chapter {chapter['number']}" + (f": {title}" if title and title.lower() != f"chapter {chapter['number']}" else "")


async def _chapters(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    body = await client.chapters(book_id=req.book_id, path=req.path, query=req.query)
    row = body.get("row") or {}
    rows = list(body.get("chapters") or [])
    numbered = [c for c in rows if c.get("number") is not None]
    before = [c for c in rows[: rows.index(numbered[0])] if c.get("number") is None] if numbered else []
    after = [c for c in rows if c.get("number") is None and c not in before]
    source = {
        "epub-nav": "the book's table of contents",
        "epub-ncx": "the book's table of contents",
        "pdf-outline": "the PDF's bookmarks",
    }.get(str(body.get("source")), "headings in the text")
    parts = [f"{_read_as(row)} (id {row.get('book_id')}) has {len(numbered)} chapters, from {source}."]
    if before:
        parts.append("Before chapter 1 (not numbered): " + ", ".join(str(c.get("title")) for c in before) + ".")
    if numbered:
        parts.append(
            "Chapters: "
            + "; ".join(
                f"{c['number']}. {c.get('title')}" + (f" (~{int(c['chars']):,} chars)" if c.get("chars") is not None else "")
                for c in numbered
            )
            + "."
        )
    if after:
        parts.append("Also (not numbered): " + ", ".join(str(c.get("title")) for c in after) + ".")
    parts.append("Read one with action=fetch_text and chapter=<number or title>.")
    return ExecutionResult.ok(
        " ".join(parts),
        service=SERVICE,
        detail={"book_id": row.get("book_id"), "title": row.get("title"), "source": body.get("source"), "chapters": rows,
                **({"asked_for": row["asked_for"]} if row.get("asked_for") else {})},
    )


def _page_size(req: CalibreRequest) -> int:
    """How many characters one chapter page holds for this caller.

    A chat turn asks for the configured page (about 6,000). A workspace turn can
    hold more, and a caller that sets ``max_chars`` (Raven reading a chapter, a
    voice reading it in parts) gets that, within the schema's bound.
    """
    if "max_chars" in req.model_fields_set:
        return max(500, int(req.max_chars))
    size = _chapter_max_chars()
    if req.workspace_id:
        size = max(size, 24000)
    return size


def _part_note(chapter: dict) -> str:
    part, total = int(chapter.get("part") or 1), int(chapter.get("parts") or 1)
    if total <= 1:
        return ""
    more = (
        f"; for the next part call fetch_text again with the same chapter and part={part + 1}"
        if part < total else "; this is the last part"
    )
    return f" (part {part} of {total}{more})"


async def _find(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    text = str(req.text or "").strip()
    if not text:
        return ExecutionResult.fail(
            "action=find needs text: the words or phrase to look for inside one book "
            "(for example: the wound of the father).",
            service=SERVICE,
        )
    body = await client.find(
        book_id=req.book_id, path=req.path, query=req.query, text=text,
        limit=req.limit, max_chars=_page_size(req),
    )
    row = body.get("row") or {}
    matches = list(body.get("matches") or [])
    scanned, total = int(body.get("scanned") or 0), int(body.get("total") or 0)
    timed_out = bool(body.get("timed_out"))
    name = _book_name(row)
    asked = str(row.get("asked_for") or "").strip()
    if asked:
        name += f" (asked for '{asked}')"
    if not matches:
        stopped = (
            f" Stopped after {scanned} of {total} chapters at the 15-second limit; try a shorter phrase."
            if timed_out else ""
        )
        return ExecutionResult.ok(
            f"No passage in {name} matches {text!r}; scanned {scanned} of {total} chapters.{stopped}",
            service=SERVICE,
            detail={"book_id": row.get("book_id"), "title": row.get("title"), "query": text,
                    "matches": [], "scanned": scanned, "total": total, "timed_out": timed_out},
        )
    where = f"scanned {scanned} of {total} chapters"
    if timed_out:
        where += " before the 15-second limit stopped the scan"
    lines = [f"Found {len(matches)} passage(s) in {name} matching {text!r} ({where}):"]
    for match in matches:
        spot = _chapter_name(match)
        if int(match.get("parts") or 1) > 1:
            spot += f" (part {int(match.get('part') or 1)} of {int(match['parts'])})"
        lines.append(f"- {spot}: {match.get('passage') or ''}")
    lines.append(
        "To read around a passage, call fetch_text with the same book, chapter=<number or title> "
        "and part=<the part shown>."
    )
    return ExecutionResult.ok(
        "\n".join(lines),
        service=SERVICE,
        detail={"book_id": row.get("book_id"), "title": row.get("title"), "query": text,
                "matches": matches, "scanned": scanned, "total": total, "timed_out": timed_out},
    )


async def _fetch_chapter(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    # A caller that sets max_chars (a voice reading a chapter aloud in parts, Raven)
    # gets parts that size; otherwise the configured page, larger in a workspace.
    size = _page_size(req)
    body = await client.chapters(
        book_id=req.book_id, path=req.path, query=req.query,
        chapter=str(req.chapter), part=req.part, max_chars=size,
    )
    row = body.get("row") or {}
    chapter = body.get("chapter") or {}
    header = f"{_read_as(row)}, {_chapter_name(chapter)}{_part_note(chapter)}:\n\n"
    return ExecutionResult.ok(
        header + str(chapter.get("text") or ""),
        service=SERVICE,
        detail={
            "book_id": row.get("book_id"),
            "title": row.get("title"),
            "author": _author_of(row),
            "chapter": {k: chapter.get(k) for k in ("index", "number", "title", "front_matter", "chars", "part", "parts")},
            **({"asked_for": row["asked_for"]} if row.get("asked_for") else {}),
        },
    )


async def _fetch_text(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    if req.chapter is not None and str(req.chapter).strip():
        return await _fetch_chapter(client, req)
    size = _page_size(req)
    try:
        listing = await client.chapters(
            book_id=req.book_id, path=req.path, query=req.query, max_chars=size,
        )
    except CalibreLibraryError as exc:
        # A format storage has no chapter reader for still has the shelf's text;
        # anything else (an ambiguous title, a missing book) must be visible.
        if "chapter reader" not in str(exc).lower():
            raise
        return await _fetch_whole_text(client, req)
    chapters = list(listing.get("chapters") or [])
    row = listing.get("row") or {}
    if not chapters or not row.get("book_id"):
        return await _fetch_whole_text(client, req)
    numbered = [c for c in chapters if c.get("number") is not None]
    first = numbered[0] if numbered else next(
        (c for c in chapters if c.get("chars") is None or c.get("chars")), chapters[0],
    )
    ref = str(first.get("number")) if first.get("number") is not None else str(first.get("title") or first.get("label"))
    page = await client.chapters(
        book_id=row.get("book_id"), chapter=ref, max_chars=size,
    )
    page_row = page.get("row") or row
    if row.get("asked_for") and not page_row.get("asked_for"):
        page_row = {**page_row, "asked_for": row["asked_for"]}
    chapter = page.get("chapter") or {}
    shown = numbered or chapters
    listed = "; ".join(
        (f"{c['number']}. {str(c.get('title') or c.get('label') or '')[:80]}"
         if c.get("number") is not None else str(c.get("title") or c.get("label") or "")[:80])
        for c in shown[:20]
    )
    if len(shown) > 20:
        listed += f"; and {len(shown) - 20} more"
    header = (
        f"Read {_book_name(page_row)}. Contents: {listed}. "
        "To read a chapter, call fetch_text again with the same book and chapter=<number or title>; "
        "a long chapter comes in numbered parts. The first page follows - "
        f"{_chapter_name(chapter)}{_part_note(chapter)}:\n\n"
    )
    return ExecutionResult.ok(
        header + str(chapter.get("text") or ""),
        service=SERVICE,
        detail={
            "book_id": page_row.get("book_id"),
            "title": page_row.get("title"),
            "author": _author_of(page_row),
            "chapters": chapters,
            "chapter": {k: chapter.get(k) for k in ("index", "number", "title", "front_matter", "chars", "part", "parts")},
            **({"asked_for": page_row["asked_for"]} if page_row.get("asked_for") else {}),
        },
    )


async def _fetch_whole_text(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    """The whole book as the shelf's own text, for a format with no chapter reader."""
    book_id = req.book_id
    asked = ""
    if book_id is None and not req.path and req.query:
        found = await client.resolve_book(query=req.query)
        book_id, asked = found.get("book_id"), str(found.get("asked_for") or "")
    text, book = await client.fetch_text(
        book_id=book_id, path=req.path, max_chars=req.max_chars
    )
    total = int(book.get("total_chars") or 0)
    truncation = ", truncated" if book.get("truncated") else ""
    header = (
        ("Read " if asked else "")
        + f"{book.get('title') or 'Book'} by "
        f"{book.get('author') or book.get('authors') or 'unknown author'} "
        + (f"(asked for '{asked}') " if asked else "")
        + f"({total:,} characters{truncation}):\n\n"
    )
    return ExecutionResult.ok(
        header + text,
        service=SERVICE,
        detail={
            "book_id": book.get("book_id"),
            "title": book.get("title"),
            "total_chars": total,
            "truncated": bool(book.get("truncated")),
            **({"asked_for": asked} if asked else {}),
        },
    )


def _row_line(book: dict) -> str:
    authors = " & ".join(book.get("authors") or []) or "unknown author"
    tags = ", ".join(book.get("tags") or [])
    return f"{book.get('title') or 'Untitled'} by {authors} (id {book.get('id')}){f' [{tags}]' if tags else ''}"


async def _tags(client: CalibreClient) -> ExecutionResult:
    tags = await client.tags()
    if not tags:
        return ExecutionResult.ok("No book on the shelf has a tag yet.", service=SERVICE, detail={"tags": []})
    shown = ", ".join(f"{t['name']} ({t['books']})" for t in tags[:60])
    more = f" and {len(tags) - 60} more" if len(tags) > 60 else ""
    return ExecutionResult.ok(f"{len(tags):,} tags, most used first: {shown}{more}", service=SERVICE, detail={"tags": tags})


async def _by_tag(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    tag = str(req.tag or "").strip()
    if not tag and not req.untagged:
        return ExecutionResult.fail("action=by_tag needs a tag (e.g. fasting) or untagged=true.", service=SERVICE)
    books, total = await client.books(tag=tag, untagged=req.untagged and not tag, query=str(req.query or ""), limit=req.limit)
    what = f"tagged {tag!r}" if tag else "with no tags"
    if not books:
        return ExecutionResult.ok(f"No books {what}.", service=SERVICE, detail={"total": 0, "books": []})
    lines = "; ".join(_row_line(b) for b in books[:_MESSAGE_ROWS * 2])
    return ExecutionResult.ok(f"{total:,} books {what}: {lines}", service=SERVICE, detail={"total": total, "books": books})


async def _audit(client: CalibreClient) -> ExecutionResult:
    report = await client.audit()
    parts = [f"{report.get('books', 0):,} books."]
    for key, label in (("copies", "duplicate copies"), ("editions", "other editions of the same book")):
        groups = report.get(key) or []
        if groups:
            sample = "; ".join(
                f"keep {_row_line(g['keep'])}, could remove {', '.join(_row_line(o) for o in g['others'])}" for g in groups[:5]
            )
            parts.append(f"{report.get('counts', {}).get(key, len(groups))} {label}: {sample}.")
    for key, label in (("no_file", "records with no book file"), ("unreadable", "books only in a format Jarvis cannot read (convert to EPUB or PDF)"),
                       ("untagged", "books with no tags")):
        section = report.get(key) or {}
        if section.get("count"):
            sample = "; ".join(_row_line(b) for b in (section.get("books") or [])[:5])
            parts.append(f"{section['count']:,} {label}, e.g. {sample}.")
    parts.append("These are suggestions; nothing has been removed. Deleting a book is done in Calibre.")
    return ExecutionResult.ok(" ".join(parts), service=SERVICE, detail=report)


async def _tag(client: CalibreClient, req: CalibreRequest) -> ExecutionResult:
    if not req.user_context.is_admin:
        return ExecutionResult.fail("Only an admin can change the library's tags.", service=SERVICE)
    if req.book_id is None:
        return ExecutionResult.fail("action=tag needs book_id (find it with search or by_tag).", service=SERVICE)
    if not req.add_tags and not req.remove_tags:
        return ExecutionResult.fail("action=tag needs add_tags or remove_tags.", service=SERVICE)
    out = await client.set_tags(book_id=req.book_id, add=req.add_tags, remove=req.remove_tags)
    tags = ", ".join(out.get("tags") or []) or "no tags"
    return ExecutionResult.ok(
        f"Book {req.book_id} now has: {tags}. (The previous library database was backed up.)",
        service=SERVICE, detail=out,
    )
