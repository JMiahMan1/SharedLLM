"""Deliverable completion checks, batch tool-event mirroring and the v16 reply fixture."""

import asyncio
import inspect
import json
from pathlib import Path
from unittest.mock import patch

from services.gateway import agent_loop
from services.gateway.agent_loop import (
    MissionEventStream,
    extract_action_batch,
    missing_required_deliverable,
    required_deliverables,
)

REPLY_FIXTURE = Path(__file__).parent / "fixtures" / "v16_final_reply.txt"


def test_required_deliverables_finds_named_documents():
    assert required_deliverables("Write the report as report.md in the mission workspace") == ["report.md"]
    assert required_deliverables("save it to `docs/notes.md` when you are done") == ["docs/notes.md"]
    assert required_deliverables('Write "report.md" and then report.md again') == ["report.md"]
    assert required_deliverables("save as ./report.md in the workspace") == ["report.md"]
    assert required_deliverables("Investigate the websocket server and summarise it in chat") == []


def test_required_deliverables_only_names_documents_asked_to_write():
    assert required_deliverables("Read README.md and summarize it") == []
    assert required_deliverables("See notes.txt for details") == []
    assert required_deliverables("Write a summary of README.md and save it as summary.md") == [
        "summary.md"
    ]
    assert required_deliverables("Do not edit CHANGELOG.md; write the summary as summary.md") == [
        "summary.md"
    ]
    assert required_deliverables("Without touching draft.md, write the result as final.md") == [
        "final.md"
    ]
    assert required_deliverables(
        "Write the report as raven-x-report.md in the mission workspace"
    ) == ["raven-x-report.md"]
    assert required_deliverables("save it to docs/notes.md") == ["docs/notes.md"]


def test_missing_required_deliverable_blocks_until_file_is_written():
    async def absent(_path: str) -> str | None:
        return None

    async def present(_path: str) -> str | None:
        return ""  # An empty file still exists; only None means missing.

    assert asyncio.run(missing_required_deliverable("Write report.md", absent)) == "report.md"
    assert asyncio.run(missing_required_deliverable("Write docs/notes.md", absent)) == "docs/notes.md"
    assert asyncio.run(missing_required_deliverable("Write report.md", present)) is None


def test_missing_required_deliverable_accepts_a_written_copy_in_a_subfolder():
    async def absent(_path: str) -> str | None:
        return None

    assert asyncio.run(
        missing_required_deliverable(
            "Write report.md",
            absent,
            written_files=["reports/report.md"],
        )
    ) is None
    assert asyncio.run(
        missing_required_deliverable("Write report.md", absent, written_files=["notes.md"])
    ) == "report.md"


def test_missing_required_deliverable_falls_back_to_a_gated_report():
    async def present(_path: str) -> str | None:
        return ""

    assert asyncio.run(
        missing_required_deliverable("Research it with citations", present, citations_required=True)
    ) == "a cited report"
    assert asyncio.run(
        missing_required_deliverable(
            "Research it with citations", present, citations_required=True,
            gated_reports=["report.md"],
        )
    ) is None


def test_every_completion_path_checks_deliverables():
    src = inspect.getsource(agent_loop.AgentLoop)
    assert src.count("await _missing_deliverable()") >= 6
    assert "The mission is not complete:" in src
    assert "deliverable never written" in src
    assert "MISSION STOPPED: required deliverable never written" in src


def test_read_only_batch_announces_each_member():
    calls = [
        {"@type": "SourceQuoteRequest", "payload": {"source": "a", "api_key": "secret"}},
        {"@type": "WebReadRequest", "payload": {"url": "https://example.com", "ha_token": "secret"}},
    ]
    emitted: list[tuple[str, str]] = []

    async def stream(kind: str, data: str) -> None:
        emitted.append((kind, data))

    asyncio.run(agent_loop.announce_read_only_batch(calls, stream))

    assert [kind for kind, _ in emitted].count("action") == 2
    assert [data for kind, data in emitted if kind == "action"] == [
        "Executing Tool: sourcequoterequest",
        "Executing Tool: webreadrequest",
    ]
    payloads = [json.loads(data) for kind, data in emitted if kind == "action_payload"]
    assert payloads[0]["api_key"] == "[REDACTED]"
    assert payloads[1]["ha_token"] == "[REDACTED]"


def test_read_only_batch_records_each_member_result():
    calls = [
        {"@type": "SourceQuoteRequest", "payload": {"source": "a"}},
        {"@type": "WebReadRequest", "payload": {"url": "https://example.com"}},
    ]
    combined = {
        "status": "SUCCESS",
        "detail": {
            agent_loop._BATCH_RESULTS_KEY: [
                {"status": "SUCCESS", "message": "quoted", "detail": {"full_content": "text"}},
                {"status": "ERROR", "message": "404 Not Found", "detail": {}},
            ]
        },
    }

    async def fake_executor(*_args, **_kwargs):
        return combined

    with patch.object(agent_loop, "_execute_read_only_group", new=fake_executor):
        executed = asyncio.run(
            agent_loop._execute_read_only_group(calls, user_context=None, workspace_id=None)
        )
    results = executed["detail"][agent_loop._BATCH_RESULTS_KEY]

    events = MissionEventStream(mission_id=1, audit_log=[])
    emitted: list[tuple[str, str]] = []

    async def stream(kind: str, data: str) -> None:
        emitted.append((kind, data))

    asyncio.run(agent_loop.record_read_only_batch_members(calls, results, events, stream))

    tool_results = [item["data"] for item in events._file_buf if item["type"] == "tool_result"]
    assert len(tool_results) == 2
    assert [item["tool"] for item in tool_results] == ["sourcequoterequest", "webreadrequest"]
    assert tool_results[0]["result"]["detail"]["full_content"] == {"saved_to": "not saved"}
    assert [data for kind, data in emitted if kind == "result_success"] == ["quoted"]
    assert [data for kind, data in emitted if kind == "result_error"] == ["404 Not Found"]


def test_v16_final_reply_batch_parses_five_calls():
    batch = extract_action_batch(REPLY_FIXTURE.read_text(encoding="utf-8"))
    assert batch is not None
    assert len(batch) == 5
    assert [str(call.get("@type") or call.get("action")).lower() for call in batch] == [
        "sourcequoterequest",
        "sourcequoterequest",
        "sourcequoterequest",
        "webreadrequest",
        "webreadrequest",
    ]
    assert [call["start_line"] for call in batch[:3]] == [1, 301, 601]
