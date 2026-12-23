"""Catechism and doctrine questions, answered from stored doctrinal documents.

The reader asks what the church teaches ("what is the Trinity?", "why do we
baptise?"), and the answer starts from catechisms, creeds and confessions
stored on the corpus axis -- the same store an admin fills by import, with a
small public-domain bundle shipped alongside the code. Scoping:
docs/CATECHISM_DOCTRINE.md.

The same rules as ``study_ask`` apply, on purpose: the model holds to
traditional, historic Christian teaching, quotes only text it was given (the
stored items and, when a passage is named, the Scripture on screen), names
anything else by reference or citation, and is checked afterwards -- a
citation marker that names no stored item is reported, never served as fact.

Like every bible corpus module this file deliberately holds no catechism
text and no model name: the texts arrive from the store, and the model is
named by the gateway's own alias.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlmodel import Session, delete, select

from . import study_ask
from .models import DoctrinalDocument, DoctrinalItem

#: Refusal limits beyond the study-ask ones. A longer item is left out of the
#: prompt and counted in ``items_skipped`` rather than cut mid-sentence: a
#: silently truncated catechism answer would quote the church falsely.
MAX_DOC_ITEMS = 12
MAX_ITEM_CHARACTERS = 2_000
MAX_LABEL_CHARACTERS = 60
MAX_SLUG_CHARACTERS = 60
MAX_NAME_CHARACTERS = 160
MAX_TOPICS = 24
MAX_TOPIC_CHARACTERS = 40
MAX_SKIP_NOTICE = 40
#: Licence values an import may declare; anything else is refused so nothing
#: the household cannot legally keep ends up in the corpus.
ALLOWED_LICENSES = ("public-domain", "cc0")

SYSTEM_PROMPT = (
    "You are a knowledgeable, careful teacher of Christian doctrine for a "
    "family. Answer from the catechism, creed and confession entries stored "
    "below and from Scripture, holding to traditional, historic Christian "
    "teaching. Cite every doctrinal point you draw on as a bracketed marker "
    "in the exact form [document-slug label] the entries below carry, such as "
    "[wsc Q.6]; quote a stored entry only as it is written there, never from "
    "memory. If no stored entry covers a point, say so plainly and answer "
    "from Scripture and your general knowledge without inventing a citation "
    "or a quotation. Name any other passage by its reference (Book "
    "Chapter:Verse) instead of quoting it from memory. Where Christians "
    "disagree or something is uncertain, say so and give the main views. "
    "Answer at the length the question needs, plainly."
)


def system_prompt(depth: str = "adult") -> str:
    """The doctrine persona plus the reader's depth, reused from study-ask."""
    if depth not in study_ask.DEPTHS:
        raise DoctrineError(f"Unknown depth {depth!r}; choose child, teen or adult.")
    return f"{SYSTEM_PROMPT} {study_ask.DEPTHS[depth]}".strip()


class DoctrineError(ValueError):
    """The request itself cannot be answered (the reader's side)."""


class DoctrineDataError(ValueError):
    """The import payload cannot be accepted (the operator's side)."""


# --------------------------------------------------------------- bundled data

_DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "doctrine.json"
_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": None}


def _data_path() -> Path:
    override = os.environ.get("BIBLE_DOCTRINE_PATH", "").strip()
    return Path(override) if override else _DEFAULT_PATH


def load_bundled(path: Path | None = None) -> list[dict]:
    """The shipped starter documents, cached by path and mtime.

    A malformed bundle is a startup-discovered operator problem, so it raises
    ``DoctrineDataError`` naming the problem instead of shipping quietly
    wrong documents.
    """
    p = path or _data_path()
    try:
        mtime = p.stat().st_mtime
    except OSError as exc:
        raise DoctrineDataError(f"Doctrinal bundle {p} is missing: {exc}") from exc
    if _CACHE["path"] == p and _CACHE["mtime"] == mtime and _CACHE["data"] is not None:
        return _CACHE["data"]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DoctrineDataError(f"Doctrinal bundle {p} is not readable JSON: {exc}") from exc
    documents = _validate_payload(data)
    _CACHE.update({"path": p, "mtime": mtime, "data": documents})
    return documents


# --------------------------------------------------------------- validation

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _require_text(value: object, what: str, limit: int) -> str:
    if not isinstance(value, str):
        raise DoctrineDataError(f"{what} must be text.")
    cleaned = value.strip()
    if not cleaned:
        raise DoctrineDataError(f"{what} is empty.")
    if len(cleaned) > limit:
        raise DoctrineDataError(f"{what} is {len(cleaned)} characters; the limit is {limit}.")
    return cleaned


