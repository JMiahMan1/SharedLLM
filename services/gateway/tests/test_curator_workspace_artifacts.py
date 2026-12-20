"""Pure artifact-contract tests: versioned serializers, renderers, merge rules.

All fixtures are synthetic; no real job ids, worktree paths, or credentials.
"""

from __future__ import annotations

import json

import pytest

from services.gateway import curator_workspace_artifacts as ca


def _job(**overrides):
    job = {
        "id": "job_test0000000001",
        "state": "running",
        "kind": "backend_agentic",
        "priority": 3,
        "lane": "main",
        "model": "test-model",
        "requested_model": "test-model",
        "worktree": "/app/data/curator/worktrees/SharedLLM-testws",
        "branch": "curator/job_test0000000001",
        "base_sha": "5282eeae8deadbeef",
        "brief_path": "/app/data/curator/briefs/job_test0000000001.md",
        "brief_sha": "sha256:abc123",
        "title": "Add a test feature",
        "commits": 0,
        "last_commit": None,
        "attempts": 1,
        "fixups": [],
        "created_at": "2026-12-20T10:00:00+00:00",
        "updated_at": "2026-12-20T10:05:00+00:00",
        "started_at": "2026-12-20T10:01:00+00:00",
        "ended_at": None,
        "review": None,
        "owner_scope": "someone-who-must-not-appear",
        "requested_by": "someone-else-who-must-not-appear",
        "supervisor_version": "1.2.3",
    }
    job.update(overrides)
    return job


def _event(sequence, event_type, payload=None, created_at=1800000000.0):
    return {"sequence": sequence, "type": event_type, "payload": payload or {}, "created_at": created_at, "dedupe_key": f"d{sequence}"}


# ---------------------------------------------------------------------------
# ID + path validation
# ---------------------------------------------------------------------------


class TestIdValidation:
    @pytest.mark.parametrize("job_id", ["job_abc123", "abc", "A" * 80, "job-1_2", "0valid"])
    def test_accepts_reasonable_ids(self, job_id):
        assert ca.validate_job_id(job_id) == job_id

    @pytest.mark.parametrize(
        "bad",
        ["", "ab", "a" * 81, "../etc/passwd", "job/../../x", "job id", "job\x00id", "job.id", None, " leading", "trailing "],
    )
    def test_rejects_unsafe_ids(self, bad):
        with pytest.raises(ValueError):
            ca.validate_job_id(bad)

    def test_workspace_id_same_rules(self):
        assert ca.validate_workspace_id("ws-test-1") == "ws-test-1"
        with pytest.raises(ValueError):
            ca.validate_workspace_id("../../escape")

    def test_artifact_paths(self):
        assert ca.artifact_dir("job_abc123") == "curator/run-job_abc123"
        assert ca.run_json_path("job_abc123") == "curator/run-job_abc123/run.json"
        assert ca.todo_path("job_abc123") == "curator/run-job_abc123/TODO.md"
        assert ca.progress_path("job_abc123") == "curator/run-job_abc123/progress.md"

    def test_path_builders_validate(self):
        with pytest.raises(ValueError):
            ca.artifact_dir("../escape")


# ---------------------------------------------------------------------------
# Sanitization
# ---------------------------------------------------------------------------


class TestSanitization:
    def test_secret_shapes_redacted(self):
        secrets = [
            "ghp_" + "A1b2C3d4E5f6G7h8I9j0" * 2,
            "sk-" + "a1b2c3d4e5f6g7h8i9j0" * 2,
            "AKIA" + "ABCDEFGHIJ123456",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.abcDEF123",
            "password=hunter2-test",
            "Bearer abcdef123456789xyz",
        ]
        for secret in secrets:
            out = ca.sanitize_text(f"leaked {secret} here")
            assert secret not in out, f"secret survived: {secret!r}"
            assert "[redacted]" in out

    def test_private_key_block_redacted(self):
        block = "-----BEGIN RSA PRIVATE KEY-----\nAAAA\nBBBB\n-----END RSA PRIVATE KEY-----"
        out = ca.sanitize_text(f"x {block} y")
        assert "PRIVATE KEY" not in out
        assert "[redacted]" in out

    def test_absolute_paths_redacted(self):
        out = ca.sanitize_text("see /app/data/curator/briefs/x.md and /home/someone/.env for details")
        assert "/app/" not in out
        assert "/home/" not in out
        assert out.count("[path]") == 2

    def test_urls_redacted(self):
        out = ca.sanitize_text("fetch http://internal-host:8010/api/jobs now")
        assert "internal-host" not in out
        assert "[url]" in out

    def test_whitespace_collapsed_and_truncated(self):
        out = ca.sanitize_text("a\n\t b   c", limit=400)
        assert out == "a b c"
        long_out = ca.sanitize_text("z" * 500, limit=100)
        assert len(long_out) == 100
        assert long_out.endswith("...")

    def test_non_string_values(self):
        assert ca.sanitize_text(None) == ""
        assert ca.sanitize_text(42) == "42"

    def test_worktree_reduced_to_basename(self):
        assert ca.sanitize_worktree("/app/data/curator/worktrees/SharedLLM-testws") == "SharedLLM-testws"
        assert ca.sanitize_worktree("") == ""
        assert ca.sanitize_worktree(None) == ""

    def test_payload_sanitized_recursively(self):
        payload = {"nested": {"token": "sk-" + "x" * 20, "list": ["/app/data/secret.md", 1, True]}}
        out = ca.sanitize_payload(payload)
        assert "sk-" not in json.dumps(out)
        assert "[path]" in json.dumps(out["nested"]["list"])


