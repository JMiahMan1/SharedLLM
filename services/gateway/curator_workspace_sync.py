"""Event-driven sync worker: Alpaca Curator runs -> Workspaces artifacts.

The worker is the only writer of ``curator/run-<job_id>/`` artifacts (see
``services.gateway.curator_workspace_artifacts`` for the contract). It:

1. reads Curator job state and event history through the gateway's existing
   Curator client (``harness_bridge._curator_http``, which resolves
   ``CURATOR_URL``/``CURATOR_TOKEN`` from the environment - never hardcoded
   here, and the token never leaves the gateway);
2. renders the three artifacts as pure functions of that data;
3. writes only the files whose content actually changed, through the existing
   workspace file API (``workspace_api``), in the order
   progress -> TODO -> run.json so the cursor-bearing run.json is the commit
   marker of each update;
4. keeps the per-workspace link registry (``curator/links.json``) as the
   authoritative record of which jobs a workspace follows, with optimistic
   concurrency (expected-sha256) and one retry on conflict.

Idempotency: rendering is deterministic and the sync cursor
(``last_event_sequence``) lives in run.json itself, so a repeated sync over
unchanged Curator data writes nothing and a lost Redis index can never
duplicate or lose events.

Link discovery for the periodic loop uses a best-effort Redis index
(``curator_workspace:links``). The index is a cache, not a store: if Redis is
unavailable or flushed, periodic syncing degrades to a no-op until the next
link/sync operation repopulates it, while on-demand syncs (routes) and the
authoritative ``curator/links.json`` keep working.

Curator unavailable (not configured, offline, erroring) is never fatal: each
sync reports a structured result and leaves the artifacts untouched.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from services.gateway import workspace_api
from services.gateway.curator_workspace_artifacts import (
    ARTIFACT_WRITE_ORDER,
    LINKS_FILE,
    PROGRESS_MD_NAME,
    RUN_JSON_NAME,
    TODO_MD_NAME,
    LinksFileError,
    build_artifacts,
    events_cursor,
    parse_links_file,
    parse_run_json,
    progress_path,
    render_links_file,
    run_json_path,
    todo_path,
    validate_job_id,
    validate_workspace_id,
)

log = logging.getLogger("gateway.curator_workspace_sync")

#: Redis hash backing the best-effort link index for the periodic loop.
LINK_INDEX_KEY = "curator_workspace:links"
_FIELD_SEP = "\x1f"

#: Bounded event fetch: pages of this size, at most this many events total.
EVENTS_PAGE_LIMIT = 500
EVENTS_MAX_TOTAL = 5000

#: Artifact reads allow more than the 60 KB default; renders are capped well
#: under this so a read-back is never truncated.
ARTIFACT_READ_BYTES = 250_000

class CuratorUnavailable(RuntimeError):
    """Curator could not be reached or answered an error (never fatal)."""


class SyncError(RuntimeError):
    """A sync step failed in a way the caller should surface (e.g. conflict)."""


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("[curator-workspace] %s=%r is not an integer; using %s", name, raw, default)
        return default


SYNC_INTERVAL_S = _env_int("CURATOR_ARTIFACT_SYNC_INTERVAL_S", 300)


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds")


async def _to_thread(fn, *args, **kwargs):
    """Run a blocking call off the event loop (patchable seam for tests)."""
    return await asyncio.to_thread(fn, *args, **kwargs)


# ---------------------------------------------------------------------------
# Curator transport (existing gateway client config; no credentials here)
# ---------------------------------------------------------------------------


async def _curator_http(method: str, path: str, *, payload: dict[str, Any] | None = None, timeout: float = 15.0):
    """Seam around the gateway's authenticated Curator client.

    Delegates to ``harness_bridge._curator_http`` so CURATOR_URL/CURATOR_TOKEN
    resolution lives in exactly one place. Raises ``RuntimeError`` when Curator
    is not configured; connection problems surface as aiohttp errors.
    """
    from services.gateway import harness_bridge

    return await harness_bridge._curator_http(method, path, payload=payload, timeout=timeout)


async def fetch_job(job_id: str) -> dict[str, Any] | None:
    """One Curator job row; ``None`` when the job does not exist.

    Raises ``CuratorUnavailable`` when Curator is unconfigured, offline, or
    answers an error - callers translate that into a structured result.
    """
    try:
        status, body = await _curator_http("GET", f"/api/jobs/{quote(job_id, safe='')}")
    except RuntimeError as exc:
        raise CuratorUnavailable(str(exc)) from exc
    except Exception as exc:  # aiohttp connection/timeout errors and friends
        raise CuratorUnavailable(f"Curator request failed: {exc}") from exc
    if status == 404:
        return None
    if status >= 400 or not isinstance(body, dict):
        raise CuratorUnavailable(f"Curator returned HTTP {status} for job {job_id}")
    return body


async def _fetch_all_events(job_id: str) -> list[dict[str, Any]]:
    """The job's full non-heartbeat event history, oldest first (bounded)."""
    events: list[dict[str, Any]] = []
    after = 0
    while True:
        path = (
            f"/api/jobs/{quote(job_id, safe='')}/events"
            f"?after={after}&limit={EVENTS_PAGE_LIMIT}&hide_heartbeats=true"
        )
        try:
            status, body = await _curator_http("GET", path)
        except RuntimeError as exc:
            raise CuratorUnavailable(str(exc)) from exc
        except Exception as exc:
            raise CuratorUnavailable(f"Curator request failed: {exc}") from exc
        if status == 404:
            # The job vanished between the job fetch and this one: treat the
            # whole sync as retryable rather than rendering a partial digest.
            raise CuratorUnavailable(f"Curator job {job_id} disappeared during event fetch")
        if status >= 400 or not isinstance(body, dict):
            raise CuratorUnavailable(f"Curator returned HTTP {status} for events of job {job_id}")
        batch = [event for event in (body.get("events") or []) if isinstance(event, dict)]
        events.extend(batch)
        next_after = body.get("next_after")
        if (
            not batch
            or not isinstance(next_after, int)
            or next_after <= after
            or len(events) >= EVENTS_MAX_TOTAL
        ):
            break
        after = next_after
    events.sort(key=lambda event: int(event.get("sequence") or 0))
    return events


