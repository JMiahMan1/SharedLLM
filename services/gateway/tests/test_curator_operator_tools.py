"""Curator operator tool schema, confirmation gating and executors (synthetic).

The Curator HTTP seam and workspace API are monkeypatched; nothing touches a
real Curator server or the local model runtime.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.gateway import cache as gateway_cache
from services.gateway import curator_operator as op
from services.gateway import workspace_api


@pytest.fixture()
def redis_store(monkeypatch: pytest.MonkeyPatch):
    import fakeredis

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return store


@pytest.fixture()
def fake_settings() -> dict[str, Any]:
    return {"llm_local_url": "http://local-runtime.internal"}


class TestSchema:
    def test_plan_tools_present(self):
        expected = {
            "curator.list_jobs",
            "curator.inspect_job",
            "curator.subscribe_job",
            "curator.create_worktree",
            "curator.submit_job",
            "curator.read_events",
            "curator.send_session_message",
            "curator.create_reminder",
            "workspace.update_todo",
            "workspace.write_progress",
            "curator.draft_review",
        }
        assert expected <= set(op.TOOL_SCHEMA)

    def test_confirmation_gates_match_plan_decision_4(self):
        assert {
            "curator.review_decision",
            "curator.merge_push",
            "curator.cancel_job",
            "curator.capacity_change",
            "curator.model_policy_change",
        } == op.CONFIRM_TOOLS
        assert all(op.TOOL_SCHEMA[name].policy == "confirm" for name in op.CONFIRM_TOOLS)

    def test_every_tool_has_executor_and_valid_spec(self):
        assert set(op._EXECUTORS) == set(op.TOOL_SCHEMA)
        for spec in op.TOOL_SCHEMA.values():
            assert spec.description
            assert spec.policy in {"read_only", "draft", "create", "confirm"}
            assert all(name in spec.args for name in spec.required)

    def test_required_args_enforced(self, redis_store, fake_settings):
        with pytest.raises(op.OperatorError, match="Missing required arguments"):
            import asyncio

            asyncio.run(op.execute_tool("curator.inspect_job", {}, user="tester", settings=fake_settings))

    def test_unknown_tool(self, redis_store, fake_settings):
        with pytest.raises(op.OperatorError, match="Unknown tool"):
            import asyncio

            asyncio.run(op.execute_tool("curator.not_a_tool", {}, user="tester", settings=fake_settings))


class TestToolPolicy:
    def test_extra_confirmation_gate_from_settings(self, redis_store):
        settings = {"curator_operator_require_confirmation": "curator.submit_job, curator.create_worktree"}
        assert op.tool_policy("curator.submit_job", settings) == "confirm"
        assert op.tool_policy("curator.create_worktree", settings) == "confirm"
        assert op.tool_policy("curator.list_jobs", settings) == "read_only"

    def test_runtime_override_adds_gate(self, redis_store):
        assert op.tool_policy("curator.list_jobs", {}) == "read_only"
        assert op.tool_policy("curator.list_jobs", {}, {"require_confirmation": "curator.list_jobs"}) == "confirm"


class TestConfirmations:
    async def test_pending_record_then_rejection(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            return 200, {"status": "reviewed", "decision": payload.get("decision") if payload else None}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        args = {"job_id": "job-1", "decision": "accept"}
        with pytest.raises(op.ConfirmationRequired) as exc_info:
            await op.execute_tool("curator.review_decision", dict(args), user="tester", settings=fake_settings)
        pending = exc_info.value.confirmation
        assert pending["status"] == "pending"
        assert pending["tool_name"] == "curator.review_decision"

        # Deciding wrongly is refused; approving without the id still gates.
        await op.decide_confirmation(pending["id"], "approved", decided_by="human")
        with pytest.raises(op.OperatorError, match="not found or expired"):
            await op.execute_tool("curator.review_decision", dict(args, confirmation_id="cfrm_missing"), user="tester", settings=fake_settings)

        # Approved + matching args executes.
        result = await op.execute_tool("curator.review_decision", dict(args, confirmation_id=pending["id"]), user="tester", settings=fake_settings)
        assert result["ok"] is True and result["confirmation_id"] == pending["id"]
        assert result["policy"] == "confirm"

    async def test_args_mismatch_refused(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        calls: list[tuple[str, str, dict[str, Any] | None]] = []

        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            calls.append((method, path, payload))
            return 200, {"status": "cancelled"}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        args = {"job_id": "job-9"}
        with pytest.raises(op.ConfirmationRequired) as exc_info:
            await op.execute_tool("curator.cancel_job", dict(args), user="tester", settings=fake_settings)
        pending = exc_info.value.confirmation
        await op.decide_confirmation(pending["id"], "approved", decided_by="human")
        with pytest.raises(op.OperatorError, match="do not match"):
            await op.execute_tool(
                "curator.cancel_job", {"job_id": "job-other", "confirmation_id": pending["id"]}, user="tester", settings=fake_settings
            )
        assert calls == []  # nothing ran

    async def test_pre_created_confirmation_flow(self, redis_store, fake_settings):
        created = await op.create_confirmation("curator.cancel_job", {"job_id": "job-7"}, user="human", reason="stop it")
        assert created["status"] == "pending"
        listed = await op.list_confirmations(status="pending")
        assert [c["id"] for c in listed] == [created["id"]]
        await op.decide_confirmation(created["id"], "rejected", decided_by="human", note="too early")
        with pytest.raises(op.ConfirmationRequired):
            await op.execute_tool("curator.cancel_job", {"job_id": "job-7", "confirmation_id": created["id"]}, user="tester", settings=fake_settings)


class TestExecutors:
    async def test_list_jobs_compact(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            assert (method, path) == ("GET", "/api/jobs?limit=2")
            return 200, {
                "jobs": [
                    {
                        "id": "job-1",
                        "state": "done",
                        "kind": "review",
                        "model": None,
                        "worktree": "wt",
                        "priority": 3,
                        "secret_field": "x",
                        # Information-centric card fields pass through when present.
                        "harness": "opencode",
                        "model_provider_id": "vendor-x",
                        "lane": 2,
                        "attempts": 2,
                        "commits": 4,
                        "wait_reason": "waiting for review",
                        "session_id": "ses-1",
                        "review_status": "pending",
                        "created_at": 1765000000,
                        "started_at": 1765000010,
                        "finished_at": 1765000130,
                    }
                ]
            }

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        result = await op.execute_tool("curator.list_jobs", {"limit": 2}, user="tester", settings=fake_settings)
        assert result["ok"] and result["status"] == "ok"
        job = result["data"]["jobs"][0]
        assert job["id"] == "job-1" and "secret_field" not in job
        assert job["harness"] == "opencode"
        assert job["model_provider_id"] == "vendor-x"
        assert job["lane"] == 2
        assert job["attempts"] == 2
        assert job["commits"] == 4
        assert job["wait_reason"] == "waiting for review"
        assert job["session_id"] == "ses-1"
        assert job["review_status"] == "pending"
        assert job["created_at"] == 1765000000

    async def test_submit_job_privacy_refusal(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            raise AssertionError("curator must not be contacted for a refused brief")

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        result = await op.execute_tool(
            "curator.submit_job",
            {"worktree": "wt-1", "brief": "password: hunter2"},
            user="tester",
            settings=fake_settings,
        )
        assert result["status"] == "refused" and "private" in result["data"]["reason"].lower()

    async def test_submit_job_validates_kind_and_worktree(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            return 202, {"job_id": "job-new", "state": "queued"}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        with pytest.raises(op.OperatorError, match="worktree"):
            await op.execute_tool("curator.submit_job", {"worktree": "../escape", "brief": "fine"}, user="tester", settings=fake_settings)
        with pytest.raises(op.OperatorError, match="kind"):
            await op.execute_tool("curator.submit_job", {"worktree": "wt-1", "brief": "fine", "kind": "weird"}, user="tester", settings=fake_settings)
        result = await op.execute_tool(
            "curator.submit_job", {"worktree": "wt-1", "brief": "fine", "kind": "review", "priority": 1}, user="tester", settings=fake_settings
        )
        assert result["data"]["job_id"] == "job-new" and result["data"]["worktree"].endswith("/wt-1")

    async def test_read_events_defaults(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            assert "after=0" in path and "limit=50" in path and "hide_heartbeats=true" in path
            return 200, {"events": [{"id": 1, "text": "step"}], "count": 1}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        result = await op.execute_tool("curator.read_events", {"job_id": "job-1"}, user="tester", settings=fake_settings)
        assert result["ok"] and result["data"]["count"] == 1

    async def test_subscribe_and_reminder_and_session_message(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        seen: list[tuple[str, str, dict[str, Any] | None]] = []

        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            seen.append((method, path, payload))
            return 201, {"ok": True}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        await op.execute_tool("curator.subscribe_job", {"job_id": "job-1"}, user="tester", settings=fake_settings)
        await op.execute_tool("curator.create_reminder", {"text": "check job"}, user="tester", settings=fake_settings)
        await op.execute_tool(
            "curator.send_session_message",
            {"session_id": "ses-1", "worktree": "wt-1", "text": "please continue", "delivery": "steer"},
            user="tester",
            settings=fake_settings,
        )
        assert seen[0][:2] == ("POST", "/api/subscriptions")
        assert seen[0][2]["job_id"] == "job-1"
        assert seen[1][2]["requested_by"].startswith("curator_operator:")
        method, path, payload = seen[2]
        assert method == "POST" and "/api/session/ses-1/synthetic?cwd=" in path
        assert payload["delivery"] == "steer" and payload["resume"] is True
        assert "wt-1" in path  # cwd query carries the worktree path

    async def test_draft_review_never_posts(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        posts: list[str] = []

        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            if method == "POST":
                posts.append(path)
            if path == "/api/jobs/job-1":
                return 200, {"id": "job-1", "state": "review", "kind": "review", "priority": 2}
            return 404, {}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        result = await op.execute_tool("curator.draft_review", {"job_id": "job-1", "summary": "looks good"}, user="tester", settings=fake_settings)
        assert result["ok"] and posts == []
        assert result["data"]["job_snapshot"]["id"] == "job-1"
        assert result["data"]["drafted_by"] == "tester"

    async def test_workspace_todo_conflict_checked(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        seen: list[dict[str, Any]] = []

        async def fake_write_file(workspace_id: str, path: str, content: str, **kw):
            seen.append({"workspace_id": workspace_id, "path": path, "content": content, **kw})
            return {"status": "SUCCESS"}

        monkeypatch.setattr(workspace_api, "write_file", fake_write_file)
        result = await op.execute_tool(
            "workspace.update_todo",
            {"job_id": "job-5", "content": "- [ ] step", "expected_sha256": "abc123"},
            user="tester",
            settings=fake_settings,
        )
        assert result["ok"]
        assert seen[0]["workspace_id"] == "curator/run-job-5"
        assert seen[0]["path"] == "TODO.md"
        assert seen[0]["expected_sha256"] == "abc123"

    async def test_review_decision_validates(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            return 200, {"status": "reviewed"}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        # Confirm-policy tool: a pending confirmation is created first, then the
        # executor itself refuses an invalid decision value.
        args = {"job_id": "j", "decision": "maybe"}
        with pytest.raises(op.ConfirmationRequired) as exc_info:
            await op.execute_tool("curator.review_decision", dict(args), user="tester", settings=fake_settings)
        pending = exc_info.value.confirmation
        await op.decide_confirmation(pending["id"], "approved", decided_by="human")
        with pytest.raises(op.OperatorError, match="decision"):
            await op.execute_tool("curator.review_decision", dict(args, confirmation_id=pending["id"]), user="tester", settings=fake_settings)


class TestRuntimePolicyTools:
    async def test_capacity_change_requires_confirmation_and_applies(self, redis_store, fake_settings):
        args = {"max_parallel_jobs": 4}
        with pytest.raises(op.ConfirmationRequired) as exc_info:
            await op.execute_tool("curator.capacity_change", dict(args), user="tester", settings=fake_settings)
        pending = exc_info.value.confirmation
        await op.decide_confirmation(pending["id"], "approved", decided_by="human")
        result = await op.execute_tool("curator.capacity_change", dict(args, confirmation_id=pending["id"]), user="tester", settings=fake_settings)
        assert result["ok"] and result["data"]["policy"]["max_parallel_jobs"] == "4"
        loaded = await op.load_runtime_policy()
        assert loaded["max_parallel_jobs"] == "4"

    async def test_model_policy_change_applies_overrides(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        # Catalog for validation of the default model name.
        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "catalog-model"}]}, 1.0
            if url.endswith("/api/show"):
                return 200, {"model_info": {"general.context_length": 8192}, "capabilities": {"tools": True}}, 1.0
            raise AssertionError(url)

        monkeypatch.setattr(op, "_http_json", fake_http)
        args = {"default_model": "catalog-model", "allow_remote": "false", "min_context": "4096"}
        with pytest.raises(op.ConfirmationRequired) as exc_info:
            await op.execute_tool("curator.model_policy_change", dict(args), user="tester", settings=fake_settings)
        pending = exc_info.value.confirmation
        await op.decide_confirmation(pending["id"], "approved", decided_by="human")
        result = await op.execute_tool(
            "curator.model_policy_change", dict(args, confirmation_id=pending["id"]), user="tester", settings=fake_settings
        )
        assert result["ok"]
        policy = op.effective_policy(fake_settings, await op.load_runtime_policy())
        assert policy["default_model"] == "catalog-model"
        assert policy["allow_remote"] is False
        assert policy["min_context"] == 4096


class TestChatStore:
    async def test_session_and_messages_roundtrip(self, redis_store):
        session = await op.create_session(user="tester", title="My chat")
        assert session["id"].startswith("cops_")
        latest = await op.latest_session()
        assert latest["id"] == session["id"]

        await op.append_message(session["id"], "user", "hello", delivery="queue")
        await op.append_message(session["id"], "assistant", "hi", meta={"resolved_model": "m"})
        messages = await op.list_messages(session["id"])
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[1]["meta"]["resolved_model"] == "m"

        # Pagination: before_ts excludes the newest message.
        older = await op.list_messages(session["id"], before_ts=messages[1]["ts"])
        assert [m["role"] for m in older] == ["user"]

        # Override requires an existing session.
        await op.set_session_model_override(session["id"], "some-model", "local")
        assert await op.session_model_override(session["id"]) == ("some-model", "local")
        with pytest.raises(op.OperatorError, match="not found"):
            await op.set_session_model_override("cops_missing", "some-model", "local")

    async def test_message_delivery_normalization(self, redis_store):
        session = await op.create_session(user="tester")
        message = await op.append_message(session["id"], "user", "x", delivery="bogus")
        assert message["delivery"] == "queue"
        assert json.dumps(message)  # meta serializable


class TestWorktreeValidation:
    async def test_create_worktree_invalid_name(self, redis_store, fake_settings, monkeypatch: pytest.MonkeyPatch):
        ran: list[list[str]] = []

        class FakeProc:
            returncode = 0
            stdout = b""

            async def communicate(self):
                return b"", b""

        async def fake_exec(*command, **kw):
            ran.append(list(command))
            return FakeProc()

        monkeypatch.setattr(op.asyncio, "create_subprocess_exec", fake_exec)
        with pytest.raises(op.OperatorError, match="Invalid worktree name"):
            await op.execute_tool("curator.create_worktree", {"name": "../escape"}, user="tester", settings=fake_settings)
        result = await op.execute_tool("curator.create_worktree", {"name": "wt-new"}, user="tester", settings=fake_settings)
        assert result["ok"] and ran[0][1] == "worktree" and ran[0][3].endswith("/wt-new")
