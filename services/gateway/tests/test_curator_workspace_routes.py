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
from urllib.parse import unquote, parse_qs

import pytest
from fastapi.testclient import TestClient

from services.gateway import cache as gateway_cache
from services.gateway import curator_workspace_sync as sync
from services.gateway import harness_bridge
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


def _review_row(job_id: str = JOB_ID):
    return {
        "job_id": job_id,
        "title": "Test job",
        "state": "waiting",
        "kind": "backend_agentic",
        "branch": f"curator/{job_id}",
        "repo": "SharedLLM",
        "why": "AI review flagged potential issues",
        "question": "Should the AI's approach be approved?",
        "files_changed": 2,
        "additions": 50,
        "deletions": 10,
        "head_sha": "abc123def456",
        "updated_at": "2026-12-20T10:05:00+00:00",
        "rounds": 1,
        "ai_verdict": "approve",
    }


def _diff_response(job_id: str = JOB_ID):
    return {
        "job_id": job_id,
        "title": "Test job",
        "brief": "Implement feature X",
        "base_sha": "base123",
        "head_sha": "abc123def456",
        "commits": [
            {"sha": "abc123def456", "subject": "feat: implement X", "author": "curator", "at": "2026-12-20T10:05:00+00:00"}
        ],
        "files": [
            {"path": "src/main.py", "old_path": "src/main.py", "status": "modified", "additions": 30, "deletions": 5, "generated": False, "too_large": False},
            {"path": "tests/test_main.py", "old_path": "tests/test_main.py", "status": "added", "additions": 20, "deletions": 5, "generated": False, "too_large": False},
        ],
        "totals": {"files": 2, "additions": 50, "deletions": 10},
        "uncommitted": False,
    }


def _file_diff_response():
    return {
        "path": "src/main.py",
        "old_path": "src/main.py",
        "status": "modified",
        "hunks": [
            {
                "header": "@@ -10,7 +10,7 @@ def main():",
                "old_start": 10,
                "old_lines": 7,
                "new_start": 10,
                "new_lines": 7,
                "lines": [
                    {"type": "context", "old": 10, "new": 10, "text": "def main():"},
                    {"type": "context", "old": 11, "new": 11, "text": "    print('hello')"},
                    {"type": "del", "old": 12, "new": None, "text": "    print('old')"},
                    {"type": "add", "old": None, "new": 12, "text": "    print('new')"},
                    {"type": "context", "old": 13, "new": 13, "text": "    return 0"},
                ],
            }
        ],
        "too_large": False,
        "binary": False,
    }


def _comments_response():
    return {
        "comments": [
            {
                "id": "cmt_123",
                "path": "src/main.py",
                "side": "new",
                "line": 12,
                "start_line": 12,
                "body": "This should be reviewed",
                "author": "reviewer",
                "author_kind": "person",
                "severity": "medium",
                "head_sha": "abc123def456",
                "outdated": False,
                "resolved": False,
                "created_at": "2026-12-20T10:10:00+00:00",
            }
        ]
    }


def _file_content_response():
    return {
        "path": "src/main.py",
        "content": "def main():\n    print('hello')\n    print('new')\n    return 0\n",
        "blob_sha": "blob123",
        "head_sha": "abc123def456",
        "eol": "lf",
        "final_newline": True,
        "size": 56,
    }