# ---------------------------------------------------------------------------
# Derivation: todos, blockers, next steps
# ---------------------------------------------------------------------------


class TestDerivation:
    def test_queued_job_all_pending(self):
        todos = ca.derive_todos(_job(state="queued", attempts=0), [])
        assert {item["id"]: item["status"] for item in todos} == {
            "impl": "pending",
            "verify": "pending",
            "review": "pending",
            "finish": "pending",
        }

    def test_running_with_commit(self):
        events = [_event(1, "JOB_STARTED"), _event(2, "COMMIT", {"subject": "test commit"})]
        todos = ca.derive_todos(_job(state="running", commits=1), events)
        statuses = {item["id"]: item["status"] for item in todos}
        assert statuses["impl"] == "done"
        assert statuses["verify"] == "in_progress"
        assert statuses["review"] == "pending"
        assert statuses["finish"] == "in_progress"

    def test_done_with_review_verdict(self):
        events = [
            _event(1, "JOB_STARTED"),
            _event(2, "COMMIT", {"subject": "test commit"}),
            _event(3, "VERIFY_FIXUP", {"reasons": ["lint"]}),
            _event(4, "DONE"),
        ]
        job = _job(state="done", commits=1, ended_at="2026-12-20T11:00:00+00:00")
        job["review"] = {"decision": "accept", "round": 1, "created_at": "2026-12-20T11:05:00+00:00", "note": "ok"}
        todos = ca.derive_todos(job, events)
        assert all(item["status"] == "done" for item in todos)

    def test_awaiting_review(self):
        events = [_event(1, "AI_REVIEW_FINDINGS", {"issues": [1, 2]})]
        todos = ca.derive_todos(_job(state="awaiting_review"), events)
        statuses = {item["id"]: item["status"] for item in todos}
        assert statuses["review"] == "in_progress"
        steps = ca.derive_next_steps(_job(state="awaiting_review"), events)
        assert any("verdict" in step for step in steps)

    def test_blockers_from_issue_events(self):
        events = [
            _event(1, "JOB_STARTED"),
            _event(2, "NEEDS_HUMAN", {"reason": "need a /app/data/secret path confirmed"}),
            _event(3, "STALLED", {"note": "no progress"}),
        ]
        blockers = ca.derive_blockers(_job(), events)
        assert [b["type"] for b in blockers] == ["NEEDS_HUMAN", "STALLED"]
        assert blockers[0]["sequence"] == 2
        assert "/app/" not in blockers[0]["summary"]
        steps = ca.derive_next_steps(_job(state="running"), events)
        assert any("unblock" in step for step in steps)

    def test_failed_next_steps(self):
        steps = ca.derive_next_steps(_job(state="failed"), [_event(1, "FAILED", {"reason": "boom"})])
        assert any("Inspect the failure" in step for step in steps)

    def test_owners(self):
        todos = ca.derive_todos(_job(), [])
        owners = {item["id"]: item["owner"] for item in todos}
        assert owners == {"impl": "curator", "verify": "curator", "review": "workspace", "finish": "curator"}


# ---------------------------------------------------------------------------
# render_run_json
# ---------------------------------------------------------------------------


