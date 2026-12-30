"""Family photos for the Memories page: the household's shared Nextcloud account and the caller's own.

Nextcloud already knows when each picture was taken and keeps a thumbnail, so nothing is copied:
this keeps a list (file number, name, date, size) per account and folder and hands out thumbnails.
Listing thousands of pictures takes Nextcloud half a minute, so the list is stored, answered at
once, and made again in the background only when a photo folder has changed.

A picture is only ever handed out when it is in the caller's list. The shared account can read far
more than photos; without that check any file number would open any of its files.

Nextcloud needs up to two seconds to make a thumbnail, so those of the family's pictures are kept
on disk and made in advance, slowly. A person's own pictures are never kept here.
"""
from __future__ import annotations

import asyncio
import calendar
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import urllib.parse
import xml.etree.ElementTree as ET  # nosec B405 - parses only our own Nextcloud's answers
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from aiohttp import ClientResponse

from services import config
from services.common import household_tz

from . import http_client, photo_marks, photo_stories
from .http_client import request
from .personal_data import NextcloudPersonalDataProvider, resolve_personal_data_provider

log = logging.getLogger("execution.photos")

#: Where phones and Nextcloud put pictures; `memories_photo_folders` in the settings replaces it.
DEFAULT_FOLDERS = "Photos, InstantUpload, Camera"
SHARED, OWN = "family", "mine"
#: How long an answer is trusted before the folders are asked whether they changed.
CHECK_EVERY_S = 60.0
#: How long a page waits for a list nobody has made yet; after that it asks again.
FIRST_WAIT_S = 6.0
LIST_TIMEOUT_S = 180
MAX_PICTURES = 100_000
KEEP_S = 60 * 24 * 3600
#: The size of the page's tiles, the only one kept on disk.
TILE = 512
THUMBS_DIR = Path(os.getenv("PHOTO_THUMBS_DIR") or "/data/photo-thumbs")
#: Thumbnails asked for side by side, each in a login session of its own; one more makes them in advance.
LANES = 4
WARM_PAUSE_S = 0.3
WARM_GIVES_UP_AFTER = 10

_NS = {"d": "DAV:", "oc": "http://owncloud.org/ns", "nc": "http://nextcloud.org/ns"}
#: What phones record and browsers can play.
VIDEOS = ("video/mp4", "video/quicktime", "video/webm", "video/3gpp")
#: The couple's own pictures are never family photos, also when somebody keeps a copy in a folder of that name.
_BELOVED = re.compile(r"(?i)\bbeloved\b")
_NAME_DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)[-_.]?([01]\d)[-_.]?([0-3]\d)(?:[-_. T]?([0-2]\d)[-_.:]?([0-5]\d))?")


class PhotosUnavailable(Exception):
    """Nextcloud could not be read; the text is for the person looking at the page."""


@dataclass
class _Index:
    items: list[dict[str, Any]] | None = None
    by_id: dict[int, dict[str, Any]] = field(default_factory=dict)
    stamp: str = ""
    checked: float = 0.0
    task: asyncio.Task[None] | None = None
    error: str = ""
    warming: asyncio.Task[None] | None = None
    warmed: str = ""

    def put(self, items: list[dict[str, Any]], stamp: str) -> None:
        self.items, self.stamp, self.error = items, stamp, ""
        self.by_id = {item["id"]: item for item in items}


_indexes: dict[str, _Index] = {}


def photo_folders() -> list[str]:
    """The folders that hold photos, as the household set them."""
    raw = str(getattr(config, "MEMORIES_PHOTO_FOLDERS", "") or DEFAULT_FOLDERS)
    parts = [re.sub(r"/+", "/", part.strip().strip("/")) for part in raw.split(",")]
    return list(dict.fromkeys(p for p in parts if p and ".." not in p.split("/")))


