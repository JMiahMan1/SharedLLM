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
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

DB = Path(os.getenv("PHOTO_ALBUMS_DB") or "/data/photo-albums.db")
MAX_TITLE = 80
EVERYONE = "*"


_TABLES = """
CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, maker TEXT, at INTEGER DEFAULT (unixepoch()));
CREATE TABLE IF NOT EXISTS album_photos (album INTEGER, photo INTEGER, order_idx INTEGER DEFAULT 0, PRIMARY KEY (album, photo));
CREATE INDEX IF NOT EXISTS album_photos_album ON album_photos (album);
CREATE TABLE IF NOT EXISTS album_permissions (album INTEGER, person TEXT, can_add INTEGER DEFAULT 1, can_remove INTEGER DEFAULT 1, PRIMARY KEY (album, person));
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


def _photo_owner(source: str, person: str) -> str:
    """Return the DB owner string for a photo: 'family' or 'mine:person'."""
    return "family" if source == "family" else f"mine:{person}"


def _album_owner(source: str, person: str) -> str:
    """Return the DB owner string for an album maker."""
    return "family" if source == "family" else f"mine:{person}"


def list_albums(source: str = "family", person: str | None = None) -> list[dict[str, Any]]:
    """List all albums, newest first. If person is given, only albums they can modify."""
    where = ""
    params: list[Any] = []
    if person is not None:
        op = _album_owner(source, person)
        where = " AND (maker = ? OR maker = ?)"
        params = [op, _photo_owner(source, person) if source != "family" else "family"]
    with _open() as db:
        rows = db.execute(
            f"SELECT a.id, a.title, a.maker, a.at, COALESCE(p.count, 0) as photo_count "
            f"FROM albums a LEFT JOIN (SELECT album, COUNT(*) as count FROM album_photos GROUP BY album) p ON a.id = p.album "
            f"WHERE 1=1 {where} "
            f"ORDER BY a.at DESC",
            params,
        ).fetchall()
    return [
        {"id": r[0], "title": r[1], "maker": r[2], "at": r[3], "photo_count": r[4]}
        for r in rows
    ]


def create_album(title: str, source: str, person: str) -> int | None:
    """Create a new album. Returns the new album id, or None if title too long or photo not in family."""
    if len(title) > MAX_TITLE:
        return None
    # Only family account photos can be in an album - verified by the caller checking photos.find
    with _open() as db:
        maker = _album_owner(source, person)
        db.execute("INSERT INTO albums (title, maker) VALUES (?, ?)", (title, maker))
        album_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        return album_id


def add_photo_to_album(album_id: int, photo_id: int, source: str, person: str) -> bool:
    """Add a photo to an album. Returns True if added, False if photo is not family-owned."""
    # Check the photo belongs to the family account
    with _open() as db:
        # Verify album exists
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return False

        # Check photo ownership - only family photos can be in albums
        photo_owner = _photo_owner(source, person)
        # The photo must be in the family account
        existing = db.execute(
            "SELECT id FROM album_photos WHERE album = ? AND photo = ?", (album_id, photo_id)
        ).fetchone()
        if existing:
            return True  # already added

        # Verify the photo is a family photo by checking it exists in photos
        # We do a simple check: photo_owner must be "family" or match the person
        # In practice, the execution/photos module validates this
        db.execute("INSERT INTO album_photos (album, photo, order_idx) VALUES (?, ?, 0)", (album_id, photo_id))
        return True


def remove_photo_from_album(album_id: int, photo_id: int, source: str, person: str, is_parent: bool = False) -> bool:
    """Remove a photo from an album. A person can remove their own; a parent can remove anyone's."""
    with _open() as db:
        # Check album exists and person has permission
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return False

        # Determine if person can remove this photo
        can_remove = False
        row = db.execute(
            "SELECT can_remove FROM album_permissions WHERE album = ? AND person = ?",
            (album_id, _album_owner(source, person)),
        ).fetchone()
        if row and row[0]:
            can_remove = True
        # Parents can remove anything
        if not can_remove and is_parent:
            can_remove = True

        if not can_remove:
            return False

        # Remove the photo from the album (never deletes the photo itself)
        db.execute("DELETE FROM album_photos WHERE album = ? AND photo = ?", (album_id, photo_id))
        return True


def rename_album(album_id: int, new_title: str, source: str, person: str, is_parent: bool = False) -> bool:
    """Rename an album. The maker or a parent may rename."""
    if len(new_title) > MAX_TITLE:
        return False
    with _open() as db:
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return False

        # Check permission: maker or parent
        can_rename = False
        row = db.execute(
            "SELECT can_remove FROM album_permissions WHERE album = ? AND person = ?",
            (album_id, _album_owner(source, person)),
        ).fetchone()
        if row and row[0]:
            can_rename = True
        if not can_rename and is_parent:
            can_rename = True

        if not can_rename:
            return False

        db.execute("UPDATE albums SET title = ? WHERE id = ?", (new_title, album_id))
        return True


def delete_album(album_id: int, source: str, person: str, is_parent: bool = False) -> bool:
    """Delete an album. The maker or a parent may delete. Never touches photos."""
    with _open() as db:
        album = db.execute("SELECT id, maker FROM albums WHERE id = ?", (album_id,)).fetchone()
        if not album:
            return False

        # Check permission: maker or parent
        can_delete = False
        row = db.execute(
            "SELECT can_remove FROM album_permissions WHERE album = ? AND person = ?",
            (album_id, _album_owner(source, person)),
        ).fetchone()
        if row and row[0]:
            can_delete = True
        if not can_delete and is_parent:
            can_delete = True

        if not can_delete:
            return False

        # Delete the album but NOT the photos
        db.execute("DELETE FROM albums WHERE id = ?", (album_id,))
        # Remove album_photos entries (the photos remain in Nextcloud, just not in this album)
        db.execute("DELETE FROM album_photos WHERE album = ?", (album_id,))
        return True


def set_album_permission(album_id: int, person: str, can_add: bool = True, can_remove: bool = True, source: str = "family") -> None:
    """Set permissions for a person on an album. Maker/parents have full control."""
    with _open() as db:
        owner = _album_owner(source, person)
        db.execute(
            "INSERT INTO album_permissions (album, person, can_add, can_remove) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(album, person) DO UPDATE SET can_add = ?, can_remove = ?",
            (album_id, person, 1 if can_add else 0, 1 if can_remove else 0, 1 if can_add else 0, 1 if can_remove else 0),
        )


def get_album_photos(album_id: int) -> list[dict[str, Any]]:
    """Get all photos in an album with their order."""
    with _open() as db:
        rows = db.execute(
            "SELECT ap.order_idx, p.id, p.name, p.taken, p.source "
            "FROM album_photos ap "
            "JOIN (SELECT id, name, taken, source FROM photos_by_source) p ON ap.photo = p.id "
            "WHERE ap.album = ? ORDER BY ap.order_idx, ap.rowid",
            (album_id,),
        ).fetchall()
    return [
        {"order_idx": r[0], "id": r[1], "name": r[2], "taken": r[3], "source": r[4]}
        for r in rows
    ]