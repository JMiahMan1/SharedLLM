"""A grounded turn must answer from its own retrieval instead of going to look it up.

Retrieval has already been paid for when the Librarian is handed a context block,
so advertising a search tool on that turn is an invitation to discard it.
Prompting alone did not hold: on 2026-10-06 a grounded turn was given 15,913
characters of its own book passages together with an explicit instruction not to
re-search them, called WebSearchRequest anyway, and summarised Shakespeare's
Macbeth for a question about John R. Macduff. These tests pin the levers that
hold -- search tools are absent from the guide and refused at dispatch -- and
the one exception: the book itself can still be opened (find, chapters,
fetch_text), because retrieved passages are excerpts, not the whole book.
"""
from __future__ import annotations

import pathlib

from services.gateway import orchestrator

GUIDE_PATH = pathlib.Path(__file__).resolve().parents[3] / "prompts" / "single_turn_tool_guide.md"
GUIDE = GUIDE_PATH.read_text(encoding="utf-8")


def test_grounding_removes_the_search_tools_from_the_guide():
    grounded = orchestrator._grounded_tool_guide(GUIDE)

    assert "### ContextSearchRequest" not in grounded
    assert "### WebSearchRequest" not in grounded


def test_grounding_keeps_the_book_reader_with_only_its_read_actions():
    grounded = orchestrator._grounded_tool_guide(GUIDE)

    assert "### CalibreRequest" in grounded
    assert "Read actions on this turn" in grounded
    for action in ("chapters", "find", "fetch_text"):
        assert action in grounded
    assert "they are unavailable" in grounded


def test_grounding_removes_exactly_the_two_search_tools():
    grounded = orchestrator._grounded_tool_guide(GUIDE)

    assert GUIDE.count("### ") - grounded.count("### ") == 2


def test_grounding_leaves_every_other_tool_advertised():
    grounded = orchestrator._grounded_tool_guide(GUIDE)

    for tool in ("### NoteRequest", "### MediaPlayRequest", "### LightControlRequest", "### EntitySearchRequest"):
        assert tool in GUIDE, f"{tool} missing from the real guide, so this test proves nothing"
        assert tool in grounded


def test_grounding_says_the_passages_are_a_starting_point():
    grounded = orchestrator._grounded_tool_guide(GUIDE)

    assert orchestrator._GROUNDING_NOTICE.strip() in grounded
    assert grounded.index("## Available Tools") < grounded.index(orchestrator._GROUNDING_NOTICE.strip())
    assert "starting point" in grounded and "quote what you read" in grounded


def test_the_guide_without_context_is_left_alone():
    """Nothing to answer from means the search tools are still the right way to find out."""
    assert orchestrator._GROUNDED_OMITTED_ACTIONS == (
        "contextsearchrequest",
        "websearchrequest",
    )
    assert {"chapters", "find", "fetch_text"} == orchestrator._GROUNDED_CALIBRE_ACTIONS


async def test_a_grounded_turn_refuses_a_search_tool_call(monkeypatch):
    calls: list[str] = []
    seen_messages: list[list[dict]] = []

    async def _execute(action, tool_data, query, creds, workspace_id=None):
        calls.append(action)
        return "executed"

    monkeypatch.setattr(orchestrator, "_execute_single_tool", _execute)

    replies = iter([
        '{"tool": "WebSearchRequest", "query": "Macduff faith poverty"}',
        "A cited answer from the retrieved passages.",
    ])

    async def _call_ollama(payload, **kwargs):
        seen_messages.append(payload["messages"])
        return {"message": {"content": next(replies)}}

    monkeypatch.setattr(orchestrator, "call_ollama", _call_ollama)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _name: GUIDE)

    answer = await orchestrator._single_turn_inference(
        query="What did Macduff say about poverty?",
        model="test-model",
        system_prompt="You answer carefully.",
        rag_context="[LIBRARY] a passage about trusting God in trial",
        history=[],
        creds=orchestrator.ResolvedCredentials(user="tester"),
        grounded=True,
    )

    assert calls == [], "the search tool ran even though context was already loaded"
    assert len(seen_messages) >= 2, "the model was never told its tool call had been refused"
    handbacks = [
        m["content"]
        for turn in seen_messages
        for m in turn
        if "Tool result:" in m.get("content", "")
    ]
    assert handbacks, "no tool result was ever handed back to the model"
    assert all("not available for this turn" in h for h in handbacks)
    assert answer == "A cited answer from the retrieved passages."