def sources(user_context: Any) -> dict[str, NextcloudPersonalDataProvider]:
    """The accounts this person sees: the household's, and their own when it is another one."""
    found: dict[str, NextcloudPersonalDataProvider] = {}
    url, user, password = config.NEXTCLOUD_URL, config.NEXTCLOUD_USER, config.NEXTCLOUD_PASS
    if url and user and password:
        found[SHARED] = NextcloudPersonalDataProvider(base_url=url, username=user, password=password)
    own = resolve_personal_data_provider(user_context)
    if isinstance(own, NextcloudPersonalDataProvider) and own.username != user:
        found[OWN] = own
    return found


# Reading Nextcloud ----------------------------------------------------------


def _search_body(username: str, folder: str) -> str:
    scope = escape("/files/" + "/".join(urllib.parse.quote(p) for p in [username, *folder.split("/")]))
    return (
        '<?xml version="1.0"?><d:searchrequest xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"'
        ' xmlns:nc="http://nextcloud.org/ns"><d:basicsearch><d:select><d:prop><oc:fileid/><d:getetag/><d:getlastmodified/><d:getcontentlength/><d:getcontenttype/>'
        "<nc:metadata-photos-original_date_time/><nc:metadata-photos-size/></d:prop></d:select>"
        f"<d:from><d:scope><d:href>{scope}</d:href><d:depth>infinity</d:depth></d:scope></d:from>"
        "<d:where><d:or>" + "".join(f"<d:like><d:prop><d:getcontenttype/></d:prop><d:literal>{kind}</d:literal></d:like>"
                                    for kind in ("image/%", *VIDEOS)) + "</d:or></d:where>"
        f"<d:orderby/><d:limit><d:nresults>{MAX_PICTURES}</d:nresults></d:limit></d:basicsearch></d:searchrequest>"
    )


def _date_in_name(name: str) -> int | None:
    match = _NAME_DATE.search(name)
    if not match:
        return None
    year, month, day, hour, minute = (int(g) if g else 0 for g in match.groups())
    try:
        date(year, month, day)
    except ValueError:
        return None
    return calendar.timegm((year, month, day, min(hour, 23), minute, 0))


def parse_pictures(text: str) -> list[dict[str, Any]]:
    """The pictures in one answer. Times are the camera's clock written as UTC, as Nextcloud keeps them."""
    items = []
    for node in ET.fromstring(text).iterfind("d:response", _NS):
        file_id = node.findtext(".//oc:fileid", "", _NS)
        if not file_id.isdigit():
            continue
        path = urllib.parse.unquote(node.findtext("d:href", "", _NS)).split("/files/", 1)[-1].partition("/")[2]
        if _BELOVED.search(path.rpartition("/")[0]):
            continue
        name = path.rsplit("/", 1)[-1]
        taken = node.findtext(".//nc:metadata-photos-original_date_time", "", _NS)
        when = int(taken) if taken.lstrip("-").isdigit() else None
        try:
            changed = int(parsedate_to_datetime(node.findtext(".//d:getlastmodified", "", _NS)).timestamp())
        except (TypeError, ValueError):
            changed = 0
        if when is None or abs(when - changed) <= 86400:
            # Without a date from the camera (videos never have one) Nextcloud gives the day the file was
            # written, for a whole copied collection the same one. Its name knows better.
            named = _date_in_name(name)
            when = named if named is not None else changed if when is None else when
        # Another one after every change of the file, so a kept thumbnail is never an old one.
        version = hashlib.sha256(node.findtext(".//d:getetag", "", _NS).encode()).hexdigest()[:10]
        item: dict[str, Any] = {"id": int(file_id), "name": name, "path": path, "taken": when, "version": version}
        if node.findtext(".//d:getcontenttype", "", _NS).split(";", 1)[0] in VIDEOS:
            item["video"] = True
        size = node.findtext(".//d:getcontentlength", "", _NS)
        if size.isdigit():
            item["size"] = int(size)
        width, height = (node.findtext(f".//nc:metadata-photos-size/{side}", "", _NS) for side in ("width", "height"))
        if width.isdigit() and height.isdigit():
            item |= {"width": int(width), "height": int(height)}
        items.append(item)
    return items


