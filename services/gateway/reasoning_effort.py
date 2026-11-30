"""Per-harness and per-task reasoning effort for the local model server.

``reasoning_effort`` is a numeric hint in ``[0.0, 0.99]`` that rides inside OpenAI's
``chat_template_kwargs`` (never as a top-level float: the OpenAI schema rejects
floats there, and llama.cpp issue #32753 is the server-side crash that a bare
top-level float can trigger). ``alpaca-proxy.py`` forwards
``chat_template_kwargs["reasoning_effort"]`` to ``llama-server``'s Jinja chat
template, so a template that understands it (Inkling 2 Mini, Harmony/GPT-OSS)
can spend more or less thinking per request, while templates that do not
(Qwen, Gemma) harmlessly ignore the extra kwarg.

Two callers use this module:

* Jarvis's own four harnesses (``orchestrator._single_turn_inference``,
  ``harness_bridge`` and ``AgentLoop``) choose a level for the work at hand.
* The OpenAI passthrough (``openai_passthrough.py``) classifies an arbitrary
  OpenAI/OpenCode request on its own, so the client needs no changes.

The level is deliberately stable for the life of a session: a KV-cache prefix
is only reused when every token before it, including the template kwargs that
shape the prompt, is byte-identical. Choosing the same level for every turn of
a harness (and for every turn of an OpenCode session, keyed on its first user
message) is what keeps follow-up turns at a full prefix-cache hit.
"""
from __future__ import annotations

from typing import Any

#: Voice Assistant, ``DelegateLookupRequest`` and other quick, trivial pings.
EFFORT_LOW = 0.2

#: Generic Chat and the Explorer's read-only subagent; normal non-tool chat.
EFFORT_MEDIUM_LOW = 0.5

#: Workspace Chat and standard (tool-using) OpenCode coding sessions.
EFFORT_MEDIUM = 0.7

#: Raven autonomous missions, Self-Fix, and deep multi-file engineering work.
EFFORT_HIGH = 0.9

#: Engineering work that needs the model to think before it acts.
_DEEP_KEYWORDS = (
    "architect",
    "refactor",
    "deadlock",
    "concurrency",
    "race condition",
    "security",
    "audit",
    "investigate",
    "root cause",
    "traceback",
    "migration",
    "benchmark",
    "multi-file",
    "design",
    "plan",
)

#: Ordinary coding, editing and review vocabulary.
_BASIC_CODING_KEYWORDS = (
    "fix",
    "bug",
    "implement",
    "test",
    "error",
    "debug",
    "write",
    "edit",
    "patch",
    "pr",
    "review",
    "code",
    "function",
    "class",
    "endpoint",
    "file",
    "build",
    "lint",
    "deploy",
)

#: Valid keys a caller may use to state an effort explicitly.
_EFFORT_KEYS = ("reasoning_effort", "reasoning-effort")


def explicit_reasoning_effort(body: dict | None) -> float | str | None:
    """The caller's own effort setting, wherever they put it, else ``None``.

    An explicit value always wins: Jarvis never overrides a client that already
    decided how hard the model should think.
    """
    if not isinstance(body, dict):
        return None
    for key in _EFFORT_KEYS:
        value = body.get(key)
        if value is not None:
            return value
    options = body.get("options")
    if isinstance(options, dict):
        for key in _EFFORT_KEYS:
            value = options.get(key)
            if value is not None:
                return value
    chat_template_kwargs = body.get("chat_template_kwargs")
    if isinstance(chat_template_kwargs, dict):
        value = chat_template_kwargs.get("reasoning_effort")
        if value is not None:
            return value
    return None


def for_harness(
    harness: str | None,
    *,
    budget_path: str = "",
    speech_stream: bool = False,
    read_only: bool = False,
    explicit: float | str | None = None,
) -> float | str:
    """The effort level for one harness turn.

    The same harness always resolves to the same level, which is what preserves
    KV-cache prefix hits across a multi-turn conversation.
    """
    if explicit is not None:
        return explicit

    h = str(harness or "").strip().lower()
    bp = str(budget_path or "").strip().lower()

    # Voice and spoken/quick household lookups: answer fast.
    if speech_stream or bp == "voice" or h in ("voice", "lookup"):
        return EFFORT_LOW
    # The Explorer subagent is Raven's read-only investigator; it reads more than
    # it reasons and must return a compact summary quickly.
    if read_only and h == "raven":
        return EFFORT_MEDIUM_LOW
    # Workspace chat: real editing, but bounded to one project.
    if bp == "workspace" or h == "workspace":
        return EFFORT_MEDIUM
    # Autonomous missions and self-repair get the most thinking budget.
    if h in ("raven", "mission", "selffix"):
        return EFFORT_HIGH
    # Generic Chat and satellites.
    return EFFORT_MEDIUM_LOW