def _validate_document(raw: object, where: str) -> dict:
    if not isinstance(raw, dict):
        raise DoctrineDataError(f"{where} must be a JSON object.")
    unknown = set(raw) - {"slug", "name", "license", "complete", "topics", "items"}
    if unknown:
        raise DoctrineDataError(f"{where} has unknown fields: {', '.join(sorted(unknown))}.")
    slug = _require_text(raw.get("slug"), f"{where}.slug", MAX_SLUG_CHARACTERS)
    if not _SLUG.match(slug):
        raise DoctrineDataError(
            f"{where}.slug must be lowercase letters, digits and dashes (like 'wsc')."
        )
    name = _require_text(raw.get("name"), f"{where}.name", MAX_NAME_CHARACTERS)
    license_ = _require_text(raw.get("license"), f"{where}.license", 40)
    if license_ not in ALLOWED_LICENSES:
        raise DoctrineDataError(
            f"{where}.license {license_!r} is not accepted; declare public-domain or cc0."
        )
    complete = raw.get("complete", False)
    if not isinstance(complete, bool):
        raise DoctrineDataError(f"{where}.complete must be true or false.")
    topics_raw = raw.get("topics", [])
    if not isinstance(topics_raw, list) or len(topics_raw) > MAX_TOPICS:
        raise DoctrineDataError(f"{where}.topics must be a list of at most {MAX_TOPICS} words.")
    topics = []
    for topic in topics_raw:
        text = _require_text(topic, f"{where}.topics entry", MAX_TOPIC_CHARACTERS)
        topics.append(text.lower())
    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        raise DoctrineDataError(f"{where}.items must be a non-empty list.")
    items = []
    for i, item in enumerate(items_raw):
        if not isinstance(item, dict):
            raise DoctrineDataError(f"{where}.items[{i}] must be a JSON object.")
        unknown_item = set(item) - {"label", "text"}
        if unknown_item:
            raise DoctrineDataError(
                f"{where}.items[{i}] has unknown fields: {', '.join(sorted(unknown_item))}."
            )
        label = _require_text(item.get("label"), f"{where}.items[{i}].label", MAX_LABEL_CHARACTERS)
        text = _require_text(item.get("text"), f"{where}.items[{i}].text", MAX_ITEM_CHARACTERS)
        items.append({"label": label, "text": text})
    return {"slug": slug, "name": name, "license": license_, "complete": complete,
            "topics": topics, "items": items}


def _validate_payload(payload: object) -> list[dict]:
    """Strict validation of an import body or the bundled file.

    Unknown fields are refused, never dropped, so a caller that starts
    sending more is told at once rather than half-trusted.
    """
    if not isinstance(payload, dict):
        raise DoctrineDataError("The payload must be a JSON object with a 'documents' list.")
    unknown = set(payload) - {"documents"}
    if unknown:
        raise DoctrineDataError(f"Unknown fields: {', '.join(sorted(unknown))}. Only 'documents' is allowed.")
    documents = payload.get("documents")
    if not isinstance(documents, list) or not documents:
        raise DoctrineDataError("'documents' must be a non-empty list.")
    out = [_validate_document(doc, f"documents[{i}]") for i, doc in enumerate(documents)]
    slugs = [d["slug"] for d in out]
    if len(set(slugs)) != len(slugs):
        raise DoctrineDataError("The same document slug appears twice in one import.")
    return out


def validate_payload(payload: object) -> list[dict]:
    """The public face of import validation, used by the admin route."""
    return _validate_payload(payload)


# --------------------------------------------------------------- the store

def import_document(session: Session, document: dict, *, source: str) -> dict:
    """Replace one document by slug: its old items go, the new ones stay.

    Re-import is the only way items change, so a citation always resolves to
    the text this document carries now, never a blend of two imports.
    """
    existing = session.exec(select(DoctrinalDocument).where(DoctrinalDocument.slug == document["slug"])).first()
    if existing is not None:
        session.exec(delete(DoctrinalItem).where(DoctrinalItem.document_id == existing.id))  # type: ignore[call-overload]
        session.exec(delete(DoctrinalDocument).where(DoctrinalDocument.id == existing.id))  # type: ignore[call-overload]
    row = DoctrinalDocument(
        slug=document["slug"], name=document["name"], license=document["license"],
        complete=document["complete"], source=source,
        topics=json.dumps(document.get("topics") or []),
    )
    session.add(row)
    session.flush()
    for ordinal, item in enumerate(document["items"], start=1):
        session.add(DoctrinalItem(
            document_id=row.id or 0, ordinal=ordinal, label=item["label"], text=item["text"],
        ))
    session.commit()
    session.refresh(row)
    return {"slug": row.slug, "name": row.name, "items": len(document["items"]), "complete": row.complete}


