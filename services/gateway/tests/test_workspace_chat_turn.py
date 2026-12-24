"""Workspace chat turns stream as events and are kept as a conversation."""
import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import services.gateway.orchestrator as orchestrator
import services.gateway.turn_wait as turn_wait
import services.gateway.workspace_chat as workspace_chat
from services.gateway import main as gateway_main
from services.gateway.main import app
from services.gateway.workspace_chat import TurnTranscript, history_from


@pytest.fixture
def store(monkeypatch):
    """An in-memory stand-in for identity's chat store."""
    chats = {"c1": {"id": "c1", "title": "New chat", "messages": [
        {"role": "user", "parts": [{"type": "text", "text": "What is in this workspace?"}]},
        {"role": "assistant", "parts": [{"type": "reasoning", "text": "hmm"}, {"type": "text", "text": "A sermon video."}]},
    ]}}
    calls = []

    async def fake_identity_chat(method, path, *, identity_url, auth_header, json=None, params=None):
        calls.append((method, path, json))
        chat_id = path.strip("/").split("/")[0] if path else ""
        if method == "GET" and path == "/c1":
            return 200, chats["c1"]
        if method == "POST" and path.endswith("/messages"):
            chats[chat_id]["messages"].append(json)
            return 200, {"id": len(chats[chat_id]["messages"]), **json}
        return 404, {"detail": "Chat not found"}

    monkeypatch.setattr(workspace_chat, "identity_chat", fake_identity_chat)
    monkeypatch.setattr(gateway_main, "_resolve_identity_from_request", AsyncMock(return_value={"user": "alex", "is_admin": True}))
    monkeypatch.setattr(gateway_main, "get_assistant_model", AsyncMock(return_value="assistant-model"))
    monkeypatch.setattr(gateway_main, "_workspace_context", AsyncMock(return_value=""))
    monkeypatch.setattr(gateway_main, "select_system_instruction_for_query", lambda q, m: "SYSTEM")
    return {"chats": chats, "calls": calls}


def _turn(client, message="Transcribe the mkv", mode="single_task"):
    resp = client.post("/api/workspaces/sermon/chats/c1/turn", json={"message": message, "mode": mode},
                       headers={"Authorization": "Bearer t"})
    assert resp.status_code == 200, resp.text
    return [json.loads(line) for line in resp.text.splitlines() if line.strip()]


def test_a_turn_streams_its_steps_and_is_stored_as_parts(store, monkeypatch):
    seen = {}

    async def fake_inference(**kwargs):
        seen.update(kwargs)
        emit = kwargs["event_callback"]
        await emit({"type": "step", "n": 1})
        await emit({"type": "thinking", "text": "Find the video.", "step": 1})
        await emit({"type": "tool_call", "id": "step1", "name": "WorkspaceSearchRequest", "input": {"query": "mkv"}, "preamble": "Let me look."})
        await emit({"type": "tool_result", "id": "step1", "output": "File names that match:\n- service.mkv"})
        await emit({"type": "text", "text": "It is ", "step": "final"})
        return "It is service.mkv; transcribing needs Raven."

    monkeypatch.setattr(orchestrator, "_single_turn_inference", fake_inference)
    events = _turn(TestClient(app))

    kinds = [e["type"] for e in events]
    assert kinds[0] == "start" and kinds[-1] == "done"
    assert {"thinking", "tool_call", "tool_result", "text"} <= set(kinds)

    # The conversation so far went to the model: prose only, no thinking.
    assert seen["history"] == [
        {"role": "user", "content": "What is in this workspace?"},
        {"role": "assistant", "content": "A sermon video."},
    ]
    stored = store["chats"]["c1"]["messages"]
    assert stored[-2] == {"role": "user", "parts": [{"type": "text", "text": "Transcribe the mkv"}], "meta": {"mode": "single_task"}}
    reply = stored[-1]
    assert [p["type"] for p in reply["parts"]] == ["reasoning", "text", "tool", "text"]
    assert reply["parts"][2]["status"] == "done" and "service.mkv" in reply["parts"][2]["output"]
    assert reply["parts"][-1]["text"] == "It is service.mkv; transcribing needs Raven."
    assert reply["meta"]["status"] == "done" and reply["meta"]["model"] == "assistant-model"


def test_a_failed_turn_is_stored_with_its_error(store, monkeypatch):
    async def refusing(**kwargs):
        raise orchestrator.InferenceUnavailable("queue_timeout")

    monkeypatch.setattr(orchestrator, "_single_turn_inference", refusing)
    events = _turn(TestClient(app))
    assert events[-1]["type"] == "error"
    reply = store["chats"]["c1"]["messages"][-1]
    assert reply["meta"]["status"] == "error"
    assert reply["parts"][-1]["type"] == "error"


