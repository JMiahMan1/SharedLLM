"""Copies the family's old Nextcloud Talk chats into our own chat service.

Talk is only read: nothing there is changed, marked as read or cleared. Each room is read
with the login of one of its members and written whole (services/chat/importer.py), so a run
that breaks off is simply started again. Private chats are never copied: their messages are
encrypted on the phones and live in their own store.

A dry run reads the same way and only counts. The progress holds numbers and reasons, never
names or text.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import aiohttp
from fastapi import HTTPException

from services.common.sealed import is_sealed
from services.gateway import private_chat
from services.gateway.chat_routes import _household_role_map
from services.gateway.config import CHAT_SVC, IDENTITY_SVC, INTERNAL_SECRET
from services.gateway.private_chat_messages import _talk_as, _talk_ok, read_talk_room

log = logging.getLogger("gateway.talk_import")

#: Talk room types that are conversations: one-to-one (5: the other person left), group, public.
DIRECT_TYPES = (1, 5)
GROUP_TYPES = (2, 3)
#: Waits before asking Talk again when it does not answer or asks us to slow down.
RETRY_WAITS_S = (5.0, 20.0, 60.0)
PAUSE_S = 0.2

_PLACEHOLDER = re.compile(r"\{([a-z0-9_-]+)\}", re.I)
_state: dict[str, Any] = {"running": False}
_task: asyncio.Task | None = None


def status() -> dict[str, Any]:
    return {**_state, "skipped": dict(_state.get("skipped") or {})}


def start(*, dry_run: bool) -> dict[str, Any]:
    """Start a run in the background; only one at a time."""
    global _task
    if _state.get("running"):
        raise HTTPException(status_code=409, detail="The old chats are already being read.")
    _state.clear()
    _state.update({"running": True, "dry_run": dry_run, "started_at": int(time.time()), "rooms_found": 0, "rooms_done": 0,
                   "rooms": 0, "messages": 0, "files": 0, "skipped": Counter(), "error": ""})
    _task = asyncio.create_task(_run(dry_run))
    return status()


async def _run(dry_run: bool) -> None:
    try:
        await copy_all(dry_run)
    except Exception as e:
        log.exception("copying the old chats stopped")
        _state["error"] = f"{type(e).__name__}: see the gateway log"
    finally:
        _state.update({"running": False, "finished_at": int(time.time())})
        log.info("old chats: %s", {k: v for k, v in status().items() if k != "error"})


async def _again(what: Any) -> Any:
    """Call ``what`` until it works, with growing waits; the last failure is raised."""
    for wait in (*RETRY_WAITS_S, None):
        try:
            return await what()
        except (RuntimeError, HTTPException, aiohttp.ClientError, TimeoutError):
            if wait is None:
                raise
            await asyncio.sleep(wait)


async def _ask(user: str, payload: dict[str, Any]) -> dict[str, Any]:
    async def once() -> dict[str, Any]:
        code, result = await _talk_as(user, payload)
        if not _talk_ok(code, result):
            raise RuntimeError(f"Talk did not answer {payload['action']} (HTTP {code})")
        return result.get("detail") or {}

    return await _again(once)


async def _logins(usernames: list[str]) -> dict[str, str]:
    """Nextcloud account -> the person it belongs to. A login shared by several belongs to nobody."""
    from services.gateway.main import shared_http_client

    owners: dict[str, list[str]] = {}
    async with shared_http_client() as client:
        for username in usernames:
            async with client.post(f"{IDENTITY_SVC}/api/resolve", json={"rag_user": username},
                                   headers={"X-Internal-Secret": INTERNAL_SECRET},
                                   timeout=aiohttp.ClientTimeout(total=20)) as resp:
                creds = await resp.json(content_type=None) if resp.status == 200 else {}
            account = str((creds or {}).get("nextcloud_user") or "").casefold()
            if account and creds.get("nextcloud_pass"):
                owners.setdefault(account, []).append(username)
    found: dict[str, str] = {}
    for account, people in owners.items():
        if len(people) == 1:
            found[account] = people[0]
        elif account in people:
            found[account] = account
    return found


async def copy_all(dry_run: bool) -> None:
    roles = await _household_role_map()
    logins = await _logins(sorted(roles))
    skipped: Counter = _state["skipped"]
    private = private_chat.private_tokens()
    # Every room once, with the members who can open it and how far each has read.
    rooms: dict[str, dict[str, Any]] = {}
    for person in sorted(logins.values()):
        try:
            conversations = (await _ask(person, {"action": "list"})).get("conversations") or []
        except RuntimeError:
            skipped["a person's rooms could not be listed"] += 1
            continue
        for conv in conversations:
            token = str(conv.get("token") or "")
            if not token:
                continue
            room = rooms.setdefault(token, {"type": conv.get("type"), "readers": {}})
            room["readers"][person] = conv.get("last_read")
            # A one-to-one chat is named after the other person, so only a group's name counts.
            room["name"] = str(conv.get("display_name") or "")
    _state["rooms_found"] = len(rooms)
    for token, room in sorted(rooms.items()):
        reason = "private chat" if token in private else ""
        if not reason and room["type"] not in (*DIRECT_TYPES, *GROUP_TYPES):
            reason = "not a conversation (notes to self, Talk's own news)"
        if not reason:
            try:
                reason = await _copy_room(token, room, roles, logins, dry_run)
            except (RuntimeError, HTTPException, aiohttp.ClientError, TimeoutError) as e:
                log.warning("an old chat could not be copied: %s", type(e).__name__)
                reason = "could not be read or stored; start again to retry"
        if reason:
            skipped[reason] += 1
        _state["rooms_done"] += 1


async def _copy_room(token: str, room: dict[str, Any], roles: dict[str, str], logins: dict[str, str], dry_run: bool) -> str:
    reader = sorted(room["readers"])[0]
    raw = await _again(lambda: read_talk_room(token, reader))
    if any(is_sealed(item.get("message")) for item in raw):
        return "private chat"
    messages = []
    for item in sorted(raw, key=lambda r: r["id"]):
        message = to_message(item, logins)
        if message is None:
            continue
        if item.get("reactions") and not dry_run:
            message["reactions"] = await _reactions(token, item["id"], reader, logins)
        messages.append(message)
    if not messages:
        return "empty"
    _state["files"] += sum(1 for m in messages if "talk_file" in m["meta"])
    if dry_run:
        _state["rooms"] += 1
        _state["messages"] += len(messages)
        return ""
    done = await _again(lambda: _store({
        "token": token,
        "kind": "dm" if room["type"] in DIRECT_TYPES else "group",
        "name": "" if room["type"] in DIRECT_TYPES else room["name"],
        "members": [{"username": p, "family_role": roles.get(p, "other"), "last_read": last}
                    for p, last in sorted(room["readers"].items())],
        "messages": messages,
    }))
    _state["rooms"] += int(done.get("rooms") or 0)
    _state["messages"] += int(done.get("messages") or 0)
    return ""


async def _reactions(token: str, message_id: int, reader: str, logins: dict[str, str]) -> dict[str, list[str]]:
    await asyncio.sleep(PAUSE_S)
    detail = await _ask(reader, {"action": "reactions", "token": token, "message_id": message_id})
    return {emoji: [_who(p.get("actor_type"), p.get("actor_id"), logins) for p in people]
            for emoji, people in (detail.get("reactors") or {}).items()}


async def _store(room: dict[str, Any]) -> dict[str, Any]:
    from services.gateway.main import shared_http_client

    async with shared_http_client() as client, client.post(
        f"{CHAT_SVC}/import/room", json=room, headers={"X-Internal-Secret": INTERNAL_SECRET},
        timeout=aiohttp.ClientTimeout(total=300),
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"the chat service refused a room (HTTP {resp.status})")
        return await resp.json(content_type=None)


def _who(actor_type: Any, actor_id: Any, logins: dict[str, str]) -> str:
    """The family member, or Talk's own id for somebody who is none (a bot, a former guest)."""
    account = str(actor_id or "").casefold()
    if actor_type in (None, "users") and account in logins:
        return logins[account]
    return f"talk:{account or 'unknown'}"


