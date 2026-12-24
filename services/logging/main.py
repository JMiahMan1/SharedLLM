# services/logging/main.py
import asyncio
import json
import logging as py_logging
import os
import re
import time
import traceback
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal

import aiohttp
import redis.asyncio as redis
from fastapi import FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from services.common.logging_utils import secret_env_values
from services.common.sanitizer import (
    sanitize_key as _central_key_is_secret,
)
from services.common.sanitizer import (
    sanitize_text as _central_sanitize_text,
)
from services.common.secrets import secret_matches
from services.config import (
    IDENTITY_SVC_URL,
    INTERNAL_SECRET,
    LOG_AUDIT_RETENTION_DAYS,
    LOG_INFO_MAX_BYTES,
    LOG_MAX_ENTRIES,
    LOG_RETENTION_DAYS,
    REDIS_URL,
)
from services.logging import faults
from services.shared.info_endpoint import info_router

_redis_client: redis.Redis | None = None

#: Every non-audit entry, newest first for the default admin view.
ENTRIES_KEY = "logs:entries"
#: Indexes over ENTRIES_KEY so a per-level budget can trim only INFO, and a
#: warning filter does not have to scan past tens of thousands of INFO lines.
INFO_KEY = "logs:entries:info"
IMPORTANT_KEY = "logs:entries:important"
#: Bytes currently held by INFO entries (trimmed with INFO_KEY).
INFO_BYTES_KEY = "logs:entries:info:bytes"
#: Account and admin events, kept apart with their own, longer retention.
AUDIT_KEY = "logs:audit"

#: A single write trims at most this many INFO entries. A burst far above the
#: budget leaves the rest for the next write instead of holding the request.
TRIM_BATCH = 1000
#: Members fetched per command while trimming: a bulk drop of one chunk is a
#: handful of round trips, not one per entry.
TRIM_CHUNK = 2000


async def purge_expired(r: redis.Redis, now: float | None = None) -> dict[str, int]:
    """Remove entries past their retention window from every stream."""
    now = time.time() if now is None else now
    log_cutoff = now - (LOG_RETENTION_DAYS * 86400)
    audit_cutoff = now - (LOG_AUDIT_RETENTION_DAYS * 86400)
    removed = {
        "entries": await r.zremrangebyscore(ENTRIES_KEY, 0, log_cutoff),
        "info": await r.zremrangebyscore(INFO_KEY, 0, log_cutoff),
        "important": await r.zremrangebyscore(IMPORTANT_KEY, 0, log_cutoff),
        "audit": await r.zremrangebyscore(AUDIT_KEY, 0, audit_cutoff),
    }
    # Retention removed INFO members directly; recount what the byte budget
    # still accounts for rather than trusting an increment that skipped them.
    await _recount_info_bytes(r)
    return removed


async def _recount_info_bytes(r: redis.Redis) -> None:
    members = await r.zrange(INFO_KEY, 0, -1)
    await r.set(INFO_BYTES_KEY, sum(len(member) for member in members))


async def retention_cleanup_task():
    """Periodically remove entries older than their retention window."""
    while True:
        try:
            r = await get_redis()
            removed = await purge_expired(r)
            total = sum(removed.values())
            if total > 0:
                py_logging.info(
                    "[Retention] Purged %s logs (entries=%s info=%s important=%s audit=%s)",
                    total,
                    removed["entries"],
                    removed["info"],
                    removed["important"],
                    removed["audit"],
                )
        except Exception as e:
            py_logging.error(f"[Retention] Cleanup error: {e}")
        await asyncio.sleep(3600)

