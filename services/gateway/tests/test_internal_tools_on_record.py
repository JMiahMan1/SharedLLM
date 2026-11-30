"""Gateway-handled tools must reach the live trace and the full event record.

Tools dispatched inside the gateway (SourceQuoteRequest, objectives, recall,
...) set ``_skip_post`` and bypass the HTTP block that emits ``action_payload``
and ``events.record_raw("tool_result")``. They still need to show up in Inspect
and in ``.raven/events``.
"""

import ast
import asyncio
import inspect
import json
from unittest.mock import MagicMock

from services.gateway import agent_loop


def _collector():
    emitted: list[tuple[str, str]] = []

    async def stream_event(kind: str, data: str) -> None:
        emitted.append((kind, data))

    return emitted, stream_event


def _branches():
    """The ``if _skip_post`` and ``if not _skip_post`` nodes in AgentLoop."""
    tree = ast.parse(inspect.getsource(agent_loop.AgentLoop))
    skip = posted = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if isinstance(test, ast.Name) and test.id == "_skip_post":
            skip = node
        elif (
            isinstance(test, ast.UnaryOp)
            and isinstance(test.op, ast.Not)
            and isinstance(test.operand, ast.Name)
            and test.operand.id == "_skip_post"
        ):
            posted = node
    assert skip is not None and posted is not None
    return skip, posted


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    found = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if (isinstance(func, ast.Name) and func.id == name) or (
            isinstance(func, ast.Attribute) and func.attr == name
        ):
            found.append(child)
    return found


def test_source_quote_internal_call_emits_one_payload_and_one_record():
    source = "https://example.com/src.py"
    payload = {
        "@type": "SourceQuoteRequest",
        "source": source,
        "start_line": 12,
        "end_line": 20,
        "github_token": "ghp_supersecret",
    }
    exec_data = asyncio.run(
        agent_loop._source_quote_result(
            payload, {source: "\n".join(f"line {i}" for i in range(1, 61))}
        )
    )
    assert exec_data["status"] == "SUCCESS"

    events = MagicMock()
    emitted, stream_event = _collector()
    asyncio.run(
        agent_loop._record_internal_call(
            "sourcequoterequest", payload, exec_data, events, stream_event
        )
    )

    payloads = [json.loads(data) for kind, data in emitted if kind == "action_payload"]
    assert len(payloads) == 1
    assert payloads[0]["source"] == source
    assert payloads[0]["start_line"] == 12
    assert payloads[0]["end_line"] == 20
    assert payloads[0]["github_token"] == "[REDACTED]"

    assert events.record_raw.call_count == 1
    event_type, record = events.record_raw.call_args.args
    assert event_type == "tool_result"
    assert record["tool"] == "sourcequoterequest"
    assert record["request"]["source"] == source
    assert record["request"]["github_token"] == "[REDACTED]"
    assert record["result"]["status"] == "SUCCESS"
    assert "line 12" in json.dumps(record["result"])
    assert "ghp_supersecret" not in json.dumps(record)


def test_posted_tool_still_records_exactly_once():
    skip, posted = _branches()
    # The posted path owns the only direct record_raw call in AgentLoop; the
    # skip path owns the only helper call. Neither path calls the other's.
    assert len(_calls(posted, "record_raw")) == 1
    assert not _calls(skip, "record_raw")
    assert not _calls(posted, "_record_internal_call")
    assert len(_calls(skip, "_record_internal_call")) == 1

    src = inspect.getsource(agent_loop.AgentLoop)
    assert src.count('events.record_raw("tool_result"') == 1


def test_skip_post_path_can_reach_tool_result_record():
    helper_src = inspect.getsource(agent_loop._record_internal_call)
    assert 'record_raw("tool_result"' in helper_src
    assert "_payload_for_action_log(payload)" in helper_src
    assert "sanitize_for_llm(payload)" in helper_src

    skip, _ = _branches()
    assert _calls(skip, "_record_internal_call")
