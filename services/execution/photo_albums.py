"""Albums the family makes together from its shared photos.

An album has a title (max 80 chars), a maker, a timestamp, and a cover photo.
Only photos of the FAMILY account may be added to an album. A photo of one's own
answers 409 "Share it with the family first". Everybody in the family may add a photo
to an album; one may take out what one added oneself, a parent may take out anything.
The maker or a parent may rename or delete an album. Deleting an album never touches a
photo. A photo that no longer exists in Nextcloud is left out silently.
"""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DB = Path(os.getenv("PHOTO_ALBUMS_DB") or "/data/photo-albums.db")
MAX_TITLE = 80


_TABLES = """
CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, maker TEXT, at INTEGER DEFAULT (unixepoch()), cover_photo INTEGER);
CREATE TABLE IF NOT EXISTS album_photos (album INTEGER, photo INTEGER, added_by TEXT, order_idx INTEGER DEFAULT 0, PRIMARY KEY (album, photo));
CREATE INDEX IF NOT EXISTS album_photos_album ON album_photos (album);
"""


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    try:
        db.executescript(_TABLES)
        # Migration: add cover_photo if missing.
        cols = {r[1] for r in db.execute("PRAGMA table_info(albums)").fetchall()}
        if "cover_photo" not in cols:
            db.execute("ALTER TABLE albums ADD COLUMN cover_photo INTEGER")
        with db:
            yield db
    finally:
        db.close()


def _photo_owner(source: str, person: str) -> str:
    """Return the DB owner string for a photo: 'family' or 'mine:person'."""
    return "family" if source == "family" else f"mine:{person}"


def _album_owner(source: str, person: str) -> str:
    """Return the DB owner string for an album maker."""
    return "family" if source == "family" else f"mine:{person}"


def _is_maker(source: str, person: str, album_maker: str) -> bool:
    """Check if person is the album maker."""
    return _album_owner(source, person) == album_maker


def list_albums(source: str = "family", person: str | None = None) -> list[dict[str, Any]]:
    """List all albums, newest first. If person is given, only albums they can modify."""
    where = ""
    params: list[Any] = []
    if person is not None:
        op = _album_owner(source, person)
        where = " AND (maker = ?)"
        params = [op]
    with _open() as db:
        rows = db.execute(
            f"SELECT a.id, a.title, a.maker, a.at, a.cover_photo, COALESCE(p.count, 0) as photo_count "
            f"FROM albums a LEFT JOIN (SELECT album, COUNT(*) as count FROM album_photos GROUP BY album) p ON a.id = p.album "
            f"WHERE 1=1 {where} "
            f"ORDER BY a.at DESC",
            params,
        ).fetchall()
    return [
        {"id": r[0], "title": r[1], "maker": r[2], "at": r[3], "cover_photo": r[4], "photo_count": r[5]}
        for r in rows
    ]


def create_album(title: str, source: str, person: str) -> int | None:
    """Create a new album. Returns the new album id, or None if title too long."""
    if len(title) > MAX_TITLE:
        return None
    with _open() as db:
        maker = (person or "").strip().lower()
        db.execute("INSERT INTO albums (title, maker) VALUES (?, ?)", (title, maker))
        album_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        return album_id


def add_photo_to_album(album_id: int, photo_id: int, source: str, person: str) -> dict[str, str]:
    """Add a photo to an album.

    source: "family" or "mine" - the source of the photo being added
    Returns dict status:
    - {"status": "ok"} if added
    - {"status": "409", "error": "Share it with the family first"} if photo is personal ("mine")
    - {"status": "404", "error": "Photo not found"} if photo doesn't exist in the source account
    """
    # Validate: only family photos can be in albums
    # If source is "mine" (personal photo), require "Share it with the family first"
    if source == "mine":
        return {"status": "409", "error": "Share it with the family first"}

    # source is "family" - photo is from family account, allow it
    with _open() as db:
        # Check album exists
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return {"status": "404", "error": "Album not found"}

        # Check photo is not already in album
        existing = db.execute(
            "SELECT 1 FROM album_photos WHERE album = ? AND photo = ?", (album_id, photo_id)
        ).fetchone()
        if existing:
            return {"status": "ok"}

        # Store who added the photo
        added_by = (person or "").strip().lower()
        db.execute(
            "INSERT INTO album_photos (album, photo, added_by, order_idx) VALUES (?, ?, ?, 0)",
            (album_id, photo_id, added_by),
        )
        # Set cover from first photo added.
        db.execute("UPDATE albums SET cover_photo = COALESCE(cover_photo, ?) WHERE id = ?", (photo_id, album_id))
        return {"status": "ok"}


