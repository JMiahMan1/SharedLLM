"""Spoken Bible study asks on the fast path: look up, search, explain, notes, daily, memorize, quiz.

Phase 7 of docs/BIBLE_STUDY.md: the intent engine routing "look up John 3:16" /
"quiz me on the Bible" / "explain like I'm 5" into the matching feature, without a
model round trip for the routing decision and without reading grounded prompts
(the Bible study page's own calls never reach here; the chat handler checks that).

* **Look up.** A reference said on its own ("John 3:16", "Psalm twenty three",
  "look up Romans 8", "show me Psalm 23", "what does John 3:16 say", "open the
  Bible to John 3") is read aloud from the Bible service, exactly as "Read John
  3:16" already is (fast_read.read_scripture, so "keep reading" carries on).
* **Search.** "Where does the Bible say love your neighbor", "what does the Bible
  say about forgiveness", "find Bible verses about anxiety" are answered with a
  deterministic word search (execution's BibleRequest ``search``) - the verses
  themselves, not a model's paraphrase of them.
* **Explain.** "Explain John 3:16", "what does Romans 8:28 mean", "explain like
  I'm 5" (just after a passage was read) go to the Bible study ask the passage
  screen already uses, with the depth the ask names (child/teen/adult).
* **Notes.** "Study notes for John 3", "commentary on Romans 8" read the stored
  study notes. Adding or writing notes is not a thing here (the study tools are
  read-only from voice); those asks fall through.
* **Daily.** "Verse of the day", "what's my devotional today", "how's my reading
  plan going" come from the Bible service's one-call daily dashboard.
* **Memorize.** "What memory verses are due" reports the practice ladder.
* **Quiz.** "Quiz me", "play the Bible quiz" report today's Daily Quiz standing
  and where it is played. Topic quizzes ("quiz me on the beatitudes") do not
  exist yet - a pending task in docs/PENDING_TASKS.md - so those asks are not
  claimed here; a quiz that answered from nothing would be worse than none.

Asks that only gesture at the Bible without naming a passage or the Bible
("explain like I'm 5" with no recent reading, "what's my plan" without Bible
words, "read my messages") never come here; the model keeps them, as before.
Nothing here names a person, a translation or a server: the user comes from the
session, the version from the request and the service's own default.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

log = logging.getLogger("gateway.fast_bible")

#: How long a study follow-up ("explain that") remembers the passage just read.
BIBLE_STUDY_TTL_S = 10 * 60
#: A reference or search topic is at most this many words; longer is a chat prompt.
MAX_REF_WORDS = 14
MAX_TOPIC_WORDS = 25
#: Study answers (search/ask and study/ask) can take a while: the model writes them.
ASK_TIMEOUT = aiohttp.ClientTimeout(total=300)
_BIBLE_TIMEOUT = aiohttp.ClientTimeout(total=20)

#: Said when the Bible service cannot be reached - never a model's guess instead.
UNAVAILABLE_MESSAGE = "I couldn't reach the Bible service just now."
_STUDY_UNAVAILABLE_MESSAGE = "I couldn't put together a study answer just now."

# --------------------------------------------------------------------------- #
# Cleaning a spoken line                                                       #
# --------------------------------------------------------------------------- #

_LEAD = re.compile(
    r"^(?:(?:hey|ok|okay)\s+)?jarvis[\s,.!]*(?:(?:can|could|would|will)\s+you\s+|please\s+|could\s+you\s+)?",
    re.IGNORECASE,
)
_TAIL = re.compile(r"(?:[\s,]+(?:please|now|thanks|thank\s+you|for\s+(?:me|us)))+$", re.IGNORECASE)


def _plain(query: str) -> str:
    """The ask without "hey Jarvis, could you ..." and trailing politeness."""
    text = (query or "").strip().strip("?.!\"'").strip()
    text = _LEAD.sub("", text)
    text = re.sub(r"^(?:(?:can|could|would|will)\s+you\s+|please\s+)", "", text, flags=re.IGNORECASE)
    return _TAIL.sub("", text).strip(" ,.!?\"'").strip()


#: The words that name the book itself, when an ask needs the Bible named to be one.
_BIBLE_WORD = re.compile(
    r"\b(?:bible|scripture|scriptures|verse|verses|psalm|psalms|proverb|proverbs|gospel|gospels|"
    r"epistle|epistles|god'?s\s+word|word\s+of\s+god|old\s+testament|new\s+testament)\b",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Quiz                                                                         #
# --------------------------------------------------------------------------- #

_QUIZ_NAMED = re.compile(
    r"\b(?:bible|scripture)\s+quiz\b|\bquiz\s+(?:me|us)\s+(?:on\s+)?(?:the\s+)?(?:bible|scriptures?)\b",
    re.IGNORECASE,
)
_QUIZ_ME = re.compile(r"^(?:play\s+(?:the\s+|a\s+)?)?quiz\s+(?:me|us)\b", re.IGNORECASE)
_QUIZ_PLAY = re.compile(
    r"^(?:play|start|do|run)\s+(?:the\s+|a\s+|today'?s\s+|todays\s+)?quiz\b", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Daily: verse of the day, devotional, reading plan, streak                    #
# --------------------------------------------------------------------------- #

_VOTD = re.compile(r"\bverse\s+of\s+the\s+day\b", re.IGNORECASE)
_DEVOTIONAL = re.compile(
    r"^(?:read|show|get|pull|open|give\s+me|whats|what'?s|what\s+is|how'?s|how\s+is)\s+"
    r"(?:me\s+|us\s+)?(?:today'?s|todays|the|my|our)?\s*devotionals?\b",
    re.IGNORECASE,
)
_DEVOTIONAL_BARE = re.compile(r"^(?:the|my|our|today'?s|todays)?\s*devotionals?[\s!.?]*$", re.IGNORECASE)
_PLAN = re.compile(
    r"^(?:how(?:'s| is|s)\s+|how\s+am\s+i\s+doing\s+(?:on|with)\s+|what(?:'s| is|s)\s+|"
    r"am\s+i\s+behind\s+(?:on|in)\s+|where\s+am\s+i\s+(?:in|on)\s+)"
    r"(?:my\s+|the\s+|our\s+)?(?:reading|bible|scripture)\s+plan\b.*$",
    re.IGNORECASE,
)
_STREAK = re.compile(
    r"^how\s+(?:is|'s)\s+my\s+(?:bible|scripture|reading)\s+streak\b.*$|"
    r"^how\s+many\s+(?:days?\s+in\s+a\s+row\s+)?have\s+i\s+(?:been\s+)?read(?:ing)?\s+(?:my\s+|the\s+)?(?:bible|scripture)\b.*$",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Memorize                                                                     #
# --------------------------------------------------------------------------- #

_MEMORY_WORD = re.compile(r"\bmemor(?:y|ize|ise|ization|ising|izing)\b", re.IGNORECASE)
_MEMORIZE_DUE = re.compile(
    r"^(?:what|which)\s+(?:memory\s+)?verses?\s+(?:are\s+|is\s+)?(?:due|next)\b.*$|"
    r"^(?:what(?:'s| is)\s+|anything\s+)(?:due|next|coming\s+due)\b.*$|"
    r"^(?:any|are\s+there\s+any)\s+(?:memory\s+)?verses?\s+(?:due|to\s+(?:review|practi[cs]e|work\s+on))\b.*$|"
    r"^how(?:'s| is)\s+my\s+memoriz(?:ation|ing)\b.*$|"
    r"^how\s+am\s+i\s+doing\s+on\s+my\s+memoriz(?:ation|ing)\b.*$|"
    r"^(?:show|list|read)\s+(?:me\s+)?(?:the\s+|my\s+)?memory\s+verses?\s+(?:due|to\s+(?:review|practi[cs]e))\b.*$",
    re.IGNORECASE,
)
#: The memory tools are read-only from voice: adding verses happens in the app.
_MEMORY_WRITE = re.compile(r"\b(?:add|save|keep|store|record|jot|write|delete|remove)\b", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Notes                                                                        #
# --------------------------------------------------------------------------- #

_NOTES = re.compile(
    r"^(?:what\s+are\s+the\s+)?(?:(?:show|get|pull|give)\s+(?:me\s+)?)?(?:the\s+)?"
    r"(?:study\s+notes?|commentary|commentaries?)\s+(?:for|on|about|of)\s+(?P<ref>.+)$",
    re.IGNORECASE,
)
_NOTES_WRITE = re.compile(r"\b(?:add|write|save|take|jot|keep)\b", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Explain                                                                      #
# --------------------------------------------------------------------------- #

_EXPLAIN_DEPTH = re.compile(
    r"\s*(?:like\s+i'?m\s+(?:five|5|a\s+(?:five|5)[- ]year[- ]old|child|kid)|"
    r"for\s+a\s+(?:child|kid|five[- ]year[- ]old|teen(?:ager)?)|for\s+kids?|in\s+simple\s+terms?|simply)\s*$",
    re.IGNORECASE,
)
_EXPLAIN_REF = re.compile(
    r"^(?:explain|walk\s+me\s+through|help\s+me\s+understand|break\s+down)\s+(?P<ref>.+)$|"
    r"^what\s+(?:does|do)\s+(?P<ref2>.+?)\s+mean\b.*$|"
    r"^what\s+(?:is|are)\s+(?P<ref3>.+?)\s+about\b.*$",
    re.IGNORECASE,
)
_EXPLAIN_FOLLOWUP = re.compile(
    r"^(?:explain(?:\s+(?:that|it|this|them|those|these|more|more\s+about\s+that|"
    r"it\s+to\s+me|that\s+to\s+me|like\s+i'?m\s+(?:five|5|a\s+child)))?)|"
    r"^what\s+does\s+(?:that|it|this)\s+mean|"
    r"^what(?:'s| is)\s+(?:that|this|it)\s+about|"
    r"^tell\s+me\s+more(?:\s+about\s+(?:that|it|this))?|"
    r"^help\s+me\s+understand(?:\s+(?:that|it|this))?|"
    r"^go\s+deeper(?:\s+(?:on|into)\s+(?:that|it|this))?|"
    r"^in\s+simple\s+terms(?:\s+please)?|"
    r"^simplif(?:y|ies)(?:\s+(?:that|it|this))?[\s,.!?]*$",
    re.IGNORECASE,
)
_FOLLOWUP_PRONOUN = re.compile(
    r"^(?:it|this|that|them|those|these|more|he|she|they|the\s+passage|the\s+verses?)$",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Search                                                                       #
# --------------------------------------------------------------------------- #

_SEARCH = re.compile(
    r"^where\s+(?:in\s+)?(?:the\s+)?(?:bible|scriptures?)\s+"
    r"(?:is|are|was|were|can\s+(?:i|we)\s+find|do\s+(?:i|we)\s+find|shall\s+(?:i|we)\s+find|"
    r"will\s+(?:i|we)\s+find|might\s+(?:i|we)\s+find|would\s+(?:i|we)\s+find)\s+(?P<topic>.+)$|"
    r"^where\s+(?:does|do|did)\s+the\s+(?:bible|scriptures?)\s+"
    r"(?:say|talk\s+about|mention|speak\s+of|speak\s+about)\s+(?P<topic2>.+)$|"
    r"^(?:what|which)\s+(?:does|do|did)\s+the\s+(?:bible|scriptures?)\s+"
    r"(?:say|says|teach|teaches|tell\s+us)\s+(?:about|regarding|concerning)\s+(?P<topic3>.+)$|"
    r"^(?:find|show|give|list|search\s+for)\s+(?:me\s+)?(?:some\s+|the\s+)?"
    r"(?:bible|scriptures?)\s+(?:verses?|passages?)\s+(?:about|on|for|regarding|concerning)\s+(?P<topic4>.+)$|"
    r"^(?:bible|scriptures?)\s+(?:verses?|passages?)\s+(?:about|on|for|regarding|concerning)\s+(?P<topic5>.+)$|"
    r"^(?:find|show|give|list|search\s+for)\s+(?:me\s+)?(?:some\s+|the\s+)?"
    r"verses?\s+(?:about|on|for|regarding|concerning)\s+(?P<topic6>.+)$",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# Lookup                                                                       #
# --------------------------------------------------------------------------- #

_LOOKUP = re.compile(
    r"^look\s+(?:up\s+|at\s+)?(?P<ref>.+)$|"
    r"^show\s+me\s+(?P<ref2>.+)$|"
    r"^what\s+does\s+(?P<ref3>.+?)\s+say\b.*$|"
    r"^open\s+(?:the\s+|my\s+)?bible\s+(?:to|at)\s+(?P<ref4>.+)$",
    re.IGNORECASE,
)
_BARE_REF_WORDS = re.compile(r"^[a-z0-9\s:\-']+$", re.IGNORECASE)
_BARE_REF_OTHER = re.compile(
    r"\b(?:what|when|where|who|why|how|explain|about|mean|says?|read|play|quiz|devotional|plan|"
    r"notes?|commentary|search|find|show|give|look|memorize)\b",
    re.IGNORECASE,
)


def _bare_ref(plain: str):
    """The passage a reference said on its own names, or None ("42", "how now")."""
    text = re.sub(r"^(?:the\s+)?(?:book\s+of\s+|gospel\s+(?:of|according\s+to)\s+)", "", plain.strip(" '\""),
                  flags=re.IGNORECASE)
    if not text or len(text.split()) > 6 or not _BARE_REF_WORDS.fullmatch(text):
        return None
    if _BARE_REF_OTHER.search(text):
        return None
    from services.gateway import fast_read

    return fast_read.scripture_ref(text)


def _ref_candidate(words: str) -> str:
    """A reference candidate with depth and politeness tails removed."""
    text = _EXPLAIN_DEPTH.sub("", (words or "").strip())
    text = re.sub(r"[\s,]+(?:please|to\s+(?:me|us))+$", "", text, flags=re.IGNORECASE)
    return text.strip(" ,.!?\"'")


def _depth(text: str) -> str:
    """The study depth an ask names: "like I'm 5" is a child's, "teen" a teen's."""
    if re.search(
        r"like\s+i'?m\s+(?:five|5|a\s+child|a\s+kid|a\s+(?:five|5)[- ]year[- ]old)|"
        r"for\s+a\s+(?:child|kid|five[- ]year[- ]old)|for\s+kids?\b|in\s+simple\s+terms?\b|"
        r"like\s+(?:i'?m\s+)?five\b|simpl(?:y|er)\b",
        text, re.IGNORECASE,
    ):
        return "child"
    if re.search(r"\bteen(?:ager)?s?\b", text, re.IGNORECASE):
        return "teen"
    return "adult"


# --------------------------------------------------------------------------- #
# What a Bible ask asks for                                                    #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class BibleAsk:
    kind: str                       # "lookup" | "search" | "explain" | "notes" | "daily" | "memorize" | "quiz"
    scripture: Any | None = None    # fast_read.ScriptureRef when a passage is named
    topic: str = ""                 # search topic ("forgiveness")
    question: str = ""              # the asker's own words, for a study ask
    depth: str = "adult"            # child | teen | adult, for explain
    daily_part: str = "verse"       # "verse" | "devotional" | "plan" | "streak", for daily
    follow_up: bool = False         # "explain that": resolved from the last passage read


def parse(query: str) -> BibleAsk | None:
    """What a Bible study ask asks for, or None when it is not one for this module."""
    plain = _plain(query)
    if not plain or "\n" in (query or ""):
        return None

    # Quiz: named ("Bible quiz") or "quiz me" with the Bible named. "Quiz me on my
    # spelling words" is not ours; a topic quiz does not exist to route to anyway.
    if _QUIZ_NAMED.search(plain) or ((_QUIZ_ME.match(plain) or _QUIZ_PLAY.match(plain)) and _BIBLE_WORD.search(plain)):
        return BibleAsk("quiz")

    # Daily dashboard: verse of the day, devotional, reading plan, streak.
    if _VOTD.search(plain) or _DEVOTIONAL.match(plain) or _DEVOTIONAL_BARE.match(plain):
        return BibleAsk("daily", daily_part="devotional" if not _VOTD.search(plain) else "verse")
    if _PLAN.match(plain):
        return BibleAsk("daily", daily_part="plan")
    if _STREAK.match(plain):
        return BibleAsk("daily", daily_part="streak")

    # Memorize: what's due for practice (never adding - that lives in the app).
    if _MEMORY_WORD.search(plain) and _MEMORIZE_DUE.match(plain) and not _MEMORY_WRITE.search(plain):
        return BibleAsk("memorize")

    # Study notes / commentary on a named passage.
    if (m := _NOTES.match(plain)) and not _NOTES_WRITE.search(plain):
        ref = _ref_candidate(m.group("ref"))
        if len(ref.split()) <= MAX_REF_WORDS:
            scripture = _lookup_ref(ref)
            if scripture is not None:
                return BibleAsk("notes", scripture=scripture)

    # Explain a passage, or follow up on the one just read.
    explain = _explain(plain)
    if explain is not None:
        return explain

    # Search the Bible for a topic (the Bible named, or "find verses about ...").
    if (m := _SEARCH.match(plain)) and (topic := _topic_of(m)) and len(topic.split()) <= MAX_TOPIC_WORDS:
        return BibleAsk("search", topic=topic)

    # A reference said on its own ("psalm 23", "look up romans 8").
    if m := _LOOKUP.match(plain):
        raw = next((g for g in m.groups() if g), "")
        if scripture := _lookup_ref(_ref_candidate(raw)):
            return BibleAsk("lookup", scripture=scripture)
    if (scripture := _bare_ref(plain)) is not None:
        return BibleAsk("lookup", scripture=scripture)
    return None


def _lookup_ref(words: str):
    """The passage ``words`` names, when it names one with a chapter."""
    from services.gateway import fast_read

    if not words or len(words.split()) > MAX_REF_WORDS:
        return None
    return fast_read.scripture_ref(words)


def _topic_of(m: re.Match) -> str | None:
    """The topic words of a search ask, or None when the frame caught none."""
    for name in ("topic", "topic2", "topic3", "topic4", "topic5", "topic6"):
        text = m.group(name)
        if text:
            text = re.sub(r"^that\s+", "", text.strip(" '\""), flags=re.IGNORECASE)
            text = text.strip(" ,.!?\"'").strip()
            return text or None
    return None


def _explain(plain: str) -> BibleAsk | None:
    """An explain ask with a named passage, or a follow-up on the last one read."""
    if m := _EXPLAIN_REF.match(plain):
        raw = next((g for g in m.groups() if g), "")
        candidate = _ref_candidate(raw)
        if len(candidate.split()) <= MAX_REF_WORDS:
            scripture = _lookup_ref(candidate)
            if scripture is not None:
                return BibleAsk("explain", scripture=scripture, depth=_depth(plain), question=plain[:2000])
            if not candidate or _FOLLOWUP_PRONOUN.match(candidate):
                # "Explain that" / "explain like I'm 5" / "what does it mean": the
                # passage is in play; the ask only becomes an answer when one really
                # was just read.
                return BibleAsk("explain", depth=_depth(plain), follow_up=True, question=plain[:2000])
        return None  # "explain quantum physics": the model's, as before
    if _EXPLAIN_FOLLOWUP.match(plain):
        # "Explain like I'm 5" / "what does that mean" right after a reading.
        return BibleAsk("explain", depth=_depth(plain), follow_up=True, question=plain[:2000])
    return None


# --------------------------------------------------------------------------- #
# Reaching the Bible service                                                   #
# --------------------------------------------------------------------------- #

#: ``call(method, path, params=..., json=...)`` -> the Bible service's JSON.
BibleCall = Callable[..., Awaitable[dict]]


async def _default_bible_call(method: str, path: str, *, params: dict | None = None,
                              json: Any = None, timeout: Any = None) -> dict:
    """One Bible service call with the gateway's internal secret."""
    from services.gateway.config import BIBLE_SVC, INTERNAL_SECRET
    from services.gateway.main import shared_http_client

    async with shared_http_client() as client, client.request(
        method,
        f"{BIBLE_SVC.rstrip('/')}{path}",
        params={k: v for k, v in (params or {}).items() if v is not None},
        json=json,
        headers={"X-Internal-Secret": INTERNAL_SECRET},
        timeout=timeout or _BIBLE_TIMEOUT,
    ) as resp:
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = None
        if not isinstance(body, dict):
            body = {}
        if resp.status >= 400:
            detail = body.get("detail") or f"the Bible service answered HTTP {resp.status}"
            return {"__error__": str(detail), "__status__": resp.status, **body}
        return body


