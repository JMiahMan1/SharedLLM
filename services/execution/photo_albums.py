"""Albums the family makes together from its shared pictures.

An album keeps numbers of pictures in the household's account, never a picture. Everybody adds;
whoever added a picture or a parent takes it out again; whoever made the album or a parent renames
or deletes it. Taking out and deleting never touch the picture. Somebody's own picture gets into an
album as the copy the family is given of it. Nothing of Beloved or the private chat comes through here.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import photo_marks, photo_uploads, photos
from .photo_uploads import Refused

DB = Path(os.getenv("PHOTO_ALBUMS_DB") or "/data/photo-albums.db")
MAX_TITLE = 80

_TABLES = """
CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, maker TEXT NOT NULL, at INTEGER DEFAULT (unixepoch()));
CREATE TABLE IF NOT EXISTS pictures (album INTEGER, photo INTEGER, person TEXT NOT NULL, at INTEGER DEFAULT (unixepoch()), PRIMARY KEY (album, photo));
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


def _title(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        raise Refused(400, "Please give the album a name.")
    if len(text) > MAX_TITLE:
        raise Refused(400, f"This name is too long. {MAX_TITLE} letters fit.")
    return text


def _make(title: str, person: str) -> int:
    with _open() as db:
        return int(db.execute("INSERT INTO albums (title, maker) VALUES (?, ?)", (_title(title), person)).lastrowid or 0)


def _album(db: sqlite3.Connection, number: int) -> tuple[str, str]:
    row = db.execute("SELECT title, maker FROM albums WHERE id = ?", (number,)).fetchone()
    if row is None:
        raise Refused(404, "This album is not there any more.")
    return row


def _change(number: int, person: str, parent: bool, title: str | None) -> None:
    """Rename the album, or delete it when there is no new title."""
    with _open() as db:
        _, maker = _album(db, number)
        if not (parent or maker == person):
            raise Refused(403, "Only a parent or whoever made this album can do that.")
        if title is not None:
            db.execute("UPDATE albums SET title = ? WHERE id = ?", (_title(title), number))
            return
        db.execute("DELETE FROM pictures WHERE album = ?", (number,))
        db.execute("DELETE FROM albums WHERE id = ?", (number,))


def _add(number: int, photo: int, person: str) -> bool:
    with _open() as db:
        _album(db, number)
        return db.execute("INSERT OR IGNORE INTO pictures (album, photo, person) VALUES (?, ?, ?)", (number, photo, person)).rowcount > 0


def _remove(number: int, photo: int, person: str, parent: bool) -> None:
    with _open() as db:
        _album(db, number)
        row = db.execute("SELECT person FROM pictures WHERE album = ? AND photo = ?", (number, photo)).fetchone()
        if row and not (parent or row[0] == person):
            raise Refused(403, "Only a parent or whoever added this photo can take it out.")
        db.execute("DELETE FROM pictures WHERE album = ? AND photo = ?", (number, photo))


def _all() -> list[dict[str, Any]]:
    with _open() as db:
        inside: dict[int, list[int]] = {}
        for album, photo in db.execute("SELECT album, photo FROM pictures ORDER BY at, rowid"):
            inside.setdefault(album, []).append(photo)
        return [{"id": number, "title": title, "maker": maker, "photos": inside.get(number, [])}
                for number, title, maker in db.execute("SELECT id, title, maker FROM albums ORDER BY id DESC")]


def _inside(number: int) -> tuple[str, str, dict[int, str]]:
    with _open() as db:
        title, maker = _album(db, number)
        return title, maker, dict(db.execute("SELECT photo, person FROM pictures WHERE album = ?", (number,)).fetchall())


def forget(person: str) -> int:
    """A deleted person's name goes; the family keeps its albums."""
    with _open() as db:
        return (db.execute("UPDATE albums SET maker = '' WHERE maker = ?", (person,)).rowcount
                + db.execute("UPDATE pictures SET person = '' WHERE person = ?", (person,)).rowcount)


async def _there(user_context: Any) -> dict[int, dict[str, Any]] | None:
    """The family's pictures by number; None while they cannot be read, so that nothing looks deleted."""
    account = photos.sources(user_context).get(photos.SHARED)
    index = await photos._index_for(account, photos.FIRST_WAIT_S) if account else None
    return index.by_id if index is not None and index.items is not None else None


async def list_all(user_context: Any) -> list[dict[str, Any]]:
    """Newest album first; the cover is the first picture that is still there."""
    there, person, parent = await _there(user_context), photos._who(user_context), photos.is_parent(user_context)
    out = []
    for album in await asyncio.to_thread(_all):
        numbers = [n for n in album["photos"] if there is None or n in there]
        out.append({"id": album["id"], "title": album["title"], "maker": album["maker"], "count": len(numbers),
                    "cover": numbers[0] if numbers else None, "may_change": parent or album["maker"] == person})
    return out


async def look(user_context: Any, number: int) -> dict[str, Any]:
    """One album with its pictures in the order they were taken."""
    title, maker, inside = await asyncio.to_thread(_inside, number)
    there, person, parent = await _there(user_context), photos._who(user_context), photos.is_parent(user_context)
    if there is None:
        raise Refused(503, "The family photos cannot be shown right now. Please try again.")
    marks = await photos._marked(photo_marks.summary, user_context, {})
    found = sorted((there[n] for n in inside if n in there), key=lambda item: (item["taken"], item["id"]))
    return {
        "id": number, "title": title, "maker": maker, "may_change": parent or maker == person,
        "photos": [photos._public(item, photos.SHARED) | marks.get((photos.SHARED, item["id"]), {})
                   | {"may_remove": parent or inside[item["id"]] == person} for item in found],
    }


async def act(user_context: Any, *, action: str, album: int, title: str, source: str, file_id: int) -> dict[str, Any]:
    person, parent = photos._who(user_context), photos.is_parent(user_context)
    if action == "make":
        return {"id": await asyncio.to_thread(_make, title, person)}
    if action == "look":
        return await look(user_context, album)
    if action in ("rename", "delete"):
        await asyncio.to_thread(_change, album, person, parent, title if action == "rename" else None)
    elif action == "remove":
        await asyncio.to_thread(_remove, album, file_id, person, parent)
    elif action == "add":
        await asyncio.to_thread(_inside, album)  # an album that is gone gets no picture shared for it
        if source == photos.OWN:
            _, file_id = await photo_uploads.share(user_context, file_id)
            if not file_id:
                raise Refused(503, "The family has the photo now. It can go into the album in a minute.")
        elif await photos.find(user_context, source, file_id) is None:
            raise Refused(404, "No such photo")
        return {"new": await asyncio.to_thread(_add, album, file_id, person)}
    return {"ok": True}
