"""Dynamic reasoning effort: harness tiers, passthrough classification, and wire format."""
from __future__ import annotations

import pytest

from services.gateway import reasoning_effort as reff

# ---------------------------------------------------------------------------
# Harness tiers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("harness", "kwargs", "expected"),
    [
        ("voice", {}, reff.EFFORT_LOW),
        ("lookup", {}, reff.EFFORT_LOW),
        ("satellite", {"speech_stream": True}, reff.EFFORT_LOW),
        ("satellite", {"budget_path": "voice"}, reff.EFFORT_LOW),
        ("chat", {}, reff.EFFORT_MEDIUM_LOW),
        ("satellite", {}, reff.EFFORT_MEDIUM_LOW),
        (None, {}, reff.EFFORT_MEDIUM_LOW),
        ("raven", {"read_only": True}, reff.EFFORT_MEDIUM_LOW),
        ("workspace", {}, reff.EFFORT_MEDIUM),
        ("satellite", {"budget_path": "workspace"}, reff.EFFORT_MEDIUM),
        ("raven", {}, reff.EFFORT_HIGH),
        ("mission", {}, reff.EFFORT_HIGH),
        ("selffix", {}, reff.EFFORT_HIGH),
    ],
)
def test_for_harness_picks_the_level_for_each_harness(harness, kwargs, expected):
    assert reff.for_harness(harness, **kwargs) == expected


def test_for_harness_normalizes_case_and_whitespace():
    assert reff.for_harness(" Raven ") == reff.EFFORT_HIGH
    assert reff.for_harness("WORKSPACE") == reff.EFFORT_MEDIUM
    assert reff.for_harness("satellite", budget_path=" VOICE ") == reff.EFFORT_LOW


def test_for_harness_honours_an_explicit_override():
    assert reff.for_harness("voice", explicit=0.8) == 0.8
    assert reff.for_harness("raven", explicit="high") == "high"


# ---------------------------------------------------------------------------
# Caller-supplied effort detection
# ---------------------------------------------------------------------------

def test_explicit_effort_is_found_wherever_the_caller_put_it():
    assert reff.explicit_reasoning_effort({"reasoning_effort": 0.3}) == 0.3
    assert reff.explicit_reasoning_effort({"reasoning-effort": 0.4}) == 0.4
    assert reff.explicit_reasoning_effort({"options": {"reasoning_effort": 0.6}}) == 0.6
    assert reff.explicit_reasoning_effort(
        {"chat_template_kwargs": {"reasoning_effort": 0.8}}
    ) == 0.8


def test_explicit_effort_is_none_when_the_caller_said_nothing():
    assert reff.explicit_reasoning_effort(None) is None
    assert reff.explicit_reasoning_effort({}) is None
    assert reff.explicit_reasoning_effort({"options": {}, "chat_template_kwargs": {}}) is None
    assert reff.explicit_reasoning_effort({"messages": []}) is None


# ---------------------------------------------------------------------------
# OpenAI passthrough classification
# ---------------------------------------------------------------------------

def _tools():
    return [{"type": "function", "function": {"name": "read", "parameters": {}}}]


def _body(text: str, *, tools: bool = True) -> dict:
    body: dict = {"messages": [{"role": "user", "content": text}]}
    if tools:
        body["tools"] = _tools()
    return body


def test_passthrough_quick_ping_is_low():
    assert reff.for_openai_passthrough(_body("Reply OK")) == reff.EFFORT_LOW
    assert reff.for_openai_passthrough(_body("hi")) == reff.EFFORT_LOW


def test_passthrough_standard_coding_is_medium():
    text = "Fix the failing test in auth.py and run the lint"
    assert reff.for_openai_passthrough(_body(text)) == reff.EFFORT_MEDIUM


def test_passthrough_deep_engineering_is_high():
    text = "Refactor the authentication architecture and audit the migration for race conditions"
    assert reff.for_openai_passthrough(_body(text)) == reff.EFFORT_HIGH


def test_passthrough_long_request_is_high_when_it_carries_tools():
    assert reff.for_openai_passthrough(_body("x" * 600)) == reff.EFFORT_HIGH


def test_passthrough_non_tool_chat_tiers():
    # A quick ping without tools is still low.
    assert reff.for_openai_passthrough(_body("Reply OK", tools=False)) == reff.EFFORT_LOW
    # Ordinary conversational chat is medium-low.
    story = "Tell me a story about a dragon and a knight who travel across the mountains to find a hidden treasure"
    assert reff.for_openai_passthrough(_body(story, tools=False)) == reff.EFFORT_MEDIUM_LOW
    # Long or deep non-tool requests get medium: more to hold in mind, no actions.
    assert reff.for_openai_passthrough(_body("x" * 600, tools=False)) == reff.EFFORT_MEDIUM
    assert reff.for_openai_passthrough(_body("Please audit this module", tools=False)) == reff.EFFORT_MEDIUM