# --------------------------------------------------------------------------- #
# What the last passage studied was (for "explain that")                       #
# --------------------------------------------------------------------------- #


def _study_key(user_id: str) -> str:
    return f"bible:last_study:{user_id}"


def note_scripture_read(user_id: str, reference: str) -> None:
    """Remember that ``reference`` was just read or explained, for a short while."""
    if not user_id or not reference:
        return
    from services.gateway.cache import redis_cache_set

    redis_cache_set(_study_key(user_id), json.dumps({"reference": str(reference)}), BIBLE_STUDY_TTL_S)


def last_study(user_id: str) -> dict | None:
    """The passage most recently read or explained for ``user_id``, or None."""
    from services.gateway.cache import redis_cache_get

    raw = redis_cache_get(_study_key(user_id))
    try:
        return json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Answering                                                                    #
# --------------------------------------------------------------------------- #

Post = Callable[[str, dict], Awaitable[dict]]


async def handle(ask: BibleAsk, post: Post, user_context: dict, user_id: str,
                 bible_call: BibleCall | None = None) -> str | None:
    """The spoken answer for ``ask``, or None when it belongs elsewhere after all.

    Service trouble is said plainly ("I couldn't reach the Bible service") - a
    wrong-sounding model guess is never substituted - and only a follow-up with
    nothing recently read returns None, so the model keeps that ask, as before.
    """
    call = bible_call or _default_bible_call
    if ask is None:
        return None
    try:
        if ask.kind == "lookup" and ask.scripture is not None:
            from services.gateway import fast_read

            said = await fast_read.read_scripture(ask.scripture, user_context, post, user_id)
            note_scripture_read(user_id, ask.scripture.text)
            return said
        if ask.kind == "search":
            return await _handle_search(ask, post, user_context)
        if ask.kind == "explain":
            return await _handle_explain(ask, call, user_id)
        if ask.kind == "notes" and ask.scripture is not None:
            return await _handle_notes(ask, post, user_context)
        if ask.kind == "daily":
            return await _handle_daily(ask, call, user_id)
        if ask.kind == "memorize":
            return await _handle_memorize(call, user_id)
        if ask.kind == "quiz":
            return await _handle_quiz(call, user_id)
    except Exception as exc:
        log.warning(f"[FastBible] {ask.kind} ask failed: {type(exc).__name__}: {exc}")
        return UNAVAILABLE_MESSAGE
    return None


