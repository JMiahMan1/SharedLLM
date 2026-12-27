# services/gateway/orchestrator.py
import asyncio
import functools
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any, cast

import aiohttp

from services import config as runtime_config
from services.common.backend_health import BackendUnavailable
from services.common.circuit_breaker import CircuitOpenError, get_breaker
from services.common.rag_collections import HOME_DEVICES, canonical_collection
from services.common.text_style import StreamingProseSanitizer, clean_jarvis_prose
from services.gateway import context_router, library_names, prompt_budget, tool_cache, turn_wait, voice_outcomes
from services.gateway import reasoning_effort as reff
from services.gateway.config import (
    CHAPTER_PREFETCH_MAX_CHARS,
    CONTROL_PLANE_URL,
    EXECUTION_SVC,
    IDENTITY_SVC,
    INTERNAL_SECRET,
    LOGGING_SVC,
    RAG_HIT_MAX_CHARS,
    RAG_PREFETCH_K,
    RAG_PREFETCH_MAX_CHARS,
    RAG_PREFETCH_MIN_SIMILARITY,
    RAG_PREFETCH_VOICE_MAX_CHARS,
    RAG_SEARCH_MIN_SIMILARITY,
    RAG_SVC,
    RAG_USER_FACTS_MIN_SIMILARITY,
    STORAGE_SVC,
    WORKSPACE_RUNTIME_SVC,
)
from services.gateway.device_claims import (
    DEVICE_TOOLS,
    NO_TOOL_NUDGE,
    claims_action,
    drop_repeated_request,
    honest_reply,
    retry_note,
)
from services.gateway.history import (
    MAX_LONG_TERM_MEMORY_CHARS,
    get_history,
    get_long_term_memory,
    is_personal_user,
)
from services.gateway.intent_engine import is_raven_intent
from services.gateway.knowledge_map import knowledge_map_for
from services.gateway.llm_providers import get_provider
from services.gateway.location_query import parse_location_query
from services.gateway.prompts import PROMPT_ASSISTANT_PERSONA, PROMPT_SINGLE_TURN_TOOL_GUIDE, load_prompt_sync
from services.gateway.schemas import ResolvedCredentials
from services.gateway.studio import actions as studio_actions
from services.gateway.studio import tools as studio_tools
from services.gateway.tool_registry import (
    KNOWLEDGE_SEARCH_DEFAULT_K,
    KNOWLEDGE_SEARCH_MAX_K,
    SINGLE_TURN_GARDEN_TOOLS,
    hub_tool_guide,
    names_withheld_hub_tool,
    promote_tool_discriminator,
    restore_tool_sub_action,
    single_turn_tools,
)

log = logging.getLogger("gateway.orchestrator")

#: Largest retrieved-context block sent to a model. The always-on curriculum
#: can push a family-chat prompt past an 8k-token window; this keeps every
#: single-turn request inside the context Ollama actually loaded.
MAX_RAG_CONTEXT_CHARS = 12000

#: A spoken question gets a short spoken answer, and every token read before it is
#: time the person stands waiting: 25k characters of context once took 38 s to read.
#: A voice turn pre-fetches this much (devices first) and skips Raven's always-on curriculum.
VOICE_RAG_CHARS = RAG_PREFETCH_VOICE_MAX_CHARS
VOICE_RAG_HITS = 6
#: A spoken follow-up ("turn it off", "and the kitchen?") needs the last exchange or two.
#: The household's last ten messages (long answers included) were about 2,000 tokens,
#: read again before every spoken answer: about 10 s on the household's card.
VOICE_HISTORY_MESSAGES = 4
VOICE_HISTORY_CHARS = 400

#: Tool rounds a single-turn inference may spend before concluding. A caller may
#: ask for more (capped below); the small default is the cheap satellite chat/voice
#: answer, one job with a few quick tool calls.
DEFAULT_SINGLE_TURN_TURNS = 6
#: Hard ceiling on a single-turn inference's tool rounds, whatever the caller
#: asked for: read-only delegation (the Explorer subagent) may not go past it.
SINGLE_TURN_MAX_TURNS = 12
#: The workspace chat / ask quick pass may spend its whole budget on reads and a
#: single write before concluding. A task needing ~10 scripture passages plus one
#: formatted file is one quick job, not a long one, and used to stop after the first
#: passage because the shared default was only three rounds.
WORKSPACE_QUICK_PASS_TURNS = 16
WORKSPACE_QUICK_PASS_MAX_TURNS = 24


#: The place a request ends on: "... on the den speaker", "... in the sunroom" (any wording a household uses).
_TRAILING_PLACE_RE = re.compile(r"\b(?:on|to|in|via|using)\s+the\s+([A-Za-z][A-Za-z' ]*?)\s*[.!?]*\s*$", re.IGNORECASE)


def _trailing_place(query: str) -> str | None:
    """The place a request ends on ("play jazz in the den" -> "den"), or None.

    Nothing here knows any room: execution matches what was said against the
    hub's areas (names and aliases) and then its device names, so every
    household's own rooms work without a list of room words in code.
    """
    m = _TRAILING_PLACE_RE.search(query or "")
    return m.group(1).strip() if m else None


#: Words that name a vacuum, so "clean the kitchen" without one never matches.
_VACUUM_RE = re.compile(r"\bvacuum\b|\broborock\b|\broomba\b", re.IGNORECASE)
#: "where is the vacuum" / "what room is the vacuum in" style status questions.
_VACUUM_STATUS_RE = re.compile(
    r"\bwhere\b.*\bvacuum\b|\bvacuum\b.*\bwhere\b|\bwhat\s+room\b.*\bvacuum\b"
    r"|\bvacuum\b.*\bwhat\s+room\b|\bwhere\s+is\s+the\s+vacuum\b"
    r"|\bwhat\s+room\s+is\s+the\s+vacuum\s+in\b",
    re.IGNORECASE,
)

#: Multi-word floor phrases and the canonical floor they mean.
#: Patterns are checked in order; the first match wins per phrase.
_FLOOR_PHRASE_PATTERNS = [
    (re.compile(r"\bthe\s+whole\s+(downstairs|upstairs|basement)\b", re.IGNORECASE), r"\1"),
    (re.compile(r"\bentire\s+(downstairs|upstairs|basement)\b", re.IGNORECASE), r"\1"),
    (re.compile(r"\ball\s+of\s+(downstairs|upstairs|basement)\b", re.IGNORECASE), r"\1"),
    (re.compile(r"\b(downstairs|upstairs|basement)\s+floor\b", re.IGNORECASE), r"\1"),
    (re.compile(r"\b(first|1st|ground|main)\s+floor\b", re.IGNORECASE), "downstairs"),
    (re.compile(r"\b(second|2nd)\s+floor\b", re.IGNORECASE), "upstairs"),
    (re.compile(r"\bbasement\b", re.IGNORECASE), "basement"),
    (re.compile(r"\b(downstairs|upstairs)\b", re.IGNORECASE), r"\1"),
]


def _floor_phrases(text: str) -> list[str]:
    """Extract canonical floor names from free text, in order of appearance.

    Multi-word phrases ('the whole downstairs', 'first floor', 'main floor',
    'second floor', 'basement') are normalized to 'downstairs'/'upstairs'/'basement'.
    Returns [] when no floor phrase is found.
    """
    found: list[str] = []
    low = text.lower()
    # Mark which character positions are already consumed by a longer phrase,
    # so a single word inside a multi-word phrase isn't double-counted.
    consumed = [False] * len(low)
    # Try longer/more specific patterns first by scanning all patterns at each position.
    for i in range(len(low)):
        if consumed[i]:
            continue
        best: tuple[int, str] | None = None  # (match_end, canonical_floor)
        for pattern, repl in _FLOOR_PHRASE_PATTERNS:
            m = pattern.match(low, i)
            if m:
                end = m.end()
                # Prefer the longest match at this position.
                if best is None or end > best[0]:
                    floor = re.sub(r"\\([0-9]+)", lambda mm, _m=m: _m.group(int(mm.group(1))), repl)
                    best = (end, floor)
        if best is not None:
            end, floor = best
            for j in range(i, end):
                consumed[j] = True
            if floor not in found:
                found.append(floor)
    return found


def _vacuum_voice_fast_path(query: str) -> dict[str, Any] | None:
    """Match a room-targeted vacuum voice command.

    Returns a VacuumRequest-style dict (action, rooms, here, exclude_occupied)
    or None when the query is not a vacuum command. Only phrases that name a
    vacuum ("vacuum", "roborock", "roomba") match, so "clean the kitchen"
    without a vacuum keyword is intentionally left to the normal path.

    Whole-floor phrases ('the whole downstairs', 'entire upstairs',
    'first floor', 'ground floor', 'second floor', 'basement', ...) are
    recognized and passed through as floor targets. Multi-floor requests
    ('vacuum upstairs and downstairs') yield multiple floor rooms so the
    execution handler dispatches each floor's vacuum independently.
    """
    q = (query or "").strip()
    low = q.lower()
    if not _VACUUM_RE.search(low):
        return None

    base = {"rooms": [], "here": False, "exclude_occupied": False}

    if _VACUUM_STATUS_RE.search(low):
        return {"action": "status", **base}

    if re.search(r"\bpause\b", low):
        return {"action": "pause", **base}
    if re.search(r"\bdock\b|\bsend\s+(?:the\s+)?vacuum\s+home\b", low):
        return {"action": "dock", **base}
    if re.search(r"\bstop\b|\bhalt\b|\bkill\b", low):
        return {"action": "stop", **base}

    floors = _floor_phrases(low)
    if floors:
        here = bool(re.search(r"\bvacuum\s+in\s+here\b|\bvacuum\s+this\s+room\b", low))
        exclude_occupied = bool(
            re.search(r"\bempty\s+rooms\b|\beverywhere\s+except\s+occupied\b|\bexcept\s+occupied\b", low)
        )
        return {"action": "clean_room", "rooms": floors, "here": here, "exclude_occupied": exclude_occupied}

    here = bool(re.search(r"\bvacuum\s+in\s+here\b|\bvacuum\s+this\s+room\b", low))
    exclude_occupied = bool(
        re.search(r"\bempty\s+rooms\b|\beverywhere\s+except\s+occupied\b|\bexcept\s+occupied\b", low)
    )

    text = low
    text = re.sub(r"\bvacuum\b|\broborock\b|\broomba\b", " ", text)
    text = re.sub(r"\b(send|clean|the|to|with|in|here|this|everywhere|except|occupied|empty|rooms)\b", " ", text)
    parts = re.split(r"\s+and\s+|[,;]", text)
    rooms = [part.strip() for part in parts if part.strip() and part.strip() != "room"]
    if here:
        rooms = []

    return {"action": "clean_room", "rooms": rooms, "here": here, "exclude_occupied": exclude_occupied}


def _voice_history(history: list, query: str = "") -> list:
    """The last exchanges of a spoken conversation, each cut to a sentence or two.

    An earlier exchange for the same words as ``query`` is left out: a repeated request is
    wanted again, and shown its old answer the model repeated that answer instead of acting
    (``device_claims``).
    """
    out = []
    for message in drop_repeated_request(history, query)[-VOICE_HISTORY_MESSAGES:]:
        if not isinstance(message, dict):
            continue
        content = str(message.get("content") or "")
        if len(content) > VOICE_HISTORY_CHARS:
            content = content[:VOICE_HISTORY_CHARS].rstrip() + "..."
        out.append({**message, "content": content})
    return out


def _conversation_of(job_payload: dict) -> str:
    """A stable id for the conversation a job belongs to (the tool cache's scope).

    A voice satellite's own conversation id, else the satellite; a workspace; a Talk
    room; a caller-supplied id; else the person's one rolling chat on that client.
    """
    voice = job_payload.get("voice_context") or {}
    for key, value in (
        ("voice", voice.get("conversation_id") if isinstance(voice, dict) else None),
        ("satellite", voice.get("satellite") if isinstance(voice, dict) else None),
        ("mission", job_payload.get("_mission_id")),
        ("workspace", job_payload.get("workspace_id")),
        ("talk", job_payload.get("_talk_token")),
        ("chat", job_payload.get("conversation_id")),
    ):
        if value:
            return f"{key}:{value}"
    return f"client:{job_payload.get('client') or 'chat'}:{job_payload.get('device_id') or ''}"


def _history_chars(history: list) -> int:
    """Characters of conversation history a prompt carries."""
    return sum(len(str(m.get("content") or "")) for m in history if isinstance(m, dict))


#: Conversation history is capped by characters, not message count: one pasted
#: file or tool dump must not silently consume the whole context window.
HISTORY_BUDGET_CHARS = 24_000
#: Older assistant/tool messages longer than this become one-line observations.
HISTORY_MASK_CHARS = 800
#: The newest turns are replayed verbatim so a follow-up still has its referents.
HISTORY_KEEP_RECENT = 6


def _mask_history_message(message: dict) -> dict:
    """A long old assistant/tool message as a compact one-line observation."""
    content = str(message.get("content") or "")
    first = re.sub(r"\s+", " ", content.strip())[:200]
    return {
        **message,
        "content": f"[masked {message.get('role', 'message')} message: {len(content)} chars; began: {first}]",
    }


def _cap_tool_output(text: str, limit: int = 8_000) -> str:
    """Cap one unbounded tool read (file, logs, config) with a head/tail notice.

    A single huge read must not overflow the model's context and evict the
    conversation; the model still sees both the beginning and the end.
    """
    if len(text) <= limit:
        return text
    head = (limit * 3) // 4
    tail = limit - head
    omitted = len(text) - limit
    return f"{text[:head]}\n\n... [{omitted:,} characters truncated] ...\n\n{text[-tail:]}"


def _fit_history(history: list, budget_chars: int = HISTORY_BUDGET_CHARS) -> list:
    """Keep recent turns, observation-mask old bulky answers, drop only if needed.

    The newest :data:`HISTORY_KEEP_RECENT` messages stay byte-for-byte. Older
    assistant/tool messages over :data:`HISTORY_MASK_CHARS` become one-line
    stubs. Oldest turns are dropped only when the masked history is still over
    the real character budget.
    """
    fitted = [dict(m) if isinstance(m, dict) else {"role": "user", "content": str(m)} for m in history]
    keep_from = max(0, len(fitted) - HISTORY_KEEP_RECENT)
    for idx in range(keep_from):
        message = fitted[idx]
        if message.get("role") in ("assistant", "tool") and len(str(message.get("content") or "")) > HISTORY_MASK_CHARS:
            fitted[idx] = _mask_history_message(message)
    while len(fitted) > 1 and _history_chars(fitted) > budget_chars:
        fitted.pop(0)
    return fitted


def _truncate_rag_context(rag_context: str) -> str:
    """Trim retrieved context to a size that fits the model window."""
    if len(rag_context) <= MAX_RAG_CONTEXT_CHARS:
        return rag_context
    return (
        rag_context[:MAX_RAG_CONTEXT_CHARS].rstrip()
        + "\n\n[Retrieved context truncated to fit the model window.]"
    )


def _newest_memory_tail(text: str, limit: int = 8000) -> str:
    """The newest ``limit`` characters of a journal, starting at an entry.

    raven_memory.md is append-only (newest at the end), and its entries start
    with ``## <timestamp>``. Slicing the first 8000 characters kept the oldest
    entries and silently dropped every recent lesson, so take the tail and move
    its start forward to the next entry boundary instead of cutting prose.
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    tail = text[-limit:]
    if tail.startswith("## "):
        return tail
    boundary = tail.find("\n## ")
    if boundary >= 0:
        return tail[boundary + 1 :]
    boundary = tail.find("\n\n")
    if boundary >= 0:
        return tail[boundary + 2 :]
    newline = tail.find("\n")
    if newline >= 0:
        return tail[newline + 1 :]
    return tail

# Vocabulary that means "the answer is probably in something I have read", which
# is what a Calibre library of 3,000 books holds.
#
# This list is deliberately narrower than LIBRARIAN_SIGNALS. That one decides
# which MODEL answers, so it can afford to be broad -- "notes" or "music" are
# good enough reasons to use the Librarian. This one decides whether to spend
# the context budget on book text, so it must not fire on a merely Librarian-ish
# question: adding it there would silently pull books into every music or notes
# answer. Bare verbs are excluded for the same reason -- "read the logs" is a
# systems task, and "read" cannot be a book signal without catching it.
LIBRARY_INTENT_SIGNALS = (
    "book", "books", "bookshelf", "library", "libraries", "calibre", "calibre library",
    "ebook", "ebooks", "e-book", "author", "authors", "wrote by", "written by",
    "commentary", "commentaries", "sermon", "sermons", "preach", "preaching",
    "preached", "homily", "devotional", "devotionals", "lectionary", "hymn",
    "hymns", "theology", "meditation", "meditate", "quote", "quotation", "cite",
    "passage", "exposition", "gospel", "epistle", "psalm", "psalms", "proverb",
    "proverbs", "testament", "chapter", "verse", "scripture", "biblical",
    # The family keeps books on fasting and the early church. Not "fast"
    # (breakfast) or "lent" (excellent): signals match as substrings.
    "fasting", "fasted", "early church", "church fathers", "patristic",
)

# How a collection is named to the model. The internal name is an identifier,
# not prose, and "CALIBRE_FILES" tells the Librarian nothing about what it can
# answer. Anything absent falls back to the uppercased collection name.
COLLECTION_HEADERS = {
    # The instruction to answer from these passages is load-bearing, not
    # decoration. Observed: given a Macduff question with the right passages
    # already in its context, the model threw them away, called
    # ContextSearchRequest without a collection (landing on the default
    # system_capabilities), and answered "no results were found" while the
    # evidence sat unread in its own system prompt.
    "calibre_files": (
        "LIBRARY: TEXT FROM YOUR BOOK LIBRARY, ALREADY RETRIEVED FOR THIS "
        "QUESTION. Answer from these passages and cite the bracketed source and "
        "chapter. Do not call ContextSearchRequest to look them up again; only "
        "search the library if these passages plainly do not answer the question."
    ),
    "user_facts": (
        "USER FACTS & PREFERENCES: remembered facts about the person asking; "
        "apply them directly when relevant."
    ),
    "mission_history": (
        "PAST MISSION HISTORY: outcomes and errors from prior Raven missions; "
        "reuse fixes and avoid repeating past failures."
    ),
    "conversation_memory": (
        "CONVERSATION MEMORY: recent household intercom transcripts and spoken exchanges."
    ),
    "network_topology": (
        "NETWORK TOPOLOGY: discovered Docker containers, services, ports, and IP addresses."
    ),
    "telemetry_alerts": (
        "TELEMETRY ALERTS: recent device, sensor, and service alerts."
    ),
}


def _collection_header(collection: str) -> str:
    """Return the prompt header for a collection name."""
    return COLLECTION_HEADERS.get(collection, collection.upper())


_GROUNDED_OMITTED_TOOLS = ("### ContextSearchRequest", "### WebSearchRequest")

_GROUNDED_OMITTED_ACTIONS = ("contextsearchrequest", "websearchrequest")

#: On a grounded turn the reader stays, but only the actions that open a book
#: and read what it says. Browsing and tag writes are not reading.
_GROUNDED_CALIBRE_ACTIONS = frozenset({"chapters", "find", "fetch_text"})

_GROUNDED_CALIBRE_SECTION = """### CalibreRequest
Open a book in the family's Calibre library and read what it actually says.
- Read actions on this turn: `chapters` (its contents), `find` (words or a phrase inside it), `fetch_text` (one chapter, part by part).
- Fields: `tool`, `action`, `query` (title and/or author) or `book_id`, `chapter`, `part`, `text` (for `find`), `limit`.
- Do not call `list`, `search`, `get_book`, `tags`, `by_tag`, `audit` or `tag` on this turn; they are unavailable.
- The retrieved passages are a starting point, not the whole answer. When they are not enough, open the book: `find` then `fetch_text` with the chapter and part, and quote what you read. Never answer from the table of contents alone.