def test_passthrough_reads_content_part_lists():
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Refactor the "},
                    {"type": "text", "text": "architecture for concurrency"},
                ],
            }
        ],
        "tools": _tools(),
    }
    assert reff.for_openai_passthrough(body) == reff.EFFORT_HIGH


def test_passthrough_effort_is_stable_across_turns():
    first = "Investigate the deadlock in the queue worker and find the root cause"
    turn_one = {"messages": [{"role": "user", "content": first}], "tools": _tools()}
    turn_five = {
        "messages": [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "Reading the worker."},
            {"role": "user", "content": "continue"},
            {"role": "assistant", "content": "Found it."},
            {"role": "user", "content": "ok"},
        ],
        "tools": _tools(),
    }
    assert reff.for_openai_passthrough(turn_one) == reff.EFFORT_HIGH
    assert reff.for_openai_passthrough(turn_five) == reff.EFFORT_HIGH


def test_passthrough_stability_keys_on_the_first_user_message_not_the_latest():
    first = "Reply OK"
    later = "Now refactor the entire architecture and audit the security of the migration"
    body = {
        "messages": [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "OK"},
            {"role": "user", "content": later},
        ],
        "tools": _tools(),
    }
    # The session opened as a quick ping; a long later turn must not raise the
    # level, or the template prefix (and its KV cache) would change mid-session.
    assert reff.for_openai_passthrough(body) == reff.EFFORT_LOW


def test_passthrough_lets_an_explicit_caller_effort_win():
    body = _body("Refactor the entire architecture")
    assert reff.for_openai_passthrough({**body, "reasoning_effort": 0.3}) is None
    assert reff.for_openai_passthrough({**body, "options": {"reasoning_effort": 0.4}}) is None
    assert reff.for_openai_passthrough(
        {**body, "chat_template_kwargs": {"reasoning_effort": 0.5}}
    ) is None


def test_passthrough_ignores_non_dict_bodies():
    assert reff.for_openai_passthrough(None) is None


# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------

def test_attach_puts_effort_in_chat_template_kwargs():
    payload = {"model": "m", "messages": []}
    assert reff.attach_chat_template_effort(payload, 0.7) is payload
    assert payload["chat_template_kwargs"]["reasoning_effort"] == 0.7
    assert "reasoning_effort" not in payload


def test_attach_preserves_other_template_kwargs_without_mutating_the_caller():
    original = {"enable_thinking": True}
    payload = {"chat_template_kwargs": original}
    reff.attach_chat_template_effort(payload, 0.9)
    assert payload["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": 0.9}
    assert original == {"enable_thinking": True}


def test_attach_is_a_no_op_for_none():
    payload = {"model": "m"}
    assert reff.attach_chat_template_effort(payload, None) == {"model": "m"}


# ---------------------------------------------------------------------------
# Provider propagation
# ---------------------------------------------------------------------------

class _FakeResponse:
    status = 200

    def raise_for_status(self):
        return None

    async def text(self):
        return '{"message": {"content": "ok"}}'


class _FakeClient:
    def __init__(self):
        self.sent: dict = {}

    async def post(self, url, json=None, headers=None, timeout=None):
        self.sent.update(url=url, json=json, headers=headers)
        return _FakeResponse()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


@pytest.mark.asyncio
async def test_ollama_provider_moves_effort_into_chat_template_kwargs(monkeypatch):
    from services.gateway import llm_providers
    from services.gateway import main as gateway_main

    client = _FakeClient()
    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: client)

    provider = llm_providers.OllamaProvider("http://llm:11434")
    answer = await provider.generate(
        "qwen3-6-35b",
        [{"role": "user", "content": "hi"}],
        options={"priority": 100, "temperature": 0.0, "reasoning_effort": 0.9},
    )

    assert answer == "ok"
    sent = client.sent["json"]
    assert sent["chat_template_kwargs"] == {"reasoning_effort": 0.9}
    assert "reasoning_effort" not in sent["options"]
    assert sent["options"]["temperature"] == 0.0


@pytest.mark.asyncio
async def test_ollama_provider_omits_template_kwargs_without_effort(monkeypatch):
    from services.gateway import llm_providers
    from services.gateway import main as gateway_main

    client = _FakeClient()
    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: client)

    provider = llm_providers.OllamaProvider("http://llm:11434")
    await provider.generate(
        "qwen3-6-35b",
        [{"role": "user", "content": "hi"}],
        options={"priority": 100},
    )

    assert "chat_template_kwargs" not in client.sent["json"]
