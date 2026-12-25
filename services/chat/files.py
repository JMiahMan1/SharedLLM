"""Pictures, recordings and files of the family chat, kept in the household's Nextcloud.

They go to one folder per room, with the household's own Nextcloud login, like the camera
recordings. The chat database only knows where each one is. The private couple chat does
not come through here: its files are sealed on the phone and stay in its own store.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import logging
import mimetypes
import os
import re
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import IO, Any
from urllib.parse import quote

import aiohttp
from fastapi import HTTPException
from PIL import Image, ImageOps

from services.common.chat_files import TOO_LARGE, max_bytes, max_mb
from services.common.http import get_client_insecure

log = logging.getLogger("chat.files")

#: Shown in the page. Everything else is a download: a file someone sent must never run as a page of ours.
_INLINE = re.compile(r"image/(jpeg|png|gif|webp|avif|heic|heif)|audio/[\w.+-]+|video/[\w.+-]+")
_TYPE = re.compile(r"[a-z0-9][\w.+-]*/[a-z0-9][\w.+-]*")
_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=60)
PREVIEW_PX = 640
#: Above this many pixels a picture is not opened for a preview: unpacked it would not fit in memory.
_PREVIEW_MAX_PIXELS = 40_000_000
_CHUNK = 256 * 1024


@dataclass(frozen=True)
class Store:
    url: str
    user: str
    password: str
    folder: str

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()}

    def address(self, path: str) -> str:
        parts = "/".join(quote(part, safe="") for part in path.split("/") if part)
        return f"{self.url}/remote.php/dav/files/{quote(self.user, safe='')}/{parts}"


def store() -> Store:
    """The household's Nextcloud. Read per request: chat itself works without it."""
    url, user, password = (os.getenv(name, "").strip() for name in ("NEXTCLOUD_URL", "NEXTCLOUD_USER", "NEXTCLOUD_PASS"))
    if not (url and user and password):
        raise HTTPException(status_code=503, detail="Files need the household's Nextcloud, which is not set up yet")
    folder = os.getenv("CHAT_FILES_FOLDER", "").strip().strip("/") or "Jarvis/Family chat"
    return Store(url.rstrip("/"), user, password, folder)


def clean_name(value: str) -> str:
    """The name people see: no folders, no control characters, not endless."""
    name = "".join(ch for ch in value.replace("\\", "/").rsplit("/", 1)[-1] if ch.isprintable()).strip(" .")
    stem, dot, end = name.rpartition(".")
    if dot and len(end) <= 10:
        return f"{stem[:100]}.{end}" if stem else end
    return name[:100] or "file"


def clean_type(value: str, name: str) -> str:
    kind = value.split(";", 1)[0].strip().lower()
    if not _TYPE.fullmatch(kind) or kind in ("application/octet-stream", "application/x-www-form-urlencoded"):
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return kind


def message_kind(content_type: str) -> str:
    return {"image": "image", "audio": "voice"}.get(content_type.split("/", 1)[0], "file")


def stored_name(file_id: str, name: str) -> str:
    """Unique in its folder, and still readable for a person who opens it in Nextcloud."""
    return f"{file_id}-{re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('-') or 'file'}"


def download_headers(name: str, content_type: str) -> dict[str, str]:
    inline = bool(_INLINE.fullmatch(content_type))
    plain = re.sub(r"[^A-Za-z0-9._ -]+", "_", name)
    return {
        "Content-Type": content_type if inline else "application/octet-stream",
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Cache-Control": "private, max-age=86400",
    }


async def receive(chunks: AsyncIterator[bytes]) -> tuple[IO[bytes], int, str]:
    """Put an upload in a temporary file, counting as it comes in: (file, size, sha256)."""
    limit, size, digest = max_bytes(), 0, hashlib.sha256()
    spool = tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024)  # noqa: SIM115 - the caller closes it
    try:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise HTTPException(status_code=413, detail=TOO_LARGE.format(mb=max_mb()))
            digest.update(chunk)
            await asyncio.to_thread(spool.write, chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="The file is empty")
    except BaseException:
        spool.close()
        raise
    spool.seek(0)
    return spool, size, digest.hexdigest()