# ---------------------------------------------------------------------------
# Workspace file access (existing workspace API; permission-enforced there)
# ---------------------------------------------------------------------------


def is_missing_file(exc: workspace_api.WorkspaceError) -> bool:
    """True when the workspace answered 'no such file' (vs. a real failure)."""
    if isinstance(exc, workspace_api.WorkspaceFileNotFound):
        return True
    # workspace_runtime answers 400 "Path is not a file: ..." for a missing
    # path (404 is reserved for a missing workspace itself), and the gateway
    # client maps that to a plain WorkspaceError - so match the message too.
    return "Path is not a file" in str(exc)


async def _read_text(workspace_id: str, path: str, user: str, *, max_bytes: int | None = None) -> str | None:
    """One workspace file's text, or ``None`` when it does not exist yet."""
    try:
        if max_bytes is None:
            return await workspace_api.read_text_exact(workspace_id, path, user=user)
        return await workspace_api.read_file(workspace_id, path, user=user, max_bytes=max_bytes)
    except workspace_api.WorkspaceError as exc:
        if is_missing_file(exc):
            return None
        raise


async def _read_existing_artifacts(
    workspace_id: str, job_id: str, user: str
) -> dict[str, str | None]:
    existing: dict[str, str | None] = {}
    for name, path in (
        (RUN_JSON_NAME, run_json_path(job_id)),
        (TODO_MD_NAME, todo_path(job_id)),
        (PROGRESS_MD_NAME, progress_path(job_id)),
    ):
        existing[name] = await _read_text(workspace_id, path, user, max_bytes=ARTIFACT_READ_BYTES)
    return existing