def _time(value: Any) -> str:
    return datetime.fromtimestamp(int(value or 0), UTC).isoformat()


def to_message(item: dict[str, Any], logins: dict[str, str]) -> dict[str, Any] | None:
    """One Talk record as our chat keeps it; None for Talk's internal notes (a reaction, a read mark)."""
    system = item.get("messageType") == "system" or bool(item.get("systemMessage"))
    if system and item.get("systemMessage") in {"reaction", "reaction_deleted", "reaction_revoked", "message_deleted",
                                                "message_edited"}:
        return None
    parameters = item.get("messageParameters")
    parameters = parameters if isinstance(parameters, dict) else {}
    file = parameters.get("file") if isinstance(parameters.get("file"), dict) else None
    text = str(item.get("message") or "")

    def name_of(match: re.Match[str]) -> str:
        value = parameters.get(match.group(1))
        if not isinstance(value, dict):
            return match.group(0)
        if match.group(1) == "file":
            return ""
        name = str(value.get("name") or value.get("id") or "")
        return f"@{name}" if match.group(1).startswith("mention") else name

    body = _PLACEHOLDER.sub(name_of, text).strip()
    meta: dict[str, Any] = {}
    sender = _who(item.get("actorType"), item.get("actorId"), logins)
    if sender.startswith("talk:"):
        meta["sender_name"] = str(item.get("actorDisplayName") or "")
    kind = "system" if system else "card" if "```jarvis-envelope" in text else "text"
    if file and not system:
        mime = str(file.get("mimetype") or "")
        voice = item.get("messageType") == "voice-message"
        kind = "voice" if voice else "image" if mime.startswith("image/") else "file"
        # The file itself is copied later; this says which one it is.
        meta["talk_file"] = {k: file.get(k) for k in ("id", "name", "mimetype", "size", "path") if file.get(k) is not None}
    parent = item.get("parent")
    edited = item.get("lastEditTimestamp")
    return {
        "talk_id": item["id"],
        "sender": sender,
        "kind": kind,
        "body": body,
        "created_at": _time(item.get("timestamp")),
        "reply_to": parent.get("id") if isinstance(parent, dict) and isinstance(parent.get("id"), int) else None,
        "edited_at": _time(edited) if edited else None,
        "deleted": item.get("messageType") == "comment_deleted",
        "meta": meta,
    }