def ensure_bundled(session: Session) -> None:
    """Import the shipped starter documents that are not installed yet.

    Only missing slugs are imported, so an operator who replaced a bundled
    document by importing the complete text under the same slug is never
    clobbered back to the starter.
    """
    present = set(session.exec(select(DoctrinalDocument.slug)).all())
    for document in load_bundled():
        if document["slug"] not in present:
            import_document(session, document, source="bundled")


def list_documents(session: Session) -> list[dict]:
    """Every stored document with its items, in document and item order."""
    ensure_bundled(session)
    documents = session.exec(
        select(DoctrinalDocument).order_by(DoctrinalDocument.slug)  # type: ignore[arg-type]
    ).all()
    out: list[dict] = []
    for document in documents:
        items = session.exec(
            select(DoctrinalItem).where(DoctrinalItem.document_id == document.id)  # type: ignore[arg-type]
            .order_by(DoctrinalItem.ordinal)  # type: ignore[arg-type]
        ).all()
        out.append({
            "slug": document.slug, "name": document.name, "license": document.license,
            "complete": document.complete, "source": document.source,
            "items": [{"label": item.label, "text": item.text} for item in items],
        })
    return out


# --------------------------------------------------------------- selection

_STOPWORDS = {
    "what", "why", "how", "when", "where", "which", "who", "whom", "whose", "does", "do",
    "did", "is", "are", "was", "were", "be", "been", "being", "the", "a", "an", "of", "to",
    "and", "in", "on", "for", "with", "about", "from", "that", "this", "these", "those",
    "it", "its", "as", "at", "by", "or", "if", "not", "no", "we", "us", "our", "you",
    "your", "they", "their", "he", "she", "his", "her", "him", "am", "so", "than", "then",
    "there", "here", "into", "over", "under", "between", "christian", "christians",
    "bible", "biblical", "bible's", "scripture", "scriptures", "word", "say", "says",
    "tell", "teach", "taught", "believe", "believes",
}

_WORD = re.compile(r"[a-z][a-z']*[a-z]|[a-z]")


def _content_words(text: str) -> set[str]:
    """Lower-case content words, plurals folded so 'baptisms' finds 'baptism'."""
    words: set[str] = set()
    for raw in _WORD.findall(text.lower()):
        if len(raw) < 3 or raw in _STOPWORDS:
            continue
        words.add(raw[:-1] if len(raw) > 3 and raw.endswith("s") else raw)
    return words


@dataclass(frozen=True)
class SelectedItem:
    slug: str
    name: str
    label: str
    text: str


def select_items(session: Session, question: str) -> tuple[list[SelectedItem], int]:
    """The stored entries a question is answered from, by keyword score.

    Deterministic on purpose: the question's content words are matched
    against each item's text and its document's curated topics, the highest
    score wins and ties are broken by document order. No model, no embedding
    service, no randomness -- the same question always selects the same
    entries. Nothing scores, nothing is selected and the prompt says so.

    Returns the entries and, honestly, how many scored beyond the cap.
    """
    query = _content_words(question)
    if not query:
        return [], 0
    documents = {d.id: d for d in session.exec(select(DoctrinalDocument)).all()}
    items = session.exec(select(DoctrinalItem).order_by(DoctrinalItem.ordinal)).all()  # type: ignore[arg-type]
    scored: list[tuple[int, int, str, SelectedItem]] = []
    for item in items:
        document = documents.get(item.document_id)
        if document is None:
            continue
        overlap = _content_words(item.text) & query
        topics = _content_words(" ".join(_topics(document))) & query
        score = 2 * len(overlap) + len(topics)
        if score <= 0:
            continue
        scored.append((-score, item.ordinal, document.slug, SelectedItem(
            slug=document.slug, name=document.name, label=item.label, text=item.text,
        )))
    scored.sort(key=lambda entry: (entry[0], entry[2], entry[1]))
    chosen = [entry[3] for entry in scored[:MAX_DOC_ITEMS]]
    return chosen, max(len(scored) - len(chosen), 0)