def remove_photo_from_album(album_id: int, photo_id: int, source: str, person: str, is_parent: bool = False) -> dict[str, str]:
    """Remove a photo from an album.

    Returns dict status:
    - {"status": "ok"} if removed
    - {"status": "404", "error": "Photo not in album"} if photo wasn't in album
    - {"status": "403", "error": "Permission denied"} if person can't remove it
    - {"status": "409", "error": "Share it with the family first"} if photo is personal
    """
    # Validate: only family photos can be removed from albums
    if source == "mine":
        return {"status": "409", "error": "Share it with the family first"}

    with _open() as db:
        # Check album exists
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return {"status": "404", "error": "Album not found"}

        # Check permission: person can remove if they added it, or if they're a parent
        adder = db.execute(
            "SELECT added_by FROM album_photos WHERE album = ? AND photo = ?", (album_id, photo_id)
        ).fetchone()
        if not adder:
            return {"status": "404", "error": "Photo not in album"}

        adder_name = (adder[0] or "").strip().lower()
        person_name = (person or "").strip().lower()

        can_remove = False
        # Person can remove what they themselves added
        if adder_name and adder_name == person_name:
            can_remove = True
        # Parent can remove anything
        if is_parent:
            can_remove = True

        if not can_remove:
            return {"status": "403", "error": "Permission denied"}

        # Remove the photo from the album (never deletes the photo itself)
        db.execute("DELETE FROM album_photos WHERE album = ? AND photo = ?", (album_id, photo_id))
        # If cover was removed, pick another photo.
        row = db.execute("SELECT cover_photo FROM albums WHERE id = ?", (album_id,)).fetchone()
        if row and row[0] == photo_id:
            nxt = db.execute("SELECT photo FROM album_photos WHERE album = ? ORDER BY order_idx, rowid LIMIT 1", (album_id,)).fetchone()
            db.execute("UPDATE albums SET cover_photo = ? WHERE id = ?", (nxt[0] if nxt else None, album_id))
        return {"status": "ok"}


def rename_album(album_id: int, new_title: str, source: str, person: str, is_parent: bool = False) -> dict[str, str]:
    """Rename an album. The maker or a parent may rename.

    Returns dict status:
    - {"status": "ok"} if renamed
    - {"status": "409", "error": "Title too long"} if title exceeds 80 chars
    - {"status": "403", "error": "Permission denied"} if person can't rename
    - {"status": "404", "error": "Album not found"} if album doesn't exist
    """
    if len(new_title) > MAX_TITLE:
        return {"status": "409", "error": "Title too long"}

    with _open() as db:
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return {"status": "404", "error": "Album not found"}

        # Check permission: maker or parent
        person_name = (person or "").strip().lower()
        maker = (album[1] or "").strip().lower()
        if not (is_parent or (maker and maker == person_name)):
            return {"status": "403", "error": "Permission denied"}

        db.execute("UPDATE albums SET title = ? WHERE id = ?", (new_title, album_id))
        return {"status": "ok"}


def delete_album(album_id: int, source: str, person: str, is_parent: bool = False) -> dict[str, str]:
    """Delete an album. The maker or a parent may delete. Never touches photos.

    Returns dict status:
    - {"status": "ok"} if deleted
    - {"status": "403", "error": "Permission denied"} if person can't delete
    - {"status": "404", "error": "Album not found"} if album doesn't exist
    """
    with _open() as db:
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return {"status": "404", "error": "Album not found"}

        # Check permission: maker or parent
        person_name = (person or "").strip().lower()
        maker = (album[1] or "").strip().lower()
        if not (is_parent or (maker and maker == person_name)):
            return {"status": "403", "error": "Permission denied"}

        # Delete the album but NOT the photos
        db.execute("DELETE FROM albums WHERE id = ?", (album_id,))
        # Remove album_photos entries (the photos remain in Nextcloud, just not in this album)
        db.execute("DELETE FROM album_photos WHERE album = ?", (album_id,))
        return {"status": "ok"}


def get_album_photos(album_id: int) -> list[dict[str, Any]]:
    """Get all photos in an album with their order.

    Returns photo entries from the album_photos table.
    The photo ID is included; caller resolves metadata.
    Photos whose IDs have no corresponding entry are silently omitted.
    """
    with _open() as db:
        rows = db.execute(
            "SELECT ap.order_idx, ap.added_by, ap.photo "
            "FROM album_photos ap "
            "WHERE ap.album = ? ORDER BY ap.order_idx, ap.rowid",
            (album_id,),
        ).fetchall()
    result = []
    for r in rows:
        order_idx = r[0]
        added_by = r[1]
        photo_id = r[2]
        result.append({
            "order_idx": order_idx,
            "id": photo_id,
            "added_by": added_by,
        })
    return result

def forget(person: str) -> int:
    """Remove a deleted person's name from albums; albums/photos stay."""
    with _open() as db:
        name = (person or "").strip().lower()
        mine = f"mine:{name}"
        n = 0
        n += db.execute("UPDATE albums SET maker = '' WHERE maker IN (?, ?)", (name, mine)).rowcount
        n += db.execute("UPDATE album_photos SET added_by = '' WHERE added_by IN (?, ?)", (name, mine)).rowcount
        return n
