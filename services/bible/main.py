"""SharedLLM `bible` service: the reading app.

Owns three things and nothing else:

1. **The corpus**: imported public-domain translations in SQLite, served
   offline so opening the app never waits on a network round trip.
2. **Per-reader state**: position, typographic preferences, marks, and the
   reading-event log the achievements are derived from.
3. **The daily rhythm**: verse of the day, devotional, streaks, achievements.

Everything else is somebody else's service: notes are Notes (Nextcloud), study
help is Jarvis through the gateway LLM proxy, stars are geo's ledger, family
sharing is Identity's ``UserActivitySharing``, chat cards go out through
execution. See docs/BIBLE_STUDY.md for the full map.

Fail-fast rule: nothing here invents a URL, a translation, or a default verse.
If a devotional source is not configured the response says which setting to set
instead of quietly showing a blank card.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

import aiohttp
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, SQLModel, create_engine, delete, func, select
from starlette.concurrency import run_in_threadpool

from services.bible import achievements as ach
from services.bible import (
    blb_links,
    book_import,
    calendar,
    concordance,
    corpus,
    doctrine,
    games,
    importer,
    interlinear,
    library,
    memorize,
    metrics,
    migrations,
    plans,
    prayers,
    provider_cache,
    providers,
    quiz_authoring,
    quiz_nudges,
    referrals,
    reminders,
    study,
    study_ask,
    study_sources,
    tagged,
    verse_context,
    votd,
)
from services.bible import books as book_table
from services.bible import meaning as meaning_mod
from services.bible import (
    narration as narration_mod,
)
from services.bible import search as verse_search
from services.bible import sermon_notes as sermon_notes_mod
from services.bible.corpus import CorpusError
from services.bible.devotionals import registry as devotional_registry
from services.bible.models import (
    AchievementEarned,
    BibleEdition,
    BibleVerse,
    ChildStorySession,
    Devotional,
    GameScore,
    ImportedBook,
    ImportedBookChapter,
    ImportRun,
    MemoryVerse,
    ParentApprovedStorySource,
    PlanEnrollment,
    PlanGroup,
    PlanGroupMember,
    PlanReflection,
    PrayerRequest,
    PrayerTap,
    ReadingEvent,
    SermonNote,
    StudyNote,
    StudySession,
    StudySessionTurn,
    UserBibleState,
    VerseMark,
    utcnow,
)
from services.bible.providers import ProviderError, ProviderUnavailable
from services.bible.refs import ReferenceError, format_reference, parse_reference
from services.common.notice_links import link as _link
from services.common.notify import family_or_none as _family_or_none
from services.common.notify import notice as _notice
from services.common.notify import send as _notify_send
from services.common.notify import view_action as _view_action
from services.common.secrets import secret_matches
from services.common.sqlite import apply_sqlite_pragmas
from services.config import (
    BIBLE_DATABASE_URL,
    BIBLE_DEVOTIONAL_DIR,
    BIBLE_MEANING_VERSION,
    BLB_BASE_URL,
    EXECUTION_SVC_URL,
    GATEWAY_INTERNAL_URL,
    GEO_SVC_URL,
    IDENTITY_SVC_URL,
    INTERNAL_SECRET,
    RAG_SVC_URL,
    TELEMETRY_SVC_URL,
)
from services.identity.roles import MINOR_FAMILY_ROLES
from services.shared.info_endpoint import info_router

log = logging.getLogger(__name__)

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("bible")

_START_TIME = time.time()

DEFAULT_DATABASE_URL = "sqlite:////data/bible.db"

_QUIZ_NUDGE_TASKS: set[asyncio.Task] = set()


def _discard_quiz_nudge_task(task: asyncio.Task) -> None:
    _QUIZ_NUDGE_TASKS.discard(task)
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        log.warning("[Bible] quiz nudge task failed: %s", exc)


async def _display_name(username: str) -> str | None:
    """The player's display name from Identity's name roster; None when Identity cannot say."""
    if not IDENTITY_SVC_URL:
        return None
    try:
        async with aiohttp.ClientSession() as client, client.get(
            f"{IDENTITY_SVC_URL}/api/internal/name-roster",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as resp:
            if resp.status >= 400:
                return None
            roster = await resp.json()
    except Exception as exc:
        log.warning("[Bible] name roster lookup errored: %s", type(exc).__name__)
        return None
    for row in roster if isinstance(roster, list) else []:
        if isinstance(row, dict) and row.get("username") == username:
            return str(row.get("display_name") or "") or None
    return None


# secret verification (same contract as every other service)


def _verify_internal_secret(header_secret: str | None) -> bool:
    # Constant-time, and closed when the secret is unset. This used to return
    # True for every caller when INTERNAL_SECRET was empty, which made the
    # service open to anything that could reach its port.
    # Header only: the secret used to be accepted as a ?x_internal_secret= query
    # parameter too, which puts the household's master secret in access logs.
    return secret_matches(header_secret, INTERNAL_SECRET)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from services.config import resolve_runtime_config

    await resolve_runtime_config()
    engine = _db()  # app.state.engine is None until first use; tests set their own
    SQLModel.metadata.create_all(engine)
    try:
        applied = migrations.apply(engine)
    except migrations.MigrationError as exc:
        raise RuntimeError(str(exc)) from exc
    if applied["applied"] or applied["editions_created"]:
        log.info(
            "[Bible] schema updated columns=%s editions=%s",
            applied["applied"] or "-",
            applied["editions_created"] or "-",
        )
    # The search index: created now, rebuilt off the event loop when it does
    # not match the verses (a first boot). Search answers from a substring
    # scan until the rebuild is done.
    stale = verse_search.prepare(engine)
    search_task = asyncio.create_task(asyncio.to_thread(verse_search.rebuild, engine, stale)) if stale else None
    meaning_task = asyncio.create_task(
        meaning_mod.index_loop(
            _db,
            installed_versions=_installed_codes,
            configured=BIBLE_MEANING_VERSION,
            rag_url=RAG_SVC_URL,
            secret=INTERNAL_SECRET,
        )
    )
    log.info(
        "[Bible] ready db=%s devotional_dir=%s blb=%s",
        _database_url(),
        bool(BIBLE_DEVOTIONAL_DIR),
        bool(BLB_BASE_URL),
    )
    reminder_task = asyncio.create_task(
        reminders.reminder_loop(_db, TELEMETRY_SVC_URL, INTERNAL_SECRET, IDENTITY_SVC_URL)
    )
    tagged_task = asyncio.create_task(_tagged_sync_loop())
    context_task = asyncio.create_task(
        verse_context.ensure_daily_loop(_db, GATEWAY_INTERNAL_URL, INTERNAL_SECRET)
    )
    yield
    reminder_task.cancel()
    tagged_task.cancel()
    context_task.cancel()
    meaning_task.cancel()
    if search_task is not None and not search_task.done():
        log.info("[Bible] shutting down while the search index is still building")


from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="SOA Bible Service", lifespan=lifespan)


@app.middleware("http")
async def require_internal_secret_middleware(request, call_next):
    """Reject anything that is not service-to-service.

    The reader is published on its own port as well as behind the gateway, so
    per-route checks are a class of bug waiting to happen. Only ``/health`` is
    exempt -- it is the container healthcheck and carries no Scripture.
    """
    if request.url.path.rstrip("/") in ("/health", ""):
        return await call_next(request)
    secret = request.headers.get("X-Internal-Secret")
    if not _verify_internal_secret(secret):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    return await call_next(request)


app.include_router(info_router)


# database


def _installed_codes() -> list[str]:
    with Session(_db()) as session:
        return [v["code"] for v in corpus.list_versions(session)]


def _database_url() -> str:
    return BIBLE_DATABASE_URL or DEFAULT_DATABASE_URL


def _engine():
    url = _database_url()
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    # WAL keeps a reader from blocking a writer: on the default rollback
    # journal a long read and a phone's write turned into "database is
    # locked" 500s. A no-op for a non-SQLite database.
    apply_sqlite_pragmas(engine)
    return engine


app.state.engine = None  # replaced in lifespan; get_session() builds it lazily


def _db():
    if app.state.engine is None:
        app.state.engine = _engine()
    return app.state.engine


def get_session() -> Iterator[Session]:
    """One session per request, closed when the request ends.

    A plain ``return Session(...)`` was never closed: each request kept its
    database connection until garbage collection, and on 2026-10-16 the 15
    pooled connections ran out, so every route, /health included, hung.
    """
    with Session(_db()) as session:
        yield session


# health / info


@app.get("/health")
def health(session: Session = Depends(get_session)):
    """Liveness plus what is actually loaded.

    Reports the corpus plainly rather than returning 200 for a service that can
    serve nothing, because an empty reader is a support question.
    """
    try:
        summary = corpus.corpus_summary(session)
        summary["devotionals"] = corpus.count_rows(session, Devotional)
        editions = corpus.list_editions(session)
    except Exception as exc:
        log.exception("[Bible] corpus summary failed")
        summary = {"error": str(exc)}
        editions = []
    return {
        "status": "ok",
        "service": "bible",
        "uptime": time.time() - _START_TIME,
        "versions": summary.get("versions", []),
        "verse_rows": summary.get("verse_rows", 0),
        "editions": [
            {
                "code": entry["code"],
                "version": entry["version"],
                "note_count": entry["note_count"],
            }
            for entry in editions
        ],
        "devotionals": summary.get("devotionals", 0),
        "devotional_sources": devotional_registry.describe_sources(),
    }


# corpus / reader


@app.get("/versions")
def versions(session: Session = Depends(get_session)):
    """Every translation we know about, installed or not.

    The version picker needs the uninstalled ones too: listing only what is
    loaded makes a missing ESV look like a bug, whereas listing it with how an
    administrator adds it makes it a task. ``message`` carries the reason
    nothing can be read, when that is the case, so the reader is never handed a
    command to run on the server.
    """
    try:
        catalogue = corpus.catalogue(session)
    except CorpusError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    installed = [entry for entry in catalogue if entry.get("installed")]
    return {
        "versions": catalogue,
        "message": "" if installed else _no_corpus_message(),
    }


@app.get("/editions")
def editions(
    version: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """Study Bibles available for a translation, installed or catalogued.

    Separate from ``/versions`` on purpose: the reader picks a translation once
    and a study Bible often more than once, and the two choices fail
    differently. Asking for an edition that is not installed is a 400 naming the
    command that installs it; asking for a translation that is not installed is
    also a 400, but for the whole translation.
    """
    try:
        resolved = _require_version(session, version) if version else _default_version(session)
        return {
            "version": resolved,
            "default": corpus.default_edition(session, resolved),
            "editions": corpus.edition_catalogue(session, resolved),
            "other_translations": study.versions_with_notes(session, exclude=resolved),
        }
    except CorpusError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/books")
def books(
    version: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    resolved = _require_version(session, version) if version else _default_version(session)
    return {
        "version": resolved,
        "books": corpus.list_books(session, resolved),
    }


def _require_version(session: Session, version: str) -> str:
    """Validate a requested translation, or fail as a 400 that names the options."""
    try:
        return corpus.require_version(session, version)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _require_edition(session: Session, version: str, edition: str | None) -> str:
    """Validate a requested study Bible, or fail as a 400 that names the options."""
    try:
        return corpus.require_edition(session, version, edition)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _default_version(session: Session) -> str:
    """The translation a reader with no saved preference gets.

    The manifest marks one translation ``primary`` (NKJV by default); when its
    text is not installed the richest installed translation wins. Never a
    hardcoded code.
    """
    resolved = corpus.default_version_code(session)
    if not resolved:
        raise HTTPException(status_code=503, detail=_no_corpus_message())
    return resolved


def _no_corpus_message() -> str:
    """What a reader is told when no translation is installed at all.

    The manifest marks a public-domain fallback, so reaching this means the
    fallback itself is missing, which an operator has to fix. It says where the
    fix happens; it never asks the reader to run anything.
    """
    fallback = corpus.fallback_code()
    named = f"The {fallback} translation" if fallback else "A public-domain translation"
    return (
        "No Bible text is installed on this server, so there is nothing to read yet. "
        f"{named} is meant to be available as the fallback -- an administrator needs to "
        "load it in Admin > Bible."
    )


@app.get("/passages")
def passages(
    ref: str = Query(..., description="Human reference, e.g. 'John 3:16' or 'Ps 23'"),
    version: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """Read Scripture. The only endpoint the reader blocks on."""
    resolved = _require_version(session, version) if version else _default_version(session)
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    verses = corpus.fetch_passage(session, resolved, spans)
    return {
        "version": resolved,
        "requested": ref,
        "reference": format_reference(spans),
        "spans": [_span_payload(s) for s in spans],
        "verses": verses,
        "count": len(verses),
    }


@app.get("/study/notes")
def study_notes(
    ref: str = Query(..., description="Human reference, e.g. 'John 3:16'"),
    version: str | None = Query(default=None),
    edition: str | None = Query(default=None, description="Which study Bible explains the text"),
    kind: str | None = Query(default=None, description="Commentary, footnote, introduction or heading"),
    cross_version: bool = Query(
        default=False,
        description="Also return notes published against other translations",
    ),
    session: Session = Depends(get_session),
):
    """Study material published alongside the text, kept out of the reading path.

    Three independent choices, all explicit: which translation is being read,
    which study Bible is explaining it, and whether commentary written for a
    *different* translation may join in. The third is off by default and every
    note carries the translation and edition it belongs to, because a commentary
    on the NIV is not a commentary on the NKJV wording and must not read as one.

    Returns an empty ``notes`` list with an explanation when nothing is installed
    for the choice, so the reader can say so instead of showing an empty panel.
    """
    resolved = _require_version(session, version) if version else _default_version(session)
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    wanted = study.READER_KINDS
    if kind:
        wanted = tuple(k.strip() for k in kind.split(",") if k.strip())
        unknown = [k for k in wanted if k not in study.NOTE_KINDS]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"unknown study note kind {unknown[0]!r}; expected one of {', '.join(study.NOTE_KINDS)}",
            )

    chosen = _require_edition(session, resolved, edition)
    notes: list[dict] = []
    seen: set[tuple] = set()
    for span in spans:
        for record in study.notes_for_span(
            session, resolved, span, kinds=wanted, edition=chosen, cross_version=cross_version
        ):
            if record.identity in seen:
                continue
            seen.add(record.identity)
            notes.append(record.as_dict())
    kinds = study.available_kinds(
        session, resolved, edition=chosen, cross_version=cross_version
    )
    other = study.versions_with_notes(session, exclude=resolved)
    return {
        "version": resolved,
        "edition": chosen,
        "edition_name": _edition_name(session, chosen, resolved),
        "requested": ref,
        "reference": format_reference(spans),
        "kinds": sorted(wanted),
        "available_kinds": kinds,
        "cross_version": cross_version,
        "other_translations": other,
        "editions": study.editions_with_notes(session, resolved),
        "notes": notes,
        "count": len(notes),
        "note": None if notes else _no_notes_message(session, resolved, chosen, other, cross_version),
    }


class StudyAskPayload(BaseModel):
    question: str = Field(..., description="What the reader wants to know")
    ref: str = Field(..., description="The passage being read, e.g. 'John 3:16'")
    version: str | None = None
    edition: str | None = None
    cross_version: bool = False
    depth: str = Field(default="adult", pattern="^(child|teen|adult)$")


def _study_context(session: Session, payload: StudyAskPayload) -> dict:
    """The passage, its notes and the assembled prompt for a study question.

    Raises the reader's mistakes as 400s (a bad reference, an empty or
    oversized question) before any model is called.
    """
    resolved = _require_version(session, payload.version) if payload.version else _default_version(session)
    try:
        spans = parse_reference(payload.ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    verses = corpus.fetch_passage(session, resolved, spans)
    chosen = _require_edition(session, resolved, payload.edition)

    notes: list[dict] = []
    seen: set[tuple] = set()
    for span in spans:
        for record in study.notes_for_span(
            session,
            resolved,
            span,
            kinds=study.DEFAULT_KINDS,
            edition=chosen,
            cross_version=payload.cross_version,
        ):
            if record.identity in seen:
                continue
            seen.add(record.identity)
            notes.append(record.as_dict())

    reference = format_reference(spans)
    context = _chapter_context(session, resolved, spans, verses)
    try:
        prompt = study_ask.build_prompt(
            reference=reference, verses=verses, notes=notes, question=payload.question, context=context
        )
    except study_ask.StudyAskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"reference": reference, "version": resolved, "edition": chosen, "verses": verses, "notes": notes,
            "context": context, "question": payload.question, "prompt": prompt, "sources": {}}


async def _with_sources(session: Session, ctx: dict, username: str) -> dict:
    """The study context with related Scripture, library and web sources added to its prompt.

    Best effort: a source that fails is left out, and the prompt without any of
    them (already checked by ``_study_context``) still stands.
    """
    sources = await study_sources.gather(
        session=session,
        version=ctx["version"],
        reference=ctx["reference"],
        question=ctx["question"],
        verses=ctx["verses"],
        notes=ctx["notes"],
        context=ctx["context"],
        user=username,
        gateway_url=GATEWAY_INTERNAL_URL,
        rag_url=RAG_SVC_URL,
        execution_url=EXECUTION_SVC_URL,
        internal_secret=INTERNAL_SECRET,
    )
    prompt = study_ask.build_prompt(
        reference=ctx["reference"], verses=ctx["verses"], notes=ctx["notes"], question=ctx["question"],
        context=ctx["context"], sources=sources,
    )
    return {**ctx, "prompt": prompt, "sources": sources}


def _source_counts(sources: dict) -> dict:
    return {
        "related_used": len(sources.get("related") or []),
        "library_used": len(sources.get("library") or []),
        "web_used": len(sources.get("web") or []),
    }


def _chapter_context(session: Session, version: str, spans, verses: list[dict]) -> list[dict]:
    """The rest of the passage's chapters, nearest verses first, in reading order.

    A verse read alone loses what comes before and after it; the answer is
    better for seeing the chapter, and it is still text the reader can open.
    """
    asked = {(v.get("osis"), v.get("chapter"), v.get("verse")) for v in verses}
    rows: list[dict] = []
    for span in spans:
        for chapter in range(span.chapter_start, span.resolved_chapter_end + 1):
            try:
                rows.extend(corpus.fetch_chapter(session, version, span.book, chapter))
            except ReferenceError:
                continue
    around = [r for r in rows if (r.get("osis"), r.get("chapter"), r.get("verse")) not in asked]
    if len(around) <= study_ask.MAX_CONTEXT_VERSES:
        return around

    def distance(row: dict) -> int:
        return min(
            abs(int(row["verse"]) - int(v["verse"])) + 1000 * abs(int(row["chapter"]) - int(v["chapter"]))
            for v in verses
        )

    keep = sorted(around, key=distance)[: study_ask.MAX_CONTEXT_VERSES]
    kept = {id(r) for r in keep}
    return [r for r in around if id(r) in kept]


async def _online_answer(*, reference: str, verses: list[dict], version: str, question: str,
                         depth: str) -> tuple[str, str] | None:
    """The gateway's online fallback for a question it refused because the local AI is offline.

    Only ``study_ask.online_payload`` is sent: the reference, the verses' public
    text, the translation, the question and the reading level. ``(answer, note)``
    or None, in which case the caller shows the offline sentence it already has.
    """
    payload = study_ask.online_payload(reference=reference, verses=verses, translation=version,
                                       question=question, depth=depth)
    return await study_ask.ask_online(payload, gateway_url=GATEWAY_INTERNAL_URL, internal_secret=INTERNAL_SECRET)


@app.post("/study/ask/stream")
async def study_ask_stream_route(
    payload: StudyAskPayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """The same grounded answer as ``/study/ask``, written as it arrives.

    NDJSON events: ``start`` (what the answer is built from), ``text``
    (a piece of the answer), then ``done`` (the whole answer and its reference
    chips) or ``error`` (the reason, never a partial answer passed off as whole).
    Mistakes in the request are still plain 400s before anything streams.
    """
    ctx = await _with_sources(session, _study_context(session, payload), username)
    _record_event(session, username, "assistant_ask", ref=ctx["reference"])
    edition_name = _edition_name(session, ctx["edition"], ctx["version"])

    async def events():
        head = {
            "type": "start",
            "reference": ctx["reference"],
            "version": ctx["version"],
            "edition": ctx["edition"],
            "edition_name": edition_name,
            "depth": payload.depth,
            "verses_used": len(ctx["verses"]),
            "notes_used": len(ctx["notes"]),
            **_source_counts(ctx["sources"]),
        }
        yield json.dumps(head) + "\n"
        parts: list[str] = []
        try:
            async for piece in study_ask.ask_stream(
                prompt=ctx["prompt"],
                user=username,
                gateway_url=GATEWAY_INTERNAL_URL,
                internal_secret=INTERNAL_SECRET,
                depth=payload.depth,
            ):
                parts.append(piece)
                yield json.dumps({"type": "text", "text": piece}) + "\n"
        except study_ask.StudyAskOffline as exc:
            online = None if parts else await _online_answer(
                reference=ctx["reference"], verses=ctx["verses"], version=ctx["version"],
                question=payload.question, depth=payload.depth,
            )
            if online is None:
                yield json.dumps({"type": "error", "detail": str(exc)}) + "\n"
                return
            answer, note = online
            yield json.dumps({"type": "text", "text": answer}) + "\n"
            yield json.dumps({"type": "done", "answer": answer, "references": study_ask.find_references(answer),
                              "online_note": note}) + "\n"
            return
        except study_ask.StudyAskUnavailable as exc:
            yield json.dumps({"type": "error", "detail": str(exc)}) + "\n"
            return
        answer = "".join(parts).strip()
        yield json.dumps({"type": "done", "answer": answer, "references": study_ask.find_references(answer)}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/study/ask")
async def study_ask_route(
    payload: StudyAskPayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Ask about the passage on screen, with that passage in front of the model.

    The reader's own question plus the verses they are reading, the rest of
    their chapter and whatever study notes are stored for those verses (the
    same passage and study Bible choices they made for the notes apply here).
    The model starts there and adds related passages, setting and how the
    passage has been understood, quoting only the text it was given.

    The reading event is recorded (``assistant_ask``) but never the question or
    the answer, because reading events are metadata only.
    """
    ctx = await _with_sources(session, _study_context(session, payload), username)
    reference, resolved, chosen, verses, notes, prompt = (
        ctx["reference"], ctx["version"], ctx["edition"], ctx["verses"], ctx["notes"], ctx["prompt"]
    )
    online_note = None
    try:
        answer = await study_ask.ask(
            prompt=prompt,
            user=username,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            depth=payload.depth,
        )
    except study_ask.StudyAskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study_ask.StudyAskOffline as exc:
        online = await _online_answer(reference=reference, verses=verses, version=resolved,
                                      question=payload.question, depth=payload.depth)
        if online is None:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        answer, online_note = online
    except study_ask.StudyAskUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    _record_event(session, username, "assistant_ask", ref=reference)
    return {
        "reference": reference,
        "version": resolved,
        "edition": chosen,
        "edition_name": _edition_name(session, chosen, resolved),
        "question": payload.question,
        "answer": answer,
        "depth": payload.depth,
        "references": study_ask.find_references(answer),
        "verses_used": len(verses),
        "notes_used": len(notes),
        **_source_counts(ctx["sources"]),
        "online_note": online_note,
    }


