"""THINKING_HARNESSES: chosen harnesses keep reasoning on, everything else does not.

The default is the old behaviour byte-for-byte: no harness is configured, so
every provider call still sends ``think=False`` / ``enable_thinking=False``.
Only an explicitly listed harness leaves reasoning on for the main mission
inference, and voice is never one of them. Raven's short plan/summary/reflection
calls always force it off. ``show_thinking`` stays a display decision, separate
from reasoning.
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any

import pytest

from services.gateway import agent_loop, config, llm_providers
from services.gateway import reasoning_effort as reff
from services.gateway.messaging import PRIORITY_HIGH


class _FakeResponse:
    """The small part of aiohttp's response the providers actually touch."""

    status = 200

    def __init__(self, body: dict[str, Any] | None = None, lines: list[str] | None = None):
        self.body = body or {"message": {"content": "OK"}}
        self.lines = lines or []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def raise_for_status(self):
        return None

    async def text(self) -> str:
        return json.dumps(self.body)

    async def json(self) -> dict[str, Any]:
        return self.body

    @property
    def content(self):
        return self

    async def iter_any(self):
        for line in self.lines:
            yield line.encode("utf-8")


class _FakePost:
    """Both awaitable (non-stream) and an async context manager (stream)."""

    def __init__(self, response: _FakeResponse):
        self.response = response

    def __await__(self):
        async def resolve():
            return self.response

        return resolve().__await__()

    async def __aenter__(self) -> _FakeResponse:
        return self.response

    async def __aexit__(self, *_exc):
        return False


class _FakeClient:
    def __init__(self, response: _FakeResponse):
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> _FakePost:
        self.calls.append({"url": url, **kwargs})
        return _FakePost(self.response)


def _client_patch(monkeypatch, module, client):
    @asynccontextmanager
    async def fake_shared_client():
        yield client

    monkeypatch.setattr(module, "shared_http_client", fake_shared_client)


async def _ollama_call(
    monkeypatch,
    options: dict[str, Any],
    *,
    body: dict[str, Any] | None = None,
    lines: list[str] | None = None,
    chunk_callback=None,
) -> tuple[str, dict[str, Any]]:
    """One local-provider call, with HTTP and slot admission faked out."""
    from services.gateway import main

    client = _FakeClient(_FakeResponse(body, lines))
    _client_patch(monkeypatch, main, client)
    provider = llm_providers.OllamaProvider("http://model.local:11434")
    result = await provider._generate(
        "test-model",
        [{"role": "user", "content": "hello"}],
        options={"priority": PRIORITY_HIGH, **options},
        chunk_callback=chunk_callback,
    )
    assert client.calls, "the provider made no HTTP call"
    return result, client.calls[0]["json"]


@pytest.fixture(autouse=True)
def _no_configured_harnesses(monkeypatch):
    """Every test starts from the shipped default, whatever the developer's .env."""
    monkeypatch.delenv("THINKING_HARNESSES", raising=False)
    monkeypatch.setitem(config.CONFIG, "thinking_harnesses", frozenset())


def test_helper_default_is_false_for_every_harness():
    for harness in ("raven", "mission", "selffix", "workspace", "satellite", "voice", "lookup"):
        assert reff.harness_thinks(harness) is False
    assert reff.harness_thinks("raven", speech_stream=True) is False
    assert reff.harness_thinks("raven", budget_path="voice") is False


def test_helper_normalises_names_like_for_harness(monkeypatch):
    monkeypatch.setenv("THINKING_HARNESSES", "  RAVEN , selffix , ")
    assert reff.harness_thinks(" Raven ") is True
    assert reff.harness_thinks("SELFFIX") is True
    assert reff.harness_thinks("satellite") is False
    assert reff.for_harness(" Raven ") == reff.EFFORT_HIGH  # same normalisation


def test_voice_never_thinks_even_when_explicitly_listed(monkeypatch):
    monkeypatch.setenv("THINKING_HARNESSES", "raven, voice, lookup")
    assert reff.harness_thinks("raven") is True
    assert reff.harness_thinks("voice") is False
    assert reff.harness_thinks("lookup") is False
    assert reff.harness_thinks("raven", speech_stream=True) is False
    assert reff.harness_thinks("raven", budget_path="voice") is False


async def test_default_paths_still_send_think_false(monkeypatch):
    """Unset (or empty) means today's payload on the mission and chat paths."""
    mission_options = agent_loop.mission_inference_options(
        {"num_ctx": 8192}, mission_thinks=reff.harness_thinks("raven")
    )
    assert "harness" not in mission_options
    assert "enable_thinking" not in mission_options

    for options in (
        mission_options,
        {"harness": "satellite", "budget_path": "chat", "show_thinking": False},
        {"harness": "raven", "budget_path": "chat", "show_thinking": False},
        {"harness": "voice", "speech_stream": True},
    ):
        _text, payload = await _ollama_call(monkeypatch, options)
        assert payload["think"] is False
        assert payload["enable_thinking"] is False
        assert payload["options"]["think"] is False
        assert payload["options"]["enable_thinking"] is False