async def _folder_stamp(account: NextcloudPersonalDataProvider, folder: str) -> str | None:
    """Changes whenever anything below the folder does; None when there is no such folder."""
    answer = await request(
        "PROPFIND", account.file_url(folder), auth=(account.username, account.password),
        headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
        data='<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>',
        timeout=30, verify=False,
    )
    if answer["status_code"] == 404:
        return None
    if answer["status_code"] in (401, 403):
        raise PhotosUnavailable("Nextcloud did not accept the login of this account.")
    if answer["status_code"] != 207:  # what a WebDAV list answers; `ok` does not count it as good
        raise PhotosUnavailable(f"Nextcloud answered {answer['status_code']}.")
    match = re.search(r"getetag>([^<]+)<", answer["text"])
    return match.group(1) if match else ""


async def _read(account: NextcloudPersonalDataProvider, folders: list[str]) -> list[dict[str, Any]]:
    found: dict[int, dict[str, Any]] = {}
    for folder in folders:
        answer = await request(
            "SEARCH", f"{account.base_url.rstrip('/')}/remote.php/dav/", auth=(account.username, account.password),
            headers={"Content-Type": "text/xml; charset=utf-8"}, data=_search_body(account.username, folder),
            timeout=LIST_TIMEOUT_S, verify=False,
        )
        if answer["status_code"] != 207:  # what a WebDAV list answers; `ok` does not count it as good
            raise PhotosUnavailable(f"Nextcloud answered {answer['status_code']}.")
        for item in await asyncio.to_thread(parse_pictures, answer["text"]):
            found[item["id"]] = item
    return sorted(found.values(), key=lambda item: (item["taken"], item["id"]), reverse=True)


# The stored list -------------------------------------------------------------


def _key(account: NextcloudPersonalDataProvider, folders: list[str]) -> str:
    text = json.dumps([account.base_url.rstrip("/"), account.username, folders])
    return "photos:list:6:" + hashlib.sha256(text.encode()).hexdigest()[:32]


async def _redis() -> Any:
    from .handlers.timer import get_redis

    return await get_redis()


async def _load(key: str, index: _Index) -> None:
    try:
        store = await _redis()
        try:
            raw = await store.get(key)
        finally:
            await store.aclose()
        if raw:
            kept = json.loads(raw)
            index.put(kept["items"], kept["stamp"])
    except Exception as exc:
        log.warning("the kept photo list could not be read: %s", exc)


async def _save(key: str, index: _Index) -> None:
    try:
        store = await _redis()
        try:
            await store.set(key, json.dumps({"items": index.items, "stamp": index.stamp}), ex=KEEP_S)
        finally:
            await store.aclose()
    except Exception as exc:
        log.warning("the photo list could not be kept: %s", exc)


async def _refresh(account: NextcloudPersonalDataProvider, folders: list[str], key: str, index: _Index) -> None:
    """Ask whether the folders changed, and list them again only then."""
    try:
        if index.items is None:
            await _load(key, index)
        stamps = await asyncio.gather(*(_folder_stamp(account, folder) for folder in folders))
        stamp = json.dumps(stamps)
        if index.items is None or stamp != index.stamp:
            began = time.monotonic()
            there = [folder for folder, known in zip(folders, stamps, strict=True) if known is not None]
            index.put(await _read(account, there), stamp)
            log.info("photo list made: %d pictures in %.1f s", len(index.items or []), time.monotonic() - began)
            await _save(key, index)
        index.error = ""
    except PhotosUnavailable as exc:
        index.error = str(exc)
        log.warning("photos could not be listed: %s", exc)
    except Exception as exc:
        index.error = "Nextcloud could not be reached."
        log.warning("photos could not be listed: %s: %s", type(exc).__name__, exc)
    finally:
        index.checked = time.monotonic()


async def _index_for(account: NextcloudPersonalDataProvider, wait: float) -> _Index:
    folders = photo_folders()
    key = _key(account, folders)
    index = _indexes.setdefault(key, _Index())
    running = index.task is not None and not index.task.done()
    if not running and (not index.checked or time.monotonic() - index.checked > CHECK_EVERY_S):
        index.task = asyncio.create_task(_refresh(account, folders, key, index))
        running = True
    if running and index.items is None and index.task is not None:
        await asyncio.wait({index.task}, timeout=wait)
    return index