async def error_alert_task():
    """Tell admins about error spikes in the central log (error_alerts.py)."""
    from services import config as runtime_config
    from services.logging import error_alerts

    while True:
        await asyncio.sleep(error_alerts.CHECK_SECONDS)
        try:
            await error_alerts.check_once(
                await get_redis(),
                runtime_config.ALERT_ERROR_SPIKE_THRESHOLD,
                runtime_config.ALERT_ERROR_REPEAT_THRESHOLD,
            )
        except Exception as e:
            py_logging.warning(f"[ErrorAlerts] {type(e).__name__}: {e}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Resolve runtime config from Identity service. The limits were imported
    # by value before this ran, so take the resolved ones (log_retention_days /
    # log_max_entries settings) or the Identity settings would never apply.
    global LOG_RETENTION_DAYS, LOG_MAX_ENTRIES, LOG_INFO_MAX_BYTES, LOG_AUDIT_RETENTION_DAYS
    from services import config as runtime_config
    await runtime_config.resolve_runtime_config()
    LOG_RETENTION_DAYS = runtime_config.LOG_RETENTION_DAYS
    LOG_MAX_ENTRIES = runtime_config.LOG_MAX_ENTRIES
    LOG_INFO_MAX_BYTES = runtime_config.LOG_INFO_MAX_BYTES
    LOG_AUDIT_RETENTION_DAYS = runtime_config.LOG_AUDIT_RETENTION_DAYS

    py_logging.info(
        "[Logging] Redis backend initialized (retention=%sd, info_max_entries=%s, "
        "info_max_bytes=%s, audit_retention=%sd)",
        LOG_RETENTION_DAYS,
        LOG_MAX_ENTRIES,
        LOG_INFO_MAX_BYTES,
        LOG_AUDIT_RETENTION_DAYS,
    )
    task = asyncio.create_task(retention_cleanup_task())
    alerts = asyncio.create_task(error_alert_task())
    yield
    task.cancel()
    alerts.cancel()

from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="SOA Logging Service", lifespan=lifespan)

app.include_router(info_router)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    err_msg = f"Logging Service Error: {type(exc).__name__}: {exc!s}"
    py_logging.error(f"{err_msg}\n{traceback.format_exc()}")
    return JSONResponse(
        status_code=500,
        # `str(exc)` can name files and SQL, so it stays in the log above.
        content={"status": "ERROR", "message": "Internal Logging Error"}
    )

MAX_LOG_FIELD_LENGTH = 4000
SECRET_FIELD_NAMES = {
    "api_key", "authorization", "cookie", "github_token", "gitlab_token",
    "git_token", "ha_token", "nextcloud_pass", "password", "secret", "token",
}
SECRET_PATTERNS = [
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"\bghp_[A-Za-z0-9]+\b"),
    re.compile(r"\bglpat-[A-Za-z0-9\-_]+\b"),
]

async def get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(REDIS_URL, decode_responses=True)
    return _redis_client

#: This service's own secrets (read once at start); a log line that quotes one is masked.
KNOWN_SECRETS = secret_env_values()