def _edits_response():
    return {
        "head_sha": "newhead456",
        "commit": "newcommit789",
        "files_changed": 1,
        "warnings": [],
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
        self.reviews: dict[str, list[dict[str, Any]]] = {JOB_ID: [_review_row()]}
        self.diffs: dict[str, dict[str, Any]] = {JOB_ID: _diff_response()}
        self.file_diffs: dict[str, dict[str, Any]] = {"src/main.py": _file_diff_response()}
        self.comments: dict[str, list[dict[str, Any]]] = {JOB_ID: _comments_response()["comments"]}
        self.next_comment_id = 124
        self.file_contents: dict[str, dict[str, Any]] = {"src/main.py": _file_content_response()}
        self.verdicts: dict[str, list[dict[str, Any]]] = {}
        self.edits: dict[str, list[dict[str, Any]]] = {}

    def add_event(self, sequence, event_type, payload=None):
        self.events.setdefault(JOB_ID, []).append(
            {"sequence": sequence, "type": event_type, "payload": payload or {}, "created_at": 1800000000.0 + sequence}
        )

    def _parse_query(self, path: str) -> dict[str, str]:
        """Parse query string with URL decoding."""
        if "?" not in path:
            return {}
        query_string = path.split("?", 1)[1]
        parsed = parse_qs(query_string, keep_blank_values=True)
        return {k: v[0] for k, v in parsed.items()}

    async def __call__(self, method, path, *, payload=None, timeout=15.0):
        if self.raise_error is not None:
            raise self.raise_error
        
        # Review list endpoint
        if path.startswith("/api/reviews"):
            query = self._parse_query(path)
            state = query.get("state", "waiting")
            limit = int(query.get("limit", "50"))
            all_reviews = []
            for job_id, reviews in self.reviews.items():
                for r in reviews:
                    if state == "waiting" and r["state"] != "waiting":
                        continue
                    all_reviews.append(r)
            return 200, {"reviews": all_reviews[:limit], "total": len(all_reviews)}
        
        # Job diff endpoint - check lines first (more specific)
        if path.startswith(f"/api/jobs/{JOB_ID}/diff/lines"):
            # Lines endpoint
            return 200, {"lines": [{"n": 1, "text": "def main():"}, {"n": 2, "text": "    print('hello')"}, {"n": 3, "text": "    print('new')"}, {"n": 4, "text": "    return 0"}]}
        elif path.startswith(f"/api/jobs/{JOB_ID}/diff/file"):
            # File diff endpoint
            query = self._parse_query(path)
            file_path = query.get("path", "")
            if file_path in self.file_diffs:
                return 200, self.file_diffs[file_path]
            return 404, {"detail": "file not found"}
        elif path.startswith(f"/api/jobs/{JOB_ID}/diff"):
            # Full diff endpoint
            query = self._parse_query(path)
            base = query.get("base", "")
            head = query.get("head", "")
            diff = self.diffs.get(JOB_ID, _diff_response())
            if base:
                diff["base_sha"] = base
            if head:
                diff["head_sha"] = head
            return 200, diff
        
        # Comments endpoints
        if path.startswith(f"/api/jobs/{JOB_ID}/comments"):
            if method == "GET":
                return 200, {"comments": self.comments.get(JOB_ID, [])}
            elif method == "POST":
                new_comment = {
                    "id": f"cmt_{self.next_comment_id}",
                    "path": payload.get("path", ""),
                    "side": payload.get("side"),
                    "line": payload.get("line"),
                    "start_line": payload.get("start_line"),
                    "body": payload.get("body", ""),
                    "author": payload.get("author", "testuser"),
                    "author_kind": "person",
                    "severity": None,
                    "head_sha": payload.get("head_sha", ""),
                    "outdated": False,
                    "resolved": False,
                    "created_at": "2026-12-20T10:15:00+00:00",
                    "draft": payload.get("draft", False),
                }
                self.next_comment_id += 1
                self.comments.setdefault(JOB_ID, []).append(new_comment)
                return 201, new_comment
        
        # Individual comment endpoints
        if path.startswith("/api/comments/"):
            comment_id = path.split("/api/comments/")[1]
            if method == "PATCH":
                # Find and update comment
                for job_comments in self.comments.values():
                    for c in job_comments:
                        if c["id"] == comment_id:
                            if "body" in (payload or {}):
                                c["body"] = payload["body"]
                            if "resolved" in (payload or {}):
                                c["resolved"] = payload["resolved"]
                            return 200, c
                return 404, {"detail": "comment not found"}
            elif method == "DELETE":
                # Delete draft comment
                for job_id, job_comments in self.comments.items():
                    for i, c in enumerate(job_comments):
                        if c["id"] == comment_id:
                            if c.get("draft", False):
                                job_comments.pop(i)
                                return 200, {"deleted": True}
                            return 400, {"detail": "only drafts can be deleted"}
                return 404, {"detail": "comment not found"}
        
        # Verdict endpoint
        if path == f"/api/jobs/{JOB_ID}/verdict" and method == "POST":
            verdict = payload.get("verdict", "")
            if verdict not in ("approve", "send_back", "disapprove", "comment"):
                return 400, {"detail": "invalid verdict"}
            if verdict in ("send_back", "disapprove"):
                if not payload.get("body") and not payload.get("comments"):
                    return 400, {"detail": f"{verdict} requires a body or comments"}
            head_sha = payload.get("head_sha", "")
            if head_sha != "abc123def456":  # stale check
                return 409, {"error": "stale", "head_sha": "abc123def456"}
            
            decision_map = {"approve": "accepted", "send_back": "fixup_queued", "disapprove": "rejected", "comment": "commented"}
            response = {
                "decision": decision_map[verdict],
                "job_id": JOB_ID,
                "head_sha": head_sha,
            }
            self.verdicts.setdefault(JOB_ID, []).append({"verdict": verdict, "payload": payload, "response": response})
            return 200, response
        
        # File content endpoint
        if path.startswith(f"/api/jobs/{JOB_ID}/file"):
            query = self._parse_query(path)
            file_path = query.get("path", "")
            if file_path in self.file_contents:
                return 200, self.file_contents[file_path]
            return 404, {"detail": "file not found"}
        
        # Edits endpoint
        if path == f"/api/jobs/{JOB_ID}/edits" and method == "POST":
            head_sha = payload.get("head_sha", "")
            if head_sha != "abc123def456":  # stale check
                return 409, {"error": "stale", "head_sha": "abc123def456"}
            files = payload.get("files", [])
            # Check blob_sha for each file
            for f in files:
                if f.get("blob_sha") != "blob123" and f.get("blob_sha") is not None:
                    return 409, {"error": "stale", "head_sha": "abc123def456", "blob_sha": "blob123"}
            
            new_head_sha = "newhead456"
            response = {
                "head_sha": new_head_sha,
                "commit": "newcommit789",
                "files_changed": len(files),
                "warnings": [],
            }
            self.edits.setdefault(JOB_ID, []).append({"payload": payload, "response": response})
            return 201, response
        
        # Job detail endpoint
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

    monkeypatch.setattr(harness_bridge, "_curator_http", _http)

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


# ---------------------------------------------------------------------------
# Curator code review endpoints
# ---------------------------------------------------------------------------


class TestReviewList:
    def test_reviews_list_requires_workspace_access(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}")
        assert resp.status_code == 404  # existence never leaks

    def test_reviews_list_admin_sees_linked_jobs(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["reviews"][0]["job_id"] == JOB_ID
        assert body["reviews"][0]["state"] == "waiting"

    def test_reviews_list_filters_to_linked_jobs(self, route_env):
        # Add a second job that is NOT linked
        other_job = "job_other000000001"
        route_env.curator.reviews[other_job] = [_review_row(other_job)]
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["reviews"][0]["job_id"] == JOB_ID

    def test_reviews_list_state_all(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}&state=all")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1

    def test_reviews_list_limit(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}&limit=1")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["reviews"]) <= 1


class TestReviewDiff:
    def test_diff_requires_workspace_access(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}")
        assert resp.status_code == 404

    def test_diff_requires_linked_job(self, route_env):
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}")
        assert resp.status_code == 404  # not linked yet
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}")
        assert resp.status_code == 200

    def test_diff_returns_expected_shape(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["job_id"] == JOB_ID
        assert body["head_sha"] == "abc123def456"
        assert len(body["files"]) == 2
        assert body["totals"]["files"] == 2

    def test_diff_base_head_params(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}&base=base456&head=head789"
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["base_sha"] == "base456"
        assert body["head_sha"] == "head789"


class TestReviewFileDiff:
    def test_file_diff_requires_workspace_access(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=src/main.py"
        )
        assert resp.status_code == 404

    def test_file_diff_requires_linked_job(self, route_env):
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=src/main.py"
        )
        assert resp.status_code == 404

    def test_file_diff_returns_hunks(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=src/main.py"
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["path"] == "src/main.py"
        assert len(body["hunks"]) == 1
        assert body["hunks"][0]["lines"][2]["type"] == "del"
        assert body["hunks"][0]["lines"][3]["type"] == "add"

    def test_file_diff_unknown_file_is_404(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=unknown.py"
        )
        assert resp.status_code == 404

    def test_file_diff_pagination(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=src/main.py&from_hunk=0"
        )
        assert resp.status_code == 200


class TestReviewDiffLines:
    def test_diff_lines_requires_workspace_access(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/lines?workspace_id={WS_ID}&path=src/main.py&side=new&start=1&end=10"
        )
        assert resp.status_code == 404

    def test_diff_lines_returns_lines(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/lines?workspace_id={WS_ID}&path=src/main.py&side=new&start=1&end=10"
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "lines" in body
        assert len(body["lines"]) > 0


class TestReviewComments:
    def test_comments_requires_workspace_access(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}")
        assert resp.status_code == 404

    def test_comments_requires_linked_job(self, route_env):
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}")
        assert resp.status_code == 404

    def test_comments_returns_list(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert "comments" in body
        assert len(body["comments"]) == 1
        assert body["comments"][0]["path"] == "src/main.py"


class TestPostComment:
    def test_post_comment_requires_admin(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}",
            json={"path": "src/main.py", "side": "new", "line": 12, "body": "test comment", "head_sha": "abc123def456"},
        )
        assert resp.status_code == 403

    def test_post_comment_requires_linked_job(self, route_env):
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}",
            json={"path": "src/main.py", "side": "new", "line": 12, "body": "test comment", "head_sha": "abc123def456"},
        )
        assert resp.status_code == 404

    def test_post_comment_general_comment(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}",
            json={"path": "", "body": "General comment", "head_sha": "abc123def456"},
        )
        assert resp.status_code == 200
        assert resp.json()["body"] == "General comment"
        assert resp.json()["path"] == ""

    def test_post_comment_line_comment(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}",
            json={"path": "src/main.py", "side": "new", "line": 12, "body": "Line comment", "head_sha": "abc123def456"},
        )
        assert resp.status_code == 200
        assert resp.json()["line"] == 12
        assert resp.json()["path"] == "src/main.py"

    def test_post_comment_invalid_side(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}",
            json={"path": "src/main.py", "side": "invalid", "line": 12, "body": "test", "head_sha": "abc123def456"},
        )
        assert resp.status_code == 400