async def test_a_grounded_turn_can_open_the_book_and_find_a_passage(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def _execute(action, tool_data, query, creds, workspace_id=None):
        calls.append((action, tool_data))
        return "Found a passage in chapter 4."

    monkeypatch.setattr(orchestrator, "_execute_single_tool", _execute)
    replies = iter([
        '{"tool": "CalibreRequest", "action": "find", "query": "Wild at Heart", "text": "the wound"}',
        "A quoted answer from chapter 4.",
    ])

    async def _call_ollama(payload, **kwargs):
        return {"message": {"content": next(replies)}}

    monkeypatch.setattr(orchestrator, "call_ollama", _call_ollama)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _name: GUIDE)

    answer = await orchestrator._single_turn_inference(
        query="What does Wild at Heart say about the wound?",
        model="test-model",
        system_prompt="You answer carefully.",
        rag_context="[LIBRARY] an excerpt about the wound",
        history=[],
        creds=orchestrator.ResolvedCredentials(user="tester"),
        grounded=True,
    )

    assert [action for action, _data in calls] == ["calibrerequest"]
    assert calls[0][1]["payload"]["action"] == "find"
    assert answer == "A quoted answer from chapter 4."


async def test_a_grounded_turn_refuses_shelf_browsing(monkeypatch):
    calls: list[str] = []
    seen_messages: list[list[dict]] = []

    async def _execute(action, tool_data, query, creds, workspace_id=None):
        calls.append(action)
        return "executed"

    monkeypatch.setattr(orchestrator, "_execute_single_tool", _execute)
    replies = iter([
        '{"tool": "CalibreRequest", "action": "search", "query": "Macduff"}',
        "I will answer from the passages.",
    ])

    async def _call_ollama(payload, **kwargs):
        seen_messages.append(payload["messages"])
        return {"message": {"content": next(replies)}}

    monkeypatch.setattr(orchestrator, "call_ollama", _call_ollama)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _name: GUIDE)

    answer = await orchestrator._single_turn_inference(
        query="What did Macduff say?",
        model="test-model",
        system_prompt="You answer carefully.",
        rag_context="[LIBRARY] a passage about Macduff",
        history=[],
        creds=orchestrator.ResolvedCredentials(user="tester"),
        grounded=True,
    )

    assert calls == []
    handbacks = [
        m["content"]
        for turn in seen_messages
        for m in turn
        if "Tool result:" in m.get("content", "")
    ]
    assert handbacks and "action=find" in handbacks[0]
    assert answer == "I will answer from the passages."


async def test_an_ungrounded_turn_still_uses_the_search_tool(monkeypatch):
    calls: list[str] = []
    seen_messages: list[list[dict]] = []

    async def _execute(action, tool_data, query, creds, workspace_id=None):
        calls.append(action)
        return "Search results for 'anything': some results"

    monkeypatch.setattr(orchestrator, "_execute_single_tool", _execute)

    replies = iter([
        '{"tool": "WebSearchRequest", "query": "anything"}',
        "A final answer.",
    ])

    async def _call_ollama(payload, **kwargs):
        seen_messages.append(payload["messages"])
        return {"message": {"content": next(replies)}}

    monkeypatch.setattr(orchestrator, "call_ollama", _call_ollama)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _name: GUIDE)

    answer = await orchestrator._single_turn_inference(
        query="What is happening in the news?",
        model="test-model",
        system_prompt="You answer carefully.",
        rag_context="",
        history=[],
        creds=orchestrator.ResolvedCredentials(user="tester"),
    )

    assert calls == ["websearchrequest"]
    assert answer == "A final answer."
    handbacks = [
        m["content"]
        for turn in seen_messages
        for m in turn
        if "Tool result:" in m.get("content", "")
    ]
    assert handbacks, "the tool result never reached the model"
    assert "Search results for 'anything'" in handbacks[0]


def test_a_complete_text_gets_only_the_reading_tools():
    """A Bible question carried 9,090 tokens of tools it could not use, 23 s of reading (Dec 2026)."""
    guide = orchestrator._reading_tool_guide(GUIDE)

    assert [line for line in guide.splitlines() if line.startswith("### ")] == ["### CalibreRequest", "### BibleRequest"]
    assert "## Output Format" in guide
    assert orchestrator._GROUNDING_NOTICE.strip() in guide
    assert len(guide) < len(GUIDE) / 6


async def test_a_question_with_its_complete_text_is_sent_with_the_short_guide(monkeypatch):
    seen: list[list[dict]] = []

    async def _call_ollama(payload, **kwargs):
        seen.append(payload["messages"])
        return {"message": {"content": "For all people."}}

    monkeypatch.setattr(orchestrator, "call_ollama", _call_ollama)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _name: GUIDE)
    answer = await orchestrator._single_turn_inference(
        query="Passage: Luke 2:10. Who is it for?", model="test-model", system_prompt="You help readers.",
        rag_context="", history=[], creds=orchestrator.ResolvedCredentials(user="tester"),
        grounded=True, complete_text=True,
    )
    assert answer == "For all people."
    assert "### LightControlRequest" not in seen[0][0]["content"]
    assert "### BibleRequest" in seen[0][0]["content"]
