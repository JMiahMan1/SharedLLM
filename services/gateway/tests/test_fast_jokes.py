"""Deterministic joke/riddle library: no model, no network, kid-safe.

Covers the parse/selection/formatting layer directly. The library is fixed
content (no generation), and kid-safe filtering is enforced by code.
"""
from __future__ import annotations

import random

import pytest

from services.gateway import fast_jokes

# ---------------------------------------------------------------------------
# Library / kid-safe filtering
# ---------------------------------------------------------------------------

def test_library_is_non_empty_and_all_kid_safe():
    items = fast_jokes.kid_safe_items()
    assert len(items) >= 10
    assert all(item.get("kid_safe") is True for item in items)
    # The full bundled library is kid-safe, so the filter keeps everything.
    assert len(items) == len(fast_jokes._LIBRARY)


def test_kid_safe_filter_excludes_non_kid_safe_items():
    mixed = [
        {"kind": "joke", "setup": "S", "punchline": "P", "kid_safe": True},
        {"kind": "joke", "setup": "nope", "punchline": "nope", "kid_safe": False},
        {"kind": "riddle", "question": "Q", "answer": "A"},  # missing flag -> not kid-safe
    ]
    filtered = fast_jokes.kid_safe_items(mixed)
    assert filtered == [mixed[0]]


def test_library_contains_both_jokes_and_riddles():
    items = fast_jokes.kid_safe_items()
    kinds = {item["kind"] for item in items}
    assert kinds == {"joke", "riddle"}


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "query",
    [
        "tell me a joke",
        "Tell me a joke.",
        "hey jarvis tell me a joke",
        "tell us a funny joke",
        "make me laugh",
        "say a joke please",
        "got a joke?",
        "joke please",
        "do you know any jokes?",
        "what's a good joke?",
        "what is a good joke?",
    ],
)
def test_parse_joke_requests(query):
    ask = fast_jokes.parse(query)
    assert ask is not None
    assert ask.kind == "joke"


@pytest.mark.parametrize(
    "query",
    [
        "tell me a riddle",
        "give me a riddle",
        "riddle me",
        "do you know a riddle?",
        "what's a good riddle?",
        "got a riddle",
    ],
)
def test_parse_riddle_requests(query):
    ask = fast_jokes.parse(query)
    assert ask is not None
    assert ask.kind == "riddle"


def test_parse_either():
    ask = fast_jokes.parse("tell me a joke or a riddle")
    assert ask is not None
    assert ask.kind == "either"


@pytest.mark.parametrize(
    "query",
    [
        "what is a joke",
        "who invented jokes",
        "tell me a joke about cats",
        "do you know any jokes about dogs",
        "why do people tell jokes",
        "tell me about the weather",
        "play a joke video",
        "tell me a story",
        "",
        None,
    ],
)
def test_parse_rejects_non_requests(query):
    assert fast_jokes.parse(query) is None


# ---------------------------------------------------------------------------
# Handle / formatting
# ---------------------------------------------------------------------------

def test_handle_joke_returns_setup_and_punchline():
    answer = fast_jokes.handle(fast_jokes.JokeAsk(kind="joke"), rng=random.Random(0))
    assert isinstance(answer, str) and answer
    # It must come from the kid-safe library.
    jokes = [fast_jokes.format_item(i) for i in fast_jokes.kid_safe_items() if i["kind"] == "joke"]
    assert answer in jokes


def test_handle_riddle_returns_question_and_answer():
    answer = fast_jokes.handle(fast_jokes.JokeAsk(kind="riddle"), rng=random.Random(1))
    riddles = [fast_jokes.format_item(i) for i in fast_jokes.kid_safe_items() if i["kind"] == "riddle"]
    assert answer in riddles
    assert "..." in answer  # question ... answer


def test_handle_either_returns_a_library_item():
    answer = fast_jokes.handle(fast_jokes.JokeAsk(kind="either"), rng=random.Random(2))
    all_items = [fast_jokes.format_item(i) for i in fast_jokes.kid_safe_items()]
    assert answer in all_items


def test_handle_serves_same_family_pool_for_any_user():
    ctx = {"user": "kiddo", "family_role": "child"}
    answer = fast_jokes.handle(fast_jokes.JokeAsk(kind="joke"), user_context=ctx, rng=random.Random(3))
    jokes = [fast_jokes.format_item(i) for i in fast_jokes.kid_safe_items() if i["kind"] == "joke"]
    assert answer in jokes


def test_no_network_no_model_imports():
    # The module must not depend on http clients or model SDKs.
    import inspect
    src = inspect.getsource(fast_jokes).lower()
    for forbidden in ("import aiohttp", "import httpx", "import requests", "import openai", "import anthropic", "import litellm"):
        assert forbidden not in src
    # Also ensure no HTTP client usage slipped in.
    for token in ("aiohttp", "httpx", "urllib.request", "openai", "anthropic"):
        assert token not in src