class TestPatchComment:
    def test_patch_comment_requires_admin(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.patch(
            "/api/curator-workspace/comments/cmt_123?workspace_id={WS_ID}",
            json={"body": "updated"},
        )
        assert resp.status_code == 403

    def test_patch_comment_updates_body(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.patch(
            f"/api/curator-workspace/comments/cmt_123?workspace_id={WS_ID}",
            json={"body": "updated body"},
        )
        assert resp.status_code == 200
        assert resp.json()["body"] == "updated body"

    def test_patch_comment_updates_resolved(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.patch(
            f"/api/curator-workspace/comments/cmt_123?workspace_id={WS_ID}",
            json={"resolved": True},
        )
        assert resp.status_code == 200
        assert resp.json()["resolved"] is True


class TestDeleteComment:
    def test_delete_comment_requires_admin(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.delete(f"/api/curator-workspace/comments/cmt_123?workspace_id={WS_ID}")
        assert resp.status_code == 403

    def test_delete_draft_comment(self, route_env):
        # Add a draft comment first
        route_env.curator.comments[JOB_ID].append({
            "id": "cmt_draft",
            "path": "src/main.py",
            "side": "new",
            "line": 15,
            "start_line": 15,
            "body": "Draft comment",
            "author": "testuser",
            "author_kind": "person",
            "severity": None,
            "head_sha": "abc123def456",
            "outdated": False,
            "resolved": False,
            "created_at": "2026-12-20T10:15:00+00:00",
            "draft": True,
        })
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.delete(f"/api/curator-workspace/comments/cmt_draft?workspace_id={WS_ID}")
        assert resp.status_code == 200
        assert resp.json()["deleted"] is True

    def test_delete_non_draft_rejected(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.delete(f"/api/curator-workspace/comments/cmt_123?workspace_id={WS_ID}")
        assert resp.status_code == 400
        detail = resp.json().get("detail", "")
        if isinstance(detail, dict):
            detail = detail.get("detail", "")
        assert "only drafts" in detail


class TestVerdict:
    def test_verdict_requires_admin(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "abc123def456", "idempotency_key": "test-key"},
        )
        assert resp.status_code == 403

    def test_verdict_requires_linked_job(self, route_env):
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "abc123def456", "idempotency_key": "test-key"},
        )
        assert resp.status_code == 404

    def test_verdict_approve(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "LGTM", "head_sha": "abc123def456", "idempotency_key": "test-key-approve"},
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "accepted"

    def test_verdict_send_back(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "send_back", "body": "Please fix the bug", "head_sha": "abc123def456", "idempotency_key": "test-key-sendback"},
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "fixup_queued"

    def test_verdict_send_back_requires_body_or_comment(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "send_back", "body": "", "head_sha": "abc123def456", "idempotency_key": "test-key-sendback-empty"},
        )
        assert resp.status_code == 400
        assert "requires a body or comments" in resp.json()["detail"]

    def test_verdict_send_back_uses_comments_as_reason_when_body_empty(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={
                "verdict": "send_back",
                "body": "",
                "comments": "Missing test coverage for the new branch",
                "head_sha": "abc123def456",
                "idempotency_key": "test-key-sendback-comments-only",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "fixup_queued"
        forwarded = route_env.curator.verdicts[JOB_ID][-1]["payload"]
        assert forwarded["body"] == "Missing test coverage for the new branch"

    def test_verdict_disapprove(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "disapprove", "body": "Critical security issue", "head_sha": "abc123def456", "idempotency_key": "test-key-disapprove"},
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "rejected"

    def test_verdict_disapprove_requires_body(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "disapprove", "body": "", "head_sha": "abc123def456", "idempotency_key": "test-key-disapprove-empty"},
        )
        assert resp.status_code == 400
        assert "requires a body or comments" in resp.json()["detail"]

    def test_verdict_comment(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "comment", "body": "Just commenting", "head_sha": "abc123def456", "idempotency_key": "test-key-comment"},
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "commented"

    def test_verdict_invalid_verdict(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "invalid", "body": "", "head_sha": "abc123def456", "idempotency_key": "test-key-invalid"},
        )
        assert resp.status_code == 400

    def test_verdict_stale_head_sha(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "wrongsha", "idempotency_key": "test-key-stale"},
        )
        assert resp.status_code == 409
        detail = resp.json().get("detail", {})
        if isinstance(detail, dict):
            assert detail.get("error") == "stale"
            assert detail.get("head_sha") == "abc123def456"
        else:
            assert detail == "stale"

    def test_verdict_idempotency(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        key = "idem-test-key"
        resp1 = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "abc123def456", "idempotency_key": key},
        )
        resp2 = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "abc123def456", "idempotency_key": key},
        )
        assert resp1.status_code == 200
        assert resp2.status_code == 200
        assert resp1.json() == resp2.json()