async def _write_artifacts(
    workspace_id: str,
    job_id: str,
    user: str,
    rendered: dict[str, str],
    existing: dict[str, str | None],
    changed: list[str],
) -> list[str]:
    """Write the changed artifacts in commit order; returns what was written.

    Each write carries an expected sha256 (the content just read, or the
    create-only sentinel for new files), so a concurrent editor wins and the
    caller retries instead of clobbering.
    """
    paths = {
        RUN_JSON_NAME: run_json_path(job_id),
        TODO_MD_NAME: todo_path(job_id),
        PROGRESS_MD_NAME: progress_path(job_id),
    }
    written: list[str] = []
    for name in ARTIFACT_WRITE_ORDER:
        if name not in changed:
            continue
        current = existing.get(name)
        expected = (
            workspace_api.sha256(current) if isinstance(current, str) else workspace_api.CREATE_ONLY
        )
        await workspace_api.write_file(
            workspace_id,
            paths[name],
            rendered[name],
            expected_sha256=expected,
            user=user,
        )
        written.append(name)
    return written


# ---------------------------------------------------------------------------
# Link registry (curator/links.json - authoritative, in the workspace tree)
# ---------------------------------------------------------------------------


async def read_links(workspace_id: str, user: str) -> list[dict[str, Any]]:
    """The workspace's link registry; ``[]`` when the file does not exist."""
    workspace_id = validate_workspace_id(workspace_id)
    text = await _read_text(workspace_id, LINKS_FILE, user)
    return parse_links_file(text)


async def add_link(workspace_id: str, job_id: str, user: str) -> dict[str, Any]:
    """Register a job link (idempotent). Returns ``{link, created}``.

    Compare-and-swap on the links file with one retry: a concurrent registry
    edit is re-read and re-applied, never clobbered.
    """
    workspace_id = validate_workspace_id(workspace_id)
    job_id = validate_job_id(job_id)
    for attempt in (1, 2):
        text = await _read_text(workspace_id, LINKS_FILE, user)
        links = parse_links_file(text)
        existing = next((link for link in links if link["job_id"] == job_id), None)
        if existing is not None:
            return {"link": existing, "created": False}
        record = {"job_id": job_id, "linked_by": user, "linked_at": _now_iso()}
        content = render_links_file([*links, record])
        expected = workspace_api.sha256(text) if text is not None else workspace_api.CREATE_ONLY
        try:
            await workspace_api.write_file(
                workspace_id, LINKS_FILE, content, expected_sha256=expected, user=user
            )
        except workspace_api.WorkspaceConflict:
            if attempt == 2:
                raise SyncError(f"{LINKS_FILE} keeps changing; retry the link operation") from None
            continue
        except workspace_api.WorkspaceError:
            raise
        await _index_upsert({"workspace_id": workspace_id, **record})
        return {"link": record, "created": True}
    raise SyncError(f"{LINKS_FILE} keeps changing; retry the link operation")


async def remove_link(workspace_id: str, job_id: str, user: str) -> bool:
    """Drop a job link; ``False`` when it was not linked. Artifacts remain."""
    workspace_id = validate_workspace_id(workspace_id)
    job_id = validate_job_id(job_id)
    for attempt in (1, 2):
        text = await _read_text(workspace_id, LINKS_FILE, user)
        links = parse_links_file(text)
        remaining = [link for link in links if link["job_id"] != job_id]
        if len(remaining) == len(links):
            return False
        content = render_links_file(remaining)
        expected = workspace_api.sha256(text) if text is not None else workspace_api.CREATE_ONLY
        try:
            await workspace_api.write_file(
                workspace_id, LINKS_FILE, content, expected_sha256=expected, user=user
            )
        except workspace_api.WorkspaceConflict:
            if attempt == 2:
                raise SyncError(f"{LINKS_FILE} keeps changing; retry the unlink operation") from None
            continue
        except workspace_api.WorkspaceError:
            raise
        await _index_drop(workspace_id, job_id)
        return True
    raise SyncError(f"{LINKS_FILE} keeps changing; retry the unlink operation")


# ---------------------------------------------------------------------------
# Best-effort Redis link index (discovery cache for the periodic loop)
# ---------------------------------------------------------------------------


def _redis():
    """Redis connection seam (patchable in tests via gateway_cache.get_redis)."""
    from services.gateway import cache as gateway_cache

    return gateway_cache.get_redis()


def _index_field(workspace_id: str, job_id: str) -> str:
    return f"{workspace_id}{_FIELD_SEP}{job_id}"