# Thumbnails -------------------------------------------------------------------

_lanes: dict[str, asyncio.Queue[int]] = {}


def _thumb_file(account: NextcloudPersonalDataProvider, item: dict[str, Any]) -> Path:
    who = hashlib.sha256(f"{account.base_url.rstrip('/')} {account.username}".encode()).hexdigest()[:16]
    return THUMBS_DIR / who / f"{item['id'] % 100:02d}" / f"{item['id']}-{item['version']}"


def _kind(body: bytes) -> str:
    for start, kind in ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif")):
        if body.startswith(start):
            return kind
    return "image/webp" if body[8:12] == b"WEBP" else ""


def _keep(file: Path, body: bytes) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(f".{os.getpid()}.part")
    part.write_bytes(body)
    part.replace(file)


async def _kept(account: NextcloudPersonalDataProvider, item: dict[str, Any]) -> tuple[int, str, bytes] | None:
    try:
        body = await asyncio.to_thread(_thumb_file(account, item).read_bytes)
    except OSError:
        return None
    return (200, _kind(body), body) if _kind(body) else None


async def _tile(account: NextcloudPersonalDataProvider, item: dict[str, Any], lane: int) -> tuple[int, str, bytes]:
    """Have Nextcloud make a family picture's thumbnail, and keep it."""
    file = _thumb_file(account, item)
    status, kind, body = await account.preview(item["id"], TILE, lane)
    if status == 200 and _kind(body):
        try:
            await asyncio.to_thread(_keep, file, body)
        except OSError as exc:
            log.warning("a thumbnail could not be kept: %s", exc)
    return status, kind, body


def _tidy(account: NextcloudPersonalDataProvider, items: list[dict[str, Any]]) -> set[int]:
    """Throw away thumbnails of pictures that are gone or changed; the numbers still without one."""
    wanted = {_thumb_file(account, item): item["id"] for item in items}
    if wanted:
        for file in next(iter(wanted)).parent.parent.glob("*/*"):
            if file in wanted:
                del wanted[file]
            elif not file.name.endswith(".part"):
                file.unlink(missing_ok=True)
    return set(wanted.values())


async def _warm(account: NextcloudPersonalDataProvider, items: list[dict[str, Any]]) -> None:
    """Make the missing thumbnails, newest first, one at a time and with a pause: nobody waits for them."""
    try:
        missing = await asyncio.to_thread(_tidy, account, items)
        made = failed = in_a_row = 0
        for item in items:
            if item["id"] not in missing:
                continue
            try:
                good = (await _tile(account, item, LANES + 1))[0] == 200
            except Exception:
                good = False
            made, failed = made + good, failed + (not good)
            # A Nextcloud without a video tool has no stills of videos: that is no reason to stop.
            in_a_row = 0 if good else in_a_row + (not item.get("video"))
            if in_a_row >= WARM_GIVES_UP_AFTER:
                log.warning("thumbnails: stopped after %d failures in a row", in_a_row)
                break
            await asyncio.sleep(WARM_PAUSE_S)
        if missing:
            log.info("thumbnails: %d made in advance, %d could not be made", made, failed)
    except Exception as exc:
        log.warning("thumbnails could not be made in advance: %s: %s", type(exc).__name__, exc)


def _start_warming(account: NextcloudPersonalDataProvider, index: _Index) -> None:
    if index.items and (index.warming is None or (index.warming.done() and index.warmed != index.stamp)):
        index.warmed = index.stamp
        index.warming = asyncio.create_task(_warm(account, index.items))


# Answers ---------------------------------------------------------------------


def _month(item: dict[str, Any]) -> str:
    return datetime.fromtimestamp(item["taken"], UTC).strftime("%Y-%m")


def _public(item: dict[str, Any], source: str) -> dict[str, Any]:
    """What the page gets; the path in Nextcloud stays here."""
    return {k: v for k, v in item.items() if k != "path"} | {"source": source}


def _who(user_context: Any) -> str:
    return str(user_context.user).strip().lower()