async def _handle_search(ask: BibleAsk, post: Post, user_context: dict) -> str:
    body = await post("/execute/bible", {"action": "search", "q": ask.topic, "user_context": user_context})
    message = str(body.get("message") or "")
    if body.get("status") != "SUCCESS":
        if "no verses match" in message.lower():
            return f"I couldn't find any verses about {ask.topic}."
        return UNAVAILABLE_MESSAGE
    detail = body.get("detail") or {}
    results = [r for r in (detail.get("results") or []) if isinstance(r, dict) and r.get("reference")]
    if not results:
        return f"I couldn't find any verses about {ask.topic}."
    first = results[0]
    text = re.sub(r"\s+", " ", str(first.get("text") or "")).strip()
    said = f"{first['reference']}: {text}"
    total = int(detail.get("count") or len(results))
    if total > 1:
        said += f" That's the first of {total} verses about {ask.topic}."
    return said


async def _handle_explain(ask: BibleAsk, call: BibleCall, user_id: str) -> str | None:
    state = last_study(user_id) if ask.follow_up else None
    ref_text = ask.scripture.text if ask.scripture is not None else str((state or {}).get("reference") or "")
    if not ref_text:
        return None  # a bare "explain that" with nothing recently read: the model's
    question = (ask.question or f"Explain {ref_text} to me.").strip()
    body = await call(
        "POST", "/study/ask",
        params={"username": user_id} if user_id else None,
        json={"question": question, "ref": ref_text, "depth": ask.depth},
        timeout=ASK_TIMEOUT,
    )
    if body.get("__error__"):
        log.warning(f"[FastBible] study ask for {ref_text} failed: {body['__error__']}")
        return _STUDY_UNAVAILABLE_MESSAGE
    answer = str(body.get("answer") or "").strip()
    if not answer:
        return _STUDY_UNAVAILABLE_MESSAGE
    note_scripture_read(user_id, str(body.get("reference") or ref_text))
    return answer


