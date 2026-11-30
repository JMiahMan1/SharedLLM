"""v20 ledger: Raven keeps its promise.

Fixes for the Sendspin v20 run:
1. A hard deadline gate at 85% of the budget — only the deliverable write executes.
2. A bounded salvage write when the loop exits on a cap with the deliverable missing.
3. A truthful 'failed' status when the deliverable still was not written.
4. Event shards that survive every iteration and unserializable payloads.
5. The inference-options log line prints the real options.
"""

import asyncio
import inspect
import json

from services.gateway import agent_loop

DELIVERABLE = "raven-sendspin-report.md"
FAIL_LINE = f"Required deliverable {DELIVERABLE} was not written"


def _gate(action_name, payload, *, due=True, missing=(DELIVERABLE,)):
    return agent_loop.deliverable_deadline_gate(
        deadline_due=due,
        missing_deliverables=missing,
        action_name=action_name,
        payload=payload,
    )


def _agent_loop_source():
    return inspect.getsource(agent_loop.AgentLoop)


class TestHardDeadlineGate:
    def test_write_of_required_deliverable_passes(self):
        assert (
            _gate(
                "WorkspaceFileWriteRequest",
                {"file_path": DELIVERABLE, "content": "# Bonsai"},
            )
            is None
        )

    def test_write_alias_and_path_key_passes(self):
        assert (
            _gate("write_file", {"path": f"./{DELIVERABLE}", "content": "x"}) is None
        )

    def test_write_in_subdir_matches_by_basename(self):
        assert (
            _gate(
                "WorkspaceFileWriteRequest",
                {"file_path": f"reports/{DELIVERABLE.title()}", "content": "x"},
            )
            is None
        )

    def test_multi_edit_touching_deliverable_passes(self):
        payload = {"edits": [{"path": "notes.md"}, {"file_path": DELIVERABLE}]}
        assert _gate("MultiFileEditRequest", payload) is None

    def test_shell_refused_at_deadline(self):
        refusal = _gate(
            "WorkspaceShellRequest", {"command": "grep -r bonsai logs/"}
        )
        assert refusal is not None
        assert DELIVERABLE in refusal
        assert "Only a write that creates" in refusal
        assert "re-reading files you already read is not needed" in refusal

    def test_patch_refused_at_deadline(self):
        assert (
            _gate(
                "WorkspaceFilePatchRequest", {"file_path": DELIVERABLE, "patch": "x"}
            )
            is not None
        )

    def test_write_of_other_file_refused(self):
        refusal = _gate("WorkspaceFileWriteRequest", {"file_path": "other.md"})
        assert refusal is not None
        assert DELIVERABLE in refusal

    def test_multi_edit_without_deliverable_refused(self):
        refusal = _gate("MultiFileEditRequest", {"edits": [{"path": "notes.md"}]})
        assert refusal is not None
        assert DELIVERABLE in refusal

    def test_everything_allowed_before_deadline(self):
        assert _gate(
            "WorkspaceShellRequest", {"command": "grep -r bonsai logs/"}, due=False
        ) is None

    def test_pseudo_path_never_triggers_refusal(self):
        """'a cited report' has no file to write; the gate stays out of the way."""
        refusal = _gate(
            "WorkspaceShellRequest",
            {"command": "true"},
            missing=("a cited report",),
        )
        assert refusal is None


class TestDeadlineThreshold:
    def test_steps_threshold(self):
        due = agent_loop._deliverable_deadline_due
        assert due(50, 60, None, None) is False
        assert due(51, 60, None, None) is True
        assert due(44, 60, None, None) is False

    def test_time_threshold(self):
        due = agent_loop._deliverable_deadline_due
        assert due(10, 60, 100.0, 1000.0) is True
        assert due(10, 60, 300.0, 1000.0) is False
        assert due(10, 60, None, None) is False

    def test_hard_fraction_constant(self):
        assert agent_loop.DELIVERABLE_HARD_FRACTION == 0.85


class TestBatchQueueDiscard:
    def test_refused_call_discards_the_queued_batch(self):
        pending_batch = [
            {"action": "WorkspaceShellRequest", "payload": {"command": "true"}},
            {"action": "WorkspaceFileReadRequest", "payload": {"file_path": "a.py"}},
        ]
        refusal = _gate("WorkspaceShellRequest", {"command": "true"})
        assert refusal is not None
        pending_batch.clear()
        assert agent_loop._next_batch_step(pending_batch) == (False, None)

    def test_agent_loop_gates_both_call_paths_and_discards_queue(self):
        src = _agent_loop_source()
        assert src.count("deliverable_deadline_gate(") == 2
        assert src.count("pending_batch.clear()") >= 3
        assert "if _gate_due and _gate_missing:" in src