async def test_configured_raven_mission_call_does_not_send_think_false(monkeypatch):
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    options = agent_loop.mission_inference_options(
        {"num_ctx": 8192},
        mission_thinks=reff.harness_thinks("raven"),
        show_thinking=False,
    )
    assert options["harness"] == "raven"
    assert options["capture_thinking"] is True

    _text, payload = await _ollama_call(monkeypatch, options)
    assert payload["think"] is True
    assert payload["enable_thinking"] is True
    assert "harness" not in payload["options"], "routing keys must not reach the model server"
    assert "capture_thinking" not in payload["options"]


def test_raven_utility_calls_never_think_even_when_configured(monkeypatch):
    """Plan/summary/reflection need content, not a 512-token/30s reasoning budget."""
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    assert reff.harness_thinks("raven") is True

    cases = (
        (
            agent_loop._mission_phase_options(temperature=0.1, num_predict=512, include_reasoning=True),
            {"temperature": 0.1, "num_predict": 512, "enable_thinking": False, "include_reasoning": False},
        ),
        (
            agent_loop._mission_phase_options(temperature=0.0),
            {"temperature": 0.0, "enable_thinking": False},
        ),
        (
            agent_loop._mission_phase_options(temperature=0.1),
            {"temperature": 0.1, "enable_thinking": False},
        ),
    )
    for options, expected in cases:
        # Assert the thinking-off contract without pinning unrelated queue/source keys.
        for key, value in expected.items():
            assert options[key] == value
        assert "harness" not in options
        assert "capture_thinking" not in options

    # The main mission inference is the only path that keeps reasoning on.
    mission_options = agent_loop.mission_inference_options(
        {"num_ctx": 8192}, mission_thinks=reff.harness_thinks("raven")
    )
    assert mission_options["harness"] == "raven"
    assert mission_options["enable_thinking"] is True


async def test_configured_raven_does_not_make_voice_or_chat_think(monkeypatch):
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    for options in (
        {"harness": "satellite", "budget_path": "chat"},
        {"harness": "voice"},
        {"harness": "raven", "speech_stream": True},
        {"harness": "raven", "budget_path": "voice"},
    ):
        _text, payload = await _ollama_call(monkeypatch, options)
        assert payload["think"] is False
        assert payload["enable_thinking"] is False


async def test_reply_with_reasoning_and_content_uses_content(monkeypatch):
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    body = {"message": {"content": "the answer", "thinking": "secret reasoning"}}
    text, _payload = await _ollama_call(
        monkeypatch,
        {"harness": "raven"},
        body=body,
    )
    assert text == "the answer"
    assert "secret reasoning" not in text


async def test_inline_thinking_is_stripped_from_the_answer(monkeypatch):
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    body = {"message": {"content": "<think>secret reasoning</think>the answer"}}
    text, _payload = await _ollama_call(monkeypatch, {"harness": "raven"}, body=body)
    assert text == "the answer"


async def test_hidden_reasoning_is_logged_but_never_returned(monkeypatch):
    """Raven capture sends reasoning chunks to the event log, not the answer."""
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    lines = [
        '{"message":{"thinking":"secret reasoning"}}\n',
        '{"message":{"content":"the answer"},"done":true}\n',
    ]
    chunks: list[Any] = []

    async def collect(chunk):
        chunks.append(chunk)

    text, _payload = await _ollama_call(
        monkeypatch,
        {"harness": "raven", "capture_thinking": True},
        lines=lines,
        chunk_callback=collect,
    )
    assert text == "the answer"
    assert any(c.get("type") == "thinking" and c.get("text") == "secret reasoning" for c in chunks)
    assert any(c.get("type") == "content" and c.get("text") == "the answer" for c in chunks)

    chunks.clear()
    text, _payload = await _ollama_call(
        monkeypatch,
        {"harness": "raven"},
        lines=lines,
        chunk_callback=collect,
    )
    assert text == "the answer"
    assert all(c.get("type") != "thinking" for c in chunks)


async def test_cloud_provider_uses_content_and_honours_harness(monkeypatch):
    from services.gateway import main

    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    body = {
        "choices": [{
            "message": {"content": "the answer", "reasoning_content": "secret reasoning"},
            "finish_reason": "stop",
        }]
    }
    client = _FakeClient(_FakeResponse(body))
    _client_patch(monkeypatch, main, client)
    provider = llm_providers.OpenAICompatibleProvider("test-key", "http://cloud.local/v1/chat/completions")
    text = await provider.generate(
        "test-model",
        [{"role": "user", "content": "hello"}],
        options={"harness": "raven", "enable_thinking": False},
    )
    assert text == "the answer"
    assert client.calls[0]["json"]["enable_thinking"] is True


async def test_hardened_provider_respects_the_harness(monkeypatch):
    """The second provider definition in agent_loop must agree with llm_providers."""
    monkeypatch.setenv("THINKING_HARNESSES", "raven")
    client = _FakeClient(_FakeResponse({"message": {"content": "the answer"}}))
    _client_patch(monkeypatch, agent_loop, client)

    async def _ready(*_args, **_kwargs):
        return True

    monkeypatch.setattr(agent_loop.OllamaProvider, "_wait_for_model", _ready)
    provider = agent_loop.OllamaProvider("http://model.local:11434")
    text = await provider.generate(
        "test-model",
        [{"role": "user", "content": "hello"}],
        options={"harness": "raven", "priority": PRIORITY_HIGH},
    )
    assert text == "the answer"
    payload = client.calls[0]["json"]
    assert payload["think"] is True
    assert payload["enable_thinking"] is True