class SearchAskPayload(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    version: str | None = None
    #: A book, range or section (the search's in:), e.g. "nt" or "John".
    scope: str | None = Field(default=None, max_length=60)
    depth: str = Field(default="adult", pattern="^(child|teen|adult)$")


@app.post("/search/ask")
async def search_ask_route(
    payload: SearchAskPayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Ask a question of the whole Bible: search finds the verses, the model
    answers from them, and every reference in the answer is checked.

    Meaning search finds the verses; when it is not available (the verses are
    still being embedded, or the RAG service is down) word search does, and
    ``retrieval`` says which. References the answer names are kept only when
    they exist in the corpus, and each says whether it was among the verses the
    model was given.
    """
    resolved = _require_version(session, payload.version) if payload.version else _default_version(session)
    installed = [v["code"] for v in corpus.list_versions(session)]
    query = payload.question + (f" in:{payload.scope}" if payload.scope else "")
    retrieval = "meaning"
    try:
        found = await run_in_threadpool(
            verse_search.run, session, query, version=resolved, installed=installed, mode="meaning",
            limit=study_ask.SEARCH_ASK_VERSES, rag_url=RAG_SVC_URL, secret=INTERNAL_SECRET,
        )
    except verse_search.QueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except meaning_mod.MeaningUnavailable as exc:
        log.info("[Bible] ask falls back to word search: %s", exc)
        retrieval = "words"
        words = " ".join(meaning_mod.content_words(payload.question)) or payload.question
        try:
            found = verse_search.run(
                session, words + (f" in:{payload.scope}" if payload.scope else ""), version=resolved,
                installed=installed, mode="any", limit=study_ask.SEARCH_ASK_VERSES,
            )
        except verse_search.QueryError as exc2:
            raise HTTPException(status_code=400, detail=str(exc2)) from exc2
    verses = found["results"]
    online_note = None
    try:
        prompt = study_ask.build_search_prompt(question=payload.question, verses=verses, retrieval=retrieval)
        answer = await study_ask.ask(
            prompt=prompt,
            user=username,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            depth=payload.depth,
        )
    except study_ask.StudyAskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study_ask.StudyAskOffline as exc:
        online = await _online_answer(reference="", verses=verses, version=resolved,
                                      question=payload.question, depth=payload.depth)
        if online is None:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        answer, online_note = online
    except study_ask.StudyAskUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    given = {v["reference"] for v in verses}
    references = []
    for ref in study_ask.find_references(answer):
        try:
            exists = bool(corpus.fetch_passage(session, resolved, parse_reference(ref)))
        except Exception:
            exists = False
        if exists:
            references.append({"reference": ref, "in_results": ref in given})
    _record_event(session, username, "assistant_ask", ref="")
    return {
        "question": payload.question,
        "version": resolved,
        "depth": payload.depth,
        "retrieval": retrieval,
        "answer": answer,
        "verses": verses,
        "references": references,
        "online_note": online_note,
    }


def _edition_name(session: Session, edition: str, version: str) -> str:
    for entry in corpus.list_editions(session, version):
        if entry["code"] == edition:
            return str(entry["name"])
    return edition


def _no_notes_message(
    session: Session,
    version: str,
    edition: str,
    other: list[dict],
    cross_version: bool,
) -> str:
    if not cross_version and other:
        names = ", ".join(f"{entry['edition_name']} ({entry['version_name']})" for entry in other[:3])
        return (
            f"{_edition_name(session, edition, version)} has no notes for this passage, but "
            f"this install has study notes for {names}. Turn on 'notes from other "
            "translations' to read them here."
        )
    if cross_version:
        return (
            "No study notes are installed for this passage in any translation. "
            "A study Bible has to be added in Admin > Bible."
        )
    return (
        f"{_edition_name(session, edition, version)} has no study notes installed. "
        "Public-domain text carries none, so this is expected unless a study Bible "
        "was added in Admin > Bible."
    )


def _span_payload(span) -> dict:
    return {
        "book": span.book,
        "book_name": book_table.BOOK_BY_OSIS.get(span.book, {}).get("name", span.book),
        "chapter_start": span.chapter_start,
        "chapter_end": span.resolved_chapter_end,
        "verse_start": span.verse_start,
        "verse_end": span.verse_end,
        "whole_book": span.whole_book,
        "display": span.display(),
    }


# --- catechism/doctrine Q&A and sermon notes (docs/CATECHISM_DOCTRINE.md) ----


class DoctrineAskPayload(BaseModel):
    question: str = Field(..., min_length=1, max_length=2_000)
    #: Optional passage to read the question against; its verses are the only
    #: Scripture the answer may quote.
    ref: str | None = None
    version: str | None = None
    depth: str = Field(default="adult", pattern="^(child|teen|adult)$")


@app.get("/doctrine/docs")
def doctrine_docs(session: Session = Depends(get_session)):
    """Every stored catechism, creed and confession, with its items."""
    return {"documents": doctrine.list_documents(session)}


@app.post("/doctrine/ask")
async def doctrine_ask_route(
    payload: DoctrineAskPayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Ask what the church teaches, answered from stored doctrinal documents.

    The same guardrails as a study question: the model quotes only the stored
    entries and the passage's text, cites them as ``[slug label]`` markers,
    and every marker and Scripture reference is verified before the reader
    sees a chip. A marker that names no stored item comes back as
    ``unverified_citations`` instead of being served as fact.

    The reading event is recorded (``assistant_ask``) but never the question
    or the answer, because reading events are metadata only.
    """
    doctrine.ensure_bundled(session)
    items, skipped = doctrine.select_items(session, payload.question)
    verses: list[dict] = []
    reference = ""
    resolved = ""
    if payload.ref:
        resolved = _require_version(session, payload.version) if payload.version else _default_version(session)
        try:
            spans = parse_reference(payload.ref)
        except ReferenceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        verses = corpus.fetch_passage(session, resolved, spans)
        reference = format_reference(spans)

    online_note = None
    try:
        prompt = doctrine.build_prompt(
            question=payload.question, reference=reference, verses=verses, items=items
        )
        answer = await study_ask.ask(
            prompt=prompt,
            user=username,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            depth=payload.depth,
            system=doctrine.system_prompt(payload.depth),
        )
    except (study_ask.StudyAskError, doctrine.DoctrineError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study_ask.StudyAskOffline as exc:
        # The online fallback carries a passage and the question only, the
        # same shape as a study question, and only when a passage was asked
        # about: the gateway's bible-study body requires at least one verse.
        online = (
            await _online_answer(reference=reference, verses=verses, version=resolved,
                                 question=payload.question, depth=payload.depth)
            if verses else None
        )
        if online is None:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        answer, online_note = online
    except study_ask.StudyAskUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    citations, unverified = doctrine.resolve_citations(session, answer)
    check_version = resolved or _default_version(session)
    references: list[str] = []
    for ref in study_ask.find_references(answer):
        try:
            exists = bool(corpus.fetch_passage(session, check_version, parse_reference(ref)))
        except Exception:
            exists = False
        if exists:
            references.append(ref)
    _record_event(session, username, "assistant_ask", ref=reference)
    return {
        "question": payload.question,
        "reference": reference,
        "version": resolved,
        "depth": payload.depth,
        "answer": answer,
        "citations": citations,
        "unverified_citations": unverified,
        "scripture_references": references,
        "verses_used": len(verses),
        **doctrine.summarize_selection(items, skipped),
        "online_note": online_note,
    }


@app.post("/admin/doctrine/import")
async def admin_doctrine_import(
    request: Request,
    session: Session = Depends(get_session),
):
    """Install doctrinal documents from a JSON body (see docs/CATECHISM_DOCTRINE.md).

    The whole body is validated before one row is written, so a document with
    a bad item leaves the store exactly as it was. A slug that exists is
    replaced wholesale -- re-import is the only way items change.
    """
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail="The body must be JSON: {\"documents\": [...]}."
        ) from exc
    try:
        documents = doctrine.validate_payload(body)
    except doctrine.DoctrineDataError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    imported = [doctrine.import_document(session, document, source="admin") for document in documents]
    return {"imported": imported}


# --- sermon notes ------------------------------------------------------------


class SermonNoteCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=sermon_notes_mod.MAX_TITLE_CHARACTERS)
    speaker: str = Field(default="", max_length=sermon_notes_mod.MAX_SPEAKER_CHARACTERS)
    delivered_on: str = Field(default="", max_length=10)
    reference: str = Field(default="", max_length=sermon_notes_mod.MAX_REFERENCE_CHARACTERS)
    text: str = Field(default="", max_length=sermon_notes_mod.MAX_NOTE_CHARACTERS)


class SermonNoteUpdate(BaseModel):
    #: Every field optional; a field left out is left as it is, so a small
    #: edit never wipes the note it did not mention.
    title: str | None = Field(default=None, min_length=1, max_length=sermon_notes_mod.MAX_TITLE_CHARACTERS)
    speaker: str | None = Field(default=None, max_length=sermon_notes_mod.MAX_SPEAKER_CHARACTERS)
    delivered_on: str | None = Field(default=None, max_length=10)
    reference: str | None = Field(default=None, max_length=sermon_notes_mod.MAX_REFERENCE_CHARACTERS)
    text: str | None = Field(default=None, max_length=sermon_notes_mod.MAX_NOTE_CHARACTERS)


def _require_note(session: Session, note_id: int, username: str) -> SermonNote:
    note = session.get(SermonNote, note_id)
    if note is None or note.username != username:
        # Another member's note does not exist here, and that is all the
        # caller learns: 404 either way, never a leak of what they have.
        raise HTTPException(status_code=404, detail="No such sermon note.")
    return note


def _clean_delivered_on(value: str) -> str:
    if not value:
        return ""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="delivered_on must be an ISO date (YYYY-MM-DD) or empty."
        ) from exc


def _note_summary(note: SermonNote) -> dict:
    return {
        "id": note.id,
        "title": note.title,
        "speaker": note.speaker,
        "delivered_on": note.delivered_on,
        "reference": note.reference,
        "has_text": bool(note.text.strip()),
        "has_outline": bool(note.outline.strip()),
        "updated_at": note.updated_at,
    }


def _note_full(note: SermonNote) -> dict:
    return {
        **_note_summary(note),
        "text": note.text,
        "outline": note.outline,
        "created_at": note.created_at,
    }


@app.get("/sermon-notes")
def sermon_notes_list(username: str = Query(...), session: Session = Depends(get_session)):
    """The caller's own sermon notes, newest first, without the heavy bodies."""
    rows = session.exec(
        select(SermonNote).where(SermonNote.username == username)  # type: ignore[arg-type]
        .order_by(SermonNote.updated_at.desc())  # type: ignore[arg-type]
    ).all()
    return {"notes": [_note_summary(note) for note in rows]}