class TestRenderRunJson:
    def test_deterministic_and_sorted(self):
        events = [_event(1, "JOB_STARTED"), _event(2, "COMMIT", {"subject": "x"})]
        first = ca.render_run_json(job_id="job_test0000000001", workspace_id="ws-test", job=_job(), events=events, last_event_sequence=2)
        second = ca.render_run_json(job_id="job_test0000000001", workspace_id="ws-test", job=_job(), events=events, last_event_sequence=2)
        assert first == second
        assert first.endswith("\n")
        parsed = json.loads(first)
        keys = list(parsed.keys())
        assert keys == sorted(keys)

    def test_contract_and_core_fields(self):
        text = ca.render_run_json(job_id="job_test0000000001", workspace_id="ws-test", job=_job(), events=[_event(1, "JOB_STARTED")], last_event_sequence=1)
        parsed = json.loads(text)
        assert parsed["artifact_contract"] == ca.ARTIFACT_CONTRACT_VERSION
        assert parsed["job_id"] == "job_test0000000001"
        assert parsed["workspace_id"] == "ws-test"
        assert parsed["state"] == "running"
        assert parsed["model"] == "test-model"
        assert parsed["worktree"] == "SharedLLM-testws"  # basename only
        assert parsed["base_sha"] == "5282eeae8deadbeef"
        assert parsed["last_event_sequence"] == 1
        assert parsed["event_count"] == 1
        assert parsed["review"] is None

    def test_no_server_details_or_identity_fields(self):
        text = ca.render_run_json(job_id="job_test0000000001", workspace_id="ws-test", job=_job(), events=[], last_event_sequence=0)
        parsed = json.loads(text)
        assert "brief_path" not in parsed
        assert "owner_scope" not in parsed
        assert "requested_by" not in parsed
        assert "supervisor_version" not in parsed
        assert "/app/" not in text
        assert "someone-who-must-not-appear" not in text
        assert parsed["brief_sha"] == "sha256:abc123"

    def test_secret_in_title_redacted(self):
        job = _job(title="fix token ghp_" + "A1b2C3d4E5f6G7h8I9j0" * 2)
        text = ca.render_run_json(job_id="job_test0000000001", workspace_id="ws-test", job=job, events=[], last_event_sequence=0)
        assert "ghp_" not in text
        assert "[redacted]" in text

    def test_epoch_timestamps_normalized(self):
        job = _job(created_at=1800000000.0, updated_at=None)
        text = ca.render_run_json(job_id="job_test0000000001", workspace_id="ws-test", job=job, events=[], last_event_sequence=0)
        parsed = json.loads(text)
        assert parsed["created_at"].startswith("2027") or parsed["created_at"].startswith("2026")
        assert parsed["updated_at"] is None


# ---------------------------------------------------------------------------
# render_todo_md + local-edit preservation
# ---------------------------------------------------------------------------


class TestRenderTodoMd:
    def test_renders_checklist_with_markers(self):
        todos = ca.derive_todos(_job(state="running"), [])
        text = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=[], next_steps=["keep going"])
        assert f"curator-artifacts todo v{ca.ARTIFACT_CONTRACT_VERSION} job=job_test0000000001" in text
        assert "- [ ] Implement the brief <!-- curator-item:impl -->" in text
        assert "owner: curator" in text
        assert "## Blockers" in text and "- (none)" in text
        assert "- keep going" in text
        assert "## Notes" in text

    def test_local_checkbox_state_preserved(self):
        todos = ca.derive_todos(_job(state="queued"), [])  # impl derives pending
        previous = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=[], next_steps=[])
        # User checks the box and adds a note from Workspaces.
        edited = previous.replace("- [ ] Implement the brief", "- [x] Implement the brief")
        edited = edited.replace("(free-form notes; sync preserves everything under this heading)", "waiting on review")
        again = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=[], next_steps=[], previous=edited)
        assert "- [x] Implement the brief <!-- curator-item:impl -->" in again
        assert "waiting on review" in again

    def test_notes_section_preserved_verbatim(self):
        todos = ca.derive_todos(_job(), [])
        previous = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=[], next_steps=[])
        edited = previous.replace("(free-form notes; sync preserves everything under this heading)", "line one\nline two with /app/data/path text")
        again = ca.render_todo_md(job_id="job_test0000000001", todos=ca.derive_todos(_job(state="done"), []), blockers=[], next_steps=[], previous=edited)
        assert "line one\nline two with /app/data/path text" in again

    def test_stale_version_renders_fresh(self):
        todos = ca.derive_todos(_job(state="queued"), [])
        stale = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=[], next_steps=[])
        stale = stale.replace(f"todo v{ca.ARTIFACT_CONTRACT_VERSION}", "todo v0")
        stale = stale.replace("- [ ] Implement the brief", "- [x] Implement the brief")
        fresh = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=[], next_steps=[], previous=stale)
        assert "- [ ] Implement the brief" in fresh  # stale state ignored

    def test_blockers_rendered(self):
        todos = ca.derive_todos(_job(), [])
        blockers = [{"sequence": 3, "type": "NEEDS_HUMAN", "summary": "confirm approach"}]
        text = ca.render_todo_md(job_id="job_test0000000001", todos=todos, blockers=blockers, next_steps=[])
        assert "- #3 NEEDS_HUMAN: confirm approach" in text


