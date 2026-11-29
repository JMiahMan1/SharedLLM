# services/execution/media_playback_registry.py
"""
Persistent storage for user media states, queues, and active playback targets.
Uses aiosqlite for async database access to /data/device_registry.db.
"""
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite
import pytz

log = logging.getLogger("execution.media_playback_registry")

DB_PATH_ENV = "DEVICE_REGISTRY_PATH"
DB_PATH_DEFAULT = "/data/device_registry.db"
_db: aiosqlite.Connection | None = None
def _household_tz():
    """The household zone (services/common/household_tz.py); raises with how to set it."""
    from services.common import household_tz

    return pytz.timezone(household_tz.zone_name())

async def _get_conn() -> aiosqlite.Connection:
    global _db
    if _db is None:
        db_path = os.environ.get(DB_PATH_ENV, DB_PATH_DEFAULT)
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        _db = await aiosqlite.connect(str(path))
        await _db.execute("PRAGMA journal_mode=WAL")
        await _db.execute("PRAGMA synchronous=NORMAL")

        # Initialize tables
        await _db.execute("""
            CREATE TABLE IF NOT EXISTS media_playback_states (
                username TEXT PRIMARY KEY,
                entity_id TEXT,
                state TEXT,
                media_type TEXT,
                query TEXT,
                media_content_id TEXT,
                position REAL DEFAULT 0.0,
                duration REAL DEFAULT 0.0,
                volume_level REAL,
                is_volume_muted INTEGER DEFAULT 0,
                media_title TEXT,
                media_artist TEXT,
                media_album TEXT,
                queue TEXT,
                updated_at TEXT
            )
        """)
        await _db.commit()
    return _db

def get_az_timestamp_str() -> str:
    """Get ISO format timestamp in the configured (TZ) time zone."""
    return datetime.now(_household_tz()).isoformat()


async def forget_user(username: str) -> int:
    """Delete a person's saved playback row. Returns rows removed."""
    db = await _get_conn()
    cursor = await db.execute("DELETE FROM media_playback_states WHERE username = ?", (username,))
    await db.commit()
    return int(cursor.rowcount or 0)


async def all_usernames() -> list[str]:
    db = await _get_conn()
    async with db.execute("SELECT username FROM media_playback_states") as cursor:
        return [row[0] for row in await cursor.fetchall()]

async def get_playback_state(username: str) -> dict[str, Any] | None:
    """Retrieve the persisted media playback state for a user."""
    db = await _get_conn()
    try:
        async with db.execute(
            "SELECT * FROM media_playback_states WHERE username = ?", (username,)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None

            # Map columns to dictionary
            cols = [
                "username", "entity_id", "state", "media_type", "query",
                "media_content_id", "position", "duration", "volume_level",
                "is_volume_muted", "media_title", "media_artist", "media_album",
                "queue", "updated_at"
            ]
            data = dict(zip(cols, row, strict=False))
            if data.get("queue"):
                try:
                    data["queue"] = json.loads(data["queue"])
                except Exception:
                    data["queue"] = []
            else:
                data["queue"] = []

            data["is_volume_muted"] = bool(data["is_volume_muted"])
            return data
    except Exception as e:
        log.error(f"[media_playback_registry] Failed to get playback state: {e}", exc_info=True)
        return None

async def save_playback_state(username: str, data: dict[str, Any]) -> bool:
    """Save/update the media playback state for a user.

    Atomic upsert (INSERT ... ON CONFLICT DO UPDATE). The old read-then-write
    sequence (SELECT, then INSERT or UPDATE) lost a race: a concurrent writer
    inserting the same username between our existence check and our INSERT
    raised UNIQUE constraint failed (BUG-24).
    """
    db = await _get_conn()
    try:
        now_str = get_az_timestamp_str()
        queue_json = json.dumps(data.get("queue", [])) if "queue" in data else None
        is_muted_val = 1 if data.get("is_volume_muted") else 0

        # INSERT values use the same defaults as before for missing fields.
        values = (
            username,
            data.get("entity_id", "local"),
            data.get("state", "idle"),
            data.get("media_type"),
            data.get("query"),
            data.get("media_content_id"),
            data.get("position", 0.0),
            data.get("duration", 0.0),
            data.get("volume_level", 0.5),
            is_muted_val,
            data.get("media_title"),
            data.get("media_artist"),
            data.get("media_album"),
            queue_json or "[]",
            now_str,
        )
        # On conflict only overwrite columns the caller actually provided
        # (matches the old UPDATE semantics); updated_at always advances.
        updatable = (
            "entity_id", "state", "media_type", "query", "media_content_id",
            "position", "duration", "volume_level", "is_volume_muted",
            "media_title", "media_artist", "media_album", "queue",
        )
        assignments = [f"{col}=excluded.{col}" for col in updatable if col in data]
        assignments.append("updated_at=excluded.updated_at")
        query = (
            "INSERT INTO media_playback_states ("
            "username, entity_id, state, media_type, query, media_content_id, "
            "position, duration, volume_level, is_volume_muted, "
            "media_title, media_artist, media_album, queue, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            f"ON CONFLICT(username) DO UPDATE SET {', '.join(assignments)}"
        )
        await db.execute(query, values)
        await db.commit()
        log.info(f"[media_playback_registry] Saved state for {username} (local timestamp: {now_str})")
        return True
    except Exception as e:
        log.error(f"[media_playback_registry] Failed to save playback state: {e}", exc_info=True)
        return False
