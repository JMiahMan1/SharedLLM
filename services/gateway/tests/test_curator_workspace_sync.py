"""Sync worker tests: mocked Curator + in-memory workspace file store.

Covers initial sync, repeated-sync idempotency, terminal/review/commit
updates, TODO local-edit preservation, conflict retry, job-missing and
Curator-unavailable handling, the link registry, and the best-effort Redis
link index. All fixtures are synthetic.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.common.tests.asyncio_stub import stub_sleep
from services.gateway import cache as gateway_cache
from services.gateway import curator_workspace_sync as sync
from services.gateway import workspace_api

# ---------------------------------------------------------------------------
# Synthetic Curator
# ---------------------------------------------------------------------------

JOB_ID = "job_test0000000001"
WS_ID = "ws-test-dev"
ACTOR = "tester"


def _job_row(**overrides):
    row = {
        "id": JOB_ID,
        "state": "running",
        "kind": "backend_agentic",
        "priority": 3,
        "lane": "main",
        "model": "test-model",
        "requested_model": "test-model",
        "worktree": "/app/data/curator/worktrees/SharedLLM-testws",
        "branch": f"curator/{JOB_ID}",
        "base_sha": "5282eeae8deadbeef",
        "brief_path": "/app/data/curator/briefs/x.md",
        "brief_sha": "sha256:abc123",
        "title": "Test job",
        "commits": 0,
        "last_commit": None,
        "attempts": 1,
        "fixups": [],
        "created_at": "2026-12-20T10:00:00+00:00",
        "updated_at": "2026-12-20T10:05:00+00:00",
        "started_at": "2026-12-20T10:01:00+00:00",
        "ended_at": None,
        "review": None,
    }
    row.update(overrides)
    return row


class FakeCurator:
    """Mutable in-memory stand-in for the Curator HTTP API."""

    def __init__(self):
        self.jobs: dict[str, dict[str, Any]] = {JOB_ID: _job_row()}
        self.events: dict[str, list[dict[str, Any]]] = {
            JOB_ID: [
                {"sequence": 1, "type": "JOB_STARTED", "payload": {"worktree": "/app/data/curator/worktrees/SharedLLM-testws", "base_sha": "5282eeae"}, "created_at": 1800000000.0},
            ]
        }
        self.calls: list[tuple[str, str]] = []
        self.status_override: int | None = None
        self.raise_error: Exception | None = None

    def add_event(self, sequence, event_type, payload=None):
        self.events.setdefault(JOB_ID, []).append(
            {"sequence": sequence, "type": event_type, "payload": payload or {}, "created_at": 1800000000.0 + sequence}
        )

    async def __call__(self, method, path, *, payload=None, timeout=15.0):
        self.calls.append((method, path))
        if self.raise_error is not None:
            raise self.raise_error
        if self.status_override is not None:
            return self.status_override, {"detail": "boom"}
        if path == f"/api/jobs/{JOB_ID}":
            job = self.jobs.get(JOB_ID)
            if job is None:
                return 404, {"detail": "no such job"}
            return 200, job
        if path.startswith(f"/api/jobs/{JOB_ID}/events"):
            query = dict(part.split("=", 1) for part in path.split("?", 1)[1].split("&") if "=" in part)
            after = int(query.get("after", "0"))
            batch = [e for e in self.events.get(JOB_ID, []) if e["sequence"] > after]
            return 200, {"job_id": JOB_ID, "count": len(batch), "events": batch, "next_after": batch[-1]["sequence"] if batch else after, "total_events": len(batch)}
        return 404, {"detail": "no such route"}


# ---------------------------------------------------------------------------
# In-memory workspace file store (patched at the workspace_api seam)
# ---------------------------------------------------------------------------


class FakeWorkspaceFS:
    def __init__(self):
        self.files: dict[tuple[str, str], str] = {}
        self.writes: list[tuple[str, str]] = []
        self.fail_write_once: set[str] = set()  # paths that conflict on first write

    def _missing(self, path: str) -> workspace_api.WorkspaceError:
        # Production shape: workspace_runtime answers 400 "Path is not a
        # file", which the gateway client maps to a plain WorkspaceError.
        return workspace_api.WorkspaceError(f"Could not read {path}: Path is not a file: {path}", 400)

    async def read_file(self, workspace_id, path, user="default", *, max_bytes=60_000):
        content = self.files.get((workspace_id, path))
        if content is None:
            raise self._missing(path)
        return content

    async def read_text_exact(self, workspace_id, path, *, user, max_bytes=60_000):
        return await self.read_file(workspace_id, path, user=user, max_bytes=max_bytes)

    async def write_file(self, workspace_id, path, content, *, expected_sha256=None, user="default", create_parents=True):
        if path in self.fail_write_once:
            self.fail_write_once.discard(path)
            raise workspace_api.WorkspaceConflict(f"Could not write {path}: changed", 409)
        existing = self.files.get((workspace_id, path))
        if expected_sha256 == workspace_api.CREATE_ONLY:
            if existing is not None:
                raise workspace_api.WorkspaceConflict(f"Could not write {path}: exists", 409)
        elif expected_sha256 is not None:
            if existing is None:
                raise workspace_api.WorkspaceConflict(f"Could not write {path}: missing", 409)
            if workspace_api.sha256(existing) != expected_sha256:
                raise workspace_api.WorkspaceConflict(f"Could not write {path}: changed", 409)
        self.files[(workspace_id, path)] = content
        self.writes.append((workspace_id, path))
        return {"status": "SUCCESS"}


@pytest.fixture()
def curator(monkeypatch):
    fake = FakeCurator()

    async def _http(method, path, *, payload=None, timeout=15.0):
        return await fake(method, path, payload=payload, timeout=timeout)

    monkeypatch.setattr(sync, "_curator_http", _http)
    return fake


@pytest.fixture()
def fs(monkeypatch):
    fake = FakeWorkspaceFS()
    monkeypatch.setattr(workspace_api, "read_file", fake.read_file)
    monkeypatch.setattr(workspace_api, "read_text_exact", fake.read_text_exact)
    monkeypatch.setattr(workspace_api, "write_file", fake.write_file)
    return fake


@pytest.fixture()
def redis_store(monkeypatch):
    import fakeredis

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return store


LINK = {"job_id": JOB_ID, "linked_by": ACTOR, "linked_at": "2026-12-20T10:00:00+00:00"}


# ---------------------------------------------------------------------------
# Sync behavior
# ---------------------------------------------------------------------------


class TestSyncLink:
    async def test_initial_sync_creates_three_artifacts(self, curator, fs, redis_store):
        result = await sync.sync_link(WS_ID, LINK)
        assert result["status"] == "synced"
        assert result["last_event_sequence"] == 1
        run_text = fs.files[(WS_ID, f"curator/run-{JOB_ID}/run.json")]
        todo_text = fs.files[(WS_ID, f"curator/run-{JOB_ID}/TODO.md")]
        progress_text = fs.files[(WS_ID, f"curator/run-{JOB_ID}/progress.md")]
        run = json.loads(run_text)
        assert run["state"] == "running"
        assert run["workspace_id"] == WS_ID
        assert run["worktree"] == "SharedLLM-testws"
        assert "/app/" not in run_text
        assert "Implement the brief" in todo_text
        assert "#1 JOB_STARTED" in progress_text
        assert len(result["changed"]) == 3

    async def test_repeated_sync_is_idempotent(self, curator, fs, redis_store):
        first = await sync.sync_link(WS_ID, LINK)
        writes_after_first = len(fs.writes)
        second = await sync.sync_link(WS_ID, LINK)
        assert first["status"] == "synced"
        assert second["status"] == "unchanged"
        assert second["changed"] == []
        assert len(fs.writes) == writes_after_first  # nothing rewritten
        assert second["last_event_sequence"] == 1

    async def test_new_commit_event_updates_artifacts(self, curator, fs, redis_store):
        await sync.sync_link(WS_ID, LINK)
        curator.jobs[JOB_ID].update({"commits": 1, "last_commit": "test commit", "updated_at": "2026-12-20T10:10:00+00:00"})
        curator.add_event(2, "COMMIT", {"subject": "test commit"})
        result = await sync.sync_link(WS_ID, LINK)
        assert result["status"] == "synced"
        assert result["last_event_sequence"] == 2
        run = json.loads(fs.files[(WS_ID, f"curator/run-{JOB_ID}/run.json")])
        assert run["commits"] == 1
        assert run["last_commit"] == "test commit"
        assert run["last_event_sequence"] == 2
        progress = fs.files[(WS_ID, f"curator/run-{JOB_ID}/progress.md")]
        assert "#2 COMMIT" in progress
        assert "test commit" in progress

    async def test_terminal_done_state(self, curator, fs, redis_store):
        curator.jobs[JOB_ID].update({"state": "done", "ended_at": "2026-12-20T11:00:00+00:00"})
        curator.add_event(2, "DONE", {})
        result = await sync.sync_link(WS_ID, LINK)
        assert result["status"] == "synced"
        run = json.loads(fs.files[(WS_ID, f"curator/run-{JOB_ID}/run.json")])
        assert run["state"] == "done"
        todo = fs.files[(WS_ID, f"curator/run-{JOB_ID}/TODO.md")]
        assert "- [x] Implement the brief" in todo

    async def test_review_verdict_recorded(self, curator, fs, redis_store):
        curator.jobs[JOB_ID].update({
            "state": "awaiting_review",
            "review": {"decision": "accept", "round": 1, "created_at": "2026-12-20T11:00:00+00:00", "note": "looks good"},
        })
        curator.add_event(2, "AI_REVIEW_FINDINGS", {"issues": [{"severity": "low"}]})
        await sync.sync_link(WS_ID, LINK)
        run = json.loads(fs.files[(WS_ID, f"curator/run-{JOB_ID}/run.json")])
        assert run["review"]["decision"] == "accept"
        assert run["review"]["round"] == 1

    async def test_job_missing_is_structured(self, curator, fs, redis_store):
        del curator.jobs[JOB_ID]
        result = await sync.sync_link(WS_ID, LINK)
        assert result == {"job_id": JOB_ID, "workspace_id": WS_ID, "status": "job_missing"}
        assert fs.writes == []

    async def test_curator_unconfigured_raises_unavailable(self, curator, fs, redis_store, monkeypatch):
        async def _unconfigured(method, path, *, payload=None, timeout=15.0):
            raise RuntimeError("CURATOR_URL is not configured in gateway.")

        monkeypatch.setattr(sync, "_curator_http", _unconfigured)
        with pytest.raises(sync.CuratorUnavailable):
            await sync.sync_link(WS_ID, LINK)
        assert fs.writes == []

    async def test_curator_http_error_is_unavailable(self, curator, fs, redis_store):
        curator.status_override = 500
        with pytest.raises(sync.CuratorUnavailable):
            await sync.sync_link(WS_ID, LINK)
        assert fs.writes == []

    async def test_curator_connection_error_is_unavailable(self, curator, fs, redis_store):
        curator.raise_error = ConnectionError("connection refused")
        with pytest.raises(sync.CuratorUnavailable):
            await sync.sync_link(WS_ID, LINK)

    async def test_todo_local_edits_survive_sync(self, curator, fs, redis_store):
        await sync.sync_link(WS_ID, LINK)
        todo_path = f"curator/run-{JOB_ID}/TODO.md"
        edited = fs.files[(WS_ID, todo_path)].replace("- [ ] Implement the brief", "- [x] Implement the brief")
        edited = edited.replace("(free-form notes; sync preserves everything under this heading)", "checked by hand")
        fs.files[(WS_ID, todo_path)] = edited
        curator.add_event(2, "COMMIT", {"subject": "later commit"})
        result = await sync.sync_link(WS_ID, LINK)
        assert result["status"] == "synced"
        todo = fs.files[(WS_ID, todo_path)]
        assert "- [x] Implement the brief" in todo  # local check kept
        assert "checked by hand" in todo  # notes kept

    async def test_write_conflict_retries_once(self, curator, fs, redis_store):
        fs.fail_write_once.add(f"curator/run-{JOB_ID}/progress.md")
        result = await sync.sync_link(WS_ID, LINK)
        assert result["status"] == "synced"
        assert (WS_ID, f"curator/run-{JOB_ID}/progress.md") in fs.files

    async def test_persistent_conflict_raises(self, curator, fs, redis_store, monkeypatch):
        async def _always_conflict(*args, **kwargs):
            raise workspace_api.WorkspaceConflict("Could not write: changed", 409)

        monkeypatch.setattr(workspace_api, "write_file", _always_conflict)
        with pytest.raises(workspace_api.WorkspaceConflict):
            await sync.sync_link(WS_ID, LINK)

    async def test_run_json_written_last(self, curator, fs, redis_store):
        await sync.sync_link(WS_ID, LINK)
        artifact_writes = [path for _, path in fs.writes if path.startswith("curator/run-")]
        assert artifact_writes[-1].endswith("run.json")  # cursor is the commit marker


# ---------------------------------------------------------------------------
# Link registry (curator/links.json)
# ---------------------------------------------------------------------------


class TestLinkRegistry:
    async def test_add_and_remove_roundtrip(self, fs, redis_store):
        result = await sync.add_link(WS_ID, JOB_ID, ACTOR)
        assert result["created"] is True
        assert result["link"]["job_id"] == JOB_ID
        assert result["link"]["linked_by"] == ACTOR
        links_text = fs.files[(WS_ID, sync.LINKS_FILE)]
        assert JOB_ID in links_text

        again = await sync.add_link(WS_ID, JOB_ID, ACTOR)
        assert again["created"] is False  # idempotent

        assert await sync.remove_link(WS_ID, JOB_ID, ACTOR) is True
        assert await sync.remove_link(WS_ID, JOB_ID, ACTOR) is False
        assert await sync.read_links(WS_ID, ACTOR) == []

    async def test_invalid_ids_rejected(self, fs, redis_store):
        with pytest.raises(ValueError):
            await sync.add_link(WS_ID, "../escape", ACTOR)
        with pytest.raises(ValueError):
            await sync.add_link("../ws", JOB_ID, ACTOR)

    async def test_malformed_links_file_raises(self, fs, redis_store):
        fs.files[(WS_ID, sync.LINKS_FILE)] = "{not json"
        with pytest.raises(sync.LinksFileError) as exc_info:
            await sync.read_links(WS_ID, ACTOR)
        assert "links.json" in str(exc_info.value)

    async def test_add_link_conflict_retries(self, fs, redis_store):
        fs.fail_write_once.add(sync.LINKS_FILE)
        result = await sync.add_link(WS_ID, JOB_ID, ACTOR)
        assert result["created"] is True
        assert JOB_ID in fs.files[(WS_ID, sync.LINKS_FILE)]

    async def test_missing_links_file_reads_empty(self, fs, redis_store):
        assert await sync.read_links(WS_ID, ACTOR) == []


# ---------------------------------------------------------------------------
# sync_workspace / sync_all_linked / periodic loop
# ---------------------------------------------------------------------------


class TestWorkspaceSync:
    async def test_sync_workspace_filters_by_job(self, curator, fs, redis_store):
        await sync.add_link(WS_ID, JOB_ID, ACTOR)
        payload = await sync.sync_workspace(WS_ID, job_id=JOB_ID, user=ACTOR)
        assert len(payload["results"]) == 1
        assert payload["results"][0]["job_id"] == JOB_ID

    async def test_sync_workspace_unlinked_job_raises(self, curator, fs, redis_store):
        with pytest.raises(sync.SyncError):
            await sync.sync_workspace(WS_ID, job_id="job_notlinked00001", user=ACTOR)

    async def test_sync_workspace_isolates_per_link_errors(self, curator, fs, redis_store):
        await sync.add_link(WS_ID, JOB_ID, ACTOR)
        curator.status_override = 500
        payload = await sync.sync_workspace(WS_ID, user=ACTOR)
        assert payload["results"][0]["status"] == "curator_unavailable"

    async def test_sync_all_linked_uses_index_and_validates_registry(self, curator, fs, redis_store):
        await sync.add_link(WS_ID, JOB_ID, ACTOR)
        # A stale index entry for a job that is no longer linked must be skipped.
        redis_store.hset(
            sync.LINK_INDEX_KEY,
            sync._index_field(WS_ID, "job_stale0000000001"),
            json.dumps({"workspace_id": WS_ID, "job_id": "job_stale0000000001", "linked_by": ACTOR}),
        )
        results = await sync.sync_all_linked()
        assert [r["job_id"] for r in results] == [JOB_ID]

    async def test_sync_all_linked_without_redis_is_empty(self, curator, fs, redis_store, monkeypatch):
        await sync.add_link(WS_ID, JOB_ID, ACTOR)

        def _broken_redis():
            raise RuntimeError("redis down")

        monkeypatch.setattr(gateway_cache, "get_redis", _broken_redis)
        assert await sync.sync_all_linked() == []

    async def test_periodic_loop_disabled_returns_immediately(self, monkeypatch):
        monkeypatch.setattr(sync, "SYNC_INTERVAL_S", 0)
        await sync.run_periodic_sync()  # must return, not loop

    async def test_periodic_loop_swallows_cycle_errors(self, monkeypatch):
        import asyncio

        monkeypatch.setattr(sync, "SYNC_INTERVAL_S", 1)
        cycles: list[int] = []

        async def _boom():
            cycles.append(1)
            raise RuntimeError("cycle boom")

        sleeps: list[float] = []

        async def _fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > 1:
                raise asyncio.CancelledError()

        monkeypatch.setattr(sync, "sync_all_linked", _boom)
        stub_sleep(monkeypatch, sync, _fake_sleep)
        # First cycle fails (swallowed, loop continues); the fake sleep then
        # cancels, proving the loop survived the error and would keep going.
        with pytest.raises(asyncio.CancelledError):
            await sync.run_periodic_sync()
        assert cycles == [1]
        assert sleeps == [1, 1]
