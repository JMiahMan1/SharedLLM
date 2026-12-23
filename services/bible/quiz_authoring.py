# services/bible/quiz_authoring.py
"""Jarvis-authored quiz questions, checked against the Bible before they ship.

Until now every question came from a curated list of well-known verses
(``games/verses.json``) or from a memory set, so the daily quiz could only ever
ask about the same handful of passages. This module lets Jarvis draft new
questions -- in its own words, about whatever passage or theme the family is
reading -- without the model ever becoming the answer key.

The rules that keep it honest:

* **The model proposes, the server disposes.** Jarvis returns JSON: a question,
  a reference, an answer and distractor options. :func:`verify_draft` rejects
  anything the installed text does not support -- a verse that is not in the
  corpus, an answer that is not that verse's book, a "missing word" that does
  not appear in the verse. A rejected draft is dropped with a reason, never
  repaired by guesswork.
* **The options come from the Bible too.** For ``which_book`` a distractor must
  be a real book of the installed corpus, and for ``guess_the_verse`` it must
  be a real reference. When Jarvis offers nothing usable the server fills the
  options from the corpus, so a question always has four distinct choices.
* **Only verified questions are stored.** ``AuthoredQuestion`` rows carry the
  corpus coordinates they were checked against and the translation they were
  checked in; a row whose verse later disappears from a re-imported corpus is
  skipped when the game is built rather than served stale.

The gateway call is the same one study help uses (the ``assistant`` alias,
grounded, thinking off), so Jarvis is configured in one place and no model name
is hard-coded here.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from . import corpus
from .books import BOOK_BY_OSIS
from .models import AuthoredQuestion, BibleVerse
from .refs import ReferenceError, parse_one
from .study_ask import _extract_answer, _refusal

log = logging.getLogger("bible.quiz_authoring")

#: Drafting a bank is a background/admin action, not a reader waiting on a
#: page; it may sit behind people and benchmark work in the gateway queue.
AUTHORING_TIMEOUT = 120.0

#: How many questions one Jarvis call is asked for. Kept small so the JSON
#: reply stays inside a single response and a bad draft costs one question.
DEFAULT_COUNT = 5
MAX_COUNT = 12

#: The kinds of question Jarvis may author. Each one has a mechanical check
#: against the corpus in :func:`verify_draft`; a kind without one is not here.
KINDS = ("which_book", "fill_blank", "guess_the_verse")

SYSTEM_PROMPT = (
    "You write Bible quiz questions for a family. You are given a list of "
    "passages that are installed on this server, with their exact text. Write "
    "questions that can be marked mechanically from that text.\n"
    "Return only JSON, with no prose and no code fence, shaped like:\n"
    '{"questions": ['
    '{"kind": "which_book", "reference": "John 3:16", '
    '"prompt": "Which book is this verse from?", "answer": "John", '
    '"distractors": ["Matthew", "Mark", "Luke"]}, '
    '{"kind": "fill_blank", "reference": "Ps 23:1", '
    '"prompt": "Which word fills the gap?", "answer": "shepherd", '
    '"distractors": ["keeper", "garden", "harvest"]}, '
    '{"kind": "guess_the_verse", "reference": "Rom 8:28", '
    '"prompt": "Which verse is this?", "answer": "Romans 8:28", '
    '"distractors": ["Romans 8:38", "Romans 12:2", "John 3:16"]}'
    "]}\n"
    "Rules: use only references from the list you were given; the answer must "
    "be the book name for which_book, a single word that appears in the verse "
    "for fill_blank, and the chapter-and-verse reference for "
    "guess_the_verse; give exactly three distractors, all wrong; keep prompts "
    "short and in plain English. Do not invent verse text or references."
)

_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z][A-Za-z']*")


class AuthoringError(ValueError):
    """Jarvis could not be asked, or answered with nothing usable (a 400)."""


class AuthoringUnavailable(RuntimeError):
    """The gateway is not configured or did not answer (a 503)."""


@dataclass
class Draft:
    """One question as Jarvis proposed it, before verification."""

    kind: str
    reference: str
    prompt: str
    answer: str
    distractors: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class Verified:
    """A draft the corpus agrees with, plus the coordinates it was checked at."""

    kind: str
    osis: str
    chapter: int
    verse: int
    reference: str
    prompt: str
    answer: str
    options: list[str]
    text: str


# requesting drafts


def build_prompt(*, passages: list[dict], count: int, theme: str = "") -> str:
    """The user turn: the candidate passages with their text, and the ask."""
    lines = []
    for p in passages:
        lines.append(f"- {p['reference']} ({p['book_name']} {p['chapter']}:{p['verse']}): {p['text']}")
    ask = f"Write {count} questions from these passages."
    if theme:
        ask += f" Lean towards this theme: {theme}."
    return "Passages installed on this server:\n" + "\n".join(lines) + "\n\n" + ask


def build_request(*, prompt: str, gateway_url: str, internal_secret: str) -> tuple[str, dict, dict]:
    """The gateway call, matching the study-ask plumbing (grounded, no thinking)."""
    if not gateway_url:
        raise AuthoringUnavailable(
            "The language model gateway is not configured, so new quiz questions "
            "cannot be written. An administrator needs to set GATEWAY_INTERNAL_URL."
        )
    body = {
        "model": "assistant",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "grounded": True,
        "think": False,
        "enable_thinking": False,
        "stream": False,
        "background": True,
        "queue_timeout": 180.0,
    }
    headers = {"X-Internal-Secret": internal_secret} if internal_secret else {}
    return f"{gateway_url.rstrip('/')}/v1/chat/completions", body, headers


async def collect_drafts(
    *,
    passages: list[dict],
    count: int = DEFAULT_COUNT,
    gateway_url: str,
    internal_secret: str,
    theme: str = "",
    timeout: float = AUTHORING_TIMEOUT,
) -> list[Draft]:
    """Ask Jarvis for drafts. Fails loudly; it never invents a question itself."""
    url, body, headers = build_request(
        prompt=build_prompt(passages=passages, count=count, theme=theme),
        gateway_url=gateway_url,
        internal_secret=internal_secret,
    )
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session, session.post(url, json=body, headers=headers) as resp:
            if resp.status >= 400:
                refusal = await _refusal(resp)
                raise AuthoringUnavailable(str(refusal))
            try:
                data = await resp.json()
            except Exception as exc:
                raise AuthoringUnavailable("Jarvis did not answer: the reply was not JSON.") from exc
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise AuthoringUnavailable(f"Quiz authoring could not reach the language model: {exc or type(exc).__name__}") from exc
    answer = _extract_answer(data)
    if not answer:
        raise AuthoringUnavailable("Jarvis returned an empty answer.")
    return parse_drafts(answer)


def parse_drafts(text: str) -> list[Draft]:
    """Read the JSON list out of a reply, tolerating a code fence or stray prose."""
    body = _FENCE.sub("", text.strip())
    match = _JSON_OBJECT.search(body)
    if match is None:
        raise AuthoringError("Jarvis did not return a JSON object of questions.")
    try:
        payload = json.loads(match.group(0))
    except ValueError as exc:
        raise AuthoringError(f"Jarvis returned JSON that could not be read: {exc}") from exc
    items = payload.get("questions") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise AuthoringError("Jarvis returned no 'questions' list.")
    drafts: list[Draft] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        reference = str(item.get("reference") or "").strip()
        prompt = str(item.get("prompt") or "").strip()
        answer = str(item.get("answer") or "").strip()
        distractors = item.get("distractors")
        if not (kind and reference and prompt and answer):
            continue
        if not isinstance(distractors, list):
            distractors = []
        drafts.append(
            Draft(
                kind=kind,
                reference=reference,
                prompt=prompt,
                answer=answer,
                distractors=[str(d).strip() for d in distractors if str(d).strip()],
                raw=item,
            )
        )
    if not drafts:
        raise AuthoringError("Jarvis returned no usable questions.")
    return drafts


# verifying drafts


def _verse(session, version: str, span) -> dict | None:
    rows = corpus.fetch_span(session, version, span)
    if not rows or len(rows) != 1:
        return None
    row = rows[0]
    text = (row.get("text") or "").strip()
    if len(text) < 20:
        return None
    return row


def _book_name(osis: str) -> str:
    return BOOK_BY_OSIS.get(osis, {}).get("name", osis)


def _display(span) -> str:
    name = _book_name(span.book)
    out = f"{name} {span.chapter_start}:{span.verse_start}"
    if span.verse_end and span.verse_end != span.verse_start:
        out += f"-{span.verse_end}"
    return out


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![A-Za-z']){re.escape(word)}(?![A-Za-z'])", text) is not None


def verify_draft(session, version: str, draft: Draft, *, books: list[dict] | None = None) -> Verified | None:
    """Check one draft against the installed text; ``None`` when unsupported.

    The rejection reason is logged so an operator can see what Jarvis got wrong
    rather than only that a question vanished.
    """
    if draft.kind not in KINDS:
        log.info("[quiz_authoring] dropped %r: unknown kind %r", draft.reference, draft.kind)
        return None
    try:
        span = parse_one(draft.reference)
    except ReferenceError as exc:
        log.info("[quiz_authoring] dropped %r: %s", draft.reference, exc)
        return None
    row = _verse(session, version, span)
    if row is None:
        log.info("[quiz_authoring] dropped %r: not a single verse in %r", draft.reference, version)
        return None
    text = row["text"].strip()
    book_name = _book_name(span.book)
    # A chapter range (John 3:16-17) is fine to read from, but the questions we
    # author key on one verse each, so the reference must name one.
    reference = _display(span)

    books = books if books is not None else corpus.list_books(session, version)
    book_names = [b["name"] for b in books]

    if draft.kind == "which_book":
        if draft.answer.casefold() != book_name.casefold():
            log.info("[quiz_authoring] dropped %r: answer %r is not %r", draft.reference, draft.answer, book_name)
            return None
        options = [book_name]
        seen_cf = {book_name.casefold()}
        for candidate in draft.distractors:
            if candidate in book_names and candidate.casefold() not in seen_cf:
                options.append(candidate)
                seen_cf.add(candidate.casefold())
        if len(options) < 4:
            for candidate in book_names:
                if candidate.casefold() not in seen_cf:
                    options.append(candidate)
                    seen_cf.add(candidate.casefold())
                    if len(options) == 4:
                        break
        if len(options) < 4:
            log.info("[quiz_authoring] dropped %r: fewer than four distinct books", draft.reference)
            return None
        return Verified(
            kind=draft.kind,
            osis=span.book,
            chapter=span.chapter_start,
            verse=span.verse_start,
            reference=reference,
            prompt=draft.prompt,
            answer=book_name,
            options=options[:4],
            text=text,
        )

    if draft.kind == "fill_blank":
        if not _has_word(text, draft.answer):
            log.info("[quiz_authoring] dropped %r: %r is not in the verse", draft.reference, draft.answer)
            return None
        options = [draft.answer]
        seen_cf = {draft.answer.casefold()}
        for candidate in draft.distractors:
            if candidate.casefold() in seen_cf or _has_word(text, candidate):
                continue
            options.append(candidate)
            seen_cf.add(candidate.casefold())
        if len(options) < 4:
            log.info("[quiz_authoring] dropped %r: fewer than three valid distractors", draft.reference)
            return None
        return Verified(
            kind=draft.kind,
            osis=span.book,
            chapter=span.chapter_start,
            verse=span.verse_start,
            reference=reference,
            prompt=draft.prompt,
            answer=draft.answer,
            options=options[:4],
            text=text,
        )

    # guess_the_verse: the answer is the reference itself, and every distractor
    # must name a real verse of this translation.
    if draft.answer.casefold() != reference.casefold():
        log.info("[quiz_authoring] dropped %r: answer %r is not the reference", draft.reference, draft.answer)
        return None
    options = [reference]
    seen_cf = {reference.casefold()}
    for other in draft.distractors:
        try:
            other_span = parse_one(other)
        except ReferenceError:
            continue
        if other_span.book == span.book and other_span.chapter_start == span.chapter_start and other_span.verse_start == span.verse_start:
            continue
        if _verse(session, version, other_span) is None:
            continue
        disp = _display(other_span)
        if disp.casefold() in seen_cf:
            continue
        options.append(disp)
        seen_cf.add(disp.casefold())
    if len(options) < 4:
        log.info("[quiz_authoring] dropped %r: fewer than three real references", draft.reference)
        return None
    return Verified(
        kind=draft.kind,
        osis=span.book,
        chapter=span.chapter_start,
        verse=span.verse_start,
        reference=reference,
        prompt=draft.prompt,
        answer=reference,
        options=options[:4],
        text=text,
    )


# storing and loading


def store_verified(
    session, version: str, verified: list[Verified], *, model: str = "jarvis"
) -> list[AuthoredQuestion]:
    """Write verified drafts, skipping ones already banked for this translation."""
    out: list[AuthoredQuestion] = []
    for v in verified:
        existing = session.exec(
            _select_by_coordinates(version, v.kind, v.osis, v.chapter, v.verse)
        ).first()
        if existing is not None:
            continue
        row = AuthoredQuestion(
            version_code=version,
            kind=v.kind,
            osis=v.osis,
            chapter=v.chapter,
            verse=v.verse,
            reference=v.reference,
            prompt=v.prompt,
            answer=v.answer,
            options=json.dumps(v.options),
            model=model,
            active=True,
        )
        session.add(row)
        out.append(row)
    session.commit()
    for row in out:
        session.refresh(row)
    return out


def _select_by_coordinates(version: str, kind: str, osis: str, chapter: int, verse: int):
    from sqlmodel import select

    return select(AuthoredQuestion).where(
        AuthoredQuestion.version_code == version,
        AuthoredQuestion.kind == kind,
        AuthoredQuestion.osis == osis,
        AuthoredQuestion.chapter == chapter,
        AuthoredQuestion.verse == verse,
    )


def load_bank(session, version: str) -> list[AuthoredQuestion]:
    """Active authored questions whose verse is still in the installed corpus."""
    from sqlmodel import select

    rows = session.exec(
        select(AuthoredQuestion)
        .where(AuthoredQuestion.version_code == version, AuthoredQuestion.active == True)  # noqa: E712
        .order_by(AuthoredQuestion.id)
    ).all()
    kept = []
    for row in rows:
        present = session.get(
            BibleVerse,
            {"version_code": version, "osis": row.osis, "chapter": row.chapter, "verse": row.verse},
        )
        if present is not None and len(present.text.strip()) >= 20:
            kept.append(row)
    return kept


def bank_summary(session, version: str) -> dict:
    """What is banked for a translation, by kind, for the admin view."""
    rows = load_bank(session, version)
    by_kind: dict[str, int] = {}
    for row in rows:
        by_kind[row.kind] = by_kind.get(row.kind, 0) + 1
    return {"version": version, "total": len(rows), "by_kind": by_kind}


def passages_for_authoring(session, version: str, *, limit: int = 12) -> list[dict]:
    """The curated passages, preferring verses not yet banked for this translation."""
    from . import games

    seen = games._known_verses(session, version)
    banked = {
        (row.osis, row.chapter, row.verse)
        for row in load_bank(session, version)
    }
    fresh = [p for p in seen if (p.get("osis"), p.get("chapter"), p.get("verse")) not in banked]
    if len(fresh) >= limit:
        return fresh[:limit]
    rest = [p for p in seen if (p.get("osis"), p.get("chapter"), p.get("verse")) in banked]
    return (fresh + rest)[:limit]