def is_parent(user_context: Any) -> bool:
    return bool(getattr(user_context, "is_admin", False)) or getattr(user_context, "family_role", None) in ("father", "mother")


def _today() -> date:
    return datetime.now(household_tz.zoneinfo()).date()


async def _marked(ask: Callable[[str], Any], user_context: Any, otherwise: Any) -> Any:
    """Hearts, words and what is hidden. Without them the pictures are still there."""
    try:
        return await asyncio.to_thread(ask, _who(user_context))
    except (OSError, sqlite3.Error) as exc:
        log.error("the marks on the photos could not be read: %s", exc)
        return otherwise


async def _together(user_context: Any, source: str = "") -> tuple[dict[str, dict[str, Any]], list[tuple[dict[str, Any], str]]]:
    """How each account is doing, and the pictures of all of them, newest first."""
    accounts = sources(user_context)
    indexes = dict(zip(accounts, await asyncio.gather(*(_index_for(a, FIRST_WAIT_S) for a in accounts.values())), strict=True))
    if SHARED in indexes:
        _start_warming(accounts[SHARED], indexes[SHARED])
    state: dict[str, dict[str, Any]] = {}
    merged: list[tuple[dict[str, Any], str]] = []
    seen: set[int] = set()
    #: Somebody's own picture they gave the family a copy of is shown once, as the family's.
    shown: set[tuple[str, int]] = set()
    for name, index in indexes.items():
        items = index.items or []
        state[name] = {
            "state": "ready" if index.items is not None else ("unavailable" if index.error else "loading"),
            "count": len(items), "message": index.error,
        }
        if source and source != name:
            continue
        # A picture the household shares with a person is in both accounts under one number.
        fresh = [item for item in items if item["id"] not in seen and (item["name"], item["taken"]) not in shown]
        shown.update((item["name"], item["taken"]) for item in fresh)
        seen.update(item["id"] for item in fresh)
        merged.extend((item, name) for item in fresh)
    merged.sort(key=lambda pair: (pair[0]["taken"], pair[0]["id"]), reverse=True)
    return state, merged


async def list_photos(user_context: Any, *, source: str = "", month: str = "", offset: int = 0,
                      limit: int = 120, today: date | None = None, face: str = "") -> dict[str, Any]:
    """One page of pictures, newest first, with the months there are and this day in earlier years."""
    state, merged = await _together(user_context, source)
    if wanted := face.strip():
        try:
            named = await asyncio.to_thread(photo_marks.photos_with_face, _who(user_context), wanted, source)
        except (OSError, sqlite3.Error):
            named = set()
        merged = [pair for pair in merged if (pair[1], pair[0]["id"]) in named]
    marks = await _marked(photo_marks.summary, user_context, {})
    months = [{"month": key, "count": count} for key, count in Counter(_month(item) for item, _ in merged).items()]
    if month:
        offset = next((i for i, (item, _) in enumerate(merged) if _month(item) <= month), len(merged))
    page = merged[offset:offset + limit]
    now = today or _today()
    this_day = [pair for pair in merged if _same_day(pair[0]["taken"], now)] if not offset and not month else []
    return {
        "sources": state,
        "total": len(merged),
        "months": months,
        "offset": offset,
        "next_offset": offset + len(page) if offset + len(page) < len(merged) else None,
        "photos": [_public(item, name) | marks.get((name, item["id"]), {}) for item, name in page],
        "on_this_day": [_public(item, name) | marks.get((name, item["id"]), {}) for item, name in this_day[:60]],
    }


async def list_stories(user_context: Any, *, today: date | None = None) -> dict[str, Any]:
    """Today's stories from the family's pictures and the person's own, without what was hidden."""
    state, merged = await _together(user_context)
    marks = await _marked(photo_marks.summary, user_context, {})
    away, days = await _marked(photo_marks.hidden, user_context, (set(), set()))
    shown = [
        (item, name) for item, name in merged
        if f"{name}:{item['id']}" not in away and photo_stories._day(item).isoformat() not in days
    ]
    told = photo_stories.stories(shown, today or _today(), lambda pair: marks.get((pair[1], pair[0]["id"]), {}).get("hearts", 0))
    for story in told:
        story["pictures"] = [_public(item, name) | marks.get((name, item["id"]), {}) for item, name in story["pictures"]]
    return {"sources": state, "stories": told, "hidden": await _marked(photo_marks.hidden_list, user_context, [])}


