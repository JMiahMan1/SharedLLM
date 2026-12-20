"""Route tests for /api/curator-workspace/*: permission model, lifecycle,
artifact reads, sync triggers, and the guarantee that no Curator URL or token
ever appears in a browser-facing response.

All fixtures are synthetic; the Curator API and the workspace file API are
mocked at their gateway seams.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from services.gateway import cache as gateway_cache
from services.gateway import curator_workspace_sync as sync
from services.gateway import workspace_api

WS_ID = "ws-test-dev"
JOB_ID = "job_test0000000001"
ADMIN = "testuser"  # conftest_media.TEST_USER
MEMBER = "member"

WORKSPACES = [
    {"id": "ws-test-dev", "display_name": "ws-test-dev", "privacy": "dev", "sync_mode": "local", "owner_user": ADMIN},
    {"id": "ws-test-private", "display_name": "ws-test-private", "privacy": "private", "sync_mode": "local", "owner_user": ADMIN},
    {"id": "ws-test-nextcloud", "display_name": "ws-test-nextcloud", "privacy": "dev", "sync_mode": "nextcloud", "owner_user": ADMIN},
]


def _job_row():
    return {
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


class FakeCurator:
    def __init__(self):
        self.jobs: dict[str, dict[str, Any]] = {JOB_ID: _job_row()}
        self.events: dict[str, list[dict[str, Any]]] = {
            JOB_ID: [
                {"sequence": 1, "type": "JOB_STARTED", "payload": {"worktree": "/app/data/curator/worktrees/SharedLLM-testws", "base_sha": "5282eeae"}, "created_at": 1800000000.0},
            ]
        }
        self.raise_error: Exception | None = None

    def add_event(self, sequence, event_type, payload=None):
        self.events.setdefault(JOB_ID, []).append(
            {"sequence": sequence, "type": event_type, "payload": payload or {}, "created_at": 1800000000.0 + sequence}
        )

    async def __call__(self, method, path, *, payload=None, timeout=15.0):
        if self.raise_error is not None:
            raise self.raise_error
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


class FakeWorkspaceFS:
    def __init__(self):
        self.files: dict[tuple[str, str], str] = {}

    async def read_file(self, workspace_id, path, user="default", *, max_bytes=60_000):
        content = self.files.get((workspace_id, path))
        if content is None:
            # Production shape: workspace_runtime answers 400 "Path is not a
            # file", which the gateway client maps to a plain WorkspaceError.
            raise workspace_api.WorkspaceError(f"Could not read {path}: Path is not a file: {path}", 400)
        return content

    async def read_text_exact(self, workspace_id, path, *, user, max_bytes=60_000):
        return await self.read_file(workspace_id, path, user=user, max_bytes=max_bytes)

    async def write_file(self, workspace_id, path, content, *, expected_sha256=None, user="default", create_parents=True):
        existing = self.files.get((workspace_id, path))
        if expected_sha256 == workspace_api.CREATE_ONLY:
            if existing is not None:
                raise workspace_api.WorkspaceConflict(f"Could not write {path}: exists", 409)
        elif expected_sha256 is not None and (
            existing is None or workspace_api.sha256(existing) != expected_sha256
        ):
            raise workspace_api.WorkspaceConflict(f"Could not write {path}: changed", 409)
        self.files[(workspace_id, path)] = content
        return {"status": "SUCCESS"}


@pytest.fixture()
def route_env(client, monkeypatch):
    """Full gateway app with Curator, workspace files, and Redis mocked."""
    import fakeredis

    curator = FakeCurator()

    async def _http(method, path, *, payload=None, timeout=15.0):
        return await curator(method, path, payload=payload, timeout=timeout)

    monkeypatch.setattr(sync, "_curator_http", _http)

    fs = FakeWorkspaceFS()
    monkeypatch.setattr(workspace_api, "read_file", fs.read_file)
    monkeypatch.setattr(workspace_api, "read_text_exact", fs.read_text_exact)
    monkeypatch.setattr(workspace_api, "write_file", fs.write_file)

    async def _request(endpoint, payload, timeout=120, *, method="POST", base_url=None, internal=True):
        if endpoint.startswith("/workspaces?rag_user="):
            user = unquote(endpoint.split("rag_user=", 1)[1])
            if user == MEMBER:
                return 200, {"status": "SUCCESS", "workspaces": []}  # unrelated user sees nothing
            return 200, {"status": "SUCCESS", "workspaces": WORKSPACES}
        raise AssertionError(f"unexpected workspace_api.request call: {endpoint}")

    monkeypatch.setattr(workspace_api, "request", _request)

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return SimpleNamespace(client=client, curator=curator, fs=fs, redis=store)


def _as_member(monkeypatch):
    from services.gateway import main

    async def _member(api_key: str):
        return {"user": MEMBER, "is_admin": False}

    monkeypatch.setattr(main, "_resolve_strict_identity", _member)


# ---------------------------------------------------------------------------
# Permission model
# ---------------------------------------------------------------------------


class TestPermissions:
    def test_anonymous_is_rejected(self):
        from services.gateway.main import app

        anon = TestClient(app)
        resp = anon.post("/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID})
        assert resp.status_code == 401

    def test_non_admin_cannot_link(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 403

    def test_non_admin_cannot_unlink(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.request(
            "DELETE", "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 403

    def test_non_admin_cannot_sync(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.post("/api/curator-workspace/sync", json={"workspace_id": WS_ID})
        assert resp.status_code == 403

    def test_unrelated_user_cannot_list_links(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(f"/api/curator-workspace/links?workspace_id={WS_ID}")
        assert resp.status_code == 404  # existence never leaks

    def test_unrelated_user_cannot_read_artifacts(self, route_env, monkeypatch):
        # First link as admin so artifacts exist; the member still must not read.
        route_env.client.post("/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID})
        _as_member(monkeypatch)
        resp = route_env.client.get(f"/api/curator-workspace/artifacts?workspace_id={WS_ID}&job_id={JOB_ID}")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Link lifecycle
# ---------------------------------------------------------------------------


class TestLinkLifecycle:
    def test_link_creates_artifacts(self, route_env):
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["created"] is True
        assert body["link"]["job_id"] == JOB_ID
        assert body["sync"]["status"] == "synced"
        art = route_env.client.get(f"/api/curator-workspace/artifacts?workspace_id={WS_ID}&job_id={JOB_ID}")
        assert art.status_code == 200
        artifacts = art.json()["artifacts"]
        assert artifacts["run"]["state"] == "running"
        assert artifacts["run"]["workspace_id"] == WS_ID
        assert "Implement the brief" in artifacts["todo"]
        assert "#1 JOB_STARTED" in artifacts["progress"]

    def test_link_is_idempotent(self, route_env):
        first = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        second = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert first.status_code == 200 and second.status_code == 200
        assert second.json()["created"] is False

    def test_link_rejects_invalid_ids(self, route_env):
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": "../escape"}
        )
        assert resp.status_code == 400

    def test_link_requires_fields(self, route_env):
        resp = route_env.client.post("/api/curator-workspace/links", json={})
        assert resp.status_code == 400

    def test_link_unknown_workspace_is_404(self, route_env):
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": "ws-unknown-xyz", "job_id": JOB_ID}
        )
        assert resp.status_code == 404

    def test_link_private_workspace_refused(self, route_env):
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": "ws-test-private", "job_id": JOB_ID}
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "workspace_not_dev"

    def test_link_nextcloud_workspace_refused(self, route_env):
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": "ws-test-nextcloud", "job_id": JOB_ID}
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "workspace_nextcloud"

    def test_link_unknown_curator_job(self, route_env):
        del route_env.curator.jobs[JOB_ID]
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "curator_job_not_found"

    def test_link_curator_unavailable_is_generic_503(self, route_env):
        route_env.curator.raise_error = ConnectionError("connection refused to curator.test.internal")
        resp = route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 503
        assert resp.json()["detail"]["error"] == "curator_unavailable"
        # The upstream error detail (with its host) never reaches the browser.
        assert "curator.test.internal" not in resp.text
        assert "connection refused" not in resp.text

    def test_unlink_keeps_artifacts(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.request(
            "DELETE", "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 200
        assert resp.json()["removed"] is True
        # Artifacts remain in the workspace after unlinking.
        assert (WS_ID, f"curator/run-{JOB_ID}/run.json") in route_env.fs.files
        again = route_env.client.request(
            "DELETE", "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert again.status_code == 404
        assert again.json()["detail"]["error"] == "link_not_found"

    def test_list_links(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/links?workspace_id={WS_ID}")
        assert resp.status_code == 200
        links = resp.json()["links"]
        assert len(links) == 1
        assert links[0]["job_id"] == JOB_ID

    def test_list_links_empty_without_registry(self, route_env):
        resp = route_env.client.get(f"/api/curator-workspace/links?workspace_id={WS_ID}")
        assert resp.status_code == 200
        assert resp.json()["links"] == []


# ---------------------------------------------------------------------------
# Artifact reads
# ---------------------------------------------------------------------------


class TestArtifactReads:
    def test_todo_and_progress_endpoints(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        todo = route_env.client.get(f"/api/curator-workspace/todo?workspace_id={WS_ID}&job_id={JOB_ID}")
        assert todo.status_code == 200
        assert "curator-item:impl" in todo.json()["content"]
        progress = route_env.client.get(
            f"/api/curator-workspace/progress?workspace_id={WS_ID}&job_id={JOB_ID}"
        )
        assert progress.status_code == 200
        assert "JOB_STARTED" in progress.json()["content"]

    def test_artifacts_not_synced_is_404(self, route_env):
        # A link record without artifacts (e.g. Curator was down at link time).
        route_env.fs.files[(WS_ID, sync.LINKS_FILE)] = json.dumps(
            {"artifact_contract": 1, "links": [{"job_id": JOB_ID, "linked_by": ADMIN, "linked_at": "2026-12-20T10:00:00+00:00"}]}
        )
        resp = route_env.client.get(f"/api/curator-workspace/artifacts?workspace_id={WS_ID}&job_id={JOB_ID}")
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "artifacts_not_synced"

    def test_todo_missing_is_404(self, route_env):
        resp = route_env.client.get(f"/api/curator-workspace/todo?workspace_id={WS_ID}&job_id={JOB_ID}")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Sync trigger
# ---------------------------------------------------------------------------


class TestSyncTrigger:
    def test_sync_workspace_reports_unchanged(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post("/api/curator-workspace/sync", json={"workspace_id": WS_ID})
        assert resp.status_code == 200
        results = resp.json()["results"]
        assert len(results) == 1
        assert results[0]["status"] == "unchanged"  # already synced at link time

    def test_sync_picks_up_new_events(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.add_event(2, "COMMIT", {"subject": "test commit"})
        resp = route_env.client.post("/api/curator-workspace/sync", json={"workspace_id": WS_ID})
        assert resp.status_code == 200
        result = resp.json()["results"][0]
        assert result["status"] == "synced"
        assert result["last_event_sequence"] == 2
        progress = route_env.client.get(
            f"/api/curator-workspace/progress?workspace_id={WS_ID}&job_id={JOB_ID}"
        )
        assert "#2 COMMIT" in progress.json()["content"]

    def test_sync_single_job(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            "/api/curator-workspace/sync", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 200
        assert len(resp.json()["results"]) == 1

    def test_sync_unlinked_job_is_404(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            "/api/curator-workspace/sync",
            json={"workspace_id": WS_ID, "job_id": "job_unlinked0000001"},
        )
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "link_not_found"

    def test_sync_curator_unavailable_is_generic(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.post("/api/curator-workspace/sync", json={"workspace_id": WS_ID})
        assert resp.status_code == 200  # per-link results, not a route failure
        result = resp.json()["results"][0]
        assert result["status"] == "curator_unavailable"
        assert "nope" not in resp.text


# ---------------------------------------------------------------------------
# Secret hygiene
# ---------------------------------------------------------------------------


class TestNoSecretLeakage:
    def test_responses_never_carry_curator_url_or_token(self, route_env, monkeypatch):
        monkeypatch.setenv("CURATOR_URL", "http://curator.test.internal:9999")
        monkeypatch.setenv("CURATOR_TOKEN", "synthetic-curator-token-value")
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        responses = [
            route_env.client.get(f"/api/curator-workspace/links?workspace_id={WS_ID}"),
            route_env.client.get(f"/api/curator-workspace/artifacts?workspace_id={WS_ID}&job_id={JOB_ID}"),
            route_env.client.get(f"/api/curator-workspace/todo?workspace_id={WS_ID}&job_id={JOB_ID}"),
            route_env.client.get(f"/api/curator-workspace/progress?workspace_id={WS_ID}&job_id={JOB_ID}"),
            route_env.client.post("/api/curator-workspace/sync", json={"workspace_id": WS_ID}),
        ]
        for resp in responses:
            assert resp.status_code == 200
            assert "synthetic-curator-token-value" not in resp.text
            assert "curator.test.internal" not in resp.text
            assert "Bearer" not in resp.text
