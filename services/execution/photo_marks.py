"""What the family adds to its pictures: hearts, a few words, and what should not come up as a memory.

Only the number of a picture is kept, never the picture. A picture is ``family`` for everybody, or
belongs to the one person whose own account it is in; those marks are for that person alone.
Nothing of Beloved or the private chat ever comes through here.
"""

from __future__ import annotations

import os
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DB = Path(os.getenv("PHOTO_MARKS_DB") or "/data/photo-marks.db")
MAX_WORDS = 500
EVERYONE = "*"

_TABLES = """
CREATE TABLE IF NOT EXISTS hearts (owner TEXT, photo INTEGER, person TEXT, at INTEGER DEFAULT (unixepoch()), PRIMARY KEY (owner, photo, person));
CREATE TABLE IF NOT EXISTS words (id INTEGER PRIMARY KEY, owner TEXT, photo INTEGER, person TEXT, text TEXT, at INTEGER DEFAULT (unixepoch()));
CREATE INDEX IF NOT EXISTS words_photo ON words (owner, photo);
CREATE TABLE IF NOT EXISTS hidden (kind TEXT, what TEXT, person TEXT, by TEXT, PRIMARY KEY (kind, what, person));
"""


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    try:
        db.executescript(_TABLES)
        with db:
            yield db
    finally:
        db.close()


def owner(source: str, person: str) -> str:
    return "family" if source == "family" else f"mine:{person}"


def summary(person: str) -> dict[tuple[str, int], dict[str, Any]]:
    """For every marked picture this person sees: how many hearts and words, and whether theirs is one."""
    mine = owner("mine", person)
    out: dict[tuple[str, int], dict[str, Any]] = defaultdict(lambda: {"hearts": 0, "hearted": False, "words": 0})
    with _open() as db:
        for who, photo, count, own in db.execute(
            "SELECT owner, photo, COUNT(*), MAX(person = ?) FROM hearts WHERE owner IN ('family', ?) GROUP BY owner, photo", (person, mine)
        ):
            out[("family" if who == "family" else "mine", photo)] |= {"hearts": count, "hearted": bool(own)}
        for who, photo, count in db.execute(
            "SELECT owner, photo, COUNT(*) FROM words WHERE owner IN ('family', ?) GROUP BY owner, photo", (mine,)
        ):
            out[("family" if who == "family" else "mine", photo)]["words"] = count
    return dict(out)


def hidden(person: str) -> tuple[set[str], set[str]]:
    """Pictures (``family:12``) and days (``2019-05-04``) that are not memories for this person."""
    found: dict[str, set[str]] = {"photo": set(), "day": set()}
    with _open() as db:
        for kind, what in db.execute("SELECT kind, what FROM hidden WHERE person IN (?, ?)", (person, EVERYONE)):
            found[kind].add(what)
    return found["photo"], found["day"]


def heart(source: str, photo: int, person: str, on: bool) -> None:
    with _open() as db:
        if on:
            db.execute("INSERT OR IGNORE INTO hearts (owner, photo, person) VALUES (?, ?, ?)", (owner(source, person), photo, person))
        else:
            db.execute("DELETE FROM hearts WHERE owner = ? AND photo = ? AND person = ?", (owner(source, person), photo, person))


def details(source: str, photo: int, person: str) -> dict[str, Any]:
    """Who gave a heart and what was written, oldest first."""
    where = (owner(source, person), photo)
    with _open() as db:
        hearts = [who for (who,) in db.execute("SELECT person FROM hearts WHERE owner = ? AND photo = ? ORDER BY at, rowid", where)]
        words = db.execute("SELECT id, person, text, at FROM words WHERE owner = ? AND photo = ? ORDER BY id", where).fetchall()
    return {"hearts": hearts, "words": [{"id": i, "person": who, "text": text, "at": at} for i, who, text, at in words]}


def write(source: str, photo: int, person: str, text: str) -> None:
    with _open() as db:
        db.execute("INSERT INTO words (owner, photo, person, text) VALUES (?, ?, ?, ?)", (owner(source, person), photo, person, text[:MAX_WORDS]))


def erase(source: str, photo: int, person: str, number: int, *, parent: bool) -> bool:
    """Take back one's own words; a parent may take back anybody's."""
    with _open() as db:
        return db.execute(
            "DELETE FROM words WHERE id = ? AND owner = ? AND photo = ? AND (? OR person = ?)",
            (number, owner(source, person), photo, parent, person),
        ).rowcount > 0


def hide(kind: str, what: str, person: str, on: bool, *, everyone: bool = False) -> None:
    """Keep a picture or a day out of the stories, for oneself or (parents) for everybody."""
    with _open() as db:
        if on:
            db.execute("INSERT OR REPLACE INTO hidden VALUES (?, ?, ?, ?)", (kind, what, EVERYONE if everyone else person, person))
        elif everyone:
            db.execute("DELETE FROM hidden WHERE kind = ? AND what = ? AND person IN (?, ?)", (kind, what, person, EVERYONE))
        else:
            db.execute("DELETE FROM hidden WHERE kind = ? AND what = ? AND person = ?", (kind, what, person))


def hidden_list(person: str) -> list[dict[str, Any]]:
    """What this person can bring back again."""
    with _open() as db:
        rows = db.execute("SELECT kind, what, person FROM hidden WHERE person IN (?, ?) ORDER BY kind, what", (person, EVERYONE)).fetchall()
    return [{"kind": kind, "what": what, "everyone": who == EVERYONE} for kind, what, who in rows]


def forget(person: str) -> int:
    """Everything a deleted person left behind here."""
    with _open() as db:
        mine = owner("mine", person)
        return sum(
            db.execute(f"DELETE FROM {table} WHERE person = ? OR {column} = ?", (person, mine)).rowcount
            for table, column in (("hearts", "owner"), ("words", "owner"), ("hidden", "person"))
        )
