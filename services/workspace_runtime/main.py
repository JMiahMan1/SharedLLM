import asyncio
import codecs
import fnmatch
import functools
import hashlib
import hmac
import io
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timezone
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import aiohttp
import redis
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from services.common.http import get_client
from services.common.relay import until_either_ends
from services.common.secrets import secret_matches
from services.config import (
    IDENTITY_SVC_URL,
    INTERNAL_SECRET,
    REDIS_URL,
    STORAGE_SVC_URL,
    WORKSPACE_RUNTIME_FILE_READ_LIMIT,
    WORKSPACE_RUNTIME_PYTEST_TIMEOUT_SECONDS,
)
from services.config import (
    WORKSPACE_REGISTRY_PATH as _WRP,
)
from services.shared.info_endpoint import info_router

from .crypto import decrypt, encrypt
from .database import engine, init_db
from .models import UserWorkspaceQuota, Workspace

log = logging.getLogger("workspace_runtime")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
# basicConfig does nothing once the root logger has a handler, which an earlier
# import has already added, and that left the root at WARNING: every INFO line
# of the runtime (startup, "[toolchain] synced", sandbox creation) was dropped.
logging.getLogger().setLevel(logging.INFO)

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("workspace_runtime")

# ADR 004: structured request tracing context.
try:
    from services.common.logging_config import install_json_formatter, install_request_context
    install_request_context("workspace_runtime")
    if os.getenv("LOG_FORMAT", "json").lower() == "json":
        install_json_formatter("workspace_runtime")
except Exception:
    pass

WORKSPACE_SYNC_LOCKS: dict[str, threading.RLock] = {}
WORKSPACE_LOCKS_MUTEX = threading.Lock()

def get_workspace_lock(workspace_id: str) -> threading.RLock:
    with WORKSPACE_LOCKS_MUTEX:
        if workspace_id not in WORKSPACE_SYNC_LOCKS:
            WORKSPACE_SYNC_LOCKS[workspace_id] = threading.RLock()
        return WORKSPACE_SYNC_LOCKS[workspace_id]

ASYNC_SYNC_LOCKS: dict[str, asyncio.Lock] = {}
ASYNC_LOCKS_MUTEX = threading.Lock()

def get_async_sync_lock(workspace_id: str) -> asyncio.Lock:
    with ASYNC_LOCKS_MUTEX:
        if workspace_id not in ASYNC_SYNC_LOCKS:
            ASYNC_SYNC_LOCKS[workspace_id] = asyncio.Lock()
        return ASYNC_SYNC_LOCKS[workspace_id]

@asynccontextmanager
async def held_workspace_lock(workspace_id: str):
    """Hold a workspace's sync lock from async code without blocking the loop.

    The lock is a threading.RLock shared with the sync threads (Nextcloud sync,
    uploads, file writes), and an RLock must be released by the thread that took
    it. Taking it on the event loop froze the whole service, /health included,
    for as long as a sync held it. Here one dedicated thread takes it, runs
    whatever needs it (``run_locked(fn, *args)``; write_file takes the same lock
    again, which is fine on that thread) and releases it.
    """
    lock = get_workspace_lock(workspace_id)
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"ws-lock-{workspace_id}") as holder:
        await loop.run_in_executor(holder, lock.acquire)
        try:
            yield lambda fn, *args: loop.run_in_executor(holder, functools.partial(fn, *args))
        finally:
            await loop.run_in_executor(holder, lock.release)


WORKSPACE_REGISTRY_PATH = _WRP or "/app/config/workspaces.json"
_DEFAULT_WORKSPACE_ROOT = Path(os.getenv("WORKSPACE_RUNTIME_ROOT", "/workspace")).resolve()

async def _get_workspace_root_async() -> Path:
    """Async implementation of get_workspace_root."""
    try:
        # We use a short timeout and cache or just fallback if identity is down
        async with get_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL}/api/settings/workspace_runtime_root",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=2.0),
            )
            if resp.status == 200:
                data = await resp.json()
                val = data.get("value")
                if val:
                    return Path(val).resolve()
    except Exception as e:
        log.debug(f"Failed to fetch workspace_runtime_root from identity: {e}")

    return Path(os.getenv("WORKSPACE_RUNTIME_ROOT", "/workspace")).resolve()


_WORKSPACE_ROOT_CACHE: dict[str, Any] = {"ts": 0.0}


def get_workspace_root() -> Path:
    """Fetch the current workspace root from global settings or fallback to env/default."""
    global WORKSPACE_ROOT
    now = time.time()
    if now - _WORKSPACE_ROOT_CACHE.get("ts", 0.0) < 3600 and WORKSPACE_ROOT is not None and WORKSPACE_ROOT != Path("/workspace"):  # noqa: SIM300 - WORKSPACE_ROOT is mutable state, not a constant
        return WORKSPACE_ROOT

    try:
        try:
            loop = asyncio.get_running_loop()
            if loop.is_running():
                return WORKSPACE_ROOT
        except RuntimeError:
            pass
        val = asyncio.run(_get_workspace_root_async())
        WORKSPACE_ROOT = val
        _WORKSPACE_ROOT_CACHE["ts"] = now
        return val
    except Exception as e:
        log.debug(f"Failed to fetch workspace_runtime_root from identity: {e}")
        return WORKSPACE_ROOT


async def _get_config_timezone_async() -> str:
    """Return the Config DB `timezone` value (e.g. "America/Denver"), or UTC."""
    try:
        async with get_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL}/api/settings/timezone",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=2.0),
            )
            if resp.status == 200:
                data = await resp.json()
                val = (data.get("value") or "").strip()
                if val:
                    return val
    except Exception as e:
        log.debug(f"Failed to fetch timezone from identity: {e}")
    return "UTC"


def get_config_timezone() -> str:
    """Synchronously resolve the configured timezone name (falls back to UTC)."""
    global _CONFIG_TZ_CACHE
    try:
        try:
            loop = asyncio.get_running_loop()
            if loop.is_running():
                return _CONFIG_TZ_CACHE["tz"]
        except RuntimeError:
            pass
        val = asyncio.run(_get_config_timezone_async())
        _CONFIG_TZ_CACHE["tz"] = val
        _CONFIG_TZ_CACHE["ts"] = time.time()
        return val
    except Exception as e:
        log.debug(f"Failed to resolve config timezone: {e}")
        return _CONFIG_TZ_CACHE["tz"]


def _now_in_config_tz() -> datetime:
    """Current time as a timezone-aware datetime in the configured Config DB tz."""
    tz_name = get_config_timezone()
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.now(tz)


WORKSPACE_ROOT = _DEFAULT_WORKSPACE_ROOT


# Cache the configured timezone (Config DB `timezone` setting) so per-workspace
# serialization doesn't hit identity on every request. Refreshed hourly.
_CONFIG_TZ_CACHE: dict[str, Any] = {"tz": "UTC", "ts": 0.0}


def _cached_config_tz() -> str:
    now = time.time()
    if now - _CONFIG_TZ_CACHE["ts"] > 3600:
        _CONFIG_TZ_CACHE["tz"] = get_config_timezone()
        _CONFIG_TZ_CACHE["ts"] = now
    return _CONFIG_TZ_CACHE["tz"]


def _created_at_in_config_tz(value: "datetime | None") -> "str | None":
    """Render a stored (UTC) created_at as an offset-aware ISO string in the
    configured Config DB timezone, so the UI shows the operator's local time."""
    if not value:
        return None
    # SQLite TIMESTAMP columns return naive datetimes; treat them as UTC.
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    tz: timezone | ZoneInfo
    try:
        tz = ZoneInfo(_cached_config_tz())
    except Exception:
        tz = UTC
    return value.astimezone(tz).isoformat()

DEFAULT_PYTEST_TIMEOUT_SECONDS = WORKSPACE_RUNTIME_PYTEST_TIMEOUT_SECONDS
DEFAULT_FILE_READ_LIMIT = WORKSPACE_RUNTIME_FILE_READ_LIMIT
DEFAULT_PROTECTED_BRANCH_PATTERNS = [
    pattern.strip()
    for pattern in os.getenv(
        "WORKSPACE_RUNTIME_PROTECTED_BRANCHES",
        "main,master,development,dev,release/*",
    ).split(",")
    if pattern.strip()
]

from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="SharedLLM Workspace Runtime")

# --- Response sanitization: never leak secrets to clients ---
# The workspace dict carries a `resolved_identity` block (plaintext provider
# tokens: nextcloud / ha / github / mass / audiobookshelf / skylight / ...)
# that is only used internally (git auth, provider sync). It must never reach
# the API or the browser. Strip it (plus decrypted webhook tokens) from every
# JSON response body. Internal callers read secrets from the in-memory dict
# before the response is serialized, so this is purely an output boundary.
# Implemented as a raw ASGI middleware (not BaseHTTPMiddleware) to avoid the
# known body-streaming quirks that prevent rewriting the response body.
#
# ADR 004: central sanitizer handles secret-key redaction; we also strip
# identity/webhook fields that must never leave this service regardless of key
# name heuristics.
from services.common.sanitizer import sanitize_dict as _sanitize_dict  # noqa: E402

_STRIP_RESPONSE_KEYS = {"resolved_identity", "webhook_token", "webhook_token_enc"}


def _strip_response_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_response_keys(v) for k, v in obj.items() if k not in _STRIP_RESPONSE_KEYS}
    if isinstance(obj, list):
        return [_strip_response_keys(v) for v in obj]
    return obj


def _redact_secrets(obj: Any) -> Any:
    """Strip response-only secrets/identities, then apply central redaction (ADR 004)."""
    return _sanitize_dict(_strip_response_keys(obj))


