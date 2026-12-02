"""Encouraging verses for Bible reading milestones and returns.

Verse references and message templates live in ``data/encouragements.json``
(configurable via ``BIBLE_ENCOURAGEMENTS_PATH``). Only references are stored;
verse text is resolved dynamically from the local Bible database when a
Session is available.
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from . import books as book_table
from .models import BibleVerse

_DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "encouragements.json"


@dataclass(frozen=True)
class EncouragingVerse:
    reference: str
    text: str
    book: str
    chapter: int
    verse: int
    osis: str = ""
    end_verse: int = 0


def _data_path() -> Path:
    override = os.environ.get("BIBLE_ENCOURAGEMENTS_PATH", "").strip()
    return Path(override) if override else _DEFAULT_PATH


_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": None}


def load_encouragements(path: Path | None = None) -> dict[str, Any]:
    """Load encouragement data from JSON, cached by path+mtime."""
    p = path or _data_path()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        mtime = None
    if _CACHE["path"] == p and _CACHE["mtime"] == mtime and _CACHE["data"] is not None:
        return _CACHE["data"]
    data = json.loads(p.read_text(encoding="utf-8"))
    _CACHE.update({"path": p, "mtime": mtime, "data": data})
    return data


def templates() -> dict[str, Any]:
    """Message templates for reminders."""
    return load_encouragements().get("templates", {})


def _ref_label(ref: dict[str, Any]) -> str:
    book = str(ref.get("book") or ref.get("osis") or "")
    chapter = int(ref.get("chapter") or 0)
    verse = int(ref.get("verse") or 0)
    end = int(ref.get("end_verse") or verse)
    if end and end != verse:
        return f"{book} {chapter}:{verse}-{end}"
    return f"{book} {chapter}:{verse}"


def _resolve_text(session: Session | None, ref: dict[str, Any], version: str | None = None) -> str:
    if session is None:
        return ""
    osis = str(ref.get("osis") or "")
    if not osis:
        osis = book_table.resolve_book(str(ref.get("book") or "")) or ""
    if not osis:
        return ""
    chapter = int(ref.get("chapter") or 0)
    verse = int(ref.get("verse") or 0)
    end = int(ref.get("end_verse") or verse)
    if not chapter or not verse:
        return ""
    # Pick version: explicit > any installed version with the verse.
    ver = version
    if not ver:
        row = session.exec(
            select(BibleVerse.version_code).where(
                BibleVerse.osis == osis, BibleVerse.chapter == chapter, BibleVerse.verse == verse
            ).limit(1)
        ).first()
        ver = str(row) if row else ""
    if not ver:
        return ""
    parts: list[str] = []
    for v in range(verse, max(verse, end) + 1):
        row = session.get(BibleVerse, {"version_code": ver, "osis": osis, "chapter": chapter, "verse": v})
        if row is not None and row.text:
            parts.append(str(row.text).strip())
    return " ".join(parts).strip()


def _to_verse(ref: dict[str, Any], session: Session | None = None, version: str | None = None) -> EncouragingVerse:
    book = str(ref.get("book") or "")
    chapter = int(ref.get("chapter") or 0)
    verse = int(ref.get("verse") or 0)
    end = int(ref.get("end_verse") or verse)
    osis = str(ref.get("osis") or "") or (book_table.resolve_book(book) or "")
    return EncouragingVerse(
        reference=_ref_label(ref),
        text=_resolve_text(session, ref, version),
        book=book,
        chapter=chapter,
        verse=verse,
        osis=osis,
        end_verse=end,
    )


def _refs(key: str) -> list[dict[str, Any]]:
    data = load_encouragements()
    val = data.get(key, [])
    return list(val) if isinstance(val, list) else []


def _milestone_refs() -> dict[int, dict[str, Any]]:
    data = load_encouragements()
    raw = data.get("streak_milestone", {})
    if not isinstance(raw, dict):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for k, v in raw.items():
        try:
            out[int(k)] = v
        except (TypeError, ValueError):
            continue
    return out


def __getattr__(name: str):
    # Backwards-compatible module-level constants (reference-only, no hardcoded text).
    if name == "WELCOME_BACK_VERSES":
        return [_to_verse(r) for r in _refs("welcome_back")]
    if name == "STREAK_MILESTONE_VERSES":
        return {k: _to_verse(v) for k, v in _milestone_refs().items()}
    if name == "DAILY_ENCOURAGEMENT_VERSES":
        return [_to_verse(r) for r in _refs("daily_encouragement")]
    raise AttributeError(name)


def pick_welcome_back(session: Session | None = None, version: str | None = None) -> EncouragingVerse:
    """Pick a random welcome-back verse."""
    refs = _refs("welcome_back")
    if not refs:
        return EncouragingVerse(reference="", text="", book="", chapter=0, verse=0)
    return _to_verse(random.choice(refs), session=session, version=version)


def pick_streak_milestone(
    days: int, session: Session | None = None, version: str | None = None
) -> EncouragingVerse | None:
    """Get the verse for a specific streak milestone, if defined."""
    ref = _milestone_refs().get(days)
    if ref is None:
        return None
    return _to_verse(ref, session=session, version=version)


def pick_daily_encouragement(session: Session | None = None, version: str | None = None) -> EncouragingVerse:
    """Pick a random daily encouragement verse."""
    refs = _refs("daily_encouragement")
    if not refs:
        return EncouragingVerse(reference="", text="", book="", chapter=0, verse=0)
    return _to_verse(random.choice(refs), session=session, version=version)
