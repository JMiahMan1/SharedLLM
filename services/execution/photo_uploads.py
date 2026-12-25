"""Pictures on their way in: from a phone or browser to a person's own Nextcloud, and from there to the family.

An upload only ever goes to the caller's own account. The family gets a picture when its owner
shares it, as a copy in the household's account. Nothing is deleted or replaced here: a file
name that is taken gets another name.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from . import http_client, photos
from .http_client import request
from .personal_data import NextcloudPersonalDataProvider

log = logging.getLogger("execution.photo_uploads")

DB = Path(os.getenv("PHOTO_UPLOADS_DB") or "/data/photo-uploads.db")
_TABLES = """
CREATE TABLE IF NOT EXISTS sent (account TEXT, sha256 TEXT, person TEXT, at INTEGER DEFAULT (unixepoch()), PRIMARY KEY (account, sha256));
"""
#: Nextcloud's number of the stored file, so that a picture just shared can go straight into an album.
_NUMBER = "ALTER TABLE sent ADD COLUMN file INTEGER"
_KIND = re.compile(r"(image|video)/[a-z0-9.+-]+")
_SHA = re.compile(r"[0-9a-f]{64}")


class Refused(Exception):
    """An answer for the person, with the HTTP status that goes with it."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=10)
    try:
        db.executescript(_TABLES)
        if "file" not in {row[1] for row in db.execute("PRAGMA table_info(sent)")}:
            db.execute(_NUMBER)
        with db:
            yield db
    finally:
        db.close()


def _label(account: NextcloudPersonalDataProvider) -> str:
    return hashlib.sha256(f"{account.base_url.rstrip('/')} {account.username}".encode()).hexdigest()[:24]


def _is_sent(account: NextcloudPersonalDataProvider, hashes: list[str]) -> set[str]:
    with _open() as db:
        there = {sha for (sha,) in db.execute("SELECT sha256 FROM sent WHERE account = ?", (_label(account),))}
    return there.intersection(hashes)


def _note(account: NextcloudPersonalDataProvider, sha256: str, person: str, file: int = 0) -> None:
    with _open() as db:
        db.execute("INSERT OR IGNORE INTO sent (account, sha256, person, file) VALUES (?, ?, ?, ?)", (_label(account), sha256, person, file or None))


def _number(account: NextcloudPersonalDataProvider, sha256: str) -> int:
    with _open() as db:
        row = db.execute("SELECT file FROM sent WHERE account = ? AND sha256 = ?", (_label(account), sha256)).fetchone()
    return int(row[0] or 0) if row else 0


def forget(person: str) -> int:
    """What a deleted person had sent; the pictures themselves stay in their accounts."""
    with _open() as db:
        return db.execute("DELETE FROM sent WHERE person = ?", (person,)).rowcount


def _own(user_context: Any) -> NextcloudPersonalDataProvider:
    account = photos.sources(user_context).get(photos.OWN)
    if account is None:
        raise Refused(409, "Connect your own Nextcloud account first, under Settings > Integrations. The family's account is not used for this.")
    return account


async def known(user_context: Any, pictures: list[dict[str, Any]]) -> list[str]:
    """Which of these are there already: sent before, or put there by another app under the same name and size."""
    account = _own(user_context)
    there = _is_sent(account, [p["sha256"] for p in pictures])
    index = await photos._index_for(account, photos.FIRST_WAIT_S)
    files = {(item["name"], item.get("size")) for item in index.items or []}
    return [p["sha256"] for p in pictures if p["sha256"] in there or (p["name"], p["size"]) in files]


def _free_name(name: str, sha256: str, attempt: int) -> str:
    stem, dot, end = name.rpartition(".")
    if not dot:
        stem, end = name, ""
    return f"{stem}{['', f'-{sha256[:8]}', f'-{sha256[:16]}'][attempt]}{dot}{end}"


async def _put(account: NextcloudPersonalDataProvider, folder: str, name: str, opened: Callable[[], IO[bytes]], kind: str,
               taken: int, sha256: str) -> int:
    """Store a new file and give Nextcloud's number for it. ``If-None-Match`` makes Nextcloud refuse to write over one that is there."""
    await account.ensure_directory(folder)
    status = 0
    for attempt in range(3):
        with opened() as body:  # opened for each try: aiohttp closes what it has sent
            answer = await request(
                "PUT", account.file_url(f"{folder}/{_free_name(name, sha256, attempt)}"), data=body,
                auth=(account.username, account.password), timeout=900, verify=False, keep_login=False,
                headers={"Content-Type": kind, "If-None-Match": "*", "X-OC-Mtime": str(taken)},
            )
        status = answer["status_code"]
        if status in (200, 201, 204):
            # The number, filled up with zeros, and then the name of the server: 00001234ocabcdef
            number = re.match(r"\d+", next((v for k, v in answer["headers"].items() if k.lower() == "oc-fileid"), ""))
            return int(number[0]) if number else 0
        if status != 412:
            break
    log.warning("a picture could not be stored: Nextcloud answered %s", status)
    if status == 507:
        raise Refused(507, "This Nextcloud account is full.")
    if status in (401, 403):
        raise Refused(502, "Nextcloud did not accept the login of this account.")
    raise Refused(502, "Nextcloud could not store the picture right now. Please try again.")


