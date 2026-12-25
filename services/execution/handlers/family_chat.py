"""The family chat on our own service instead of Nextcloud Talk.

``handle_talk`` asks everything through one object with a ``request`` method. ``OwnChat`` is that
object for services/chat: it passes the question on, and the chat service answers in Talk's shape
(services/chat/talk_shape.py). Games, polls, Jarvis' answers, notices and the phones work the same
with either.

The household setting ``family_chat_backend`` decides: ``talk`` (default) or ``own``. When the chat
service does not answer, the person is told; nothing is ever written to Talk instead.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import quote

import aiohttp

from services import config
from services.common.logging_utils import describe_exc

log = logging.getLogger("execution.family_chat")

BACKEND_SETTING = "family_chat_backend"
JARVIS = "jarvis"
NOT_THERE = "The family chat is not answering right now. Please try again in a moment."
#: How long the household's names and roles are remembered.
PEOPLE_TTL_S = 60.0
_FILE_PATH = re.compile(r"^family-chat/(\d+)/")
#: A file takes as long as it takes; only silence ends it.
_FILE_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=120)

#: How long a change of the setting may take to be noticed.
BACKEND_TTL_S = 10.0

_backend: tuple[float, str] = (0.0, "")
_people: tuple[float, list[dict[str, str]]] = (0.0, [])


def _headers() -> dict[str, str]:
    return {"X-Internal-Secret": config.INTERNAL_SECRET}


async def _household() -> list[dict[str, str]]:
    """Everybody in the household: who they are, their role, and the name the app knows them by."""
    global _people
    kept_at, people = _people
    if people and time.monotonic() - kept_at < PEOPLE_TTL_S:
        return people
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as client, client.get(
            f"{config.IDENTITY_SVC_URL}/api/internal/household-users", headers=_headers()
        ) as resp:
            rows = (await resp.json(content_type=None)).get("users") if resp.status == 200 else None
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        log.warning("could not read the household's people: %s", describe_exc(e))
        rows = None
    if not rows:
        return people  # those of a minute ago are better than nobody
    people = [
        {
            "username": str(row["username"]), "family_role": str(row.get("family_role") or "other"),
            "display_name": str(row.get("display_name") or ""), "account": str(row.get("chat_account") or ""),
        }
        for row in rows if isinstance(row, dict) and row.get("username")
    ]
    _people = (time.monotonic(), people)
    return people


async def backend() -> str:
    """``own`` or ``talk``. When Identity cannot be asked the last answer stands (first that of the start of
    this service): a message must never land in the chat the family does not look at."""
    global _backend
    asked_at, known = _backend
    if known and time.monotonic() - asked_at < BACKEND_TTL_S:
        return known
    value = None
    if not config._is_testing():
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client, client.get(
                f"{config.IDENTITY_SVC_URL}/api/settings", headers=_headers()
            ) as resp:
                rows = await resp.json(content_type=None) if resp.status == 200 else None
            if rows is not None:
                value = next((str(r.get("value") or "") for r in rows if r.get("key") == BACKEND_SETTING), "")
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("could not read which family chat is in use: %s", describe_exc(e))
    if value is None:
        value = known or config.FAMILY_CHAT_BACKEND
    known = "own" if value.strip().lower() == "own" else "talk"
    _backend = (time.monotonic(), known)
    return known


async def own_chat(user_context: Any) -> OwnChat | None:
    """The person's way into our own chat, or None while the household uses Talk."""
    if await backend() != "own":
        return None
    people = await _household()
    names = {str(getattr(user_context, key, None) or "").strip().casefold() for key in ("user", "nextcloud_user")} - {""}
    # The Jarvis name first: an account may be shared, a username never is.
    asked = str(getattr(user_context, "user", None) or "").strip().casefold()
    person = next((p for p in people if p["username"].casefold() == asked), None) or next(
        (p for p in people if p["account"] and p["account"].casefold() in names), None
    )
    if person is None:
        # A speaker that recognised nobody, or Jarvis himself: he may write to the family's groups, and read nothing.
        person = {"username": JARVIS, "family_role": "other", "display_name": "Jarvis", "account": JARVIS}
    return OwnChat(person, people)