def _sanitize_scalar(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    # ADR 004: central sanitizer + process-known secrets, then truncate.
    sanitized = _central_sanitize_text(value, known=KNOWN_SECRETS)
    if len(sanitized) > MAX_LOG_FIELD_LENGTH:
        return sanitized[:MAX_LOG_FIELD_LENGTH] + "...[TRUNCATED]"
    return sanitized

def sanitize_log_payload(value: Any, parent_key: str | None = None) -> Any:
    if isinstance(value, dict):
        sanitized = {}
        for key, inner_value in value.items():
            key_lower = str(key).lower()
            # ADR 004: central key policy (superset) + legacy explicit list.
            if key_lower in SECRET_FIELD_NAMES or _central_key_is_secret(key_lower, None) == "[REDACTED]":
                sanitized[key] = "[REDACTED]"
            else:
                sanitized[key] = sanitize_log_payload(inner_value, parent_key=key_lower)
        return sanitized
    if isinstance(value, list):
        return [sanitize_log_payload(item, parent_key=parent_key) for item in value]
    if isinstance(value, tuple):
        return [sanitize_log_payload(item, parent_key=parent_key) for item in value]
    return _sanitize_scalar(value)


def _resolve_limit(limit: int | None, lines: int | None, default: int = 100) -> int:
    value = lines if lines is not None else limit
    if value is None:
        return default
    return max(1, min(int(value), 5000))

class LogEntry(BaseModel):
    user_id: str = "system"
    service: str
    level: str = "INFO"
    message: str
    context: dict | None = None
    #: Account/admin event: store in the separate ``logs:audit`` stream.
    audit: bool = False


class LogBatch(BaseModel):
    entries: list[LogEntry]


def _parse_levels(levels: str | None) -> set[str]:
    """``"warning,error"`` -> ``{"WARNING", "WARN", "ERROR"}``; empty means any."""
    wanted = {part.strip().upper() for part in (levels or "").split(",") if part.strip()}
    if "WARNING" in wanted or "WARN" in wanted:
        wanted |= {"WARNING", "WARN"}
    return wanted


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


async def _trim_info(r: redis.Redis) -> None:
    """Trim only INFO entries, oldest first, until both INFO budgets fit.

    Warnings, errors and the audit stream are in separate keys, so routine
    INFO can never evict them no matter how much of it arrives.

    A single write drops at most ``TRIM_BATCH`` entries, fetched and removed
    in bulk: one flood write must not hold the request while it compares
    thousands of members entry by entry. The next write continues.
    """
    count = _as_int(await r.zcard(INFO_KEY))
    size = _as_int(await r.get(INFO_BYTES_KEY))
    drop: list[str] = []
    removed_bytes = 0
    while (
        LOG_MAX_ENTRIES > 0 and count - len(drop) > LOG_MAX_ENTRIES
    ) or (
        LOG_INFO_MAX_BYTES > 0 and size - removed_bytes > LOG_INFO_MAX_BYTES
    ):
        chunk = await r.zrange(INFO_KEY, len(drop), len(drop) + TRIM_CHUNK - 1)
        if not chunk:
            break
        for member in chunk:
            still_over = (
                (LOG_MAX_ENTRIES > 0 and count - len(drop) > LOG_MAX_ENTRIES)
                or (LOG_INFO_MAX_BYTES > 0 and size - removed_bytes > LOG_INFO_MAX_BYTES)
            )
            if not still_over or len(drop) >= TRIM_BATCH:
                break
            drop.append(member)
            removed_bytes += len(member)
        if len(chunk) < TRIM_CHUNK or len(drop) >= TRIM_BATCH:
            break
    if not drop:
        return
    await r.zrem(INFO_KEY, *drop)
    await r.zrem(ENTRIES_KEY, *drop)
    await r.decrby(INFO_BYTES_KEY, removed_bytes)


async def _store_entry(entry: LogEntry) -> dict[str, Any]:
    """Sanitize, store in the right stream, trim INFO, broadcast. One write."""
    sanitized_message = sanitize_log_payload(entry.message)
    sanitized_context = sanitize_log_payload(entry.context or {})

    now = time.time()
    log_dict = {
        "user_id": entry.user_id,
        "timestamp": datetime.fromtimestamp(now).strftime('%Y-%m-%d %H:%M:%S'),
        "service": entry.service,
        "level": entry.level,
        "message": sanitized_message,
        "context": sanitized_context,
        "_ts": now,
    }
    if entry.audit:
        log_dict["audit"] = True

    r = await get_redis()
    member = json.dumps(log_dict)
    level = str(entry.level or "").upper()

    if entry.audit:
        # Account and admin events: never mixed with routine service lines, and
        # aged only by their own, longer retention.
        await r.zadd(AUDIT_KEY, {member: now})
        cutoff = now - (LOG_AUDIT_RETENTION_DAYS * 86400)
        await r.zremrangebyscore(AUDIT_KEY, 0, cutoff)
    else:
        await r.zadd(ENTRIES_KEY, {member: now})
        if level in ("INFO", "DEBUG", "NOTSET"):
            await r.zadd(INFO_KEY, {member: now})
            await r.incrby(INFO_BYTES_KEY, len(member))
            await _trim_info(r)
        else:
            await r.zadd(IMPORTANT_KEY, {member: now})

    # Broadcast via PubSub for WebSocket streaming
    broadcast_payload = {k: v for k, v in log_dict.items() if k != "_ts"}
    await r.publish("logs:stream", json.dumps(broadcast_payload))

    if not entry.audit:
        try:
            await faults.on_entry(r, log_dict, now)
        except Exception as e:  # the entry itself is stored: a fault list problem must not refuse it
            py_logging.warning(f"[faults] an entry was not counted: {type(e).__name__}: {e}")

    return log_dict


async def _fetch_logs(
    service: str | None = None,
    user_id: str | None = None,
    limit: int = 100,
    levels: str | None = None,
    stream: str | None = None,
):
    r = await get_redis()
    wanted_levels = _parse_levels(levels)
    audit = (stream or "").lower() == "audit"
    if audit:
        cutoff = time.time() - (LOG_AUDIT_RETENTION_DAYS * 86400)
        key = AUDIT_KEY
    else:
        cutoff = time.time() - (LOG_RETENTION_DAYS * 86400)
        # A filter for warnings/errors reads the protected index, so the answer
        # does not depend on how much routine INFO arrived after the warning.
        only_problems = bool(wanted_levels) and not (wanted_levels & {"INFO", "DEBUG", "NOTSET", "*"})
        key = IMPORTANT_KEY if only_problems else ENTRIES_KEY

    # Without a level filter only the newest few pages matter. A filtered read
    # walks the whole protected stream (or the audit stream) so a warning from
    # earlier in the retention window is still found.
    scan = limit * 10 if not wanted_levels else max(limit * 10, 5000)
    entries = await r.zrevrangebyscore(key, "+inf", cutoff, start=0, num=scan)

    results = []
    for entry_json in entries:
        try:
            entry = json.loads(entry_json)
            # Apply filters
            if service and entry.get("service") != service:
                continue
            if user_id and user_id != "admin" and entry.get("user_id") != user_id:
                continue
            if wanted_levels and str(entry.get("level", "")).upper() not in wanted_levels:
                continue
            # Again on the way out: entries stored before a pattern existed are masked too.
            entry["message"] = sanitize_log_payload(entry.get("message"))
            if entry.get("context"):
                entry["context"] = sanitize_log_payload(entry["context"])
            results.append(entry)
            if len(results) >= limit:
                break
        except json.JSONDecodeError:
            continue

    return results

async def _token_is_admin_api_key(token: str) -> bool:
    """Is a browser-supplied API key an administrator's?

    Asks Identity's validate-api-key, which has no fallback. This used
    /api/resolve, which answers with the default (admin) account when nothing
    matches, so any string at all opened the stream of every service's logs.
    The logs are the whole system's, so only an admin may read them, as on
    the HTTP routes.
    """
    try:
        async with aiohttp.ClientSession() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL}/api/internal/validate-api-key",
                # A header, not a query parameter: URLs land in access logs.
                headers={"X-Internal-Secret": INTERNAL_SECRET, "X-Api-Key": token},
                timeout=aiohttp.ClientTimeout(total=5.0),
            )
            if resp.status == 200:
                return bool((await resp.json()).get("is_admin"))
    except Exception as e:
        py_logging.warning(f"[logs] API key validation failed: {e}")
    return False