class TestSalvageWrite:
    def _write_reply(self, file_path=DELIVERABLE):
        return json.dumps(
            {
                "@type": "WorkspaceFileWriteRequest",
                "file_path": file_path,
                "content": "# Bonsai study\n- the tree lives\n",
            }
        )

    def test_write_reply_to_deliverable_is_accepted(self):
        got = agent_loop.salvage_write_from_reply(self._write_reply(), DELIVERABLE)
        assert got == "# Bonsai study\n- the tree lives\n"

    def test_write_reply_with_prefix_and_case_variant_is_accepted(self):
        got = agent_loop.salvage_write_from_reply(
            self._write_reply("./reports/Raven-Sendspin-Report.md"), DELIVERABLE
        )
        assert "Bonsai" in got

    def test_write_to_wrong_path_is_rejected(self):
        assert agent_loop.salvage_write_from_reply(self._write_reply("x.md"), DELIVERABLE) is None

    def test_non_write_reply_is_rejected(self):
        shell = json.dumps(
            {"@type": "WorkspaceShellRequest", "payload": {"command": "ls"}}
        )
        assert agent_loop.salvage_write_from_reply(shell, DELIVERABLE) is None

    def test_prose_reply_is_rejected(self):
        assert (
            agent_loop.salvage_write_from_reply("The mission is done.", DELIVERABLE)
            is None
        )

    def test_empty_reply_is_rejected(self):
        assert agent_loop.salvage_write_from_reply(None, DELIVERABLE) is None

    def test_salvage_uses_big_thinking_off_inference(self):
        options = agent_loop._mission_phase_options(
            temperature=0.0, num_predict=6144
        )
        assert options == {
            "temperature": 0.0,
            "num_predict": 6144,
            "enable_thinking": False,
        }

    def test_salvage_block_pins_the_brief_in_the_loop(self):
        src = _agent_loop_source()
        assert "Write {_salvage_path} now as a single" in src
        assert "WorkspaceFileWriteRequest using only facts from the findings below;" in src
        assert "cite file:line for each claim." in src
        assert "num_predict=6144" in src
        assert 'if _budget_exit in ("time", "steps")' in src
        assert "_salvage_attempted = True" in src


class TestTruthfulFailureStatus:
    def test_failure_line_is_a_stopped_early_prefix(self):
        assert agent_loop.mission_stopped_early(FAIL_LINE) is True

    def test_normal_prose_is_not_stopped_early(self):
        assert agent_loop.mission_stopped_early("Bonsai notes collected.") is False

    def test_failure_line_is_not_persisted_as_learning(self):
        assert agent_loop.should_persist_learning(FAIL_LINE) is False

    def test_failure_line_survives_verbatim(self):
        src = _agent_loop_source()
        assert 'ans = f"Required deliverable {_still_missing[0]} was not written"' in src
        assert "not _deliverable_failed and" in src


class TestInferenceOptionsLog:
    def test_log_line_prints_runtime_options(self):
        src = _agent_loop_source()
        assert "Inference options: {ollama_payload['options']}" in src
        assert "Inference options: {vram_params}" not in src


class _FakeRedis:
    def __init__(self):
        self.calls = []

    async def rpush(self, key, value):
        self.calls.append(("rpush", key))

    async def ltrim(self, key, start, end):
        self.calls.append(("ltrim", key))

    async def expire(self, key, ttl):
        self.calls.append(("expire", key))

    async def publish(self, key, value):
        self.calls.append(("publish", key))


class _FakeWorkspaceWriter:
    def __init__(self, fail_until=0):
        self.written = []
        self.fail_until = fail_until

    async def __call__(self, workspace_id, relative_path, content, user_context):
        self.written.append((relative_path, content))
        return len(self.written) > self.fail_until


async def _drive_mission_events(stream, with_bad_payload=False):
    for i in range(1, 61):
        await stream.event("system", f"Agent loop iteration {i}/60 started.")
    stream.record_raw("tool_result", {"tool": "workspaceshellrequest"})
    stream.record_raw("tool_result", {"tool": "workspacefilereadrequest"})
    if with_bad_payload:
        stream.record_raw(
            "tool_result",
            {"tool": "bad", "p": {"weird": {1, 2, 3}}, "b": b"\x01\x02"},
        )