class _RequestTracingMiddleware:
    """ADR 004: bind inbound X-Request-ID to logging context."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        from services.common.logging_config import (
            current_action,
            current_job_id,
            current_request_id,
            current_user,
            normalize_request_id,
            normalize_trace_field,
        )

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        rid = normalize_request_id(headers.get("x-request-id"))
        tokens = {
            "rid": current_request_id.set(rid),
            "job": current_job_id.set(normalize_trace_field(headers.get("x-job-id"))),
            "user": current_user.set(None),
            "action": current_action.set(None),
        }

        async def send_wrapper(message):
            if message.get("type") == "http.response.start":
                hdrs = list(message.get("headers") or [])
                if not any(k.lower() == b"x-request-id" for k, _ in hdrs):
                    hdrs.append((b"x-request-id", rid.encode("latin-1")))
                message = {**message, "headers": hdrs}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            current_request_id.reset(tokens["rid"])
            current_job_id.reset(tokens["job"])
            current_user.reset(tokens["user"])
            current_action.reset(tokens["action"])


class _RedactSecretsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        start_message: dict = {}
        body_chunks: list[bytes] = []
        content_type = ""

        async def send_wrapper(message: dict):
            nonlocal start_message, content_type
            if message["type"] == "http.response.start":
                start_message = message
                for raw_k, raw_v in message.get("headers", []):
                    if raw_k.lower() == b"content-type":
                        content_type = raw_v.decode("latin-1", "replace")
                return
            if message["type"] == "http.response.body":
                body_chunks.append(message.get("body") or b"")
                if message.get("more_body"):
                    return
                # Full body received; rewrite JSON responses.
                body = b"".join(body_chunks)
                if "application/json" in content_type:
                    try:
                        data = json.loads(body)
                        body = json.dumps(_redact_secrets(data)).encode("utf-8")
                    except (ValueError, UnicodeDecodeError):
                        pass
                    new_headers = [
                        (k, v) for k, v in start_message.get("headers", [])
                        if k.lower() != b"content-length"
                    ]
                    new_headers.append((b"content-length", str(len(body)).encode()))
                    await send(
                        {
                            "type": "http.response.start",
                            "status": start_message.get("status", 200),
                            "headers": new_headers,
                        }
                    )
                else:
                    await send(start_message)
                await send({"type": "http.response.body", "body": body, "more_body": False})
                return

        await self.app(scope, receive, send_wrapper)



# --- Auto-Quarantine Configuration ---
def _safe_int_env(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    try:
        return int(float(val))
    except ValueError:
        return default

RAVEN_QUARANTINE_THRESHOLD = _safe_int_env("RAVEN_QUARANTINE_THRESHOLD", 3)
RAVEN_QUARANTINE_WINDOW_SECONDS = _safe_int_env("RAVEN_QUARANTINE_WINDOW", 600)

# Synthetic return codes for "the linter could not run", matching the shell
# convention so a caller reading the result cannot mistake them for a finding.
_LINTER_MISSING_RC = 127
_LINTER_TIMEOUT_RC = 124

_redis_client: redis.Redis | None = None

def _get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        # Used from async routes; without a timeout a hung Redis froze the loop.
        _redis_client = redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=5, socket_connect_timeout=5)
    return _redis_client

def _record_verification_failure(file_path: str) -> int:
    """Record a lint/pytest failure for a file and return the current count within the window."""
    r = _get_redis()
    key = f"workspace:quarantine:{file_path}"
    now = time.time()
    cutoff = now - RAVEN_QUARANTINE_WINDOW_SECONDS
    r.zremrangebyscore(key, 0, cutoff)
    r.zadd(key, {str(now): now})
    r.expire(key, RAVEN_QUARANTINE_WINDOW_SECONDS + 60)
    return r.zcard(key)  # type: ignore[return-value]

def _clear_verification_failures(file_path: str) -> None:
    """Clear failure history for a file after a successful run."""
    try:
        r = _get_redis()
        r.delete(f"workspace:quarantine:{file_path}")
    except Exception:
        pass

def _auto_quarantine_workspace(workspace_id: str, file_path: str, failure_count: int) -> None:
    """Flag a workspace as quarantined when a file exceeds the failure threshold."""
    try:
        with Session(engine) as session:
            ws = session.get(Workspace, workspace_id)
            if ws and not ws.quarantined:
                ws.quarantined = True
                log.warning(f"[Quarantine] Workspace {workspace_id} auto-quarantined: {file_path} failed {failure_count} times in {RAVEN_QUARANTINE_WINDOW_SECONDS}s")
                session.add(ws)
                session.commit()
    except Exception as e:
        log.error(f"[Quarantine] Failed to auto-quarantine workspace {workspace_id}: {e}")


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    err_msg = f"Workspace Runtime Error: {type(exc).__name__}: {exc!s}"
    log.error(err_msg, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"status": "ERROR", "message": "Internal Workspace Runtime Error", "detail": str(exc)},
    )


class WorkspaceRef(BaseModel):
    workspace_id: str | None = None
    local_path: str | None = None
    rag_user: str | None = None
    voice_id: str | None = None
    device_id: str | None = None
    user_context: dict[str, Any] | None = None

    class Config:
        extra = "ignore"


class FileReadRequest(WorkspaceRef):
    relative_path: str
    max_bytes: int = Field(default=DEFAULT_FILE_READ_LIMIT, ge=1, le=512000)


class FileRawRequest(WorkspaceRef):
    relative_path: str


class ZipEntry(BaseModel):
    workspace_id: str
    relative_path: str


class ZipRequest(BaseModel):
    entries: list[ZipEntry]
    user_context: dict[str, Any] | None = None


class FileListRequest(WorkspaceRef):
    relative_path: str = "."
    recursive: bool = False
    # How much comes back is limited by max_entries. The depth is only a wish, and the
    # Artifacts page asks for 20 folders: refusing that left the page empty for everybody.
    max_depth: int = Field(default=2, ge=0, le=64)
    max_entries: int = Field(default=200, ge=1, le=10000)
    include_dirs: bool = True


class FileWriteRequest(WorkspaceRef):
    relative_path: str
    content: str | None = None
    content_base64: str | None = None
    patch: str | None = None
    expected_sha256: str | None = None
    create_parents: bool = False


class WorkspaceExposePortRequest(WorkspaceRef):
    container_port: int
    host_port: int | None = None


class WorkspaceUnexposePortRequest(WorkspaceRef):
    host_port: int


class PytestRequest(WorkspaceRef):
    targets: list[str] = Field(default_factory=list)
    timeout_seconds: int = Field(default=DEFAULT_PYTEST_TIMEOUT_SECONDS, ge=1, le=900)


class DiffRequest(WorkspaceRef):
    ref: str = "HEAD"
    pathspecs: list[str] = Field(default_factory=list)


class GitAddRequest(WorkspaceRef):
    pathspecs: list[str] = Field(default_factory=list)


class GitCommitRequest(WorkspaceRef):
    message: str
    pathspecs: list[str] = Field(default_factory=list)
    author_name: str | None = None
    author_email: str | None = None
    allow_empty: bool = False


class GitBranchCreateRequest(WorkspaceRef):
    branch_name: str
    from_ref: str | None = None
    checkout: bool = True


class GitPushRequest(WorkspaceRef):
    remote: str | None = None
    branch: str | None = None
    set_upstream: bool = False


class GitFetchRequest(WorkspaceRef):
    remote: str | None = None
    prune: bool = False


class GitPullRequest(WorkspaceRef):
    remote: str | None = None
    branch: str | None = None
    rebase: bool = False


class GitRevertRequest(WorkspaceRef):
    commit: str | None = None
    hard: bool = False


class GitRebaseRequest(WorkspaceRef):
    upstream: str
    branch: str | None = None


class GitLogRequest(WorkspaceRef):
    max_count: int = Field(default=20, ge=1, le=100)
    ref: str | None = None
    file_path: str | None = None
    oneline: bool = False


class GitCheckoutRequest(WorkspaceRef):
    branch: str
    create: bool = False
    from_ref: str | None = None


class GitStashRequest(WorkspaceRef):
    action: str = "save"  # save, pop, list, apply, drop
    message: str | None = None
    stash_index: int = 0


class GitRemoteRequest(WorkspaceRef):
    action: str = "list"  # list, add, remove, set_url
    name: str | None = None
    url: str | None = None


class GitShowRequest(WorkspaceRef):
    ref: str = "HEAD"
    file_path: str | None = None


class FileSearchRequest(WorkspaceRef):
    query: str
    relative_path: str = "."
    case_sensitive: bool = False
    max_results: int = Field(default=100, ge=1, le=500)
    file_pattern: str | None = None


class ProviderScanRequest(WorkspaceRef):
    recursive: bool = True


class ProviderSyncFileRequest(WorkspaceRef):
    relative_path: str
    create_parents: bool = True
    verify: bool = True


class ProviderSyncDirectoryRequest(WorkspaceRef):
    relative_path: str = "."
    recursive: bool = True


class WorkflowWriteSyncCommitRequest(WorkspaceRef):
    relative_path: str
    content: str
    commit_message: str
    expected_sha256: str | None = None
    create_parents: bool = False
    sync_to_provider: bool = True
    verify_provider_write: bool = True
    auto_create_review_branch: bool = True
    review_branch_prefix: str = "raven"
    lint_paths: list[str] = Field(default_factory=list)
    pytest_targets: list[str] = Field(default_factory=list)
    pytest_timeout_seconds: int = Field(default=DEFAULT_PYTEST_TIMEOUT_SECONDS, ge=1, le=900)
    push: bool = False
    remote: str | None = None
    branch: str | None = None
    set_upstream: bool = False
    author_name: str | None = None
    author_email: str | None = None
    allow_empty_commit: bool = False


class WorkspaceBootstrapRequest(WorkspaceRef):
    repo_url: str | None = None
    branch: str | None = None
    remote: str | None = None
    display_name: str | None = None
    create_if_missing: bool = False
    create_repo: bool = False
    repo_name: str | None = None
    repo_private: bool = True
    repo_description: str | None = None


def _require_internal_secret(x_internal_secret: str | None) -> None:
    expected = os.getenv("INTERNAL_SECRET", INTERNAL_SECRET)
    if not expected or not x_internal_secret or not secret_matches(x_internal_secret, expected):
        raise HTTPException(status_code=403, detail="Invalid internal secret")


def _load_registry() -> list[dict[str, Any]]:
    with Session(engine) as session:
        items = session.exec(select(Workspace)).all()
        return [_workspace_to_dict(item) for item in items]


def _workspace_to_dict(item: Workspace) -> dict[str, Any]:
    data = item.model_dump()
    # Emit created_at as an offset-aware ISO string in the configured timezone
    # so the UI "Created" label renders in the operator's local time.
    data["created_at"] = _created_at_in_config_tz(getattr(item, "created_at", None))
    data["last_sync_at"] = _created_at_in_config_tz(getattr(item, "last_sync_at", None))
    data["webhook_token"] = decrypt(item.webhook_token_enc) if item.webhook_token_enc else item.webhook_token
    data.pop("webhook_token_enc", None)

    # Expose only the NAMES of per-workspace env/secret keys in public responses
    # (never the values). The decrypted values are only returned by the trusted
    # internal POST /workspace/resolve endpoint for sandbox env injection.
    _env_enc = getattr(item, "env_enc", None)
    if _env_enc:
        try:
            _env = json.loads(decrypt(_env_enc) or "{}")
            data["env_keys"] = sorted(_env.keys()) if isinstance(_env, dict) else []
        except Exception:
            data["env_keys"] = []
    else:
        data["env_keys"] = []
    data.pop("env_enc", None)

    # Ensure excludes is a parsed list of strings
    excludes = data.get("excludes")
    if isinstance(excludes, str):
        try:
            parsed = json.loads(excludes)
            if isinstance(parsed, list):
                data["excludes"] = parsed
            else:
                data["excludes"] = [excludes] if excludes else []
        except Exception:
            data["excludes"] = [excludes] if excludes else []
    elif excludes is None:
        data["excludes"] = []

    # Ensure capabilities is a parsed list of strings
    capabilities = data.get("capabilities")
    if isinstance(capabilities, str):
        try:
            parsed = json.loads(capabilities)
            if isinstance(parsed, list):
                data["capabilities"] = parsed
            else:
                data["capabilities"] = [capabilities] if capabilities else []
        except Exception:
            data["capabilities"] = [capabilities] if capabilities else []
    elif capabilities is None:
        data["capabilities"] = []

    return data


def _workspace_storage_stats(root: Path, exclude: set[Path] | None = None) -> dict[str, int]:
    """Compute storage usage for a workspace root.

    Counts regular files under ``root``. ``.git`` internals are ignored so the
    numbers reflect workspace content rather than repository metadata. Symlinks
    are never followed; a symlink whose target resolves outside ``root`` is
    skipped entirely. Paths in ``exclude`` (resolved) are not counted, so an
    in-progress upload temp file does not double-count against the quota.
    """

    used_bytes = 0
    file_count = 0
    artifact_count = 0
    root_resolved = root.resolve()
    exclude_resolved = {p.resolve() for p in (exclude or set())}
    if not root_resolved.exists():
        return {"used_bytes": 0, "file_count": 0, "artifact_count": 0}

    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        current = Path(dirpath)
        for name in filenames:
            path = current / name
            if path.resolve() in exclude_resolved:
                continue
            try:
                if path.is_symlink():
                    target = path.resolve()
                    try:
                        target.relative_to(root_resolved)
                    except ValueError:
                        continue
                    if not target.is_file():
                        continue
                    st = target.stat()
                else:
                    if not path.is_file():
                        continue
                    st = path.stat()
            except OSError:
                continue
            size = max(0, int(st.st_size))
            used_bytes += size
            file_count += 1
            artifact_count += 1
    return {"used_bytes": used_bytes, "file_count": file_count, "artifact_count": artifact_count}


def _mb(nbytes: int) -> float:
    return nbytes / (1024 * 1024)


def _user_workspace_quota(session: Session, username: str | None) -> int | None:
    if not username:
        return None
    row = session.get(UserWorkspaceQuota, username)
    return row.quota_mb if row else None


def _user_workspaces_used_bytes(session: Session, username: str, exclude: set[Path] | None = None) -> int:
    items = session.exec(select(Workspace).where(Workspace.owner_user == username)).all()
    total = 0
    for item in items:
        root = resolve_safe_path(get_workspace_root(), item.local_path or ".", must_exist=False)
        total += _workspace_storage_stats(root, exclude=exclude)["used_bytes"]
    return total


def _enforce_storage_quota(
    session: Session,
    workspace: Workspace | dict[str, Any],
    workspace_root: Path,
    incoming_bytes: int,
    existing_file_bytes: int = 0,
    exclude: set[Path] | None = None,
) -> None:
    """Raise 413 when a write/upload would exceed workspace or user quotas.

    Deletions/purges never call this helper, so freeing space is always allowed.

    Returns early (no filesystem walk) when neither the workspace nor its owner
    has a quota configured.
    """

    incoming_bytes = max(0, int(incoming_bytes))
    existing_file_bytes = max(0, int(existing_file_bytes))

    ws_quota_mb = workspace.get("quota_mb") if isinstance(workspace, dict) else workspace.quota_mb
    owner_user = workspace.get("owner_user") if isinstance(workspace, dict) else workspace.owner_user
    ws_id = workspace.get("id") if isinstance(workspace, dict) else workspace.id
    ws_name = workspace.get("display_name") if isinstance(workspace, dict) else workspace.display_name
    ws_label = ws_name or ws_id or "workspace"

    # Only walk the workspace when a quota actually applies. Look the user quota
    # up first (a single primary-key get) before deciding to stat the disk.
    if ws_quota_mb is None:
        user_quota_mb = _user_workspace_quota(session, owner_user)
        if user_quota_mb is None:
            return
    else:
        user_quota_mb = _user_workspace_quota(session, owner_user)

    stats = _workspace_storage_stats(workspace_root, exclude=exclude)
    ws_used = stats["used_bytes"]

    if ws_quota_mb is not None:
        limit = int(ws_quota_mb) * 1024 * 1024
        projected = ws_used - existing_file_bytes + incoming_bytes
        if projected > limit:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Workspace '{ws_label}' storage quota exceeded: "
                    f"{_mb(projected):.2f} MB would be used after this write, "
                    f"but the workspace quota is {int(ws_quota_mb)} MB "
                    f"(currently {_mb(ws_used):.2f} MB used)."
                ),
            )

    if user_quota_mb is not None and owner_user:
        user_used = _user_workspaces_used_bytes(session, owner_user, exclude=exclude)
        # _user_workspaces_used_bytes already includes this workspace's current files.
        projected_user = user_used - existing_file_bytes + incoming_bytes
        if projected_user > int(user_quota_mb) * 1024 * 1024:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"User '{owner_user}' storage quota exceeded: "
                    f"{_mb(projected_user):.2f} MB would be used across owned workspaces, "
                    f"but the user quota is {int(user_quota_mb)} MB "
                    f"(currently {_mb(user_used):.2f} MB used)."
                ),
            )


def _store_workspace_secret_fields(workspace: Workspace, updates: dict[str, Any] | None = None) -> None:
    incoming = updates if updates is not None else workspace.model_dump()
    if "webhook_token" in incoming:
        value = incoming.get("webhook_token")
        if isinstance(value, str):
            value = value.strip()
        value = value or None
        workspace.webhook_token_enc = encrypt(value) if value else None
        workspace.webhook_token = None


def _seed_db_from_json():
    registry_path = Path(WORKSPACE_REGISTRY_PATH)
    if not registry_path.exists():
        return

    with Session(engine) as session:
        # Only seed if DB is empty
        if session.exec(select(Workspace)).first():
            return

        log.info("Seeding DB from %s", registry_path)
        try:
            data = json.loads(registry_path.read_text())
            workspaces_data = data.get("workspaces", []) if isinstance(data, dict) else data
            for ws_data in workspaces_data:
                ws = Workspace(**ws_data)
                _store_workspace_secret_fields(ws)
                session.add(ws)
            session.commit()
            log.info("Successfully seeded %d workspaces", len(workspaces_data))
        except Exception as exc:
            log.error("Failed to seed DB: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Resolve runtime config from Identity service
    from services.config import resolve_runtime_config
    await resolve_runtime_config()

    # Pre-cache root path and timezone configuration
    global WORKSPACE_ROOT, _CONFIG_TZ_CACHE
    try:
        val = await _get_workspace_root_async()
        WORKSPACE_ROOT = val
        tz = await _get_config_timezone_async()
        _CONFIG_TZ_CACHE["tz"] = tz
        _CONFIG_TZ_CACHE["ts"] = time.time()
    except Exception as e:
        log.warning(f"Failed to cache runtime configuration on startup: {e}")

    # Startup logic
    init_db()

    # Handle dubious ownership in mounted volumes
    try:
        import subprocess
        subprocess.run(["git", "--version"], capture_output=True, check=True) # Basic check
        subprocess.run(["git", "config", "--global", "--add", "safe.directory", "*"], check=True, env={**os.environ, "HOME": "/home/raven"})
        log.info("Added '*' to git safe.directory")
    except Exception as e:
        log.warning(f"Failed to set git safe.directory: {e}")

    _seed_db_from_json()

    with Session(engine) as session:
        pending = session.exec(select(Workspace).where(Workspace.webhook_token.isnot(None))).all()
        migrated = 0
        for workspace in pending:
            if workspace.webhook_token_enc:
                continue
            _store_workspace_secret_fields(workspace)
            session.add(workspace)
            migrated += 1
        if migrated:
            session.commit()
            log.info("Migrated %d workspace webhook secrets to encrypted storage", migrated)

    log.info("Workspace Runtime service ready.")

    # Report the workspace shell toolchain (which CLI binaries exist + versions)
    # to the RAG service so missions always know what the wsbox shell can run.
    # Runs HERE because the wsbox sandbox reuses this image; probing the
    # execution service instead advertised binaries that do not exist in the
    # shell (e.g. pdflatex/tshark), causing exit-127 command failures.
    # Best-effort and non-blocking: a failed probe/sync only logs a warning.
    try:
        from services.execution.toolchain import sync_toolchain_to_rag

        _toolchain_task = asyncio.create_task(sync_toolchain_to_rag())
    except Exception as _e:
        log.warning(f"Toolchain sync startup failed (non-fatal): {_e}")
        _toolchain_task = None

    _sync_task = asyncio.create_task(periodic_sync_loop())

    yield

    # Shutdown logic
    _sync_task.cancel()
    with suppress(BaseException):
        await _sync_task
    if _toolchain_task is not None:
        _toolchain_task.cancel()
        # CancelledError is a BaseException: suppress(Exception) let a
        # shutdown during the startup sync skip the rest of this cleanup.
        with suppress(BaseException):
            await _toolchain_task
    with suppress(Exception):
        await _shutdown_identity_loop()
    with suppress(Exception):
        from services.common.http import close_client
        await close_client()
    log.info("Workspace Runtime service shutting down.")

app = FastAPI(title="Jarvis Workspace Runtime", version="1.0.0", lifespan=lifespan)

app.add_middleware(_RedactSecretsMiddleware)
app.add_middleware(_RequestTracingMiddleware)
app.include_router(info_router)


def _workspace_access_policy(entry: dict[str, Any]) -> str:
    policy = str(entry.get("access_policy") or "authenticated").strip().lower()
    if policy not in {"authenticated", "admin_only"}:
        raise HTTPException(status_code=500, detail=f"Unsupported workspace access_policy: {policy}")
    return policy


# Dedicated event loop + aiohttp session for synchronous identity resolution.
# FastAPI runs endpoint handlers in a threadpool; calling async HTTP there
# requires its own loop. A single long-lived loop (run in a daemon thread)
# with one session avoids the "Event loop is closed" errors that occur when
# creating/closing a loop per call.
_IDENTITY_LOOP: asyncio.AbstractEventLoop | None = None
_IDENTITY_SESSION: aiohttp.ClientSession | None = None
_IDENTITY_LOCK = threading.Lock()


async def _ensure_identity_session() -> aiohttp.ClientSession:
    global _IDENTITY_SESSION
    if _IDENTITY_SESSION is None or _IDENTITY_SESSION.closed:
        # Created inside the loop thread so it binds to _IDENTITY_LOOP
        # (creating aiohttp.ClientSession() from a worker thread with no
        # running loop raises "RuntimeError: no running event loop").
        _IDENTITY_SESSION = aiohttp.ClientSession()
    return _IDENTITY_SESSION


def _get_identity_loop() -> asyncio.AbstractEventLoop:
    global _IDENTITY_LOOP
    with _IDENTITY_LOCK:
        if _IDENTITY_LOOP is None or _IDENTITY_LOOP.is_closed():
            _IDENTITY_LOOP = asyncio.new_event_loop()

            def _run() -> None:
                asyncio.set_event_loop(_IDENTITY_LOOP)
                _IDENTITY_LOOP.run_forever()

            threading.Thread(target=_run, daemon=True).start()
            # Give the loop thread a moment to start.
            _IDENTITY_LOOP.call_soon_threadsafe(lambda: None)
        return _IDENTITY_LOOP


async def _shutdown_identity_loop() -> None:
    global _IDENTITY_LOOP, _IDENTITY_SESSION
    with _IDENTITY_LOCK:
        loop = _IDENTITY_LOOP
        session = _IDENTITY_SESSION
        _IDENTITY_LOOP = None
        _IDENTITY_SESSION = None

    if loop is not None and not loop.is_closed():
        if session is not None and not session.closed:
            try:
                future = asyncio.run_coroutine_threadsafe(session.close(), loop)
                future.result(timeout=5.0)
            except Exception as e:
                log.debug("Error closing identity session on shutdown: %s", e)
        try:
            loop.call_soon_threadsafe(loop.stop)
        except Exception as e:
            log.debug("Error stopping identity loop on shutdown: %s", e)


def _resolve_identity_context(ref: WorkspaceRef) -> dict[str, Any] | None:
    if ref.user_context:
        return ref.user_context

    payload = {}
    if ref.rag_user == "household":
        # The household is not a person: identity answers it as an explicit
        # non-person identity and refuses it as a user name (401), which made
        # every household listing a 500, and with it a household chat that
        # sounded like a coding request.
        payload["household"] = True
    elif ref.rag_user:
        payload["rag_user"] = ref.rag_user
    if ref.voice_id:
        payload["voice_id"] = ref.voice_id
    if ref.device_id:
        payload["device_id"] = ref.device_id
    if not payload:
        return None

    loop = _get_identity_loop()
    session = asyncio.run_coroutine_threadsafe(_ensure_identity_session(), loop).result(timeout=30.0)
    future = asyncio.run_coroutine_threadsafe(
        _http_post_async(
            f"{IDENTITY_SVC_URL}/api/resolve",
            json=payload,
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=45.0,
            session=session,
        ),
        loop,
    )
    try:
        data = future.result(timeout=60.0)
    except aiohttp.ClientError as exc:
        raise HTTPException(status_code=503, detail=f"Identity service unreachable: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Identity resolution failed: {exc}") from exc

    if not isinstance(data, dict):
        raise HTTPException(status_code=500, detail="Identity resolution returned invalid response")

    user = str(data.get("user") or "").strip()
    if not user:
        raise HTTPException(status_code=500, detail="Identity resolution did not return a user")
    return data


async def _http_post_async(url: str, **kwargs) -> Any:
    """Async HTTP POST helper using aiohttp.

    If ``session`` is provided it is used directly (so callers can bind the
    request to a specific event loop); otherwise the shared ``get_client()``
    session is used.
    """
    timeout = kwargs.pop("timeout", 30.0)
    session = kwargs.pop("session", None)
    if session is not None:
        resp = await session.post(url, timeout=aiohttp.ClientTimeout(total=timeout), **kwargs)
    else:
        async with get_client() as client:
            resp = await client.post(url, timeout=aiohttp.ClientTimeout(total=timeout), **kwargs)
    if resp.status != 200:
        text = await resp.text()
        raise HTTPException(status_code=resp.status, detail=f"Request failed: {text}")
    return await resp.json()


def _is_within(target: Path, root: Path) -> bool:
    try:
        target.relative_to(root)
    except (ValueError, RuntimeError):
        return False
    return True


def resolve_safe_path(base: Path, relative: str, must_exist: bool = True) -> Path:
    """
    Resolves a path against ``base`` and refuses anything that escapes it.

    ``base`` is the caller's own workspace directory (or the workspace root for
    the few callers that resolve a workspace's ``local_path``). An absolute path
    is accepted only when it lies under that same ``base``: models echo back the
    ``resolved_path`` of their own workspace, which always does. Checking an
    absolute path against the workspace *root* instead let one user name
    another user's files (``/workspaces/users/<other>/...``) and read or
    overwrite them.
    """
    try:
        if os.path.isabs(relative):
            target = Path(relative).resolve()
            allowed = {base, base.resolve()}
            if not any(_is_within(target, root) for root in allowed):
                log.warning(f"SECURITY ALERT: Absolute path outside the workspace blocked! Base='{base}', Path='{relative}'")
                raise HTTPException(status_code=403, detail="Forbidden: Path outside this workspace") from None
            if must_exist and not target.exists():
                raise HTTPException(status_code=404, detail=f"Path not found: {relative}")
            return target

        # User workspace: join with base and check for path escapes
        target = (base / relative).resolve()

        # Ensure the resolved path is within the base directory
        try:
            target.relative_to(base)
        except (ValueError, RuntimeError):
            log.warning(f"SECURITY ALERT: Path traversal attempt blocked! Base='{base}', Relative='{relative}'")
            raise HTTPException(status_code=403, detail="Forbidden: Path traversal detected") from None

        # Existence check if required
        if must_exist and not target.exists():
            raise HTTPException(status_code=404, detail=f"Path not found: {relative}")

        return target
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Unexpected error resolving path: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to resolve path: {relative}") from None


def _strip_workspace_path_prefix(relative_path: str, workspace: dict[str, Any]) -> str:
    """Normalize a model-supplied relative path.

    Models (especially smaller ones) sometimes copy ``local_path`` /
    ``resolved_path`` from workspace metadata and use it as a ``relative_path``
    (e.g. ``users/default/<id>/main.py`` or even just ``users/default/<id>``).
    Stripping that redundant prefix resolves the file at the correct location
    instead of producing a doubled 'Path not found' error.
    """
    if not relative_path:
        return relative_path
    norm = os.path.normpath(str(relative_path)).replace("\\", "/").strip()
    if norm in (".", "/"):
        return ""
    for key in ("resolved_path", "local_path"):
        base = workspace.get(key)
        if not base:
            continue
        base_norm = os.path.normpath(str(base)).replace("\\", "/").strip()
        if not base_norm or base_norm in (".", "/"):
            continue
        if norm == base_norm:
            return ""
        if norm.startswith(base_norm + "/"):
            return norm[len(base_norm) + 1:].strip("/")
    return relative_path


WORKSPACE_CLONING_IN_PROGRESS: set[str] = set()
WORKSPACE_CLONING_MUTEX = threading.Lock()

def _restore_recovery_backup(resolved_path: Path, backup_path: Path | None) -> None:
    """Put the files a failed recovery moved aside back where they were."""
    if backup_path is None or not backup_path.exists():
        return
    try:
        if resolved_path.exists():
            shutil.rmtree(resolved_path)
        backup_path.rename(resolved_path)
        log.warning(f"Recovery clone failed; restored the original files of {resolved_path}")
    except OSError as e:
        log.error(f"Recovery clone failed and the files in {backup_path} could not be restored: {e}")


def _ensure_workspace_recovered(workspace: dict[str, Any]) -> None:
    ws_id = workspace.get("id")
    if not ws_id:
        return

    repo_url = str(workspace.get("repo_url") or "").strip()
    if not repo_url:
        return

    resolved_path = Path(workspace["resolved_path"])
    if (resolved_path / ".git").is_dir():
        return

    with WORKSPACE_CLONING_MUTEX:
        if ws_id in WORKSPACE_CLONING_IN_PROGRESS:
            lock = get_workspace_lock(ws_id)
            lock.acquire()
            lock.release()
            return
        WORKSPACE_CLONING_IN_PROGRESS.add(ws_id)

    try:
        lock = get_workspace_lock(ws_id)
        with lock:
            if (resolved_path / ".git").is_dir():
                return

            log.warning(f"Git repository missing on disk for workspace '{ws_id}' at {resolved_path}. Re-cloning for auto-recovery.")
            try:
                branch_name = str(workspace.get("default_branch") or "main").strip()
                clone_args = ["git", "clone", "--single-branch"]
                if branch_name:
                    clone_args.extend(["--branch", branch_name])
                clone_args.extend([repo_url, str(resolved_path)])

                backup_path: Path | None = None
                if any(resolved_path.iterdir()):
                    backup_path = Path(str(resolved_path) + f"-backup-{int(time.time_ns())}")
                    log.info(f"Workspace path not empty during recovery. Backing up to {backup_path}")
                    resolved_path.rename(backup_path)
                    resolved_path.mkdir(parents=True, exist_ok=True)

                identity = workspace.get("resolved_identity") or {}
                result = _run_git_with_optional_askpass(
                    resolved_path.parent,
                    clone_args,
                    identity=identity,
                    remote_url=repo_url,
                    timeout_seconds=60
                )
                if result.get("returncode") != 0:
                    # The helper reports failure in its result, it does not
                    # raise. Recovery used to log success here regardless and
                    # leave the workspace empty, with the user's files parked
                    # in a -backup- directory, and try again on every request.
                    _restore_recovery_backup(resolved_path, backup_path)
                    stderr = str(result.get("stderr") or "").strip()[-500:]
                    raise HTTPException(
                        status_code=502,
                        detail=(
                            "Workspace repository was missing and the recovery clone failed "
                            f"(exit {result.get('returncode')}): {stderr or 'no output'}"
                        ),
                    )
                log.info(f"Auto-recovery successful: cloned {repo_url} into {resolved_path}")
            except HTTPException:
                raise
            except Exception as recovery_err:
                log.error(f"Auto-recovery failed to clone repository {repo_url}: {recovery_err}")
                raise HTTPException(
                    status_code=500,
                    detail=f"Workspace repository was missing and auto-recovery clone failed: {recovery_err}"
                ) from recovery_err
    finally:
        with WORKSPACE_CLONING_MUTEX:
            WORKSPACE_CLONING_IN_PROGRESS.discard(ws_id)


def _resolve_workspace(ref: WorkspaceRef, check_recovery: bool = False) -> dict[str, Any]:
    registry = _load_registry()
    identity = _resolve_identity_context(ref)
    resolved_user = identity["user"] if identity else None
    is_admin = bool(identity and identity.get("is_admin"))
    match = None

    if ref.workspace_id:
        match = next((item for item in registry if item.get("id") == ref.workspace_id), None)
        if match is None:
            norm_id = _normalize_workspace_slug(ref.workspace_id)
            match = next((item for item in registry if item.get("id") == norm_id or _normalize_workspace_slug(str(item.get("display_name", ""))) == norm_id), None)
    elif ref.local_path:
        match = next(
            (item for item in registry if item.get("local_path") == ref.local_path),
            None
        )
        if match is None:
            # Unknown local paths must not silently resolve to the shared
            # workspace root with full write capabilities.
            if not is_admin:
                raise HTTPException(status_code=403, detail="Unknown workspace local_path (admin identity required for ad-hoc access)")
            match = {"id": "ad_hoc", "display_name": "Ad Hoc Workspace"}
    else:
        raise HTTPException(status_code=400, detail="workspace_id or local_path is required")

    if match is None:
        raise HTTPException(status_code=404, detail="Workspace not found")

    access_policy = _workspace_access_policy(match)
    if access_policy == "authenticated" and not resolved_user:
        raise HTTPException(status_code=400, detail="User context is required for this workspace")
    if access_policy == "admin_only" and not is_admin:
        raise HTTPException(status_code=403, detail=f"Workspace '{match.get('id')}' requires an admin identity")
    owner_user = str(match.get("owner_user") or "").strip()

    is_default_shared = owner_user == "default"
    if owner_user and not is_admin and owner_user != resolved_user and not is_default_shared:
        raise HTTPException(status_code=404, detail="Workspace not found")

    effective_path = str(match.get("local_path", ""))
    resolved_path = resolve_safe_path(get_workspace_root(), effective_path, must_exist=False)
    try:
        os.makedirs(str(resolved_path), exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create workspace directory {resolved_path}: {exc}") from None
    if not resolved_path.is_dir():
        raise HTTPException(status_code=400, detail=f"Workspace path is not a directory: {effective_path}")

    workspace: dict[str, Any] = dict(match)
    workspace["resolved_path"] = str(resolved_path)
    workspace["scope"] = str(workspace.get("scope") or "user")
    workspace["access_policy"] = access_policy

    if is_default_shared and not is_admin and owner_user != resolved_user:
        workspace["capabilities"] = ["read", "git_status"]
    else:
        workspace["capabilities"] = _workspace_capabilities(workspace)

    if resolved_user:
        workspace["resolved_user"] = resolved_user
    if identity:
        workspace["resolved_identity"] = identity
    workspace["is_new"] = not bool(workspace.get("repo_url"))
    workspace["has_repo"] = bool(workspace.get("repo_url"))
    workspace["needs_repo"] = workspace["is_new"]
    if check_recovery:
        _ensure_workspace_recovered(workspace)
    return workspace


def _resolve_workspace_for_bootstrap(ref: WorkspaceBootstrapRequest) -> dict[str, Any]:
    registry = _load_registry()
    identity = _resolve_identity_context(ref)
    resolved_user = identity["user"] if identity else None
    is_admin = bool(identity and identity.get("is_admin"))
    match = None

    if ref.workspace_id:
        match = next((item for item in registry if item.get("id") == ref.workspace_id), None)
        if match is None:
            norm_id = _normalize_workspace_slug(ref.workspace_id)
            match = next((item for item in registry if item.get("id") == norm_id or _normalize_workspace_slug(str(item.get("display_name", ""))) == norm_id), None)
    elif ref.local_path:
        match = next((item for item in registry if item.get("local_path") == ref.local_path), None)
        if match is None:
            # Same rule as _resolve_workspace: no silent root-level ad-hoc access.
            if not is_admin:
                raise HTTPException(status_code=403, detail="Unknown workspace local_path (admin identity required for ad-hoc access)")
            match = {"id": "ad_hoc", "display_name": "Ad Hoc Workspace"}
    else:
        raise HTTPException(status_code=400, detail="workspace_id or local_path is required")

    if match is None:
        if not ref.create_if_missing:
            raise HTTPException(status_code=404, detail="Workspace not found")
        if not resolved_user:
            raise HTTPException(status_code=400, detail="User context is required to create a workspace")
        repo_url = str(ref.repo_url or "").strip()
        if not repo_url:
            raise HTTPException(status_code=400, detail="repo_url is required to create a workspace")

        # Determine scope: system workspaces require admin
        scope = "system" if is_admin else "user"

        workspace_id = _derive_workspace_id(ref.workspace_id, resolved_user, repo_url)

        # Reserved name validation
        slug = _normalize_workspace_slug(workspace_id)
        if slug in RESERVED_WORKSPACE_NAMES:
            raise HTTPException(status_code=400, detail=f"Workspace ID '{workspace_id}' is reserved. Cannot use: {', '.join(sorted(RESERVED_WORKSPACE_NAMES))}")

        owner_user = resolved_user if scope == "user" else "system"
        local_path = str(ref.local_path or _derive_workspace_container_path(workspace_id, scope, owner_user)).strip()
        match = {
            "id": workspace_id,
            "display_name": str(ref.display_name or workspace_id).strip(),
            "access_policy": "authenticated",
            "local_path": local_path,
            "repo_url": repo_url,
            "git_remote": str(ref.remote or "origin").strip(),
            "default_branch": str(ref.branch or "main").strip(),
            "sync_mode": "local_git_authoritative",
            "scope": scope,
            "owner_user": owner_user,
        }
        with Session(engine) as session:
            existing = session.get(Workspace, workspace_id)
            if existing:
                raise HTTPException(status_code=409, detail=f"Workspace {workspace_id} already exists")
            session.add(Workspace(
                id=workspace_id,
                display_name=str(match.get("display_name", workspace_id)),
                access_policy=str(match.get("access_policy", "authenticated")),
                local_path=match.get("local_path"),
                # Without these the new row said has_repo=false from its first
                # read on, and recovery never knew which repository to clone.
                repo_url=match.get("repo_url"),
                git_remote=match.get("git_remote"),
                default_branch=match.get("default_branch"),
                sync_mode=match.get("sync_mode"),
                scope=match.get("scope", "user"),
                owner_user=match.get("owner_user"),
            ))
            session.commit()

    access_policy = _workspace_access_policy(match)
    if access_policy == "authenticated" and not resolved_user:
        raise HTTPException(status_code=400, detail="User context is required for this workspace")
    if access_policy == "admin_only" and not is_admin:
        raise HTTPException(status_code=403, detail=f"Workspace '{match.get('id')}' requires an admin identity")
    owner_user = str(match.get("owner_user") or "").strip()
    if owner_user and not is_admin and owner_user != resolved_user:
        raise HTTPException(status_code=404, detail="Workspace not found")

    # local_path is the only user-facing path field
    effective_path = str(match.get("local_path", ""))
    resolved_path = resolve_safe_path(get_workspace_root(), effective_path, must_exist=False)
    workspace = dict(match)
    workspace["resolved_path"] = str(resolved_path)
    workspace["exists"] = resolved_path.exists()
    workspace["scope"] = str(workspace.get("scope") or "user")
    workspace["access_policy"] = access_policy
    workspace["capabilities"] = _workspace_capabilities(workspace)
    if resolved_user:
        workspace["resolved_user"] = resolved_user
    if identity:
        workspace["resolved_identity"] = identity
    workspace["is_new"] = not bool(workspace.get("repo_url"))
    workspace["has_repo"] = bool(workspace.get("repo_url"))
    workspace["needs_repo"] = workspace["is_new"]
    return workspace


def _normalize_workspace_slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return cleaned or "workspace"


RESERVED_WORKSPACE_NAMES = {"users", "workspaces", "system"}


def _derive_repo_name(repo_url: str) -> str:
    parsed = urlparse(repo_url)
    path = parsed.path if parsed.scheme else repo_url
    candidate = path.rstrip("/").split("/")[-1].split(":")[-1]
    if candidate.endswith(".git"):
        candidate = candidate[:-4]
    return _normalize_workspace_slug(candidate)


def _derive_workspace_id(requested_id: str | None, resolved_user: str, repo_url: str) -> str:
    if requested_id and requested_id.strip():
        return requested_id.strip()
    return f"{_normalize_workspace_slug(resolved_user)}-{_derive_repo_name(repo_url)}"


def _derive_workspace_container_path(workspace_id: str, scope: str = "user", owner_user: str | None = None) -> str:
    """Derive the container mount path based on scope.

    System workspaces: system/{workspace_id}
    User workspaces: users/{owner_user}/{workspace_id}
    """
    ws_slug = _normalize_workspace_slug(workspace_id)
    if scope == "system":
        return f"system/{ws_slug}"
    user_slug = _normalize_workspace_slug(owner_user or "default")
    return f"users/{user_slug}/{ws_slug}"


def _workspace_capabilities(workspace: dict[str, Any]) -> list[str]:
    raw = workspace.get("capabilities")
    if isinstance(raw, list) and raw:
        return [str(item).strip() for item in raw if str(item).strip()]
    scope = str(workspace.get("scope") or "user").strip().lower()
    if scope == "system":
        return ["read", "git_status", "git_diff"]
    return ["read", "write", "git_status", "git_diff", "git_write", "pytest"]


def _require_workspace_capability(workspace: dict[str, Any], capability: str) -> None:
    identity = workspace.get("resolved_identity") or {}
    if identity.get("is_admin"):
        return
    capabilities = _workspace_capabilities(workspace)
    if capability not in capabilities:
        raise HTTPException(
            status_code=403,
            detail=f"Workspace '{workspace.get('id')}' does not allow capability '{capability}'",
        )


# Removed redundant _safe_file_path and _safe_target_path in favor of resolve_safe_path


def _list_workspace_entries(
    workspace_path: Path,
    relative_path: str,
    recursive: bool,
    max_depth: int,
    max_entries: int,
    include_dirs: bool,
) -> tuple[Path, list[dict[str, Any]], bool]:
    root = resolve_safe_path(workspace_path, relative_path)
    if not root.exists():
        raise HTTPException(status_code=404, detail=f"Path not found: {relative_path}")
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"Path is not a directory: {relative_path}")

    entries: list[dict[str, Any]] = []
    truncated = False

    def walk(current: Path, depth: int) -> None:
        nonlocal truncated
        if truncated:
            return
        if recursive and depth > max_depth:
            return

        for child in sorted(current.iterdir(), key=lambda item: item.name.lower()):
            try:
                child.relative_to(workspace_path)
            except (ValueError, RuntimeError):
                raise HTTPException(status_code=403, detail="Forbidden: Path traversal") from None

            rel_path = child.relative_to(workspace_path).as_posix()
            is_dir = child.is_dir()
            # Skip VCS metadata: the workspace's own .git tree (objects, hooks,
            # refs) can hold thousands of entries that flood the max_entries cap
            # before the user's real files are reached.
            if is_dir and child.name == ".git":
                continue
            # Persisted fetched sources are internal citation evidence, never a
            # deliverable. Direct reads by path still work; listings omit them.
            if is_dir and child.name == ".sources":
                continue
            if include_dirs or not is_dir:
                is_file = child.is_file()
                about = child.stat() if is_file else None
                entries.append(
                    {
                        "path": rel_path,
                        "name": child.name,
                        "is_dir": is_dir,
                        "size": about.st_size if about else None,
                        "mtime": about.st_mtime if about else None,
                    }
                )
                if len(entries) >= max_entries:
                    truncated = True
                    return

            # A link to a folder is shown but not walked into: it may lead back to where we are.
            if recursive and is_dir and depth < max_depth and not child.is_symlink():
                walk(child, depth + 1)
                if truncated:
                    return

    walk(root, 0)
    return root, entries, truncated


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _run_command(
    workspace_path: Path,
    args: list[str],
    timeout_seconds: int = 30,
    env_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    proc = subprocess.run(
        args,
        cwd=workspace_path,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_seconds,
        check=False,
    )
    return {
        "args": args,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _run_lint_for_file(workspace_path: Path, relative_path: str) -> dict[str, Any]:
    target = resolve_safe_path(workspace_path, relative_path)
    if not target.is_file():
        raise HTTPException(status_code=400, detail=f"Path is not a file: {relative_path}")

    ext = target.suffix.lower()
    results: list[dict[str, Any]] = []
    passed = True

    def _lint(cmd: list[str]) -> tuple[int, str]:
        try:
            result = _run_command(workspace_path, cmd, timeout_seconds=30)
        except FileNotFoundError:
            # subprocess.run raises when the binary is absent, which is a
            # deployment condition (the linter is not installed) rather than a
            # problem with the file. Let it escape and the caller sees an opaque
            # 500, _record_verification_failure is never called, and the
            # quarantine counter - the mechanism meant to stop a model retrying
            # the same bad write - never advances.
            return _LINTER_MISSING_RC, f"linter not installed on this deployment: {cmd[0]}"
        except subprocess.TimeoutExpired:
            return _LINTER_TIMEOUT_RC, f"linter timed out after 30s: {cmd[0]}"
        output = result["stdout"].strip() or result["stderr"].strip()
        return result["returncode"], output

    if ext == ".py":
        rc, output = _lint(["ruff", "check", str(target)])
        results.append({"tool": "ruff", "returncode": rc, "output": output})
        passed = passed and rc == 0
    elif ext in {".js", ".ts", ".jsx", ".tsx", ".mjs"}:
        rc, output = _lint(["eslint", str(target)])
        results.append({"tool": "eslint", "returncode": rc, "output": output})
        passed = passed and rc == 0
    elif ext == ".json":
        rc, output = _lint(["python3", "-m", "json.tool", str(target)])
        results.append({"tool": "json.tool", "returncode": rc, "output": output})
        passed = passed and rc == 0
    elif ext in {".yaml", ".yml"}:
        rc, output = _lint(["yamllint", "-d", "relaxed", str(target)])
        results.append({"tool": "yamllint", "returncode": rc, "output": output})
        passed = passed and rc == 0
    else:
        results.append({"tool": "none", "returncode": 0, "output": f"No linter configured for {ext or '[no extension]'}"})

    return {
        "path": relative_path,
        "passed": passed,
        "results": results,
    }


def _sanitize_targets(targets: list[str]) -> list[str]:
    cleaned = []
    for value in targets:
        if not value:
            continue
        target = str(value).strip()
        if target.startswith("-"):
            raise HTTPException(status_code=400, detail=f"Unsupported pytest argument: {target}")
        normalized = Path(target)
        if normalized.is_absolute():
            raise HTTPException(status_code=400, detail=f"Absolute pytest target not allowed: {target}")
        if ".." in normalized.parts:
            raise HTTPException(status_code=400, detail=f"Parent traversal not allowed in pytest target: {target}")
        cleaned.append(target)
    return cleaned


def _derive_git_author(identity: dict[str, Any], author_name: str | None, author_email: str | None) -> tuple[str, str]:
    name = (author_name or identity.get("user") or "sharedllm").strip()
    email = (author_email or "").strip()
    if email:
        return name, email

    github_user = str(identity.get("github_user") or "").strip()
    gitlab_user = str(identity.get("gitlab_user") or "").strip()
    resolved_user = str(identity.get("user") or "sharedllm").strip()
    if github_user:
        return name, f"{github_user}@users.noreply.github.com"
    if gitlab_user:
        return name, f"{gitlab_user}@users.noreply.gitlab.local"
    return name, f"{resolved_user}@sharedllm.local"


def _validate_branch_name(branch_name: str) -> str:
    branch = branch_name.strip()
    if not branch:
        raise HTTPException(status_code=400, detail="branch_name is required")
    result = subprocess.run(
        ["git", "check-ref-format", "--branch", branch],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise HTTPException(status_code=400, detail=f"Invalid branch name: {branch}")
    return branch


def _protected_branch_patterns(identity: dict[str, Any]) -> list[str]:
    raw_patterns = identity.get("forbidden_branches", DEFAULT_PROTECTED_BRANCH_PATTERNS)
    if isinstance(raw_patterns, str):
        patterns = [part.strip() for part in raw_patterns.split(",") if part.strip()]
    elif isinstance(raw_patterns, list):
        patterns = [str(part).strip() for part in raw_patterns if str(part).strip()]
    else:
        patterns = []
    return patterns or DEFAULT_PROTECTED_BRANCH_PATTERNS


def _is_protected_branch(branch_name: str, identity: dict[str, Any]) -> bool:
    branch = str(branch_name or "").strip()
    if not branch:
        return False
    return any(fnmatch.fnmatch(branch, pattern) for pattern in _protected_branch_patterns(identity))


def _slugify_branch_component(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value or "").strip().lower()).strip("-./")
    return cleaned or "change"


def _build_review_metadata(
    workspace: dict[str, Any],
    relative_path: str,
    commit_message: str,
    branch_name: str,
    commit_result: dict[str, Any],
    lint_results: list[dict[str, Any]],
    pytest_result: dict[str, Any] | None,
    push_result: dict[str, Any] | None,
) -> dict[str, Any]:
    base_branch = str(workspace.get("default_branch") or "main").strip() or "main"
    changed_files: list[str] = [relative_path] + [
        str(item.get("path"))
        for item in lint_results
        if item.get("path") and item.get("path") != relative_path
    ]
    unique_changed_files = list(dict.fromkeys(changed_files))
    lint_summary = [
        {
            "path": item.get("path"),
            "passed": bool(item.get("passed")),
            "tools": [result.get("tool") for result in item.get("results", [])],
        }
        for item in lint_results
    ]
    pytest_summary = None
    if pytest_result:
        pytest_summary = {
            "passed": bool(pytest_result.get("passed")),
            "targets": pytest_result.get("command", [])[3:],
        }

    summary_lines = [
        f"- Workspace: {workspace.get('id')}",
        f"- Branch: {branch_name}",
        f"- Commit: {commit_result.get('commit') or 'pending'}",
        f"- Changed files: {', '.join(unique_changed_files) if unique_changed_files else 'none'}",
        "- Verification:",
    ]
    for item in lint_summary:
        tools_list: list[str] = item.get("tools") or []  # type: ignore[assignment]
        tools = ", ".join(tools_list) or "none"
        summary_lines.append(
            f"  - Lint {item['path']}: {'PASS' if item['passed'] else 'FAIL'} via {tools}"
        )
    if pytest_summary:
        targets_list: list[str] = pytest_summary.get("targets") or []  # type: ignore[assignment]
        targets = ", ".join(targets_list) or "(full suite)"
        summary_lines.append(
            f"  - Pytest: {'PASS' if pytest_summary['passed'] else 'FAIL'} on {targets}"
        )
    else:
        summary_lines.append("  - Pytest: not run")
    summary_lines.extend(
        [
            "",
            "## Reviewer Checklist",
            "- Confirm the branch targets the correct protected base branch.",
            "- Review the diff for unintended side effects.",
            "- Confirm lint and test coverage are adequate for the touched files.",
        ]
    )

    return {
        "title": commit_message.strip() or (commit_result.get("commit") or "Raven change set"),
        "head": branch_name,
        "base": base_branch,
        "draft": False,
        "summary": {
            "workspace_id": workspace.get("id"),
            "branch": branch_name,
            "base_branch": base_branch,
            "commit": commit_result.get("commit"),
            "changed_files": unique_changed_files,
            "lint": lint_summary,
            "pytest": pytest_summary,
            "pushed": bool(push_result),
            "remote": push_result.get("remote") if push_result else None,
        },
        "body": "\n".join(summary_lines),
    }


def _git_remote_url(workspace_path: Path, remote_name: str) -> str:
    log.info(f"Resolving git remote URL for '{remote_name}' in {workspace_path}")
    result = _run_command(workspace_path, ["git", "config", "--get", f"remote.{remote_name}.url"])
    if result["returncode"] != 0:
        log.warning(f"Git remote lookup failed for '{remote_name}': {result['stderr']}")
        raise HTTPException(status_code=400, detail=f"Git remote '{remote_name}' is not configured")
    remote_url = result["stdout"].strip()
    if not remote_url:
        raise HTTPException(status_code=400, detail=f"Git remote '{remote_name}' is empty")
    return remote_url


def _git_webhook_pull_remote(remote_url: str, remote_name: str) -> str:
    value = str(remote_url or "").strip()
    if not value:
        return remote_name

    ssh_match = re.match(r"^git@([^:]+):(.+)$", value)
    if ssh_match:
        host, path = ssh_match.groups()
        return f"https://{host}/{path}"

    parsed = urlparse(value)
    if parsed.scheme == "ssh" and parsed.hostname and parsed.username == "git":
        path = (parsed.path or "").lstrip("/")
        if path:
            return f"https://{parsed.hostname}/{path}"

    return value


def _workspace_provider_binding(workspace: dict[str, Any], identity: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    provider_kind = str(workspace.get("provider_kind") or "").strip().lower()
    nextcloud_path = str(workspace.get("nextcloud_path") or "").strip()
    if not provider_kind and nextcloud_path:
        provider_kind = "nextcloud"

    if provider_kind == "nextcloud":
        url = str(identity.get("nextcloud_url") or "").strip()
        username = str(identity.get("nextcloud_user") or "").strip()
        password = str(identity.get("nextcloud_pass") or "").strip()
        if not (url and username and password):
            raise HTTPException(status_code=400, detail="Resolved identity does not include Nextcloud credentials")
        if not nextcloud_path:
            raise HTTPException(status_code=400, detail="Workspace does not define a nextcloud_path")
        return (
            "nextcloud",
            {"url": url, "username": username, "password": password},
            nextcloud_path,
        )

    raise HTTPException(status_code=400, detail="Workspace does not define a supported provider binding")


def _provider_child_path(base_path: str, relative_path: str) -> str:
    clean_base = "/" + str(base_path).strip("/")
    clean_relative = str(relative_path).strip("/")
    return clean_base if not clean_relative else f"{clean_base}/{clean_relative}"


async def _storage_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        async with get_client() as client:
            resp = await client.post(
                f"{STORAGE_SVC_URL}{path}" if not path.startswith("http") else path,
                json=payload,
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=30.0),
            )
            if resp.status != 200:
                text = await resp.text()
                raise HTTPException(status_code=resp.status, detail=f"Storage request failed: {text}")
            data = await resp.json()
    except aiohttp.ClientError as exc:
        raise HTTPException(status_code=503, detail=f"Storage service unreachable: {exc}") from exc
    if data.get("status") != "SUCCESS":
        raise HTTPException(status_code=500, detail=f"Storage request failed: {data}")
    return data


def _git_https_credentials(identity: dict[str, Any], remote_url: str) -> tuple[str, str] | None:
    parsed = urlparse(remote_url)
    if parsed.scheme not in {"http", "https"}:
        return None

    remote_host = (parsed.hostname or "").lower()
    github_host = urlparse(str(identity.get("github_url") or "")).hostname or ""
    gitlab_host = urlparse(str(identity.get("gitlab_url") or "")).hostname or ""
    github_host = github_host.lower()
    gitlab_host = gitlab_host.lower()

    github_user = str(identity.get("github_user") or "").strip()
    github_token = str(identity.get("github_token") or "").strip()
    gitlab_user = str(identity.get("gitlab_user") or "").strip()
    gitlab_token = str(identity.get("gitlab_token") or "").strip()

    if github_token and ("github" in remote_host or (github_host and remote_host == github_host)):
        return (github_user or "x-access-token", github_token)
    if gitlab_token and ("gitlab" in remote_host or (gitlab_host and remote_host == gitlab_host)):
        return (gitlab_user or "oauth2", gitlab_token)
    return None


def _run_git_with_optional_askpass(
    workspace_path: Path,
    args: list[str],
    identity: dict[str, Any],
    remote_url: str,
    timeout_seconds: int = 60,
) -> dict[str, Any]:
    """Host-based git runner with credential injection.

    Used for SYSTEM-level git operations (workspace auto-recovery clones and
    provider sync), which run in this runtime container rather than the
    per-workspace sandbox. User-facing git (commit/push/...) is served from
    git_ops.py and runs inside the sandbox container.
    """
    credentials = _git_https_credentials(identity, remote_url)
    if not credentials:
        return _run_command(workspace_path, args, timeout_seconds=timeout_seconds)

    username, password = credentials
    with tempfile.NamedTemporaryFile("w", delete=False, prefix="sharedllm-git-askpass-", suffix=".sh") as askpass_file:
        askpass_path = askpass_file.name
        askpass_file.write("#!/bin/sh\n")
        askpass_file.write('case "$1" in\n')
        askpass_file.write('  *Username*) printf \'%s\\n\' "$SHAREDLLM_GIT_USERNAME" ;;\n')
        askpass_file.write('  *) printf \'%s\\n\' "$SHAREDLLM_GIT_PASSWORD" ;;\n')
        askpass_file.write("esac\n")
        askpass_file.flush()
    os.chmod(askpass_path, 0o700)
    try:
        return _run_command(
            workspace_path,
            args,
            timeout_seconds=timeout_seconds,
            env_overrides={
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ASKPASS": askpass_path,
                "SHAREDLLM_GIT_USERNAME": username,
                "SHAREDLLM_GIT_PASSWORD": password,
            },
        )
    finally:
        with suppress(FileNotFoundError):
            os.unlink(askpass_path)


START_TIME = time.time()

@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "workspace_runtime",
        "workspace_root": str(get_workspace_root()),
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "start_time": START_TIME
    }


@app.get("/workspaces")
def list_workspaces(
    rag_user: str | None = None,
    voice_id: str | None = None,
    device_id: str | None = None,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    ref = WorkspaceRef(rag_user=rag_user, voice_id=voice_id, device_id=device_id)
    identity = _resolve_identity_context(ref)
    resolved_user = identity["user"] if identity else None
    is_admin = bool(identity and identity.get("is_admin"))
    items = []
    for entry in _load_registry():
        item = dict(entry)
        access_policy = _workspace_access_policy(entry)
        owner_user = str(item.get("owner_user") or "").strip()
        is_default_shared = owner_user == "default"
        # Show workspace if: no owner, user is admin, user is owner, OR workspace is default-shared
        if owner_user and not is_admin and owner_user != resolved_user and not is_default_shared:
            continue
        if access_policy == "admin_only" and resolved_user and not is_admin:
            continue
        if access_policy in {"authenticated", "admin_only"} and not resolved_user:
            item["available"] = False
            item["resolved_path"] = None
            item["requires_user_context"] = True
            item["access_policy"] = access_policy
            item["is_new"] = not bool(item.get("repo_url"))
            item["has_repo"] = bool(item.get("repo_url"))
            item["needs_repo"] = item["is_new"]
            items.append(item)
            continue
        try:
            # local_path is the only user-facing path field (relative for users, absolute for system)
            effective_path = str(entry.get("local_path", "."))
            item["resolved_path"] = str(resolve_safe_path(get_workspace_root(), effective_path))
            item["available"] = True
        except HTTPException:
            item["resolved_path"] = None
            item["available"] = False
        item["scope"] = str(item.get("scope") or "user")
        item["access_policy"] = access_policy
        item["is_new"] = not bool(item.get("repo_url"))
        item["has_repo"] = bool(item.get("repo_url"))
        item["needs_repo"] = item["is_new"]
        # Default-shared workspaces get restricted capabilities for non-owners
        if is_default_shared and not is_admin and owner_user != resolved_user:
            item["capabilities"] = ["read", "git_status"]
        else:
            item["capabilities"] = _workspace_capabilities(item)
        if resolved_user:
            item["resolved_user"] = resolved_user
        if identity:
            item["resolved_identity"] = identity
        items.append(item)
    return {"status": "SUCCESS", "workspaces": items}


@app.get("/workspaces/internal/ids")
def list_workspace_ids_internal(x_internal_secret: str | None = Header(default=None)):
    """All workspace ids, unfiltered by user context.

    Internal-secret-gated: used by control-plane maintenance jobs (sandbox
    reaper) that must see every workspace regardless of ownership.
    """
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        ids = [row for row in session.exec(select(Workspace.id)).all()]
    return {"status": "SUCCESS", "ids": ids}


@app.post("/workspace/resolve")
def resolve_workspace(req: WorkspaceRef, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    # Re-fetch the raw DB model to access env_enc (public serializers
    # strip it for security). Trusted internal endpoint: attach the
    # DECRYPTED per-workspace env/secret map so the execution layer
    # can inject it into the sandbox. Public list endpoints only
    # receive masked key names (see _workspace_to_dict).
    _env_enc = ""
    try:
        with Session(engine) as session:
            ws_model = session.get(Workspace, workspace.get("id"))
            if ws_model and getattr(ws_model, "env_enc", None):
                _env_enc = decrypt(ws_model.env_enc) or ""
    except Exception as _e:
        log.warning(f"[workspace_runtime] resolve_workspace env decrypt failed: {_e}")
    _env = {}
    if _env_enc:
        try:
            _env = json.loads(_env_enc) if isinstance(_env_enc, str) else {}
        except Exception:
            _env = {}
    workspace["env"] = _env if isinstance(_env, dict) else {}
    return {"status": "SUCCESS", "workspace": workspace}


async def _create_github_repo(
    identity: dict[str, Any],
    repo_name: str,
    private: bool = True,
    description: str | None = None,
) -> str:
    """Create a new GitHub repository via the REST API using the resolved user token.

    Returns the HTTPS clone URL. Raises HTTPException with a clear message on any
    auth/creation failure so callers can surface it to the agent/user.
    """
    token = str(identity.get("github_token") or "").strip()
    if not token:
        raise HTTPException(
            status_code=400,
            detail="Cannot create GitHub repository: no github_token present in the identity context.",
        )
    github_url = str(identity.get("github_url") or "https://github.com").rstrip("/")
    api_base = "https://api.github.com" if "github.com" in github_url else f"{github_url}/api/v3"

    payload: dict[str, Any] = {"name": repo_name, "private": bool(private)}
    if description:
        payload["description"] = description
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    async with get_client() as client, client.post(f"{api_base}/user/repos", json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=60.0)) as resp:
        if resp.status not in (200, 201):
            text = await resp.text()
            raise HTTPException(
                status_code=400,
                detail=f"GitHub repository creation failed ({resp.status}): {text[:400]}",
            )
        data = await resp.json()
    clone_url = data.get("clone_url") or data.get("ssh_url")
    if not clone_url:
        raise HTTPException(status_code=500, detail="GitHub repository created but no clone URL was returned")
    return clone_url


@app.post("/workspaces/bootstrap")
def bootstrap_workspace(req: WorkspaceBootstrapRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace_for_bootstrap(req)
    _require_workspace_capability(workspace, "git_write")

    # Derive target path from local_path (relative for user workspaces, absolute for system)
    effective_path = str(workspace.get("local_path", "."))
    if effective_path == ".":
        repo_url = str(req.repo_url or workspace.get("repo_url") or "").strip()
        if repo_url:
            scope = workspace.get("scope", "user")
            owner_user = workspace.get("owner_user")
            effective_path = _derive_workspace_container_path(workspace["id"], scope, owner_user)
            workspace["local_path"] = effective_path
            resolved_path = resolve_safe_path(get_workspace_root(), effective_path, must_exist=False)
            workspace["resolved_path"] = str(resolved_path)
            with Session(engine) as session:
                ws = session.exec(select(Workspace).where(Workspace.id == workspace["id"])).first()
                if ws:
                    ws.local_path = effective_path
                    session.add(ws)
                    session.commit()
            target_path = Path(workspace["resolved_path"])
        else:
            target_path = Path(workspace["resolved_path"])
    else:
        target_path = Path(workspace["resolved_path"])

    parent_path = target_path.parent
    parent_path.mkdir(parents=True, exist_ok=True)

    if target_path.exists():
        if not target_path.is_dir():
            raise HTTPException(status_code=400, detail=f"Workspace path is not a directory: {target_path}")
        if (target_path / ".git").is_dir():
            remote_name = (req.remote or workspace.get("git_remote") or "origin").strip()
            remote_url = None
            try:
                remote_url = _git_remote_url(target_path, remote_name)
            except HTTPException:
                remote_url = None
            workspace["exists"] = True
            workspace["available"] = True
            return {
                "status": "SUCCESS",
                "workspace": workspace,
                "bootstrapped": False,
                "already_present": True,
                "remote": remote_name,
                "repo_url": remote_url,
            }
    # A non-empty directory without .git is moved aside only once there is a
    # repository to clone in its place. It used to be moved first, so a call
    # without repo_url failed with 400 after hiding the user's files.
    needs_backup = target_path.is_dir() and any(target_path.iterdir())

    repo_url = str(req.repo_url or workspace.get("repo_url") or "").strip()
    branch_name = str(req.branch or workspace.get("default_branch") or "main").strip()
    remote_name = (req.remote or workspace.get("git_remote") or "origin").strip()
    identity = workspace.get("resolved_identity") or {}

    created_repo = False
    if not repo_url and req.create_repo:
        repo_name = _normalize_workspace_slug(
            req.repo_name or _derive_repo_name(workspace.get("id", "")) or str(workspace.get("id"))
        )
        if not repo_name:
            raise HTTPException(status_code=400, detail="Workspace bootstrap requires a repo_url or a repo_name to create one")
        try:
            repo_url = asyncio.run(_create_github_repo(identity, repo_name, req.repo_private, req.repo_description))
        except HTTPException:
            raise
        except Exception as e:  # pragma: no cover - network/parse edge cases
            raise HTTPException(status_code=400, detail=f"GitHub repository creation failed: {e}") from None
        created_repo = True
        workspace["repo_url"] = repo_url
        with Session(engine) as session:
            ws = session.get(Workspace, workspace["id"])
            if ws:
                ws.repo_url = repo_url
                session.add(ws)
                session.commit()

    if not repo_url:
        raise HTTPException(status_code=400, detail="Workspace bootstrap requires a repo_url (or create_repo=true)")

    workspace["created_repo"] = created_repo
    workspace["is_new"] = not bool(workspace.get("repo_url"))

    clone_args = ["git", "clone"]
    if not created_repo:
        # Existing repos: clone only the requested branch. A freshly created (empty)
        # repo has no branches yet, so clone it plainly and let the agent push to create one.
        clone_args.append("--single-branch")
        if branch_name:
            clone_args.extend(["--branch", branch_name])
    clone_args.extend([repo_url, str(target_path)])

    backup_path: Path | None = None
    if needs_backup:
        backup_path = Path(str(target_path) + f"-backup-{int(time.time_ns())}")
        log.warning(f"Git repo is missing (.git folder not found) in non-empty workspace {target_path}. Backing up to {backup_path} and recreating/cloning fresh.")
        try:
            target_path.rename(backup_path)
        except Exception as rename_err:
            raise HTTPException(
                status_code=500,
                detail=f"Git repo is missing, and failed to back up existing directory to {backup_path}: {rename_err}"
            ) from rename_err

    result = _run_git_with_optional_askpass(
        parent_path,
        clone_args,
        identity=identity,
        remote_url=repo_url,
        timeout_seconds=180,
    )
    if result["returncode"] != 0:
        _restore_recovery_backup(target_path, backup_path)
        raise HTTPException(status_code=400, detail=result["stderr"].strip() or result["stdout"].strip() or "git clone failed")

    if remote_name and remote_name != "origin":
        rename_result = _run_command(target_path, ["git", "remote", "rename", "origin", remote_name])
        if rename_result["returncode"] != 0:
            raise HTTPException(
                status_code=400,
                detail=rename_result["stderr"].strip() or rename_result["stdout"].strip() or "git remote rename failed",
            )

    workspace["exists"] = True
    workspace["available"] = True
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "bootstrapped": True,
        "already_present": False,
        "created_repo": created_repo,
        "remote": remote_name,
        "repo_url": repo_url,
        "branch": branch_name,
        "stdout": result["stdout"],
        "stderr": result["stderr"],
    }


@app.post("/workspaces")
def create_workspace(ws: Workspace, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    # Guard / derive: a workspace MUST have a non-empty id.
    # If id was omitted (not in model_fields_set) and display_name is present, derive it.
    # If id was explicitly provided as empty/whitespace, reject with 400.
    if not ws.id or not str(ws.id).strip():
        if "id" not in getattr(ws, "model_fields_set", set()) and ws.display_name and str(ws.display_name).strip():
            ws.id = _normalize_workspace_slug(ws.display_name)
        else:
            raise HTTPException(
                status_code=400,
                detail="Workspace 'id' is required and must be a non-empty string.",
            )

    # Derive display_name if not provided (required by the NOT NULL column)
    if not ws.display_name or not str(ws.display_name).strip():
        ws.display_name = ws.id

    # If id contains spaces or uppercase characters, normalize it to a slug
    # while keeping display_name intact.
    if any(c.isspace() or c.isupper() for c in ws.id):
        ws.id = _normalize_workspace_slug(ws.id)

    # Reserved name validation
    slug = _normalize_workspace_slug(ws.id)
    if slug in RESERVED_WORKSPACE_NAMES:
        raise HTTPException(status_code=400, detail=f"Workspace ID '{ws.id}' is reserved. Cannot use: {', '.join(sorted(RESERVED_WORKSPACE_NAMES))}")

    validate_sync_settings(ws.sync_mode, ws.nextcloud_path)
    from services.workspace_runtime.curator_broker import validate_workspace_privacy

    ws.privacy, ws.curator_worktree = validate_workspace_privacy(
        ws.privacy, ws.sync_mode, ws.curator_worktree
    )
    if ws.quota_mb is not None and int(ws.quota_mb) < 1:
        raise HTTPException(status_code=400, detail="quota_mb must be an integer >= 1 or null")

    # Derive local_path if not provided (required by the NOT NULL column)
    if not ws.local_path:
        ws.local_path = _derive_workspace_container_path(ws.id, ws.scope, ws.owner_user)

    # Validate local_path: user scopes must use relative paths; absolute paths
    # are only allowed for system scopes and must live under workspace root.
    if os.path.isabs(ws.local_path):
        if ws.scope != "system":
            raise HTTPException(
                status_code=400,
                detail="User workspaces must use relative paths (e.g. 'my-project'). Absolute paths are only allowed for system workspaces.",
            )
        try:
            Path(ws.local_path).resolve().relative_to(get_workspace_root())
        except (ValueError, RuntimeError):
            raise HTTPException(
                status_code=400,
                detail=f"Absolute local_path must be within workspace root ({get_workspace_root()}).",
            ) from None

    with Session(engine) as session:
        existing = session.get(Workspace, ws.id)
        if existing:
            # Idempotent acquire: a workspace that already exists is treated as
            # "acquired" rather than an error, so callers (e.g. Raven's
            # WorkspaceCreateRequest: the sandbox it must work out of, like a
            # chroot) can adopt it as their working environment on re-runs
            # instead of failing with "already exists". Re-materialize the
            # backing directory in case it was removed, then return the record.
            ws_path = existing.local_path or _derive_workspace_container_path(
                existing.id, existing.scope, existing.owner_user
            )
            resolved_path = resolve_safe_path(get_workspace_root(), ws_path, must_exist=False)
            with suppress(OSError):
                os.makedirs(str(resolved_path), exist_ok=True)
            return {
                "status": "SUCCESS",
                "workspace": _workspace_to_dict(existing),
                "already_existed": True,
                "message": f"Workspace {existing.id} already existed; adopted as working sandbox.",
            }
        _store_workspace_secret_fields(ws)
        # Stamp creation time in UTC (unambiguous at rest). It is converted to
        # the configured Config DB timezone at serialization time so the
        # "Created" label renders in the operator's local time.
        ws.created_at = datetime.now(UTC)
        session.add(ws)
        session.commit()
        session.refresh(ws)
        # Materialize the full workspace directory path on disk immediately so the
        # agent can use it. We do this at creation time (rather than lazily at write
        # time) so that filesystem/permission errors surface here, before the agent
        # starts writing files and fails mid-mission. A missing backing directory is
        # also what previously pushed the agent into the Default Workspace.
        resolved_path = resolve_safe_path(get_workspace_root(), ws.local_path, must_exist=False)
        try:
            os.makedirs(str(resolved_path), exist_ok=True)
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to create workspace directory {resolved_path}: {exc}",
            ) from None
        if not resolved_path.is_dir():
            raise HTTPException(
                status_code=400,
                detail=f"Workspace path is not a directory: {ws.local_path}",
            )
        # Self-verify the workspace is now resolvable from the registry.
        registry = _load_registry()
        if not any(item.get("id") == ws.id for item in registry):
            raise HTTPException(
                status_code=500,
                detail=f"Workspace creation verification failed: {ws.id} not found in registry after commit.",
            )
        return {"status": "SUCCESS", "workspace": _workspace_to_dict(ws)}


WORKSPACE_MODES = (
    "everything",
    "music",
    "writing",
    "code",
    "pictures",
    "slides",
    "games",
    "social",
)


class WorkspaceModeRequest(WorkspaceRef):
    mode: str


@app.put("/workspaces/{workspace_id}/mode")
def set_workspace_mode(workspace_id: str, req: WorkspaceModeRequest, x_internal_secret: str | None = Header(default=None)):
    """Choose what a workspace is used for: anyone who may write in it may choose."""
    _require_internal_secret(x_internal_secret)
    if req.mode not in WORKSPACE_MODES:
        raise HTTPException(status_code=422, detail=f"Unknown mode. Use one of: {', '.join(WORKSPACE_MODES)}.")
    req.workspace_id, req.local_path = workspace_id, None
    workspace = _resolve_workspace(req)
    _require_workspace_capability(workspace, "write")
    with Session(engine) as session:
        ws = session.get(Workspace, workspace["id"])
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        ws.mode = req.mode
        session.add(ws)
        session.commit()
    return {"status": "SUCCESS", "mode": req.mode}


@app.patch("/workspaces/{workspace_id}")
def update_workspace(workspace_id: str, updates: dict, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        ws = session.get(Workspace, workspace_id)
        if not ws:
            ws = session.get(Workspace, _normalize_workspace_slug(workspace_id))
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")

        previous_nextcloud_path = ws.nextcloud_path
        user_context = updates.get("user_context") if isinstance(updates.get("user_context"), dict) else {}
        is_admin = bool(user_context.get("is_admin"))
        if "quota_mb" in updates:
            if not is_admin:
                raise HTTPException(status_code=403, detail="Only admins can set workspace storage quotas")
            raw_quota = updates.get("quota_mb")
            if raw_quota in ("", None):
                updates["quota_mb"] = None
            else:
                try:
                    quota_val = int(raw_quota)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="quota_mb must be an integer >= 1 or null") from None
                if quota_val < 1:
                    raise HTTPException(status_code=400, detail="quota_mb must be an integer >= 1 or null")
                updates["quota_mb"] = quota_val
        if "privacy" in updates or "curator_worktree" in updates:
            if not is_admin:
                raise HTTPException(
                    status_code=403,
                    detail="Only admins can change workspace privacy or Curator worktree mapping",
                )
            from services.workspace_runtime.curator_broker import validate_workspace_privacy

            next_sync = updates.get("sync_mode", ws.sync_mode)
            next_privacy = updates.get("privacy", ws.privacy)
            next_wt = updates.get("curator_worktree", ws.curator_worktree)
            valid_privacy, valid_wt = validate_workspace_privacy(next_privacy, next_sync, next_wt)
            updates["privacy"] = valid_privacy
            if "curator_worktree" in updates:
                updates["curator_worktree"] = valid_wt
        for key, value in updates.items():
            if key in {"id", "mode", "created_at", "sync_owner", "last_sync_at", "last_sync_status", "last_sync_error", "user_context"}:
                continue
            if hasattr(ws, key):
                setattr(ws, key, value)
        validate_sync_settings(ws.sync_mode, ws.nextcloud_path)
        if (ws.nextcloud_path or "") != (previous_nextcloud_path or ""):
            # The sync history describes the OLD folder; against a new one it
            # would read every file as "deleted there" and remove it here.
            clear_sync_records(ws.id)
            ws.sync_owner = None
            ws.last_sync_status = None
            ws.last_sync_error = None

        # Merge per-workspace env/secret overrides. `env` (dict) adds/overwrites
        # keys; `env_delete` (list of keys) removes them. Keys not mentioned are
        # preserved, so a client can update one secret without resending all
        # others (their (encrypted) values never leave the server). Re-encrypted
        # at rest.
        if "env" in updates or "env_delete" in updates:
            _current_env: dict = {}
            if ws.env_enc:
                try:
                    _current_env = json.loads(decrypt(ws.env_enc) or "{}") or {}
                except Exception:
                    _current_env = {}
            _delete = updates.get("env_delete") or []
            if isinstance(_delete, list):
                for _k in _delete:
                    _current_env.pop(str(_k), None)
            _add = updates.get("env")
            if isinstance(_add, dict):
                for _k, _v in _add.items():
                    _k = str(_k)
                    if _v is None:
                        _current_env.pop(_k, None)
                    else:
                        _current_env[_k] = str(_v)
            elif isinstance(_add, str) and _add.strip():
                try:
                    _parsed = json.loads(_add)
                    if isinstance(_parsed, dict):
                        for _k, _v in _parsed.items():
                            _current_env[str(_k)] = str(_v)
                except Exception:
                    pass
            ws.env_enc = encrypt(json.dumps(_current_env)) if _current_env else None

        _store_workspace_secret_fields(ws, updates)

        session.add(ws)
        session.commit()
        session.refresh(ws)
        return {"status": "SUCCESS", "workspace": _workspace_to_dict(ws)}


def _remove_workspace_folder(ws) -> tuple[bool, str]:
    """Try to remove the workspace's backing folder.

    Returns ``(success, reason)``. ``success=True`` means the folder was
    removed; ``reason`` is empty in that case, otherwise explains why it was
    not removed. Only deletes folders strictly inside ``<root>/users/`` -
    never the root itself, never a user's whole folder, and never a
    ``local_path`` that points outside (e.g. registered user directories
    like ``SharedLLM1`` or ``Sermon``).
    """
    if not ws.local_path:
        return False, "no local_path"

    managed_root = get_workspace_root() / "users"
    resolved = resolve_safe_path(get_workspace_root(), ws.local_path, must_exist=False).resolve()

    try:
        rel = resolved.relative_to(managed_root)
    except ValueError:
        return False, f"folder outside managed users/ area: {resolved}"
    if len(rel.parts) < 2:
        return False, f"folder outside managed users/ area: {resolved}"

    if not resolved.exists():
        return False, "folder already absent"

    try:
        shutil.rmtree(resolved)
        log.info(f"Removed workspace folder: {resolved}")
        return True, ""
    except OSError as e:
        log.warning(f"Failed to remove workspace folder {resolved}: {e}")
        return False, str(e)


@app.delete("/workspaces/{workspace_id}")
def delete_workspace(workspace_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        ws = session.get(Workspace, workspace_id)
        if not ws:
            ws = session.get(Workspace, _normalize_workspace_slug(workspace_id))
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        real_id = ws.id
        # Resolve the backing folder *before* deleting the row so we have the
        # record available. After deletion the row is gone and we could not
        # look up local_path anymore.
        files_removed, files_reason = _remove_workspace_folder(ws)
        session.delete(ws)
        session.commit()
    clear_sync_records(real_id)
    # Tear down the sandbox container + private network so deletion does not leak
    # a wsbox-* container (and its wsnet-* subnet) that would otherwise exhaust
    # Docker's predefined address pools over time. Best-effort: a missing
    # container/network is not an error.
    from services.workspace_sandbox import remove_workspace_container, unexpose_all_workspace_ports

    unexpose_all_workspace_ports(real_id)
    remove_workspace_container(real_id)
    return {
        "status": "SUCCESS",
        "message": f"Workspace {real_id} deleted",
        "files_removed": files_removed,
        "files_removed_reason": files_reason if not files_removed else None,
    }


@app.post("/files/read")
def read_file(req: FileReadRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    _require_workspace_capability(workspace, "read")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])
    target = resolve_safe_path(workspace_path, req.relative_path)
    if not target.is_file():
        raise HTTPException(status_code=400, detail=f"Path is not a file: {req.relative_path}")
    # Read only what is returned: opening a multi-GB log used to load all of
    # it into memory before keeping the first max_bytes.
    file_size = target.stat().st_size
    with target.open("rb") as fh:
        raw = fh.read(req.max_bytes + 1)
    text = raw.decode("utf-8", errors="replace")
    truncated = len(raw) > req.max_bytes or len(text) > req.max_bytes
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "relative_path": req.relative_path,
        "content": text[: req.max_bytes],
        "truncated": truncated,
        "size": file_size,
        # Only hash when the bytes we hold are the whole file. A truncated
        # editor must not mistake this hash for a base version it can save.
        "sha256": None if truncated else _sha256_bytes(raw),
    }


@app.post("/files/raw")
def read_file_raw(req: FileRawRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    _require_workspace_capability(workspace, "read")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])
    target = resolve_safe_path(workspace_path, req.relative_path)
    if not target.is_file():
        raise HTTPException(status_code=400, detail=f"Path is not a file: {req.relative_path}")
    import mimetypes

    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(path=str(target), media_type=media_type, filename=target.name)


@app.post("/files/zip")
def zip_files(req: ZipRequest, x_internal_secret: str | None = Header(default=None)):
    """Stream a zip archive of the requested workspace files (may span workspaces)."""
    _require_internal_secret(x_internal_secret)
    if not req.entries:
        raise HTTPException(status_code=400, detail="No files requested")

    buffer = io.BytesIO()
    added_names: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry in req.entries:
            ref = WorkspaceRef(workspace_id=entry.workspace_id, user_context=req.user_context)
            workspace = _resolve_workspace(ref)
            _require_workspace_capability(workspace, "read")
            workspace_path = Path(workspace["resolved_path"])
            stripped = _strip_workspace_path_prefix(entry.relative_path, workspace)
            target = resolve_safe_path(workspace_path, stripped)
            if not target.is_file():
                raise HTTPException(status_code=400, detail=f"Path is not a file: {entry.relative_path}")
            arcname = f"{entry.workspace_id}/{stripped.lstrip('/') or target.name}"
            if arcname in added_names:
                continue
            added_names.add(arcname)
            zf.write(target, arcname=arcname)

    buffer.seek(0)
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="mission-artifacts.zip"'},
    )


@app.post("/files/list")
def list_files(req: FileListRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    _require_workspace_capability(workspace, "read")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])
    root, entries, truncated = _list_workspace_entries(
        workspace_path,
        req.relative_path,
        recursive=req.recursive,
        max_depth=req.max_depth,
        max_entries=req.max_entries,
        include_dirs=req.include_dirs,
    )
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "relative_path": req.relative_path,
        "resolved_path": root.relative_to(workspace_path).as_posix() if root != workspace_path else ".",
        "entries": entries,
        "truncated": truncated,
    }


@app.post("/ports/expose")
@app.post("/workspaces/ports/expose")
def expose_workspace_port_endpoint(req: WorkspaceExposePortRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req, check_recovery=True)
    from services.workspace_sandbox import expose_workspace_port
    return expose_workspace_port(workspace["id"], req.container_port, req.host_port)


@app.post("/ports/unexpose")
@app.post("/workspaces/ports/unexpose")
def unexpose_workspace_port_endpoint(req: WorkspaceUnexposePortRequest, x_internal_secret: str | None = Header(default=None)):
    """Stop forwarding one published workspace port (a preview server was stopped).

    Resolving the workspace first keeps the same access rules as exposing it: a
    caller who could not open the forward cannot close somebody else's.
    """
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    from services.workspace_sandbox import unexpose_workspace_port
    removed = unexpose_workspace_port(workspace["id"], req.host_port)
    return {"status": "SUCCESS", "removed": removed, "host_port": req.host_port}


@app.get("/ports/list/{workspace_id}")
@app.get("/workspaces/ports/{workspace_id}")
def list_workspace_ports_endpoint(workspace_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    from services.workspace_sandbox import list_workspace_ports
    return list_workspace_ports(workspace_id)


@app.post("/files/write")
def write_file(req: FileWriteRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req, check_recovery=True)
    _require_workspace_capability(workspace, "write")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])

    lock = get_workspace_lock(workspace["id"])
    lock.acquire()
    try:
        # Ensure the workspace directory exists before writing. The workspace was
        # resolved as valid for this caller; if the backing directory is missing
        # (e.g. a workspace carried over from a prior service restart), create it
        # here rather than failing the write with a misleading path error.
        try:
            workspace_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to create workspace directory {workspace_path}: {exc}",
            ) from None
        target = resolve_safe_path(workspace_path, req.relative_path, must_exist=False)

        if target.exists() and not target.is_file():
            raise HTTPException(status_code=400, detail=f"Path is not a file: {req.relative_path}")

        created = not target.exists()
        previous_sha256 = None
        if target.exists():
            current_bytes = target.read_bytes()
            previous_sha256 = _sha256_bytes(current_bytes)
            if req.expected_sha256 and req.expected_sha256 != previous_sha256:
                raise HTTPException(
                    status_code=409,
                    detail=f"File contents changed for {req.relative_path}; expected {req.expected_sha256}, found {previous_sha256}",
                )
        elif req.expected_sha256 not in (None, "", "new"):
            raise HTTPException(status_code=409, detail=f"File does not yet exist: {req.relative_path}")

        target.parent.mkdir(parents=True, exist_ok=True) if req.create_parents else None

        expected_bytes = None
        incoming_bytes = 0
        existing_file_bytes = target.stat().st_size if target.exists() and target.is_file() else 0
        try:
            if req.patch:
                # Simulate patch on a temp copy to compute resulting size and enforce quota.
                patched_bytes: bytes | None = None
                with tempfile.TemporaryDirectory(dir=workspace_path) as tmpdir:
                    tmp_target = Path(tmpdir) / target.name
                    if target.exists():
                        shutil.copy2(target, tmp_target)
                    else:
                        tmp_target.write_bytes(b"")
                    with tempfile.NamedTemporaryFile("w", suffix=".patch", dir=tmpdir, delete=False) as patch_file:
                        patch_file.write(req.patch)
                        patch_path = patch_file.name
                    try:
                        args = ["patch", "-u", str(tmp_target), "-i", patch_path]
                        sim = _run_command(workspace_path, args)
                        if sim["returncode"] != 0:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Failed to apply patch to {req.relative_path}: {sim['stderr'] or sim['stdout']}",
                            )
                        patched_bytes = tmp_target.read_bytes()
                    finally:
                        with suppress(OSError):
                            os.unlink(patch_path)
                # The temp dir is removed before the quota check so its bytes are
                # not counted against the quota. Move the simulated result into
                # place instead of running `patch` a second time against the real
                # target (the temp dir never outlives the `with` block).
                incoming_bytes = len(patched_bytes)
                expected_bytes = patched_bytes
                with Session(engine) as quota_session:
                    _enforce_storage_quota(quota_session, workspace, workspace_path, incoming_bytes, existing_file_bytes)
                target.write_bytes(patched_bytes)
            elif req.content is not None:
                expected_bytes = req.content.encode("utf-8")
                incoming_bytes = len(expected_bytes)
                with Session(engine) as quota_session:
                    _enforce_storage_quota(quota_session, workspace, workspace_path, incoming_bytes, existing_file_bytes)
                target.write_text(req.content)
            elif req.content_base64 is not None:
                import base64

                expected_bytes = base64.b64decode(req.content_base64)
                incoming_bytes = len(expected_bytes)
                with Session(engine) as quota_session:
                    _enforce_storage_quota(quota_session, workspace, workspace_path, incoming_bytes, existing_file_bytes)
                target.write_bytes(expected_bytes)
            else:
                raise HTTPException(status_code=400, detail="Either 'content', 'content_base64', or 'patch' must be provided")

            # Self-verify the mutation actually persisted. Catches ephemeral-volume
            # loss, resolution to the wrong path, or permission issues that would
            # otherwise let the caller believe the file exists when it does not.
            try:
                new_bytes = target.read_bytes()
            except OSError as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Write verification failed for {req.relative_path}: unable to read back written file: {exc}",
                ) from None
            if expected_bytes is not None and new_bytes != expected_bytes:
                raise HTTPException(
                    status_code=500,
                    detail=(
                        f"Write verification failed for {req.relative_path}: on-disk content "
                        f"({len(new_bytes)} bytes) does not match requested content "
                        f"({len(expected_bytes)} bytes). The write did not persist correctly."
                    ),
                )
            if expected_bytes is None and not new_bytes:
                raise HTTPException(
                    status_code=500,
                    detail=f"Write verification failed for {req.relative_path}: file is empty after write.",
                )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Write failed for {req.relative_path}: {exc}") from None
        schedule_sync_after_write(workspace)
        return {
            "status": "SUCCESS",
            "workspace": workspace,
            "relative_path": req.relative_path,
            "created": created,
            "bytes_written": len(new_bytes),
            "sha256": _sha256_bytes(new_bytes),
            "previous_sha256": previous_sha256,
        }
    finally:
        lock.release()


class FileDeleteRequest(WorkspaceRef):
    relative_path: str


class FileMoveRequest(WorkspaceRef):
    relative_path: str
    new_relative_path: str


@app.post("/files/move")
def move_file(req: FileMoveRequest, x_internal_secret: str | None = Header(default=None)):
    """Rename or move a file/directory within a workspace (atomic rename)."""
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req, check_recovery=True)
    _require_workspace_capability(workspace, "write")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    req.new_relative_path = _strip_workspace_path_prefix(req.new_relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])

    lock = get_workspace_lock(workspace["id"])
    lock.acquire()
    try:
        src = resolve_safe_path(workspace_path, req.relative_path, must_exist=True)
        dst = resolve_safe_path(workspace_path, req.new_relative_path, must_exist=False)

        if not src.exists():
            raise HTTPException(status_code=404, detail=f"Source not found: {req.relative_path}")
        if dst.exists():
            raise HTTPException(status_code=409, detail=f"Destination already exists: {req.new_relative_path}")

        # Reject moving a directory into its own subtree.
        try:
            dst.resolve().relative_to(src.resolve())
            raise HTTPException(status_code=400, detail="Cannot move a directory into itself")
        except ValueError:
            pass

        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)

        if src.exists():
            raise HTTPException(
                status_code=500,
                detail=f"Move verification failed for {req.relative_path}: source still present.",
            )

        schedule_sync_after_write(workspace)
        return {
            "status": "SUCCESS",
            "workspace": workspace,
            "relative_path": req.relative_path,
            "new_relative_path": req.new_relative_path,
            "message": f"Moved {req.relative_path} -> {req.new_relative_path}",
        }
    finally:
        lock.release()


@app.post("/files/delete")
def delete_file(req: FileDeleteRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req, check_recovery=True)
    _require_workspace_capability(workspace, "write")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])

    lock = get_workspace_lock(workspace["id"])
    lock.acquire()
    try:
        target = resolve_safe_path(workspace_path, req.relative_path)

        if not target.exists():
            raise HTTPException(status_code=404, detail=f"File not found: {req.relative_path}")

        if target.is_dir():
            import shutil
            shutil.rmtree(target)
        else:
            target.unlink()

        # Self-verify the deletion actually took effect.
        if target.exists():
            raise HTTPException(
                status_code=500,
                detail=f"Delete verification failed for {req.relative_path}: path still exists after deletion.",
            )

        schedule_sync_after_write(workspace)
        return {
            "status": "SUCCESS",
            "workspace": workspace,
            "relative_path": req.relative_path,
            "message": f"Deleted {req.relative_path}"
        }
    finally:
        lock.release()


@app.post("/provider/scan")
async def provider_scan(req: ProviderScanRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = await asyncio.to_thread(_resolve_workspace, req)
    _require_workspace_capability(workspace, "read")
    identity = workspace.get("resolved_identity") or {}
    provider_kind, provider_settings, provider_path = _workspace_provider_binding(workspace, identity)
    data = await _storage_post(
        f"{STORAGE_SVC_URL}/providers/list",
        {
            "provider": {"kind": provider_kind, "settings": provider_settings},
            "path": provider_path,
            "recursive": req.recursive,
        },
    )
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "provider_kind": provider_kind,
        "provider_path": provider_path,
        "count": data.get("count", 0),
        "entries": data.get("entries", []),
    }


@app.post("/provider/sync/file")
async def provider_sync_file(req: ProviderSyncFileRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = await asyncio.to_thread(_resolve_workspace, req)
    _require_workspace_capability(workspace, "write")
    req.relative_path = _strip_workspace_path_prefix(req.relative_path, workspace)
    workspace_path = Path(workspace["resolved_path"])
    local_file = resolve_safe_path(workspace_path, req.relative_path)
    if not local_file.is_file():
        raise HTTPException(status_code=400, detail=f"Path is not a file: {req.relative_path}")
    identity = workspace.get("resolved_identity") or {}
    provider_kind, provider_settings, provider_root = _workspace_provider_binding(workspace, identity)
    provider_path = _provider_child_path(provider_root, req.relative_path)

    # Try text first, fallback to base64 for binary
    try:
        content = await asyncio.to_thread(local_file.read_text)
        payload = {
            "provider": {"kind": provider_kind, "settings": provider_settings},
            "path": provider_path,
            "content": content,
            "create_parents": req.create_parents,
            "verify": req.verify,
        }
    except UnicodeDecodeError:
        import base64
        content_bytes = await asyncio.to_thread(local_file.read_bytes)
        content_b64 = base64.b64encode(content_bytes).decode("utf-8")
        payload = {
            "provider": {"kind": provider_kind, "settings": provider_settings},
            "path": provider_path,
            "content_b64": content_b64,
            "create_parents": req.create_parents,
            "verify": req.verify,
        }

    data = await _storage_post(f"{STORAGE_SVC_URL}/providers/write", payload)
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "relative_path": req.relative_path,
        "provider_kind": provider_kind,
        "provider_path": provider_path,
        "result": data.get("result"),
    }


@app.post("/provider/sync/directory")
async def provider_sync_directory(req: ProviderSyncDirectoryRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = await asyncio.to_thread(_resolve_workspace, req)
    _require_workspace_capability(workspace, "write")
    workspace_path = Path(workspace["resolved_path"])

    target_dir = resolve_safe_path(workspace_path, req.relative_path)
    if not target_dir.exists() or not target_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"Path is not a directory: {req.relative_path}")

    identity = workspace.get("resolved_identity") or {}
    # Validates the binding (credentials + nextcloud_path) up front.
    provider_kind, _provider_settings, provider_root = _workspace_provider_binding(workspace, identity)
    provider_path = _provider_child_path(provider_root, req.relative_path)

    # Upload in-process: the Storage service does not mount the workspaces,
    # so its /providers/mirror cannot read these files. A one-off push with no
    # sync history uploads everything and deletes nothing remotely.
    try:
        engine_ = SyncEngine(
            local_root=target_dir,
            remote=_nextcloud_client(identity),
            remote_root=provider_path,
            records={},
            excludes=workspace.get("excludes") or [],
        )
        # Off the event loop: a folder push is many blocking WebDAV requests.
        report = await asyncio.to_thread(engine_.run, "push")
        data = {"result": report.as_dict()}
    except NextcloudSyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "relative_path": req.relative_path,
        "provider_kind": provider_kind,
        "provider_path": provider_path,
        "result": data.get("result"),
    }




@app.post("/workflow/write-sync-commit")
async def workflow_write_sync_commit(req: WorkflowWriteSyncCommitRequest, x_internal_secret: str | None = Header(default=None)) -> dict:
    _require_internal_secret(x_internal_secret)
    # Resolving can wait on Identity (up to 60 s) or clone a missing repo.
    workspace = await asyncio.to_thread(_resolve_workspace, req, check_recovery=True)
    _require_workspace_capability(workspace, "write")

    # The git operations run inside the per-workspace sandbox container
    # (services.workspace_sandbox) and are therefore async; the synchronous
    # file/lint/pytest helpers are offloaded to a worker thread so the event
    # loop is never blocked.
    from services.workspace_runtime.git_ops import (
        create_review_branch,
        current_branch_name,
        git_commit,
        git_push,
    )

    async with held_workspace_lock(workspace["id"]) as run_locked:
        ws_id = workspace.get("id", "")
        with Session(engine) as session:
            ws = session.get(Workspace, ws_id)
            if ws and ws.quarantined:
                raise HTTPException(
                    status_code=409,
                    detail=f"Workspace '{ws.display_name}' is quarantined after repeated verification failures. Admin review required.",
                )

        workspace_path = Path(workspace["resolved_path"])
        identity = workspace.get("resolved_identity") or {}
        requested_branch = _validate_branch_name(req.branch) if req.branch else ""
        branch_name = requested_branch or await current_branch_name(ws_id, workspace_path)

        if not requested_branch and req.auto_create_review_branch and (
            not branch_name or _is_protected_branch(branch_name, identity)
        ):
            branch_name = await create_review_branch(
                workspace_id=ws_id,
                workspace_path=workspace_path,
                identity=identity,
                workspace=workspace,
                relative_path=req.relative_path,
                prefix=req.review_branch_prefix,
            )

        if req.push:
            if not branch_name:
                raise HTTPException(status_code=400, detail="Unable to determine branch to push")
            if _is_protected_branch(branch_name, identity):
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"Autonomous push to protected branch '{branch_name}' is blocked. "
                        "Create or switch to a review branch and open a Pull Request."
                    ),
                )
            if not req.pytest_targets:
                raise HTTPException(
                    status_code=400,
                    detail="pytest_targets are required before autonomous push so Raven can prove the branch is review-ready.",
                )

        write_result = await run_locked(
            write_file,
            FileWriteRequest(
                workspace_id=req.workspace_id,
                local_path=req.local_path,
                rag_user=req.rag_user,
                voice_id=req.voice_id,
                device_id=req.device_id,
                relative_path=req.relative_path,
                content=req.content,
                expected_sha256=req.expected_sha256,
                create_parents=req.create_parents,
            ),
            x_internal_secret,
        )

        lint_targets = _sanitize_targets(req.lint_paths or [req.relative_path])
        lint_results = []
        for lint_target in lint_targets:
            lint_result = await asyncio.to_thread(_run_lint_for_file, workspace_path, lint_target)
            lint_results.append(lint_result)
            if not lint_result["passed"]:
                failure_count = _record_verification_failure(req.relative_path)
                log.warning(f"[Quarantine] Lint failed for {req.relative_path} (failure #{failure_count} in window)")
                if failure_count >= RAVEN_QUARANTINE_THRESHOLD:
                    _auto_quarantine_workspace(ws_id, req.relative_path, failure_count)
                raise HTTPException(
                    status_code=400,
                    detail=f"Lint failed for workflow request on {lint_target}",
                )

        pytest_result = None
        if req.pytest_targets:
            existing_targets = [
                target
                for target in _sanitize_targets(req.pytest_targets)
                if (workspace_path / target.lstrip("/")).exists()
            ]
            if not existing_targets:
                # The model-emitted test_cmd may reference targets that do not
                # exist yet (or a bare 'pytest -q' that collects nothing). The
                # write itself succeeded and lint passed, so do not fail the
                # whole workflow on a phantom test target; record it as
                # skipped and proceed.
                log.warning(
                    f"[Pytest] targets {_sanitize_targets(req.pytest_targets)} do not exist in "
                    f"workspace '{workspace['id']}', skipping pytest gate (write succeeded)"
                )
                pytest_result = {
                    "status": "SUCCESS",
                    "skipped": True,
                    "reason": "requested pytest targets do not exist",
                    "targets": _sanitize_targets(req.pytest_targets),
                    "passed": True,
                }
            else:
                pytest_result = await asyncio.to_thread(
                    run_pytest,
                    PytestRequest(
                        workspace_id=req.workspace_id,
                        local_path=req.local_path,
                        rag_user=req.rag_user,
                        voice_id=req.voice_id,
                        device_id=req.device_id,
                        targets=existing_targets,
                        timeout_seconds=req.pytest_timeout_seconds,
                    ),
                    x_internal_secret,
                )
            if not pytest_result.get("passed"):
                failure_count = _record_verification_failure(req.relative_path)
                log.warning(f"[Quarantine] Pytest failed for {req.relative_path} (failure #{failure_count} in window)")
                if failure_count >= RAVEN_QUARANTINE_THRESHOLD:
                    _auto_quarantine_workspace(ws_id, req.relative_path, failure_count)
                raise HTTPException(
                    status_code=400,
                    detail=f"Pytest failed for workflow request on {req.relative_path}",
                )

        commit_result = await git_commit(
            GitCommitRequest(
                workspace_id=req.workspace_id,
                local_path=req.local_path,
                rag_user=req.rag_user,
                voice_id=req.voice_id,
                device_id=req.device_id,
                message=req.commit_message,
                pathspecs=[req.relative_path],
                author_name=req.author_name,
                author_email=req.author_email,
                allow_empty=req.allow_empty_commit,
            ),
            x_internal_secret,
        )

        push_result = None
        if req.push:
            push_result = await git_push(
                GitPushRequest(
                    workspace_id=req.workspace_id,
                    local_path=req.local_path,
                    rag_user=req.rag_user,
                    voice_id=req.voice_id,
                    device_id=req.device_id,
                    remote=req.remote,
                    branch=req.branch,
                    set_upstream=req.set_upstream,
                ),
                x_internal_secret,
            )

        provider_sync_result = None
        if req.sync_to_provider:
            provider_sync_result = await provider_sync_file(
                ProviderSyncFileRequest(
                    workspace_id=req.workspace_id,
                    local_path=req.local_path,
                    rag_user=req.rag_user,
                    voice_id=req.voice_id,
                    device_id=req.device_id,
                    relative_path=req.relative_path,
                    create_parents=req.create_parents,
                    verify=req.verify_provider_write,
                ),
                x_internal_secret,
            )

        review = _build_review_metadata(
            workspace=workspace,
            relative_path=req.relative_path,
            commit_message=req.commit_message,
            branch_name=branch_name or await current_branch_name(ws_id, workspace_path),
            commit_result=commit_result,
            lint_results=lint_results,
            pytest_result=pytest_result,
            push_result=push_result,
        )

        _clear_verification_failures(req.relative_path)

        return {
            "status": "SUCCESS",
            "relative_path": req.relative_path,
            "write": write_result,
            "lint": lint_results,
            "pytest": pytest_result,
            "commit": commit_result,
            "push": push_result,
            "provider_sync": provider_sync_result,
            "review": review,
        }


@app.post("/tests/pytest")
def run_pytest(req: PytestRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    _require_workspace_capability(workspace, "pytest")
    workspace_path = Path(workspace["resolved_path"])
    targets = _sanitize_targets(req.targets)
    py_bin = sys.executable or shutil.which("python3") or shutil.which("python") or "python"
    args = [py_bin, "-m", "pytest", "-q", *targets] if targets else [py_bin, "-m", "pytest", "-q"]
    result = _run_command(
        workspace_path,
        args,
        timeout_seconds=req.timeout_seconds,
        env_overrides={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
    )
    return {
        "status": "SUCCESS",
        "workspace": workspace,
        "command": result["args"],
        "returncode": result["returncode"],
        "stdout": result["stdout"],
        "stderr": result["stderr"],
        "passed": result["returncode"] == 0,
    }


@app.post("/api/admin/tests/smoke")
def run_smoke_test(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    # Run soa_smoke_test.py from the root of the repo (which is /workspace in the container)
    workspace_path = get_workspace_root()
    result = _run_command(workspace_path, ["python3", "soa_smoke_test.py"], timeout_seconds=60)
    return {
        "status": "SUCCESS",
        "passed": result["returncode"] == 0,
        "results": result["stdout"] + result["stderr"]
    }


@app.post("/api/admin/tests/unit")
def run_unit_tests(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    # Run the CI unit test script from the root
    workspace_path = get_workspace_root()
    result = _run_command(workspace_path, ["bash", "scripts/run_ci_unit_tests.sh"], timeout_seconds=120)
    return {
        "status": "SUCCESS",
        "passed": result["returncode"] == 0,
        "results": result["stdout"] + result["stderr"]
    }


def _github_signature_matches(signature: str | None, body: bytes, secret: str) -> bool:
    """True when ``signature`` is GitHub's ``sha256=<hex>`` HMAC of ``body`` under ``secret``."""
    if not signature or not signature.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