def _again(body: IO[bytes]) -> Callable[[], IO[bytes]]:
    """The file from its start, as often as it is asked for."""
    def opened() -> IO[bytes]:
        again = os.fdopen(os.dup(body.fileno()), "rb")
        again.seek(0)
        return again

    return opened


def _sum(body: IO[bytes]) -> str:
    digest = hashlib.sha256()
    body.seek(0)
    while chunk := body.read(1 << 20):
        digest.update(chunk)
    return digest.hexdigest()


def _folder(taken: int, below: str) -> str:
    return f"{photos.photo_folders()[0]}/{below}/{datetime.fromtimestamp(taken, UTC):%Y/%m}"


def _soon(account: NextcloudPersonalDataProvider) -> None:
    """Have the list looked at again the next time somebody opens it."""
    index = photos._indexes.get(photos._key(account, photos.photo_folders()))
    if index:
        index.checked = 0.0


async def keep(user_context: Any, *, name: str, taken: int, sha256: str, kind: str, body: IO[bytes]) -> bool:
    """Put an uploaded picture into the caller's own account; False when it was there already."""
    account = _own(user_context)
    if not _KIND.fullmatch(kind):
        raise Refused(415, "Only pictures and videos can be added here.")
    found = await asyncio.to_thread(_sum, body)
    if sha256 and sha256 != found:
        raise Refused(400, "The file did not arrive complete. Please try again.")
    if _is_sent(account, [found]):
        return False
    name = account.sanitize_filename(name, "photo.jpg")

    number = await _put(account, _folder(taken, "Jarvis"), name, _again(body), kind, taken, found)
    _note(account, found, photos._who(user_context), number)
    _soon(account)
    return True


async def share(user_context: Any, file_id: int) -> tuple[bool, int]:
    """Copy one of the caller's own pictures to the family's account.

    Whether it is new there, and the number of the family's copy (0 when Nextcloud did not say).
    """
    account = _own(user_context)
    family = photos.sources(user_context).get(photos.SHARED)
    if family is None:
        raise Refused(503, "The family's Nextcloud account is not set up yet.")
    item = (await photos._index_for(account, photos.FIRST_WAIT_S)).by_id.get(file_id)
    if item is None:
        raise Refused(404, "No such photo")
    with tempfile.TemporaryFile() as body:  # on the disk: a video can be larger than the memory
        return await _copy(user_context, account, family, item, body)


async def _copy(user_context: Any, account: NextcloudPersonalDataProvider, family: NextcloudPersonalDataProvider,
                item: dict[str, Any], body: IO[bytes]) -> tuple[bool, int]:
    answer = await http_client.open_bytes(account.file_url(item["path"]), auth=(account.username, account.password), headers={}, verify=False)
    try:
        async for piece in answer.content.iter_chunked(1 << 20):
            await asyncio.to_thread(body.write, piece)
    finally:
        answer.close()
    if answer.status != 200 or not body.tell():
        raise Refused(502, "The picture could not be read right now. Please try again.")
    kind, found = answer.headers.get("Content-Type", ""), await asyncio.to_thread(_sum, body)
    if _is_sent(family, [found]):
        return False, _number(family, found) or await _look_for(family, item)
    kind = kind.split(";", 1)[0]
    number = await _put(family, _folder(item["taken"], "From the family"), item["name"], _again(body), kind if _KIND.fullmatch(kind) else "image/jpeg",
                        item["taken"], found)
    _note(family, found, photos._who(user_context), number)
    _soon(family)
    return True, number or await _look_for(family, item)


async def _look_for(account: NextcloudPersonalDataProvider, item: dict[str, Any]) -> int:
    """The same picture in another account's list, by name and time."""
    items = (await photos._index_for(account, photos.FIRST_WAIT_S)).items or []
    return next((one["id"] for one in items if (one["name"], one["taken"]) == (item["name"], item["taken"])), 0)