class TestJobFile:
    def test_get_file_requires_workspace_access(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/file?workspace_id={WS_ID}&path=src/main.py")
        assert resp.status_code == 404

    def test_get_file_requires_linked_job(self, route_env):
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/file?workspace_id={WS_ID}&path=src/main.py")
        assert resp.status_code == 404

    def test_get_file_returns_content(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/file?workspace_id={WS_ID}&path=src/main.py")
        assert resp.status_code == 200
        body = resp.json()
        assert body["path"] == "src/main.py"
        assert "def main()" in body["content"]
        assert body["blob_sha"] == "blob123"
        assert body["head_sha"] == "abc123def456"

    def test_get_file_unknown_is_404(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/file?workspace_id={WS_ID}&path=unknown.py")
        assert resp.status_code == 404


class TestJobEdits:
    def test_edits_requires_admin(self, route_env, monkeypatch):
        _as_member(monkeypatch)
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={"files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}], "message": "edit", "head_sha": "abc123def456", "idempotency_key": "test-edit"},
        )
        assert resp.status_code == 403

    def test_edits_requires_linked_job(self, route_env):
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={"files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}], "message": "edit", "head_sha": "abc123def456", "idempotency_key": "test-edit"},
        )
        assert resp.status_code == 404

    def test_edits_single_file(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "def main():\n    print('edited')\n    return 0\n", "blob_sha": "blob123"}],
                "message": "Manual edit",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-1",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["files_changed"] == 1
        assert resp.json()["head_sha"] == "newhead456"

    def test_edits_delete_file(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": None, "blob_sha": "blob123"}],
                "message": "Delete file",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-delete",
            },
        )
        assert resp.status_code == 200

    def test_edits_create_file(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/new.py", "content": "print('new')", "blob_sha": None}],
                "message": "Create file",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-create",
            },
        )
        assert resp.status_code == 200

    def test_edits_multiple_files_one_commit(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [
                    {"path": "src/main.py", "content": "def main():\n    print('edited')\n    return 0\n", "blob_sha": "blob123"},
                    {"path": "src/new.py", "content": "print('new')", "blob_sha": None},
                ],
                "message": "Edit two files",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-multi",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["files_changed"] == 2

    def test_edits_stale_head_sha(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}],
                "message": "edit",
                "head_sha": "wrongsha",
                "idempotency_key": "test-edit-stale",
            },
        )
        assert resp.status_code == 409
        detail = resp.json().get("detail", {})
        if isinstance(detail, dict):
            assert detail.get("error") == "stale"
        else:
            assert detail == "stale"

    def test_edits_stale_blob_sha(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "new", "blob_sha": "oldblob"}],
                "message": "edit",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-stale-blob",
            },
        )
        assert resp.status_code == 409
        detail = resp.json().get("detail", {})
        if isinstance(detail, dict):
            assert detail.get("error") == "stale"
        else:
            assert detail == "stale"

    def test_edits_requires_message(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}],
                "message": "",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-no-msg",
            },
        )
        assert resp.status_code == 400

    def test_edits_requires_head_sha(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}],
                "message": "edit",
                "head_sha": "",
                "idempotency_key": "test-edit-no-head",
            },
        )
        assert resp.status_code == 400

    def test_edits_requires_files_array(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [],
                "message": "edit",
                "head_sha": "abc123def456",
                "idempotency_key": "test-edit-no-files",
            },
        )
        assert resp.status_code == 400

    def test_edits_idempotency(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        key = "idem-edit-key"
        resp1 = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "def main():\n    print('edited')\n    return 0\n", "blob_sha": "blob123"}],
                "message": "Manual edit",
                "head_sha": "abc123def456",
                "idempotency_key": key,
            },
        )
        resp2 = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "def main():\n    print('edited')\n    return 0\n", "blob_sha": "blob123"}],
                "message": "Manual edit",
                "head_sha": "abc123def456",
                "idempotency_key": key,
            },
        )
        assert resp1.status_code == 200
        assert resp2.status_code == 200
        assert resp1.json() == resp2.json()


