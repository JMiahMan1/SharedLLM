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
MAX_NAME = 60
MAX_FACES = 30
EVERYONE = "*"

_TABLES = """
CREATE TABLE IF NOT EXISTS hearts (owner TEXT, photo INTEGER, person TEXT, at INTEGER DEFAULT (unixepoch()), PRIMARY KEY (owner, photo, person));
CREATE TABLE IF NOT EXISTS words (id INTEGER PRIMARY KEY, owner TEXT, photo INTEGER, person TEXT, text TEXT, at INTEGER DEFAULT (unixepoch()));
CREATE INDEX IF NOT EXISTS words_photo ON words (owner, photo);
CREATE TABLE IF NOT EXISTS hidden (kind TEXT, what TEXT, person TEXT, by TEXT, PRIMARY KEY (kind, what, person));
CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY, owner TEXT NOT NULL, photo INTEGER NOT NULL, name TEXT NOT NULL,
    x REAL NOT NULL DEFAULT 0.5, y REAL NOT NULL DEFAULT 0.5, w REAL NOT NULL DEFAULT 0.25, h REAL NOT NULL DEFAULT 0.25,
    by TEXT NOT NULL, at INTEGER DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS faces_photo ON faces (owner, photo);
CREATE INDEX IF NOT EXISTS faces_name ON faces (owner, name);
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


def _face_name(text: str) -> str:
    return " ".join(str(text or "").split())[:MAX_NAME].strip()


def _unit(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return min(high, max(low, number))


def summary(person: str) -> dict[tuple[str, int], dict[str, Any]]:
    """For every marked picture this person sees: how many hearts and words, faces, and whether theirs is one."""
    mine = owner("mine", person)
    out: dict[tuple[str, int], dict[str, Any]] = defaultdict(lambda: {"hearts": 0, "hearted": False, "words": 0, "faces": []})
    with _open() as db:
        for who, photo, count, own in db.execute(
            "SELECT owner, photo, COUNT(*), MAX(person = ?) FROM hearts WHERE owner IN ('family', ?) GROUP BY owner, photo", (person, mine)
        ):
            out[("family" if who == "family" else "mine", photo)] |= {"hearts": count, "hearted": bool(own)}
        for who, photo, count in db.execute(
            "SELECT owner, photo, COUNT(*) FROM words WHERE owner IN ('family', ?) GROUP BY owner, photo", (mine,)
        ):
            out[("family" if who == "family" else "mine", photo)]["words"] = count
        for who, photo, name in db.execute(
            "SELECT owner, photo, name FROM faces WHERE owner IN ('family', ?) ORDER BY name COLLATE NOCASE, id", (mine,)
        ):
            faces = out[("family" if who == "family" else "mine", photo)]["faces"]
            if name not in faces:
                faces.append(name)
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


def _faces(db: sqlite3.Connection, own: str, photo: int) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id, name, x, y, w, h, by, at FROM faces WHERE owner = ? AND photo = ? ORDER BY id", (own, photo)
    ).fetchall()
    return [
        {"id": i, "name": name, "x": x, "y": y, "w": w, "h": h, "by": who, "at": at}
        for i, name, x, y, w, h, who, at in rows
    ]


def faces_for(source: str, person: str, photos: list[int]) -> dict[int, list[str]]:
    """The names given to faces on these pictures, as this person sees them.

    Family-wide names (owner ``family``) or the person's own marks, deduped:
    the same name twice is still one person.
    """
    own = owner(source, person)
    out: dict[int, list[str]] = {}
    with _open() as db:
        for photo in photos:
            rows = db.execute(
                "SELECT name FROM faces WHERE owner = ? AND photo = ? ORDER BY id", (own, photo)
            ).fetchall()
            out[photo] = sorted({str(row[0]) for row in rows if row and str(row[0]).strip()})
    return out


def details(source: str, photo: int, person: str) -> dict[str, Any]:
    """Who gave a heart, what was written, and the people named in the picture."""
    where = (owner(source, person), photo)
    with _open() as db:
        hearts = [who for (who,) in db.execute("SELECT person FROM hearts WHERE owner = ? AND photo = ? ORDER BY at, rowid", where)]
        words = db.execute("SELECT id, person, text, at FROM words WHERE owner = ? AND photo = ? ORDER BY id", where).fetchall()
        faces = _faces(db, *where)
    return {
        "hearts": hearts,
        "words": [{"id": i, "person": who, "text": text, "at": at} for i, who, text, at in words],
        "faces": faces,
    }


def add_face(source: str, photo: int, person: str, name: str,
             *, x: float = 0.5, y: float = 0.5, w: float = 0.25, h: float = 0.25) -> bool:
    """Name a face in a picture. The same name twice is still one person."""
    clean = _face_name(name)
    if not clean:
        return False
    with _open() as db:
        own = owner(source, person)
        if db.execute("SELECT 1 FROM faces WHERE owner = ? AND photo = ? AND name = ? COLLATE NOCASE", (own, photo, clean)).fetchone():
            return True
        count = db.execute("SELECT COUNT(*) FROM faces WHERE owner = ? AND photo = ?", (own, photo)).fetchone()[0]
        if count >= MAX_FACES:
            return False
        db.execute(
            "INSERT INTO faces (owner, photo, name, x, y, w, h, by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (own, photo, clean, _unit(x, 0.5, 0.0, 1.0), _unit(y, 0.5, 0.0, 1.0),
             _unit(w, 0.25, 0.01, 1.0), _unit(h, 0.25, 0.01, 1.0), person),
        )
    return True


def rename_face(source: str, photo: int, person: str, number: int, name: str) -> bool:
    clean = _face_name(name)
    if not clean:
        return False
    with _open() as db:
        own = owner(source, person)
        db.execute("DELETE FROM faces WHERE owner = ? AND photo = ? AND id != ? AND name = ? COLLATE NOCASE",
                   (own, photo, number, clean))
        return db.execute(
            "UPDATE faces SET name = ? WHERE id = ? AND owner = ? AND photo = ?", (clean, number, own, photo)
        ).rowcount > 0


def remove_face(source: str, photo: int, person: str, number: int) -> bool:
    with _open() as db:
        return db.execute(
            "DELETE FROM faces WHERE id = ? AND owner = ? AND photo = ?", (number, owner(source, person), photo)
        ).rowcount > 0


def face_profiles(person: str, source: str = "") -> list[dict[str, Any]]:
    """Names already used on visible pictures, for the face search list."""
    mine = owner("mine", person)
    if source in ("family", "mine"):
        owners = (owner(source, person),)
    else:
        owners = ("family", mine)
    marks = ", ".join("?" for _ in owners)
    with _open() as db:
        rows = db.execute(
            f"SELECT name, COUNT(DISTINCT photo) AS photos, COUNT(*) AS faces FROM faces WHERE owner IN ({marks}) "
            "GROUP BY name COLLATE NOCASE ORDER BY name COLLATE NOCASE",
            owners,
        ).fetchall()
    return [{"name": name, "photos": photos, "faces": faces} for name, photos, faces in rows]


def photos_with_face(person: str, name: str, source: str = "") -> set[tuple[str, int]]:
    """The (source, photo) pairs where this visible profile was named."""
    clean = _face_name(name)
    if not clean:
        return set()
    mine = owner("mine", person)
    if source in ("family", "mine"):
        owners = (owner(source, person),)
    else:
        owners = ("family", mine)
    marks = ", ".join("?" for _ in owners)
    with _open() as db:
        rows = db.execute(
            f"SELECT owner, photo FROM faces WHERE owner IN ({marks}) AND name = ? COLLATE NOCASE",
            (*owners, clean),
        ).fetchall()
    return {("family" if who == "family" else "mine", photo) for who, photo in rows}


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
        total = sum(
            db.execute(f"DELETE FROM {table} WHERE person = ? OR {column} = ?", (person, mine)).rowcount
            for table, column in (("hearts", "owner"), ("words", "owner"), ("hidden", "person"))
        )
        total += db.execute("DELETE FROM faces WHERE by = ? OR owner = ?", (person, mine)).rowcount
        return total
