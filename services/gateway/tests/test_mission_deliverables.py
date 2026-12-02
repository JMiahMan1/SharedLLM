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
    missing_required_deliverables,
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


def test_required_deliverables_reads_a_heading_list_with_several_files_per_item():
    query = """Deliverables to create inside workspace demo-ws:
1. Field-Guide.md: A thorough guide covering the theme.
2. Talk-Notes.md, Talk-Notes.docx, Talk-Script.md, and Talk-Script.docx: A complete set; generate clean .docx versions from the markdown files.
3. Slides-Outline.md: A clear slide-by-slide outline.
"""
    assert required_deliverables(query) == [
        "Field-Guide.md",
        "Talk-Notes.md",
        "Talk-Script.md",
        "Slides-Outline.md",
    ]


def test_required_deliverables_reads_bulleted_and_outputs_lists():
    bulleted = """## Deliverables

- report.md: the main report
- appendix.txt - supporting tables
"""
    assert required_deliverables(bulleted) == ["report.md", "appendix.txt"]

    outputs = """Outputs:
1) findings.md
2) summary.rst
"""
    assert required_deliverables(outputs) == ["findings.md", "summary.rst"]

    labels = """Files to create:

findings.md: the findings
notes.txt: working notes
"""
    assert required_deliverables(labels) == ["findings.md", "notes.txt"]


def test_required_deliverables_ignores_sources_named_inside_a_list():
    query = """Deliverables to create:
1. report.md
2. read notes.md for context and write summary.md
3. based on drafts/old.md, produce final.md
"""
    assert required_deliverables(query) == ["report.md", "summary.md", "final.md"]

    assert required_deliverables(
        "Read README.md and summarize it in chat"
    ) == []


def test_multi_file_heading_list_drives_skeletons_and_missing_checks():
    """The mission-start entry point turns the list into per-file deliverables."""
    from services.gateway.deliverable_sections import derive_sections, render_skeleton

    query = """Deliverables to create inside workspace demo-ws:
1. Field-Guide.md: A thorough guide covering the theme.
2. Talk-Notes.md and Talk-Script.md: A complete set.
3. Slides-Outline.md: A clear outline.
"""
    paths = required_deliverables(query)
    assert paths == [
        "Field-Guide.md",
        "Talk-Notes.md",
        "Talk-Script.md",
        "Slides-Outline.md",
    ]
    sections = derive_sections(query)
    assert sections
    for path in paths:
        skeleton = render_skeleton(path, sections)
        assert skeleton.startswith("# ")
        assert "_Pending" in skeleton

    async def absent(_path: str) -> str | None:
        return None

    missing = asyncio.run(missing_required_deliverables(query, absent))
    assert missing == paths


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