async def _handle_notes(ask: BibleAsk, post: Post, user_context: dict) -> str:
    ref_text = ask.scripture.text
    body = await post("/execute/bible", {"action": "study_notes", "ref": ref_text, "user_context": user_context})
    message = str(body.get("message") or "")
    if body.get("status") != "SUCCESS":
        return message or UNAVAILABLE_MESSAGE
    return f"Study notes for {ref_text}. {message}"


async def _handle_daily(ask: BibleAsk, call: BibleCall, user_id: str) -> str:
    body = await call("GET", "/daily", params={"username": user_id} if user_id else None)
    if body.get("__error__"):
        log.warning(f"[FastBible] daily dashboard failed: {body['__error__']}")
        return UNAVAILABLE_MESSAGE
    if ask.daily_part == "verse":
        verse = body.get("verse_of_day") or {}
        text = str(verse.get("text") or "").strip()
        if verse.get("error") or not text:
            return "I couldn't get the verse of the day just now."
        head = str(verse.get("reference") or "").strip()
        version = str(verse.get("version") or "").upper()
        if version:
            head = f"{head}, {version}" if head else version
        return f"{head}. {text}" if head else text
    if ask.daily_part == "devotional":
        entry = (body.get("devotional") or {}).get("entry")
        if not entry:
            return "I couldn't find a devotional for today."
        said = ". ".join(
            str(part).strip().strip(".")
            for part in (entry.get("reference"), entry.get("title"))
            if str(part or "").strip()
        )
        text = re.sub(r"\s+", " ", str(entry.get("text") or "")).strip()
        return f"{said}. {text}" if said else text
    if ask.daily_part == "plan":
        plans = [p for p in (body.get("plans") or []) if isinstance(p, dict) and p.get("name")]
        if not plans:
            return "You're not on a reading plan right now."
        parts = []
        for plan in plans[:3]:
            if plan.get("finished"):
                parts.append(f"you've finished {plan['name']}")
                continue
            percent = round(float(plan.get("percent") or 0))
            line = f"{plan['name']}: {percent}% through"
            behind = int(plan.get("behind") or 0)
            line += f", {behind} day{'s' if behind != 1 else ''} behind" if behind else ", all caught up"
            parts.append(line)
        return "Your reading plans: " + "; ".join(parts) + "."
    streaks = body.get("streaks") or {}
    current = int(streaks.get("read_streak_current") or 0)
    longest = int(streaks.get("read_streak_longest") or 0)
    said = f"Your reading streak is {current} day{'s' if current != 1 else ''}."
    if longest:
        said += f" Your longest is {longest}."
    return said