class TestReviewCuratorUnavailable:
    def test_reviews_curator_unavailable_returns_503(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}")
        assert resp.status_code == 503
        assert resp.json()["detail"]["error"] == "curator_unavailable"

    def test_diff_curator_unavailable_returns_503(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}")
        assert resp.status_code == 503
        assert resp.json()["detail"]["error"] == "curator_unavailable"

    def test_file_diff_curator_unavailable_returns_503(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.get(
            f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=src/main.py"
        )
        assert resp.status_code == 503

    def test_comments_curator_unavailable_returns_503(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.get(f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}")
        assert resp.status_code == 503

    def test_verdict_curator_unavailable_returns_503(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "abc123def456", "idempotency_key": "test"},
        )
        assert resp.status_code == 503

    def test_edits_curator_unavailable_returns_503(self, route_env):
        route_env.client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        route_env.curator.raise_error = ConnectionError("nope")
        resp = route_env.client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={
                "files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}],
                "message": "edit",
                "head_sha": "abc123def456",
                "idempotency_key": "test",
            },
        )
        assert resp.status_code == 503


class TestReviewOldCuratorVersion:
    def test_old_curator_without_review_endpoints_returns_not_available(self, client, monkeypatch):
        # Simulate Curator returning 404 for review endpoints
        class OldFakeCurator:
            def __init__(self):
                self.jobs: dict[str, dict[str, Any]] = {JOB_ID: _job_row()}
                self.events: dict[str, list[dict[str, Any]]] = {
                    JOB_ID: [{"sequence": 1, "type": "JOB_STARTED", "payload": {}, "created_at": 1800000000.0}]
                }

            async def __call__(self, method, path, *, payload=None, timeout=15.0):
                if path == f"/api/jobs/{JOB_ID}":
                    return 200, self.jobs[JOB_ID]
                if path.startswith(f"/api/jobs/{JOB_ID}/events"):
                    return 200, {"job_id": JOB_ID, "count": 0, "events": [], "next_after": 0, "total_events": 0}
                if path.startswith("/api/reviews") or path.startswith(f"/api/jobs/{JOB_ID}/diff") or path.startswith(f"/api/jobs/{JOB_ID}/comments") or path == f"/api/jobs/{JOB_ID}/verdict" or path.startswith(f"/api/jobs/{JOB_ID}/file") or path == f"/api/jobs/{JOB_ID}/edits":
                    return 404, {"detail": "not found"}
                return 404, {"detail": "no such route"}

        import services.gateway.harness_bridge as harness_bridge
        old_curator = OldFakeCurator()

        async def _http(method, path, *, payload=None, timeout=15.0):
            return await old_curator(method, path, payload=payload, timeout=timeout)

        monkeypatch.setattr(harness_bridge, "_curator_http", _http)

        # Mock workspace API for link creation
        async def _request(endpoint, payload, timeout=120, *, method="POST", base_url=None, internal=True):
            if endpoint.startswith("/workspaces?rag_user="):
                return 200, {"status": "SUCCESS", "workspaces": WORKSPACES}
            raise AssertionError(f"unexpected workspace_api.request call: {endpoint}")

        monkeypatch.setattr(workspace_api, "request", _request)

        import fakeredis
        import services.gateway.cache as gateway_cache
        store = fakeredis.FakeRedis(decode_responses=True)
        monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)

        # Mock workspace file API
        fs_files = {}
        async def read_file(workspace_id, path, user="default", *, max_bytes=60_000):
            content = fs_files.get((workspace_id, path))
            if content is None:
                raise workspace_api.WorkspaceError(f"Could not read {path}: Path is not a file: {path}", 400)
            return content
        async def read_text_exact(workspace_id, path, *, user, max_bytes=60_000):
            return await read_file(workspace_id, path, user=user, max_bytes=max_bytes)
        async def write_file(workspace_id, path, content, *, expected_sha256=None, user="default", create_parents=True):
            existing = fs_files.get((workspace_id, path))
            if expected_sha256 == workspace_api.CREATE_ONLY:
                if existing is not None:
                    raise workspace_api.WorkspaceConflict(f"Could not write {path}: exists", 409)
            elif expected_sha256 is not None and (
                existing is None or workspace_api.sha256(existing) != expected_sha256
            ):
                raise workspace_api.WorkspaceConflict(f"Could not write {path}: changed", 409)
            fs_files[(workspace_id, path)] = content
            return {"status": "SUCCESS"}

        monkeypatch.setattr(workspace_api, "read_file", read_file)
        monkeypatch.setattr(workspace_api, "read_text_exact", read_text_exact)
        monkeypatch.setattr(workspace_api, "write_file", write_file)

        # Create link
        resp = client.post(
            "/api/curator-workspace/links", json={"workspace_id": WS_ID, "job_id": JOB_ID}
        )
        assert resp.status_code == 200

        # Reviews list returns empty (graceful)
        resp = client.get(f"/api/curator-workspace/reviews?workspace_id={WS_ID}")
        assert resp.status_code == 200
        assert resp.json() == {"reviews": [], "total": 0}

        # Diff returns 404 (Curator returns 404 for missing endpoint)
        resp = client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff?workspace_id={WS_ID}")
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "diff_not_found"

        # File diff returns 404
        resp = client.get(f"/api/curator-workspace/jobs/{JOB_ID}/diff/file?workspace_id={WS_ID}&path=src/main.py")
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "file_not_found"

        # Comments returns 404
        resp = client.get(f"/api/curator-workspace/jobs/{JOB_ID}/comments?workspace_id={WS_ID}")
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "comments_not_found"

        # Verdict returns 404 (job not found from Curator perspective)
        resp = client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/verdict?workspace_id={WS_ID}",
            json={"verdict": "approve", "body": "", "head_sha": "abc123def456", "idempotency_key": "test"},
        )
        assert resp.status_code == 404

        # Edits returns 404
        resp = client.post(
            f"/api/curator-workspace/jobs/{JOB_ID}/edits?workspace_id={WS_ID}",
            json={"files": [{"path": "src/main.py", "content": "new", "blob_sha": "blob123"}], "message": "edit", "head_sha": "abc123def456", "idempotency_key": "test"},
        )
        assert resp.status_code == 404

        # File returns 404
        resp = client.get(f"/api/curator-workspace/jobs/{JOB_ID}/file?workspace_id={WS_ID}&path=src/main.py")
        assert resp.status_code == 404