def harness_thinks(
    harness: str | None,
    *,
    speech_stream: bool = False,
    budget_path: str = "",
) -> bool:
    """Whether this harness may keep the model's reasoning on.

    The harness name is normalised exactly as :func:`for_harness` normalises it,
    and is matched against ``THINKING_HARNESSES``. Voice is never allowed to
    think -- spoken replies have to stay fast, even if ``voice`` is configured.
    ``show_thinking`` is deliberately not an input here: whether reasoning is
    visible to the user is a separate decision from whether the model reasons.
    """
    h = str(harness or "").strip().lower()
    bp = str(budget_path or "").strip().lower()
    if speech_stream or bp == "voice" or h in ("voice", "lookup"):
        return False
    if not h:
        return False

    from services.gateway import config as gateway_config

    configured = set(gateway_config.thinking_harnesses())
    # CONFIG mirrors the startup value; include it so callers that replace the
    # dict (rather than the env) still get the same answer.
    mirrored = gateway_config.CONFIG.get("thinking_harnesses") or ()
    if isinstance(mirrored, str):
        mirrored = mirrored.split(",")
    configured.update(str(name).strip().lower() for name in mirrored)
    return h in configured


def _message_text(content: Any) -> str:
    """The text of one message's ``content`` (a string or OpenAI content parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for part in content:
            if isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    chunks.append(text)
            elif isinstance(part, str):
                chunks.append(part)
        return "".join(chunks)
    return ""


def _first_user_text(body: dict[str, Any]) -> str:
    """The text of the FIRST user message (the session's opening request)."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    for message in messages:
        if isinstance(message, dict) and str(message.get("role") or "").lower() == "user":
            return _message_text(message.get("content"))
    return ""


def _matches(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def for_openai_passthrough(body: dict[str, Any] | None) -> float | None:
    """The effort for an arbitrary OpenAI request, or ``None`` to leave it alone.

    Classification is keyed on the *first* user message, never the latest one:
    an OpenCode session sends the same opening prompt on every turn, so the
    ``Thinking effort level: <num>`` text the template renders stays constant
    from Turn 1 to Turn N and the KV prefix cache is hit 100% of the time.
    """
    if not isinstance(body, dict):
        return None
    if explicit_reasoning_effort(body) is not None:
        return None

    first_user = _first_user_text(body)
    lowered = first_user.lower()
    deep = _matches(lowered, _DEEP_KEYWORDS)
    coding = _matches(lowered, _BASIC_CODING_KEYWORDS)

    tools = body.get("tools")
    has_tools = isinstance(tools, list) and len(tools) > 0

    if has_tools:
        if len(first_user) >= 600 or deep:
            return EFFORT_HIGH
        if len(first_user) < 80 and not (deep or coding):
            return EFFORT_LOW
        return EFFORT_MEDIUM

    if len(first_user) >= 600 or deep:
        return EFFORT_MEDIUM
    if len(first_user) < 80 and not (deep or coding):
        return EFFORT_LOW
    return EFFORT_MEDIUM_LOW


def attach_chat_template_effort(
    payload: dict[str, Any], effort: float | str | None
) -> dict[str, Any]:
    """Put ``effort`` in ``payload["chat_template_kwargs"]["reasoning_effort"]``.

    The existing ``chat_template_kwargs`` mapping is copied rather than edited,
    so a dict owned by the caller is never mutated.
    """
    if effort is None:
        return payload
    existing = payload.get("chat_template_kwargs")
    merged = dict(existing) if isinstance(existing, dict) else {}
    merged["reasoning_effort"] = effort
    payload["chat_template_kwargs"] = merged
    return payload