async def _handle_memorize(call: BibleCall, user_id: str) -> str:
    if not user_id:
        return "I can't tell whose memory verses to check without knowing who's asking."
    body = await call("GET", "/memorize/due", params={"username": user_id, "limit": 5})
    if body.get("__error__"):
        log.warning(f"[FastBible] memorize due failed: {body['__error__']}")
        return UNAVAILABLE_MESSAGE
    due = [d for d in (body.get("due") or []) if isinstance(d, dict) and d.get("ref")]
    count = int(body.get("count") or len(due))
    if count == 0:
        return "Nothing is due for memorization practice right now."
    first = f", starting with {due[0]['ref']}" if due else ""
    return (f"{count} memory verse{'s are' if count != 1 else ' is'} due for practice{first}.")


async def _handle_quiz(call: BibleCall, user_id: str) -> str:
    said = ""
    if user_id:
        body = await call("GET", "/games/leaderboard", params={"viewer": user_id})
        if body.get("__error__"):
            log.warning(f"[FastBible] quiz leaderboard failed: {body['__error__']}")
            said = "I couldn't check today's quiz scores just now. "
        else:
            mine = next((e for e in (body.get("entries") or []) if isinstance(e, dict) and e.get("you")), None)
            if mine and mine.get("total"):
                said = f"You've played today's Daily Quiz: {mine.get('correct')} of {mine.get('total')} right. "
            else:
                said = "You haven't played today's Daily Quiz yet. "
    return said + "It's in the Bible app's Play tab."