async def find(user_context: Any, source: str, file_id: int) -> dict[str, Any] | None:
    """A picture in the caller's own list, or None: nobody marks what they cannot see."""
    account = sources(user_context).get(source)
    return (await _index_for(account, FIRST_WAIT_S)).by_id.get(file_id) if account else None


async def mark(user_context: Any, *, source: str, file_id: int, action: str, on: bool = True,
               text: str = "", number: int = 0, everyone: bool = False) -> dict[str, Any] | None:
    """A heart, words, or hiding a picture or its day. None when there is no such picture (or no such words)."""
    item, person = await find(user_context, source, file_id), _who(user_context)
    if item is None:
        return None
    parent = is_parent(user_context)
    everyone = everyone and parent
    if action == "heart":
        await asyncio.to_thread(photo_marks.heart, source, file_id, person, on)
    elif action == "write":
        await asyncio.to_thread(photo_marks.write, source, file_id, person, text)
    elif action == "erase":
        if not await asyncio.to_thread(photo_marks.erase, source, file_id, person, number, parent=parent):
            return None
    elif action in ("hide_photo", "hide_day"):
        kind = action.removeprefix("hide_")
        what = f"{source}:{file_id}" if kind == "photo" else photo_stories._day(item).isoformat()
        await asyncio.to_thread(photo_marks.hide, kind, what, person, on, everyone=everyone)
    elif action == "face_add":
        if not await asyncio.to_thread(photo_marks.add_face, source, file_id, person, text):
            raise ValueError("Too many people in this picture, or no name was given")
    elif action == "face_rename":
        if not await asyncio.to_thread(photo_marks.rename_face, source, file_id, person, number, text):
            raise ValueError("No such face")
    elif action == "face_remove":
        if not await asyncio.to_thread(photo_marks.remove_face, source, file_id, person, number):
            raise ValueError("No such face")
    return await asyncio.to_thread(photo_marks.details, source, file_id, person)


def _same_day(taken: int, today: date) -> bool:
    when = datetime.fromtimestamp(taken, UTC).date()
    return (when.month, when.day) == (today.month, today.day) and when.year < today.year


async def photo_bytes(user_context: Any, *, source: str, file_id: int, size: int, original: bool) -> tuple[int, str, bytes]:
    """A thumbnail, or the picture itself, of a picture in the caller's own list."""
    account = sources(user_context).get(source)
    if account is None:
        return 404, "text/plain", b"No such photo"
    index = await _index_for(account, FIRST_WAIT_S)
    item = index.by_id.get(file_id)
    if item is None:
        return 404, "text/plain", b"No such photo"
    if original:
        if item.get("video"):  # never whole in memory: see open_video
            return 404, "text/plain", b"No such photo"
        return await account.download_file(item["path"])
    if source == SHARED and size == TILE and (kept := await _kept(account, item)):
        return kept
    key = f"{account.base_url} {account.username}"
    if key not in _lanes:
        _lanes[key] = asyncio.Queue()
        for number in range(1, LANES + 1):
            _lanes[key].put_nowait(number)
    lane = await _lanes[key].get()
    try:
        if source == SHARED and size == TILE:
            return await _tile(account, item, lane)
        return await account.preview(file_id, size, lane)
    finally:
        _lanes[key].put_nowait(lane)


async def open_video(user_context: Any, *, source: str, file_id: int, headers: dict[str, str]) -> ClientResponse | None:
    """One of the videos in the caller's own list, to be read in pieces; None when there is no such video."""
    account = sources(user_context).get(source)
    item = await find(user_context, source, file_id)
    if account is None or item is None or not item.get("video"):
        return None
    return await http_client.open_bytes(account.file_url(item["path"]), auth=(account.username, account.password), headers=headers, verify=False)