class TestEventShardsSurviveTheWholeMission:
    def test_all_sixty_iterations_land_in_one_shard(self, monkeypatch):
        redis = _FakeRedis()
        writer = _FakeWorkspaceWriter()
        monkeypatch.setattr(agent_loop, "_stream_redis", redis)
        monkeypatch.setattr(agent_loop, "_workspace_write_raw", writer)

        async def run():
            stream = agent_loop.MissionEventStream("m6", [])
            await _drive_mission_events(stream, with_bad_payload=True)
            await stream.flush_to_workspace("ws-6", {"user": "id"})
            return stream

        stream = asyncio.run(run())
        assert len(writer.written) == 1
        name, content = writer.written[0]
        assert name == ".raven/events/mission-m6-00000.jsonl"
        for i in range(1, 61):
            assert f"Agent loop iteration {i}/60 started." in content
        assert content.count("tool_result") >= 3
        assert redis.calls, "redis streaming still happened"
        assert stream._file_buf == []
        assert stream._file_bytes == 0

    def test_second_flush_after_drain_writes_nothing(self, monkeypatch):
        redis = _FakeRedis()
        writer = _FakeWorkspaceWriter()
        monkeypatch.setattr(agent_loop, "_stream_redis", redis)
        monkeypatch.setattr(agent_loop, "_workspace_write_raw", writer)

        async def run():
            stream = agent_loop.MissionEventStream("m7", [])
            await _drive_mission_events(stream)
            await stream.flush_to_workspace("ws-7", {})
            before = len(writer.written)
            await stream.flush_to_workspace("ws-7", {})
            return stream, before

        stream, before = asyncio.run(run())
        assert before == 1
        assert len(writer.written) == 1
        assert stream._file_buf == []

    def test_failed_shard_write_is_retried_next_flush(self, monkeypatch):
        redis = _FakeRedis()
        writer = _FakeWorkspaceWriter(fail_until=1)
        monkeypatch.setattr(agent_loop, "_stream_redis", redis)
        monkeypatch.setattr(agent_loop, "_workspace_write_raw", writer)

        async def run():
            stream = agent_loop.MissionEventStream("m8", [])
            await _drive_mission_events(stream)
            await stream.flush_to_workspace("ws-8", {})
            kept = len(stream._file_buf)
            await stream.flush_to_workspace("ws-8", {})
            return stream, kept

        stream, kept = asyncio.run(run())
        assert kept == 62
        assert len(writer.written) == 2
        assert stream._file_buf == []
        first_failed, retried = writer.written
        assert retried == first_failed

    def test_oversized_buffer_splits_into_file_shards(self, monkeypatch):
        redis = _FakeRedis()
        writer = _FakeWorkspaceWriter()
        monkeypatch.setattr(agent_loop, "_stream_redis", redis)
        monkeypatch.setattr(agent_loop, "_workspace_write_raw", writer)
        monkeypatch.setattr(agent_loop, "RAVEN_EVENT_SHARD_BYTES", 200)

        async def run():
            stream = agent_loop.MissionEventStream("m9", [])
            for i in range(1, 11):
                await stream.event("system", f"Agent loop iteration {i}/10 started.")
            await stream.flush_to_workspace("ws-9", {})
            return stream

        stream = asyncio.run(run())
        assert len(writer.written) > 1
        assert stream._file_buf == []
        expected = [f"Agent loop iteration {i}/10 started." for i in range(1, 11)]
        combined = "".join(content for _, content in writer.written)
        for line in expected:
            assert line in combined
        for _, content in writer.written:
            assert len(content) <= 400 or content.count("Agent loop") == 1


class TestSalvageWriteTimeout:
    def test_default_is_ten_minutes(self, monkeypatch):
        monkeypatch.delenv(agent_loop.SALVAGE_WRITE_TIMEOUT_ENV, raising=False)
        assert agent_loop.SALVAGE_WRITE_TIMEOUT_S == 600.0
        assert agent_loop.salvage_write_timeout_s() == 600.0

    def test_env_override_is_read_at_call_time(self, monkeypatch):
        monkeypatch.setenv(agent_loop.SALVAGE_WRITE_TIMEOUT_ENV, "900")
        assert agent_loop.salvage_write_timeout_s() == 900.0
        monkeypatch.setenv(agent_loop.SALVAGE_WRITE_TIMEOUT_ENV, "45.5")
        assert agent_loop.salvage_write_timeout_s() == 45.5

    def test_invalid_env_values_fall_back_to_default(self, monkeypatch):
        for bad in ("", "   ", "soon", "0", "-5", "nan", "inf"):
            monkeypatch.setenv(agent_loop.SALVAGE_WRITE_TIMEOUT_ENV, bad)
            assert agent_loop.salvage_write_timeout_s() == 600.0