def _require_internal_secret(x_internal_secret: str | None) -> None:
    """Every HTTP route is service-to-service: reads expose every user's entries."""
    if not x_internal_secret or not secret_matches(x_internal_secret, INTERNAL_SECRET):
        raise HTTPException(status_code=403, detail="Forbidden")

@app.get("/logs")
@app.get("/api/logs")
async def get_logs(user_id: str | None = None, service: str | None = None, limit: int | None = None, lines: int | None = None, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return await _fetch_logs(service=service, user_id=user_id, limit=_resolve_limit(limit, lines))

@app.get("/api/admin/logs")
async def get_logs_admin_api(service: str | None = None, limit: int | None = None, lines: int | None = None, level: str | None = None, stream: str | None = None, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return await _fetch_logs(
        service=service,
        user_id="admin",
        limit=_resolve_limit(limit, lines),
        levels=level,
        stream=stream,
    )


@app.get("/api/admin/audit")
async def get_audit_admin_api(service: str | None = None, limit: int | None = None, lines: int | None = None, level: str | None = None, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return await _fetch_logs(
        service=service,
        user_id="admin",
        limit=_resolve_limit(limit, lines),
        levels=level,
        stream="audit",
    )


@app.get("/api/admin/faults")
async def get_faults_admin_api(x_internal_secret: str | None = Header(default=None)):
    """The fault list (faults.py), for the admin page through the gateway."""
    _require_internal_secret(x_internal_secret)
    return {"status": "success", "faults": await faults.listing(await get_redis())}


@app.post("/api/admin/faults")
async def post_fault_admin_api(
    fingerprint: str,
    action: Literal["known", "solved", "new"],
    x_internal_secret: str | None = Header(default=None),
):
    """A person marks one fault group."""
    _require_internal_secret(x_internal_secret)
    if not await faults.set_state(await get_redis(), fingerprint, action):
        raise HTTPException(status_code=404, detail="This fault is no longer in the list")
    return {"status": "success"}


@app.delete("/api/logs")
@app.delete("/api/admin/logs")
async def clear_logs(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    r = await get_redis()
    await r.delete(ENTRIES_KEY, INFO_KEY, IMPORTANT_KEY, INFO_BYTES_KEY, AUDIT_KEY)
    return {"status": "success", "message": "Logs cleared"}


@app.post("/log")
@app.post("/logs")
@app.post("/api/logs")
async def log_event(entry: LogEntry, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    await _store_entry(entry)
    return {"status": "success"}


@app.post("/api/logs/batch")
async def log_batch(batch: LogBatch, x_internal_secret: str | None = Header(default=None)):
    """Ingest one batch from a service's shared handler (services/common/central_log.py)."""
    _require_internal_secret(x_internal_secret)
    stored = 0
    for entry in batch.entries[:500]:
        await _store_entry(entry)
        stored += 1
    return {"status": "success", "stored": stored}

# --- WebSocket Streaming via Redis PubSub ---
async def _ws_authorized(websocket: WebSocket) -> bool:
    """Accept the shared internal secret or an admin's API key (?token=...).

    Browsers cannot set custom headers on WebSocket connections, so the
    stream is authenticated via the query token.
    """
    token = websocket.query_params.get("token") or ""
    if not token:
        return False
    if secret_matches(token, INTERNAL_SECRET):
        return True
    return await _token_is_admin_api_key(token)

async def _forward_logs(websocket: WebSocket, pubsub, send_lock: asyncio.Lock):
    async for message in pubsub.listen():
        if message["type"] == "message":
            async with send_lock:
                await websocket.send_text(message["data"])


async def _answer_pings(websocket: WebSocket, send_lock: asyncio.Lock):
    """Reply to the client's heartbeat (lib/wsManager.ts sends {"type":"ping"}
    and reconnects when nothing comes back), and notice the client leaving
    even when no log line is being sent."""
    while True:
        text = await websocket.receive_text()
        try:
            is_ping = json.loads(text).get("type") == "ping"
        except (ValueError, AttributeError):
            is_ping = False
        if is_ping:
            async with send_lock:
                await websocket.send_text(json.dumps({"ping": True}))


async def _ws_handler(websocket: WebSocket):
    if not await _ws_authorized(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    r = await get_redis()
    pubsub = r.pubsub()
    await pubsub.subscribe("logs:stream")
    send_lock = asyncio.Lock()
    tasks = [
        asyncio.create_task(_forward_logs(websocket, pubsub, send_lock)),
        asyncio.create_task(_answer_pings(websocket, send_lock)),
    ]
    try:
        # Whichever ends first (client gone, send failed) ends the stream.
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pubsub.unsubscribe("logs:stream")
        await pubsub.close()

@app.websocket("/api/logs/stream")
@app.websocket("/logs/stream")
async def websocket_endpoint(websocket: WebSocket):
    await _ws_handler(websocket)

START_TIME = time.time()

@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "logging",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "start_time": START_TIME
    }