"""

_GROUNDING_NOTICE = (
    "Note: retrieval and web-search tools are deliberately omitted for this turn. "
    "The retrieved context below is a starting point, not the whole answer: cite "
    "the bracketed source and chapter, and when you need more of the book, open "
    "it with CalibreRequest (action=find, then fetch_text with the chapter and "
    "part) and quote what you read. Do not answer from the table of contents "
    "alone.\n\n"
)


def _grounded_tool_guide(guide: str) -> str:
    """Strip the search tools from the guide and keep only the book reader.

    A grounded turn has already paid for retrieval, so advertising a search tool
    is an invitation to discard it. Prompting is not enough: on 2026-10-06 the
    Librarian was given 15,913 characters of its own book passages with an
    explicit instruction not to re-search them, called WebSearchRequest anyway,
    and returned a summary of Shakespeare's Macbeth for a question about John
    R. Macduff. Absence is the only lever that has held, so the sections go.
    CalibreRequest stays, because the passages are excerpts and the book itself
    is the source; its section is replaced with the read-only actions so the
    model can open the surrounding chapter instead of answering from the card.
    """
    parts = re.split(r"(?m)^(?=#{2,3} )", guide)
    kept = []
    for part in parts:
        if part.startswith("### CalibreRequest"):
            kept.append(_GROUNDED_CALIBRE_SECTION)
        elif any(part.startswith(omit) for omit in _GROUNDED_OMITTED_TOOLS):
            continue
        else:
            kept.append(part)
    joined = "".join(kept)
    marker = "## Available Tools"
    if marker in joined:
        return joined.replace(marker, f"{marker}\n\n{_GROUNDING_NOTICE}", 1)
    return f"{_GROUNDING_NOTICE}{joined}"


#: What a turn whose caller sent the complete text can still use: scripture and the book itself.
_READING_SECTIONS = ("# ", "## Available Tools", "### CalibreRequest", "### BibleRequest", "## Output Format")


def _reading_tool_guide(guide: str) -> str:
    """The tool guide for a caller that sent the complete text with its question.

    A Bible question carried the whole catalogue (lights, vacuum, TV, containers), 9,090
    tokens that take 23 s to read whenever another request has used the model's memory
    since. None of those tools can help with a passage.
    """
    parts = re.split(r"(?m)^(?=#{2,3} )", _grounded_tool_guide(guide))
    return "".join(part for part in parts if part.startswith(_READING_SECTIONS))


def _grounded_tool_refusal(action: str, tool_data: dict) -> str | None:
    """Why a grounded turn may not run this call, or ``None`` when it may.

    Search stays absent. The book reader stays, but only its read actions: a
    grounded turn may open the book around a retrieved passage, not browse the
    shelf or change tags.
    """
    norm = re.sub(r"[\s_]+", "", str(action or "")).lower()
    if norm in _GROUNDED_OMITTED_ACTIONS:
        return (
            "That tool is not available for this turn. The retrieved context "
            "for this question is already in your prompt, so answer from it "
            "and cite the bracketed source and chapter instead of searching "
            "again."
        )
    if norm != "calibrerequest":
        return None
    payload = tool_data.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    sub = re.sub(
        r"[\s_]+", "", str(payload.get("action") or tool_data.get("sub_action") or "")
    ).lower()
    if sub in {re.sub(r"[\s_]+", "", allowed).lower() for allowed in _GROUNDED_CALIBRE_ACTIONS}:
        return None
    return (
        "On this turn you can only read from the book itself: use "
        "CalibreRequest with action=find (words or a phrase), chapters (its "
        "contents), or fetch_text (one chapter, part by part). Browsing the "
        "shelf and changing tags are unavailable; the retrieved passages and "
        "the book's own text are the sources."
    )


def _library_intent_asked(query: str) -> bool:
    """True when a query names the kind of thing a book library answers."""
    q = query.lower()
    return any(signal in q for signal in LIBRARY_INTENT_SIGNALS)


def _collections_for_query(
    query: str,
    *,
    include_library: bool = False,
    devices_first: bool = False,
    intent: str | None = None,
    confidence: float = 0.0,
) -> list[str]:
    """Choose which RAG collections a query may pre-fetch from (``context_router``).

    Only what the question's intent or wording names: a question that names no source
    pre-fetches nothing and the model fetches what it needs through the tools the
    knowledge map lists. A standing set searched for every question is what gave
    "What's the verse of the day?" 45 unrelated rows.

    A book library is not searched unless the query asks for one (``LIBRARY_INTENT_SIGNALS``)
    or the caller already knows books are wanted (``include_library``: the research mode,
    where naming an author is the natural way to ask and no keyword list can match every
    surname). When it is searched it goes first: a passage is the strongest evidence.

    No home hub set up: the device index is left out, as the hub tools are.
    """
    from services import config

    return context_router.route_collections(
        query,
        intent=intent,
        confidence=confidence,
        library=include_library or (_library_intent_asked(query) and not context_router.tool_answers(query)),
        hub=config.any_home_hub(),
        devices_first=devices_first,
    )


# --- Default service URLs (Docker DNS), overridable via Identity settings ---
_DEFAULTS = cast(dict[str, str], {
    "identity_svc_url": IDENTITY_SVC,
    "execution_svc_url": EXECUTION_SVC,
    "rag_svc_url": RAG_SVC,
    "storage_svc_url": STORAGE_SVC,
    "logging_svc_url": LOGGING_SVC,
    "workspace_runtime_svc_url": WORKSPACE_RUNTIME_SVC,
    "control_plane_url": CONTROL_PLANE_URL,
    "llm_local_url": "",  # .env is seed-only; runtime resolved from Identity settings
    "redis_url": "redis://redis:6379/0",
    "ollama_timeout": "600",
    "fast_path_threshold": "0.85",
    # Only consulted when Identity has no value for the key, so it must match
    # the seeded row (services/identity/models.py) and services/config.py.
    "raven_max_total_seconds": "1800",
    "raven_iteration_timeout": "600",
    "raven_heartbeat_interval": "30",
    "raven_hung_threshold": "600",
    "raven_check_interval": "300",
    "raven_error_threshold": "5",
    "timezone": "",  # Resolved at runtime from Identity settings
    # Env is seed-only. These values come from services.config (itself seeded
    # from .env) and are replaced by Identity settings as soon as they load.
    "embedding_model": runtime_config.EMBEDDING_MODEL or "",
    "rerank_model": runtime_config.RERANK_MODEL or "",
    "stt_model": runtime_config.STT_MODEL or "",
})

async def get_all_settings() -> dict[str, str]:
    """Fetches ALL configuration from Identity service (single source of truth).

    Results are served from the shared in-memory TTL cache (see
    ``services.gateway.cache``) and invalidated on any settings write.
    """
    from services.gateway.cache import get_cached_settings

    async def _fetch() -> dict[str, str]:
        from services.gateway.main import shared_http_client
        async with shared_http_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC}/api/settings",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=3.0),
            )
            if resp.status != 200:
                raise RuntimeError(f"Identity settings returned HTTP {resp.status}")
            fetched = {item["key"]: item["value"] for item in await resp.json()}
            # Merge with defaults for non-model keys only
            model_keys = {
                "active_llm_provider", "assistant_model", "coding_model", "librarian_model",
            "telemetry_model",
            }
            for key, default in _DEFAULTS.items():
                if key in model_keys:
                    continue
                if key not in fetched or not fetched[key]:
                    fetched[key] = default
            # Sync module-level constants in main.py for backward compat
            _sync_main_constants(fetched)
            return fetched

    return await get_cached_settings(_fetch, dict(_DEFAULTS))


async def resolve_stt_model(explicit: str = "") -> str:
    """The Whisper model for one STT request, from the request or Identity.

    There is no code-side model name: a caller may name one, otherwise the
    ``stt_model`` setting is required. ``services.config.STT_MODEL`` is the
    env-seeded value already resolved from that setting at startup; using it as
    the last resort keeps tests and fresh installs deterministic without a
    hidden fallback in service code.
    """
    chosen = str(explicit or "").strip()
    if chosen:
        return chosen[:32]
    try:
        settings = await get_all_settings()
        chosen = str(settings.get("stt_model") or "").strip()
    except Exception as exc:
        log.warning("stt_model could not be read from Identity: %s", exc)
        chosen = ""
    if not chosen:
        chosen = str(runtime_config.STT_MODEL or "").strip()
    if not chosen:
        raise RuntimeError("stt_model is not set. Set it in Identity > AI & Compute or .env STT_MODEL.")
    return chosen[:32]


def _as_meta_dict(value):
    """Normalise a RAG hit's metadata into a dict.

    ``/rag/sync/files`` stringifies every metadata value that is not a scalar,
    so a chapter number ingested as a JSON number comes back as ``"7"``, and a
    nested object comes back as a stringified dict. Unquoting scalars is
    safe and worth doing; a string that parses as a dict is worth parsing.
    Anything else is left exactly as it is.
    """
    if isinstance(value, dict):
        out = dict(value)
    elif isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return {}
        out = parsed if isinstance(parsed, dict) else {}
    else:
        return {}

    for key, val in list(out.items()):
        if not isinstance(val, str):
            continue
        if val.startswith('"') and val.endswith('"') and len(val) > 1:
            try:
                decoded = json.loads(val)
            except (ValueError, TypeError):
                continue
            if isinstance(decoded, (int, float, bool)) or decoded is None:
                out[key] = decoded
            continue
        # A locator that is really a number is stored as its str() form, which
        # would otherwise render as "chapter 12" only by luck of formatting and
        # would compare unequal to any numeric locator from another source.
        if val.strip().lstrip("-").isdigit():
            out[key] = int(val.strip())
        elif _is_plain_float(val):
            out[key] = float(val.strip())
    return out


def _is_plain_float(value: str) -> bool:
    try:
        float(value)
    except (ValueError, TypeError):
        return False
    return "." in value


def _citation_suffix(meta: dict) -> str:
    """Render a hit's locator so the model can attribute what it quotes.

    Without this, every non-lesson hit reaches the prompt as bare prose: the
    locator was stored at ingest and retrievable over the API, then dropped
    here, so two chunks from different chapters of the same book were
    indistinguishable. Kept compact because it is charged against the same
    character budget as the chunk itself.
    """
    if not isinstance(meta, dict):
        return ""
    if meta.get("is_metadata"):
        return ""
    doc = meta.get("title") or meta.get("name")
    if isinstance(doc, str) and doc.startswith("File/Folder:"):
        doc = None
    # An author turns a bare title into an attribution. A question naming an
    # author ("what did Macduff say about poverty") cannot be answered from
    # passages labelled only "Memories of Bethany, XIV": the model has no way to
    # know the book it is quoting is by the author being asked about, and it
    # answers that it found nothing rather than guessing.
    who = meta.get("author")
    if isinstance(who, str) and who.strip():
        who = who.strip()
        doc = f"{doc} by {who}" if doc else f"by {who}"
    loc = ""
    for key in ("chapter", "page", "section", "location"):
        val = meta.get(key)
        if val not in (None, "", 0, "0"):
            loc = f"{key} {val}"
            break
    if not loc:
        idx = meta.get("chunk_index")
        if idx not in (None, ""):
            loc = f"chunk {idx}"
    bits = [str(b) for b in (doc, loc) if b]
    if not bits:
        return ""
    return f" (Source: {', '.join(bits)})"




def _sync_main_constants(settings: dict[str, str]) -> None:
    """Update module-level constants in main.py for backward compatibility."""
    import services.gateway.main as main_mod
    mappings = {
        "identity_svc_url": "IDENTITY_SVC",
        "execution_svc_url": "EXECUTION_SVC",
        "rag_svc_url": "RAG_SVC",
        "storage_svc_url": "STORAGE_SVC",
        "logging_svc_url": "LOGGING_SVC",
        "workspace_runtime_svc_url": "WORKSPACE_RUNTIME_SVC",
        "control_plane_url": "CONTROL_PLANE_URL",
        "llm_local_url": "LLM_URL",
    }
    for key, attr in mappings.items():
        val = settings.get(key)
        if val and hasattr(main_mod, attr):
            setattr(main_mod, attr, val)


_MODEL_KEYS = {
    "active_llm_provider", "assistant_model", "coding_model", "librarian_model",
}

def _get(settings: dict[str, str], key: str, default: str = "") -> str:
    """Get setting with fallback to defaults (excludes model keys).

    Service URLs prefer the variant for this process's network
    (``host_rag_svc_url`` vs ``bridge_rag_svc_url``). The orchestrator also runs
    inside the host-networked execution service (Jarvis answering in Talk),
    where the plain ``rag_svc_url`` (``http://rag:8004``, a Docker-network name)
    does not resolve, so every Talk answer was given without RAG context.
    """
    if key.endswith("_svc_url"):
        from services.config import NETWORK_MODE

        scoped = settings.get(f"{NETWORK_MODE}_{key}", "")
        if scoped:
            return scoped
    val = settings.get(key, "")
    if not val:
        if key in _MODEL_KEYS:
            return default
        return _DEFAULTS.get(key, default)
    return val


_TOOL_CALL_KEYS = frozenset({"action", "tool", "payload", "@type", "tool_code", "arguments"})
_TOOL_MESSAGE_KEYS = ("message", "response", "answer", "text", "content", "reply", "summary")


def _toolish_json(obj: Any) -> bool:
    """Whether a parsed JSON value looks like a tool call rather than prose."""
    if isinstance(obj, dict):
        return bool(_TOOL_CALL_KEYS.intersection(obj.keys()))
    if isinstance(obj, list):
        return bool(obj) and all(isinstance(item, dict) and _toolish_json(item) for item in obj)
    return False


def _json_message(obj: Any) -> str | None:
    """The human-readable text inside a JSON object, if it has one."""
    if isinstance(obj, dict):
        for key in _TOOL_MESSAGE_KEYS:
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return None


def _strip_trailing_tool_json(text: str) -> str:
    """Remove only a trailing tool-call JSON block, keeping the prose before it.

    Deliberately narrow: a fenced code block in the middle of an answer (and any
    braces or math inside it) is content, not an artifact. Only a fence/object at
    the very end that parses as a tool call is removed.
    """
    fenced = re.search(r"```(?:json|tool_call|tool_code)?\s*(\{.*?\}|\[.*?\])\s*```\s*$", text, re.DOTALL)
    if fenced:
        try:
            obj = json.loads(fenced.group(1))
        except (json.JSONDecodeError, ValueError):
            obj = None
        if _toolish_json(obj):
            return text[: fenced.start()].strip()

    # A bare trailing object, walking back through nested braces until one
    # parses. Only accept it when it really is a tool call.
    end = len(text.rstrip())
    idx = text.rfind("{", 0, end)
    while idx != -1:
        try:
            obj = json.loads(text[idx:end])
        except (json.JSONDecodeError, ValueError):
            obj = None
        if _toolish_json(obj):
            return text[:idx].strip()
        idx = text.rfind("{", 0, idx)
    return text


class _ProseStreamGate:
    """Stream Turn 0 prose live, but never leak a JSON tool call.

    The first ~24 non-whitespace characters decide: ordinary prose is flushed
    and every later token streams immediately; a reply that opens with ``{``,
    ``[`` or a fence is held until Turn 0 finishes. Without this, Turn 0 either
    buffered the whole answer or leaked raw JSON into the chat bubble.
    """

    HOLD_CHARS = 24

    def __init__(self, callback: Any) -> None:
        self._callback = callback
        self._buffer = ""
        self._open = False
        self._blocked = False
        self.streamed = False

    async def _emit(self, chunk: Any) -> None:
        self.streamed = True
        await self._callback(chunk)

    async def feed(self, chunk: Any) -> None:
        if isinstance(chunk, dict):
            if chunk.get("type") == "thinking":
                await self._callback(chunk)
                return
            text = chunk.get("text") or ""
            payload = chunk
        else:
            text = str(chunk or "")
            if text.startswith('{"type": "thinking"') or text.startswith('{"type":"thinking"'):
                await self._callback(chunk)
                return
            payload = {"type": "content", "text": text}
        if not text:
            return
        if self._blocked:
            self._buffer += text
            return
        if self._open:
            await self._emit(payload)
            return
        self._buffer += text
        lead = self._buffer.lstrip()
        if not lead:
            return
        if lead.startswith(("{", "[", "```", "<tool_code")):
            self._blocked = True
            return
        if len(lead) >= self.HOLD_CHARS:
            self._open = True
            buffered, self._buffer = self._buffer, ""
            self.streamed = True
            await self._callback({"type": "content", "text": buffered})


def strip_json_from_response(text: str) -> str:
    """
    Extract natural language from LLM output.

    Handles pure JSON, markdown-wrapped JSON, thinking tags, and a prose answer
    followed by a trailing/fenced tool-call block. Normal prose, code blocks and
    braces in code or math are left untouched.
    """
    if not text or not text.strip():
        return text

    # Strip thinking tags content
    text = re.sub(r"Thinking.*?</think>", "", text, flags=re.DOTALL).strip()
    if not text:
        return text

    stripped = text.strip()

    # Pure fenced JSON/tool block: return its message field (or nothing).
    fenced_all = re.fullmatch(r"`{3}(?:json|tool_call|tool_code)?\s*(.*?)\s*`{3}", stripped, re.DOTALL)
    if fenced_all:
        try:
            obj = json.loads(fenced_all.group(1))
        except (json.JSONDecodeError, ValueError):
            obj = None
        if _toolish_json(obj) or isinstance(obj, (dict, list)):
            return _json_message(obj) or ""
        # A normal fenced code block (python, bash, text) is content.
        return stripped

    # Pure bare JSON object/array: return its message field (or nothing).
    if stripped.startswith(("{", "[")):
        try:
            obj = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            obj = None
        if obj is not None:
            if _toolish_json(obj):
                return _json_message(obj) or ""
            if isinstance(obj, dict) and _json_message(obj):
                return _json_message(obj) or ""
            return stripped

    # Prose with a fenced/trailing tool-call block at the end.
    cleaned = _strip_trailing_tool_json(stripped)
    if cleaned != stripped:
        return cleaned.strip()
    return stripped


# Tool routing comes from services.gateway.tool_registry, the table Raven and
# the OpenAI tool surface also read. This path used to keep a hand-copied table
# that drifted from it (missing tools, a 404 path, a wrong service); only the
# two tools Raven has no row for are added here.
_SINGLE_TURN_ONLY_TOOLS: dict[str, tuple[str, str]] = {
    # Raven does not dispatch a mission from inside a mission.
    "ravenmissionrequest": ("identity", "/api/raven/missions"),
    # Location is answered for chat and voice; Raven has no use for it.
    "locationrequest": ("execution", "/execute/location"),
}
#: Service key of the tools the gateway runs itself (the Workspace Studio).
GATEWAY_IN_PROCESS = "gateway_in_process"

_SERVICE_SETTINGS_KEY = {
    "execution": "execution_svc_url",
    "workspace_runtime": "workspace_runtime_svc_url",
    "rag": "rag_svc_url",
    "storage": "storage_svc_url",
    "identity": "identity_svc_url",
    # The Workspace Studio lives in this process: _execute_single_tool runs its
    # rows in-process (studio/tools.py), never over HTTP. The key names no URL
    # setting, so a row that ever reached the HTTP path fails loudly.
    "gateway": GATEWAY_IN_PROCESS,
}
_SINGLE_TURN_TOOLS = {**single_turn_tools(), **_SINGLE_TURN_ONLY_TOOLS}

# Tool endpoint map (service base URL resolved at runtime from Identity)
SINGLE_TURN_TOOL_ENDPOINTS: dict[str, str] = {name: path for name, (_svc, path) in _SINGLE_TURN_TOOLS.items()}

# Tool -> service settings key, for every tool not on the execution service.
# Gateway rows (the Workspace Studio) map to GATEWAY_IN_PROCESS and are run
# in-process by _execute_single_tool.
_TOOL_SERVICE_MAP = {
    name: _SERVICE_SETTINGS_KEY[svc]
    for name, (svc, _path) in _SINGLE_TURN_TOOLS.items()
    if svc != "execution"
}

# Tools that legitimately run for minutes. Everything else gets 60 seconds.
_SLOW_TOOL_TIMEOUTS = {
    "sttrequest": 600.0,
    "podcastrenderrequest": 600.0,
    "audiobookregeneraterequest": 600.0,
    # A whole-house announcement plays and confirms one speaker at a time: the
    # default minute cuts the dispatch off while the speakers are still talking,
    # and a client-side timeout on a delivered announcement makes the model send
    # it a second time.
    "announcementrequest": 600.0,
    "imageeditrequest": 300.0,
    "ttsrequest": 300.0,
    "ocrrequest": 180.0,
    "webscraperrequest": 180.0,
    "browserautomationrequest": 180.0,
}

#: The harness a single-turn tool call belongs to. Set only around the tool
#: dispatch (not the whole inference) so it is always reset, including when a
#: tool raises. ``harness_bridge`` maps "satellite" to voice/chat from creds.
CURRENT_HARNESS: ContextVar[str] = ContextVar("single_turn_harness", default="satellite")
#: True for the Explorer subagent's isolated turn: tools that could mutate are
#: refused centrally (``harness_bridge.is_read_only_action``), not per tool.
READ_ONLY_TURN: ContextVar[bool] = ContextVar("single_turn_read_only", default=False)
#: Actual speaker inside a shared Family Talk room (e.g. "zachary" when TalkMonitor
#: runs with system creds), so read-only Guardian lookups enforce per-member privacy.
CURRENT_SPEAKER: ContextVar[str] = ContextVar("single_turn_speaker", default="")
#: Device/surface of the active turn ("family_group_chat", "voice_satellite", "mobile", "desktop", "workspace", ...).
CURRENT_SURFACE: ContextVar[str] = ContextVar("single_turn_surface", default="chat")

#: Inter-harness tools. They run in-process through harness_bridge, never over
#: HTTP, and are deliberately absent from SINGLE_TURN_TOOL_ENDPOINTS.
DELEGATION_ACTIONS: dict[str, str] = {
    "delegateravenrequest": "delegate_to_raven",
    "delegateworkspacerequest": "delegate_to_workspace",
    "delegatelookuprequest": "delegate_lookup",
    "delegatesubagentrequest": "delegate_explorer_subagent",
    "delegatenotifyrequest": "delegate_notify",
    "delegatecuratorrequest": "delegate_to_curator",
}


def _delegation_payload(action: str, tool_data: dict, workspace_id: str | None = None) -> dict:
    """The call's fields, whether the model used ``payload`` or flat arguments."""
    body = tool_data.get("payload", tool_data)
    payload = dict(body) if isinstance(body, dict) else {}
    if not payload and isinstance(tool_data, dict):
        payload = {k: v for k, v in tool_data.items() if k not in ("action", "tool")}
    if workspace_id and not payload.get("workspace_id"):
        payload["workspace_id"] = workspace_id
    return payload


async def _run_delegation_tool(
    action: str,
    tool_data: dict,
    creds: ResolvedCredentials,
    *,
    query: str = "",
    workspace_id: str | None = None,
    harness: str | None = None,
) -> str:
    """Dispatch one of the five cross-harness tools through the guarded bridge."""
    from services.gateway import harness_bridge

    norm = re.sub(r"[\s_]+", "", str(action or "")).lower()
    operation = DELEGATION_ACTIONS.get(norm)
    if operation is None:
        return f"I don't have a handler for the '{action}' action yet."
    payload = _delegation_payload(norm, tool_data, workspace_id)
    source = harness or CURRENT_HARNESS.get()
    text = str(
        payload.get("goal")
        or payload.get("prompt")
        or payload.get("query")
        or payload.get("question")
        or payload.get("task")
        or query
        or ""
    ).strip()

    def _truthy(value: Any, default: bool = False) -> bool:
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in ("", "0", "false", "no", "off")

    if norm == "delegateravenrequest":
        workspace = payload.get("workspace_id")
        return await harness_bridge.delegate_to_raven(
            text,
            creds,
            source_harness=source,
            workspace_id=str(workspace) if workspace else None,
            context_summary=str(payload.get("context_summary") or ""),
            notify_on_complete=_truthy(payload.get("notify_on_complete"), True),
            model=payload.get("model"),
        )
    if norm == "delegateworkspacerequest":
        return await harness_bridge.delegate_to_workspace(
            str(payload.get("workspace_id") or ""),
            str(payload.get("prompt") or payload.get("query") or payload.get("task") or text),
            creds,
            source_harness=source,
            mode=str(payload.get("mode") or "single_task"),
            async_mode=_truthy(payload.get("async_mode"), False),
        )
    if norm == "delegatelookuprequest":
        return await harness_bridge.delegate_lookup(
            text, creds, source_harness=source, domain=str(payload.get("domain") or "")
        )
    if norm == "delegatesubagentrequest":
        paths = payload.get("paths")
        if isinstance(paths, str):
            paths = [p.strip() for p in paths.split(",") if p.strip()]
        try:
            turns = int(payload.get("max_turns") or 6)
        except (TypeError, ValueError):
            turns = 6
        return await harness_bridge.delegate_explorer_subagent(
            text,
            creds,
            source_harness=source,
            workspace_id=str(payload.get("workspace_id")) if payload.get("workspace_id") else None,
            paths=paths if isinstance(paths, list) else None,
            max_turns=max(1, min(turns, 6)),
        )
    if norm == "delegatecuratorrequest":
        try:
            prio = int(payload.get("priority") or 2)
        except (TypeError, ValueError):
            prio = 2
        try:
            limit = int(payload.get("limit") or 0) or None
        except (TypeError, ValueError):
            limit = None
        try:
            after = int(payload.get("after") or 0)
        except (TypeError, ValueError):
            after = 0
        return await harness_bridge.delegate_to_curator(
            str(payload.get("operation") or payload.get("sub_action") or ""),
            creds,
            source_harness=source,
            worktree=str(payload.get("worktree") or ""),
            brief=str(payload.get("brief") or payload.get("goal") or text),
            title=str(payload.get("title") or ""),
            kind=str(payload.get("kind") or "backend_agentic"),
            priority=prio,
            job_id=str(payload.get("job_id") or ""),
            text=str(payload.get("text") or payload.get("message") or ""),
            reason=str(payload.get("reason") or ""),
            delivery=str(payload.get("delivery") or "queue"),
            session_id=str(payload.get("session_id") or ""),
            harness=str(payload.get("harness") or ""),
            state=str(payload.get("state") or ""),
            limit=limit,
            after=after,
            is_non_private_confirmed=_truthy(payload.get("is_non_private_confirmed"), False),
            workspace_id=str(payload.get("workspace_id")) if payload.get("workspace_id") else workspace_id,
        )
    return await harness_bridge.delegate_notify(
        str(payload.get("message") or text),
        creds,
        source_harness=source,
        title=str(payload.get("title") or "Jarvis"),
        target_user=payload.get("target_user"),
        link=payload.get("link"),
        mission_id=payload.get("mission_id"),
        workspace_id=str(payload.get("workspace_id")) if payload.get("workspace_id") else None,
    )


async def get_llm_settings() -> dict[str, str]:
    """Fetches full LLM settings from Identity service (cached)."""
    return await get_all_settings()


async def call_ollama(payload: dict[str, Any], use_chat: bool = True) -> dict[str, Any]:
    """
    Legacy-compatible inference seam for tests and direct provider calls.
    The underlying provider is still resolved dynamically from Identity settings.
    """
    settings = await get_llm_settings()
    provider = await get_provider(settings)
    content = await provider.generate(
        payload["model"],
        payload["messages"],
        options=payload.get("options", {}),
        chunk_callback=payload.get("chunk_callback"),
    )
    return {"message": {"content": content}}

async def process_full_orchestration(job_payload: dict[str, Any], chunk_callback: Callable[[str], Awaitable[None]] | None = None) -> str:
    """
    Handles the full Jarvis orchestration pipeline:
    Decompose -> Memory -> RAG -> Inference -> Tools -> Update.
    """
    query = job_payload["query"]
    user_id = job_payload["creds"]["user"]
    creds = ResolvedCredentials(**job_payload["creds"])
    model = job_payload["model"]
    show_thinking = job_payload.get("show_thinking", False)
    grounded = bool(job_payload.get("grounded"))

    log.info(f"[Orchestrator] Job model from payload: '{model}'")

    # 0. Query-based Model Override (e.g. "Raven use model qwen2.5:32b fix...")
    model_match = re.search(r"(?:use model|with model|run on model)\s+([a-zA-Z0-9.\-_:]+)", query, re.IGNORECASE)
    if model_match:
        model = model_match.group(1)
        log.info(f"[Orchestrator] Dynamic model override detected: {model}")

    log.info(f"[Orchestrator] Starting orchestration for query: {query[:50]}...")

    # Hardened intent: only flag a Raven mission when the prompt explicitly
    # invokes Raven AND issues a command. Bare action verbs (e.g. "fix the
    # app") without the Raven keyword no longer auto-route to the autonomous
    # queue / AgentLoop.
    #
    # BUT: a job carrying a `_mission_id` was explicitly submitted through the
    # Raven mission pipeline (POST /api/raven/missions). Such jobs MUST run the
    # autonomous AgentLoop regardless of the query prose; otherwise an
    # open-ended mission whose text lacks the literal "raven" keyword is
    # misrouted to the single-turn Librarian path, which cannot create
    # workspaces (observed: WorkspaceCreateRequest "not supported in the
    # standard path" -> 502/404 workspace-not-found).
    is_autonomous = not grounded and (bool(job_payload.get("_mission_id")) or is_raven_intent(query))

    # 1. Retrieve Memory
    # A queued chat turn has no request transcript to carry: the worker
    # attaches the recent turns to the payload - per-user history for chat
    # jobs, the room's own transcript for Nextcloud Talk turns. Jobs dispatched
    # directly, and jobs queued before the worker started attaching history,
    # fall back to the per-user history store. Missions are autonomous and keep
    # an empty short-term history; a Talk turn without an attached transcript
    # stays empty too rather than borrowing the speaker's personal history.
    if grounded or is_autonomous:
        short_term = []
    elif "history" in job_payload:
        short_term = job_payload.get("history") or []
    elif job_payload.get("_talk_token"):
        short_term = []
    else:
        short_term = await get_history(user_id)
    if job_payload.get("voice_context") and not is_autonomous:
        short_term = _voice_history(short_term, query)

    # The conversation this turn belongs to: what the tool cache keys follow-ups by.
    tool_cache.CONVERSATION.set(_conversation_of(job_payload))

    # 2. Context Injection (RAG + live HA state + workspace memory)
    workspace_id = job_payload.get("workspace_id")
    include_curriculum = job_payload.get("include_curriculum", True)
    rag_budget: dict[str, int | bool] = {}
    is_voice = bool(job_payload.get("voice_context")) and not is_autonomous
    # Voice fast-path: room-targeted vacuum commands, handled without the model.
    if is_voice:
        match = _vacuum_voice_fast_path(query)
        if match is not None:
            exec_svc = EXECUTION_SVC
            if exec_svc:
                try:
                    from services.gateway.main import shared_http_client
                    async with shared_http_client() as client:
                        resp = await client.post(
                            f"{exec_svc}/execute/vacuum",
                            json={"user_context": creds.model_dump(), **match},
                            headers={"X-Internal-Secret": INTERNAL_SECRET},
                            timeout=aiohttp.ClientTimeout(total=20.0),
                        )
                    if resp.status == 200:
                        data = await resp.json()
                        if isinstance(data, dict) and data.get("message"):
                            return str(data["message"])
                except Exception as exc:  # execution down: fall through to the model
                    log.warning("[vacuum] voice fast-path unavailable: %s", type(exc).__name__)
        # A voice satellite cannot use workspaces, the CLI toolchain or Raven's protocol lessons.
        include_curriculum = False
        rag_budget = {"search_chars": VOICE_RAG_CHARS, "max_hits": VOICE_RAG_HITS, "devices_first": True}
    # The FastPath classifier's verdict, when the chat handler had one: it routes the pre-fetch.
    intent = job_payload.get("intent")
    try:
        intent_confidence = float(job_payload.get("intent_confidence") or 0.0)
    except (TypeError, ValueError):
        intent_confidence = 0.0
    if include_curriculum and not is_autonomous and not workspace_id \
            and not context_router.wants_curriculum(query, intent=intent, confidence=intent_confidence):
        # Raven's furniture (protocol lessons, the CLI toolchain, resource inventories) is
        # about 11k characters; a chat question that is not about code or a workspace has no
        # use for it. A Raven mission and a workspace turn always get it.
        include_curriculum = False
    sections: dict[str, int] = {}
    # A question that names a chapter of a book ("chapter 4 of <Title> by <Author>") gets
    # that chapter read from the library before the model runs, alongside the search: a
    # book the search index does not hold yet can still be read, and a model told only
    # "not in the index" answered from memory instead of calling the tool.
    chapter_ref = None if (grounded or is_autonomous) else library_names.chapter_named(query)
    chapter_task: asyncio.Task[ChapterPrefetch] | None = (
        asyncio.create_task(_prefetch_named_chapter(chapter_ref, creds)) if chapter_ref else None
    )
    if grounded:
        # The caller already supplied the complete, authoritative passages;
        # unrelated household/workspace hits are what made Bible study answers
        # cite the wrong material.
        rag_context = ""
    else:
        extra: dict[str, Any] = {"chapter_read": chapter_task} if chapter_task else {}
        rag_context = await _fetch_rag_context(
            query, user_id, creds, workspace_id=workspace_id, include_curriculum=include_curriculum,
            intent=intent, confidence=intent_confidence, sections=sections, **rag_budget, **extra
        )
    book_chapter = (await chapter_task).block if chapter_task else ""
    if book_chapter:
        sections["book_chapter"] = len(book_chapter)

    # A Raven mission may arrive with context already retrieved at dispatch
    # time, so that the mission brief can carry the sources it was launched
    # from. It is prepended rather than substituted: _fetch_rag_context also
    # contributes live Home Assistant state and workspace memory, and
    # replacing its output with the prefetched string would silently drop
    # both. The prefetched block was already trimmed to the retrieval budget
    # when it was built.
    prefetched = (job_payload.get("rag_context") or "").strip()
    if prefetched and not grounded:
        rag_context = f"{prefetched}\n\n{rag_context}".strip() if rag_context else prefetched
        sections["mission_brief_context"] = len(prefetched)

    # 4. Final Inference
    full_system = job_payload.get("system", "")
    # What this one request adds to the instructions (the voice satellite's note, a
    # storage directive): with the question for a single turn, appended for Raven.
    turn_note = str(job_payload.get("turn_note") or "")
    if is_autonomous:
        from services.gateway.agent_loop import AgentLoop
        # Raven handles autonomous loops
        mission_id = job_payload.get("_mission_id")
        workspace_id = job_payload.get("workspace_id")
        history_log = job_payload.get("history_log")
        raven_system = f"{full_system}\n\n{turn_note.strip()}" if turn_note.strip() else full_system
        prompt_budget.record(
            "raven", {"system": len(raven_system), "history": _history_chars(short_term),
                      "question": len(query), **sections},
            intent=intent, mission_id=job_payload.get("_mission_id"),
        )
        ans = await AgentLoop(query, model, raven_system, short_term, user_id, creds, mission_id, rag_context=rag_context, show_thinking=show_thinking, workspace_id=workspace_id, history_log=history_log)
    else:
        # Librarian handles standard single-turn inference
        # A model that cannot answer is raised, never returned as the answer: the
        # worker fails the job with a plain sentence and an error status (the old
        # "I encountered an error ... Cannot connect to host <ip>" went out as a
        # SUCCESS and showed family members the socket error). LocalAIOffline
        # (the local AI's breaker is open) is told apart so the reply can say the
        # thinking brain is offline rather than that something broke.
        from services.gateway.messaging import BIBLE_SOURCE, infer_priority_from_payload

        job_priority = infer_priority_from_payload(job_payload)
        chapter_kw: dict[str, Any] = {"book_chapter": book_chapter} if book_chapter else {}
        if grounded:
            chapter_kw["complete_text"] = True
        if grounded and job_payload.get("source") == BIBLE_SOURCE and not job_payload.get("background"):
            chapter_kw["source"] = BIBLE_SOURCE
        from services.gateway.capability_policy import infer_surface as _infer_surface
        _turn_surface = _infer_surface(job_payload, creds, is_voice=is_voice)
        ans = await _single_turn_inference(query, model, full_system, rag_context, short_term, creds, chunk_callback, show_thinking=show_thinking, grounded=grounded, turn_note=turn_note, speech_stream=bool(job_payload.get("speech_stream")), context_sections=sections, budget_path="voice" if is_voice else "chat", priority=job_priority, persona=bool(job_payload.get("persona")), queue_timeout=job_payload.get("queue_timeout"), speaker=str(job_payload.get("speaker") or ""), surface=_turn_surface, **chapter_kw)

    return ans

#: Heads the note that replaces other books' passages when the question names a
#: book or author the library does not hold (``library_names``).
LIBRARY_NOT_INDEXED_HEADER = "LIBRARY: THE BOOK LIBRARY WAS SEARCHED FOR THIS QUESTION"

#: Heads the note that a named book was found by its catalogue card, with how to read it.
LIBRARY_CATALOGUE_HEADER = "LIBRARY: THE BOOK IS IN THE LIBRARY; ITS TEXT IS READ ON REQUEST"


def _only_catalogue_cards(hits: list) -> bool:
    """Whether every library hit is a book's catalogue (metadata) row, not a passage of its text."""
    return bool(hits) and all(_as_meta_dict(h.get("metadata")).get("is_metadata") for h in hits)


def _card_titles(hits: list, named: list[str]) -> list[str]:
    """``Title by Author`` for each book the cards are of, in order, else the names asked for."""
    out: list[str] = []
    for hit in hits:
        meta = _as_meta_dict(hit.get("metadata"))
        title = str(meta.get("title") or "").strip()
        if not title:
            continue
        author = str(meta.get("author") or "").strip()
        label = f"{title} by {author}" if author else title
        if label not in out:
            out.append(label)
    return out or list(named)


#: How long the gateway waits for a named chapter before the model runs without it.
#: A first read of a book downloads and opens it (tens of seconds for a big PDF); the
#: voice satellite plays a hold line and music meanwhile, inside the household's
#: 180 s voice limit. A repeat read of the same book is served from storage's cache.
CHAPTER_PREFETCH_TIMEOUT_S = 60.0


class ChapterPrefetch:
    """The outcome of reading a named chapter: ``ok`` when the text was read, and the
    block for the question's context (the chapter, or a note saying why not)."""

    __slots__ = ("block", "ok")

    def __init__(self, ok: bool, block: str) -> None:
        self.ok = ok
        self.block = block


def _chapter_not_read(ref: "library_names.ChapterRef", why: str) -> ChapterPrefetch:
    book = ref.book_query or "the book"
    block = (
        f"[BOOK CHAPTER NOT READ: chapter {ref.chapter} of {book}]\n"
        f"The library was asked for this chapter and answered: {why.strip()}\n"
        "Say so plainly. Anything you add from general knowledge must be marked as not "
        "from the library, never presented as the chapter's text.\n"
    )
    return ChapterPrefetch(False, block)


async def _prefetch_named_chapter(ref: "library_names.ChapterRef", creds: ResolvedCredentials) -> ChapterPrefetch:
    """Read the chapter a question names through execution's CalibreRequest, as the asker.

    Time-boxed to ``CHAPTER_PREFETCH_TIMEOUT_S``; never raises. On success the block
    carries the chapter (at most ``CHAPTER_PREFETCH_MAX_CHARS``), on failure the
    library's own message, so the model can say what went wrong.
    """
    payload = {
        "action": "fetch_text",
        "query": ref.book_query,
        "chapter": str(ref.chapter),
        "user_context": creds.model_dump(),
    }
    try:
        settings = await get_all_settings()
        base = _get(settings, "execution_svc_url")
        endpoint = SINGLE_TURN_TOOL_ENDPOINTS.get("calibrerequest", "/execute/calibre")
        from services.gateway.main import shared_http_client

        async def call() -> tuple[int, Any]:
            async with shared_http_client() as client:
                resp = await client.post(
                    f"{base}{endpoint}", json=payload,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=CHAPTER_PREFETCH_TIMEOUT_S),
                )
                if resp.status != 200:
                    return resp.status, await resp.text()
                return resp.status, await resp.json()

        status, body = await asyncio.wait_for(call(), timeout=CHAPTER_PREFETCH_TIMEOUT_S)
    except TimeoutError:
        log.info("[Chapter prefetch] %r chapter %s: no answer in %.0f s", ref.book_query, ref.chapter,
                 CHAPTER_PREFETCH_TIMEOUT_S)
        return _chapter_not_read(ref, f"no answer within {CHAPTER_PREFETCH_TIMEOUT_S:.0f} seconds. "
                                      "CalibreRequest fetch_text with query and chapter can try again.")
    except Exception as exc:
        log.warning("[Chapter prefetch] %r chapter %s failed: %s", ref.book_query, ref.chapter, exc)
        return _chapter_not_read(ref, f"the library could not be reached ({exc}).")
    if status != 200 or not isinstance(body, dict):
        log.warning("[Chapter prefetch] %r chapter %s: HTTP %s", ref.book_query, ref.chapter, status)
        return _chapter_not_read(ref, f"the library service answered HTTP {status}.")
    message = str(body.get("message") or "")
    if body.get("status") != "SUCCESS":
        log.info("[Chapter prefetch] %r chapter %s not read: %s", ref.book_query, ref.chapter, message[:200])
        return _chapter_not_read(ref, message or "no reason given.")

    detail = body.get("detail") if isinstance(body.get("detail"), dict) else {}
    chapter = detail.get("chapter") if isinstance(detail.get("chapter"), dict) else {}
    # The tool's message is "<Title> by <Author>, chapter N: <name>:" then the text.
    _head, sep, text = message.partition("\n\n")
    if not sep:
        text = message
    title = str(detail.get("title") or ref.title or "the book")
    author = str(detail.get("author") or ref.author or "").strip()
    number = chapter.get("number") or ref.chapter
    name = str(chapter.get("title") or "").strip()
    label = f"chapter {number}" + (f": {name}" if name and name.lower() != f"chapter {number}".lower() else "")
    by = f" by {author}" if author else ""
    total = len(text)
    bound = CHAPTER_PREFETCH_MAX_CHARS
    if total > bound:
        text = (
            text[:bound].rstrip()
            + f"\n\n[Truncated: the first {bound:,} of {total:,} characters of this chapter. "
            "Say the summary covers only this part, or read the rest with CalibreRequest fetch_text.]"
        )
    parts = int(chapter.get("parts") or 1)
    if parts > 1:
        text += (
            f"\n\n[This is part {int(chapter.get('part') or 1)} of {parts} of the chapter; "
            "CalibreRequest fetch_text with the same chapter and part=2 reads the next.]"
        )
    asked = str(detail.get("asked_for") or "").strip()
    # The library read the closest book to a misheard name; the person must hear which.
    closest = (
        f"The question named '{asked}'; the library has no book by that name, so it read the "
        f"closest one, {title}{by}. Say at the start which book you read.\n"
        if asked else ""
    )
    block = (
        f"[BOOK CHAPTER, READ FROM YOUR LIBRARY: {title}{by}, {label}]\n"
        f"{closest}"
        "This is the chapter the question asks for, read from the library just now. Answer from "
        "it; do not fetch it again.\n\n"
        f"{text.strip()}\n"
    )
    log.info("[Chapter prefetch] read %r chapter %s: %d chars", title, number, total)
    return ChapterPrefetch(True, block)


def _above_floor(hits: list, floor: float | None, collection: str) -> list:
    """Keep only hits whose cosine ``similarity`` clears ``floor``.

    ``/rag/search`` applies the floor itself; this is the same rule on the
    gateway's side, so no pre-fetch path can put a passage under the floor into a
    prompt (an older RAG that ignores ``min_similarity``, a caller that forgot to
    send it). The floor is compared with ``similarity``, never with ``score``:
    ``score`` is a reciprocal-rank fusion (about 1/61 for a top hit) and says
    nothing about relevance. A hit RAG kept as a whole-query keyword match
    (``phrase_match``) stays, as it does there. A hit with no ``similarity`` at
    all cannot be checked here; it is kept on RAG's word and logged.

    The personal ``user_facts`` collection uses a softer floor
    (``RAG_USER_FACTS_MIN_SIMILARITY``) so a stored user preference or fact
    reliably reaches the initial prompt instead of being dropped and forcing a
    second search call. ``floor`` is the caller's floor; the effective floor for
    ``user_facts`` is ``min(floor, RAG_USER_FACTS_MIN_SIMILARITY)``.
    """
    if floor is None:
        return list(hits)
    effective_floor = floor
    if collection == "user_facts":
        effective_floor = min(floor, RAG_USER_FACTS_MIN_SIMILARITY)
    kept: list = []
    unchecked = 0
    for hit in hits:
        sim = hit.get("similarity") if isinstance(hit, dict) else None
        if sim is None:
            unchecked += 1
            kept.append(hit)
        elif hit.get("phrase_match") or float(sim) >= effective_floor:
            kept.append(hit)
    if unchecked:
        log.warning("[RAG prefetch] %d %s hit(s) carried no similarity; the %.2f floor was not re-checked",
                    unchecked, collection, effective_floor)
    dropped = len(hits) - len(kept)
    if dropped:
        log.info("[RAG prefetch] dropped %d %s hit(s) under the %.2f similarity floor", dropped, collection, effective_floor)
    return kept


async def _passages_from_named_works(
    client, rag_svc: str, user_id: str, named: list[str], hits: list, k: int, floor: float | None,
) -> list:
    """Only passages from the book or author the question names.

    When none of the question's hits is from it, each name is looked up on its own
    (a title or an author is a phrase the book's rows carry), so a named book that
    is indexed but was outranked still answers. The library index holds each book's
    catalogue card (title, author, description, contents), so a found book usually
    comes back as its card; the caller then says how to read its text. An empty
    result means the catalogue search did not find it, and the caller says so
    instead of quoting other books.
    """
    own = [h for h in hits if library_names.hit_is_from(_as_meta_dict(h.get("metadata")), named)]
    if own:
        return own
    found: list = []
    seen: set[str] = set()
    for name in named:
        body: dict[str, Any] = {"collection_name": "calibre_files", "query": name, "user_id": user_id, "k": k}
        if floor is not None:
            body["min_similarity"] = floor
        try:
            resp = await client.post(
                f"{rag_svc}/rag/search", json=body,
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            if resp.status != 200:
                continue
            results = (await resp.json()).get("results", [])
        except Exception as exc:  # RAG is optional context
            log.warning("[RAG prefetch] library lookup for %r failed: %s", name, exc)
            continue
        for hit in _above_floor(results, floor, "calibre_files"):
            meta = _as_meta_dict(hit.get("metadata"))
            key = str(hit.get("content"))
            if key in seen or not library_names.hit_is_from(meta, named):
                continue
            seen.add(key)
            found.append(hit)
    return found[:k]


async def _fetch_rag_context(
    query: str,
    user_id: str,
    creds: ResolvedCredentials | None = None,
    workspace_id: str | None = None,
    *,
    include_curriculum: bool = True,
    include_library: bool = False,
    search_chars: int = RAG_PREFETCH_MAX_CHARS,
    max_hits: int = 12,
    devices_first: bool = False,
    intent: str | None = None,
    confidence: float = 0.0,
    k: int = RAG_PREFETCH_K,
    min_similarity: float | None = RAG_PREFETCH_MIN_SIMILARITY,
    hit_chars: int = RAG_HIT_MAX_CHARS,
    sections: dict[str, int] | None = None,
    chapter_read: Awaitable[ChapterPrefetch] | None = None,
) -> str:
    """Assemble the retrieved context for one turn.

    ``include_curriculum=False`` drops the workspace protocol lessons, the CLI
    toolchain inventory, the Nextcloud/Home Assistant inventories and the DREAM
    validation checklist, and the answer must then be grounded in the retrieved
    passages alone.

    It exists because ``TOTAL_CHARS_LIMIT`` bounds only the search hits: the
    always-on curriculum is appended after that budget is spent, so a turn could
    assemble 26k characters and still die on an 8k-token model with ``exceeds the
    available context size``. That failure surfaces as an error *answer* rather
    than as an error, which is the worst place for it to appear.

    ``include_library`` forces the book collection in for a caller that has
    already established books are wanted; see ``_collections_for_query``.

    The search part pre-fetches only from the collections the question's intent
    routes to (``intent``/``confidence`` from the FastPath classifier, else its
    wording), ``k`` hits each above ``min_similarity``, de-duplicated, inside
    ``search_chars``. Nothing below the floor is included "just in case": the
    knowledge map tells the model where to fetch anything else.

    ``chapter_read`` (the named chapter being read, ``_prefetch_named_chapter``) is
    awaited before saying a named book is not in the index: a book whose chapter was
    read gets no such note.

    ``sections`` (when given) receives the characters each part contributed, keyed
    ``prefetch:<collection>``, ``curriculum:<block>``, ``weather`` and so on, for the
    prompt-size record (``prompt_budget``).
    """
    if sections is None:
        sections = {}
    rag_context = ""
    settings = await get_all_settings()
    rag_svc = _get(settings, "rag_svc_url")
    try:
        # Prioritize collections based on query intent
        q = query.lower()
        collections = _collections_for_query(
            query, include_library=include_library, devices_first=devices_first,
            intent=intent, confidence=confidence,
        )
        log.info(f"[RAG prefetch] intent={intent} ({confidence:.2f}) collections={collections or 'none'}")

        # Context constraints
        MAX_TOTAL_HITS = max_hits
        MAX_HITS_PER_COLL = max(1, min(k, max_hits))
        MAX_CHARS_PER_HIT = hit_chars
        TOTAL_CHARS_LIMIT = search_chars
        seen_hits: set[str] = set()

        total_hits = 0
        total_chars = 0
        # The library curriculum below is Raven's furniture, and a read-only
        # research turn has no use for it: it cannot create a workspace, run a
        # shell command, or dispatch a mission. Feeding it the protocol lessons
        # and the CLI toolchain inventory costs ~11k characters that are then
        # charged against nothing, because the limit above only ever covered the
        # search hits. Skipping the block is what leaves room for the passages
        # the question was actually about.
        skip_curriculum = not include_curriculum

        from services.gateway.main import shared_http_client
        # RAG is a soft dependency: when it is down, a plain answer without
        # retrieved context is better than making every turn wait out the
        # timeout. Three consecutive failures open the breaker and the rest of
        # the collections are skipped until the reset window passes.
        breaker = get_breaker("rag", fail_max=3, reset_timeout=30.0)

        async def _search_one(coll: str) -> Any:
            search_body: dict[str, Any] = {
                "collection_name": coll,
                "query": query,
                "user_id": user_id,
                "k": MAX_HITS_PER_COLL,
            }
            floor = min_similarity
            if floor is not None and coll == "user_facts":
                floor = min(floor, RAG_USER_FACTS_MIN_SIMILARITY)
            if floor is not None:
                search_body["min_similarity"] = floor
            return await breaker.call(
                lambda: client.post(
                    f"{rag_svc}/rag/search",
                    json=search_body,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                ),
                is_failure=lambda response: response.status >= 500,
            )

        async with shared_http_client() as client:
            # Fetch every collection concurrently, then consume the responses in
            # the original collection order. Parallel I/O, deterministic prompt.
            raw_results = await asyncio.gather(
                *(_search_one(coll) for coll in collections), return_exceptions=True
            )
            for coll, outcome in zip(collections, raw_results, strict=False):
                if total_hits >= MAX_TOTAL_HITS or total_chars >= TOTAL_CHARS_LIMIT:
                    break
                if isinstance(outcome, CircuitOpenError):
                    log.warning(
                        "RAG circuit is open; continuing without retrieved context"
                    )
                    break
                if isinstance(outcome, Exception):  # RAG is optional context
                    log.warning("RAG search failed; continuing without context: %s", outcome)
                    continue
                coll_start = len(rag_context)
                resp = outcome
                if resp.status == 200:
                    hits = _above_floor((await resp.json()).get("results", []), min_similarity, coll)
                    if coll == "calibre_files" and (named := library_names.named_works(query)):
                        hits = await _passages_from_named_works(
                            client, rag_svc, user_id, named, hits, MAX_HITS_PER_COLL, min_similarity,
                        )
                        if not hits and chapter_read is not None and (await chapter_read).ok:
                            log.info("[RAG prefetch] %s not in the index; its chapter was read directly", named)
                        elif not hits:
                            note = library_names.not_indexed_note(named)
                            rag_context += f"\n[{LIBRARY_NOT_INDEXED_HEADER}]\n{note}"
                            total_chars += len(note)
                            log.info("[RAG prefetch] named work(s) %s not in the indexed library", named)
                        elif chapter_read is None and _only_catalogue_cards(hits):
                            # The book is on the shelf, but the index holds its card, not
                            # its text: say how to read it rather than leave the model to
                            # answer about its content from the card or from memory.
                            note = library_names.catalogue_only_note(_card_titles(hits, named))
                            rag_context += f"\n[{LIBRARY_CATALOGUE_HEADER}]\n{note}"
                            total_chars += len(note)
                            log.info("[RAG prefetch] named work(s) %s found by catalogue card", named)
                    if hits:
                        # For home devices, enrich with live state from the hub
                        if coll == HOME_DEVICES and creds:
                            hits = await _enrich_entities_with_live_state(hits, creds)

                        coll_added = False
                        for h in hits:
                            content = h["content"]
                            _key = context_router.normalized(str(content))
                            if _key in seen_hits:
                                continue  # the same row from another collection
                            seen_hits.add(_key)
                            if coll == "system_learnings" and names_withheld_hub_tool(str(content)):
                                # A lesson that sends the model to a hub tool while no hub is set up
                                # would only point it at a tool it is not offered.
                                continue
                            _meta = _as_meta_dict(h.get("metadata"))
                            if len(content) > MAX_CHARS_PER_HIT:
                                content = content[:MAX_CHARS_PER_HIT] + "... [TRUNCATED]"

                            if total_chars + len(content) > TOTAL_CHARS_LIMIT:
                                break

                            if not coll_added:
                                if coll == "system_learnings":
                                    # Surface Raven's own past lessons prominently, but
                                    # COMPACTLY: the transferable RULE + id + confidence,
                                    # NOT the full prose (which would bloat the 15k-char
                                    # budget). The model applies the rule, not the story.
                                    rag_context += (
                                        "\n[SYSTEM_LEARNINGS: PAST LESSONS. Each is a "
                                        "reusable rule. When you apply one, cite it once as "
                                        "`Apply: [id]` in your plan so it is recorded as used.]\n"
                                    )
                                else:
                                    rag_context += f"\n[{_collection_header(coll)}]\n"
                                coll_added = True

                            # Compact lesson rendering: prefer the structured RULE
                            # (the reusable takeaway) over verbose content. Falls
                            # back to content when no rule was captured. This only
                            # applies to lessons, whose content IS the JSON: doing
                            # it unconditionally threw away the _as_meta_dict above
                            # and left every prose hit with an empty citation, so a
                            # book passage reached the model with no title, author
                            # or chapter to attribute it to.
                            if coll == "system_learnings":
                                _meta = {}
                                try:
                                    _meta = json.loads(content) if isinstance(content, str) and content.strip().startswith("{") else (content if isinstance(content, dict) else {})
                                except Exception:
                                    _meta = {}
                                _lid = _meta.get("id") or ""
                                _rule = _meta.get("rule") or content
                                _conf = _meta.get("confidence", _meta.get("confidence", ""))
                                _conf_s = f" (conf {_conf})" if _conf != "" else ""
                                _out = _meta.get("outcome", "")
                                _out_s = f" [{_out}]" if _out else ""
                                rag_context += f"- [{_lid}]{_out_s}{_conf_s} {_rule}\n"
                                total_chars += len(content)
                            else:
                                rag_context += f"- {content}{_citation_suffix(_meta)}\n"
                                total_chars += len(content) + len(_citation_suffix(_meta))
                            total_hits += 1

                            if total_hits >= MAX_TOTAL_HITS:
                                break
                if len(rag_context) > coll_start:
                    sections[f"prefetch:{coll}"] = len(rag_context) - coll_start
    except Exception as e:
        log.error(f"RAG search failed: {e}")

    # ALWAYS-ON CURRICULUM + ENVIRONMENT AWARENESS
    # Terse prompts only work when Raven can fill in the gaps itself. These
    # pinned blocks teach the transferable protocol (dedicated workspace,
    # WebSearch for facts, answer.md, `Apply: [id]` citations), list the CLI
    # tools the workspace container actually has, and surface the resources it
    # can pull in (Nextcloud files, Home Assistant entities). All fetches are
    # best-effort with short timeouts; never block a mission on them.
    before_curriculum = len(rag_context)
    if not skip_curriculum:
        try:
            from services import config as _config
            from services.gateway.main import shared_http_client

            async with shared_http_client() as client:
                async def _get_block(path: str, params: dict | None = None) -> Any:
                    try:
                        return await client.get(
                            f"{rag_svc}{path}",
                            params=params,
                            headers={"X-Internal-Secret": INTERNAL_SECRET},
                            timeout=aiohttp.ClientTimeout(total=5.0),
                        )
                    except Exception as e:
                        log.warning(f"[Orchestrator] {path} fetch skipped: {e}")
                        return None

                async def _none() -> None:
                    return None

                # Four independent awareness fetches: run them together, then
                # render in this fixed order so the prompt stays byte-stable.
                _pr, _tr, _nr, _hr = await asyncio.gather(
                    _get_block("/rag/learning/protocol"),
                    _get_block("/rag/toolchain"),
                    _get_block("/rag/resources/nextcloud", {"limit": 10}),
                    _get_block("/rag/resources/ha", {"limit": 10})
                    if _config.any_home_hub() else _none(),
                )

                # Every seeded lesson, by id: a newest-first page of
                # `tag=protocol` dropped the oldest, most basic ones.
                if _pr is not None:
                    if _pr.status != 200:
                        log.error(
                            f"[Orchestrator] protocol curriculum unavailable: HTTP {_pr.status} "
                            f"{(await _pr.text())[:300]}"
                        )
                    else:
                        _proto = (await _pr.json()).get("items") or []
                        if _proto:
                            rag_context += (
                                "\n[PROTOCOL: ALWAYS-ON CURRICULUM. Follow these conventions on "
                                "EVERY task, even when the prompt does not mention them. When you "
                                "apply one, cite it once as `Apply: [id]` in your plan.]\n"
                            )
                            for _l in _proto:
                                _m = _l.get("metadata") or {}
                                _prule = _m.get("rule") or _l.get("content") or ""
                                if names_withheld_hub_tool(str(_prule)):
                                    continue  # a hub lesson while no hub is set up
                                _pid = _m.get("id") or _l.get("id") or ""
                                _pout = _m.get("outcome", "")
                                _pconf = _m.get("confidence", "")
                                _ps = f" [{_pout}]" if _pout else ""
                                _cs = f" (conf {_pconf})" if _pconf != "" else ""
                                rag_context += f"- [{_pid}]{_ps}{_cs} {_prule}\n"

                if _tr is not None and _tr.status == 200:
                    _tools = (await _tr.json()).get("tools") or []
                    if _tools:
                        rag_context += (
                            "\n[WORKSPACE TOOLCHAIN: CLI tools available in the workspace "
                            "shell; use them instead of assuming tools exist]\n"
                        )
                        for _t in _tools:
                            _tv = f" {_t.get('version')}" if _t.get("version") else ""
                            rag_context += f"- {_t.get('name')}{_tv}: {_t.get('description', '')}\n"

                if _nr is not None and _nr.status == 200:
                    _files = (await _nr.json()).get("files") or []
                    if _files:
                        rag_context += (
                            "\n[NEXTCLOUD RESOURCES: files you can pull into the workspace "
                            "via StorageFileReadRequest then WorkspaceFileWriteRequest]\n"
                        )
                        for _f in _files:
                            rag_context += f"- {_f.get('path') or _f.get('name')}\n"

                # No home hub set up: no device snapshot, just as no hub tools are offered.
                if _hr is not None and _hr.status == 200:
                    _ents = (await _hr.json()).get("entities") or []
                    if _ents:
                        rag_context += (
                            "\n[HOME ASSISTANT SNAPSHOT: entities you can read state from "
                            "or control]\n"
                        )
                        for _e in _ents:
                            _en = _e.get("friendly_name") or _e.get("entity_id") or ""
                            rag_context += f"- {_e.get('entity_id')}: {_e.get('state')} ({_en})\n"
        except Exception as e:
            log.warning(f"[Orchestrator] awareness blocks skipped: {e}")
    if len(rag_context) > before_curriculum:
        sections["curriculum"] = len(rag_context) - before_curriculum

    # BRIDGE (read path): surface THIS workspace's own raven_memory.md journal so
    # repeatable tasks in the same workspace start from accumulated experience,
    # not just the global system_learnings store. system_learnings covers
    # cross-workspace reuse; this covers same-workspace reinforcement. Reads are
    # best-effort and never block the mission if the file is missing/unreadable.
    before_memory = len(rag_context)
    if workspace_id:
        try:
            from services.gateway.main import shared_http_client
            async with shared_http_client() as client:
                _user_context = {"user": user_id, "is_admin": bool(creds and creds.is_admin)}
                if creds:
                    for _field in (
                        "ha_url", "ha_token", "nextcloud_url", "nextcloud_user", "nextcloud_pass",
                        "github_token", "gitlab_token", "git_token", "api_key",
                        "audiobookshelf_url", "audiobookshelf_user", "audiobookshelf_pass",
                    ):
                        _val = getattr(creds, _field, None)
                        if _val:
                            _user_context[_field] = _val
                _wr = await client.post(
                    f"{EXECUTION_SVC}/execute/workspace_file_read",
                    json={"workspace_id": workspace_id, "path": "raven_memory.md", "user_context": _user_context},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if _wr.status == 200:
                    _data = await _wr.json()
                    _mem = (_data.get("result") or {}).get("content") or _data.get("content") or ""
                    if _mem and _mem.strip():
                        rag_context += (
                            "\n[WORKSPACE_MEMORY: this workspace's prior lessons. Read and "
                            "APPLY these to avoid repeating past work]\n"
                            + _newest_memory_tail(_mem)
                            + "\n"
                        )
        except Exception as _me:
            log.warning(f"[Orchestrator] raven_memory.md read skipped: {_me}")
    if len(rag_context) > before_memory:
        sections["workspace_memory"] = len(rag_context) - before_memory

    # Proactively inject weather context for weather-related queries
    weather_keywords = [
        "weather", "forecast", "rain", "snow", "temperature", "tempature", "temp",
        "hourly", "outside", "humid", "wind", "storm", "sunny", "cloudy", "cold",
        "hot", "warm", "precip", "umbrella", "degrees", "feels like",
    ]
    if any(kw in q for kw in weather_keywords):
        weather_ctx = await _fetch_weather_context(creds)
        if weather_ctx:
            rag_context += f"\n[WEATHER]\n{weather_ctx}\n"
            sections["weather"] = len(weather_ctx) + 12

    # DREAM FEEDBACK: RSI self-test loop
    # After dreaming consolidates lessons, this injects two things:
    # 1. VALIDATION CHECKLIST: lessons that have been applied (used) but
    #    never tested; Raven should run them as verification tasks
    #    before completing the current mission. Results go to
    #    POST /rag/dream/validate so future dreaming can weight them.
    # 2. PRIORITY HITS: top-scoring lessons (by applied_count +
    #    confidence + recency) for quick reference during the mission.
    # This creates a verify->learn->re-verify RSI cycle. It is curriculum, so it
    # answers to skip_curriculum like the protocol lessons do: a research turn
    # has no mission to validate on, and returning this as its only context
    # while grounding removed the search tools is how a question about a
    # library became a confident answer about Macbeth.
    before_dream = len(rag_context)
    if not skip_curriculum and (workspace_id or workspace_id == ""):
        try:
            from services.gateway.main import shared_http_client as _gw_client
            async with _gw_client() as _dc:
                _dp = await _dc.get(
                    f"{RAG_SVC}/rag/dream/pending",
                    params={"user_id": user_id},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                if _dp.status == 200:
                    _pending = (await _dp.json()).get("validations_pending") or []
                    if _pending:
                        rag_context += (
                            "\n[DREAM: VALIDATE ON NEXT MISSION. "
                            "Before completing, self-test each of these "
                            "consolidated lessons by running its rule as "
                            "a command/test in the workspace. Report "
                            "results via POST /rag/dream/validate]\n"
                        )
                        for _v in _pending[:5]:
                            rag_context += (
                                f"- Validate {_v['id']}: {_v['rule']} "
                                f"(applied {_v['applied_count']}x)"
                                + (f" | last: {_v['last_validated']}" if _v.get("last_validated") else "")
                                + "\n"
                            )
        except Exception as _de:
            log.debug(f"[Orchestrator] dream feedback skipped: {_de}")
    if len(rag_context) > before_dream:
        sections["dream"] = len(rag_context) - before_dream

    return rag_context.strip()


async def _fetch_weather_entities(creds: ResolvedCredentials) -> list[dict]:
    """Discover HA's weather entities, with live state and attributes."""
    settings = await get_all_settings()
    exec_svc = _get(settings, "execution_svc_url")

    # The caller's own HA login, else none and execution reads with the hub's own (hub_access.py).
    # Weather is household information: the weather entities are not trimmed per person.
    from services.gateway.hub_access import discovery_params

    try:
        # Fetch all entities to find weather domain
        from services.gateway.main import shared_http_client
        async with shared_http_client() as client:
            resp = await client.get(
                f"{exec_svc}/discovery/entities",
                params=discovery_params(creds),
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            if resp.status != 200:
                return []
            data = await resp.json()
            entities = data.get("entities", []) if isinstance(data, dict) else []

        # Find weather domain entities
        weather_entities = [e for e in entities if e.get("entity_id", "").startswith("weather.")]
        if weather_entities:
            # Cache all states for future lookups
            from services.gateway.ha_state_cache import cache_all_states
            cache_all_states(entities)
        return weather_entities
    except Exception as e:
        log.error(f"Failed to fetch weather entities: {e}")
        return []


async def _open_meteo_context() -> dict:
    """The household forecast from execution's Open-Meteo cache (docs/WEATHER.md).

    ``{"text", "summary"}``; both empty when execution has no forecast, so the
    callers fall back to Home Assistant's weather entities.
    """
    settings = await get_all_settings()
    exec_svc = _get(settings, "execution_svc_url")
    try:
        from services.gateway.main import shared_http_client
        async with shared_http_client() as client:
            resp = await client.get(
                f"{exec_svc}/weather/context",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            if resp.status != 200:
                return {"text": "", "summary": ""}
            data = await resp.json()
            return data if isinstance(data, dict) else {"text": "", "summary": ""}
    except Exception as e:
        log.warning(f"Open-Meteo weather context unavailable: {type(e).__name__}: {e}")
        return {"text": "", "summary": ""}


async def _fetch_weather_context(creds: ResolvedCredentials) -> str:
    """The Open-Meteo forecast, else live forecast data from HA's weather entities."""
    text = (await _open_meteo_context()).get("text") or ""
    if text:
        return text
    weather_entities = await _fetch_weather_entities(creds)
    if not weather_entities:
        return ""

    parts = []
    for e in weather_entities:
        eid = e.get("entity_id", "")
        friendly = e.get("attributes", {}).get("friendly_name", eid)
        state = e.get("state", "unknown")
        attrs = e.get("attributes", {})

        details = [f"{friendly} ({eid}): {state}"]
        for key in ["temperature", "humidity", "forecast", "wind_speed", "pressure", "dew_point", "uv_index", "precipitation"]:
            if key in attrs:
                details.append(f"  {key}: {attrs[key]}")

        # Include forecast if available
        forecast = attrs.get("forecast", [])
        if forecast:
            forecast_items = []
            for f in forecast[:3]:  # Next 3 forecast periods
                f_parts = []
                if "datetime" in f:
                    f_parts.append(f["datetime"][:10])
                if "condition" in f:
                    f_parts.append(f["condition"])
                if "temperature" in f:
                    f_parts.append(f"{f['temperature']}°")
                if "precipitation" in f:
                    f_parts.append(f"rain: {f['precipitation']}mm")
                if f_parts:
                    forecast_items.append(" ".join(f_parts))
            if forecast_items:
                details.append(f"  forecast: {' | '.join(forecast_items)}")

        parts.append("\n".join(details))

    return "\n".join(parts)


async def watch_weather_answer(creds: ResolvedCredentials) -> str:
    """A one-line weather answer for the watch, without the LLM.

    The assistant path took 35-73 s and could exceed the model's context; the
    watch's HTTP timeout is shorter than that. The Open-Meteo summary comes
    first; HA's weather entity is the fallback.
    """
    summary = (await _open_meteo_context()).get("summary") or ""
    if summary:
        return summary
    weather_entities = await _fetch_weather_entities(creds)
    if not weather_entities:
        return "I couldn't read the weather right now."
    e = weather_entities[0]
    attrs = e.get("attributes", {}) or {}
    state = str(e.get("state") or "unknown").replace("_", " ")
    temp = attrs.get("temperature")
    if temp is None:
        return f"{state.capitalize()}."
    unit = str(attrs.get("temperature_unit") or "°")
    if not unit.startswith("°"):
        unit = "°" + unit
    return f"{state.capitalize()}, {round(float(temp))}{unit}."


def is_watch_weather_query(query: str) -> bool:
    return re.sub(r"\s+", " ", query.strip().lower()) in {
        "in one short sentence, what is the weather right now?",
        "what is the weather right now?",
    }


#: Said when no source could be read: an outage and a quiet day are the same
#: zero events from outside, and "nothing else on your calendar today" is a
#: lie during an outage.
_CALENDAR_UNREADABLE = "I couldn't read your calendar right now."
_CALENDAR_EMPTY = "Nothing else on your calendar today."


def _calendar_outage_sources(integrations) -> list[str]:
    """The enabled calendar sources that could not be read, or [] if any could.

    ``available`` is False for a source whose read raised or timed out;
    ``soft`` marks the softer outage, a read that "succeeded" but returned
    nothing from a source that had events in the last day
    (``_resolve_calendar_integrations`` / the per-source liveness in the
    execution handler). A disabled source is not counted: nobody asked it for
    anything. An empty list means either no source is enabled or at least one
    source answered, so the day really can be empty.
    """
    enabled = [
        s
        for s in (integrations or [])
        if isinstance(s, dict) and s.get("enabled") and s.get("provides_calendar")
    ]
    if not enabled:
        return []
    if not all(s.get("available") is False or bool(s.get("soft")) for s in enabled):
        return []
    return [str(s.get("type")) for s in enabled if s.get("type")]


async def watch_calendar_answer(creds: ResolvedCredentials) -> str:
    """Read today's events directly and answer with the next one.

    Asking the model to choose CalendarRequest(action=read) was unreliable: it
    picked ``list`` (calendar names, not events) and the prompt could overflow
    the small model's 8192-token context. The execution handler already knows
    how to read; this just formats its first event.
    """
    now = datetime.now().astimezone()
    # The window is HALF-OPEN, exactly like the calendar page's day view
    # (CalendarApp.tsx: rangeEnd = addDays(s, 1)), and the end is the START of
    # tomorrow. Skylight treats an end date as EXCLUSIVE and the execution
    # handler truncates the window to dates (date_min = lo.date(), date_max =
    # hi.date()), so asking through 23:59:59 today asked for a single date and
    # every event later today fell outside it. The page showed those events and
    # the voice answer said "Nothing else on your calendar today."
    window_end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    payload = {
        "user_context": creds.model_dump(),
        "action": "read",
        "range_start": now.isoformat(),
        "range_end": window_end.isoformat(),
    }
    try:
        from services.gateway.main import shared_http_client
        async with shared_http_client() as client:
            resp = await client.post(
                f"{EXECUTION_SVC}/execute/calendar",
                json=payload,
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=20.0),
            )
            if resp.status != 200:
                log.warning(f"[WatchCalendar] execution returned {resp.status}")
                return _CALENDAR_UNREADABLE
            data = await resp.json()
    except Exception as e:
        log.warning(f"[WatchCalendar] read failed: {e}")
        return _CALENDAR_UNREADABLE

    events = data.get("events", []) if isinstance(data, dict) else []
    for event in sorted(events, key=lambda e: e.get("start_time") or ""):
        start_raw = event.get("start_time")
        if not start_raw:
            continue
        try:
            start = datetime.fromisoformat(str(start_raw))
        except ValueError:
            continue
        if start.tzinfo is None:
            start = start.astimezone()
        start = start.astimezone()
        end_raw = event.get("end_time")
        end = None
        if end_raw:
            try:
                end = datetime.fromisoformat(str(end_raw))
                if end.tzinfo is None:
                    end = end.astimezone()
                end = end.astimezone()
            except ValueError:
                end = None
        if end and end <= now:
            continue
        summary = str(event.get("summary") or "An event")
        all_day = bool(event.get("all_day")) or (
            start.hour == 0 and start.minute == 0
            and end is not None and end.hour >= 23
        )
        if all_day:
            return f"{summary} all day."
        if start <= now and end:
            return f"{summary} until {end.strftime('%-I:%M %p')}."
        return f"{summary} at {start.strftime('%-I:%M %p')}."

    if events:
        return _CALENDAR_EMPTY
    # Nothing came back: say why, so a source that is down never reports an
    # empty day.
    detail = data.get("detail") if isinstance(data, dict) else None
    integrations = detail.get("integrations") if isinstance(detail, dict) else None
    outage = _calendar_outage_sources(integrations)
    if outage:
        if any(s.lower() == "skylight" for s in outage):
            return "I couldn't read your Skylight calendar right now."
        return _CALENDAR_UNREADABLE
    return _CALENDAR_EMPTY


def is_watch_calendar_query(query: str) -> bool:
    return re.sub(r"\s+", " ", query.strip().lower()) in {
        "read my calendar events for today and tell me the next one in one short sentence.",
        "in one short sentence, what is next on my calendar today?",
    }

async def _enrich_entities_with_live_state(hits: list, creds: ResolvedCredentials) -> list:
    """Fetch live HA state (Redis-cached) and merge with RAG entity metadata.

    entity_id is the stable join key between RAG metadata and live state.
    Even if friendly_name changes in HA, entity_id remains constant.
    """
    from services.common.hub_login import own_login
    from services.gateway.ha_state_cache import fetch_live_states, get_cached_state

    # The caller's own HA login (none while HA is off), else empty and execution reads with the
    # hub's own: only the states of entities already in the caller's hits are added.
    ha_url, ha_token = own_login(creds) or ("", "")

    # Collect entity_ids from RAG hits
    entity_ids = [h.get("entity_id", "") for h in hits if h.get("entity_id")]
    if not entity_ids:
        return hits

    # Try Redis cache first
    live_states: dict[str, str] = {}
    cache_misses = []
    for eid in entity_ids:
        cached = get_cached_state(eid)
        if cached is not None:
            live_states[eid] = cached
        else:
            cache_misses.append(eid)

    # On cache miss, fetch all live states and repopulate cache
    if cache_misses:
        settings = await get_all_settings()
        exec_svc = _get(settings, "execution_svc_url")
        entities = await fetch_live_states(exec_svc, ha_url, ha_token, INTERNAL_SECRET)
        for e in entities:
            eid = e.get("entity_id", "")
            state = e.get("state", "unknown")
            if eid:
                live_states[eid] = state

    # Merge live state into RAG hits
    ACTIVE_STATES = {"on", "playing", "idle", "standby", "home", "cooling", "heating", "drying", "cleaning"}

    for h in hits:
        eid = h.get("entity_id", "")
        live_state = live_states.get(eid)
        if live_state:
            is_active = live_state.lower() in ACTIVE_STATES
            h["is_active"] = is_active
            h["live_state"] = live_state
            # Rewrite content with live state
            base = h["content"]
            if "Current State:" in base:
                state_label = f"[ACTIVE] {live_state}" if is_active else live_state
                base = base.replace("Current State:", f"Current State (live): {state_label} |")
            else:
                base += f" | Current State (live): {live_state}"
            h["content"] = base

    # Sort: active devices first
    hits = sorted(hits, key=lambda h: not h.get("is_active", False), reverse=True)
    return hits

_SEARCH_RESULT_MAX_LINES = 30
_DETAIL_MAX_CHARS = 6000


def _compact_detail(detail: Any) -> str:
    """A tool's ``detail`` as JSON, cut to a size a small model can still read."""
    text = json.dumps(detail, indent=1, default=str, ensure_ascii=False)
    if len(text) > _DETAIL_MAX_CHARS:
        text = text[:_DETAIL_MAX_CHARS] + f"\n... ({len(text) - _DETAIL_MAX_CHARS} more characters not shown)"
    return text


def _format_workspace_search(result: dict) -> str:
    """Render a workspace search with its hits, not just how many there were.

    Only the ``message`` used to reach the model, so it read "Found 3 matches for
    'mkv'" with no paths and searched again, three times, never learning a file
    name.
    """
    detail = result.get("detail") or {}
    files = detail.get("files") or []
    matches = detail.get("matches") or []
    lines = [result.get("message", "")]
    if files:
        lines.append("File names that match:")
        lines.extend(f"- {f}" for f in files[:_SEARCH_RESULT_MAX_LINES])
    if matches:
        lines.append("Lines that match (path:line: text):")
        for m in matches[:_SEARCH_RESULT_MAX_LINES]:
            text = str(m.get("text", ""))[:200]
            lines.append(f"- {m.get('path')}:{m.get('line')}: {text}")
        if len(matches) > _SEARCH_RESULT_MAX_LINES:
            lines.append(f"- ... {len(matches) - _SEARCH_RESULT_MAX_LINES} more")
    return "\n".join(lines)


_CALENDAR_RESULT_MAX_EVENTS = 50


def _format_calendar_result(result: dict) -> str:
    """Render calendar events with details, not just how many were loaded."""
    msg = str(result.get("message") or "Calendar result.")
    events = result.get("events") or []
    if events:
        lines = [msg, "Events:"]
        for event in events[:_CALENDAR_RESULT_MAX_EVENTS]:
            if not isinstance(event, dict):
                continue
            title = str(event.get("summary") or event.get("title") or "(untitled)")
            start = str(event.get("start_time") or event.get("start") or "").strip()
            end = str(event.get("end_time") or event.get("end") or "").strip()
            when = start + (f" - {end}" if end and end != start else "")
            bits = [f"- {title}"]
            if when:
                bits.append(when)
            if event.get("all_day"):
                bits.append("all day")
            calendar = str(
                event.get("calendar") or event.get("calendar_name") or event.get("integration") or ""
            ).strip()
            if calendar:
                bits.append(calendar)
            location = str(event.get("location") or "").strip()
            if location:
                bits.append(f"at {location}")
            lines.append(" | ".join(bits))
        remaining = len(events) - _CALENDAR_RESULT_MAX_EVENTS
        if remaining > 0:
            lines.append(f"- ... {remaining} more events")
        return _cap_tool_output("\n".join(lines))
    detail = result.get("detail") or {}
    calendars = detail.get("calendars") if isinstance(detail, dict) else None
    if result.get("service") == "calendar_list" and isinstance(calendars, list) and calendars:
        names = []
        for calendar in calendars[:_CALENDAR_RESULT_MAX_EVENTS]:
            name = str(
                (calendar.get("display_name") or calendar.get("name") or "")
                if isinstance(calendar, dict)
                else calendar
            ).strip()
            if name:
                names.append(name)
        if names:
            return _cap_tool_output(f"{msg}\nCalendars: " + ", ".join(names))
    return msg


def _format_context_search(result: dict, payload: dict) -> str:
    """A knowledge search's hits, each cut to a readable size and attributed."""
    results = result.get("results") or []
    coll = payload.get("collection_name") or ""
    if not results:
        return (
            f"Nothing in {coll} matched closely enough. Try other words, or another source "
            "from the knowledge map."
        )
    lines = []
    for r in results:
        text = context_router.clip(" ".join(str(r.get("content", "")).split()), RAG_HIT_MAX_CHARS)
        lines.append(f"- {text}{_citation_suffix(_as_meta_dict(r.get('metadata')))}")
    return f"Found {len(results)} relevant results in {coll}:\n" + "\n".join(lines)


#: Garden tools run in-process as the turn's user (garden_assist), normalized name -> tool.
_GARDEN_ACTIONS = {re.sub(r"[\s_]+", "", name).lower(): name for name in SINGLE_TURN_GARDEN_TOOLS}

#: Strictly read-only Guardian & Jarvis service-health tools (in-process).
_GUARDIAN_READONLY_ACTIONS = {
    "guardianstatusrequest": "guardian_status",
    "jarvishealthrequest": "jarvis_health",
}


async def _run_guardian_readonly_tool(tool: str, tool_data: dict, creds: ResolvedCredentials) -> str:
    """Strictly read-only Guardian downtime/bedtime & Jarvis service health lookup."""
    from services.gateway import guardian_readonly

    payload = tool_data.get("payload", tool_data)
    payload = payload if isinstance(payload, dict) else {}
    speaker = CURRENT_SPEAKER.get() or creds.user
    if tool == "guardian_status":
        return await guardian_readonly.guardian_status(
            payload,
            requester=speaker,
            fallback_user=creds.user,
        )
    if tool == "jarvis_health":
        return await guardian_readonly.jarvis_health(payload, requester=speaker)
    return f"Unknown read-only Guardian tool: {tool}"


async def _run_garden_tool(tool: str, tool_data: dict, creds: ResolvedCredentials) -> str:
    """garden_summary / garden_log_care / garden_log_harvest, through the same helpers
    the garden assistant routes use. A garden that cannot be read says so."""
    from services.gateway import garden_assist

    payload = tool_data.get("payload", tool_data)
    payload = payload if isinstance(payload, dict) else {}
    if tool == "garden_summary":
        answer = await garden_assist.summarize(creds)
    elif tool == "garden_log_care":
        target = str(payload.get("target") or "").strip()
        if not target:
            return "Name a plant, a species or a room to log care for."
        answer = await garden_assist.log_care(
            creds, target,
            action=str(payload.get("action") or "water"),
            still_damp=bool(payload.get("still_damp")),
            source="chat",
            postpone_days=payload.get("postpone_days"),
        )
    else:
        target = str(payload.get("target") or "").strip()
        try:
            quantity = float(payload.get("quantity"))
        except (TypeError, ValueError):
            return "A harvest needs a quantity."
        if not target:
            return "Name the plant that was picked."
        answer = await garden_assist.log_harvest(
            creds, target, quantity=quantity,
            unit=str(payload.get("unit") or "lb"),
            disposition=str(payload.get("disposition") or "fresh"),
            notes=payload.get("notes"),
        )
    message = str(answer.get("message") or "").strip()
    detail = {k: v for k, v in answer.items() if k not in ("message",)}
    return f"{message}\n\nDetail:\n{_compact_detail(detail)}" if detail else message


def _registry_names() -> dict[str, str]:
    """Normalized tool name -> the registry's spelling (the key freshness is declared under)."""
    from services.gateway import knowledge_map

    names = {**knowledge_map.single_turn_tools(), **knowledge_map.raven_tools()}
    return {re.sub(r"[\s_]+", "", n).lower(): n for n in names}


_REGISTRY_NAMES = _registry_names()


_ROUTING_ONLY_KEYS = frozenset({"action", "payload", "function"})


@functools.cache
def _request_schema_fields() -> dict[str, frozenset[str]]:
    """``{normalized request name: its declared fields}`` from execution's schemas.

    The single-turn normalizer treats ``command``, ``id``, ``type`` and ``state``
    as routing keys, but some requests declare them as real fields
    (MediaTransportRequest.command, TimerRequest.id/type, EntitySearchRequest.state).
    """
    from pydantic import BaseModel

    from services.execution import schemas as exec_schemas

    fields: dict[str, frozenset[str]] = {}
    for obj in vars(exec_schemas).values():
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj.__name__.endswith("Request"):
            fields[obj.__name__.lower()] = frozenset(obj.model_fields)
    return fields


def _routed_schema_fields(tool_data: dict) -> tuple[str, frozenset[str]]:
    """The tool a call names (normalized) and the fields its request declares."""
    known = _request_schema_fields()
    for key in ("action", "tool", "name", "@type"):
        norm = re.sub(r"[\s_]+", "", str(tool_data.get(key) or "")).lower()
        if norm in known:
            return norm, known[norm]
    return "", frozenset()


def _keeps_field(key: str, value: Any, routed: str, fields: frozenset[str], meta: set[str]) -> bool:
    """Whether a top-level key of the model's call belongs in the tool's payload."""
    if key not in meta:
        return True
    if key in _ROUTING_ONLY_KEYS or key not in fields:
        return False
    # {"name": "TimerRequest"} names the tool; {"type": "countdown"} is a field value.
    return re.sub(r"[\s_]+", "", str(value)).lower() != routed


def normalize_single_turn_call(tool_data: dict) -> dict:
    """Turn the JSON the model emitted into ``{"action": <tool>, "payload": {...}}``.

    Every field the routed tool's request schema declares reaches the payload,
    even one whose name is also a routing key here (``command``, ``id``, ``type``):
    MediaTransportRequest's ``command`` was dropped as a routing key, so
    "set volume to 100%" reached execution as ``{"entity_id": ...}`` and failed
    with 422 three times (2026-11-24).
    """
    # Normalize tool_data keys
    if "arguments" in tool_data and "payload" not in tool_data:
        tool_data["payload"] = tool_data.pop("arguments")
    if "parameters" in tool_data and "payload" not in tool_data:
        tool_data["payload"] = tool_data.pop("parameters")
    if "function" in tool_data and "action" not in tool_data:
        tool_data["action"] = tool_data["function"].get("name", "")
        tool_data["payload"] = tool_data["function"].get("arguments", {})
    if "operation" in tool_data and "action" not in tool_data:
        tool_data["action"] = tool_data.pop("operation")
    if "command" in tool_data and "action" not in tool_data:
        tool_data["action"] = tool_data.pop("command")

    # Normalize "state" to "action" for light/climate/HA payloads (not for a
    # request that declares "state" itself, such as EntitySearchRequest's filter)
    _routed, _fields = _routed_schema_fields(tool_data)
    payload_for_state = tool_data.get("payload", tool_data)
    if (isinstance(payload_for_state, dict) and "state" in payload_for_state
            and "action" not in payload_for_state and "state" not in _fields):
        state_val = payload_for_state.pop("state")
        payload_for_state["action"] = state_val
    if "state" in tool_data and "action" not in tool_data and "payload" not in tool_data:
        tool_data["action"] = tool_data.pop("state")

    # A bare ``{"action": "send", "message": ..., "target_user/target_room": ...}
    # without a tool name is a Nextcloud Talk message, not an HA action.
    _send_action = re.sub(r"[\s_]+", "", str(tool_data.get("action", ""))).lower()
    if _send_action == "send" and "tool" not in tool_data and "name" not in tool_data:
        _pl = tool_data.get("payload")
        if not isinstance(_pl, dict):
            _pl = {}
        # message/target may be at top level (the bare shape) or inside payload.
        _message = (
            _pl.get("message")
            or tool_data.get("message")
            or _pl.get("text_to_voice")
            or tool_data.get("text_to_voice")
        )
        _target_user = _pl.get("target_user") or tool_data.get("target_user")
        _target_room = _pl.get("target_room") or tool_data.get("target_room")
        if _message and (_target_user or _target_room):
            tool_data["action"] = "talkrequest"
            _pl.setdefault("action", "send")
            if _message:
                _pl["message"] = _message
            if _target_user:
                _pl["target_user"] = _target_user
            if _target_room:
                _pl["target_room"] = _target_room
            tool_data["payload"] = _pl

    # Smart routing: separate tool-name (for endpoint lookup) from HA action (for payload)
    # The model emits several shapes:
    #   {"name": "LightControlRequest", "arguments": {"action": "turn_off"}}
    #   {"tool": "LightControlRequest", "action": "turn_off", "entity_id": "..."}
    #   {"name": "LightControlRequest", "arguments": {"state": "off"}}
    # We need: action = normalized tool name for routing, payload.action = HA action.
    # A garden tool's own "action" field (water, mist, ...) is a care verb, not a tool
    # name: route by the tool and keep every other field as its payload.
    _named = re.sub(r'[\s_]+', '', str(tool_data.get("tool") or tool_data.get("name") or "")).lower()
    if _named in _GARDEN_ACTIONS or _named in _GUARDIAN_READONLY_ACTIONS:
        _gp = tool_data.get("payload")
        if not isinstance(_gp, dict):
            _gp = {k: v for k, v in tool_data.items() if k not in ("tool", "name", "payload")}
        tool_data = {"action": _named, "payload": _gp}

    # When a discriminator names a known tool but action is a verb (e.g. TimerRequest+add),
    # promote the tool name to the routing action and keep the verb for payload dispatch.
    promote_tool_discriminator(
        tool_data,
        lambda n: (
            n in SINGLE_TURN_TOOL_ENDPOINTS
            or n == "controlplanerequest"
            or bool(studio_tools.tool_for(n))
            or n in _GARDEN_ACTIONS
            or n in _GUARDIAN_READONLY_ACTIONS
            or n.endswith("request")
        ),
    )

    _candidate = str(tool_data.get("action", "")).strip()
    _cand_norm = re.sub(r'[\s_]+', '', _candidate).lower()
    _is_ha_action = _cand_norm in ("turnon", "turnoff", "toggle", "play", "pause", "stop", "send", "messages", "list")

    _META_KEYS = {"action", "tool", "name", "@type", "type", "payload", "function", "id", "operation", "command"}

    if _is_ha_action:
        # action is an HA action; look for a tool/name/@type to route with
        for _k in ("tool", "name", "@type"):
            if _k in tool_data:
                _tn = tool_data.pop(_k)
                _tn_norm = re.sub(r'[\s_]+', '', str(_tn)).lower()
                if _tn_norm in SINGLE_TURN_TOOL_ENDPOINTS or _tn_norm == "controlplanerequest":
                    _pl = tool_data.get("payload", {})
                    if not isinstance(_pl, dict):
                        _pl = {}
                    _pl["action"] = _candidate
                    # Merge remaining top-level fields (entity_id, brightness, etc.) into payload
                    _routed, _fields = _routed_schema_fields({"action": _tn_norm})
                    for _fk, _fv in list(tool_data.items()):
                        if _keeps_field(_fk, _fv, _routed, _fields, _META_KEYS):
                            _pl.setdefault(_fk, _fv)
                    tool_data["payload"] = _pl
                    tool_data["action"] = _tn_norm
                    log.info(f"[_single_turn_inference] Remapped routing: {tool_data['action']} payload.action={_candidate}")
                    break
    else:
        # action is a tool name (routing key); ensure payload has valid HA action
        _is_tool_route = (
            _cand_norm in SINGLE_TURN_TOOL_ENDPOINTS
            or _cand_norm == "controlplanerequest"
            or bool(studio_tools.tool_for(_cand_norm))
            or _cand_norm in _GARDEN_ACTIONS
            or _cand_norm in _GUARDIAN_READONLY_ACTIONS
            or _cand_norm.endswith("request")
        )
        if _is_tool_route:
            _pl = tool_data.get("payload")
            if not isinstance(_pl, dict):
                _pl = {}
            _pl_action_norm = re.sub(r"[\s_]+", "", str(_pl.get("action", ""))).lower()
            if "action" in _pl and (
                _pl_action_norm in SINGLE_TURN_TOOL_ENDPOINTS
                or _pl_action_norm == "controlplanerequest"
                or _pl_action_norm.endswith("request")
            ):
                # payload.action is also a tool name, not an HA action; remove it
                _pl.pop("action")
            if "action" not in _pl:
                sub = _pl.get("sub_action") or _pl.get("device_action") or tool_data.get("sub_action") or tool_data.get("device_action")
                if sub:
                    _pl["action"] = sub
            # Merge any top-level fields (e.g. hoisted by _normalize_tool) into payload
            _routed, _fields = _routed_schema_fields(tool_data)
            for _fk, _fv in list(tool_data.items()):
                if _fk not in _pl and _keeps_field(_fk, _fv, _routed, _fields, _META_KEYS):
                    _pl[_fk] = _fv
            tool_data["payload"] = _pl

    # agent_loop._normalize_tool renames path/relative_path to file_path; give a
    # request that has no file_path its own name back (TTSRequest.relative_path).
    _pl = tool_data.get("payload")
    if isinstance(_pl, dict) and "file_path" in _pl:
        _routed, _fields = _routed_schema_fields(tool_data)
        if _fields and "file_path" not in _fields:
            for _pk in ("path", "relative_path"):
                if _pk in _fields and _pk not in _pl:
                    _pl[_pk] = _pl.pop("file_path")
                    break

    # Last normalization: tool/name -> action (only if action still unset)
    if "action" not in tool_data:
        if "tool" in tool_data:
            tool_data["action"] = tool_data.pop("tool")
        elif "name" in tool_data:
            tool_data["action"] = tool_data.pop("name")

    # Normalize hallucinated/shortened action names
    action_aliases = {
        "filewriterequest": "workspacefilewriterequest",
        "filereadrequest": "workspacefilereadrequest",
        "filepatchrequest": "workspacefilepatchrequest",
    }
    raw_action = tool_data.get("action", "").lower().strip()
    if raw_action in action_aliases:
        tool_data["action"] = action_aliases[raw_action]

    return tool_data


async def _execute_single_tool(action: str, tool_data: dict, query: str, creds: ResolvedCredentials, workspace_id: str | None = None) -> str:
    """Run one tool call, reusing a result this conversation already fetched while its
    declared freshness allows (``tool_cache``; live tools always go to the source)."""
    norm = re.sub(r"[\s_]+", "", action or "").lower()
    tool = _REGISTRY_NAMES.get(norm, action)
    payload = tool_data.get("payload", tool_data)
    try:
        result = await tool_cache.call(
            tool,
            dict(payload) if isinstance(payload, dict) else {},
            user=str(getattr(creds, "user", "") or ""),
            fetch=lambda: _run_single_tool(action, tool_data, query, creds, workspace_id=workspace_id),
        )
    except Exception:
        voice_outcomes.note_tool(tool, False)
        raise
    # Which tool, and whether it did the thing: counted for the admin page, never its arguments.
    voice_outcomes.note_tool(tool, not voice_outcomes.tool_failed(result))
    return result


async def _run_single_tool(action: str, tool_data: dict, query: str, creds: ResolvedCredentials, workspace_id: str | None = None) -> str:
    """Execute a single tool call and return the result string.

    ``workspace_id``, when the turn belongs to a workspace, overrides whatever
    workspace the model named or the query implied for workspace file tools.
    """
    # Normalize action: strip underscores/spaces, lowercase -> canonical form
    action = re.sub(r'[\s_]+', '', action).lower()

    # The Explorer subagent's firewall: a read-only turn may only observe. This
    # is enforced here, at the one place every single-turn tool passes through,
    # so a new tool cannot accidentally become available to it.
    if READ_ONLY_TURN.get():
        from services.gateway.harness_bridge import READ_ONLY_REFUSAL, is_read_only_action

        candidate = tool_data.get("payload", tool_data)
        if not is_read_only_action(action, candidate):
            log.info("[_run_single_tool] read-only turn refused %s", action)
            return READ_ONLY_REFUSAL

    # Role-based capability boundary: strictly enforced in code for every user/surface.
    from services.gateway import capability_policy as _cap_policy
    _perm_refusal = _cap_policy.check_tool_permission(
        action,
        is_admin=bool(getattr(creds, "is_admin", False)),
        surface=CURRENT_SURFACE.get(),
        speaker=CURRENT_SPEAKER.get() or str(getattr(creds, "user", "") or ""),
        workspace_id=workspace_id,
    )
    if _perm_refusal:
        log.info("[_run_single_tool] capability policy refused %s for non-admin user=%s", action, getattr(creds, "user", ""))
        return _perm_refusal

    # What the person's roles let them have done. Execution checks its own tools, on the final request.
    if action not in SINGLE_TURN_TOOL_ENDPOINTS or action in _TOOL_SERVICE_MAP:
        from services.common import task_permissions

        _task_refusal = task_permissions.refusal(
            getattr(creds, "user", ""), bool(getattr(creds, "is_admin", False)),
            getattr(creds, "permissions", None), task_permissions.task_of_assistant_tool(action),
        )
        if _task_refusal:
            log.info("[_run_single_tool] %s is not among the tasks of user=%s", action, getattr(creds, "user", ""))
            return _task_refusal

    settings = await get_all_settings()
    control_plane = _get(settings, "control_plane_url")

    if action in DELEGATION_ACTIONS:
        return await _run_delegation_tool(
            action, tool_data, creds, query=query, workspace_id=workspace_id
        )

    if action == "controlplanerequest":
        payload = tool_data.get("payload", tool_data)
        payload = payload if isinstance(payload, dict) else {}
        service_name = str(payload.get("service_name") or payload.get("service") or payload.get("container") or "").strip()
        sub_action = str(payload.get("sub_action") or payload.get("action") or "status").strip().lower()
        if sub_action == "controlplanerequest":
            sub_action = "status"
        if sub_action != "list" and not service_name:
            return "Error: service_name is required for ControlPlaneRequest (or use action='list' to list all containers)."
        try:
            from urllib.parse import quote as _quote

            from services.gateway.main import shared_http_client
            async with shared_http_client() as client:
                hdrs = {"X-Internal-Secret": INTERNAL_SECRET}
                timeout = aiohttp.ClientTimeout(total=30.0)
                if sub_action == "restart":
                    resp = await client.post(f"{control_plane}/api/restart/{_quote(service_name, safe='')}", headers=hdrs, timeout=timeout)
                elif sub_action == "logs":
                    tail = max(10, min(int(payload.get("tail") or 80), 200))
                    resp = await client.get(
                        f"{control_plane}/api/containers/{_quote(service_name, safe='')}/logs",
                        params={"tail": str(tail)},
                        headers=hdrs,
                        timeout=timeout,
                    )
                elif sub_action == "list":
                    resp = await client.get(f"{control_plane}/api/containers", headers=hdrs, timeout=timeout)
                else:
                    resp = await client.get(f"{control_plane}/api/status/{_quote(service_name, safe='')}", headers=hdrs, timeout=timeout)

                body = await resp.text()
                if resp.status == 200:
                    return f"Control Plane '{sub_action}'" + (f" on {service_name}" if service_name else "") + f":\n{_cap_tool_output(body, 6000)}"
                return f"Control Plane error {resp.status}: {body[:500]}"
        except Exception as e:
            log.error(f"Control Plane execution error: {e}")
            return f"Control Plane execution failed: {e}"

    elif studio_tools.tool_for(action):
        # The Workspace Studio runs in this process, as the turn's user, through
        # the same handlers as /api/studio/* (services/gateway/studio/tools.py).
        payload = tool_data.get("payload", tool_data)
        try:
            result = await studio_tools.call(
                action, payload if isinstance(payload, dict) else {},
                user=creds.user, workspace_id=workspace_id,
            )
        except studio_actions.StudioActionError as exc:
            return f"Sorry, I couldn't complete that action: {exc.detail} (HTTP {exc.status})"
        return studio_tools.summarize(action, result)

    elif action in _GARDEN_ACTIONS:
        return await _run_garden_tool(_GARDEN_ACTIONS[action], tool_data, creds)

    elif action in _GUARDIAN_READONLY_ACTIONS:
        return await _run_guardian_readonly_tool(_GUARDIAN_READONLY_ACTIONS[action], tool_data, creds)

    elif action in SINGLE_TURN_TOOL_ENDPOINTS:
        endpoint = SINGLE_TURN_TOOL_ENDPOINTS[action]
        svc_key = _TOOL_SERVICE_MAP.get(action, "execution_svc_url")
        if svc_key == GATEWAY_IN_PROCESS:
            raise RuntimeError(f"{action} is a gateway tool and must run in-process, not over HTTP")
        svc_base = _get(settings, svc_key)

        try:
            payload = tool_data.get("payload", tool_data)
            payload["user_context"] = creds.model_dump()

            if isinstance(payload, dict):
                restore_tool_sub_action(payload, tool_data, tool_names=SINGLE_TURN_TOOL_ENDPOINTS)

            if action == "storageindexrequest":
                payload = {
                    "provider": {
                        "kind": "nextcloud",
                        "settings": {
                            "url": creds.nextcloud_url,
                            "username": creds.nextcloud_user,
                            "password": creds.nextcloud_pass
                        }
                    },
                    "path": payload.get("path") or payload.get("relative_path") or payload.get("file_path") or "/",
                    "recursive": True,
                    "user_context": creds.model_dump()
                }

            if action == "contextsearchrequest":
                payload["user_id"] = creds.user or "default"
                # A search with no collection is not a search, it is a guess:
                # /rag/search defaults to nextcloud_files, so an under-specified
                # call quietly reports "no relevant context found" while the
                # material the caller wanted sits unread in another collection.
                # Observed live: the Librarian was handed Macduff passages in
                # its context, called this without a collection three times, and
                # answered "No relevant context found" about a book it was
                # already holding. So refuse, and say what to pass.
                if payload.get("collection_name"):
                    payload["collection_name"] = canonical_collection(str(payload["collection_name"]))
                # A few close hits, not a page of nearest ones: the model can ask again,
                # with other words or a larger k, if they do not answer the question.
                try:
                    _k = int(payload.get("k") or KNOWLEDGE_SEARCH_DEFAULT_K)
                except (TypeError, ValueError):
                    _k = KNOWLEDGE_SEARCH_DEFAULT_K
                payload["k"] = max(1, min(_k, KNOWLEDGE_SEARCH_MAX_K))
                payload.setdefault("min_similarity", RAG_SEARCH_MIN_SIMILARITY)
                if not str(payload.get("collection_name") or "").strip():
                    return (
                        "collection_name is required and was not supplied, so the "
                        "search was not run. /rag/search would default to "
                        "nextcloud_files and report no results regardless of what "
                        "was asked. Pass collection_name explicitly -- "
                        "calibre_files for the book library, nextcloud_files for "
                        "files, system_learnings for past lessons, home_devices for "
                        "the house, system_capabilities for tools, user_facts for "
                        "remembered user facts, conversation_memory for intercom "
                        "transcripts, mission_history for past Raven runs, "
                        "network_topology for Docker/LAN topology, or "
                        "telemetry_alerts for device alerts."
                    )

            if action == "talkrequest" and not payload.get("action"):
                if payload.get("message") or payload.get("text_to_voice"):
                    payload["action"] = "send"
                elif payload.get("token"):
                    payload["action"] = "messages"
                else:
                    payload["action"] = "list"

            if action == "announcementrequest" and not any(
                    payload.get(k) for k in ("entity_id", "device_name", "entity_ids", "rooms", "person", "everywhere")):
                # "announce to all devices / everywhere / the whole house": the whole-house form,
                # whatever case the model used and whether or not it wrote "the". Read from the
                # words the person said, not from a device-name guess that would pick one room.
                from services.execution.announce_targets import says_whole_house

                if says_whole_house(query):
                    payload["everywhere"] = True
                    log.info("[_execute_single_tool] Announcement for the whole house (%r)", query)
                else:
                    device_match = re.search(r"(?:on|to|via|at|using)\s+(?:the\s+)?([A-Z][A-Za-z\s]+?)(?:\s+(?:speaker|tv|device|display|chromecast|cast))", query)
                    device_name = device_match.group(1).strip() if device_match else _trailing_place(query)
                    if device_name and device_name.lower() in str(payload.get("message") or "").lower():
                        # "announce that the pizza is in the oven": the place is part of the message, not a target.
                        device_name = None
                    if device_name:
                        if not any(t in device_name.lower() for t in ["tv", "speaker", "display", "cast"]):
                            type_match = re.search(r"(speaker|tv|display|chromecast|cast)", query, re.IGNORECASE)
                            if type_match:
                                device_name += " " + type_match.group(1)
                        payload["device_name"] = device_name
                        log.info(f"[_execute_single_tool] Auto-resolved device_name='{device_name}' from query")

            if action == "mediaplayrequest":
                if not payload.get("query"):
                    m = re.search(r"(?:play|put on|listen to)\s+(?:podcast\s+)?['\"`]([^'\"`]+)['\"`]", query, re.IGNORECASE)
                    if m:
                        payload["query"] = m.group(1).strip()
                if "podcast" in query.lower() and not payload.get("media_type"):
                    payload["media_type"] = "podcast"
                if not payload.get("entity_id") and not payload.get("device_name"):
                    device_match = re.search(r"(?:on|to|via|at|using)\s+(?:the\s+)?([A-Za-z\s]+?)\s+\b(speaker|tv|device|display|chromecast|cast)\b", query, re.IGNORECASE)
                    if device_match:
                        device_base = device_match.group(1).strip().title()
                        device_type = device_match.group(2).strip().title()
                        payload["device_name"] = f"{device_base} {device_type}"
                    elif place := _trailing_place(query):
                        payload["device_name"] = place.title()

            if action == "noterequest" and not payload.get("action"):
                if payload.get("content") or payload.get("title"):
                    payload["action"] = "create"
                else:
                    payload["action"] = "list"

            if action == "locationrequest":
                # Fill only what the model left out (it may have chosen better).
                # A model naming the ends of a journey "destination" and "from"
                # is the commonest shape, and those keys used to be dropped, so
                # "how long to the auction" became "where is Alex".
                if not payload.get("to") and payload.get("destination"):
                    payload["to"] = payload["destination"]
                payload.pop("destination", None)
                if not payload.get("origin"):
                    payload["origin"] = payload.get("from") or payload.get("from_place")
                payload.pop("from", None)
                payload.pop("from_place", None)
                if not payload.get("mode"):
                    payload["mode"] = payload.get("travel_mode")
                payload.pop("travel_mode", None)
                parsed = parse_location_query(query, creds.user)
                if not payload.get("user") and not payload.get("person"):
                    payload["user"] = parsed["user"]
                if not payload.get("detail"):
                    payload["detail"] = parsed["detail"]
                if not payload.get("to"):
                    payload["to"] = parsed["to"]
                if not payload.get("origin"):
                    payload["origin"] = parsed["origin"]
                if not payload.get("mode"):
                    payload["mode"] = parsed["mode"]
                # An origin or a destination named without a detail is a
                # journey: the person asked how long, not where somebody is.
                if not payload.get("detail") and (payload.get("to") or payload.get("origin")):
                    payload["detail"] = "eta"
                # Only now, when no destination was named anywhere, is the
                # old "home" default the right guess.
                if payload.get("detail") == "eta" and not payload.get("to"):
                    payload["to"] = "home"

            _ws_file_actions = {
                "workspacefilereadrequest",
                "workspacefilewriterequest",
                "workspacefilepatchrequest",
                "workspacesearchrequest",
                "workspaceshellrequest",
                "workspacelintrequest",
            }
            if workspace_id and action != "workspacecreaterequest":
                # A workspace turn acts on that workspace, whatever the model
                # named: transcription, OCR, TTS output and git all land there.
                # (Creating a workspace reads workspace_id as the NEW id.)
                payload["workspace_id"] = workspace_id
            elif action in _ws_file_actions:
                if not payload.get("workspace_id"):
                    try:
                        from services.gateway.main import shared_http_client
                        async with shared_http_client() as ws_client:
                            ws_url = f"{_get(settings, 'workspace_runtime_svc_url')}/workspaces"
                            resp = await ws_client.get(
                                ws_url,
                                params={"rag_user": creds.user},
                                headers={"X-Internal-Secret": INTERNAL_SECRET},
                                timeout=aiohttp.ClientTimeout(total=5.0),
                            )
                            if resp.status == 200:
                                ws_list = (await resp.json()).get("workspaces", [])
                                for w in ws_list:
                                    wid = w.get("id", "")
                                    wdisp = (w.get("display_name") or "").lower()
                                    if (wid and wid in query.lower()) or (wdisp and wdisp in query.lower()):
                                        payload["workspace_id"] = wid
                                        break
                                if not payload.get("workspace_id") and ws_list:
                                    user_ws = next((w for w in ws_list if w.get("scope") == "user"), ws_list[0])
                                    payload["workspace_id"] = user_ws.get("id")
                    except Exception as ex:
                        log.debug(f"Failed to auto-resolve workspace_id: {ex}")
                elif payload.get("workspace_id"):
                    payload["workspace_id"] = re.sub(r"[^a-zA-Z0-9_\-]+", "-", str(payload["workspace_id"]).strip().lower()).strip("-")

            if action == "workspacecreaterequest":
                payload.pop("user_context", None)
                _wid = payload.get("id") or payload.get("workspace_id")
                _display = (
                    payload.get("display_name")
                    or payload.get("name")
                    or payload.get("displayName")
                    or str(_wid or "")
                )
                if not _wid:
                    _wid = _display
                if _wid:
                    _slug = re.sub(r"[^a-zA-Z0-9_\-]+", "-", str(_wid).strip().lower()).strip("-")
                    if _slug:
                        _wid = _slug
                if not _wid:
                    _wid = uuid.uuid4().hex[:16]
                payload = {
                    "id": str(_wid),
                    "display_name": str(_display) if _display else str(_wid),
                    "scope": payload.get("scope") or "user",
                    "owner_user": creds.user,
                    "description": payload.get("description") or "",
                    "is_default": False,
                }

            from services.gateway.main import shared_http_client
            async with shared_http_client() as client:
                resp = await client.post(f"{svc_base}{endpoint}", json=payload, headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=_SLOW_TOOL_TIMEOUTS.get(action, 60.0)))
                if resp.status == 200:
                    result = await resp.json()
                    if action == "workspacecreaterequest":
                        ws_id = result.get("id")
                        ws_name = result.get("display_name", ws_id)
                        return f"Created workspace environment '{ws_name}' (id: `{ws_id}`) successfully."
                    if action == "workspacefilereadrequest":
                        detail = result.get("detail") or {}
                        content = _cap_tool_output(str(detail.get("content", "")))
                        return f"File content of '{payload.get('path', '')}':\n\n{content}"
                    if action == "workspacesearchrequest" and result.get("status") != "FAILURE":
                        return _format_workspace_search(result)
                    if action == "noterequest":
                        detail = result.get("detail") or {}
                        if "notes" in detail:
                            notes_list = detail["notes"]
                            lines = [f"- {n.get('title', 'Untitled')}: {n.get('content', '')[:100]}" for n in notes_list]
                            return "Notes:\n" + "\n".join(lines) if lines else "No notes found."
                        if "content" in detail:
                            return f"Note '{detail.get('title', '')}':\n{detail['content']}"
                    if action == "ravenmissionrequest":
                        mid = result.get("id")
                        mtitle = result.get("title", f"Mission #{mid}")
                        return f"Raven mission #{mid} ('{mtitle}') queued successfully."
                    if action == "executionlogrequest":
                        detail = result.get("detail") or {}
                        logs = str(detail.get("logs", ""))
                        if logs:
                            return _cap_tool_output(f"{result.get('message', '')}\n\n```\n{logs}\n```")
                    if action == "contextsearchrequest":
                        return _format_context_search(result, payload)
                    if action == "entitysearchrequest":
                        detail = result.get("detail", {})
                        entities = detail.get("entities") or result.get("entities") or []
                        if not entities:
                            return result.get("message", "No matching entities found.")
                        lines = [f"- {e.get('name', e.get('entity_id', ''))} ({e.get('entity_id', '')}): {e.get('state', '')}" for e in entities[:10]]
                        return f"Found {len(entities)} matching entities:\n" + "\n".join(lines)
                    if action == "haconfigrequest":
                        detail = result.get("detail", {})
                        if detail:
                            rendered = f"{result.get('message', '')}\n\nDetail:\n{json.dumps(detail, indent=2)}"
                            return _cap_tool_output(rendered)
                        return result.get("message", "Action completed successfully.")
                    if action == "calendarrequest" and result.get("status") != "FAILURE":
                        return _format_calendar_result(result)
                    msg = result.get("message", "Action completed successfully.")
                    status = result.get("status", "SUCCESS")
                    if status == "FAILURE":
                        return f"Sorry, I couldn't complete that action: {msg}"
                    if workspace_id and result.get("detail"):
                        # In a workspace the result IS the work (a transcript, the
                        # OCR text, the voices available); a bare "Transcribed x"
                        # leaves the model nothing to answer with.
                        return f"{msg}\n\nDetail:\n{_compact_detail(result['detail'])}"
                    return msg
                else:
                    err_body = await resp.text()
                    log.warning(f"[_execute_single_tool] HTTP {resp.status} from {endpoint}: {err_body[:300]}")
                    try:
                        err_json = json.loads(err_body)
                        detail = err_json.get("detail", {})
                        err_msg = (detail.get("message") or detail.get("error") or err_body) if isinstance(detail, dict) else (str(detail) or err_body)
                        return f"Sorry, I couldn't complete that action: {err_msg}"
                    except Exception:
                        return f"Sorry, I couldn't complete that action. The service returned an error (HTTP {resp.status})."
        except Exception as e:
            log.error(f"Single-turn tool execution error: {e}")
            return f"Sorry, I encountered an error while trying to perform that action: {e}"
    else:
        log.warning(f"[_execute_single_tool] Unsupported tool for single-turn: {action}")
        return f"I don't have a handler for the '{action}' action yet. Could you try rephrasing, or let me know what you'd like me to do?"

class InferenceUnavailable(RuntimeError):
    """The model server could not take the turn.

    Raised rather than returned as a sentence, because a caller that ships the
    sentence in an ``answer`` field reports a failure as a success: the
    workspace composer showed "I encountered an error while trying to generate a
    response" with HTTP 200 and a success toast, so the only visible symptom was
    that the chat never worked. The queued chat path raises it too now: the
    worker fails the job with a plain sentence and an error id (the detail stays
    in the log), and the voice assistant speaks that sentence.
    """


class LocalAIOffline(InferenceUnavailable):
    """The local AI is known to be offline (``local_ai.LLM``'s breaker is open).

    ``str()`` is the plain sentence for a person, never the socket error;
    ``error_id`` names the one log line that has the detail.
    """

    def __init__(self, cause: BackendUnavailable):
        self.cause = cause
        self.error_id = cause.error_id
        self.backend = cause.backend
        self.message = cause.message
        super().__init__(cause.message)
        self.__cause__ = cause


def _is_capacity_refusal(error: Exception) -> bool:
    """True when the model server said it has no room, not that it failed.

    A queue timeout means the server held the request for its whole queue
    window. Retrying that three times multiplies both the load on a server that
    is already full and the caller's wait: the observed turn took over seven
    minutes and returned nothing but the timeout it already knew about.
    """
    text = str(error).lower()
    return (
        "queue_timeout" in text
        or "no slots available" in text
        or "no llama-server slots" in text
        or "benchmark_busy" in text
        or "running a benchmark" in text
    )


_SECRET_INPUT_KEYS = ("pass", "token", "secret", "api_key", "apikey", "credential")


def _public_tool_input(tool_data: dict) -> dict:
    """A tool call's arguments as safe to show in a transcript.

    The payload carries the caller's resolved credentials (user_context) and
    may carry a password a tool was given; neither belongs in a chat log.
    """
    payload = tool_data.get("payload", tool_data)
    if not isinstance(payload, dict):
        return {}
    return {
        k: v for k, v in payload.items()
        if k not in ("user_context", "action", "tool") and not any(s in k.lower() for s in _SECRET_INPUT_KEYS)
    }


def _tool_preamble(raw: str) -> str:
    """The prose a model wrote around a tool call, without the call itself."""
    from services.gateway.llm_providers import strip_thinking_blocks

    text = re.sub(r"```(?:json)?\s*\{.*?\}\s*```", "", raw or "", flags=re.DOTALL)
    text = re.sub(r"\{[^{}]*\}", "", text)
    return strip_thinking_blocks(text).strip()


_CLOSING_TURN_INSTRUCTION = (
    "Answer the user now in plain sentences, using everything the tool results above "
    "showed. Say what you found and what you did. If the request is not finished, "
    "say so plainly, say what is still needed, and name the exact files or details "
    "involved. Do not output JSON or a tool call."
)


async def _closing_turn(
    messages: list[dict[str, str]],
    model: str,
    options: dict[str, Any],
    chunk_callback: Callable[[str], Awaitable[None]] | None,
    last_tool_result: str,
) -> str:
    """Ask the model for a final answer once the tool budget is spent."""
    from services.gateway.agent_loop import extract_action_json
    from services.gateway.llm_providers import strip_thinking_blocks

    closing = [*messages, {"role": "user", "content": _CLOSING_TURN_INSTRUCTION}]
    try:
        data = await call_ollama(
            {"model": model, "messages": closing, "options": options, "chunk_callback": chunk_callback},
            use_chat=True,
        )
        raw = data.get("message", {}).get("content", "")
        # "Let me search once more: {tool call}" is another step, not an answer.
        answer = "" if extract_action_json(raw) else strip_thinking_blocks(strip_json_from_response(raw)).strip()
    except BackendUnavailable as exc:
        raise LocalAIOffline(exc) from exc
    except Exception as exc:
        if _is_capacity_refusal(exc):
            raise InferenceUnavailable(str(exc)) from exc
        log.warning(f"[_single_turn_inference] closing turn failed: {exc}")
        answer = ""
    if answer:
        return answer
    # The model would not conclude. Say so, rather than presenting a tool's
    # status line as though it were the answer.
    return (
        "I ran out of steps before I could finish this. The last thing I did "
        f"reported: {last_tool_result.strip()[:500]}"
    )


def _speaker_line(creds: ResolvedCredentials | None) -> str:
    """Who is asking, for the model: a person, or the household, the default user.

    A request is answered as the speaker recognised by voice, else the person the device is
    assigned to, else the household. The household is a user like any other: an ordinary
    request (play, turn on, what's the weather) is done for it without asking anyone's name.
    Told only "not identified", the model answered a play request with "I couldn't identify
    your voice from this device. Could you tell me your name?" (2026-11-24). Told nothing, it
    answered "Who am I?" with an invented name ("You're Alex").
    """
    user = (getattr(creds, "user", "") or "").strip()
    if not user or user == "household":
        return ("Speaker: the household (the default user: a shared device such as a voice satellite or "
                "kiosk, and the voice was not recognised). Do what is asked as the household; never ask "
                "who is speaking or for a name to play, control or answer anything. Only if they ask who "
                "they are, say you could not tell from their voice. Never guess or invent a name. Never "
                "ask for their name and never claim you can remember their name from conversation: names "
                "spoken on a shared speaker are never saved as personal facts. If they ask who you think "
                "they are, why you did not recognise them, or ask you to remember them, tell them they can "
                "teach you their voice right here by saying 'learn my voice, I'm <name>' (or enrol in the "
                "Jarvis app under Identity > Vocal Signature).")
    how = " (recognised by their voice)" if getattr(creds, "identified_by", None) == "voice" else ""
    return f"Speaker: {user}{how}."


_PERSONA_WARNED = False


def _assistant_persona(user_persona: str | None = None) -> str:
    """Load an explicit user/parent-selected persona, or fall back to the household default."""
    global _PERSONA_WARNED
    if user_persona:
        try:
            return load_prompt_sync(f"persona_{user_persona}").strip()
        except ValueError:
            pass
    try:
        return load_prompt_sync(PROMPT_ASSISTANT_PERSONA).strip()
    except ValueError:
        if not _PERSONA_WARNED:
            _PERSONA_WARNED = True
            log.warning("[_single_turn_inference] setting %r is missing or empty; answering without the persona",
                        PROMPT_ASSISTANT_PERSONA)
        return ""


def _reading_level_instruction(reading_level: str | None) -> str:
    """Return a short style instruction for vocabulary and sentence complexity based on reading level.

    Only used when a parent has explicitly set a reading level for a child/teen.
    Never tells the model to refuse, restrict, warn about, or redirect any topic.
    """
    if not reading_level:
        return ""
    instructions = {
        "child": "Use simple words and short sentences. Keep explanations brief and concrete.",
        "teen": "Use clear, accessible language. Favor shorter sentences and everyday vocabulary.",
        "adult": "Use full adult vocabulary and sentence complexity.",
    }
    return instructions.get(reading_level, "")


def _wrap_streaming_sanitizer(chunk_callback: Any):
    """Wrap an async chunk callback with StreamingProseSanitizer.

    Returns ``(wrapped_callback, flush_callback)``. ``flush_callback`` is an
    async callable that flushes any held tail from the sanitizer and emits it
    to the upstream callback in the same shape (dict vs str) seen during the
    stream.
    """
    sanitizer = StreamingProseSanitizer()
    saw_dict = False

    async def _wrapped(chunk: Any) -> None:
        nonlocal saw_dict
        if isinstance(chunk, dict):
            if chunk.get("type") in (None, "content") and isinstance(chunk.get("text"), str):
                saw_dict = True
                cleaned = sanitizer.feed(chunk["text"])
                if cleaned:
                    await chunk_callback({**chunk, "text": cleaned})
                return
            await chunk_callback(chunk)
            return
        text = str(chunk or "")
        if text.startswith('{"type":'):
            await chunk_callback(text)
            return
        cleaned = sanitizer.feed(text)
        if cleaned:
            await chunk_callback(cleaned)

    async def _flush() -> None:
        tail = sanitizer.flush()
        if not tail:
            return
        if saw_dict:
            await chunk_callback({"type": "content", "text": tail})
        else:
            await chunk_callback(tail)

    return _wrapped, _flush


async def _single_turn_inference(query: str, model: str, system_prompt: str, rag_context: str, history: list[dict[str, str]], creds: ResolvedCredentials, chunk_callback: Callable[[str], Awaitable[None]] | None = None, show_thinking: bool = False, grounded: bool = False, workspace_id: str | None = None, workspace_context: str = "", event_callback: Callable[[dict], Awaitable[None]] | None = None, turn_note: str = "", speech_stream: bool = False, context_sections: dict[str, int] | None = None, budget_path: str = "chat", priority: int | None = None, persona: bool = False, book_chapter: str = "", harness: str = "satellite", read_only: bool = False, max_turns: int | None = None, reasoning_effort: float | str | None = None, queue_timeout: float | None = None, speaker: str = "", surface: str = "", source: str = "", complete_text: bool = False) -> str:
    """Answer ``query`` in at most MAX_TURNS tool calls plus one closing turn.

    ``book_chapter`` is a chapter the gateway read for this question
    (``_prefetch_named_chapter``), or the note that it could not: it travels with the
    question, after the retrieved context and outside its size cap.

    The system message carries the knowledge map (``knowledge_map``): where every
    kind of information lives and the tool that fetches it, since only a small,
    intent-routed pre-fetch travels with the question. ``context_sections`` is that
    pre-fetch's size by collection, for the prompt-size record (``prompt_budget``,
    under ``budget_path``).

    ``speech_stream`` (a voice satellite) sends ``chunk_callback`` only whole sentences that are safe
    to say before the answer is finished (``speech_stream.SpeechGate``), never raw model words.

    ``complete_text``: the caller sent the whole text the answer rests on, so only the
    reading tools are offered (``_reading_tool_guide``).

    ``event_callback`` receives the turn as it happens, in the part shapes a
    session transcript stores (OpenCode's message parts): ``step``,
    ``thinking`` and ``text`` deltas, ``tool_call`` and ``tool_result``. With it
    every step streams; without it nothing about the old behaviour changes.

    ``workspace_id`` pins every workspace tool call to the workspace the user is
    asking from; without it the executor guesses from the wording of the query.
    ``workspace_context`` (that workspace's file listing) is shown to the model
    so it can name files instead of searching their contents for them.

    The tool budget defaults to ``DEFAULT_SINGLE_TURN_TURNS``, or to
    ``WORKSPACE_QUICK_PASS_TURNS`` when the turn belongs to the workspace harness
    (a chat / ask quick pass), which may spend that many rounds on reads plus one
    write before concluding. Read-only delegation caps at ``SINGLE_TURN_MAX_TURNS``
    however much it asks for; an explicit ``max_turns`` is honoured up to
    ``WORKSPACE_QUICK_PASS_MAX_TURNS`` for workspace turns and
    ``SINGLE_TURN_MAX_TURNS`` elsewhere.
    """
    if len(rag_context) > MAX_RAG_CONTEXT_CHARS:
        log.warning(
            "[_single_turn_inference] RAG context %s chars exceeds %s; truncating",
            len(rag_context),
            MAX_RAG_CONTEXT_CHARS,
        )
    rag_context = _truncate_rag_context(rag_context)
    # Self-Improvement Memory: shared System SIM + only this caller's User SIM.
    # The block is inserted into the per-request question below, NEVER into the
    # static system message or the single-turn tool guide, so alpaca's cached
    # KV prefix stays warm across every voice/chat turn.
    sim_items: list[dict] = []
    sim_block = ""
    try:
        from services.gateway.trainer import sim as sim_mem

        sim_block, sim_items = await sim_mem.context_for_turn(
            user_id=str(getattr(creds, "user", "") or "default"),
            harness=harness,
            query=query,
            model=model,
            is_admin=bool(getattr(creds, "is_admin", False)),
        )
    except Exception as exc:  # SIM can never fail a turn
        log.debug("[_single_turn_inference] SIM query skipped: %s", exc)
    caller = str(getattr(creds, "user", "") or "")
    long_term_memory = ""
    if harness == "satellite":
        # Chat/Voice: an explicit "no, I meant ..." is this person's own lesson,
        # so it is written to User SIM only (record_user_correction rejects
        # anonymous/household callers).
        try:
            from services.gateway.trainer import sim as sim_mem

            await sim_mem.record_user_correction(
                user_id=caller,
                harness=harness,
                query=query,
                history=history,
                model=model,
            )
        except Exception as exc:
            log.debug("[_single_turn_inference] User correction skipped: %s", exc)
        # Recalled facts are per-request context, never part of the cached
        # system prefix. Anonymous/household callers have no personal memory.
        if is_personal_user(caller):
            try:
                long_term_memory = await get_long_term_memory(caller, query)
            except Exception as exc:
                log.debug("[_single_turn_inference] Long-term memory skipped: %s", exc)
    now = datetime.now().strftime("%A, %B %d, %Y at %I:%M %p %Z")
    single_turn_guide = hub_tool_guide(load_prompt_sync(PROMPT_SINGLE_TURN_TOOL_GUIDE))
    if grounded:
        narrow = _reading_tool_guide if complete_text else _grounded_tool_guide
        single_turn_guide = narrow(single_turn_guide)
        log.info("[_single_turn_inference] grounded turn: retrieval tools omitted from the tool guide")
    # The system message is the same for every question (the persona and the tool
    # guide, ~3,500 tokens), and everything that changes (the time, who is speaking,
    # the voice satellite's note, the retrieved context) travels with the question.
    # The model server keeps a checkpoint of that fixed start warm (alpaca-proxy's
    # prompt keeper), so a new question reads only its own part: with the time and
    # the context inside the system message, every voice question re-read the whole
    # guide (about 27 s on the household's card).
    # Where everything else lives, and the tool that fetches it. Built from the registry
    # for this configuration and role, so it is the same text every time. A grounded
    # turn is answered from the passages it was given and is offered no retrieval.
    kmap = "" if grounded else knowledge_map_for(
        "single_turn", is_admin=bool(getattr(creds, "is_admin", False)), guide=single_turn_guide
    )
    system = f"{system_prompt.strip()}\n\nSystem Capability Context:\n{single_turn_guide}"
    if kmap:
        system += f"\n\n{kmap}"
    # The live file tree/sizes change whenever a file is edited or the workspace
    # is switched. Keeping them out of `system` preserves the static KV prefix
    # across every workspace turn; they ride with this request instead.
    ws_text = workspace_context.strip()
    ws_chars = len(ws_text)
    if persona:
        # Last on purpose: at the top of a ~20K-character system message the model
        # followed the tool guide and ignored the character ("I don't have a favorite
        # color"). Same text for every question, so the cached prefix still holds.
        user_persona = getattr(creds, "persona", None)
        persona_text = _assistant_persona(user_persona)
        if persona_text:
            system += f"\n\n{persona_text}"
        # Reading level style instruction (vocabulary and sentence complexity only).
        # Added when a parent has explicitly set a reading level for a child/teen.
        # Never tells the model to refuse, restrict, warn about, or redirect any topic.
        reading_level = getattr(creds, "reading_level", None)
        rl_text = _reading_level_instruction(reading_level)
        if rl_text:
            system += f"\n\n{rl_text}"
    from services.gateway.capability_policy import build_capability_context, infer_surface
    resolved_surface = surface or infer_surface(
        None,
        creds,
        is_voice=(budget_path == "voice"),
        workspace_id=workspace_id,
        harness=harness,
    )
    cap_context = build_capability_context(
        speaker=(speaker or str(getattr(creds, "user", "") or "")).strip(),
        is_admin=bool(getattr(creds, "is_admin", False)),
        family_role=str(getattr(creds, "family_role", "") or ""),
        surface=resolved_surface,
        workspace_id=workspace_id,
        permissions=getattr(creds, "permissions", None),
    )
    context_parts = [f"Current Date/Time: {now}", _speaker_line(creds), cap_context]
    if str(model or "").strip():
        context_parts.append(f"Active LLM Model: {str(model).strip()}")
    if turn_note.strip():
        context_parts.append(turn_note.strip())
    # An earlier refusal in the history ("Voice can't control the den TV") must not be copied as this
    # turn's answer: the person may have turned voice control on since (device_claims.retry_note).
    # With the question, not in the system message, so the warm cached prefix still holds.
    retry = retry_note(history)
    if retry:
        context_parts.append(retry)
    context_parts.append(f"Retrieved Context:\n{rag_context}")
    if sim_block:
        context_parts.append(
            "Self-Improvement Memory (shared System + your own User lessons; use only "
            f"when relevant to this question):\n{sim_block}"
        )
    if long_term_memory:
        context_parts.append(
            "Long-term memory about this user (use only when relevant):\n"
            f"{long_term_memory[:MAX_LONG_TERM_MEMORY_CHARS]}"
        )
    if book_chapter.strip():
        context_parts.append(book_chapter.strip())
    if ws_text:
        context_parts.append(
            f"Workspace:\n{ws_text}\n"
            "This turn is a quick pass: its tool budget covers reads plus a single "
            "write within one task. A long job -- transcribing audio or video, "
            "converting media, a multi-step build -- cannot finish here: say so "
            "plainly, name the file it would use, and suggest sending it to Raven as "
            "a mission, passing along what this turn already fetched."
        )
    question = "[Context for this question]\n" + "\n\n".join(context_parts) + f"\n\n[Question]\n{query}"
    log.info(f"[_single_turn_inference] RAG context length: {len(rag_context)} chars")
    if rag_context:
        log.info(f"[_single_turn_inference] RAG context preview: {rag_context[:300]}")
    history = _fit_history(history)
    messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": question}]

    prefetch = dict(context_sections or {})
    if not prefetch and rag_context:
        prefetch = {"retrieved": len(rag_context)}
    budget = prompt_budget.record(
        budget_path,
        {
            # The four fixed parts add up to the system message exactly (separators in "system").
            "system": len(system) - len(single_turn_guide) - len(kmap),
            "tool_guide": len(single_turn_guide),
            "knowledge_map": len(kmap),
            "workspace": ws_chars,
            "history": _history_chars(history),
            "question": len(question) - len(rag_context) - len(book_chapter.strip()) - len(sim_block or "") - ws_chars,
            "sim_block": len(sim_block or ""),
            **prefetch,
        },
        model=model,
    )

    log.info(f"[_single_turn_inference] Executing for model {model}")

    from services.gateway.messaging import BIBLE_SOURCE, PRIORITY_CRITICAL, PRIORITY_HIGH, PRIORITY_NORMAL

    effective_priority = priority if priority is not None else (PRIORITY_HIGH if budget_path == "voice" else PRIORITY_NORMAL)
    if effective_priority >= PRIORITY_CRITICAL:
        req_source = "shared-llm/emergency"
    elif source == BIBLE_SOURCE and budget_path != "voice":
        # Its own name at the model server: behind the voice assistant, ahead of other chats.
        req_source = BIBLE_SOURCE
    elif budget_path == "voice" or effective_priority >= PRIORITY_HIGH:
        req_source = "voice/assistant"
    else:
        req_source = "shared-llm/app"
    effort = reff.for_harness(
        harness,
        budget_path=budget_path,
        speech_stream=speech_stream,
        read_only=read_only,
        explicit=reasoning_effort,
    )
    options = {
        "temperature": 0.0,
        "num_predict": 2048,
        "show_thinking": show_thinking,
        # The provider uses these (the same values for_harness receives) to
        # decide whether this harness may reason. They are popped before the
        # backend request, so this adds nothing to the model payload.
        "harness": harness,
        "budget_path": budget_path,
        "speech_stream": bool(speech_stream),
        "priority": effective_priority,
        "request_source": req_source,
        # Constant for this harness's whole conversation, so alpaca's KV prefix
        # stays warm across turns; OllamaProvider moves it into
        # chat_template_kwargs before the request leaves the gateway.
        "reasoning_effort": effort,
    }
    if queue_timeout is not None:
        # The provider forwards this to Alpaca instead of failing fast when
        # the slot probe says every slot is busy.
        options["queue_timeout"] = queue_timeout
    elif event_callback:
        # Somebody watches this turn: it waits in Alpaca's line and says so (turn_wait).
        options["queue_timeout"] = turn_wait.WAIT_LIMIT_S

    def _step_stream(step: int | str):
        """Forward a step's thinking and text deltas as events."""
        async def forward(chunk):
            if not isinstance(chunk, dict) or not chunk.get("text"):
                return
            if chunk.get("type") == "thinking" and not show_thinking:
                return
            if chunk.get("type") in ("thinking", "content"):
                await event_callback({"type": "thinking" if chunk["type"] == "thinking" else "text", "text": chunk["text"], "step": step})
        return forward

    MAX_INFERENCE_RETRIES = 3
    # The turn budget: the Explorer subagent caps its read-only delegation at
    # SINGLE_TURN_MAX_TURNS however much it asks for, while a workspace turn keeps
    # the quick-pass budget (see WORKSPACE_QUICK_PASS_TURNS).
    default_turns = WORKSPACE_QUICK_PASS_TURNS if harness == "workspace" else DEFAULT_SINGLE_TURN_TURNS
    ceiling = WORKSPACE_QUICK_PASS_MAX_TURNS if harness == "workspace" else SINGLE_TURN_MAX_TURNS
    MAX_TURNS = max(1, min(int(max_turns) if max_turns else default_turns, ceiling))

    from services.gateway.agent_loop import extract_action_json

    #: Every device tool run in this turn, with its result: what an answer may claim (device_claims).
    device_runs: list[tuple[str, str]] = []
    #: Tools called in this turn, and whether an answer claiming an action with none was sent back once.
    tools_called = 0
    nudged = False
    #: A tool error that has not yet been followed by a successful retry; when a
    #: later call succeeds, the correction is the reusable part. The third item
    #: is the rejected call's payload so the lesson can name the argument diff.
    pending_tool_error: tuple[str, str, Any] | None = None

    def _reply_is_failure(result_text: str) -> bool:
        """A real failure signal, not the word "error" inside prose.

        "Fixed the failing test" is a success; an unrecovered tool error, an
        empty reply, or a reply that opens with an error is not.
        """
        try:
            from services.gateway.trainer import sim as sim_mem

            return not str(result_text or "").strip() or sim_mem.looks_like_tool_error(result_text)
        except Exception:
            return not str(result_text or "").strip()

    async def _record_sim_result(result_text: str, *, success: bool) -> None:
        if not sim_items:
            return
        try:
            from services.gateway.trainer import sim as sim_mem

            await sim_mem.record_injected_outcomes(
                sim_items,
                success=success,
                model=model,
                harness=harness,
                observed_outcome=(str(result_text or "")[:300] or "the turn completed"),
            )
        except Exception as exc:
            log.debug("[_single_turn_inference] SIM outcome skipped: %s", exc)

    async def _record_tool_recovery(
        action_name: str, error_text: str, failed_args: Any = None, working_args: Any = None
    ) -> None:
        try:
            from services.gateway.trainer import sim as sim_mem

            await sim_mem.record_tool_recovery(
                user_id=str(getattr(creds, "user", "") or "default"),
                harness=harness,
                action=action_name,
                error=error_text,
                model=model,
                query=query,
                failed_args=failed_args,
                working_args=working_args,
            )
        except Exception as exc:
            log.debug("[_single_turn_inference] SIM tool recovery skipped: %s", exc)
    gate = None
    if speech_stream and chunk_callback and not event_callback:
        from services.gateway.speech_stream import SpeechGate

        gate = SpeechGate(chunk_callback, query)
    prose_gate: _ProseStreamGate | None = None

    # Live chat streaming (web/mobile/tablet/OpenWebUI) must never flash an
    # em/en dash mid-reply: every outgoing text chunk passes through a stateful
    # sanitizer that tracks code fences and inline code across token boundaries
    # and rewrites dashes in prose only. Speech keeps SpeechGate's whole-sentence
    # path untouched. The sanitizer holds a small ambiguous tail, so every return
    # path below flushes it before the answer finishes.
    _flush_cb = None
    if chunk_callback is not None and not speech_stream:
        chunk_callback, _flush_cb = _wrap_streaming_sanitizer(chunk_callback)

    async def _flush_sanitizer() -> None:
        if _flush_cb is not None:
            await _flush_cb()

    for turn in range(MAX_TURNS):
        log.info(f"[_single_turn_inference] Turn {turn + 1}/{MAX_TURNS}")
        ans = ""
        if event_callback:
            await event_callback({"type": "step", "n": turn + 1})

        # In single-turn mode, do not stream intermediate tool emission (Turn 1) live
        # because the user/voice-assistant should never hear raw JSON tool calls.
        # Turn 0 prose, however, streams live behind a small prefix gate: ordinary
        # answers appear as they are written, while a reply that opens with JSON is
        # held until the turn is parsed. SpeechGate still owns speech_stream.
        if turn == 0:
            if gate is None and chunk_callback:
                prose_gate = _ProseStreamGate(chunk_callback)
                if show_thinking:
                    async def turn_callback(chunk, _pg=prose_gate):
                        if (isinstance(chunk, dict) and chunk.get("type") == "thinking") or (
                            isinstance(chunk, str) and chunk.startswith('{"type": "thinking"')
                        ):
                            await chunk_callback(chunk)
                        else:
                            await _pg.feed(chunk)
                else:
                    turn_callback = prose_gate.feed
            elif show_thinking and chunk_callback:
                async def turn_callback(chunk):
                    if (isinstance(chunk, dict) and chunk.get("type") == "thinking") or (isinstance(chunk, str) and chunk.startswith('{"type": "thinking"')):
                        await chunk_callback(chunk)
            else:
                turn_callback = None
        else:
            turn_callback = chunk_callback
        if event_callback:
            turn_callback = _step_stream(turn + 1)
        if gate is not None:
            turn_callback = gate.feed

        for retry_count in range(MAX_INFERENCE_RETRIES):
            if gate is not None:
                await gate.begin_turn()
            try:
                async def ask(on_chunk):
                    return await call_ollama(
                        {
                            "model": model,
                            "messages": messages,
                            "options": options,
                            "chunk_callback": on_chunk,
                        },
                        use_chat=True,
                    )

                if event_callback:
                    data = await turn_wait.wait_in_line(
                        ask, emit=event_callback, model=model, on_chunk=turn_callback, refused=_is_capacity_refusal,
                    )
                else:
                    data = await ask(turn_callback)
                ans = data.get("message", {}).get("content", "")
                if gate is not None:
                    await gate.end_call()
                break
            except BackendUnavailable as e:
                # The local AI cannot be reached (its breaker is open, or this call
                # just opened it). Retrying in 5 and 10 s against a machine that is
                # off is what made an offline answer take 37 s.
                raise LocalAIOffline(e) from e
            except Exception as e:
                log.warning(f"[_single_turn_inference] Inference attempt {retry_count + 1} failed: {e}")
                if _is_capacity_refusal(e):
                    log.error(
                        "[_single_turn_inference] The model server is at capacity and refused the "
                        f"turn ({e}); not retrying, because a retry adds load to a full server and "
                        "makes the caller wait the queue timeout again."
                    )
                    raise InferenceUnavailable(str(e)) from e
                if retry_count < MAX_INFERENCE_RETRIES - 1:
                    wait_time = 5 * (retry_count + 1)
                    log.info(f"[_single_turn_inference] Retrying in {wait_time}s...")
                    await asyncio.sleep(wait_time)
                else:
                    log.error(f"[_single_turn_inference] FATAL: All inference retries failed: {e}")
                    raise InferenceUnavailable(str(e)) from e

        tool_data = extract_action_json(ans)
        if not tool_data:
            # FALLBACK: recover a tool call from numbered-prose model output
            # (the local 35B model often emits that instead of JSON).
            from services.gateway.prose_tools import extract_action_prose

            _prose = extract_action_prose(ans)
            if _prose:
                tool_data = _prose[0]
                log.info(f"[_single_turn_inference] Recovered prose tool call: {tool_data.get('action')}")
        if not tool_data:
            # Detect empty tool_code tags: model tried but produced nothing
            if "<tool_code>" in ans and "</tool_code>" in ans:
                import re as _re
                _tc_inner = _re.search(r"<tool_code>\s*(.*?)\s*</tool_code>", ans, _re.DOTALL)
                if not _tc_inner or not _tc_inner.group(1).strip():
                    log.warning("[_single_turn_inference] Empty tool_code detected, retrying with explicit format reminder")
                    messages.append({"role": "assistant", "content": ans})
                    messages.append({"role": "user", "content": "You output empty tool tags. You MUST emit a JSON object like {\"tool\": \"LightControlRequest\", \"entity_id\": \"light.example_lamp\", \"action\": \"turn_off\"}. Do not output anything else."})
                    continue

            # Detect thinking-only response where content was empty outside <think>
            clean_text = strip_json_from_response(ans).strip()
            if not clean_text and turn < MAX_TURNS - 1:
                log.warning("[_single_turn_inference] Thinking-only response without tool call, prompting model to conclude")
                messages.append({"role": "assistant", "content": ans})
                messages.append({"role": "user", "content": "You must emit your tool call as a JSON object now, or provide a brief final answer."})
                continue

            # "Playing worship music in the office." with no tool called: nothing was played
            # (2026-11-23, twice by voice). One more turn to call the tool or say it could not;
            # a word-list check, so an answer that claims nothing costs no extra call.
            if not tools_called and not nudged and turn < MAX_TURNS - 1:
                from services.gateway.llm_providers import strip_thinking_blocks
                if claims_action(strip_thinking_blocks(clean_text)):
                    nudged = True
                    log.warning("[_single_turn_inference] answer claims an action but no tool was called; "
                                f"asking once more: {clean_text[:160]!r}")
                    messages.append({"role": "assistant", "content": ans})
                    messages.append({"role": "user", "content": NO_TOOL_NUDGE})
                    continue

            # No tool call; this is our final answer
            if chunk_callback and turn == 0 and gate is None and not (prose_gate and prose_gate.streamed):
                clean_ans = strip_json_from_response(ans)
                from services.gateway.llm_providers import strip_thinking_blocks
                clean_ans = clean_jarvis_prose(honest_reply(query, strip_thinking_blocks(clean_ans), device_runs))
                if clean_ans:
                    await chunk_callback({"type": "content", "text": clean_ans})
            break

        tool_data = normalize_single_turn_call(tool_data)

        action = tool_data.get("action", "").lower().strip()
        tools_called += 1
        if gate is not None:
            gate.tool_called = True
        log.info(f"[_single_turn_inference] Tool call detected: {action}")
        log.info(f"[_single_turn_inference] Raw LLM output: {ans[:500]}")
        log.info(f"[_single_turn_inference] Extracted tool_data: {tool_data}")

        # Append LLM's response to conversation
        messages.append({"role": "assistant", "content": ans})
        if event_callback:
            await event_callback({
                "type": "tool_call",
                "id": f"step{turn + 1}",
                "name": tool_data.get("action") or action,
                "input": _public_tool_input(tool_data),
                # What the model said before the call ("Let me find the file...").
                "preamble": _tool_preamble(ans),
            })

        # Execute the tool
        refusal = _grounded_tool_refusal(action, tool_data) if grounded else None
        if refusal:
            tool_result = refusal
            log.info("[_single_turn_inference] grounded turn refused a tool call: %s", action)
        else:
            # The bridge needs to know which harness is calling (voice vs chat
            # when the internal name is "satellite") and whether this is the
            # Explorer's read-only turn. Set only around the dispatch so both
            # ContextVars are reset even when the tool raises.
            _harness_token = CURRENT_HARNESS.set(harness)
            _read_only_token = READ_ONLY_TURN.set(bool(read_only))
            _speaker_token = CURRENT_SPEAKER.set((speaker or "").strip())
            _surface_token = CURRENT_SURFACE.set(resolved_surface)
            try:
                tool_result = await _execute_single_tool(action, tool_data, query, creds, workspace_id=workspace_id)
            finally:
                CURRENT_SURFACE.reset(_surface_token)
                CURRENT_SPEAKER.reset(_speaker_token)
                READ_ONLY_TURN.reset(_read_only_token)
                CURRENT_HARNESS.reset(_harness_token)
        log.info(f"[_single_turn_inference] Tool result: {tool_result[:300] if tool_result else 'empty'}")
        try:
            from services.gateway.trainer import sim as sim_mem

            if sim_mem.looks_like_tool_error(tool_result):
                failed_args = tool_data.get("payload", tool_data)
                pending_tool_error = (action, str(tool_result or ""), failed_args)
            elif pending_tool_error is not None:
                await _record_tool_recovery(
                    *pending_tool_error, working_args=tool_data.get("payload", tool_data)
                )
                pending_tool_error = None
        except Exception as exc:
            log.debug("[_single_turn_inference] SIM error classification skipped: %s", exc)
        if re.sub(r'[\s_]+', '', str(action or '')).lower() in DEVICE_TOOLS:
            device_runs.append((action, tool_result or ""))

        # Post-write lint hook: auto-lint after file write/patch to catch syntax errors
        lintable_actions = {"workspacefilewriterequest", "workspacefilepatchrequest"}
        if action.lower() in lintable_actions and isinstance(tool_data.get("payload"), dict):
            payload = tool_data["payload"]
            file_path = payload.get("file_path", "") or payload.get("path", "") or payload.get("relative_path", "")
            if file_path:
                from services.gateway.agent_loop import run_post_write_lint
                settings = await get_all_settings()
                exec_svc = EXECUTION_SVC
                user_ctx = payload.get("user_context") or creds.model_dump()
                lint_feedback = await run_post_write_lint(
                    file_path, exec_svc, INTERNAL_SECRET, log, user_ctx, workspace_id=workspace_id
                )
                if lint_feedback:
                    tool_result = f"{tool_result}\n\n{lint_feedback}"

        # Direct physical/media control actions already yield an actionable, human-friendly message.
        # Returning it immediately saves 2 minutes of second-turn LLM inference and prevents voice assistant JSON reading.
        # `_execute_single_tool` returns a plain string (not JSON), so parse only when the result
        # really is a JSON object and fall back to the clean confirmation text otherwise.
        action_norm = re.sub(r"[\s_]+", "", action.lower())
        if action_norm in (
            "mediaplayrequest", "mediatransportrequest", "lightcontrolrequest",
            "climaterequest", "climatecontrolrequest",
        ) and pending_tool_error is None:
            message = ""
            raw_result = str(tool_result or "").strip()
            try:
                res_obj = json.loads(raw_result)
            except (json.JSONDecodeError, ValueError, TypeError):
                res_obj = None
            if isinstance(res_obj, dict):
                message = str(res_obj.get("message") or "")
            elif raw_result and not raw_result.startswith(("{", "[")) and len(raw_result) < 2_000:
                message = raw_result
            if message and not _reply_is_failure(message):
                await _flush_sanitizer()
                await _record_sim_result(message, success=True)
                return message

        # A mission handoff or a notification is complete the moment the bridge
        # returns: the person gets the spoken confirmation now, not after another
        # temperature-0 round trip (voice dead air). The result event is emitted
        # first so the UI's handoff card still receives its mission id/output.
        if action_norm in ("delegateravenrequest", "delegatenotifyrequest") and pending_tool_error is None:
            raw_result = str(tool_result or "").strip()
            try:
                res_obj = json.loads(raw_result)
            except (json.JSONDecodeError, ValueError, TypeError):
                res_obj = None
            if isinstance(res_obj, dict):
                message = str(res_obj.get("summary") or res_obj.get("message") or "")
                if message:
                    if event_callback:
                        await event_callback({
                            "type": "tool_result",
                            "id": f"step{turn + 1}",
                            "output": raw_result[:4000],
                        })
                    await _flush_sanitizer()
                    await _record_sim_result(
                        message, success=res_obj.get("status") not in ("ERROR", "REFUSED")
                    )
                    return message

        # Append tool result to conversation for next turn
        messages.append({"role": "user", "content": f"Tool result:\n{tool_result}"})
        prompt_budget.add_tool_result(budget, len(tool_result or ""))
        if event_callback:
            await event_callback({"type": "tool_result", "id": f"step{turn + 1}", "output": (tool_result or "")[:4000]})

        # Out of tool calls: one closing turn turns what the tools found into an
        # answer. Returning the last tool result as the answer is what showed the
        # user "Found 25 matches for 'sermon'" for "transcribe the mkv" -- a status
        # line from the third of three searches, not a reply to anything asked.
        if turn == MAX_TURNS - 1:
            if event_callback:
                await event_callback({"type": "step", "n": "final"})
            if gate is not None:
                await gate.begin_turn()
            closing = await _closing_turn(messages, model, options,
                                          _step_stream("final") if event_callback
                                          else (gate.feed if gate is not None else chunk_callback), tool_result)
            if gate is not None:
                await gate.end_call()
            await _flush_sanitizer()
            final_answer = clean_jarvis_prose(honest_reply(query, closing, device_runs))
            await _record_sim_result(
                final_answer,
                success=pending_tool_error is None and not _reply_is_failure(final_answer),
            )
            return final_answer

    # Final answer processing: strip JSON/thinking artifacts for clean natural language
    await _flush_sanitizer()
    log.info(f"[_single_turn_inference] Final answer length: {len(ans)} chars, preview: {ans[:200]}")
    final_clean = strip_json_from_response(ans)
    from services.gateway.llm_providers import strip_thinking_blocks
    cleaned = clean_jarvis_prose(honest_reply(query, strip_thinking_blocks(final_clean), device_runs))
    if not cleaned.strip() and 'tool_result' in locals() and tool_result:
        try:
            res_obj = json.loads(tool_result)
            if isinstance(res_obj, dict) and res_obj.get("message"):
                await _record_sim_result(
                    str(res_obj["message"]),
                    success=pending_tool_error is None and not _reply_is_failure(str(res_obj["message"])),
                )
                return res_obj["message"]
        except Exception:
            await _record_sim_result(
                tool_result,
                success=pending_tool_error is None and not _reply_is_failure(tool_result),
            )
            return tool_result
    await _record_sim_result(
        cleaned,
        success=pending_tool_error is None and not _reply_is_failure(cleaned),
    )
    return cleaned