class OwnChat:
    """Answers like ``NextcloudPersonalDataProvider`` for everything the chat needs."""

    def __init__(self, person: dict[str, str], people: list[dict[str, str]], *, speaking_as_jarvis: bool = False) -> None:
        self.person, self.people = person, people
        self.username = person["account"] or person["username"]
        self.is_jarvis = person["username"] == JARVIS
        self.speaking_as_jarvis = speaking_as_jarvis

    def as_jarvis(self) -> OwnChat:
        """Jarvis, writing where this person may write."""
        return OwnChat(self.person, self.people, speaking_as_jarvis=True)

    def _who(self) -> dict[str, str]:
        return {**_headers(), "X-User-Id": self.person["username"], "X-Family-Role": self.person["family_role"]}

    async def request(
        self, method: str, endpoint: str, *, params: dict | None = None, data: dict | None = None, timeout: int = 30,
    ) -> tuple[bool, Any, str]:
        question = {
            "method": method, "path": endpoint, "params": params or {}, "data": data or {}, "people": self.people,
            "username": self.person["username"], "family_role": self.person["family_role"], "as_jarvis": self.speaking_as_jarvis,
        }
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as client, client.post(
                f"{config.CHAT_SVC_URL}/talk", json=question, headers=_headers()
            ) as resp:
                answer = await resp.json(content_type=None) if resp.status == 200 else None
                status = resp.status
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("the chat service did not answer: %s", describe_exc(e))
            return False, None, NOT_THERE
        if not isinstance(answer, dict):
            log.warning("the chat service answered HTTP %s to %s", status, method)
            return False, None, NOT_THERE
        return bool(answer.get("ok")), answer.get("data"), str(answer.get("message") or "")

    async def share_file(self, token: str, name: str, data: bytes, mime_type: str, caption: str) -> tuple[bool, dict[str, Any], str]:
        """Send a file into the room; it is kept in the household's Nextcloud (services/chat/files.py)."""
        try:
            async with aiohttp.ClientSession(timeout=_FILE_TIMEOUT) as client:
                async with client.get(f"{config.CHAT_SVC_URL}/internal/talk/rooms/{quote(token, safe='')}", headers=_headers()) as resp:
                    found = await resp.json(content_type=None)
                    if resp.status != 200:
                        return False, {}, str(found.get("detail") or NOT_THERE)
                async with client.post(
                    f"{config.CHAT_SVC_URL}/rooms/{quote(found['room_id'], safe='')}/files", data=data,
                    headers={**self._who(), "Content-Type": mime_type, "X-File-Name": quote(name), "X-Caption": quote(caption)},
                ) as resp:
                    sent = await resp.json(content_type=None)
                    if resp.status != 200:
                        return False, {}, str(sent.get("detail") or NOT_THERE)
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("a file could not be sent: %s", describe_exc(e))
            return False, {}, NOT_THERE
        await self.request("POST", f"/ocs/v2.php/apps/spreed/api/v1/chat/{quote(token)}/read")
        return True, {"share": {"id": sent.get("id")}, "path": ""}, ""

    async def _file(self, number: int, *, preview: bool) -> tuple[int, str, bytes]:
        try:
            async with aiohttp.ClientSession(timeout=_FILE_TIMEOUT) as client:
                async with client.get(f"{config.CHAT_SVC_URL}/internal/talk/files/{number}", headers=_headers()) as resp:
                    if resp.status != 200:
                        return 404, "text/plain", b"File not found"
                    place = await resp.json(content_type=None)
                # The chat service decides here whether this person is in the room.
                async with client.get(
                    f"{config.CHAT_SVC_URL}/rooms/{quote(place['room_id'], safe='')}/files/{quote(place['file_id'], safe='')}",
                    params={"preview": "true"} if preview else {}, headers=self._who(),
                ) as resp:
                    return resp.status, resp.headers.get("Content-Type", "application/octet-stream"), await resp.read()
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("a file could not be read: %s", describe_exc(e))
            return 502, "text/plain", NOT_THERE.encode()

    async def preview(self, file_id: int, size: int, lane: int = 0) -> tuple[int, str, bytes]:
        return await self._file(file_id, preview=True)

    async def download_file(self, path: str) -> tuple[int, str, bytes]:
        found = _FILE_PATH.match(path)
        return await self._file(int(found.group(1)), preview=False) if found else (404, "text/plain", b"File not found")