def preview(data: IO[bytes]) -> bytes | None:
    """A small upright JPEG of a picture, or None when it cannot be made."""
    try:
        with Image.open(data) as picture:
            if picture.width * picture.height > _PREVIEW_MAX_PIXELS:
                return None
            picture.draft("RGB", (PREVIEW_PX * 2, PREVIEW_PX * 2))
            small = ImageOps.exif_transpose(picture)
            small.thumbnail((PREVIEW_PX, PREVIEW_PX))
            if small.mode != "RGB":
                flat = Image.new("RGB", small.size, "white")
                rgba = small.convert("RGBA")
                flat.paste(rgba, mask=rgba.getchannel("A"))
                small = flat
            out = io.BytesIO()
            small.save(out, format="JPEG", quality=82)
            return out.getvalue()
    except Exception as err:
        log.info("no preview for a picture: %s", type(err).__name__)
        return None
    finally:
        data.seek(0)


async def _pieces(data: IO[bytes]) -> AsyncIterator[bytes]:
    while chunk := await asyncio.to_thread(data.read, _CHUNK):
        yield chunk


async def _make_folder(where: Store, path: str) -> None:
    """Every level in turn: WebDAV does not make the folders above. 405 says it is there."""
    done = ""
    for part in path.split("/"):
        done = f"{done}/{part}" if done else part
        async with get_client_insecure().request("MKCOL", where.address(done), headers=where.auth, timeout=_TIMEOUT) as resp:
            if resp.status not in (201, 405):
                raise RuntimeError(f"folder answered {resp.status}")


async def save(where: Store, path: str, data: IO[bytes], size: int, content_type: str) -> None:
    async def put() -> int:
        data.seek(0)
        async with get_client_insecure().put(
            where.address(path), data=_pieces(data), timeout=_TIMEOUT,
            headers={**where.auth, "Content-Type": content_type, "Content-Length": str(size)},
        ) as resp:
            return resp.status

    try:
        status = await put()
        if status in (404, 409):  # the folder is not there yet
            await _make_folder(where, path.rsplit("/", 1)[0])
            status = await put()
        if status not in (200, 201, 204):
            raise RuntimeError(f"upload answered {status}")
    except (RuntimeError, aiohttp.ClientError, TimeoutError) as err:
        log.warning("a chat file could not be stored in Nextcloud: %s", err)
        raise HTTPException(status_code=502, detail="The file could not be stored in Nextcloud. Please try again.") from err


async def remove(where: Store, *paths: str) -> None:
    """Take files away again. They go to Nextcloud's own trash; one already gone is fine."""
    for path in filter(None, paths):
        with contextlib.suppress(aiohttp.ClientError, TimeoutError):
            async with get_client_insecure().delete(where.address(path), headers=where.auth, timeout=_TIMEOUT) as resp:
                if resp.status not in (204, 404):
                    log.warning("a deleted chat file stayed in Nextcloud: answered %s", resp.status)


async def open_file(where: Store, path: str, byte_range: str | None) -> Any:
    """The open answer of Nextcloud. Whoever sends it on closes it, with ``pieces``."""
    try:
        resp = await get_client_insecure().get(
            where.address(path), timeout=_TIMEOUT, headers={**where.auth, **({"Range": byte_range} if byte_range else {})},
        )
    except (aiohttp.ClientError, TimeoutError) as err:
        log.warning("Nextcloud did not answer for a chat file: %s", err)
        raise HTTPException(status_code=502, detail="Nextcloud does not answer right now") from err
    if resp.status in (200, 206, 416):
        return resp
    resp.release()
    log.warning("a chat file could not be read: Nextcloud answered %s", resp.status)
    raise HTTPException(status_code=404 if resp.status == 404 else 502, detail="The file could not be opened")


async def pieces(resp: Any) -> AsyncIterator[bytes]:
    """The body as it comes in. Closed at the end, or as soon as the reader leaves."""
    try:
        async for chunk in resp.content.iter_chunked(_CHUNK):
            yield chunk
    finally:
        resp.close()