@app.post("/sermon-notes")
def sermon_note_create(
    payload: SermonNoteCreate,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Keep one sermon note, owned by the caller."""
    note = SermonNote(
        username=username,
        title=payload.title.strip(),
        speaker=payload.speaker.strip(),
        delivered_on=_clean_delivered_on(payload.delivered_on),
        reference=payload.reference.strip(),
        text=payload.text,
    )
    session.add(note)
    session.commit()
    session.refresh(note)
    return _note_full(note)


@app.get("/sermon-notes/{note_id}")
def sermon_note_read(
    note_id: int,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """One sermon note in full, its owner only."""
    return _note_full(_require_note(session, note_id, username))


@app.put("/sermon-notes/{note_id}")
def sermon_note_update(
    note_id: int,
    payload: SermonNoteUpdate,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Edit a sermon note. Fields left out stay exactly as they were."""
    note = _require_note(session, note_id, username)
    changes = payload.model_dump(exclude_unset=True)
    if "title" in changes:
        note.title = changes["title"].strip()
    if "speaker" in changes:
        note.speaker = changes["speaker"].strip()
    if "delivered_on" in changes:
        note.delivered_on = _clean_delivered_on(changes["delivered_on"])
    if "reference" in changes:
        note.reference = changes["reference"].strip()
    if "text" in changes:
        note.text = changes["text"]
    note.updated_at = utcnow()
    session.add(note)
    session.commit()
    session.refresh(note)
    return _note_full(note)


@app.delete("/sermon-notes/{note_id}")
def sermon_note_delete(
    note_id: int,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Delete a sermon note, its owner only."""
    note = _require_note(session, note_id, username)
    session.delete(note)
    session.commit()
    return {"ok": True}


# --- household prayer requests & answered history ---------------------------------

class PrayerCreate(BaseModel):
    """Post a new prayer request."""
    body: str = Field(..., min_length=1, max_length=prayers.MAX_PRAYER_CHARACTERS)
    kind: str = Field(default="request", pattern="^(request|praise|thanksgiving)$")


class PrayerAnswer(BaseModel):
    """Mark a prayer as answered with a testimony note."""
    note: str = Field(default="", max_length=prayers.MAX_ANSWER_CHARACTERS)


async def _require_prayer(session: Session, prayer_id: int, viewer: str) -> PrayerRequest:
    """Fetch a prayer the viewer may read, or raise 404."""
    row = session.get(PrayerRequest, prayer_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such prayer request.")
    if row.username != viewer and await _consent(row.username, viewer, "bible") is not True:
        raise HTTPException(status_code=404, detail="No such prayer request.")
    return row


@app.post("/prayers")
async def prayer_create(
    payload: PrayerCreate,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Post a prayer request. Visible to family members who share Bible activity."""
    try:
        body = prayers.clean_body(payload.body)
    except prayers.PrayerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row = PrayerRequest(username=username, body=body)
    session.add(row)
    session.commit()
    session.refresh(row)
    _record_event(session, username, "prayer_created", ref=row.body[:120], value=1)
    await _notify_send(
        _notice(
            username,
            prayers.PRAYER_NOTICE_CATEGORY,
            prayers.request_title(username),
            row.body,
            link=_link("bible", tab="prayer", prayer=str(row.id)),
            actions=[_view_action(_link("bible", tab="prayer", prayer=str(row.id)), "Open")],
            kind="prayer",
        ),
        telemetry=TELEMETRY_SVC_URL,
        secret=INTERNAL_SECRET,
    )
    return prayers.prayer_view(row, taps=0, tapped_by_me=False)


@app.get("/prayers")
async def prayer_list(
    viewer: str = Query(...),
    answered: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
):
    """Prayer requests the viewer may read, newest first."""
    stmt = select(PrayerRequest).order_by(PrayerRequest.created_at.desc(), PrayerRequest.id.desc())
    if answered is not None:
        stmt = stmt.where(PrayerRequest.answered == answered)
    rows = list(session.exec(stmt))
    visible: list[PrayerRequest] = []
    for row in rows:
        if row.username != viewer and await _consent(row.username, viewer, "bible") is not True:
            continue
        visible.append(row)
    page = visible[offset : offset + limit]
    out = []
    for row in page:
        taps = session.exec(
            select(func.count(PrayerTap.id)).where(PrayerTap.prayer_id == row.id)
        ).one()
        tapped = session.exec(
            select(PrayerTap).where(
                PrayerTap.prayer_id == row.id, PrayerTap.username == viewer
            )
        ).first()
        out.append(prayers.prayer_view(row, taps=taps, tapped_by_me=bool(tapped)))
    return {"prayers": out, "count": len(out)}


@app.get("/prayers/answered")
async def prayer_answered_history(
    viewer: str = Query(...),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
):
    """Answered prayers the viewer may read, newest answer first."""
    stmt = (
        select(PrayerRequest)
        .where(PrayerRequest.answered == True)  # noqa: E712
        .order_by(PrayerRequest.answered_at.desc(), PrayerRequest.id.desc())
    )
    rows = list(session.exec(stmt))
    visible: list[PrayerRequest] = []
    for row in rows:
        if row.username != viewer and await _consent(row.username, viewer, "bible") is not True:
            continue
        visible.append(row)
    page = visible[offset : offset + limit]
    out = []
    for row in page:
        taps = session.exec(
            select(func.count(PrayerTap.id)).where(PrayerTap.prayer_id == row.id)
        ).one()
        tapped = session.exec(
            select(PrayerTap).where(
                PrayerTap.prayer_id == row.id, PrayerTap.username == viewer
            )
        ).first()
        out.append(prayers.prayer_view(row, taps=taps, tapped_by_me=bool(tapped)))
    return {"prayers": out, "count": len(out)}


@app.get("/prayers/{prayer_id}")
async def prayer_read(
    prayer_id: int,
    viewer: str = Query(...),
    session: Session = Depends(get_session),
):
    """One prayer request with its tap count and the viewer's own tap."""
    row = await _require_prayer(session, prayer_id, viewer)
    taps = session.exec(
        select(func.count(PrayerTap.id)).where(PrayerTap.prayer_id == row.id)
    ).one()
    tapped = session.exec(
        select(PrayerTap).where(
            PrayerTap.prayer_id == row.id, PrayerTap.username == viewer
        )
    ).first()
    return prayers.prayer_view(row, taps=taps, tapped_by_me=bool(tapped))


@app.post("/prayers/{prayer_id}/answer")
async def prayer_answer(
    prayer_id: int,
    payload: PrayerAnswer,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Mark a prayer as answered (poster only)."""
    row = session.get(PrayerRequest, prayer_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such prayer request.")
    if row.username != username:
        raise HTTPException(status_code=403, detail="Only the poster may answer their own prayer.")
    if row.answered:
        raise HTTPException(status_code=400, detail="This prayer is already answered.")
    try:
        note = prayers.clean_answer(payload.note)
    except prayers.PrayerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row.answered = True
    row.answered_at = utcnow()
    row.answered_by = username
    row.answered_note = note
    session.add(row)
    session.commit()
    session.refresh(row)
    _record_event(session, username, "prayer_answered", ref=row.body[:120], value=1)
    await _notify_send(
        _notice(
            username,
            prayers.PRAYER_NOTICE_CATEGORY,
            prayers.answered_title(username),
            row.body + ("\n\n" + note if note else ""),
            link=_link("bible", tab="prayer", prayer=str(row.id)),
            actions=[_view_action(_link("bible", tab="prayer", prayer=str(row.id)), "Open")],
            kind="prayer",
        ),
        telemetry=TELEMETRY_SVC_URL,
        secret=INTERNAL_SECRET,
    )
    taps = session.exec(
        select(func.count(PrayerTap.id)).where(PrayerTap.prayer_id == row.id)
    ).one()
    tapped = session.exec(
        select(PrayerTap).where(
            PrayerTap.prayer_id == row.id, PrayerTap.username == username
        )
    ).first()
    return prayers.prayer_view(row, taps=taps, tapped_by_me=bool(tapped))


@app.post("/prayers/{prayer_id}/tap")
async def prayer_tap(
    prayer_id: int,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Tap 'praying' on a request (idempotent). Only on a prayer the user may read."""
    row = await _require_prayer(session, prayer_id, username)
    existing = session.exec(
        select(PrayerTap).where(
            PrayerTap.prayer_id == row.id, PrayerTap.username == username
        )
    ).first()
    if existing is None:
        session.add(PrayerTap(prayer_id=row.id, username=username))
        session.commit()
        _record_event(session, username, "prayer_tap", ref=str(row.id), value=1)
    taps = session.exec(
        select(func.count(PrayerTap.id)).where(PrayerTap.prayer_id == row.id)
    ).one()
    return {"prayer_id": row.id, "taps": taps, "tapped_by_me": True}


@app.delete("/prayers/{prayer_id}/tap")
async def prayer_untap(
    prayer_id: int,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Remove a 'praying' tap."""
    row = await _require_prayer(session, prayer_id, username)
    tap = session.exec(
        select(PrayerTap).where(
            PrayerTap.prayer_id == row.id, PrayerTap.username == username
        )
    ).first()
    if tap is not None:
        session.delete(tap)
        session.commit()
    taps = session.exec(
        select(func.count(PrayerTap.id)).where(PrayerTap.prayer_id == row.id)
    ).one()
    return {"prayer_id": row.id, "taps": taps, "tapped_by_me": False}


@app.post("/sermon-notes/{note_id}/outline")
async def sermon_note_outline(
    note_id: int,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Turn a note into a preaching/reading outline with the local model.

    The note is private text, so it never leaves the machine: there is no
    cloud-fallback path here on purpose. The outline comes back from the
    model, is stored on the note and returned; a note with no text yet is a
    400, not an invented outline.
    """
    note = _require_note(session, note_id, username)
    try:
        prompt = sermon_notes_mod.build_outline_prompt(
            title=note.title, speaker=note.speaker, delivered_on=note.delivered_on,
            reference=note.reference, text=note.text,
        )
        outline = await study_ask.ask(
            prompt=prompt,
            user=username,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            system=sermon_notes_mod.OUTLINE_SYSTEM,
            timeout=sermon_notes_mod.OUTLINE_TIMEOUT,
        )
    except study_ask.StudyAskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study_ask.StudyAskUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    note.outline = outline
    note.updated_at = utcnow()
    session.add(note)
    session.commit()
    _record_event(session, username, "sermon_outline", ref=note.reference)
    return {"id": note.id, "outline": outline, "references": study_ask.find_references(outline)}


@app.get("/voices")
async def voices():
    """The voices the speech engine offers, so the reader can pick one.

    ``list_voices`` in the engine answers without touching the model files, so
    this succeeds even when narration cannot. That difference is deliberate: the
    reader should be able to see that voices exist before pressing Play and
    discovering they are not installed.
    """
    if not EXECUTION_SVC_URL:
        raise HTTPException(
            status_code=503,
            detail=(
                "The execution service is not configured, so Scripture cannot be read "
                "aloud. Set EXECUTION_SVC_URL (compose) or execution_svc_url (Identity "
                "global setting) and restart the bible service."
            ),
        )
    try:
        async with aiohttp.ClientSession() as client, client.get(
            f"{EXECUTION_SVC_URL}/execute/tts/voices",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=10.0),
        ) as resp:
            raw = await resp.text()
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"The speech engine could not be reached: {exc}"
        ) from exc
    if resp.status >= 400:
        raise HTTPException(status_code=503, detail=f"The speech engine returned HTTP {resp.status}.")
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as parse_error:
        raise HTTPException(
            status_code=503,
            detail=f"The speech engine returned something that is not JSON: {raw[:200]}",
        ) from parse_error
    voices_list = payload.get("voices") if isinstance(payload, dict) else None
    if not isinstance(voices_list, list):
        raise HTTPException(status_code=503, detail="The speech engine returned an unexpected response.")
    return {"voices": [str(v) for v in voices_list], "count": len(voices_list)}


@app.get("/narration")
async def narration(
    ref: str = Query(..., description="Human reference, e.g. 'John 3:16' or 'Ps 23'"),
    version: str | None = Query(default=None),
    voice: str | None = Query(default=None, description="Voice id from /voices"),
    session: Session = Depends(get_session),
):
    """Narrate a passage, or say clearly why it cannot be narrated.

    Only passages are accepted: the script is built from the imported text, so
    this endpoint cannot be used to make the server say arbitrary words. Audio is
    cached per translation, reference and voice, so the second play is instant.
    """
    resolved = _require_version(session, version) if version else _default_version(session)
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reference = format_reference(spans)
    try:
        return await narration_mod.narrate(
            session,
            version=resolved,
            spans=spans,
            reference=reference,
            voice=voice,
            execution_url=EXECUTION_SVC_URL,
            internal_secret=INTERNAL_SECRET,
        )
    except narration_mod.NarrationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except narration_mod.NarrationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/narration/plan")
async def narration_plan(
    ref: str = Query(..., description="Human reference, e.g. 'John 3:16' or 'Ps 23'"),
    version: str | None = Query(default=None),
    voice: str | None = Query(default=None, description="Voice id from /voices"),
    session: Session = Depends(get_session),
):
    """How a passage will be spoken: how many pieces, and which are already cached.

    The reader's client asks this before it plays anything, so it can start the
    first piece immediately and fetch the rest while the reader is listening.
    Nothing is synthesised to answer it, so asking costs nothing.
    """
    resolved = _require_version(session, version) if version else _default_version(session)
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reference = format_reference(spans)
    try:
        return narration_mod.plan(
            session,
            version=resolved,
            spans=spans,
            reference=reference,
            voice=voice,
        )
    except narration_mod.NarrationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/narration/chunk")
async def narration_chunk(
    ref: str = Query(..., description="Human reference, e.g. 'John 3:16' or 'Ps 23'"),
    index: int = Query(..., ge=0, description="Which piece, from /narration/plan"),
    version: str | None = Query(default=None),
    voice: str | None = Query(default=None, description="Voice id from /voices"),
    session: Session = Depends(get_session),
):
    """Speak one piece of a passage, or serve it if it has been spoken before.

    A piece is small enough that sound starts while the next is still being
    rendered, and it is cached on its own, so a verse played after its chapter
    is already spoken costs nothing to speak again.
    """
    resolved = _require_version(session, version) if version else _default_version(session)
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reference = format_reference(spans)
    try:
        return await narration_mod.narrate_chunk(
            session,
            version=resolved,
            spans=spans,
            reference=reference,
            voice=voice,
            index=index,
            execution_url=EXECUTION_SVC_URL,
            internal_secret=INTERNAL_SECRET,
        )
    except narration_mod.NarrationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except narration_mod.NarrationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/search")
def search(
    q: str = Query(..., min_length=2, max_length=500),
    version: str | None = Query(default=None),
    book: str | None = Query(default=None),
    match: str = Query(default="all", pattern="^(all|any|exact|meaning)$"),
    sort: str | None = Query(default=None, pattern="^(rank|canon)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    username: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """Search the Bible. ``q`` is the search box's text and may carry filters
    (``in:John``, ``ver:all``, ``G26``, ``has:note``); see ``services/bible/search``."""
    resolved = _require_version(session, version) if version else _default_version(session)
    installed = [v["code"] for v in corpus.list_versions(session)]
    try:
        body = verse_search.run(
            session, q, version=resolved, installed=installed, mode=match, sort=sort,
            limit=limit, offset=offset, book=book, username=username,
            rag_url=RAG_SVC_URL, secret=INTERNAL_SECRET,
        )
    except verse_search.QueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except meaning_mod.MeaningUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    body["query"] = q
    body["version"] = resolved
    return body


@app.get("/verse-of-day")
def verse_of_day(
    day: str | None = Query(default=None, description="ISO date; defaults to today"),
    version: str | None = Query(default=None),
    scope: str = Query(default="all", pattern="^(all|ot|nt)$"),
    session: Session = Depends(get_session),
):
    """The verse the dashboard widget and the Android home screen both show.

    Deterministic by date + version, so the two surfaces cannot disagree.
    """
    when = _parse_day(day)
    resolved_version = _require_version(session, version) if version else None
    try:
        verse = votd.pick(session, day=when, version=resolved_version, scope=scope)
    except LookupError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # The card can show a stored note immediately; a missing one is generated
    # on demand (or by the daily loop) rather than making this read wait.
    verse["context"] = verse_context.cached_payload(session, verse)
    return verse


class VerseContextPayload(BaseModel):
    """Which Verse of the Day's context to read or write."""

    day: str | None = None
    version: str | None = None
    scope: str = Field(default="all", pattern="^(all|ot|nt)$")
    refresh: bool = False


@app.post("/verse-of-day/context")
async def verse_of_day_context(
    payload: VerseContextPayload,
    session: Session = Depends(get_session),
):
    """Jarvis's context note for the Verse of the Day.

    The note is cached per translation and verse, so pressing Get context on a
    verse that has been explained before returns the stored answer without
    calling the model. ``refresh`` asks for a new one; the old note stays in
    place until the new answer has arrived.
    """
    when = _parse_day(payload.day)
    resolved_version = _require_version(session, payload.version) if payload.version else None
    try:
        verse = votd.pick(session, day=when, version=resolved_version, scope=payload.scope)
    except LookupError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        row = await verse_context.ensure(
            session,
            verse,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            refresh=payload.refresh,
        )
    except study_ask.StudyAskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except study_ask.StudyAskUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    note = verse_context.payload(row)
    verse["context"] = note
    return {"verse": verse, "context": note}


def _parse_day(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{raw!r} is not an ISO date (YYYY-MM-DD).") from exc


# devotionals


@app.get("/devotional")
def devotional(
    day: str | None = Query(default=None, description="ISO date; defaults to today"),
    work: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """Today's devotional, from the highest-priority configured source.

    Sources are a plugin list (see ``services/bible/devotionals``): BLB first
    (link-out to their daily devotionals), then a local directory of markdown
    files. A source that is not configured or that fails is reported in
    ``skipped`` with the setting to fix -- never a silent blank.
    """
    when = _parse_day(day)
    if work and work.startswith("book:"):
        try:
            book_id = int(work.split(":", 1)[1])
        except ValueError:
            raise HTTPException(status_code=400, detail="Book work ids look like book:12") from None
        entry = book_import.devotional_for_day(session, book_id, _doy(when or date.today()))
        if entry:
            return {"source": "library", "entry": entry, "stored": True}
    stored = _stored_devotional(session, when or date.today(), work)
    if stored:
        return {"source": "library", "entry": stored, "stored": True}
    return devotional_registry.daily(day=when, work=work)


def _stored_devotional(session: Session, when: date, work: str | None) -> dict | None:
    stmt = select(Devotional).where(Devotional.day_of_year == _doy(when))
    rows = list(session.exec(stmt))
    if work:
        rows = [r for r in rows if r.work == work]
    if not rows:
        return None
    row = sorted(rows, key=lambda r: (r.source != "library", r.source))[0]
    return {
        "source": row.source,
        "work": row.work,
        "title": row.title,
        "reference": row.reference,
        "text": row.text,
        "kind": row.kind,
        "url": row.url,
        "day_of_year": row.day_of_year,
    }


def _doy(when: date) -> int:
    return devotional_registry.day_of_year(when)


@app.get("/devotional/sources")
def devotional_sources():
    return {"sources": devotional_registry.describe_sources()}


# seasonal rhythms


class SeasonResponse(BaseModel):
    date: str
    season: str
    season_name: str
    seasonal_plan: str | None = None
    plan: dict | None = None
    day_of_season: int | None = None
    is_lords_day: bool
    lords_day_suggestion: dict | None = None
    announcement: dict | None = None


@app.get("/season", response_model=SeasonResponse)
def season(
    day: str | None = Query(default=None, description="ISO date; defaults to today"),
    session: Session = Depends(get_session),
):
    """The current liturgical season and any associated seasonal reading plan.

    Deterministic by date: the same date always yields the same season and plan.
    Includes Lord's Day quiet-hours suggestion on Sundays and seasonal transition
    announcements (Advent begins, Christmas, Ash Wednesday, Easter, Pentecost).
    """
    when = _parse_day(day) or date.today()
    season_name = calendar.get_liturgical_season(when)
    seasonal_plan = calendar.seasonal_plan_for_date(when)
    day_of_season = calendar.days_into_season(when) if seasonal_plan else None
    is_lords_day = calendar.is_lords_day(when)
    lords_day_suggestion = calendar.lords_day_quiet_hours_suggestion(when) if is_lords_day else None
    announcement = calendar.seasonal_announcement_for_date(when)

    # If there's a seasonal plan, include its metadata
    plan_meta = None
    if seasonal_plan:
        try:
            plan = plans.find(seasonal_plan)
            plan_meta = {"id": plan["id"], "name": plan["name"], "days": plan["days"], "blurb": plan["blurb"]}
        except plans.PlanError:
            pass

    return {
        "date": when.isoformat(),
        "season": season_name,
        "season_name": season_name.replace("_", " ").title(),
        "seasonal_plan": seasonal_plan,
        "plan": plan_meta,
        "day_of_season": day_of_season,
        "is_lords_day": is_lords_day,
        "lords_day_suggestion": lords_day_suggestion,
        "announcement": announcement,
    }


@app.get("/season/plan")
def season_plan(
    day: str | None = Query(default=None, description="ISO date; defaults to today"),
    session: Session = Depends(get_session),
):
    """The seasonal reading plan for today, if in Advent or Lent.

    Returns the plan's day readings with progress info, or 404 if not in a
    seasonal plan period.
    """
    when = _parse_day(day) or date.today()
    seasonal_plan = calendar.seasonal_plan_for_date(when)
    if not seasonal_plan:
        raise HTTPException(status_code=404, detail="No seasonal plan for this date.")

    day_of_season = calendar.days_into_season(when)
    if not day_of_season or day_of_season < 1:
        raise HTTPException(status_code=404, detail="Seasonal plan day not determined.")

    try:
        readings = plans.day_readings(seasonal_plan, day_of_season)
    except plans.PlanError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    plan = plans.find(seasonal_plan)
    return {
        "plan_id": seasonal_plan,
        "plan_name": plan["name"],
        "day": day_of_season,
        "total_days": plan["days"],
        "readings": readings,
        "date": when.isoformat(),
        "season": calendar.get_liturgical_season(when),
    }


@app.get("/lords-day")
def lords_day(
    day: str | None = Query(default=None, description="ISO date; defaults to today"),
):
    """Lord's Day (Sunday) quiet-hours suggestion.

    Returns a suggestion for worship and rest windows on Sundays, with a
    Scripture focus. Returns 404 for non-Sunday dates.
    """
    when = _parse_day(day) or date.today()
    suggestion = calendar.lords_day_quiet_hours_suggestion(when)
    if not suggestion:
        raise HTTPException(status_code=404, detail="Not a Lord's Day (Sunday).")
    return suggestion


@app.get("/calendar")
def liturgical_calendar(
    day: str | None = Query(default=None, description="ISO date; defaults to today"),
    days: int = Query(default=30, ge=0, le=366, description="How many days ahead to include"),
    limit: int = Query(default=10, ge=0, le=50, description="Maximum upcoming observances to return"),
):
    """Liturgical calendar awareness: current season plus upcoming observances.

    Deterministic and stateless. Helps clients surface "what's coming up" in
    the church year without storing any user data.
    """
    when = _parse_day(day) or date.today()
    return calendar.liturgical_calendar(when, days=days, limit=limit)


# counselor / pastor referral directory (privacy-respecting)


@app.get("/referrals")
def list_referrals(
    q: str = Query(default="", description="Optional search text (matched locally; not stored)"),
    category: str = Query(default="", description="Optional category id filter"),
):
    """Curated counselor/pastor referral directory.

    Privacy-respecting: read-only public/professional resources, no user
    identity accepted, no query logging, no personal data stored.
    """
    try:
        return referrals.describe_directory(q=q, category=category)
    except referrals.ReferralError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/referrals/{referral_id}")
def get_referral(referral_id: str):
    """A single referral directory entry by id."""
    try:
        entry = referrals.get_entry(referral_id)
    except referrals.ReferralError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not entry:
        raise HTTPException(status_code=404, detail="Referral entry not found.")
    return {
        "disclaimer": referrals.DISCLAIMER,
        "crisis_note": referrals.CRISIS_NOTE,
        "privacy": {
            "no_user_tracking": True,
            "no_query_logging": True,
            "no_personal_data_stored": True,
            "directory_scope": "curated public/professional referral resources only",
        },
        "entry": entry,
    }


# reading state


class MarkPayload(BaseModel):
    version_code: str = ""
    ref: str
    kind: str = Field(default="highlight", pattern="^(highlight|bookmark|note)$")
    color: str = ""
    note_path: str = ""
    note_preview: str = ""


@app.get("/marks")
def list_marks(
    username: str = Query(...),
    osis: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    stmt = select(VerseMark).where(VerseMark.username == username)
    rows = list(session.exec(stmt))
    if osis:
        rows = [r for r in rows if r.osis == osis]
    return {"marks": [_mark_payload(m) for m in _sorted_marks(rows)]}


def _sorted_marks(rows: list[VerseMark]) -> list[VerseMark]:
    order = book_table.BOOK_ORDER
    return sorted(rows, key=lambda m: (order.get(m.osis, 999), m.chapter, m.verse_start))


def _mark_payload(m: VerseMark) -> dict:
    return {
        "id": m.id,
        "version_code": m.version_code,
        "osis": m.osis,
        "book_name": book_table.BOOK_BY_OSIS.get(m.osis, {}).get("name", m.osis),
        "chapter": m.chapter,
        "verse_start": m.verse_start,
        "verse_end": m.verse_end,
        "kind": m.kind,
        "color": m.color,
        "note_path": m.note_path,
        "note_preview": m.note_preview,
        "created_at": m.created_at.isoformat() if m.created_at else None,
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
    }


@app.put("/marks")
def put_mark(
    payload: MarkPayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Create or update the mark covering a reference.

    Idempotent on (username, osis, chapter, verse_start, kind) so double-tapping
    a verse in the reader does not stack two highlights. ``note`` is a kind of
    its own: a reader may write a note about a verse without wanting it
    highlighted, and the reader needs to know which verses have one so it can
    mark them. The note itself lives in Nextcloud; this row is the index.
    """
    spans = _require_one_span(payload.ref)
    span = spans[0]
    stmt = select(VerseMark).where(
        VerseMark.username == username,
        VerseMark.osis == span.book,
        VerseMark.chapter == span.chapter_start,
        VerseMark.verse_start == span.verse_start,
        VerseMark.kind == payload.kind,
    )
    existing = session.exec(stmt).first()
    now = utcnow()
    if existing is None:
        existing = VerseMark(
            username=username,
            version_code=payload.version_code,
            osis=span.book,
            chapter=span.chapter_start,
            verse_start=span.verse_start,
            verse_end=span.verse_end,
            kind=payload.kind,
            color=payload.color,
            note_path=payload.note_path,
            note_preview=payload.note_preview,
        )
        session.add(existing)
    else:
        existing.verse_end = span.verse_end
        existing.color = payload.color or existing.color
        existing.note_path = payload.note_path or existing.note_path
        existing.note_preview = payload.note_preview or existing.note_preview
        existing.version_code = payload.version_code or existing.version_code
        existing.updated_at = now
    session.commit()
    session.refresh(existing)
    _record_event(session, username, "mark_created", ref=payload.ref, value=1)
    return {"mark": _mark_payload(existing)}


@app.delete("/marks/{mark_id}")
def delete_mark(mark_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    mark = session.get(VerseMark, mark_id)
    if mark is None or mark.username != username:
        raise HTTPException(status_code=404, detail="No such mark for this user.")
    session.delete(mark)
    session.commit()
    return {"deleted": mark_id}


def _require_one_span(ref: str):
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if len(spans) != 1:
        raise HTTPException(
            status_code=400,
            detail=f"A mark covers one passage; {ref!r} is {len(spans)} passages.",
        )
    if spans[0].whole_book or spans[0].verse_end is None:
        raise HTTPException(
            status_code=400,
            detail=f"Mark a chapter or a verse range, not a whole book or chapter ({ref!r}).",
        )
    return spans


class StatePayload(BaseModel):
    book: str | None = None
    chapter: int | None = Field(default=None, ge=1)
    verse: int | None = Field(default=None, ge=1)
    # How far into the verse the reader's top edge was when they stopped (0..1).
    verse_fraction: float | None = Field(default=None, ge=0, le=1)
    default_version: str | None = None
    default_edition: str | None = None
    favorite_version: str | None = None
    compare_version: str | None = None
    cross_version_notes: bool | None = None
    show_notes: bool | None = None
    font_scale: float | None = Field(default=None, ge=0.6, le=2.5)
    line_height: float | None = Field(default=None, ge=1.0, le=3.0)
    theme: str | None = Field(default=None, pattern="^(serif|sans)$")
    page: str | None = Field(default=None, pattern="^(dark|sepia|light)$")
    reminder_time: str | None = Field(default=None, pattern="^$|^([01][0-9]|2[0-3]):[0-5][0-9]$")
    # Whether reengagement nudges may be sent to this reader. Defaults on; the
    # reader (or the reminder time they set) may turn it off.
    reengage: bool | None = None
    read_aloud_voice: str | None = None
    split_view: str | None = Field(default=None, pattern="^(compare|parallel)$")
    layout: str | None = Field(default=None, pattern="^(flow|verses)$")
    devotional_work: str | None = None
    # Reading plan context for deep linking
    plan_id: str | None = None
    plan_day: int | None = Field(default=None, ge=1)
    # Imported study book context for deep linking
    study_book_id: int | None = Field(default=None, ge=1)
    study_section_ordinal: int | None = Field(default=None, ge=1)
    study_scroll_fraction: float | None = Field(default=None, ge=0, le=1)
    quiz_nudges: bool | None = None


@app.get("/state")
def get_state(username: str = Query(...), session: Session = Depends(get_session)):
    state = session.get(UserBibleState, username)
    if state is None:
        return {"username": username, "position": None, "preferences": _default_preferences(session)}
    return {"username": username, "position": _state_position(state), "preferences": _preferences(state)}


def _state_position(state: UserBibleState) -> dict | None:
    if not state.last_book and state.last_study_book_id == 0:
        return None
    pos = {}
    if state.last_book:
        try:
            name = book_table.book(state.last_book)["name"]
        except (KeyError, ValueError, TypeError):
            name = state.last_book
        pos.update({
            "book": state.last_book,
            "chapter": state.last_chapter,
            "verse": state.last_verse,
            "fraction": state.last_verse_fraction,
            # "John 3", for places that show where reading left off (the widget).
            "label": f"{name} {state.last_chapter}" if state.last_chapter else name,
        })
    if state.last_plan_id:
        pos["plan_id"] = state.last_plan_id
        pos["plan_day"] = state.last_plan_day
    if state.last_study_book_id:
        pos["study_book_id"] = state.last_study_book_id
        pos["study_section_ordinal"] = state.last_study_section_ordinal
        pos["study_scroll_fraction"] = state.last_study_scroll_fraction
    return pos


def _default_preferences(session: Session) -> dict:
    version = _default_version(session)
    return {
        "default_version": version,
        "default_edition": corpus.default_edition(session, version),
        "favorite_version": "",
        "compare_version": "",
        "cross_version_notes": False,
        "show_notes": False,
        "font_scale": 1.0,
        "line_height": 1.6,
        "theme": "serif",
        "page": "dark",
        "reminder_time": "",
        "reengage": True,
        "read_aloud_voice": "",
        "split_view": "compare",
        "layout": "flow",
        "devotional_work": "",
        "plan_id": "",
        "plan_day": 0,
        "study_book_id": 0,
        "study_section_ordinal": 0,
        "study_scroll_fraction": 0.0,
        "quiz_nudges": True,
    }


def _preferences(state: UserBibleState) -> dict:
    return {
        "default_version": state.default_version,
        "default_edition": state.default_edition,
        "favorite_version": state.favorite_version,
        "compare_version": state.compare_version,
        "cross_version_notes": state.cross_version_notes,
        "show_notes": state.show_notes,
        "font_scale": state.font_scale,
        "line_height": state.line_height,
        "theme": state.theme,
        "page": state.page,
        "reminder_time": state.reminder_time,
        "reengage": state.reengage,
        "read_aloud_voice": state.read_aloud_voice,
        "split_view": state.split_view,
        "layout": state.layout,
        "devotional_work": state.devotional_work,
        "plan_id": state.last_plan_id,
        "plan_day": state.last_plan_day,
        "study_book_id": state.last_study_book_id,
        "study_section_ordinal": state.last_study_section_ordinal,
        "study_scroll_fraction": state.last_study_scroll_fraction,
        "quiz_nudges": state.quiz_nudges,
    }


@app.put("/state")
def put_state(
    payload: StatePayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Remember where the reader is and how they like their text.

    Called on every chapter change and on open, so it must stay cheap.
    """
    state = session.get(UserBibleState, username)
    if state is None:
        state = UserBibleState(username=username)
        session.add(state)
    if payload.book is not None:
        osis = book_table.resolve_book(payload.book)
        if not osis:
            raise HTTPException(status_code=400, detail=f"Unknown book {payload.book!r}.")
        entry = book_table.book(osis)
        if payload.chapter is not None and payload.chapter > entry["chapters"]:
            raise HTTPException(
                status_code=400,
                detail=f"{entry['name']} has {entry['chapters']} chapters, not {payload.chapter}.",
            )
        state.last_book = osis
        state.last_chapter = payload.chapter or 1
        verse = payload.verse or 1
        # An out-of-range verse number (John 3:30) is a stale save, not a real
        # place, and only the imported corpus can say how far a chapter runs --
        # versification is per-translation. Clamp silently against what is
        # actually installed: refusing would throw away saves fired while the
        # bill of a chapter settles, and clamping cannot invent verses the text
        # does not have. With nothing installed there is nothing to clamp
        # against, so the request passes through untouched.
        version = payload.default_version or state.default_version or corpus.default_version_code(session)
        if version:
            max_verse = session.exec(
                select(func.max(BibleVerse.verse)).where(
                    func.lower(BibleVerse.version_code) == str(version).strip().lower(),
                    BibleVerse.osis == osis,
                    BibleVerse.chapter == state.last_chapter,
                )
            ).one()
            if max_verse:
                verse = min(verse, int(max_verse))
        state.last_verse = verse
        # Where inside the verse the reader stopped. An explicit offset wins; an
        # explicit verse with no offset starts at that verse's top, so moving with
        # a chapter or a link does not inherit the offset from the last place.
        if payload.verse_fraction is not None:
            state.last_verse_fraction = min(1.0, max(0.0, payload.verse_fraction))
        elif payload.verse is not None:
            state.last_verse_fraction = 0.0
    if payload.default_version is not None:
        state.default_version = _require_version(session, payload.default_version)
    if payload.default_edition is not None:
        state.default_edition = _require_edition(
            session, state.default_version, payload.default_edition
        )
    elif payload.default_version is not None:
        # The translation changed but no study Bible came with it. Keeping the old
        # one would leave a preference pointing at an edition that explains a
        # different translation, so it follows the translation instead of failing
        # on the reader's next study panel.
        state.default_edition = corpus.default_edition(session, state.default_version)
    if payload.favorite_version is not None:
        # An empty string is how the reader says "no favourite yet", so it is
        # cleared rather than run through _require_version, which would refuse
        # it as an unknown translation.
        state.favorite_version = (
            _require_version(session, payload.favorite_version) if payload.favorite_version else ""
        )
    if payload.compare_version is not None:
        # Blank turns the comparison off rather than falling back to some other
        # translation, so what the reader is reading stays what they chose. A
        # version identical to the one they are already reading would render the
        # same words twice, so it is refused rather than accepted as a no-op.
        if not payload.compare_version:
            state.compare_version = ""
        elif payload.compare_version.strip().lower() == (
            state.default_version or _default_version(session)
        ).lower():
            raise HTTPException(
                400,
                "Pick a different translation to compare against, or turn the comparison off.",
            )
        else:
            state.compare_version = _require_version(session, payload.compare_version)
    if payload.cross_version_notes is not None:
        state.cross_version_notes = payload.cross_version_notes
    for attr in ("show_notes", "font_scale", "line_height", "theme", "page", "reminder_time", "reengage", "read_aloud_voice", "split_view", "layout", "devotional_work", "plan_id", "plan_day", "study_book_id", "study_section_ordinal", "study_scroll_fraction", "quiz_nudges"):
        value = getattr(payload, attr)
        if value is not None:
            if attr == "plan_id":
                state.last_plan_id = value
            elif attr == "plan_day":
                state.last_plan_day = value
            elif attr == "study_book_id":
                state.last_study_book_id = value
            elif attr == "study_section_ordinal":
                state.last_study_section_ordinal = value
            elif attr == "study_scroll_fraction":
                state.last_study_scroll_fraction = value
            else:
                setattr(state, attr, value)
    state.last_read_at = utcnow()
    session.commit()
    session.refresh(state)
    return {"username": username, "position": _state_position(state), "preferences": _preferences(state)}


class EventPayload(BaseModel):
    kind: str = Field(..., pattern="^(app_open|chapter_read|chapter_complete|verse_tapped|search|note_created|plan_day_completed|plan_started|quiz_played|quiz_correct|memory_recall|game_played|assistant_ask|share_tap|blb_link_tap|devotional_opened)$")
    ref: str = ""
    value: int = 0


@app.post("/events")
def record_event(
    payload: EventPayload,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Log one thing the reader did. Metadata only, never content."""
    _record_event(session, username, payload.kind, ref=payload.ref, value=payload.value)
    return {"ok": True}


def _record_event(session: Session, username: str, kind: str, ref: str = "", value: int = 0) -> ReadingEvent:
    today = date.today().isoformat()
    row = ReadingEvent(username=username, kind=kind, ref=ref[:120], value=int(value), day=today)
    session.add(row)
    if kind == "app_open":
        state = session.get(UserBibleState, username)
        if state is not None:
            state.last_open_day = today
            session.add(state)
    session.commit()
    session.refresh(row)
    return row


# games


class GameAttempt(BaseModel):
    seed: str = Field(..., min_length=1, max_length=40)
    version: str | None = None
    answers: list[str | None] = Field(..., max_length=50)
    duration_ms: int = Field(default=0, ge=0, le=3_600_000)


class ScriptureMemoryAttempt(BaseModel):
    seed: str = Field(..., min_length=1, max_length=40)
    version: str | None = None
    answers: list[str | None] = Field(..., max_length=50)
    duration_ms: int = Field(default=0, ge=0, le=3_600_000)
    set_id: str = Field(..., min_length=1, max_length=60)


def _game_version(session: Session, version: str | None) -> str:
    if version:
        return _require_version(session, version)
    code = _default_version(session)
    if not code:
        raise HTTPException(503, "No Bible text is installed, so there is nothing to build a game from. Load a translation in Admin > Bible.")
    return code


@app.get("/games")
def list_games():
    """The games on offer."""
    return {"modes": games.catalogue(), "today": games.today()}


@app.get("/games/leaderboard")
async def games_leaderboard(
    viewer: str = Query(...),
    day: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """Today's daily-quiz scores: the viewer's own, plus every family member
    who shares their Bible activity with them. A member who does not share is
    simply absent, exactly as the activity feed treats them."""
    when = day or games.today()
    rows = session.exec(
        select(GameScore).where(GameScore.mode == "daily", GameScore.day == when, GameScore.counted == True)  # noqa: E712
    ).all()
    entries = []
    for row in rows:
        if row.username != viewer and await _consent(row.username, viewer, "bible") is not True:
            continue
        entries.append(
            {
                "attempt_id": row.id,
                "username": row.username,
                "correct": row.correct,
                "total": row.total,
                "duration_ms": row.duration_ms,
                "you": row.username == viewer,
            }
        )
    entries.sort(key=lambda e: (-e["correct"], e["duration_ms"]))
    return {"day": when, "entries": entries}


@app.get("/games/attempts/{attempt_id}")
async def review_attempt(attempt_id: int, viewer: str = Query(...), session: Session = Depends(get_session)):
    """One finished game, question by question: what was chosen and what was right.

    Your own attempts are always yours to review. Someone else's needs the same
    consent as the leaderboard, and a daily quiz from today stays closed until
    you have played it yourself -- otherwise the review is the answer key.
    """
    row = session.get(GameScore, attempt_id)
    hidden = HTTPException(404, "That game is not one you can see.")
    if row is None:
        raise hidden
    if row.username != viewer:
        if await _consent(row.username, viewer, "bible") is not True:
            raise hidden
        if games.MODES.get(row.mode, {}).get("daily") and row.day == games.today():
            played = session.exec(
                select(GameScore).where(
                    GameScore.username == viewer, GameScore.mode == row.mode, GameScore.day == row.day, GameScore.counted == True  # noqa: E712
                )
            ).first()
            if played is None:
                raise HTTPException(
                    409, f"Play today's quiz first; then you can see how {row.username} answered."
                )
    if not row.answers:
        raise HTTPException(
            409, "This game was played before answers were kept, so there is nothing to review."
        )
    try:
        questions = games.build(session, row.mode, row.seed, row.version_code)
        results = games.score(questions, json.loads(row.answers))
    except (games.GameError, ValueError) as exc:
        raise HTTPException(409, f"This game can no longer be rebuilt: {exc}") from exc
    return {
        "attempt_id": row.id,
        "username": row.username,
        "mode": row.mode,
        "name": games.MODES.get(row.mode, {}).get("name", row.mode),
        "day": row.day,
        "correct": row.correct,
        "total": row.total,
        "duration_ms": row.duration_ms,
        "results": results,
    }


@app.get("/games/{mode}")
def get_game(
    mode: str,
    username: str = Query(...),
    seed: str | None = Query(default=None),
    version: str | None = Query(default=None),
    set_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """A game's questions, without the answers.

    For scripture_memory mode, set_id is required to select the memory set.
    """
    code = _game_version(session, version)
    try:
        resolved = games.resolve_seed(mode, seed)
        questions = games.build(session, mode, resolved, code, set_id)
    except games.GameError as exc:
        raise HTTPException(400 if "Unknown game" in str(exc) or "seed" in str(exc) or "set_id" in str(exc) or "memory set" in str(exc) else 503, str(exc)) from exc
    spec = games.MODES[mode]
    played = None
    if spec.get("daily"):
        row = session.exec(
            select(GameScore).where(
                GameScore.username == username, GameScore.mode == mode, GameScore.day == resolved, GameScore.counted == True  # noqa: E712
            )
        ).first()
        if row is not None:
            played = {"correct": row.correct, "total": row.total, "duration_ms": row.duration_ms}
    return {
        "mode": mode,
        "name": spec["name"],
        "seed": resolved,
        "version": code,
        "seconds": spec.get("seconds"),
        "questions": [q.public() for q in questions],
        "played_today": played,
    }


@app.post("/games/scripture_memory/attempt")
async def attempt_scripture_memory(
    payload: ScriptureMemoryAttempt,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Score a scripture memory quiz attempt.

    Questions are drawn from a memory set (set_id). Every correct answer
    earns a star (reason: game). This is not a daily game; each attempt counts.
    """
    code = _game_version(session, payload.version)
    try:
        questions = games.build(session, "scripture_memory", payload.seed, code, payload.set_id)
        results = games.score(questions, payload.answers)
    except games.GameError as exc:
        raise HTTPException(400, str(exc)) from exc
    correct = sum(1 for r in results if r["correct"])
    today = games.today()
    # Every scripture_memory attempt counts (not daily-limited)
    session.add(
        GameScore(
            username=username,
            mode="scripture_memory",
            day=today,
            seed=payload.seed,
            version_code=code,
            correct=correct,
            total=len(questions),
            duration_ms=payload.duration_ms,
            counted=True,
            answers=json.dumps(payload.answers),
        )
    )
    session.commit()
    _record_event(session, username, "quiz_played", ref="scripture_memory", value=len(questions))
    if correct:
        _record_event(session, username, "quiz_correct", ref="scripture_memory", value=correct)

    stars = {"granted": 0, "status": "no right answers, so no stars this time"}
    if correct:
        stars = await _award_stars(
            username, [{"stars": correct, "reason": "game", "detail": f"Scripture memory quiz {correct}/{len(questions)}"}]
        )
    announced = await _share_card(
        username,
        {
            "message": f"{username} scored {correct}/{len(questions)} on a Scripture Memory Quiz",
            "card_kind": "game",
            "card_title": "Scripture Memory Quiz",
            "card_detail": f"{correct} of {len(questions)} right",
            "card_stars": correct,
            "card_stats": [
                {"label": "Score", "value": f"{correct}/{len(questions)}"},
                {"label": "Set", "value": payload.set_id},
                {"label": "Time", "value": f"{round(payload.duration_ms / 1000)}s"},
            ],
        },
    )
    badges = await get_achievements(username=username, session=session)
    return {
        "announced": announced,
        "mode": "scripture_memory",
        "correct": correct,
        "total": len(questions),
        "duration_ms": payload.duration_ms,
        "counted": True,
        "results": results,
        "stars": stars,
        "newly_earned": badges["newly_earned"],
    }


@app.post("/games/{mode}/attempt")
async def attempt_game(
    mode: str,
    payload: GameAttempt,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Score an attempt by regenerating the game; the client never holds the key.

    The first daily-quiz attempt of the day counts: it goes on the family
    leaderboard and banks one star per right answer. Anything else is practice.
    """
    code = _game_version(session, payload.version)
    try:
        questions = games.build(session, mode, payload.seed, code)
        results = games.score(questions, payload.answers)
    except games.GameError as exc:
        raise HTTPException(400, str(exc)) from exc
    correct = sum(1 for r in results if r["correct"])
    daily = bool(games.MODES[mode].get("daily"))
    today = games.today()
    counted = (
        daily
        and payload.seed == today
        and session.exec(
            select(GameScore).where(
                GameScore.username == username, GameScore.mode == mode, GameScore.day == today, GameScore.counted == True  # noqa: E712
            )
        ).first()
        is None
    )
    session.add(
        GameScore(
            username=username,
            mode=mode,
            day=today,
            seed=payload.seed,
            version_code=code,
            correct=correct,
            total=len(questions),
            duration_ms=payload.duration_ms,
            counted=counted,
            answers=json.dumps(payload.answers),
        )
    )
    session.commit()
    if counted:
        try:
            task = asyncio.create_task(
                quiz_nudges.nudge_family(
                    session.get_bind(),
                    username,
                    correct,
                    len(questions),
                    identity_url=IDENTITY_SVC_URL,
                    telemetry_url=TELEMETRY_SVC_URL,
                    secret=INTERNAL_SECRET,
                    consent=_consent,
                    display_name=_display_name,
                    now=datetime.now(),
                )
            )
            _QUIZ_NUDGE_TASKS.add(task)
            task.add_done_callback(_discard_quiz_nudge_task)
        except Exception as exc:
            log.warning("[Bible] quiz nudge scheduling failed: %s", exc)
    _record_event(session, username, "quiz_played", ref=mode, value=len(questions))
    if correct:
        _record_event(session, username, "quiz_correct", ref=mode, value=correct)

    if counted and correct:
        stars = await _award_stars(
            username, [{"stars": correct, "reason": "game", "detail": f"Bible daily quiz {correct}/{len(questions)}"}]
        )
    elif counted:
        stars = {"granted": 0, "status": "no right answers, so no stars this time"}
    elif daily:
        stars = {"granted": 0, "status": "practice: today's stars came from your first try"}
    else:
        stars = {"granted": 0, "status": "practice game: stars come from the daily quiz"}
    announced = None
    if counted:
        announced = await _share_card(
            username,
            {
                "message": f"{username} scored {correct}/{len(questions)} on today's Bible quiz",
                "card_kind": "game",
                "card_title": "Daily Bible Quiz",
                "card_detail": f"{correct} of {len(questions)} right",
                "card_stars": correct,
                "card_stats": [
                    {"label": "Score", "value": f"{correct}/{len(questions)}"},
                    {"label": "Time", "value": f"{round(payload.duration_ms / 1000)}s"},
                ],
            },
        )
    badges = await get_achievements(username=username, session=session)
    return {
        "announced": announced,
        "mode": mode,
        "correct": correct,
        "total": len(questions),
        "duration_ms": payload.duration_ms,
        "counted": counted,
        "results": results,
        "stars": stars,
        "newly_earned": badges["newly_earned"],
    }


# admin: Jarvis-authored quiz questions


class QuizAuthorPayload(BaseModel):
    version: str | None = None
    count: int = Field(default=quiz_authoring.DEFAULT_COUNT, ge=1, le=quiz_authoring.MAX_COUNT)
    theme: str = Field(default="", max_length=200)


@app.get("/admin/quiz/bank")
def admin_quiz_bank(
    version: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict:
    """What is banked for a translation: how many verified questions, by kind."""
    code = _game_version(session, version)
    return quiz_authoring.bank_summary(session, code)


@app.post("/admin/quiz/author")
async def admin_quiz_author(
    payload: QuizAuthorPayload,
    session: Session = Depends(get_session),
):
    """Have Jarvis draft new questions, keep only what the corpus verifies, and bank them.

    The model proposes, the server disposes: every draft is checked against the
    installed text -- a verse that is not there, an answer the verse does not
    support, distractors that are not real books or references -- and dropped
    with a logged reason if it fails. Nothing unverified is ever stored, and a
    question already banked for the same verse is not written twice.
    """
    code = _game_version(session, payload.version)
    passages = quiz_authoring.passages_for_authoring(session, code)
    if not passages:
        raise HTTPException(
            409, f"No curated passages are installed for {code!r}, so there is nothing to author from."
        )
    try:
        drafts = await quiz_authoring.collect_drafts(
            passages=passages,
            count=payload.count,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            theme=payload.theme,
        )
    except quiz_authoring.AuthoringUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except quiz_authoring.AuthoringError as exc:
        raise HTTPException(400, str(exc)) from exc
    verified = [v for v in (quiz_authoring.verify_draft(session, code, d) for d in drafts) if v is not None]
    saved = quiz_authoring.store_verified(session, code, verified)
    return {
        "version": code,
        "drafted": len(drafts),
        "verified": len(verified),
        "saved": len(saved),
        "dropped": len(drafts) - len(verified),
        "bank": quiz_authoring.bank_summary(session, code),
    }


# memorisation


class MemoryAdd(BaseModel):
    ref: str | None = Field(default=None, max_length=80)
    set_id: str | None = Field(default=None, max_length=60)
    version: str | None = None


class MemoryRecall(BaseModel):
    typed: str = Field(default="", max_length=4000)


def _reader_version(session: Session, username: str, version: str | None) -> str:
    """The translation to memorise in: the one asked for, else the reader's own."""
    if version:
        return _require_version(session, version)
    state = session.get(UserBibleState, username)
    if state is not None and state.default_version:
        try:
            return _require_version(session, state.default_version)
        except HTTPException:
            pass
    return _game_version(session, None)


def _memory_payload(row: MemoryVerse, today: str, text: str | None = None) -> dict:
    out = {
        "id": row.id,
        "ref": row.ref,
        "set_id": row.set_id,
        "version": row.version_code,
        "level": row.level,
        "stage": memorize.STAGES[min(row.level, memorize.MASTERED)],
        "mastered": row.level >= memorize.MASTERED,
        "due_on": row.due_on,
        "due": row.due_on <= today,
        "reviews": row.reviews,
        "lapses": row.lapses,
        "last_score": row.last_score,
    }
    if text is not None:
        out["text"] = text
        out["cloze"] = memorize.cloze(text, row.reviews)
        out["first_letters"] = memorize.first_letters(text)
    return out


def _my_memory(session: Session, username: str) -> list[MemoryVerse]:
    return list(
        session.exec(select(MemoryVerse).where(MemoryVerse.username == username).order_by(MemoryVerse.due_on, MemoryVerse.id))
    )


def _memory_overview(session: Session, username: str) -> dict:
    today = date.today().isoformat()
    rows = _my_memory(session, username)
    by_set: dict[str, int] = {}
    for row in rows:
        if row.set_id:
            by_set[row.set_id] = by_set.get(row.set_id, 0) + 1
    return {
        "verses": [_memory_payload(r, today) for r in rows],
        "due_count": sum(1 for r in rows if r.due_on <= today),
        "mastered": sum(1 for r in rows if r.level >= memorize.MASTERED),
        "sets": [
            {"id": s["id"], "name": s["name"], "blurb": s["blurb"], "count": len(s["refs"]), "added": by_set.get(s["id"], 0)}
            for s in memorize.load_sets()
        ],
    }


@app.get("/memorize")
def memory_overview(username: str = Query(...), session: Session = Depends(get_session)):
    """The reader's memory verses, what is due, and the built-in sets."""
    return _memory_overview(session, username)


@app.post("/memorize")
def memory_add(payload: MemoryAdd, username: str = Query(...), session: Session = Depends(get_session)):
    """Start memorising a verse, or every verse of a built-in set.

    A verse already on the reader's list is left where it is on the ladder.
    """
    if bool(payload.ref) == bool(payload.set_id):
        raise HTTPException(400, "Send either a verse reference or a memory set, not both.")
    version = _reader_version(session, username, payload.version)
    if payload.set_id:
        found = memorize.find_set(payload.set_id)
        if found is None:
            raise HTTPException(404, f"There is no memory set called {payload.set_id!r}.")
        refs, set_id = found["refs"], found["id"]
    else:
        refs, set_id = [payload.ref or ""], ""
    existing = {r.ref for r in _my_memory(session, username)}
    today = date.today().isoformat()
    added, skipped = [], []
    for ref in refs:
        try:
            span, display, _text = memorize.resolve(session, ref, version)
        except (memorize.MemoryError_, ReferenceError) as exc:
            if payload.ref:
                raise HTTPException(400, str(exc)) from exc
            skipped.append(f"{ref}: {exc}")
            continue
        if display in existing:
            continue
        session.add(
            MemoryVerse(
                username=username,
                ref=display,
                osis=span.book,
                chapter=span.chapter_start,
                verse_start=span.verse_start,
                verse_end=span.verse_end or span.verse_start,
                version_code=version,
                set_id=set_id,
                due_on=today,
            )
        )
        existing.add(display)
        added.append(display)
    session.commit()
    return {**_memory_overview(session, username), "added": added, "skipped": skipped}


@app.delete("/memorize/{verse_id}")
def memory_remove(verse_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    row = session.get(MemoryVerse, verse_id)
    if row is None or row.username != username:
        raise HTTPException(404, "That verse is not on your memory list.")
    session.delete(row)
    session.commit()
    return _memory_overview(session, username)


@app.get("/memorize/due")
def memory_due(
    username: str = Query(...),
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_session),
):
    """Verses to practise now, each with its text and the help its stage gives."""
    today = date.today().isoformat()
    out = []
    for row in _my_memory(session, username):
        if row.due_on > today:
            continue
        try:
            _span, _display, text = memorize.resolve(session, row.ref, row.version_code)
        except (memorize.MemoryError_, ReferenceError, CorpusError):
            continue
        out.append(_memory_payload(row, today, text))
        if len(out) >= limit:
            break
    return {"due": out, "count": len(out)}


@app.post("/memorize/{verse_id}/recall")
async def memory_recall(
    verse_id: int,
    payload: MemoryRecall,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Grade one recall against the text and move the verse on the ladder."""
    row = session.get(MemoryVerse, verse_id)
    if row is None or row.username != username:
        raise HTTPException(404, "That verse is not on your memory list.")
    try:
        _span, _display, text = memorize.resolve(session, row.ref, row.version_code)
    except (memorize.MemoryError_, ReferenceError) as exc:
        raise HTTPException(503, f"{row.ref} cannot be read in {row.version_code}: {exc}") from exc
    result = memorize.grade(text, payload.typed)
    was = row.level
    row.level, row.due_on = memorize.advance(row.level, result["passed"])
    row.reviews += 1
    if not result["passed"]:
        row.lapses += 1
    row.last_score = result["score"]
    session.add(row)
    session.commit()
    session.refresh(row)
    _record_event(session, username, "memory_recall", ref=row.ref, value=1 if result["passed"] else 0)
    if was < memorize.MASTERED <= row.level:
        await _share_card(
            username,
            {
                "message": f"{username} memorised {row.ref}",
                "card_kind": "activity",
                "card_title": row.ref,
                "card_detail": text[:280],
                "card_stats": [{"label": "Reviews", "value": str(row.reviews)}],
            },
        )
    badges = await get_achievements(username=username, session=session)
    return {
        **result,
        "text": text,
        "verse": _memory_payload(row, date.today().isoformat()),
        "level_before": was,
        "newly_earned": badges["newly_earned"],
    }


# shared plan groups


class PlanGroupCreate(BaseModel):
    """Create a reading group; the plan and its days stay data, this is the people."""

    name: str = ""
    members: list[str] = Field(default_factory=list)
    started_on: str | None = None


class PlanNudge(BaseModel):
    """Which member to nudge; the caller chooses, or nudges everyone who has not read today."""

    username: str | None = None


def _group_or_404(session: Session, group_id: int) -> PlanGroup:
    group = session.get(PlanGroup, group_id)
    if group is None:
        raise HTTPException(404, "That reading group does not exist.")
    return group


def _membership(session: Session, group_id: int, username: str) -> PlanGroupMember | None:
    return session.exec(
        select(PlanGroupMember).where(
            PlanGroupMember.group_id == group_id, PlanGroupMember.username == username
        )
    ).first()


def _joined_enrollment(session: Session, plan_id: str, group_id: int, username: str) -> PlanEnrollment | None:
    """The enrollment a group member reads in this plan: the group-linked one, else the solo one."""
    linked = session.exec(
        select(PlanEnrollment).where(
            PlanEnrollment.username == username,
            PlanEnrollment.plan_id == plan_id,
            PlanEnrollment.group_id == group_id,
            PlanEnrollment.active == True,  # noqa: E712
        )
    ).first()
    if linked is not None:
        return linked
    return _active_plan(session, username, plan_id)


def _board_payload(session: Session, group: PlanGroup, caller: str) -> dict:
    today = date.today().isoformat()
    plan = _plan_or_404(group.plan_id)
    members = session.exec(
        select(PlanGroupMember).where(PlanGroupMember.group_id == group.id).order_by(PlanGroupMember.id)
    ).all()
    rows = []
    for member in members:
        entry = {
            "username": member.username,
            "status": member.status,
            "completed": 0,
            "percent": 0,
            "behind": 0,
            "finished": False,
            "current_day": None,
            "read_today": False,
            "started_on": None,
        }
        if member.status == "joined":
            enrollment = _joined_enrollment(session, group.plan_id, group.id, member.username)
            started_on = enrollment.started_on if enrollment is not None else group.started_on
            done = _plan_days(enrollment) if enrollment is not None else []
            state = plans.progress(group.plan_id, started_on, done)
            entry.update(
                completed=state["completed"],
                percent=state["percent"],
                behind=state["behind"],
                finished=state["finished"],
                current_day=state["current_day"],
                read_today=reminders.read_today(session, member.username, today),
                started_on=started_on,
            )
        rows.append(entry)
    my = _membership(session, group.id, caller)
    joined = sum(1 for m in members if m.status == "joined")
    return {
        "id": group.id,
        "plan_id": group.plan_id,
        "plan_name": plan["name"],
        "name": group.name,
        "started_on": group.started_on,
        "created_by": group.created_by,
        "is_creator": group.created_by == caller,
        "my_status": my.status if my else None,
        "today": today,
        "members": rows,
        "counts": {
            "total": len(members),
            "joined": joined,
            "invited": sum(1 for m in members if m.status == "invited"),
            "declined": sum(1 for m in members if m.status == "declined"),
            "finished": sum(1 for r in rows if r["finished"]),
            "read_today": sum(1 for r in rows if r["read_today"]),
        },
    }


def _group_list_payload(session: Session, caller: str) -> list[dict]:
    memberships = session.exec(
        select(PlanGroupMember).where(
            PlanGroupMember.username == caller, PlanGroupMember.status.in_(("invited", "joined"))
        )
    ).all()
    out = []
    for membership in memberships:
        group = session.get(PlanGroup, membership.group_id)
        if group is None:
            continue
        try:
            plan = plans.find(group.plan_id)
            plan_name = plan["name"]
        except plans.PlanError:
            plan_name = group.plan_id
        out.append(
            {
                "id": group.id,
                "plan_id": group.plan_id,
                "plan_name": plan_name,
                "name": group.name,
                "started_on": group.started_on,
                "created_by": group.created_by,
                "status": membership.status,
                "joined_at": membership.joined_at,
                "is_creator": group.created_by == caller,
            }
        )
    out.sort(key=lambda g: (g["status"] != "invited", g["id"]))
    return out


async def _send_group_notice(
    target: str, *, title: str, body: str, url: str, kind: str, tag: str, once: str
) -> bool:
    return await _notify_send(
        _notice(target, "bible", title, body, url=url, kind=kind, tag=tag, once=once,
                actions=[_view_action(url, "Open")]),
        telemetry=TELEMETRY_SVC_URL,
        secret=INTERNAL_SECRET,
    )


@app.post("/plans/{plan_id}/groups")
async def create_plan_group(
    plan_id: str,
    payload: PlanGroupCreate,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Start a plan together: create the group, enroll the caller, invite the rest."""
    _plan_or_404(plan_id)
    started = (payload.started_on or date.today().isoformat()).strip()
    try:
        date.fromisoformat(started)
    except ValueError as exc:
        raise HTTPException(422, "started_on must be a date, YYYY-MM-DD.") from exc
    name = payload.name.strip()[:80]
    invited = []
    seen: set[str] = set()
    for raw in payload.members:
        member = str(raw).strip()
        if member and member != username and member not in seen:
            seen.add(member)
            invited.append(member)
    if invited:
        family = await _family_or_none()
        if family is None:
            raise HTTPException(503, "The family directory cannot be read right now; nobody was invited.")
        unknown = [m for m in invited if m not in family]
        if unknown:
            raise HTTPException(422, f"Not household members: {', '.join(sorted(unknown))}")
    group = PlanGroup(plan_id=plan_id, name=name, created_by=username, started_on=started)
    session.add(group)
    session.flush()
    today = date.today().isoformat()
    session.add(
        PlanGroupMember(group_id=group.id, username=username, status="joined", invited_by=username, joined_at=today)
    )
    for member in invited:
        session.add(PlanGroupMember(group_id=group.id, username=member, status="invited", invited_by=username))
    # The caller is reading with the group: link any plan already under way, else start one.
    enrollment = _active_plan(session, username, plan_id)
    if enrollment is None:
        session.add(
            PlanEnrollment(username=username, plan_id=plan_id, started_on=started, group_id=group.id)
        )
    else:
        enrollment.group_id = group.id
        session.add(enrollment)
    session.commit()
    session.refresh(group)
    plan = plans.find(plan_id)
    group_label = name or plan["name"]
    sent = 0
    for member in invited:
        if await _send_group_notice(
            member,
            title=f"{username} invited you to read together",
            body=f"{group_label}: {plan['name']}",
            url="/bible?tab=plans",
            kind="bible_group_invite",
            tag=f"bible:group-invite:{group.id}",
            once=f"bible-group-invite:{group.id}:{member}",
        ):
            sent += 1
    return {"group": _board_payload(session, group, username), "invited": invited, "notified": sent}


@app.get("/plans/groups")
def list_plan_groups(username: str = Query(...), session: Session = Depends(get_session)):
    """The caller's reading groups: the ones they joined and the ones they were invited to."""
    return {"groups": _group_list_payload(session, username)}


@app.get("/plans/groups/{group_id}")
def plan_group_board(group_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    """The group's progress board. Members only; an invite is enough to look."""
    group = _group_or_404(session, group_id)
    membership = _membership(session, group.id, username)
    if membership is None or membership.status == "declined":
        raise HTTPException(404, "You are not a member of this reading group.")
    return _board_payload(session, group, username)


@app.post("/plans/groups/{group_id}/join")
def join_plan_group(group_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    """Accept an invitation; the common start date comes with the group."""
    group = _group_or_404(session, group_id)
    membership = _membership(session, group.id, username)
    if membership is None:
        raise HTTPException(404, "You were not invited to this reading group.")
    today = date.today().isoformat()
    membership.status = "joined"
    membership.joined_at = membership.joined_at or today
    session.add(membership)
    enrollment = _active_plan(session, username, group.plan_id)
    if enrollment is None:
        session.add(
            PlanEnrollment(username=username, plan_id=group.plan_id, started_on=group.started_on, group_id=group.id)
        )
    else:
        enrollment.group_id = group.id
        session.add(enrollment)
    session.commit()
    session.refresh(group)
    return _board_payload(session, group, username)


@app.post("/plans/groups/{group_id}/decline")
def decline_plan_group(group_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    """Decline an invitation. The group carries on without you."""
    group = _group_or_404(session, group_id)
    membership = _membership(session, group.id, username)
    if membership is None:
        raise HTTPException(404, "You were not invited to this reading group.")
    membership.status = "declined"
    session.add(membership)
    session.commit()
    return {"id": group.id, "status": "declined"}


@app.post("/plans/groups/{group_id}/leave")
def leave_plan_group(group_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    """Leave the group. What you have read stays yours; the plan just continues solo."""
    group = _group_or_404(session, group_id)
    membership = _membership(session, group.id, username)
    if membership is None:
        raise HTTPException(404, "You are not a member of this reading group.")
    session.delete(membership)
    for enrollment in session.exec(
        select(PlanEnrollment).where(
            PlanEnrollment.username == username,
            PlanEnrollment.group_id == group.id,
        )
    ).all():
        enrollment.group_id = None
        session.add(enrollment)
    session.commit()
    return {"left": group.id}


@app.delete("/plans/groups/{group_id}")
def delete_plan_group(group_id: int, username: str = Query(...), session: Session = Depends(get_session)):
    """Dissolve a group (its creator only). Everyone's reading stays their own."""
    group = _group_or_404(session, group_id)
    if group.created_by != username:
        raise HTTPException(403, "Only the group's creator can delete it.")
    for enrollment in session.exec(
        select(PlanEnrollment).where(PlanEnrollment.group_id == group.id)
    ).all():
        enrollment.group_id = None
        session.add(enrollment)
    for member in session.exec(
        select(PlanGroupMember).where(PlanGroupMember.group_id == group.id)
    ).all():
        session.delete(member)
    session.delete(group)
    session.commit()
    return {"deleted": group_id}


@app.post("/plans/groups/{group_id}/nudge")
async def nudge_plan_group(
    group_id: int,
    payload: PlanNudge,
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Ask a member (or everyone behind) to pick up today's reading. Members only.

    Anyone who has already finished, already read today, or asked to be left
    alone is skipped; one nudge per person per group per day, however many
    members tap the button.
    """
    group = _group_or_404(session, group_id)
    caller = _membership(session, group.id, username)
    if caller is None or caller.status != "joined":
        raise HTTPException(404, "You are not a member of this reading group.")
    members = list(
        session.exec(
            select(PlanGroupMember).where(PlanGroupMember.group_id == group.id, PlanGroupMember.status == "joined")
        ).all()
    )
    today = date.today().isoformat()
    if payload.username:
        wanted = payload.username.strip()
        members = [m for m in members if m.username == wanted]
        if not members:
            raise HTTPException(404, "That person has not joined this reading group.")
    plan = plans.find(group.plan_id)
    nudged: list[str] = []
    skipped: list[dict] = []
    for member in members:
        if member.username == username:
            skipped.append({"username": member.username, "reason": "that is you"})
            continue
        enrollment = _joined_enrollment(session, group.plan_id, group.id, member.username)
        done = _plan_days(enrollment) if enrollment is not None else []
        started_on = enrollment.started_on if enrollment is not None else group.started_on
        state = plans.progress(group.plan_id, started_on, done)
        if state["finished"]:
            skipped.append({"username": member.username, "reason": "finished"})
            continue
        if reminders.read_today(session, member.username, today):
            skipped.append({"username": member.username, "reason": "already read today"})
            continue
        day = state["current_day"]
        refs = ", ".join(r["ref"] for r in plans.day_readings(group.plan_id, day)) if day else plan["name"]
        group_label = group.name or plan["name"]
        if await _send_group_notice(
            member.username,
            title=f"{username} read {group_label}; your turn?",
            body=f"Day {day}: {refs}" if day else plan["name"],
            url="/bible?tab=plans",
            kind="bible_encourage",
            tag=f"bible:group-encourage:{group.id}:{today}:{member.username}",
            once=f"bible-encourage:{group.id}:{today}:{member.username}",
        ):
            nudged.append(member.username)
        else:
            skipped.append({"username": member.username, "reason": "notification not accepted"})
    return {"nudged": nudged, "skipped": skipped}



# reading plans


def _plan_days(row: PlanEnrollment) -> list[int]:
    return sorted({int(d) for d in row.completed_days.split(",") if d.strip().isdigit()})


def _active_plan(session: Session, username: str, plan_id: str) -> PlanEnrollment | None:
    return session.exec(
        select(PlanEnrollment).where(
            PlanEnrollment.username == username, PlanEnrollment.plan_id == plan_id, PlanEnrollment.active == True  # noqa: E712
        )
    ).first()


def _plan_or_404(plan_id: str) -> dict:
    try:
        return plans.find(plan_id)
    except plans.PlanError as exc:
        raise HTTPException(404, str(exc)) from exc


def _enrollment_payload(row: PlanEnrollment) -> dict:
    plan = plans.find(row.plan_id)
    state = plans.progress(row.plan_id, row.started_on, _plan_days(row))
    current = state["current_day"]
    return {
        "plan_id": row.plan_id,
        "name": plan["name"],
        "started_on": row.started_on,
        "finished_on": row.finished_on or None,
        **state,
        "today": {"day": current, "readings": plans.day_readings(row.plan_id, current)} if current else None,
    }


@app.get("/plans")
def list_plans(username: str = Query(...), session: Session = Depends(get_session)):
    """The plan catalogue and the reader's plans in progress."""
    mine = session.exec(
        select(PlanEnrollment).where(PlanEnrollment.username == username, PlanEnrollment.active == True)  # noqa: E712
    ).all()
    return {"catalogue": plans.catalogue(), "mine": [_enrollment_payload(r) for r in mine]}


@app.get("/plans/{plan_id}")
def get_plan(plan_id: str, username: str = Query(...), session: Session = Depends(get_session)):
    """Every day of a plan, with what the reader has done."""
    plan = _plan_or_404(plan_id)
    row = _active_plan(session, username, plan_id)
    done = set(_plan_days(row)) if row else set()
    return {
        "id": plan["id"],
        "name": plan["name"],
        "blurb": plan["blurb"],
        "days": [
            {"day": i + 1, "readings": list(readings), "done": (i + 1) in done}
            for i, readings in enumerate(plans.schedule(plan_id))
        ],
        "enrollment": _enrollment_payload(row) if row else None,
    }


@app.get("/plans/{plan_id}/family")
async def plan_family(plan_id: str, viewer: str = Query(...), session: Session = Depends(get_session)):
    """Who else in the family is reading this plan, and how far along.

    Following the same plan is the reading group: there is nothing to join.
    Only members who share their Bible activity with the viewer appear, the
    same rule as the family feed; everyone else is simply absent.
    """
    _plan_or_404(plan_id)
    rows = session.exec(
        select(PlanEnrollment).where(
            PlanEnrollment.plan_id == plan_id, PlanEnrollment.active == True, PlanEnrollment.username != viewer  # noqa: E712
        )
    ).all()
    members = []
    for row in rows:
        if await _consent(row.username, viewer, "bible") is not True:
            continue
        state = plans.progress(plan_id, row.started_on, _plan_days(row))
        members.append(
            {
                "username": row.username,
                "completed": state["completed"],
                "percent": state["percent"],
                "behind": state["behind"],
                "finished": state["finished"],
            }
        )
    members.sort(key=lambda m: -m["completed"])
    return {"plan_id": plan_id, "members": members}


@app.post("/plans/{plan_id}/start")
def start_plan(plan_id: str, username: str = Query(...), session: Session = Depends(get_session)):
    """Start a plan today. Starting one already under way starts it over."""
    _plan_or_404(plan_id)
    existing = _active_plan(session, username, plan_id)
    if existing is not None:
        existing.active = False
        session.add(existing)
    row = PlanEnrollment(username=username, plan_id=plan_id, started_on=date.today().isoformat())
    session.add(row)
    session.commit()
    session.refresh(row)
    _record_event(session, username, "plan_started", ref=plan_id)
    return _enrollment_payload(row)


@app.post("/plans/{plan_id}/days/{day}/complete")
async def complete_plan_day(
    plan_id: str, day: int, username: str = Query(...), session: Session = Depends(get_session)
):
    """Mark a day read. Idempotent; finishing the last open day finishes the plan."""
    _plan_or_404(plan_id)
    row = _active_plan(session, username, plan_id)
    if row is None:
        raise HTTPException(404, "Start this plan before marking days read.")
    try:
        plans.day_readings(plan_id, day)
    except plans.PlanError as exc:
        raise HTTPException(400, str(exc)) from exc
    done = set(_plan_days(row))
    fresh = day not in done
    done.add(day)
    row.completed_days = ",".join(str(d) for d in sorted(done))
    state = plans.progress(plan_id, row.started_on, sorted(done))
    if state["finished"] and not row.finished_on:
        row.finished_on = date.today().isoformat()
    session.add(row)
    session.commit()
    session.refresh(row)
    if fresh:
        _record_event(session, username, "plan_day_completed", ref=f"{plan_id}:{day}", value=day)
    if fresh and row.finished_on == date.today().isoformat() and state["finished"]:
        plan = plans.find(plan_id)
        await _share_card(
            username,
            {
                "message": f"{username} finished {plan['name']}",
                "card_kind": "activity",
                "card_title": plan["name"],
                "card_detail": f"Every one of {plan['days']} days read",
                "card_stats": [{"label": "Days", "value": str(plan["days"])}],
            },
        )
    badges = await get_achievements(username=username, session=session)
    return {**_enrollment_payload(row), "newly_earned": badges["newly_earned"]}


@app.put("/plans/{plan_id}/days/{day}/reflection")
def put_plan_reflection(
    plan_id: str, day: int, body: dict, username: str = Query(...), session: Session = Depends(get_session)
):
    """Save what the reader took from a day of a plan they follow (replaces any earlier one)."""
    _plan_or_404(plan_id)
    if _active_plan(session, username, plan_id) is None:
        raise HTTPException(404, "Start this plan before writing reflections.")
    try:
        readings = plans.day_readings(plan_id, day)
    except plans.PlanError as exc:
        raise HTTPException(400, str(exc)) from exc
    text = str((body or {}).get("text") or "").strip()
    if not text or len(text) > 4000:
        raise HTTPException(422, "Write 1 to 4000 characters.")
    row = session.exec(
        select(PlanReflection).where(
            PlanReflection.username == username, PlanReflection.plan_id == plan_id, PlanReflection.day == day
        )
    ).first() or PlanReflection(username=username, plan_id=plan_id, day=day)
    row.text = text
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    session.refresh(row)
    return {
        "plan_id": plan_id,
        "plan_name": plans.find(plan_id)["name"],
        "day": day,
        "readings": [r["ref"] for r in readings],
        "text": row.text,
        "updated_at": row.updated_at.isoformat(),
    }


@app.get("/plans/{plan_id}/reflections")
def list_plan_reflections(plan_id: str, username: str = Query(...), session: Session = Depends(get_session)):
    rows = session.exec(
        select(PlanReflection).where(PlanReflection.username == username, PlanReflection.plan_id == plan_id)
    ).all()
    return {"reflections": [{"day": r.day, "text": r.text, "updated_at": r.updated_at.isoformat()} for r in sorted(rows, key=lambda r: r.day)]}


@app.delete("/plans/{plan_id}/days/{day}")
def uncomplete_plan_day(plan_id: str, day: int, username: str = Query(...), session: Session = Depends(get_session)):
    """Undo a day marked read by mistake."""
    row = _active_plan(session, username, plan_id)
    if row is None:
        raise HTTPException(404, "You are not following this plan.")
    row.completed_days = ",".join(str(d) for d in _plan_days(row) if d != day)
    if row.finished_on and not plans.progress(plan_id, row.started_on, _plan_days(row))["finished"]:
        row.finished_on = ""
    session.add(row)
    session.commit()
    session.refresh(row)
    return _enrollment_payload(row)


@app.post("/plans/{plan_id}/catch-up")
def catch_up_plan(plan_id: str, username: str = Query(...), session: Session = Depends(get_session)):
    """Shift the plan so the next unread day is today; nothing read is lost."""
    row = _active_plan(session, username, plan_id)
    if row is None:
        raise HTTPException(404, "You are not following this plan.")
    state = plans.progress(plan_id, row.started_on, _plan_days(row))
    if state["next_day"] is None:
        raise HTTPException(400, "This plan is finished; there is nothing to catch up.")
    row.started_on = plans.catch_up_start(state["next_day"])
    session.add(row)
    session.commit()
    session.refresh(row)
    return _enrollment_payload(row)


@app.delete("/plans/{plan_id}")
def stop_plan(plan_id: str, username: str = Query(...), session: Session = Depends(get_session)):
    """Stop following a plan. The days already read still count."""
    row = _active_plan(session, username, plan_id)
    if row is None:
        raise HTTPException(404, "You are not following this plan.")
    row.active = False
    session.add(row)
    session.commit()
    return {"stopped": plan_id}


# stats / streaks / achievements


@app.post("/streak/freeze")
def use_grace_day(username: str = Query(...), session: Session = Depends(get_session)):
    """Use a grace day to preserve the current streak across one missed day.

    A reader may use this once per streak. The grace day covers the single
    missed day between the last reading day and today (or yesterday). It is
    recorded in the reader's state so the streak calculation knows to bridge
    that gap.
    """
    from datetime import date, timedelta

    state = session.get(UserBibleState, username)
    if state is None:
        raise HTTPException(404, "No reading state found for this user.")
    if state.grace_day_used:
        raise HTTPException(400, "You have already used your grace day for this streak.")
    reads = metrics.active_days(session, username)
    if not reads:
        raise HTTPException(400, "No reading history yet.")
    today = date.today()
    last_read = date.fromisoformat(reads[-1])
    # The grace day covers the gap between last_read and today-1
    # (today itself doesn't break the streak yet; yesterday is the last day
    # that could have been missed)
    gap_date = (last_read + timedelta(days=1)).isoformat()
    if last_read >= today - timedelta(days=1):
        raise HTTPException(400, "Your streak is still intact; no grace day needed.")
    # Check there's exactly one missed day
    if (today - last_read).days > 2:
        raise HTTPException(400, "Too many days missed; a grace day only covers one missed day.")
    state.grace_day_used = True
    state.grace_day_date = gap_date
    session.add(state)
    session.commit()
    return {"ok": True, "grace_day_date": gap_date, "message": f"Grace day applied for {gap_date}. Your streak is preserved."}


@app.get("/encouragement/welcome-back")
def get_welcome_back_verse(username: str = Query(...), session: Session = Depends(get_session)):
    """Get an encouraging verse for someone returning after a break.

    Returns a warm, attributed verse from Scripture. The UI should call this
    when the reader opens the app and their last reading day was more than
    one day ago.
    """
    from .encouragement import pick_welcome_back

    verse = pick_welcome_back()
    return {
        "reference": verse.reference,
        "text": verse.text,
        "book": verse.book,
        "chapter": verse.chapter,
        "verse": verse.verse,
    }


@app.get("/encouragement/streak-milestone/{days}")
def get_streak_milestone_verse(days: int, username: str = Query(...), session: Session = Depends(get_session)):
    """Get the encouraging verse for a specific streak milestone.

    Returns the verse associated with the milestone (1, 3, 7, 14, 30, 100 days),
    or 404 if no verse is defined for that milestone.
    """
    from .encouragement import pick_streak_milestone

    state = session.get(UserBibleState, username)
    version = state.default_version if state else None
    verse = pick_streak_milestone(days, session=session, version=version)
    if verse is None:
        raise HTTPException(404, f"No milestone verse defined for {days} days.")
    return {
        "reference": verse.reference,
        "text": verse.text,
        "book": verse.book,
        "chapter": verse.chapter,
        "verse": verse.verse,
    }


@app.get("/encouragement/daily")
def get_daily_encouragement(username: str = Query(...), session: Session = Depends(get_session)):
    """Get a random encouraging verse for daily reminders.

    Returns a warm, attributed verse suitable for a gentle nudge.
    """
    from .encouragement import pick_daily_encouragement

    state = session.get(UserBibleState, username)
    version = state.default_version if state else None
    verse = pick_daily_encouragement(session=session, version=version)
    return {
        "reference": verse.reference,
        "text": verse.text,
        "book": verse.book,
        "chapter": verse.chapter,
        "verse": verse.verse,
    }


@app.get("/stats")
def stats(
    username: str = Query(...),
    days: int = Query(default=30, ge=1, le=400),
    session: Session = Depends(get_session),
):
    """The reading picture for one user, plus their day-by-day window."""
    picture = metrics.compute(session, username)
    state = session.get(UserBibleState, username)
    return {
        "username": username,
        **picture,
        "window": metrics.window_counts(session, username, days),
        "chapters_window": metrics.chapter_window(session, username, days),
        # The plan the reader last opened, so a progress card can show that one
        # when several plans are under way.
        "last_plan_id": (state.last_plan_id or None) if state else None,
    }


@app.get("/streaks")
def streaks(username: str = Query(...), session: Session = Depends(get_session)):
    picture = metrics.compute(session, username)
    return {
        "username": username,
        "read_streak_current": picture["read_streak_current"],
        "read_streak_longest": picture["read_streak_longest"],
        "open_streak_current": picture["open_streak_current"],
        "open_streak_longest": picture["open_streak_longest"],
        "days_read": picture["days_read"],
    }


@app.get("/achievements")
async def get_achievements(
    username: str = Query(...),
    session: Session = Depends(get_session),
):
    """Earned badges, what's next, and the total points.

    Newly earned badges are banked in ``AchievementEarned`` (so the date is
    stable), converted into geo stars, and announced to the family chat. Every
    one of those three is best-effort and reported: the badge itself is already
    committed.
    """
    definitions = ach.load_definitions()
    picture = metrics.compute(session, username)
    banked = {
        row.achievement_id: row.earned_on.isoformat()
        for row in session.exec(
            select(AchievementEarned).where(AchievementEarned.username == username)
        )
    }
    result = ach.evaluate(definitions, picture["metrics"], previously_earned=banked)

    fresh: list[ach.Earned] = []
    for item in result.earned:
        if item.achievement.id in banked:
            continue
        session.add(
            AchievementEarned(
                username=username,
                achievement_id=item.achievement.id,
                points=item.achievement.points,
                earned_on=date.fromisoformat(item.earned_on),
            )
        )
        fresh.append(item)
    if fresh:
        session.commit()

    stars = await _award_stars(username, ach.star_grants(fresh))
    announced = await _announce(username, fresh)
    return {
        "username": username,
        "points": ach.total_points(result.earned),
        "newly_earned": [_earned_payload(i) for i in fresh],
        "earned": [_earned_payload(i) for i in result.earned],
        "next_up": [_progress_payload(p) for p in result.next_up],
        "stars": stars,
        "pending_rules": sorted(metrics.PENDING_RULES),
        "announced": announced,
    }


def _earned_payload(item: ach.Earned) -> dict:
    return {
        "id": item.achievement.id,
        "name": item.achievement.name,
        "description": item.achievement.description,
        "points": item.points,
        "earned_on": item.earned_on,
    }


def _progress_payload(p: ach.Progress) -> dict:
    return {
        "id": p.achievement.id,
        "name": p.achievement.name,
        "description": p.achievement.description,
        "points": p.achievement.points,
        "current": p.current,
        "target": p.target,
        "remaining": p.remaining,
        "percent": p.percent,
        "unit": p.unit,
    }


async def _award_stars(username: str, grants: list[dict]) -> dict:
    """Bank points as stars in the geo ledger.

    Stars are recorded in geo first and any downstream write-through is geo's
    problem, not ours: a Skylight outage must not cost a reader their badge.
    A geo outage is logged and reported rather than swallowed.
    """
    if not grants:
        return {"granted": 0, "status": "nothing to award"}
    if not GEO_SVC_URL:
        log.warning("[Bible] GEO_SVC_URL is not resolved; %d star grant(s) not sent", len(grants))
        return {"granted": 0, "status": "geo service is not configured; points were banked but no stars were sent"}
    granted = 0
    failures: list[str] = []
    try:
        async with aiohttp.ClientSession() as client:
            for grant in grants:
                try:
                    async with client.post(
                        f"{GEO_SVC_URL}/api/geo/stars",
                        json={"user_id": username, **grant},
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        timeout=aiohttp.ClientTimeout(total=10.0),
                    ) as resp:
                        if resp.status >= 400:
                            failures.append(f"{grant['detail']}: HTTP {resp.status}")
                        else:
                            granted += int(grant["stars"])
                except Exception as exc:
                    failures.append(f"{grant['detail']}: {exc}")
    except Exception as exc:
        failures.append(str(exc))
    status = f"{granted} star(s) banked" if not failures else "; ".join(failures)
    return {"granted": granted, "status": status}


async def _post_cards(cards: list[dict]) -> dict:
    """Post typed cards to the family chat room.

    Reuses the card envelope the family hub already renders. ``card_kind``
    must be one of the envelope kinds the Talk handler accepts (``activity``,
    ``game``, ``creation``, ``system``); anything else is refused there. Off unless FAMILY_CHAT_TOKEN names a
    room, and a failure is reported rather than raised: whatever the card is
    about is already saved, and losing it to a chat outage would be worse than
    silence.
    """
    if not cards:
        return {"posted": 0, "status": "nothing to announce"}
    from services import config as cfg

    token = cfg.runtime_value("FAMILY_CHAT_TOKEN", "FAMILY_CHAT_TOKEN", "")
    if not token:
        return {"posted": 0, "status": "FAMILY_CHAT_TOKEN is not set; no family chat card posted"}
    if not EXECUTION_SVC_URL:
        return {"posted": 0, "status": "execution service is not configured; no family chat card posted"}
    posted = 0
    failures: list[str] = []
    try:
        async with aiohttp.ClientSession() as client:
            for card in cards:
                body = {"action": "post_card", "token": token, **card}
                try:
                    async with client.post(
                        f"{EXECUTION_SVC_URL}/execute/talk",
                        json={"user_context": {"user": "jarvis"}, **body},
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        timeout=aiohttp.ClientTimeout(total=10.0),
                    ) as resp:
                        result = await resp.json(content_type=None) if resp.status < 400 else None
                        if resp.status >= 400:
                            failures.append(f"{card.get('card_title')}: HTTP {resp.status}")
                        elif isinstance(result, dict) and result.get("status") == "FAILURE":
                            # The handler refuses with a 200 and says why.
                            failures.append(f"{card.get('card_title')}: {result.get('message')}")
                        else:
                            posted += 1
                except Exception as exc:
                    failures.append(f"{card.get('card_title')}: {exc}")
    except Exception as exc:
        failures.append(str(exc))
    status = f"{posted} card(s) posted" if not failures else "; ".join(failures)
    return {"posted": posted, "status": status}


async def _announce(username: str, fresh: list[ach.Earned]) -> dict:
    """Tell the family's chat room when a reader earns a badge."""
    return await _post_cards(
        [
            {
                "message": f"{username} unlocked {item.achievement.name}",
                "card_kind": "activity",
                "card_title": item.achievement.name,
                "card_detail": item.achievement.description or None,
                "card_stars": item.points,
                "card_stats": [{"label": "Points", "value": str(item.points)}],
            }
            for item in fresh
        ]
    )


#: Stand-in viewer for "the whole family": only a circle-wide share admits it.
_FAMILY_VIEWER = "__family__"


async def _share_card(username: str, card: dict) -> dict:
    """Post an activity card only for a reader who shares Bible activity with
    the whole family. A score or a finished plan is the reader's to share; one
    who has not opted in is simply not announced."""
    if await _consent(username, _FAMILY_VIEWER, "bible") is not True:
        return {"posted": 0, "status": "not shared with the family"}
    return await _post_cards([card])


# family sharing


@app.get("/activity/summary")
async def activity_summary(
    username: str = Query(..., description="Reader whose summary is being read"),
    target: str = Query(..., description="Caller; cross-user reads need consent"),
    session: Session = Depends(get_session),
):
    """Reading totals for one reader, visible only with their consent.

    Mirrors geo's ``/api/geo/activity/summary`` contract exactly: a missing
    consent row is a 404, never an empty answer, so an unshared reader cannot be
    distinguished from a reader with nothing to show. Contents are counts and
    badge names only -- never what was read, marked, or asked.
    """
    if target != username:
        consent = await _consent(target, username, "bible")
        if consent is not True:
            raise HTTPException(
                status_code=404,
                detail="That reader has not shared their Bible activity.",
            )
    picture = metrics.compute(session, username)
    definitions = {d.id: d for d in ach.load_definitions()}
    earned = session.exec(
        select(AchievementEarned).where(AchievementEarned.username == username)
    ).all()
    return {
        "username": username,
        "days_read": picture["days_read"],
        "chapters_read": picture["metrics"]["chapters_total"],
        "books_read": picture["metrics"]["books_read"],
        "read_streak_current": picture["read_streak_current"],
        "read_streak_longest": picture["read_streak_longest"],
        "achievements": [
            {"id": row.achievement_id, "name": definitions[row.achievement_id].name}
            for row in earned
            if row.achievement_id in definitions
        ],
        "points": sum(row.points for row in earned),
    }


async def _consent(owner: str, viewer: str, scope: str) -> bool | None:
    """Whether ``viewer`` may see ``owner``'s activity in ``scope``.

    Returns ``None`` when Identity cannot be reached, so callers can refuse
    rather than guess: an unreachable consent service must never widen access.
    """
    rows = await _sharing_rows()
    if rows is None:
        return None
    data = next((r for r in rows if r.get("username") == owner), None)
    if data is None or not data.get("enabled"):
        return False
    if scope not in (data.get("share") or []):
        return False
    if data.get("audience") == "users":
        return viewer in (data.get("user_ids") or [])
    return True


@app.get("/activity/feed")
async def activity_feed(
    viewer: str = Query(...),
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_session),
):
    """Family reading activity, opt-in members only.

    Members who have not opted in are simply absent from the feed -- a feed is a
    roll call, and failing the whole request over one private reader would be a
    worse product than omitting them.
    """
    settings = await _sharing_settings()
    if not settings:
        return {"entries": [], "members": [], "note": "No one has shared Bible activity yet."}
    entries = []
    for row in settings:
        if row["username"] == viewer:
            entries.append(await activity_summary(username=row["username"], target=viewer, session=session))
            continue
        if not await _consent(row["username"], viewer, "bible"):
            continue
        entries.append(await activity_summary(username=row["username"], target=viewer, session=session))
    entries.sort(key=lambda e: (-e["read_streak_current"], -e["days_read"]))
    return {"entries": entries[:limit], "members": [e["username"] for e in entries[:limit]], "count": len(entries[:limit])}


async def _sharing_rows() -> list[dict] | None:
    """Every stored sharing preference, from Identity; ``None`` if unreachable.

    Identity answers ``{"users": [{"username", "enabled", "audience",
    "user_ids", "share"}, ...]}`` for everyone at once (the same payload geo
    reads); a user with no row has never opted in and is simply absent.
    """
    if not IDENTITY_SVC_URL:
        log.warning("[Bible] IDENTITY_SVC_URL is not resolved; sharing is unavailable")
        return None
    try:
        async with aiohttp.ClientSession() as client, client.get(
            f"{IDENTITY_SVC_URL}/api/internal/activity-sharing",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=10.0),
        ) as resp:
            if resp.status >= 400:
                log.warning("[Bible] sharing lookup failed: HTTP %s", resp.status)
                return None
            data = await resp.json()
    except Exception as exc:
        log.warning("[Bible] sharing lookup errored: %s", exc)
        return None
    rows = data.get("users") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        log.warning("[Bible] sharing lookup returned an unexpected shape")
        return None
    return [r for r in rows if isinstance(r, dict) and r.get("username")]


async def _sharing_settings() -> list[dict]:
    """Every sharing row that exists (empty when Identity cannot be reached)."""
    return await _sharing_rows() or []


@app.get("/blb/link")
def blb_link(ref: str = Query(...), tool: str = Query(default=""), version: str = Query(default="")) -> dict:
    """Build a Blue Letter Bible deep link.

    blb.org has no API -- its official surface is web pages and the free
    ScriptTagger asset. We link out and never scrape, so the only thing to get
    right is a correct URL (see ``blb_links`` for the verified scheme). An unset
    ``blb_base_url`` is a configuration error, not an invitation to guess
    ``blb.org``. ``tool=interlinear`` opens the verse on its Interlinear tab.
    """
    if not BLB_BASE_URL:
        raise HTTPException(
            status_code=503,
            detail="blb_base_url is not configured. Set the BLB_BASE_URL environment variable "
            "or the blb_base_url setting to the Blue Letter Bible base URL.",
        )
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    first = spans[0]
    chapter = None if first.whole_book else first.chapter_start
    verse = None if first.whole_book else first.verse_start
    kind = tool.strip("/").lower().split("/")[0]
    if kind and kind != "interlinear":
        raise HTTPException(status_code=400, detail=f"Unknown Blue Letter Bible tool {tool!r}; use 'interlinear'.")
    build = blb_links.interlinear_path if kind == "interlinear" else blb_links.verse_path
    path = build(first.book, chapter, verse, version)
    return {"ref": ref, "url": f"{BLB_BASE_URL.rstrip('/')}{path}", "tool": kind or None}


@app.get("/interlinear")
def interlinear_for(ref: str = Query(...), session: Session = Depends(get_session)) -> dict:
    """The imported word-by-word interlinear for a passage, when there is one.

    ``available`` is false (never invented words) when nothing is imported for
    it; the reader then opens Blue Letter Bible's interlinear instead. One
    chapter at most, since a word table is read a verse or two at a time.
    """
    try:
        spans = parse_reference(ref)
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    first = spans[0]
    if first.whole_book:
        raise HTTPException(status_code=400, detail="Name a chapter or verse for an interlinear, not a whole book.")
    chapter = first.chapter_start
    start = first.verse_start
    # A whole chapter, or a span running into the next one, stops at this
    # chapter's end; one chapter is the most a word table is read at once.
    same_chapter = first.verse_end is not None and first.resolved_chapter_end == chapter
    end = first.verse_end if same_chapter else 999
    rows = interlinear.verses_for(session, first.book, chapter, start, end)
    label = book_table.book(first.book)["name"]
    base = (BLB_BASE_URL or "").rstrip("/")

    def _with_lexicon(words: list[dict]) -> list[dict]:
        for word in words:
            path = blb_links.lexicon_path(word.get("s", "")) if base else None
            if path:
                word["x"] = f"{base}{path}"
        return words

    return {
        "ref": ref,
        "available": bool(rows),
        "attribution": interlinear.ATTRIBUTION if rows else None,
        "verses": [
            {
                "reference": f"{label} {row.chapter}:{row.verse}",
                "language": row.language,
                "words": _with_lexicon(json.loads(row.words)),
            }
            for row in rows
        ],
    }


@app.get("/admin/interlinear")
def admin_interlinear(session: Session = Depends(get_session)) -> dict:
    """Which books have an imported interlinear."""
    return interlinear.coverage(session)


def _admin_interlinear_import(path: str, label: str) -> dict:
    started = time.monotonic()
    with Session(_db()) as session:
        with open(path, encoding="utf-8-sig", errors="strict") as handle:
            result = interlinear.import_lines(session, handle, label)
        ok = result.verses > 0
        message = (
            f"Imported {result.verses} verses ({result.words} words) across {len(result.books)} books."
            if ok
            else "No interlinear rows were found. Expected a STEPBible TAGNT or TAHOT file."
        )
        if result.unknown_books:
            message += f" Skipped unknown book codes: {', '.join(result.unknown_books)}."
        session.add(
            ImportRun(
                source=label,
                kind="interlinear",
                code="interlinear",
                name=label,
                status="succeeded" if ok else "failed",
                message=message,
                verse_count=result.verses,
                book_count=len(result.books),
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        )
        session.commit()
        return {
            "status": "succeeded" if ok else "failed",
            "message": message,
            "verses": result.verses,
            "words": result.words,
            "imported_books": result.books,
            "coverage": interlinear.coverage(session),
        }


@app.post("/admin/interlinear/upload")
async def admin_interlinear_upload(file: UploadFile = File(...)) -> JSONResponse:
    """Import a STEPBible TAGNT/TAHOT file (one testament section per file).

    The upload is kept in the import directory beside the Bibles, so the same
    file can be re-imported after an update without uploading it again.
    """
    directory = _import_dir() / "interlinear"
    directory.mkdir(parents=True, exist_ok=True)
    filename = Path(str(file.filename or "")).name or "interlinear.txt"
    if Path(filename).suffix.lower() not in {".txt", ".tsv"}:
        raise HTTPException(status_code=400, detail=f"{filename} is not a STEPBible tagged text (.txt/.tsv).")
    destination = directory / filename
    written = 0
    with destination.open("wb") as handle:
        while chunk := await file.read(1024 * 1024):
            written += len(chunk)
            if written > importer.MAX_UPLOAD_BYTES:
                handle.close()
                destination.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="That file is larger than the import limit.")
            handle.write(chunk)
    try:
        report = await run_in_threadpool(_admin_interlinear_import, str(destination), filename)
    except UnicodeDecodeError:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"{filename} is not UTF-8 text.") from None
    return JSONResponse(status_code=200 if report["status"] == "succeeded" else 422, content=report)


@app.get("/daily")
def daily(
    username: str | None = Query(default=None),
    work: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    """One call that fills the home screen: verse, devotional, streaks, badges.

    The dashboard widget and the Android home screen both read this so neither
    has to make four round trips to paint one card.
    """
    verse = _verse_of_day(session)
    if work and work.startswith("book:"):
        try:
            book_id = int(work.split(":", 1)[1])
            entry = book_import.devotional_for_day(session, book_id, _doy(date.today()))
        except ValueError:
            entry = None
        devotional_entry = {
            "day": date.today().isoformat(),
            "day_of_year": _doy(date.today()),
            "entry": entry,
            "source": "library" if entry else None,
            "skipped": [] if entry else [{"source": "book", "reason": "No reading for this day."}],
        }
    else:
        devotional_entry = devotional_registry.daily(work=work)
    payload: dict = {
        "day": date.today().isoformat(),
        "verse_of_day": verse,
        "devotional": devotional_entry,
        "sources": devotional_registry.describe_sources(),
    }
    if username:
        picture = metrics.compute(session, username)
        payload["streaks"] = {
            "read_streak_current": picture["read_streak_current"],
            "read_streak_longest": picture["read_streak_longest"],
            "open_streak_current": picture["open_streak_current"],
            "days_read": picture["days_read"],
            "chapters_read": picture["metrics"]["chapters_total"],
            "grace_day_used": picture["grace_day_used"],
        }
        payload["position"] = picture["position"]
        # The plan line and the memory line on the home card: today's reading
        # for each plan in progress, and how many verses are due.
        enrolled = session.exec(
            select(PlanEnrollment).where(PlanEnrollment.username == username, PlanEnrollment.active == True)  # noqa: E712
        ).all()
        payload["plans"] = [
            {k: v for k, v in _enrollment_payload(row).items() if k in ("plan_id", "name", "percent", "behind", "today", "finished")}
            for row in enrolled
        ]
        today = date.today().isoformat()
        payload["memory_due"] = sum(1 for r in _my_memory(session, username) if r.due_on <= today)
    return payload


def _verse_of_day(session: Session) -> dict:
    try:
        verse = votd.pick(session)
    except LookupError as exc:
        return {"error": str(exc)}
    verse["context"] = verse_context.cached_payload(session, verse)
    return verse

# admin: installing translations and study Bibles


async def _live_settings() -> dict[str, str]:
    """Runtime settings from Identity, read when they are needed.

    ``resolve_runtime_config()`` only rewrites the module globals once, at
    startup, so a key an admin saves in the app would otherwise sit unused until
    the next restart. Anything that must react to a setting being changed at
    runtime reads it here instead. An unreachable Identity is reported and the
    caller falls back to the boot-time value rather than pretending it is empty.
    """
    if not IDENTITY_SVC_URL:
        log.warning("[Bible] IDENTITY_SVC_URL is not resolved; runtime settings are unavailable")
        return {}
    try:
        async with aiohttp.ClientSession() as client, client.get(
            f"{IDENTITY_SVC_URL}/api/settings",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=10.0),
        ) as resp:
            if resp.status >= 400:
                log.warning("[Bible] runtime settings lookup failed: HTTP %s", resp.status)
                return {}
            data = await resp.json()
    except Exception as exc:
        log.warning("[Bible] runtime settings lookup errored: %s", exc)
        return {}
    rows = data.get("settings") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return {}
    return {
        str(row["key"]): str(row.get("value") or "")
        for row in rows
        if isinstance(row, dict) and row.get("key")
    }


async def _provider_registry() -> providers.ProviderRegistry:
    """Build the provider registry from the *live* configuration.

    Read at call time rather than at import time, because ``resolve_runtime_config()``
    rewrites these module globals at boot and an admin who has just set a key
    should not have to restart the service. The key is fetched from Identity so a
    key saved in the app works immediately; the environment value is the fallback
    for an install with no Identity, and a blank setting never clears a key that
    the environment already supplied.
    """
    import services.config as cfg

    settings = {"bible_api_key": cfg.BIBLE_API_KEY}
    live = await _live_settings()
    if "bible_api_key" in live:
        settings["bible_api_key"] = live["bible_api_key"] or cfg.BIBLE_API_KEY or ""
    try:
        entries = providers.load_provider_config()
    except CorpusError as exc:
        log.warning("translation providers unavailable: %s", exc)
        return providers.ProviderRegistry(entries=[])
    return providers.build_registry(entries, settings=settings)


def _import_dir() -> Path:
    """Where uploads and fetched provider text are kept.

    No default: an unset ``BIBLE_IMPORT_DIR`` is a 503 naming the setting,
    because writing Bible files somewhere arbitrary is how a container fills up
    with three copies of the same 16 MB e-book nobody can find.
    """
    import services.config as cfg

    directory = cfg.BIBLE_IMPORT_DIR
    if not str(directory or "").strip():
        raise HTTPException(
            status_code=503,
            detail=(
                "BIBLE_IMPORT_DIR is not set, so this service has nowhere to put an "
                "uploaded Bible. Set the bible_import_dir global setting (or the "
                "BIBLE_IMPORT_DIR environment variable) to a path on a mounted volume."
            ),
        )
    path = Path(str(directory)).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


class ImportRequest(BaseModel):
    """An install request. Either ``provider`` or ``source_path`` must be set."""

    code: str = Field(..., description="Manifest code, e.g. 'esv' or 'nkjv'")
    provider: str = Field(default="", description="Provider code, e.g. 'api.bible'")
    provider_id: str = Field(default="", description="Which translation at that provider")
    source_path: str = Field(default="", description="A path on this service's filesystem")
    library_path: str = Field(
        default="",
        description="A file in the Nextcloud book library; fetched and then imported",
    )
    kind: str = Field(default="", description="json, pdf or epub; detected when blank")
    name: str = Field(default="")
    sha256: str = Field(default="")
    edition: str = Field(default="", description="Study Bible code; defaults to the translation")
    edition_name: str = Field(default="")
    publisher: str = Field(default="")
    rights_holder: str = Field(default="")
    import_notes: bool = Field(default=False)
    dry_run: bool = Field(
        default=False,
        description="Fetch one book to prove the parsing, then install nothing",
    )
    budget: int | None = Field(
        default=None,
        description="Refuse this run if it would need more than this many new requests",
    )


def _plan_from(payload: ImportRequest, *, source_path: str | None = None) -> importer.ImportPlan:
    kind = str(payload.kind or "").strip().lower()
    if kind and kind not in importer.KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"{payload.kind!r} is not a kind this service can import. Choose one of: "
            + ", ".join(importer.KINDS),
        )
    return importer.ImportPlan(
        code=str(payload.code or "").strip().lower(),
        kind=kind,
        name=str(payload.name or "").strip(),
        source_path=str(payload.source_path or source_path or "").strip(),
        library_path=str(payload.library_path or "").strip(),
        sha256=str(payload.sha256 or "").strip().lower(),
        edition=str(payload.edition or "").strip(),
        edition_name=str(payload.edition_name or "").strip(),
        publisher=str(payload.publisher or "").strip(),
        rights_holder=str(payload.rights_holder or "").strip(),
        import_notes=bool(payload.import_notes),
        provider=str(payload.provider or "").strip(),
        provider_id=str(payload.provider_id or "").strip(),
        dry_run=bool(payload.dry_run),
        budget=payload.budget,
    )


def _plan_response(report: importer.ImportReport) -> JSONResponse:
    """A refusal is a report, not an exception: show it and record it."""
    return JSONResponse(status_code=200 if report.ok else 422, content=report.as_dict())


def _admin_imports_report(
    registry: providers.ProviderRegistry, library_root: str
) -> dict:
    """The Admin > Bible page body. Runs in a worker thread with its own session.

    SQLite sessions are not safe to share between the event loop and a worker
    thread, so the session is opened here rather than injected, and the caller
    resolves the provider registry and the library root first because those need
    the network and the settings database.
    """
    with Session(_db()) as session:
        try:
            catalogue = corpus.catalogue(session)
            editions = corpus.edition_catalogue(session)
        except CorpusError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        directory = None
        import_dir_error = ""
        try:
            directory = str(_import_dir())
        except HTTPException as exc:
            import_dir_error = str(exc.detail)
        library_error = ""
        if not library_root:
            library_error = (
                f"The {library.LIBRARY_SETTING} global setting is not set, so the "
                f"Nextcloud book library is not available. Set it in Admin > LLM & Settings "
                f"to the folder that holds your Bibles, for example /Books/Text."
            )
        return {
            "default_version": corpus.default_version_code(session),
            "primary": corpus.primary_code(),
            "versions": catalogue,
            "editions": editions,
            "providers": registry.describe(),
            "kinds": list(importer.KINDS),
            "import_dir": directory,
            "import_dir_error": import_dir_error,
            "library_root": library_root,
            "library_setting": library.LIBRARY_SETTING,
            "library_error": library_error,
            "runs": importer.recent_runs(session),
        }


async def _library_root() -> str:
    """The folder in the Nextcloud library that holds Bibles.

    Read from the live settings so an operator who points ``calibre_library_path``
    at their Calibre shelf in Admin sees the shelf immediately. Blank is the
    operator's answer not yet given, never an invitation to guess a folder: a
    guessed shelf reads as an empty library and hides the real one.
    """
    import services.config as cfg

    live = await _live_settings()
    return str(live.get(library.LIBRARY_SETTING) or cfg.CALIBRE_LIBRARY_PATH or "").strip()


def _library_client(root: str) -> library.LibraryClient:
    """A client for the book library, via the storage service.

    Storage is asked for the bytes rather than reading WebDAV here, so the
    Nextcloud password stays in the one place that holds it. An unset storage URL
    is a 503 naming the setting instead of a library that mysteriously lists
    nothing.
    """
    from services.config import INTERNAL_SECRET, STORAGE_SVC_URL

    url = str(STORAGE_SVC_URL or "").strip()
    if not url:
        raise library.LibraryUnavailable(
            "storage_svc_url is not resolved, so the book library cannot be read. Set the "
            "storage_svc_url global setting (or STORAGE_SVC_URL) to the storage service."
        )
    return library.LibraryClient(storage_url=url, internal_secret=str(INTERNAL_SECRET or ""))


async def _library_listing(path: str) -> dict:
    """List one folder of the Nextcloud book library.

    Returns the folder, its parent and every entry it holds, including the files
    this service cannot read. Hiding those would make a shelf holding one
    unreadable e-book look like a shelf with a hole in it, and the reason belongs
    next to the file rather than in a log the operator never opens.
    """
    root = await _library_root()
    if not root:
        raise HTTPException(
            status_code=503,
            detail=(
                f"The {library.LIBRARY_SETTING} global setting is not set, so this "
                "service does not know which shelf of the book library to read. Set "
                "it in Admin > LLM & Settings to the folder that holds your Bibles, for "
                "example /Books/Text."
            ),
        )
    client = _library_client(root)
    try:
        listing = await client.browse(root=root, path=str(path or "").strip())
    except library.LibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except library.LibraryUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "root": root,
        "setting": library.LIBRARY_SETTING,
        **listing.as_dict(),
    }


@app.get("/admin/library")
async def admin_library(path: str = Query(default="")):
    """List one folder of the Nextcloud book library, path in the query string."""
    return await _library_listing(path)


@app.post("/admin/library")
async def admin_library_post(request: Request):
    """The same listing as a POST, which is how the gateway asks for it.

    The operator picks the folder, so the path arrives as a JSON body rather
    than a query string; the GET form remains for curl and anything that
    already has the path encoded.
    """
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail='The body must be a JSON object such as {"path": "Author/Work"}.',
        ) from exc
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=400,
            detail='The body must be a JSON object such as {"path": "Author/Work"}.',
        )
    return await _library_listing(str(body.get("path") or ""))


# --- Bibles tagged "Bible" in the family library (tagged.py) -----------------


async def _tagged_books() -> list[dict]:
    root = await _library_root()
    try:
        return await _library_client(root).tagged_books(root=root)
    except library.LibraryUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/admin/library/tagged")
async def admin_tagged_bibles():
    """Every book tagged "Bible" in Calibre: which translation, which file, installed or not."""
    books = await _tagged_books()

    def describe_all() -> list[dict]:
        with Session(_db()) as session:
            return [tagged.describe(session, book) for book in books]

    rows = await run_in_threadpool(describe_all)
    return {"books": rows, "count": len(rows), "tag": "Bible", "auto_sync_hours": tagged.SYNC_EVERY_S // 3600}


class TaggedInstall(BaseModel):
    #: Install as this translation when the title does not say (or says wrongly).
    code: str = ""


@app.post("/admin/library/tagged/{book_id}/install")
async def admin_install_tagged_bible(book_id: int, payload: TaggedInstall):
    """Install (or reinstall) one tagged Bible through the ordinary importer."""
    book = next((b for b in await _tagged_books() if int(b.get("id") or 0) == book_id), None)
    if book is None:
        raise HTTPException(status_code=404, detail="That book is not tagged Bible in the library.")
    def existing() -> list[tuple[str, str, str]]:
        with Session(_db()) as session:
            return tagged.installed_editions(session)

    known = await run_in_threadpool(existing)
    plan, reason = tagged.plan_for(book, code=payload.code.strip().lower() or None, existing=known)
    if plan is None:
        raise HTTPException(status_code=422, detail=reason)
    response = await run_in_threadpool(_admin_import_run, plan, await _provider_registry())
    if tagged.installed_elsewhere(plan, known) and response.status_code == 200:
        # The same study Bible was installed from another copy; now that this
        # one is in, the other copy's notes go, so nothing is doubled.
        def drop_other_copies() -> int:
            with Session(_db()) as session:
                # Only once this copy has filed notes of its own: a copy whose
                # notes the reader cannot find must not empty the edition.
                own = session.exec(
                    select(func.count()).select_from(StudyNote).where(
                        StudyNote.edition_code == plan.edition,
                        StudyNote.source == plan.source_label()[: study._SOURCE_MAX],
                    )
                ).one()
                if not own:
                    return 0
                result = session.exec(
                    delete(StudyNote).where(
                        StudyNote.edition_code == plan.edition,
                        StudyNote.source != plan.source_label()[: study._SOURCE_MAX],
                    )
                )
                session.commit()
                return int(result.rowcount or 0)

        dropped = await run_in_threadpool(drop_other_copies)
        log.info("[Bible] %s reinstalled from the library; %d notes from another copy removed", plan.edition, dropped)
    return response


# -- Strong's concordance: tagged in the library, read into a lexicon ---------

#: The one concordance install that may run at a time, and how it went.
_concordance_job: dict = {"state": "idle", "book_id": None, "title": "", "message": ""}


async def _tagged_concordances() -> list[dict]:
    root = await _library_root()
    client = _library_client(root)
    books: dict[int, dict] = {}
    try:
        for tag in ("concordance", "strong's", "strongs"):
            for book in await client.tagged_books(root=root, tag=tag):
                books.setdefault(int(book.get("id") or 0), book)
    except library.LibraryUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return list(books.values())


def _concordance_pdf(book: dict) -> str | None:
    return next((str(f["path"]) for f in book.get("files") or [] if str(f.get("format")).upper() == "PDF"), None)


def _describe_concordance(session: Session, book: dict, installed_source: str) -> dict:
    path = _concordance_pdf(book)
    source = tagged.source_of(path) if path else ""
    run = tagged.last_run(session, path) if path else None
    if _concordance_job["state"] == "running" and _concordance_job["book_id"] == book.get("id"):
        state, reason = "installing", "Reading the dictionaries and the concordance; this takes several minutes."
    elif path and installed_source == source:
        state, reason = "installed", ""
    elif not path:
        state, reason = "needs attention", "Only a PDF of a Strong's concordance can be read."
    elif run is not None and run.status != "succeeded":
        state, reason = "failed", run.message
    else:
        state, reason = "ready", ""
    return {"id": book.get("id"), "title": book.get("title"), "authors": book.get("authors") or [],
            "file": path, "state": state, "reason": reason}


@app.get("/admin/library/concordances")
async def admin_concordances():
    """Books tagged Concordance or Strong's in Calibre, and the one installed."""
    books = await _tagged_concordances()

    def describe_all() -> dict:
        with Session(_db()) as session:
            installed = concordance.status(session)
            return {"installed": installed,
                    "books": [_describe_concordance(session, b, installed["source"]) for b in books]}

    out = await run_in_threadpool(describe_all)
    return {**out, "job": dict(_concordance_job), "tags": ["Concordance", "Strong's"]}


async def _install_concordance(book: dict) -> None:
    path = _concordance_pdf(book)
    if not path:
        return
    _concordance_job.update(state="running", book_id=book.get("id"), title=book.get("title") or "", message="")
    started = time.monotonic()
    destination = _import_dir() / "concordance" / library.candidate_names(path)
    status, message, counts = "failed", "", {}
    try:
        root = await _library_root()
        await _library_client(root).download(root=root, path=path, destination=destination)
        pages = await run_in_threadpool(concordance.pdf_pages, str(destination))

        def write() -> dict:
            with Session(_db()) as session:
                return concordance.install(session, pages, source=tagged.source_of(path))

        counts = await run_in_threadpool(write)
        status = "succeeded"
        message = (f"Installed {counts['hebrew']} Hebrew and {counts['greek']} Greek entries "
                   f"and {counts['occurrences']} verse references from {book.get('title')}.")
    except Exception as exc:  # a refused or unreadable file is reported, not raised into the loop
        message = f"{book.get('title')} could not be installed as a concordance: {exc}"
        log.warning("[Bible] %s", message)
    finally:
        destination.unlink(missing_ok=True)

    def record() -> None:
        with Session(_db()) as session:
            session.add(ImportRun(source=tagged.source_of(path), kind="concordance", code="strongs",
                                  name=str(book.get("title") or ""), status=status, message=message,
                                  note_count=int(counts.get("entries", 0)),
                                  duration_ms=int((time.monotonic() - started) * 1000)))
            session.commit()

    await run_in_threadpool(record)
    _concordance_job.update(state="idle" if status == "succeeded" else "failed", message=message)


@app.post("/admin/library/concordances/{book_id}/install", status_code=202)
async def admin_install_concordance(book_id: int):
    """Read one tagged concordance into the lexicon, in the background."""
    if _concordance_job["state"] == "running":
        raise HTTPException(status_code=409, detail=f"{_concordance_job['title']} is still being installed.")
    book = next((b for b in await _tagged_concordances() if int(b.get("id") or 0) == book_id), None)
    if book is None:
        raise HTTPException(status_code=404, detail="That book is not tagged Concordance or Strong's in the library.")
    if not _concordance_pdf(book):
        raise HTTPException(status_code=422, detail="Only a PDF of a Strong's concordance can be read.")
    _concordance_job.update(state="running", book_id=book_id, title=book.get("title") or "", message="")
    asyncio.create_task(_install_concordance(book))  # noqa: RUF006 -- tracked in _concordance_job
    return {"state": "running", "title": book.get("title")}


async def _sync_concordance() -> None:
    """Install a tagged concordance when none is, once per file."""
    def needed() -> bool:
        with Session(_db()) as session:
            return not concordance.status(session)["installed"]

    if _concordance_job["state"] == "running" or not await run_in_threadpool(needed):
        return
    for book in await _tagged_concordances():
        path = _concordance_pdf(book)

        def tried(path: str | None = path) -> bool:
            with Session(_db()) as session:
                return path is None or tagged.last_run(session, path) is not None

        if not await run_in_threadpool(tried):
            await _install_concordance(book)
            return


# -- the lexicon a reader opens from a word -----------------------------------

@app.get("/lexicon/status")
def lexicon_status(session: Session = Depends(get_session)) -> dict:
    return concordance.status(session)


@app.get("/lexicon/verse")
def lexicon_verse(ref: str = Query(...), session: Session = Depends(get_session)) -> dict:
    """The words of one verse with their Strong's numbers and short definitions."""
    try:
        span = parse_reference(ref)[0]
    except ReferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if span.whole_book:
        raise HTTPException(status_code=400, detail="Name one verse for a word study.")
    label = book_table.book(span.book)["name"]
    out = concordance.verse_words(session, span.book, span.chapter_start, span.verse_start)
    kjv = concordance.verse_tokens(session, span.book, span.chapter_start, span.verse_start)
    return {"reference": f"{label} {span.chapter_start}:{span.verse_start}", **out,
            "text_version": kjv["version"], "tokens": kjv["tokens"]}


@app.get("/lexicon/search")
def lexicon_search(q: str = Query(..., max_length=80), session: Session = Depends(get_session)) -> dict:
    return {"query": q, "results": concordance.search(session, q)}


@app.get("/lexicon/{strongs}")
def lexicon_entry(
    strongs: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> dict:
    """One Strong's entry, BLB-style: definition, KJV renderings and where it is used."""
    found = concordance.entry(session, strongs)
    if found is None:
        raise HTTPException(status_code=404, detail=f"{strongs} is not in the installed concordance.")
    path = blb_links.lexicon_path(found["strongs"])
    base = (BLB_BASE_URL or "").rstrip("/")
    return {**found, "blb_url": f"{base}{path}" if base and path else None,
            "occurrences": concordance.verses(session, found["strongs"], limit=limit, offset=offset)}


async def _sync_tagged() -> int:
    """Install every tagged Bible not yet tried from its file. Returns how many ran."""
    books = await _tagged_books()

    def plans() -> list[importer.ImportPlan]:
        with Session(_db()) as session:
            return tagged.due(session, books)

    todo = await run_in_threadpool(plans)
    registry = await _provider_registry()
    for plan in todo:
        log.info("[Bible] installing tagged Bible %s as %s (%s)", plan.library_path, plan.code, plan.edition)
        await run_in_threadpool(_admin_import_run, plan, registry)
    return len(todo)


@app.post("/admin/library/tagged/sync")
async def admin_sync_tagged_bibles():
    """Look for newly tagged Bibles now instead of at the next sync."""
    return {"installed": await _sync_tagged()}


async def _tagged_sync_loop() -> None:
    """Every few hours, install any Bible newly tagged in the library."""
    await asyncio.sleep(120)
    while True:
        try:
            ran = await _sync_tagged()
            if ran:
                log.info("[Bible] tagged-Bible sync installed %d book(s)", ran)
            await _sync_concordance()
        except HTTPException as exc:  # no library configured, storage down: try later
            log.info("[Bible] tagged-Bible sync skipped: %s", exc.detail)
        except Exception as exc:
            log.warning("[Bible] tagged-Bible sync failed: %s", exc)
        await asyncio.sleep(tagged.SYNC_EVERY_S)


@app.get("/admin/imports")
async def admin_imports():
    """Everything needed to install something: the catalogue, the providers, the history."""
    return await run_in_threadpool(
        _admin_imports_report, await _provider_registry(), await _library_root()
    )


@app.get("/admin/providers/{code}/translations")
async def admin_provider_translations(code: str):
    """Ask one provider what translations it can supply.

    Deliberately a separate call. Listing the catalogue must never need the
    network, so the providers appear on this page without any of them being
    reachable, and an unreachable provider produces one honest message in one
    place instead of a page that will not load.
    """
    registry = await _provider_registry()
    try:
        provider = registry.get(code)
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        found = await provider.translations()
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ProviderUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "provider": provider.describe(),
        "translations": [item.as_dict() for item in found],
        "count": len(found),
    }


@app.get("/admin/providers/{code}/estimate")
async def admin_provider_estimate(code: str, translation_id: str = ""):
    """Say what installing this translation would cost before spending anything.

    A whole Bible is about 1,189 chapter requests on api.bible's free plan, and
    that plan allows about 5,000 a month, so the number of requests an install
    will use is the single most important thing to know before pressing the
    button. Everything already cached is counted as zero, which means a
    translation that has been fetched once can be re-installed forever for free.
    """
    registry = await _provider_registry()
    try:
        provider = registry.get(code)
        cache = importer.build_cache(provider, str(translation_id or "").strip() or "unknown")
        result = await provider.estimate(str(translation_id or "").strip(), cache=cache)
    except ProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ProviderUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        budget = provider_cache.call_budget()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result["budget"] = budget
    result["within_budget"] = budget is None or int(result["remaining"]) <= budget
    result["cache_enabled"] = cache.enabled
    if not cache.enabled:
        result["cache_warning"] = cache.reason
    return result


def _admin_import_run(plan: importer.ImportPlan, registry: providers.ProviderRegistry) -> JSONResponse:
    """Install a planned import. Runs in a worker thread with its own session."""
    with Session(_db()) as session:
        try:
            directory = _import_dir()
        except HTTPException as exc:
            if plan.provider:
                raise
            report = importer.ImportReport(
                status="failed", kind=plan.kind, code=plan.code, source=plan.source_label(), message=str(exc.detail)
            )
            importer._record(session, plan, report, 0)
            return _plan_response(report)
        report = importer.run(session, plan, registry=registry, import_dir=directory)
        return _plan_response(report)


@app.post("/admin/imports")
async def admin_import(payload: ImportRequest):
    """Install a translation from a file on disk or from an online provider.

    Deliberately returns the report with 200 on success and 422 on a refusal
    rather than raising: the refusal text is the thing the operator needs, and
    a 4xx body here would look like the request itself was malformed.
    """
    return await run_in_threadpool(_admin_import_run, _plan_from(payload), await _provider_registry())


def _admin_import_upload_run(plan: importer.ImportPlan, directory: str, label: str) -> JSONResponse:
    """Install a staged upload. Runs in a worker thread with its own session."""
    with Session(_db()) as session:
        report = importer.run(session, plan, import_dir=Path(directory))
        report.log.insert(0, label)
        return _plan_response(report)


@app.post("/admin/imports/upload")
async def admin_import_upload(
    file: UploadFile = File(...),
    code: str = Form(...),
    kind: str = Form(default=""),
    name: str = Form(default=""),
    sha256: str = Form(default=""),
    edition: str = Form(default=""),
    edition_name: str = Form(default=""),
    publisher: str = Form(default=""),
    rights_holder: str = Form(default=""),
    import_notes: bool = Form(default=False),
):
    """Store an uploaded Bible in the import directory and install it from there.

    The upload is written first and then handed to the same importer as any
    other file, so an upload and a ``source_path`` import produce identical
    reports and identical refusals.
    """
    directory = _import_dir()
    filename = Path(str(file.filename or "")).name or "upload"
    suffix = Path(filename).suffix.lower()
    if suffix not in importer.SUFFIX_KINDS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{filename} is not a Bible file this service can read. "
                f"Supported extensions: {', '.join(sorted(importer.SUFFIX_KINDS))}."
            ),
        )
    destination = directory / f"{code.strip().lower() or 'upload'}{suffix}"
    written = 0
    try:
        with destination.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > importer.MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"That file is larger than the {importer.MAX_UPLOAD_BYTES // (1024 * 1024)} MB "
                            "import limit. Nothing was installed."
                        ),
                    )
                handle.write(chunk)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except OSError as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(
            status_code=503, detail=f"Could not write {destination} ({exc!s}). Is BIBLE_IMPORT_DIR writable?"
        ) from exc

    plan = _plan_from(
        ImportRequest(
            code=code,
            kind=kind or importer.detect_kind(destination),
            name=name,
            sha256=sha256,
            edition=edition,
            edition_name=edition_name,
            publisher=publisher,
            rights_holder=rights_holder,
            import_notes=import_notes,
        ),
        source_path=str(destination),
    )
    label = f"Uploaded {filename} to {destination} ({written} bytes)."
    return await run_in_threadpool(_admin_import_upload_run, plan, str(directory), label)


# Imported PDF/EPUB books live in their own router; importing it here, after
# the shared session/import helpers exist, avoids a circular import while still
# keeping the book contract in its own module.
from services.bible import book_routes  # noqa: E402

app.include_router(book_routes.router)


# The account export and restore (docs/ACCOUNT_EXPORT.md), behind the middleware above.
from services.bible import account_export as _account_export  # noqa: E402
from services.common.account_data import account_router as _account_router  # noqa: E402

app.include_router(_account_router("bible", _account_export.specs, get_session))


# --- Parent-approved stories & homework helper --------------------------------
# Parent-chosen stories (source set, read-aloud via TTS chain) and homework
# help (study-ask pattern with parent-selected reading depth + parent visibility;
# no unsolicited AI disclaimers or gatekeeping).


class StorySourceCreate(BaseModel):
    """Create a parent-approved story source for a child."""
    child_username: str = Field(..., description="The child this story is for")
    title: str = Field(..., min_length=1, max_length=100, description="Child-friendly title")
    source_type: str = Field(..., pattern="^(bible|imported_book)$")
    # Bible source fields
    bible_reference: str = Field(default="")
    bible_version: str = Field(default="")
    bible_edition: str = Field(default="")
    # Imported book source fields
    book_id: int | None = Field(default=None)
    book_ordinal: int | None = Field(default=None)
    # Optional reading depth override
    reading_depth: str | None = Field(default=None, pattern="^(child|teen|adult)$")
    display_order: int = Field(default=0)


class StorySourceUpdate(BaseModel):
    """Update a parent-approved story source."""
    title: str | None = Field(default=None, min_length=1, max_length=100)
    bible_reference: str | None = None
    bible_version: str | None = None
    bible_edition: str | None = None
    book_id: int | None = None
    book_ordinal: int | None = None
    reading_depth: str | None = Field(default=None, pattern="^(child|teen|adult)$")
    is_active: bool | None = None
    display_order: int | None = None


class StorySourceResponse(BaseModel):
    """A parent-approved story source as returned to parents and children."""
    id: int
    parent_username: str
    child_username: str
    title: str
    source_type: str
    bible_reference: str
    bible_version: str
    bible_edition: str
    book_id: int | None
    book_ordinal: int | None
    reading_depth: str | None
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


async def _fetch_identity_roster() -> dict[str, dict]:
    """Fetch the household roster from Identity, keyed by lowercase username."""
    from services.common.notify import _family_user_rows

    rows = await _family_user_rows(identity=IDENTITY_SVC_URL, secret=INTERNAL_SECRET)
    if rows is None:
        raise HTTPException(status_code=503, detail="Identity service unavailable")
    return {
        str(row.get("username") or "").strip().lower(): row
        for row in rows
        if row.get("username")
    }


def _is_parent_of_child(roster: dict[str, dict], actor_username: str, child: dict) -> bool:
    """Canonical parent-of-minor check matching Identity's may_view_raw_data rule."""
    actor_key = actor_username.strip().lower()
    child_key = str(child.get("username") or "").strip().lower()
    if not actor_key or actor_key == child_key:
        return False
    if (child.get("family_role") or "other") not in MINOR_FAMILY_ROLES:
        return False
    actor = roster.get(actor_key)
    if not actor:
        return False
    if actor.get("is_admin") or actor.get("family_role") == "father":
        return True
    if actor.get("family_role") == "mother":
        mother = str(child.get("mother_username") or "").strip().lower()
        return not mother or mother == actor_key
    return False


async def _require_parent_of_child(parent_username: str, child_username: str) -> dict:
    """Verify via Identity that parent_username is a parent of minor child_username."""
    roster = await _fetch_identity_roster()
    child = roster.get(child_username.strip().lower())
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    if (child.get("family_role") or "other") not in MINOR_FAMILY_ROLES:
        raise HTTPException(status_code=400, detail="Story sources are only for minor children")
    if not _is_parent_of_child(roster, parent_username, child):
        raise HTTPException(status_code=403, detail="Only this child's parents can manage their story sources")
    return child


def _default_depth_for_user(user_row: dict | None) -> str:
    role = (user_row or {}).get("family_role") or "other"
    if role == "child":
        return "child"
    if role == "teen":
        return "teen"
    return "adult"


@app.post("/story-sources", response_model=StorySourceResponse)
async def create_story_source(
    body: StorySourceCreate,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """Create a parent-approved story source for a child. Parent only."""
    await _require_parent_of_child(username, body.child_username)
    # Validate Bible source
    if body.source_type == "bible":
        if not body.bible_reference or not body.bible_version:
            raise HTTPException(status_code=422, detail="Bible source requires reference and version")
        # Verify the reference is valid
        try:
            spans = parse_reference(body.bible_reference)
            _ = corpus.fetch_passage(session, body.bible_version, spans)
        except (ReferenceError, CorpusError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid Bible reference or version: {exc}") from exc
        if body.bible_edition:
            edition = session.exec(select(BibleEdition).where(BibleEdition.code == body.bible_edition)).first()
            if not edition or edition.version_code != body.bible_version:
                raise HTTPException(status_code=422, detail="Edition does not match version")
    elif body.source_type == "imported_book":
        if not body.book_id or not body.book_ordinal:
            raise HTTPException(status_code=422, detail="Imported book source requires book_id and book_ordinal")
        book = session.get(ImportedBook, body.book_id)
        if not book:
            raise HTTPException(status_code=404, detail="Book not found")
        chapter = session.exec(
            select(ImportedBookChapter).where(
                ImportedBookChapter.book_id == body.book_id,
                ImportedBookChapter.ordinal == body.book_ordinal,
            )
        ).first()
        if not chapter:
            raise HTTPException(status_code=404, detail="Book chapter not found")
    else:
        raise HTTPException(status_code=422, detail="Unknown source_type")

    source = ParentApprovedStorySource(
        parent_username=username.strip().lower(),
        child_username=body.child_username.strip().lower(),
        title=body.title,
        source_type=body.source_type,
        bible_reference=body.bible_reference,
        bible_version=body.bible_version,
        bible_edition=body.bible_edition,
        book_id=body.book_id,
        book_ordinal=body.book_ordinal,
        reading_depth=body.reading_depth,
        is_active=True,
        display_order=body.display_order,
    )
    session.add(source)
    session.commit()
    session.refresh(source)
    return StorySourceResponse(
        id=source.id,
        parent_username=source.parent_username,
        child_username=source.child_username,
        title=source.title,
        source_type=source.source_type,
        bible_reference=source.bible_reference,
        bible_version=source.bible_version,
        bible_edition=source.bible_edition,
        book_id=source.book_id,
        book_ordinal=source.book_ordinal,
        reading_depth=source.reading_depth,
        is_active=source.is_active,
        display_order=source.display_order,
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


@app.get("/story-sources", response_model=list[StorySourceResponse])
async def list_story_sources(
    child_username: str = Query(...),
    active_only: bool = True,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """List story sources for a child. Parents see all (when active_only=false); child sees only active."""
    roster = await _fetch_identity_roster()
    child_key = child_username.strip().lower()
    child = roster.get(child_key)
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    is_parent = _is_parent_of_child(roster, username, child)
    if not is_parent and username.strip().lower() != child_key:
        raise HTTPException(status_code=403, detail="Only this child or their parents can see story sources")

    query = select(ParentApprovedStorySource).where(
        ParentApprovedStorySource.child_username == child_key
    )
    if not is_parent or active_only:
        query = query.where(ParentApprovedStorySource.is_active == True)  # noqa: E712
    query = query.order_by(ParentApprovedStorySource.display_order, ParentApprovedStorySource.id)
    sources = session.exec(query).all()
    return [
        StorySourceResponse(
            id=s.id,
            parent_username=s.parent_username,
            child_username=s.child_username,
            title=s.title,
            source_type=s.source_type,
            bible_reference=s.bible_reference,
            bible_version=s.bible_version,
            bible_edition=s.bible_edition,
            book_id=s.book_id,
            book_ordinal=s.book_ordinal,
            reading_depth=s.reading_depth,
            is_active=s.is_active,
            display_order=s.display_order,
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in sources
    ]


@app.get("/story-sources/{source_id}", response_model=StorySourceResponse)
async def get_story_source(
    source_id: int,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """Get a story source. Parents or the child can view."""
    source = session.get(ParentApprovedStorySource, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Story source not found")
    roster = await _fetch_identity_roster()
    child = roster.get(source.child_username)
    is_parent = bool(child and _is_parent_of_child(roster, username, child))
    if not is_parent and username.strip().lower() != source.child_username:
        raise HTTPException(status_code=403, detail="Only this child or their parents can view this story source")
    if not is_parent and not source.is_active:
        raise HTTPException(status_code=404, detail="Story source not found")
    return StorySourceResponse(
        id=source.id,
        parent_username=source.parent_username,
        child_username=source.child_username,
        title=source.title,
        source_type=source.source_type,
        bible_reference=source.bible_reference,
        bible_version=source.bible_version,
        bible_edition=source.bible_edition,
        book_id=source.book_id,
        book_ordinal=source.book_ordinal,
        reading_depth=source.reading_depth,
        is_active=source.is_active,
        display_order=source.display_order,
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


@app.put("/story-sources/{source_id}", response_model=StorySourceResponse)
async def update_story_source(
    source_id: int,
    body: StorySourceUpdate,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """Update a story source. Parent only."""
    source = session.get(ParentApprovedStorySource, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Story source not found")
    await _require_parent_of_child(username, source.child_username)
    # Validate updates (source_type cannot be changed)
    if source.source_type == "bible":
        version = body.bible_version or source.bible_version
        reference = body.bible_reference or source.bible_reference
        edition = body.bible_edition if body.bible_edition is not None else source.bible_edition
        if reference and version:
            try:
                spans = parse_reference(reference)
                _ = corpus.fetch_passage(session, version, spans)
            except (ReferenceError, CorpusError) as exc:
                raise HTTPException(status_code=422, detail=f"Invalid Bible reference or version: {exc}") from exc
            if edition:
                ed = session.exec(select(BibleEdition).where(BibleEdition.code == edition)).first()
                if not ed or ed.version_code != version:
                    raise HTTPException(status_code=422, detail="Edition does not match version")
    if source.source_type == "imported_book" and (body.book_id is not None or body.book_ordinal is not None):
        book_id = body.book_id or source.book_id
        book_ordinal = body.book_ordinal or source.book_ordinal
        if book_id and book_ordinal:
            book = session.get(ImportedBook, book_id)
            if not book:
                raise HTTPException(status_code=404, detail="Book not found")
            chapter = session.exec(
                select(ImportedBookChapter).where(
                    ImportedBookChapter.book_id == book_id,
                    ImportedBookChapter.ordinal == book_ordinal,
                )
            ).first()
            if not chapter:
                raise HTTPException(status_code=404, detail="Book chapter not found")
    # Apply updates
    update_data = body.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(source, key, value)
    source.updated_at = utcnow()
    session.add(source)
    session.commit()
    session.refresh(source)
    return StorySourceResponse(
        id=source.id,
        parent_username=source.parent_username,
        child_username=source.child_username,
        title=source.title,
        source_type=source.source_type,
        bible_reference=source.bible_reference,
        bible_version=source.bible_version,
        bible_edition=source.bible_edition,
        book_id=source.book_id,
        book_ordinal=source.book_ordinal,
        reading_depth=source.reading_depth,
        is_active=source.is_active,
        display_order=source.display_order,
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


@app.delete("/story-sources/{source_id}")
async def delete_story_source(
    source_id: int,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """Delete a story source. Parent only."""
    source = session.get(ParentApprovedStorySource, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Story source not found")
    await _require_parent_of_child(username, source.child_username)
    session.delete(source)
    session.commit()
    return {"deleted": True, "id": source_id}


# --- Child story access (read/listen) ---


class StoryContentResponse(BaseModel):
    """The content of a story for reading."""
    source_id: int
    title: str
    source_type: str
    text: str
    reference: str
    version: str | None = None
    edition: str | None = None
    reading_depth: str
    chunks: list[dict] | None = None  # For narration plan


@app.get("/stories/{source_id}/content", response_model=StoryContentResponse)
async def get_story_content(
    source_id: int,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """Get the text content of an approved story for reading. Child or parent."""
    source = session.get(ParentApprovedStorySource, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Story not found")
    roster = await _fetch_identity_roster()
    child = roster.get(source.child_username)
    is_parent = bool(child and _is_parent_of_child(roster, username, child))
    if not is_parent and username.strip().lower() != source.child_username:
        raise HTTPException(status_code=403, detail="Only this child or their parents can read this story")
    # Child can only access active stories; parents can access any
    if not is_parent and not source.is_active:
        raise HTTPException(status_code=404, detail="Story not found or not active")

    # Get the content based on source type
    chunk_list: list[dict] | None = None
    if source.source_type == "bible":
        spans = parse_reference(source.bible_reference)
        verses = corpus.fetch_passage(session, source.bible_version, spans)
        lines = [str(v.get("text") or "").strip() for v in verses if str(v.get("text") or "").strip()]
        text = "\n\n".join(lines)
        reference = format_reference(spans)
        version = source.bible_version
        edition = source.bible_edition or None
        try:
            script = narration_mod.build_script(reference, verses)
            chunk_list = [
                {
                    "index": c.index,
                    "characters": c.characters,
                    "verse_start": c.verse_start,
                    "verse_end": c.verse_end,
                }
                for c in narration_mod.split_script(script)
            ]
        except narration_mod.NarrationError:
            chunk_list = None
    else:  # imported_book
        chapter = session.exec(
            select(ImportedBookChapter).where(
                ImportedBookChapter.book_id == source.book_id,
                ImportedBookChapter.ordinal == source.book_ordinal,
            )
        ).first()
        if not chapter:
            raise HTTPException(status_code=404, detail="Book chapter not found")
        text = chapter.text
        reference = chapter.label or f"Chapter {source.book_ordinal}"
        version = None
        edition = None
        try:
            script = narration_mod.build_script(reference, [{"text": text, "reference": reference}])
            chunk_list = [
                {
                    "index": c.index,
                    "characters": c.characters,
                    "verse_start": c.verse_start,
                    "verse_end": c.verse_end,
                }
                for c in narration_mod.split_script(script)
            ]
        except narration_mod.NarrationError:
            chunk_list = None

    depth = source.reading_depth or _default_depth_for_user(child)

    return StoryContentResponse(
        source_id=source.id,
        title=source.title,
        source_type=source.source_type,
        text=text,
        reference=reference,
        version=version,
        edition=edition,
        reading_depth=depth,
        chunks=chunk_list,
    )


# --- Homework helper (study-ask with parent-selected depth + parent visibility) ---


class HomeworkAskPayload(BaseModel):
    """A homework question from a child about an approved story."""
    source_id: int = Field(..., description="The approved story source")
    question: str = Field(..., min_length=1, max_length=2000, description="The child's question")


class HomeworkAskResponse(BaseModel):
    """The homework answer with parent visibility info."""
    source_id: int
    source_title: str
    question: str
    answer: str
    depth_used: str
    references: list[str]
    verses_used: int
    notes_used: int
    online_note: str | None = None


@app.post("/homework/ask", response_model=HomeworkAskResponse)
async def homework_ask(
    payload: HomeworkAskPayload,
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """Homework help for a child on an approved story.

    Uses the study-ask pattern with the parent-selected reading depth.
    Parents can see the question and answer for visibility.
    No unsolicited AI disclaimers or gatekeeping - the parent's pre-approval
    of the story source is the gate.
    """
    source = session.get(ParentApprovedStorySource, payload.source_id)
    if not source or not source.is_active:
        raise HTTPException(status_code=404, detail="Story source not found or not active")
    if source.child_username != username.strip().lower():
        raise HTTPException(status_code=403, detail="This homework helper is for your approved stories only")

    # Get the passage/content for the story
    if source.source_type == "bible":
        spans = parse_reference(source.bible_reference)
        verses = corpus.fetch_passage(session, source.bible_version, spans)
        chosen = _require_edition(session, source.bible_version, source.bible_edition)
        reference = format_reference(spans)
        version = source.bible_version
        notes: list[dict] = []
        seen: set[tuple] = set()
        for span in spans:
            for record in study.notes_for_span(
                session,
                source.bible_version,
                span,
                kinds=study.DEFAULT_KINDS,
                edition=chosen,
                cross_version=False,
            ):
                if record.identity in seen:
                    continue
                seen.add(record.identity)
                notes.append(record.as_dict())
        context = _chapter_context(session, source.bible_version, spans, verses)
        prompt = study_ask.build_prompt(
            reference=reference,
            verses=verses,
            notes=notes,
            question=payload.question,
            context=context,
        )
    else:  # imported_book
        chapter = session.exec(
            select(ImportedBookChapter).where(
                ImportedBookChapter.book_id == source.book_id,
                ImportedBookChapter.ordinal == source.book_ordinal,
            )
        ).first()
        if not chapter:
            raise HTTPException(status_code=404, detail="Book chapter not found")
        verses = [{"reference": chapter.label or f"Chapter {source.book_ordinal}", "text": chapter.text}]
        reference = chapter.label or f"Chapter {source.book_ordinal}"
        version = ""
        notes = []
        prompt = study_ask.build_search_prompt(
            question=payload.question,
            verses=verses,
            retrieval="meaning",
        )

    depth = source.reading_depth
    if not depth:
        roster = await _fetch_identity_roster()
        depth = _default_depth_for_user(roster.get(source.child_username))

    online_note: str | None = None
    try:
        answer = await study_ask.ask(
            prompt=prompt,
            user=username,
            gateway_url=GATEWAY_INTERNAL_URL,
            internal_secret=INTERNAL_SECRET,
            depth=depth,
        )
    except study_ask.StudyAskOffline as exc:
        if source.source_type == "bible":
            online = await study_ask.ask_online(
                study_ask.online_payload(
                    reference=reference,
                    verses=verses,
                    translation=version,
                    question=payload.question,
                    depth=depth,
                ),
                gateway_url=GATEWAY_INTERNAL_URL,
                internal_secret=INTERNAL_SECRET,
            )
            if online is None:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            answer, online_note = online
        else:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    except study_ask.StudyAskUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    child_session = ChildStorySession(
        child_username=source.child_username,
        story_source_id=source.id,
        kind="homework",
        question=payload.question,
        answer=answer,
        depth_used=depth,
        completed=True,
        completed_at=utcnow(),
    )
    session.add(child_session)
    session.commit()

    references = study_ask.find_references(answer)
    return HomeworkAskResponse(
        source_id=source.id,
        source_title=source.title,
        question=payload.question,
        answer=answer,
        depth_used=depth,
        references=references,
        verses_used=len(verses),
        notes_used=len(notes),
        online_note=online_note,
    )


# --- Parent visibility: child's story sessions ---


class ChildSessionResponse(BaseModel):
    """A child's story session for parent visibility."""
    id: int
    child_username: str
    story_source_id: int
    story_title: str
    kind: str
    question: str
    answer: str
    depth_used: str
    completed: bool
    started_at: datetime
    completed_at: datetime | None


@app.get("/story-sessions", response_model=list[ChildSessionResponse])
async def list_child_story_sessions(
    child_username: str = Query(...),
    session: Session = Depends(get_session),
    username: str = Query(...),
):
    """List a child's story sessions (reading, listening, homework). Parents only."""
    await _require_parent_of_child(username, child_username)
    child_key = child_username.strip().lower()

    sessions = session.exec(
        select(ChildStorySession)
        .where(ChildStorySession.child_username == child_key)
        .order_by(ChildStorySession.started_at.desc())
    ).all()

    source_ids = [s.story_source_id for s in sessions]
    sources = {}
    if source_ids:
        for src in session.exec(
            select(ParentApprovedStorySource).where(ParentApprovedStorySource.id.in_(source_ids))
        ).all():
            sources[src.id] = src.title

    return [
        ChildSessionResponse(
            id=s.id,
            child_username=s.child_username,
            story_source_id=s.story_source_id,
            story_title=sources.get(s.story_source_id, "Unknown"),
            kind=s.kind,
            question=s.question,
            answer=s.answer,
            depth_used=s.depth_used,
            completed=s.completed,
            started_at=s.started_at,
            completed_at=s.completed_at,
        )
        for s in sessions
    ]


# --- Deleting a person, and finding rows they left behind --------------------
# Protected by the internal-secret middleware at the top of this file.

class OrphanRequest(BaseModel):
    usernames: list[str] = []
    clean: bool = False


_BIBLE_OWNED = (
    UserBibleState, VerseMark, ReadingEvent, AchievementEarned, GameScore,
    MemoryVerse, PlanEnrollment, PlanGroupMember, PlanReflection, StudySession,
)


def purge_bible_user(session: Session, username: str) -> dict[str, int]:
    """Remove one reader's Bible data; dissolve groups they created."""
    name = (username or "").strip().lower()
    counts: dict[str, int] = {}
    if not name:
        return counts

    def remove(model, *conditions) -> None:
        result = session.execute(delete(model).where(*conditions))
        if result.rowcount:
            counts[model.__tablename__] = counts.get(model.__tablename__, 0) + int(result.rowcount)

    # Study turns belong to a session, not a person.
    session_ids = [row[0] if hasattr(row, '_mapping') else row for row in session.exec(select(StudySession.id).where(StudySession.username == name)).all()]
    if session_ids:
        remove(StudySessionTurn, StudySessionTurn.session_id.in_(session_ids))

    # A group the person created goes with them; its members keep their own
    # enrollments but lose the group link so the board does not point at a
    # group nobody owns.
    group_ids = [row[0] if hasattr(row, '_mapping') else row for row in session.exec(select(PlanGroup.id).where(PlanGroup.created_by == name)).all()]
    if group_ids:
        remove(PlanGroupMember, PlanGroupMember.group_id.in_(group_ids))
        for enrollment in session.exec(select(PlanEnrollment).where(PlanEnrollment.group_id.in_(group_ids))).all():
            enrollment.group_id = None
        remove(PlanGroup, PlanGroup.id.in_(group_ids))

    remove(PlanGroupMember, PlanGroupMember.username == name)
    remove(PlanGroupMember, PlanGroupMember.invited_by == name)
    remove(ChildStorySession, ChildStorySession.child_username == name)
    remove(ParentApprovedStorySource, ParentApprovedStorySource.child_username == name)
    for model in _BIBLE_OWNED:
        remove(model, model.username == name)
    session.commit()
    return counts


def _bible_orphans(session: Session, known: set[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for model in _BIBLE_OWNED:
        values = [v for v in session.exec(select(model.username).distinct()).all() if v and v not in known]
        if values:
            found[f"{model.__tablename__}.username"] = sorted(set(values))
    for model, column in (
        (PlanGroup, PlanGroup.created_by),
        (PlanGroupMember, PlanGroupMember.invited_by),
        (ParentApprovedStorySource, ParentApprovedStorySource.child_username),
        (ParentApprovedStorySource, ParentApprovedStorySource.parent_username),
        (ChildStorySession, ChildStorySession.child_username),
    ):
        values = [v[0] if hasattr(v, '_mapping') else v for v in session.exec(select(column).distinct()).all() if (v[0] if hasattr(v, '_mapping') else v) and (v[0] if hasattr(v, '_mapping') else v) not in known]
        if values:
            found[f"{model.__tablename__}.{column.name}"] = sorted(set(values))
    return found


@app.post("/internal/users/{username}/purge")
def internal_purge_user(username: str, session: Session = Depends(get_session)):
    return {"service": "bible", "username": username, "removed": purge_bible_user(session, username)}


@app.post("/internal/orphans")
def internal_orphans(body: OrphanRequest, session: Session = Depends(get_session)):
    known = {name.strip().lower() for name in body.usernames if name and name.strip()}
    orphans = _bible_orphans(session, known)
    cleaned = 0
    if body.clean:
        for names in orphans.values():
            for name in names:
                if name.lower() not in known:
                    purge_bible_user(session, name)
                    cleaned += 1
    return {"service": "bible", "orphans": orphans, "cleaned": cleaned}