# ---------------------------------------------------------------------------
# render_progress_md
# ---------------------------------------------------------------------------


class TestRenderProgressMd:
    def test_chronological_and_deterministic(self):
        events = [
            _event(2, "COMMIT", {"subject": "second"}),
            _event(1, "JOB_STARTED", {"worktree": "/app/data/curator/worktrees/SharedLLM-testws", "base_sha": "abc1234def"}),
        ]
        first = ca.render_progress_md(job_id="job_test0000000001", events=events)
        second = ca.render_progress_md(job_id="job_test0000000001", events=list(reversed(events)))
        assert first == second
        assert first.index("#1 JOB_STARTED") < first.index("#2 COMMIT")
        assert "SharedLLM-testws" in first
        assert "/app/" not in first

    def test_noise_events_skipped(self):
        events = [
            _event(1, "JOB_STARTED"),
            _event(2, "HEARTBEAT"),
            _event(3, "IDLE15m"),
            _event(4, "STALL_CHECK"),
        ]
        text = ca.render_progress_md(job_id="job_test0000000001", events=events)
        assert "HEARTBEAT" not in text
        assert "IDLE15m" not in text
        assert "STALL_CHECK" not in text
        assert "#1 JOB_STARTED" in text

    def test_empty_events(self):
        text = ca.render_progress_md(job_id="job_test0000000001", events=[])
        assert "(no events yet)" in text

    def test_truncation_marker(self):
        events = [_event(i, "COMMIT", {"subject": f"c{i}"}) for i in range(1, ca._PROGRESS_LINE_LIMIT + 51)]
        text = ca.render_progress_md(job_id="job_test0000000001", events=events)
        assert "Showing the most recent" in text
        # Only event lines start with "- " at column 0 in this document.
        assert text.count("\n- ") == ca._PROGRESS_LINE_LIMIT

    def test_event_summary_sanitized(self):
        events = [_event(1, "FAILED", {"reason": "token ghp_" + "A1b2C3d4E5f6G7h8I9j0" * 2})]
        text = ca.render_progress_md(job_id="job_test0000000001", events=events)
        assert "ghp_" not in text
        assert "[redacted]" in text


# ---------------------------------------------------------------------------
# build_artifacts + cursor + links registry
# ---------------------------------------------------------------------------


class TestBuildAndLinks:
    def test_build_artifacts_deterministic(self):
        events = [_event(1, "JOB_STARTED"), _event(2, "COMMIT", {"subject": "x"})]
        kwargs = dict(job_id="job_test0000000001", workspace_id="ws-test", job=_job(), events=events)
        first = ca.build_artifacts(**kwargs)
        second = ca.build_artifacts(**kwargs)
        assert first == second
        assert set(first) == {ca.RUN_JSON_NAME, ca.TODO_MD_NAME, ca.PROGRESS_MD_NAME}

    def test_events_cursor(self):
        assert ca.events_cursor([]) == 0
        assert ca.events_cursor([_event(1, "X"), _event(7, "Y"), _event(3, "Z")]) == 7

    def test_links_roundtrip(self):
        links = [
            {"job_id": "job_b", "linked_by": "tester", "linked_at": "2026-12-20T10:00:00+00:00"},
            {"job_id": "job_a", "linked_by": "tester", "linked_at": "2026-12-20T09:00:00+00:00"},
        ]
        text = ca.render_links_file(links)
        parsed = ca.parse_links_file(text)
        assert [link["job_id"] for link in parsed] == ["job_a", "job_b"]  # sorted, stable
        assert ca.render_links_file(parsed) == text  # byte-stable rewrite
        assert ca.parse_links_file(None) == []

    def test_links_reject_malformed(self):
        with pytest.raises(ca.LinksFileError):
            ca.parse_links_file("{not json")
        with pytest.raises(ca.LinksFileError):
            ca.parse_links_file(json.dumps({"links": "nope"}))
        with pytest.raises(ca.LinksFileError):
            ca.parse_links_file(json.dumps({"links": [{"linked_by": "x"}]}))

    def test_parse_run_json_defensive(self):
        assert ca.parse_run_json(None) == {}
        assert ca.parse_run_json("garbage") == {}
        assert ca.parse_run_json("[1,2]") == {}
        assert ca.parse_run_json('{"a": 1}') == {"a": 1}
