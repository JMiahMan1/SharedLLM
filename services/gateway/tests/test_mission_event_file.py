"""Tests for MissionEventStream file-buffering (record_raw + flush_to_workspace)."""

import asyncio
import inspect
import json
from unittest.mock import MagicMock, patch

import pytest

from services.gateway import agent_loop
from services.gateway.agent_loop import MissionEventStream, _event_log_result


def _make_stream(mission_id: int = 1) -> MissionEventStream:
    return MissionEventStream(mission_id=mission_id, audit_log=[])


def _run(async_fn):
    return asyncio.run(async_fn())


class TestRecordRaw:
    """record_raw appends to the in-memory buffer without writing to disk."""

    def test_record_raw_appends_jsonl(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"action": "shell", "full_content": "big output"})
        assert stream._file_bytes > 0
        assert stream._file_seq == 0
        assert len(stream._file_buf) == 1

    def test_record_raw_multiple_events(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"action": "shell", "i": 1})
        stream.record_raw("tool_result", {"action": "shell", "i": 2})
        assert stream._file_bytes > 0
        assert stream._file_seq == 0  # still not flushed
        assert len(stream._file_buf) == 2

    def test_record_raw_on_empty_stream(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {})
        assert stream._file_bytes > 0
        assert len(stream._file_buf) == 1


class TestFlushToWorkspace:
    """flush_to_workspace writes the buffer to workspace and resets."""

    def test_flush_writes_file(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"type": "a", "v": 1})
        stream.record_raw("tool_result", {"type": "b", "v": 2})
        assert stream._file_bytes > 0

        written_content = []

        async def _test():
            async def fake_write(workspace_id, path, content, user_context):
                written_content.append((workspace_id, path, content))
                return True
            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=fake_write,
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())

        _run(_test)

        assert len(written_content) == 1
        ws_id, path, content = written_content[0]
        assert ws_id == "ws-test"
        assert path == ".raven/events/mission-1-00000.jsonl"
        # Each flushed chunk is JSON Lines: it ends with a newline so later
        # chunks can be concatenated without joining two records together.
        assert content.endswith("\n")
        lines = content.strip().split("\n")
        assert len(lines) == 2
        parsed = [json.loads(line) for line in lines]
        assert parsed[0]["data"]["v"] == 1
        assert parsed[1]["data"]["v"] == 2
        assert stream._file_bytes == 0
        assert stream._file_seq == 1

    def test_flush_resets_buffer(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"x": 1})
        assert stream._file_bytes > 0

        async def _test():
            async def fake_write(*args, **kwargs):
                return True
            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=fake_write,
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())

        _run(_test)

        assert stream._file_bytes == 0
        assert stream._file_buf == []

    def test_flush_failure_retains_buffer(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"x": 1})
        original_bytes = stream._file_bytes

        async def _test():
            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=OSError("disk full"),
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())

        _run(_test)

        # Buffer must survive the failure so it can be retried later
        assert stream._file_bytes == original_bytes
        assert stream._file_buf != []

    def test_flush_seq_increments(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"x": 1})

        async def _test():
            async def fake_write(*args, **kwargs):
                return True
            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=fake_write,
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())
                first_seq = stream._file_seq

                stream.record_raw("tool_result", {"x": 2})
                await stream.flush_to_workspace("ws-test", MagicMock())
                assert stream._file_seq == first_seq + 1

        _run(_test)

    def test_flush_noop_when_empty(self):
        stream = _make_stream()
        written = []

        async def _test():
            async def fake_write(*args, **kwargs):
                written.append(1)
                return True
            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=fake_write,
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())

        _run(_test)
        assert written == []


class TestIntegrationRecordAndFlush:
    """End-to-end: record multiple events, flush, verify file content."""

    def test_full_roundtrip(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"action": "shell", "full_content": "first"})
        stream.record_raw("tool_result", {"action": "shell", "full_content": "second"})

        written_lines: list[str] = []

        async def _test():
            async def fake_write(workspace_id, path, content, user_context):
                written_lines.extend(content.strip().split("\n"))

            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=fake_write,
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())

        _run(_test)

        assert len(written_lines) == 2
        parsed = [json.loads(line) for line in written_lines]
        assert parsed[0]["type"] == "tool_result"
        assert parsed[0]["data"]["action"] == "shell"
        assert parsed[1]["data"]["full_content"] == "second"

    def test_checkpoint_flush_trigger(self):
        """Simulate the checkpoint flush logic: flush when _file_bytes > 256_000."""
        stream = _make_stream()
        # Fill the buffer past the threshold
        big_payload = "x" * 300_000
        stream.record_raw("tool_result", {"big": big_payload})
        assert stream._file_bytes > 256_000

        flushed = []

        async def _test():
            async def fake_write(*args, **kwargs):
                flushed.append(True)
                return True
            with patch(
                "services.gateway.agent_loop._workspace_write_raw",
                side_effect=fake_write,
            ):
                await stream.flush_to_workspace("ws-test", MagicMock())

        _run(_test)

        assert flushed == [True]
        assert stream._file_bytes == 0


class TestEventLogResult:
    """_event_log_result scrubs credentials and swaps full_content for a pointer."""

    def test_event_log_result_scrubs_and_points(self):
        result = _event_log_result(
            {
                "status": "SUCCESS",
                "detail": {
                    "content": "x",
                    "full_content": "A" * 100_000,
                    "token": "sk-abcdefghijklmnopqrstuvwxyz123456",
                },
            },
            [{"source": "https://e.com/a.py"}],
        )
        dumped = json.dumps(result)
        # No 100 KB string anywhere
        assert "AAAA" not in dumped  # 4 chars of the 100k-A string is enough proof
        # full_content is a pointer, not the original value
        assert result["detail"]["full_content"] == {
            "saved_to": ".sources/",
            "sources": ["https://e.com/a.py"],
        }
        # Credential token is gone
        assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in dumped

    def test_event_log_result_no_sources(self):
        result = _event_log_result(
            {"status": "OK", "detail": {"full_content": "huge"}},
            [],
        )
        assert result["detail"]["full_content"] == {"saved_to": "not saved"}


class TestRecordRawSignature:
    """record_raw takes (event_type, payload) — one arg raises TypeError."""

    def test_record_raw_two_args_appends(self):
        stream = _make_stream()
        stream.record_raw("tool_result", {"a": 1})
        assert len(stream._file_buf) == 1
        assert stream._file_buf[0]["type"] == "tool_result"

    def test_record_raw_one_arg_raises_typeerror(self):
        stream = _make_stream()
        with pytest.raises(TypeError):
            stream.record_raw({"a": 1})


class TestSourceIntegrity:
    """Grep the source to confirm the expected call sites exist."""

    def test_agent_loop_has_correct_record_raw_calls(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        # The fixed call site should appear exactly once
        assert src.count('events.record_raw("tool_result"') == 1
        # Old patterns must be gone
        assert "_raw_path" not in src
        assert "_seq_path" not in src