WEBHOOK_PULL_TIMEOUT_S = 120
WEBHOOK_CLONE_TIMEOUT_S = 600


def _clear_workspace_dir(workspace_path: Path, workspace_id: str, dir_contents: list[Path]) -> None:
    """Empty a workspace folder before a fresh clone (runs in a worker thread)."""
    # Remove entire directory tree and recreate it to avoid permission issues
    for item in dir_contents:
        try:
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
        except PermissionError:
            # If we can't delete individual items, remove the whole tree
            log.warning(f"Permission denied clearing {workspace_id}, using fallback removal")
            try:
                shutil.rmtree(workspace_path)
                workspace_path.mkdir(parents=True, exist_ok=True)
            except Exception as fallback_err:
                log.error(f"Fallback removal also failed for {workspace_id}: {fallback_err}")
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to clear workspace directory: {fallback_err!s}"
                ) from None
            break


class PurgeWorkspaceFilesRequest(BaseModel):
    confirm_workspace_id: str
    include_hidden: bool = False
    user_context: dict[str, Any] | None = None


class WorkspaceQuotaUpdateRequest(BaseModel):
    quota_mb: int | None = None
    user_context: dict[str, Any] | None = None


def _decode_user_context_header(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    import base64
    import binascii

    try:
        value = json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _user_context_is_admin(user_context: dict[str, Any] | None) -> bool:
    return bool(isinstance(user_context, dict) and user_context.get("is_admin"))


def _user_context_username(user_context: dict[str, Any] | None) -> str | None:
    if not isinstance(user_context, dict):
        return None
    user = user_context.get("user")
    return str(user) if user else None


def _purge_workspace_root(root: Path, *, include_hidden: bool = False) -> dict[str, int]:
    deleted_files = 0
    deleted_dirs = 0
    freed_bytes = 0
    root_resolved = root.resolve()
    root_resolved.mkdir(parents=True, exist_ok=True)

    def _remove_path(path: Path) -> None:
        nonlocal deleted_files, deleted_dirs, freed_bytes
        try:
            if path.is_symlink() or path.is_file():
                with suppress(OSError):
                    freed_bytes += max(0, path.stat(follow_symlinks=False).st_size)
                path.unlink(missing_ok=True)
                deleted_files += 1
                return
            if path.is_dir():
                for child in path.rglob("*"):
                    try:
                        if child.is_symlink() or child.is_file():
                            freed_bytes += max(0, child.stat(follow_symlinks=False).st_size)
                            deleted_files += 1
                        elif child.is_dir():
                            deleted_dirs += 1
                    except OSError:
                        continue
                shutil.rmtree(path)
                deleted_dirs += 1
        except FileNotFoundError:
            return

    for child in sorted(root_resolved.iterdir(), key=lambda p: p.name):
        name = child.name
        if name == ".git" and not include_hidden:
            continue
        _remove_path(child)

    return {
        "deleted_files": deleted_files,
        "deleted_dirs": deleted_dirs,
        "freed_bytes": freed_bytes,
    }


@app.post("/workspaces/{workspace_id}/purge-files")
def purge_workspace_files(
    workspace_id: str,
    req: PurgeWorkspaceFilesRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if not _user_context_is_admin(req.user_context):
        raise HTTPException(status_code=403, detail="Admin access required")

    with Session(engine) as session:
        ws = session.get(Workspace, workspace_id)
        if not ws:
            ws = session.get(Workspace, _normalize_workspace_slug(workspace_id))
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        real_id = ws.id
        if req.confirm_workspace_id != real_id:
            raise HTTPException(
                status_code=400,
                detail=f"confirm_workspace_id must match workspace_id ({real_id})",
            )
        root = resolve_safe_path(get_workspace_root(), ws.local_path or ".", must_exist=False)
        lock = get_workspace_lock(real_id)
        lock.acquire()
        try:
            stats = _purge_workspace_root(root, include_hidden=req.include_hidden)
            used = _workspace_storage_stats(root)
        finally:
            lock.release()

    clear_sync_records(real_id)
    return {
        "workspace_id": real_id,
        "deleted_files": stats["deleted_files"],
        "deleted_dirs": stats["deleted_dirs"],
        "freed_bytes": stats["freed_bytes"],
        "used_bytes": used["used_bytes"],
    }


def _workspace_storage_row(session: Session, ws: Workspace) -> dict[str, Any]:
    root = resolve_safe_path(get_workspace_root(), ws.local_path or ".", must_exist=False)
    stats = _workspace_storage_stats(root)
    return {
        "workspace_id": ws.id,
        "display_name": ws.display_name,
        "owner_user": ws.owner_user,
        "quota_mb": ws.quota_mb,
        "used_bytes": stats["used_bytes"],
        "file_count": stats["file_count"],
        "artifact_count": stats["artifact_count"],
    }


@app.get("/workspaces/storage/summary")
def get_workspace_storage_summary(
    x_internal_secret: str | None = Header(default=None),
    x_workspace_user_context: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    user_context = _decode_user_context_header(x_workspace_user_context)
    is_admin = _user_context_is_admin(user_context)
    username = _user_context_username(user_context)

    with Session(engine) as session:
        workspaces = session.exec(select(Workspace)).all()
        rows = []
        for ws in workspaces:
            if not is_admin and (not username or ws.owner_user != username):
                continue
            rows.append(_workspace_storage_row(session, ws))

        user_rows: list[dict[str, Any]] = []
        owners = sorted({r.get("owner_user") for r in rows if r.get("owner_user")})
        if is_admin:
            # Include quota rows even if owner has no workspaces? no, but include all users with quotas.
            quota_users = [q.username for q in session.exec(select(UserWorkspaceQuota)).all()]
            owners = sorted(set(owners) | set(quota_users))
        elif username:
            owners = [username]

        for owner in owners:
            owner_rows = [r for r in rows if r.get("owner_user") == owner]
            used_bytes = sum(int(r.get("used_bytes", 0)) for r in owner_rows)
            quota_row = session.get(UserWorkspaceQuota, owner)
            user_rows.append(
                {
                    "username": owner,
                    "workspace_count": len(owner_rows),
                    "used_bytes": used_bytes,
                    "quota_mb": quota_row.quota_mb if quota_row else None,
                }
            )

        return {
            "status": "SUCCESS",
            "workspaces": rows,
            "users": user_rows,
        }


@app.get("/workspaces/quotas/users")
def list_user_workspace_quotas(
    x_internal_secret: str | None = Header(default=None),
    x_workspace_user_context: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    user_context = _decode_user_context_header(x_workspace_user_context)
    if not _user_context_is_admin(user_context):
        raise HTTPException(status_code=403, detail="Admin access required")
    with Session(engine) as session:
        rows = session.exec(select(UserWorkspaceQuota)).all()
        return {
            "status": "SUCCESS",
            "quotas": [
                {
                    "username": r.username,
                    "quota_mb": r.quota_mb,
                    "updated_at": _created_at_in_config_tz(r.updated_at),
                    "updated_by": r.updated_by,
                }
                for r in rows
            ],
        }


@app.put("/workspaces/quotas/users/{username}")
def set_user_workspace_quota(
    username: str,
    req: WorkspaceQuotaUpdateRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if not _user_context_is_admin(req.user_context):
        raise HTTPException(status_code=403, detail="Admin access required")

    name = (username or "").strip().lower()
    if not name:
        raise HTTPException(status_code=422, detail="username must not be empty")

    raw_quota = req.quota_mb
    if raw_quota is not None:
        try:
            quota_val = int(raw_quota)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="quota_mb must be an integer >= 1 or null") from None
        if quota_val < 1:
            raise HTTPException(status_code=400, detail="quota_mb must be an integer >= 1 or null")
        raw_quota = quota_val

    actor = _user_context_username(req.user_context)
    with Session(engine) as session:
        row = session.get(UserWorkspaceQuota, name)
        if row is None:
            row = UserWorkspaceQuota(username=name)
        row.quota_mb = raw_quota
        row.updated_at = datetime.now(UTC)
        row.updated_by = actor
        session.add(row)
        session.commit()
        session.refresh(row)
        return {
            "status": "SUCCESS",
            "quota": {
                "username": row.username,
                "quota_mb": row.quota_mb,
                "updated_at": _created_at_in_config_tz(row.updated_at),
                "updated_by": row.updated_by,
            },
        }


@app.post("/webhook/git-pull/{workspace_id}")
@app.post("/api/webhook/git-pull/{workspace_id}")
async def git_pull_webhook(
    workspace_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    x_webhook_secret: str | None = Header(None, alias="X-Webhook-Secret"),
    x_gitlab_token: str | None = Header(None, alias="X-Gitlab-Token"),
    x_hub_signature_256: str | None = Header(None, alias="X-Hub-Signature-256"),
    token: str | None = None
):
    """
    Automated webhook endpoint for triggering a git pull.

    The workspace's token proves the caller, in whichever form the sender uses:
    the ``token`` query parameter, ``X-Webhook-Secret``, GitLab's
    ``X-Gitlab-Token``, or GitHub's ``X-Hub-Signature-256`` (an HMAC of the
    body keyed with the token -- GitHub never sends the secret itself).
    """
    raw_body = await request.body()
    from services.config import GIT_WEBHOOK_SECRET
    webhook_secret = GIT_WEBHOOK_SECRET

    # Resolve workspace using admin context (since it's a system webhook)
    try:
        # We need to bypass the user context check since this is a system-level trigger
        with Session(engine) as session:
            match = session.get(Workspace, workspace_id)
            if not match:
                raise HTTPException(status_code=404, detail="Workspace not found")

            # Verify secret (either workspace-specific or global)
            expected_secret = decrypt(match.webhook_token_enc) if match.webhook_token_enc else match.webhook_token or webhook_secret
            if not expected_secret:
                log.warning(f"No webhook secret configured for workspace: {workspace_id}")
                raise HTTPException(status_code=503, detail="Webhook service unavailable")

            provided_secret = x_webhook_secret or x_gitlab_token or token or ""
            if not (
                secret_matches(provided_secret, expected_secret)
                or _github_signature_matches(x_hub_signature_256, raw_body, expected_secret)
            ):
                log.warning(f"Invalid webhook secret attempt for workspace: {workspace_id}")
                raise HTTPException(status_code=403, detail="Forbidden")

            if not match.auto_pull_enabled:
                log.warning(f"Webhook pull attempted for workspace {workspace_id} but auto_pull_enabled is False")
                raise HTTPException(status_code=403, detail="Webhook pulling is disabled for this workspace")

            if match.sync_mode == "local_git_authoritative":
                # In this mode the workspace's own git is the source of truth and
                # the remote is a mirror of it, so a push to GitHub is not news
                # this copy needs. Pulling anyway could not succeed either: the
                # local branch carries commits the remote does not, so git
                # reported "divergent branches" on every push and downloaded
                # nothing. Saying so once per push is the honest answer.
                log.info(f"Webhook pull skipped for {workspace_id}: local git is authoritative")
                return {
                    "status": "SKIPPED",
                    "message": "This workspace's local git is authoritative, so it is not pulled from the remote.",
                }

            resolved_path = resolve_safe_path(get_workspace_root(), str(match.local_path), must_exist=False)
            workspace_path = Path(resolved_path)
            workspace_path.mkdir(parents=True, exist_ok=True)

            remote_name = (match.git_remote or "origin").strip()
            default_branch = (match.default_branch or "main").strip()

            # Check if it's a git repo
            if not (workspace_path / ".git").is_dir():
                log.info(f"Workspace {workspace_id} path {workspace_path} exists but is not a git repo. Checking for unsaved changes...")
                repo_url = match.repo_url
                if not repo_url:
                     raise HTTPException(status_code=400, detail="Cannot clone workspace: repo_url is missing")

                # Check for uncommitted changes if it's a git repo
                git_status_result = await asyncio.to_thread(_run_command, workspace_path, ["git", "status", "--porcelain"])
                if git_status_result["returncode"] == 0 and git_status_result["stdout"].strip():
                    # Git repo exists but has uncommitted changes
                    untracked = [line.strip() for line in git_status_result["stdout"].strip().split("\n") if line.strip()]
                    log.error(f"Workspace {workspace_id} has {len(untracked)} uncommitted/unstaged changes. Aborting to prevent data loss.")
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "error": "UNSAVED_CHANGES",
                            "message": "Workspace has uncommitted changes that would be lost. Please commit or stash changes before pulling.",
                            "uncommitted_files": untracked[:50],
                            "total_uncommitted": len(untracked)
                        }
                    )

                # Directory exists but is not a git repo - check if it's empty or has content
                dir_contents = await asyncio.to_thread(lambda: list(workspace_path.iterdir()))
                if dir_contents:
                    log.info(f"Workspace {workspace_id} directory has existing content ({len(dir_contents)} items), clearing before clone...")
                    await asyncio.to_thread(_clear_workspace_dir, workspace_path, workspace_id, dir_contents)

                # Use the HTTPS redirector for the clone too if needed
                clone_url = _git_webhook_pull_remote(repo_url, remote_name)
                args = ["git", "clone", "-b", default_branch, clone_url, "."]
                # A real repository takes longer than the 30 s default to clone.
                result = await asyncio.to_thread(_run_command, workspace_path, args, WEBHOOK_CLONE_TIMEOUT_S)
                if result["returncode"] != 0:
                    raise HTTPException(status_code=500, detail=f"Initial clone failed: {result['stderr']}")

                return {"status": "SUCCESS", "message": f"Successfully cloned and initialized {workspace_id}", "branch": default_branch}

            log.info(f"Webhook git pull: resolved workspace_path={workspace_path}, remote_name={remote_name}")
            remote_url = await asyncio.to_thread(_git_remote_url, workspace_path, remote_name)

        log.info(f"Webhook triggered git pull for workspace {workspace_id} on {remote_name}/{default_branch}")

        # --ff-only is stated rather than left to git: an automatic pull must
        # never merge or rebase a workspace that may be holding someone's work,
        # and with no strategy configured git refuses the pull outright when the
        # branches have diverged, which is not something a push can resolve.
        args = ["git", "pull", "--ff-only", _git_webhook_pull_remote(remote_url, remote_name), default_branch]
        # Off the event loop: a push triggers this from outside, and a slow
        # pull used to stall every other request, /health included.
        result = await asyncio.to_thread(_run_command, workspace_path, args, WEBHOOK_PULL_TIMEOUT_S)

        if result["returncode"] == 0 and match.nextcloud_path and (match.auto_backup_enabled or match.sync_mode in ("nextcloud", "git_and_nextcloud")):
            log.info(f"Triggering automatic Nextcloud backup for {workspace_id} to {match.nextcloud_path}")
            background_tasks.add_task(_trigger_nextcloud_sync, workspace_id)

        if result["returncode"] != 0:
            detail = result["stderr"].strip()
            log.error(f"Webhook pull failed for {workspace_id}: {detail}")
            if "divergent" in detail or "Not possible to fast-forward" in detail:
                detail = (
                    f"{detail}\n\nThe workspace and the remote have each moved on. An "
                    "automatic pull will not merge or rebase for you, so open the "
                    "workspace and pull by hand to choose."
                )
            return {
                "status": "ERROR",
                "message": "Git pull failed",
                "detail": detail
            }

        return {
            "status": "SUCCESS",
            "message": f"Successfully pulled latest changes for {workspace_id}",
            "branch": default_branch
        }
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Webhook error: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from None


async def _trigger_nextcloud_sync(workspace_id: str) -> None:
    """Background task after a git pull: bring Nextcloud up to date.

    Git-only workspaces get a one-way push (a backup); Nextcloud-mode
    workspaces get their normal two-way sync.
    """
    await asyncio.to_thread(background_sync, workspace_id)


# Git endpoints are served from the modularized, sandbox-backed router so that
# every git command runs inside the workspace's dedicated container. This import
# is placed at the very bottom so that all shared helpers referenced by
# git_ops.py already exist on this module when it is imported (avoids a cycle).
from services.workspace_runtime.git_ops import git_push as git_push  # noqa: E402
from services.workspace_runtime.git_ops import git_router  # noqa: E402

app.include_router(git_router)

from services.workspace_runtime.nextcloud_sync import NextcloudSyncError, SyncEngine  # noqa: E402
from services.workspace_runtime.sync_ops import (  # noqa: E402
    _nextcloud_client,
    background_sync,
    clear_sync_records,
    periodic_sync_loop,
    schedule_sync_after_write,
    sync_router,
    validate_sync_settings,
)
from services.workspace_runtime.transfer_ops import transfer_router  # noqa: E402
from services.workspace_runtime.upload_ops import upload_router  # noqa: E402
from services.workspace_runtime.social_router import router as social_router  # noqa: E402

app.include_router(sync_router)
app.include_router(upload_router)
app.include_router(transfer_router)
app.include_router(social_router)


# =============================================================================
# WebSocket Terminal Endpoint
# =============================================================================

SANDBOX_UID = int(os.getenv("WORKSPACE_SANDBOX_UID", "1000"))
SANDBOX_GID = int(os.getenv("WORKSPACE_SANDBOX_GID", "1000"))

class _TerminalSetupError(Exception):
    """A terminal could not be opened; ``reason`` is what the browser is told."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


async def _terminal_user_credentials(token: str) -> dict[str, str]:
    """The terminal user's own integration credentials as environment variables.

    Resolved by Identity from the same API key the browser authenticated with,
    and mapped by the one shared implementation (``user_credential_env``).
    A failure is an error the browser is told about, not a terminal that quietly
    opens without (or with someone else's) credentials.
    """
    from services.workspace_sandbox import user_credential_env

    try:
        async with get_client() as client:
            resp = await client.post(
                f"{IDENTITY_SVC_URL}/api/resolve",
                json={"api_key": token},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
            )
            if resp.status != 200:
                raise _TerminalSetupError(f"Could not load your integrations (identity answered {resp.status})")
            data = await resp.json()
    except _TerminalSetupError:
        raise
    except Exception as e:
        raise _TerminalSetupError("Could not load your integrations") from e
    if not isinstance(data, dict):
        raise _TerminalSetupError("Could not load your integrations (invalid identity response)")
    return user_credential_env(data)


def _open_terminal_exec(
    workspace_id: str, host_path: str, user_env: dict[str, str] | None = None
) -> tuple[Any, str, Any]:
    """Container ready, interactive shell created and attached (runs in a thread).

    ``user_env`` is the terminal user's own credentials (``_terminal_user_credentials``).
    Returns the docker client, the exec id and the exec's socket.
    """
    try:
        import docker

        from_env = cast(Any, getattr(docker, "from_env", None))
        if from_env is None:
            raise RuntimeError("docker.from_env not available")
        docker_client = from_env(timeout=5)
    except Exception as e:
        raise _TerminalSetupError("Docker unavailable") from e
    try:
        try:
            from services.workspace_sandbox import ensure_workspace_container

            ensure_workspace_container(workspace_id, host_path)
        except Exception as e:
            raise _TerminalSetupError("Failed to create workspace container") from e
        cname = f"wsbox-{re.sub(r'[^a-z0-9]+', '-', workspace_id.lower()).strip('-') or 'workspace'}"
        try:
            container = docker_client.containers.get(cname)
            if container.status != "running":
                container.start()
        except Exception as e:
            raise _TerminalSetupError("Container unavailable") from e
        try:
            from services.workspace_sandbox import _home_for_uid, build_exec_env

            # A real HOME, from the sandbox's own passwd entry: bash reads
            # $HOME/.bashrc before the first prompt, and a home the user cannot
            # write (or /root, as a non-root user) made the shell open with
            # permission errors and no history. TERM is what makes xterm work.
            terminal_env = build_exec_env(home=_home_for_uid(container, SANDBOX_UID), extra=user_env)
            terminal_env["TERM"] = "xterm-256color"
            terminal_env.setdefault("LANG", "C.UTF-8")
            exec_id = docker_client.api.exec_create(
                cname,
                cmd=["/bin/bash", "-i"],
                environment=terminal_env,
                user=f"{SANDBOX_UID}:{SANDBOX_GID}",
                workdir=host_path,
                tty=True,
                stdin=True,
                stdout=True,
                stderr=True,
            )["Id"]
        except Exception as e:
            raise _TerminalSetupError("Failed to create shell") from e
        try:
            sock = docker_client.api.exec_start(exec_id, tty=True, socket=True)
        except Exception as e:
            raise _TerminalSetupError("Failed to start shell") from e
    except _TerminalSetupError:
        with suppress(Exception):
            docker_client.close()
        raise
    return docker_client, exec_id, sock


@app.websocket("/ws/workspace/{workspace_id}/terminal")
async def websocket_terminal(
    websocket: WebSocket,
    workspace_id: str,
    token: str = ""  # query param for browser auth
):
    """
    WebSocket terminal for interactive shell access to a workspace container.

    Browser connects with `?token=<api_key>` in query string.
    Token is validated against Identity service's /api/users/me.

    Data protocol:
    - Client -> Server: raw text (terminal input) or JSON control:
      {"type": "resize", "width": 120, "height": 36}
    - Server -> Client: JSON with stdout data:
      {"type": "stdout", "data": "..."}
    """
    # ---- Authentication ----
    if not token:
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    user_ctx = None
    try:
        async with asyncio.timeout(5):
            async with get_client() as client:
                resp = await client.get(
                    f"{IDENTITY_SVC_URL}/api/users/me",
                    headers={"Authorization": f"Bearer {token}"}
                )
                if resp.status != 200:
                    await websocket.close(code=1008, reason="Invalid token")
                    return
                user_data = await resp.json()
                user_ctx = {
                    "user": user_data.get("username", "default"),
                    "is_admin": user_data.get("is_admin", False)
                }
        # The terminal runs with this person's own integrations (their GitHub
        # token, their Nextcloud login), resolved by Identity, never the
        # service's. The sandbox container itself carries none.
        terminal_creds = await _terminal_user_credentials(token)
    except _TerminalSetupError as e:
        log.warning(f"[terminal] {e.reason}: {e.__cause__ or e}")
        await websocket.close(code=1011, reason=e.reason)
        return
    except Exception as e:
        log.warning(f"[terminal] Auth error: {e}")
        await websocket.close(code=1011, reason="Auth service unavailable")
        return

    # ---- Accept WebSocket ----
    await websocket.accept()

    # ---- Resolve workspace ----
    try:
        ref = WorkspaceRef(workspace_id=workspace_id, user_context=user_ctx)
        ws_data = await asyncio.get_event_loop().run_in_executor(
            None, _resolve_workspace, ref
        )
        host_path = ws_data.get("resolved_path") or "/workspaces/default"
    except HTTPException as he:
        log.error(f"[terminal] Workspace resolution failed: {he.detail}")
        await websocket.close(code=1009, reason=he.detail[:120])
        return
    except Exception as e:
        log.error(f"[terminal] Failed to resolve workspace: {e}")
        await websocket.close(code=1009, reason="Workspace resolution failed")
        return

    # ---- Container and shell ----
    # Docker calls block, sometimes for seconds (creating the container, a slow
    # daemon); made here on the event loop they stalled every other request.
    try:
        docker_client, exec_id, sock = await asyncio.to_thread(
            _open_terminal_exec, workspace_id, host_path, terminal_creds
        )
    except _TerminalSetupError as e:
        log.error(f"[terminal] {e.reason}: {e.__cause__ or e}")
        await websocket.close(code=1011, reason=e.reason)
        return

    # ---- Start streaming ----
    try:
        # Helper to send stdout to client
        # Output arrives in 4 KiB reads, which split multi-byte characters
        # (box drawing, emoji, accented names) between two reads; decoding each
        # read on its own turned both halves into replacement characters.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

        async def send_to_client(data: bytes):
            text = decoder.decode(data)
            if not text:
                return
            with suppress(Exception):
                await websocket.send_text(json.dumps({"type": "stdout", "data": text}))

        input_warning_logged = False
        # Set once the browser is gone. The socket reader checks it after every
        # read timeout (5 s); without it, it waited for output forever.
        session_over = asyncio.Event()

        # Read from socket and forward to websocket
        async def read_socket():
            """Forward the shell's output until the exec socket really ends.

            A timed-out read is not the end of the session, and it must not go
            through the ``SocketIO`` wrapper either. The wrapper marks itself as
            timed out after the first timeout and then refuses every later read
            with "cannot read from timed out object", which stopped output at
            the first quiet moment even though the shell was alive -- what the
            reader saw as keystrokes that stopped registering, because nothing
            typed was ever echoed back. The raw socket underneath stays usable
            across a timeout, so that is what is read.
            """
            loop = asyncio.get_event_loop()
            source = getattr(sock, "_sock", None) or sock
            while not session_over.is_set():
                try:
                    data = await loop.run_in_executor(None, source.recv, 4096)
                    if not data:
                        break
                    await send_to_client(data)
                except TimeoutError:
                    # Nothing to read yet, and the socket stays usable.
                    continue
                except Exception as e:
                    log.warning(f"[terminal] socket read error: {e}")
                    break

        # Read from websocket and forward to exec stdin
        async def read_websocket():
            nonlocal input_warning_logged
            try:
                async for msg in websocket.iter_text():
                    is_ctrl = False
                    if msg.startswith("{"):
                        try:
                            ctrl = json.loads(msg)
                            if isinstance(ctrl, dict) and ctrl.get("type") == "resize":
                                is_ctrl = True
                                width = ctrl.get("width", 80)
                                height = ctrl.get("height", 24)
                                with suppress(Exception):
                                    await asyncio.to_thread(docker_client.api.exec_resize, exec_id, width=width, height=height)
                        except Exception:
                            pass
                    if not is_ctrl:
                        # Raw input - send to exec stdin
                        try:
                            # docker-py 7.x exec_start(socket=True) returns a read-only
                            # SocketIO; use the underlying raw socket for writing
                            raw = getattr(sock, "_sock", None)
                            if raw is not None:
                                raw.sendall(msg.encode())
                            else:
                                sock.write(msg.encode())
                        except Exception as e:
                            # A dropped keystroke used to vanish here. Say it
                            # once per session: every later keystroke will fail
                            # the same way, and a per-keystroke warning would
                            # bury the first one.
                            if not input_warning_logged:
                                input_warning_logged = True
                                log.warning(f"[terminal] could not send input to the shell: {e}")
            except Exception as e:
                log.warning(f"[terminal] websocket read error: {e}")
            finally:
                session_over.set()

        # Run both directions; when either ends (the browser left, or the shell
        # exited) the other stops too, so the cleanup below always runs.
        await until_either_ends(read_socket(), read_websocket())

    except Exception as e:
        log.error(f"[terminal] streaming error: {e}")
    finally:
        # Cleanup. Shutting the socket down closes the shell's input, so bash
        # gets end-of-file and exits; closing alone left it running. (Docker
        # has no "kill exec" call: the exec_kill used here never existed.)
        if sock:
            raw = getattr(sock, "_sock", None)
            if raw is not None:
                with suppress(Exception):
                    raw.shutdown(socket.SHUT_RDWR)
            with suppress(Exception):
                sock.close()
        with suppress(Exception):
            docker_client.close()
        with suppress(Exception):
            await websocket.close()


# --- Deleting a person, and finding workspaces they left behind --------------
@app.post("/internal/users/{username}/purge")
def internal_purge_user(
    username: str,
    x_internal_secret: str | None = Header(default=None),
):
    """Delete the person's private workspaces; leave shared and system ones."""
    _require_internal_secret(x_internal_secret)
    from sqlalchemy import delete, or_

    from services.workspace_runtime.models import WorkspaceSyncEntry

    name = (username or "").strip().lower()
    counts: dict[str, int] = {}
    if not name:
        return {"service": "workspace_runtime", "username": username, "removed": counts}
    with Session(engine) as session:
        private = session.exec(
            select(Workspace).where(Workspace.scope == "user", Workspace.owner_user == name)
        ).all()
        private_ids = {workspace.id for workspace in private}
        ids = list(private_ids)
        if ids:
            removed = session.execute(delete(WorkspaceSyncEntry).where(WorkspaceSyncEntry.workspace_id.in_(ids)))
            counts["workspacesyncentry"] = int(removed.rowcount or 0)
            for workspace in private:
                session.delete(workspace)
            counts["workspace"] = len(private)
        shared = session.exec(
            select(Workspace).where(or_(Workspace.owner_user == name, Workspace.sync_owner == name))
        ).all()
        for workspace in shared:
            if workspace.id in private_ids:
                continue
            if workspace.sync_owner == name:
                workspace.sync_owner = None
                counts["workspace.sync_owner_cleared"] = counts.get("workspace.sync_owner_cleared", 0) + 1

        # Drop the user's per-user quota row so a deleted person no longer lingers
        # in the admin Storage & Quotas table. Match the lower-cased name the
        # function already computes, and also the exact username as given, since
        # quota rows are saved under the name as typed (which may not be lower-case).
        removed_quota = session.execute(
            delete(UserWorkspaceQuota).where(
                or_(UserWorkspaceQuota.username == name, UserWorkspaceQuota.username == username)
            )
        )
        counts["userworkspacequota"] = int(removed_quota.rowcount or 0)
        session.commit()

    # Remove managed backing folders for the user's private workspaces.
    for workspace in private:
        files_removed, _ = _remove_workspace_folder(workspace)
        if files_removed:
            counts["workspace_folder_removed"] = counts.get("workspace_folder_removed", 0) + 1

    return {"service": "workspace_runtime", "username": username, "removed": counts}


class _OrphanRequest(BaseModel):
    usernames: list[str] = []
    clean: bool = False


def _workspace_orphans(session: Session, known: set[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    values = [
        v[0] if hasattr(v, "_mapping") else v
        for v in session.exec(
            select(Workspace.owner_user).where(Workspace.scope == "user").distinct()
        ).all()
    ]
    values = [v for v in values if v and v not in known]
    if values:
        found["workspace.owner_user"] = sorted(set(values))
    owners = [
        v[0] if hasattr(v, "_mapping") else v
        for v in session.exec(select(Workspace.sync_owner).distinct()).all()
    ]
    owners = [v for v in owners if v and v not in known]
    if owners:
        found["workspace.sync_owner"] = sorted(set(owners))

    # Detect workspace folders on disk with no corresponding registry row.
    managed_root = get_workspace_root() / "users"
    if managed_root.exists():
        known_ws_ids: set[str] = set()
        for ws in session.exec(select(Workspace)).all():
            known_ws_ids.add(ws.id)
        orphan_folders: list[str] = []
        for user_dir in managed_root.iterdir():
            if not user_dir.is_dir():
                continue
            for ws_dir in user_dir.iterdir():
                if not ws_dir.is_dir():
                    continue
                if ws_dir.name not in known_ws_ids:
                    orphan_folders.append(str(ws_dir))
        if orphan_folders:
            found["workspace.orphan_folders"] = sorted(orphan_folders)

    return found


@app.post("/internal/orphans")
def internal_orphans(
    body: _OrphanRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    known = {name.strip().lower() for name in body.usernames if name and name.strip()}
    with Session(engine) as session:
        orphans = _workspace_orphans(session, known)
    cleaned = 0
    if body.clean:
        for names in orphans.values():
            for name in names:
                if name.lower() not in known:
                    internal_purge_user(name, x_internal_secret)
                    cleaned += 1
    return {"service": "workspace_runtime", "orphans": orphans, "cleaned": cleaned}


# ---------------------------------------------------------------------------
# Zero-secret Auth-Broker for Alpaca Curator (opted-in privacy == "dev" only)
# ---------------------------------------------------------------------------


class _BrokerLeaseRequest(BaseModel):
    workspace_id: str
    branch: str = ""
    issued_by: str = "gateway"
    ttl_seconds: int = 3600


class _BrokerTestsRequest(BaseModel):
    runner: str = "pytest"
    targets: list[str] = Field(default_factory=list)
    timeout_seconds: int = Field(default=180, ge=5, le=600)


class _BrokerGitPushRequest(BaseModel):
    branch: str
    remote: str = "origin"


def _load_dev_workspace(workspace_id: str) -> tuple[Workspace, Path]:
    with Session(engine) as session:
        ws = session.get(Workspace, workspace_id)
        if not ws:
            ws = session.get(Workspace, _normalize_workspace_slug(workspace_id))
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        if getattr(ws, "privacy", "private") != "dev":
            raise HTTPException(
                status_code=403,
                detail=f"Workspace '{ws.id}' is private (local-only) and cannot use the Curator broker.",
            )
        if str(getattr(ws, "sync_mode", "") or "").lower() == "nextcloud":
            raise HTTPException(
                status_code=403,
                detail="Nextcloud-synced workspaces cannot use the Curator broker.",
            )
        ws_dir = resolve_safe_path(get_workspace_root(), ws.local_path or "", must_exist=True)
        return ws, ws_dir


@app.post("/internal/curator-broker/leases")
def create_curator_broker_lease(
    body: _BrokerLeaseRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Mint a short-lived, workspace-scoped Auth-Broker lease (internal gateway only)."""
    _require_internal_secret(x_internal_secret)
    from services.workspace_runtime import curator_broker

    ws, _ = _load_dev_workspace(body.workspace_id)
    lease = curator_broker.mint_lease(
        ws.id,
        branch=body.branch,
        issued_by=body.issued_by,
        ttl_seconds=body.ttl_seconds,
    )
    return {"status": "SUCCESS", **lease}


@app.delete("/internal/curator-broker/leases/{lease_id}")
def revoke_curator_broker_lease(
    lease_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    from services.workspace_runtime import curator_broker

    curator_broker.revoke_lease(lease_id)
    return {"status": "SUCCESS", "revoked": lease_id}


@app.get("/curator-broker/{workspace_id}/status")
def curator_broker_status(
    workspace_id: str,
    authorization: str | None = Header(default=None),
):
    from services.workspace_runtime import curator_broker

    ws, ws_dir = _load_dev_workspace(workspace_id)
    curator_broker.verify_lease(authorization, ws.id)
    return curator_broker.broker_status(ws_dir, ws)


@app.post("/curator-broker/{workspace_id}/tests")
def curator_broker_tests(
    workspace_id: str,
    body: _BrokerTestsRequest,
    authorization: str | None = Header(default=None),
):
    from services.workspace_runtime import curator_broker

    ws, ws_dir = _load_dev_workspace(workspace_id)
    curator_broker.verify_lease(authorization, ws.id)
    return curator_broker.broker_run_tests(
        ws_dir,
        ws,
        runner_kind=body.runner,
        targets=body.targets,
        timeout_seconds=body.timeout_seconds,
    )


@app.post("/curator-broker/{workspace_id}/git/push")
def curator_broker_git_push(
    workspace_id: str,
    body: _BrokerGitPushRequest,
    authorization: str | None = Header(default=None),
):
    from services.workspace_runtime import curator_broker

    ws, ws_dir = _load_dev_workspace(workspace_id)
    lease = curator_broker.verify_lease(authorization, ws.id)
    return curator_broker.broker_git_push(
        ws_dir,
        ws,
        branch=body.branch,
        leased_branch=str(lease.get("branch") or ""),
        remote=body.remote,
    )