async def _index_upsert(entry: dict[str, Any]) -> None:
    """Cache one link in the discovery index; failures are non-fatal."""
    workspace_id = str(entry.get("workspace_id") or "")
    job_id = str(entry.get("job_id") or "")
    if not workspace_id or not job_id:
        return
    try:
        await _to_thread(
            _redis().hset,
            LINK_INDEX_KEY,
            mapping={_index_field(workspace_id, job_id): json.dumps(entry, default=str)},
        )
    except Exception as exc:  # pragma: no cover - best-effort cache
        log.debug("[curator-workspace] link index upsert skipped: %s", exc)


async def _index_drop(workspace_id: str, job_id: str) -> None:
    try:
        await _to_thread(_redis().hdel, LINK_INDEX_KEY, _index_field(workspace_id, job_id))
    except Exception as exc:  # pragma: no cover - best-effort cache
        log.debug("[curator-workspace] link index drop skipped: %s", exc)


async def _index_entries() -> list[dict[str, Any]]:
    """All cached link entries; ``[]`` when Redis is unavailable or empty."""
    try:
        raw = await _to_thread(_redis().hgetall, LINK_INDEX_KEY)
    except Exception as exc:  # pragma: no cover - best-effort cache
        log.debug("[curator-workspace] link index unreadable: %s", exc)
        return []
    entries: list[dict[str, Any]] = []
    values = raw.values() if isinstance(raw, dict) else (raw or [])
    for value in values:
        try:
            entry = json.loads(value)
        except (TypeError, ValueError):
            continue
        if isinstance(entry, dict) and entry.get("workspace_id") and entry.get("job_id"):
            entries.append(entry)
    return entries


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------


async def sync_link(
    workspace_id: str,
    link: dict[str, Any],
    *,
    user: str | None = None,
) -> dict[str, Any]:
    """Synchronize one linked job's artifacts into its workspace.

    Writes as the linking user (``linked_by``), whose workspace access was
    verified at link time; a later loss of access surfaces as a structured
    error result instead of a silent permission change. Never raises for
    Curator-side problems - those become ``status`` values.
    """
    workspace_id = validate_workspace_id(workspace_id)
    job_id = validate_job_id(link.get("job_id"))
    actor = str(user or link.get("linked_by") or "").strip() or "default"

    job = await fetch_job(job_id)
    if job is None:
        return {"job_id": job_id, "workspace_id": workspace_id, "status": "job_missing"}
    events = await _fetch_all_events(job_id)
    existing = await _read_existing_artifacts(workspace_id, job_id, actor)
    rendered = build_artifacts(
        job_id=job_id,
        workspace_id=workspace_id,
        job=job,
        events=events,
        previous_todo=existing.get(TODO_MD_NAME),
    )
    changed = [name for name in rendered if rendered[name] != existing.get(name)]
    cursor = events_cursor(events)
    if not changed:
        return {
            "job_id": job_id,
            "workspace_id": workspace_id,
            "status": "unchanged",
            "state": job.get("state"),
            "last_event_sequence": cursor,
            "event_count": len(events),
            "changed": [],
        }
    try:
        written = await _write_artifacts(workspace_id, job_id, actor, rendered, existing, changed)
    except workspace_api.WorkspaceConflict:
        # One retry: re-read the current files, re-render (preserving any TODO
        # edits that landed meanwhile), and write again.
        existing = await _read_existing_artifacts(workspace_id, job_id, actor)
        rendered = build_artifacts(
            job_id=job_id,
            workspace_id=workspace_id,
            job=job,
            events=events,
            previous_todo=existing.get(TODO_MD_NAME),
        )
        changed = [name for name in rendered if rendered[name] != existing.get(name)]
        written = await _write_artifacts(workspace_id, job_id, actor, rendered, existing, changed)
    await _index_upsert(
        {
            "workspace_id": workspace_id,
            "job_id": job_id,
            "linked_by": link.get("linked_by") or actor,
            "linked_at": link.get("linked_at") or "",
            "last_synced_at": _now_iso(),
            "last_status": "synced",
            "last_event_sequence": cursor,
        }
    )
    return {
        "job_id": job_id,
        "workspace_id": workspace_id,
        "status": "synced",
        "state": job.get("state"),
        "last_event_sequence": cursor,
        "event_count": len(events),
        "changed": written,
    }