def test_an_empty_message_is_refused(store):
    resp = TestClient(app).post("/api/workspaces/sermon/chats/c1/turn", json={"message": "  "}, headers={"Authorization": "Bearer t"})
    assert resp.status_code == 400


def test_a_missing_chat_is_not_found(store):
    resp = TestClient(app).post("/api/workspaces/sermon/chats/nope/turn", json={"message": "hi"}, headers={"Authorization": "Bearer t"})
    assert resp.status_code == 404


def test_tool_inputs_never_carry_credentials():
    safe = orchestrator._public_tool_input({"payload": {"query": "mkv", "user_context": {"nextcloud_pass": "x"}, "password": "p", "api_key": "k"}})
    assert safe == {"query": "mkv"}


def test_a_tool_preamble_keeps_the_prose_and_drops_the_call():
    assert orchestrator._tool_preamble('Let me look.\n```json\n{"tool": "WorkspaceSearchRequest", "query": "mkv"}\n```') == "Let me look."


def test_history_keeps_prose_and_trims_from_the_oldest():
    messages = [{"role": "user", "parts": [{"type": "text", "text": "x" * 7000}]},
                {"role": "assistant", "parts": [{"type": "tool", "name": "t"}, {"type": "text", "text": "y" * 7000}]},
                {"role": "user", "parts": [{"type": "text", "text": "now?"}]}]
    history = history_from(messages)
    assert [m["role"] for m in history] == ["assistant", "user"]


def test_a_stopped_turn_marks_running_tools_aborted():
    t = TurnTranscript()
    t.add({"type": "tool_call", "id": "s1", "name": "STTRequest", "input": {}})
    parts = t.finish(None, status="aborted")
    assert parts[0]["status"] == "aborted"


async def test_the_inference_loop_reports_each_step_as_events(monkeypatch):
    replies = iter([
        ("Find it.", 'Let me look.\n```json\n{"tool": "WorkspaceSearchRequest", "query": "mkv"}\n```'),
        ("Got it.", "It is service.mkv."),
    ])

    async def fake_call(payload, **kwargs):
        thinking, content = next(replies)
        cb = payload["chunk_callback"]
        await cb({"type": "thinking", "text": thinking})
        await cb({"type": "content", "text": content})
        return {"message": {"content": content}}

    async def fake_exec(action, tool_data, query, creds, workspace_id=None):
        return "File names that match:\n- service.mkv"

    monkeypatch.setattr(orchestrator, "call_ollama", fake_call)
    monkeypatch.setattr(orchestrator, "_execute_single_tool", fake_exec)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _n: "Tools: WorkspaceSearchRequest")
    events = []

    async def collect(event):
        events.append(event)

    answer = await orchestrator._single_turn_inference(
        query="find the mkv", model="m", system_prompt="S", rag_context="", history=[],
        creds=orchestrator.ResolvedCredentials(user="u"), workspace_id="sermon", event_callback=collect,
        show_thinking=True,
    )
    assert answer == "It is service.mkv."
    kinds = [e["type"] for e in events]
    assert kinds == ["step", "thinking", "text", "tool_call", "tool_result", "step", "thinking", "text"]
    call = events[3]
    assert call["name"] == "WorkspaceSearchRequest" and call["preamble"] == "Let me look." and call["input"] == {"query": "mkv"}

async def test_default_workspace_chat_does_not_stream_thinking(monkeypatch):
    async def fake_call(payload, **kwargs):
        callback = payload["chunk_callback"]
        await callback({"type": "thinking", "text": "secret reasoning"})
        await callback({"type": "content", "text": "Final answer."})
        return {"message": {"content": "Final answer."}}

    monkeypatch.setattr(orchestrator, "call_ollama", fake_call)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", lambda _name: "Tools: WorkspaceSearchRequest")

    events = []
    async def collect(event):
        events.append(event)

    answer = await orchestrator._single_turn_inference(
        query="find the mkv", model="m", system_prompt="S", rag_context="", history=[],
        creds=orchestrator.ResolvedCredentials(user="u"), workspace_id="sermon", event_callback=collect,
    )

    assert answer == "Final answer."
    assert [event["type"] for event in events] == ["step", "text"]
    assert all(event.get("text") != "secret reasoning" for event in events)


# Waiting in line, trying again, and going on without the page.

RUNTIME = {"cards_busy_with": None, "loaded_models": [{"name": "Qwen:latest"}], "slot_waiters": {}}


@pytest.mark.parametrize("change, reason", [
    ({"cards_busy_with": "picture"}, "picture"),
    ({"cards_busy_with": "song"}, "song"),
    ({"loaded_models": []}, "loading"),
    ({"slot_waiters": {"qwen": {"total": 2}}}, "line"),
    ({"slot_waiters": {"another": {"total": 2}}}, None),
    ({}, None),
])
def test_the_reason_comes_from_what_the_model_server_does(change, reason):
    assert turn_wait.why_it_waits({**RUNTIME, **change}, "qwen") == reason