def _topics(document: DoctrinalDocument) -> list[str]:
    try:
        data = json.loads(document.topics or "[]")
    except ValueError:
        return []
    return [str(t) for t in data] if isinstance(data, list) else []


# --------------------------------------------------------------- the prompt

def build_prompt(*, question: str, reference: str = "", verses: list[dict] | None = None,
                 items: list[SelectedItem]) -> str:
    """Assemble the question with the stored entries (and passage) in front of it.

    Raises DoctrineError for the reader's mistakes, each message naming the
    number so they can shorten what they asked.
    """
    cleaned = str(question or "").strip()
    if not cleaned:
        raise DoctrineError("Ask a question about Christian teaching.")
    if len(cleaned) > study_ask.MAX_QUESTION_CHARACTERS:
        raise DoctrineError(
            f"That question is {len(cleaned)} characters; the limit is "
            f"{study_ask.MAX_QUESTION_CHARACTERS}. Ask a shorter one."
        )

    parts = ["Doctrine question for a family reader.", ""]
    body = []
    for verse in verses or []:
        text = str(verse.get("text") or "").strip()
        cite = str(verse.get("reference") or "").strip()
        if text:
            body.append(f"{cite} {text}" if cite else text)
    if reference and body:
        parts += [f"Passage on screen: {reference}", "Scripture:", *body]
    if items:
        parts += ["", "Stored catechism and confession entries (quote them exactly as written):"]
        parts += [f"[{item.slug} {item.label}] {item.text}" for item in items]
    else:
        parts += ["", "No stored catechism entry matched this question."]
    parts += ["", "Question:", cleaned, "", _answer_rule(reference, len(items))]
    return "\n".join(parts)


def _answer_rule(reference: str, item_count: int) -> str:
    rule = (
        "Answer the question holding to traditional, historic Christian teaching. "
        "Cite each doctrinal point you draw on as a bracketed marker in the exact "
        "form [document-slug label], and quote stored entries only as they are "
        "written above. If no stored entry above covers a point, say so and answer "
        "from Scripture and your general knowledge without inventing a citation. "
        "Quote only the Scripture text above; name any other passage by its "
        "reference (Book Chapter:Verse). Where Christians disagree or something is "
        "uncertain, say so and give the main views. Write plainly."
    )
    if not reference:
        rule += " No passage was asked about; judge from the entries and Scripture by reference."
    if item_count == 0:
        rule += " No stored entry was selected, so cite nothing doctrinal unless you can name where the church teaches it."
    return rule


# --------------------------------------------------------------- citations

_CITATION = re.compile(r"\[([a-z0-9-]{1,60})\s([^\[\]]{1,60})\]")
MAX_CITATIONS = 12


def find_citation_markers(answer: str) -> list[tuple[str, str]]:
    """The [slug label] markers the answer names, deduplicated, in order."""
    out: list[tuple[str, str]] = []
    for slug, label in _CITATION.findall(answer or ""):
        marker = (slug.strip(), label.strip())
        if marker not in out:
            out.append(marker)
        if len(out) >= MAX_CITATIONS:
            break
    return out


def resolve_citations(session: Session, answer: str) -> tuple[list[dict], list[str]]:
    """Chips for the markers that name a stored item, and the rest named plainly.

    A chip carries the item's text read back from the store, so the reader
    always opens the real words; a marker that resolves to nothing is left in
    the answer as plain text and returned in ``unverified``, where a
    hallucinated citation is visible instead of served as fact.
    """
    markers = find_citation_markers(answer)
    if not markers:
        return [], []
    documents = {d.slug: d for d in session.exec(select(DoctrinalDocument)).all()}
    items = session.exec(select(DoctrinalItem)).all()
    by_document: dict[int, dict[str, DoctrinalItem]] = {}
    for item in items:
        by_document.setdefault(item.document_id, {})[item.label] = item
    chips: list[dict] = []
    unverified: list[str] = []
    for slug, label in markers:
        document = documents.get(slug)
        item = by_document.get(document.id, {}).get(label) if document is not None else None
        if document is None or item is None:
            unverified.append(f"[{slug} {label}]")
            continue
        chips.append({
            "slug": slug, "name": document.name, "label": label, "text": item.text,
            "complete": document.complete,
        })
    return chips, unverified


def summarize_selection(items: list[SelectedItem], skipped: int) -> dict:
    """What the answer was built from, for the response the reader sees."""
    return {
        "docs_used": sorted({item.slug for item in items}),
        "items_used": len(items),
        "items_skipped": min(int(skipped), MAX_SKIP_NOTICE),
    }
