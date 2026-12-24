"""What a family chat message was sent with: hearts, confetti, fireworks or a glow.

Nextcloud Talk has no place for it, so the gateway keeps the word beside the
message's id. Only the family chat uses this file: the private chat seals the
effect inside the encrypted message, and the server never knows it has one.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
import weakref
from contextlib import closing
from pathlib import Path

from fastapi.responses import JSONResponse, Response

log = logging.getLogger("gateway.chat_effects")

#: The words the app knows (services/ui/src/lib/messageEffects.ts).
EFFECTS = frozenset({"hearts", "confetti", "fireworks", "glow"})
CHAT_EFFECTS_DIR = Path(os.getenv("CHAT_EFFECTS_DIR", "/app/data/chat_effects"))

#: A message sent with an effect wakes the others' open chats before its effect
#: is stored. They wait here for the send to finish, or they would show the
#: message without it. Weak, so a quiet conversation's lock goes away.
_sending: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


def sending(token: str) -> asyncio.Lock:
    """Held while a message with an effect is sent into this conversation."""
    lock = _sending.get(token)
    if lock is None:
        lock = _sending[token] = asyncio.Lock()
    return lock


def _open() -> sqlite3.Connection:
    CHAT_EFFECTS_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(CHAT_EFFECTS_DIR / "chat_effects.db", timeout=5)
    db.execute(
        "CREATE TABLE IF NOT EXISTS chat_effects (token TEXT NOT NULL, message_id INTEGER NOT NULL,"
        " effect TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (token, message_id))"
    )
    return db


def _store(token: str, message_id: int, effect: str) -> None:
    with closing(_open()) as db, db:
        db.execute("INSERT OR REPLACE INTO chat_effects VALUES (?, ?, ?, ?)", (token, message_id, effect, time.time()))


def _read(token: str, ids: list[int]) -> dict[int, str]:
    if not (CHAT_EFFECTS_DIR / "chat_effects.db").is_file():
        return {}
    with closing(_open()) as db:
        marks = ",".join("?" * len(ids))
        rows = db.execute(f"SELECT message_id, effect FROM chat_effects WHERE token = ? AND message_id IN ({marks})", [token, *ids])
        return dict(rows.fetchall())


def _body(resp: Response) -> dict:
    try:
        body = json.loads(resp.body)
    except (TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


async def remember(token: str, effect: str, resp: Response) -> None:
    """Keep the effect of the message Talk just accepted. The message is sent either way."""
    detail = _body(resp).get("detail")
    record = detail.get("message_record") if isinstance(detail, dict) else None
    message_id = record.get("id") if isinstance(record, dict) else None
    if effect not in EFFECTS or not isinstance(message_id, int):
        return
    try:
        await asyncio.to_thread(_store, token, message_id, effect)
    except (sqlite3.Error, OSError) as exc:
        log.error("[chat_effects] an effect could not be stored: %s", exc)


async def with_effects(token: str, resp: Response) -> Response:
    """The same answer, each message in it with the effect it was sent with."""
    body = _body(resp)
    detail = body.get("detail")
    messages = detail.get("messages") if isinstance(detail, dict) else None
    if not isinstance(messages, list):
        return resp
    by_id = {m["id"]: m for m in messages if isinstance(m, dict) and isinstance(m.get("id"), int)}
    if not by_id:
        return resp
    try:
        async with sending(token):
            effects = await asyncio.to_thread(_read, token, list(by_id))
    except (sqlite3.Error, OSError) as exc:
        log.error("[chat_effects] the effects could not be read: %s", exc)
        return resp
    if not effects:
        return resp
    for message_id, effect in effects.items():
        by_id[message_id]["effect"] = effect
    return JSONResponse(status_code=resp.status_code, content=body)