async def test_a_full_server_is_waited_for_and_the_page_hears_why(monkeypatch):
    monkeypatch.setattr(turn_wait, "PATIENCE_S", 0)
    monkeypatch.setattr(turn_wait, "LOOK_EVERY_S", 0.02)
    monkeypatch.setattr(turn_wait, "ask_why", AsyncMock(return_value="picture"))
    events, chunks, tries = [], [], []

    async def call(on_chunk):
        tries.append(1)
        await asyncio.sleep(0.03)
        if len(tries) < 3:
            raise RuntimeError("No slots available")
        await on_chunk("hello")
        await asyncio.sleep(0.06)
        return {"ok": True}

    async def emit(event):
        events.append(event)

    async def on_chunk(chunk):
        chunks.append((chunk, len(events)))

    refused = lambda exc: "No slots" in str(exc)  # noqa: E731
    assert await turn_wait.wait_in_line(call, emit=emit, model="m", on_chunk=on_chunk, refused=refused) == {"ok": True}
    assert len(tries) == 3 and events[0]["type"] == "waiting" and events[0]["reason"] == "picture"
    assert chunks == [("hello", len(events))], "nothing about waiting once the answer has begun"


async def test_a_real_failure_and_an_endless_line_are_not_waited_out(monkeypatch):
    monkeypatch.setattr(turn_wait, "LOOK_EVERY_S", 0.01)
    monkeypatch.setattr(turn_wait, "WAIT_LIMIT_S", 0.05)

    async def emit(_event):
        pass

    for refused, at_least in ((lambda _exc: False, 0), (lambda _exc: True, 0.05)):
        begun = time.monotonic()
        with pytest.raises(RuntimeError):
            await turn_wait.wait_in_line(AsyncMock(side_effect=RuntimeError("x")), emit=emit, model="m",
                                         on_chunk=None, refused=refused)
        assert time.monotonic() - begun >= at_least


def test_trying_again_asks_the_same_message_without_storing_it_twice(store, monkeypatch):
    seen = []

    async def answer(**kwargs):
        seen.append(kwargs["history"])
        if len(seen) == 1:
            raise orchestrator.InferenceUnavailable("No slots available")
        return "Here it is."

    monkeypatch.setattr(orchestrator, "_single_turn_inference", answer)
    client = TestClient(app)
    assert _turn(client)[-1]["type"] == "error"
    resp = client.post("/api/workspaces/sermon/chats/c1/turn", headers={"Authorization": "Bearer t"},
                       json={"message": "Transcribe the mkv", "mode": "single_task", "retry": True})
    assert json.loads(resp.text.splitlines()[-1])["type"] == "done"
    asked = [m for m in store["chats"]["c1"]["messages"] if m["role"] == "user" and "Transcribe" in m["parts"][0]["text"]]
    assert len(asked) == 1 and seen[0] == seen[1], "the model sees the same conversation as the first time"


async def test_a_waiting_turn_goes_on_without_the_page_until_it_is_stopped(store, monkeypatch):
    go = asyncio.Event()

    async def slow(**kwargs):
        await kwargs["event_callback"]({"type": "waiting", "reason": "picture", "seconds": 4})
        await go.wait()
        return "Done while you were away."

    monkeypatch.setattr(orchestrator, "_single_turn_inference", slow)
    request = AsyncMock()
    request.headers = {"Authorization": "Bearer t"}
    request.json = AsyncMock(return_value={"message": "Take your time", "mode": "single_task"})

    async def leave_after_waiting():
        response = await gateway_main.workspace_chat_turn("sermon", "c1", request)
        async for line in response.body_iterator:
            if '"waiting"' in line:
                break
        await response.body_iterator.aclose()

    await leave_after_waiting()
    chat = await gateway_main.get_workspace_chat("sermon", "c1", request)
    assert chat["running"]["waiting"]["reason"] == "picture"
    turn = workspace_chat.RUNNING["c1"].task
    go.set()
    await asyncio.wait_for(turn, 5)
    assert store["chats"]["c1"]["messages"][-1]["parts"][-1]["text"] == "Done while you were away."
    assert (await gateway_main.get_workspace_chat("sermon", "c1", request))["running"] is None

    go.clear()
    await leave_after_waiting()
    assert await gateway_main.stop_workspace_chat_turn("sermon", "c1", request) == {"stopped": True}
    assert store["chats"]["c1"]["messages"][-1]["meta"]["status"] == "aborted"
    assert await gateway_main.stop_workspace_chat_turn("sermon", "c1", request) == {"stopped": False}