async def read_artifacts(workspace_id: str, job_id: str, *, user: str) -> dict[str, Any]:
    """The current artifact view for one run, read as ``user``.

    ``run`` is the parsed run.json (``None`` when never synced); ``todo`` and
    ``progress`` are the raw markdown texts (``None`` when absent).
    """
    workspace_id = validate_workspace_id(workspace_id)
    job_id = validate_job_id(job_id)
    existing = await _read_existing_artifacts(workspace_id, job_id, user)
    return {
        "run": parse_run_json(existing.get(RUN_JSON_NAME)) or None,
        "todo": existing.get(TODO_MD_NAME),
        "progress": existing.get(PROGRESS_MD_NAME),
    }


async def sync_workspace(
    workspace_id: str,
    *,
    job_id: str | None = None,
    user: str,
) -> dict[str, Any]:
    """Sync every link of one workspace (or one job). Per-link isolation."""
    workspace_id = validate_workspace_id(workspace_id)
    links = await read_links(workspace_id, user)
    if job_id:
        job_id = validate_job_id(job_id)
        links = [link for link in links if link["job_id"] == job_id]
        if not links:
            raise SyncError(f"job {job_id} is not linked to workspace {workspace_id}")
    results: list[dict[str, Any]] = []
    for link in links:
        try:
            results.append(await sync_link(workspace_id, link))
        except CuratorUnavailable as exc:
            results.append({"job_id": link.get("job_id"), "status": "curator_unavailable", "detail": str(exc)})
        except (workspace_api.WorkspaceError, SyncError, LinksFileError, ValueError) as exc:
            results.append({"job_id": link.get("job_id"), "status": "error", "detail": str(exc)})
    return {"workspace_id": workspace_id, "results": results}


async def sync_all_linked() -> list[dict[str, Any]]:
    """Periodic entry point: sync every link known to the best-effort index.

    The index is a cache, so each entry is re-validated against the workspace's
    authoritative ``curator/links.json`` before syncing (an unlinked job is
    skipped, never resurrected). Redis being down yields an empty list.
    """
    entries = await _index_entries()
    if not entries:
        return []
    by_workspace: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        by_workspace.setdefault(str(entry["workspace_id"]), []).append(entry)
    results: list[dict[str, Any]] = []
    for workspace_id, workspace_entries in sorted(by_workspace.items()):
        actor = str(workspace_entries[0].get("linked_by") or "").strip() or "default"
        try:
            links = await read_links(workspace_id, actor)
        except (workspace_api.WorkspaceError, LinksFileError, ValueError) as exc:
            log.debug("[curator-workspace] skip %s: %s", workspace_id, exc)
            continue
        linked_jobs = {link["job_id"] for link in links}
        for entry in workspace_entries:
            job_id = str(entry.get("job_id") or "")
            if job_id not in linked_jobs:
                continue
            try:
                results.append(await sync_link(workspace_id, {"job_id": job_id, "linked_by": actor}))
            except CuratorUnavailable as exc:
                log.debug("[curator-workspace] %s/%s curator unavailable: %s", workspace_id, job_id, exc)
            except Exception as exc:  # one bad link never stops the sweep
                log.warning("[curator-workspace] %s/%s sync failed: %s", workspace_id, job_id, exc)
    return results


async def run_periodic_sync() -> None:
    """The gateway lifespan loop: sync linked runs on an interval.

    Disabled when ``CURATOR_ARTIFACT_SYNC_INTERVAL_S`` is zero or negative.
    Every cycle is isolated; the loop itself never raises.
    """
    interval = SYNC_INTERVAL_S
    if interval <= 0:
        log.info("[curator-workspace] periodic sync disabled (CURATOR_ARTIFACT_SYNC_INTERVAL_S<=0)")
        return
    log.info("[curator-workspace] periodic sync every %ss", interval)
    while True:
        await asyncio.sleep(interval)
        try:
            results = await sync_all_linked()
            if results:
                log.debug("[curator-workspace] periodic sync: %s result(s)", len(results))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the loop must survive anything
            log.warning("[curator-workspace] periodic sync cycle failed: %s", exc)
