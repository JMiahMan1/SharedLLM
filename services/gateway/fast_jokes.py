"""Deterministic joke/riddle library: no model, no network, kid-safe.

"Tell me a joke", "tell me a riddle", "make me laugh" are answered here from a
small, fixed library that is safe for everyone in the household. Nothing is
generated, nothing is fetched: the answer comes from the library, so it works
even when the local AI is offline.

Kid-safe filtering is deliberate and explicit: every item is marked kid-safe,
and selection only ever serves items that pass the kid-safe filter. (There are
no non-kid-safe items in the library, but the filter is the gate so the
guarantee holds by construction, not by convention.)
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# The library (deterministic content). Each item is kid-safe by review.
# ---------------------------------------------------------------------------

JOKES: list[dict[str, str]] = [
    {"setup": "Why did the scarecrow win an award?", "punchline": "Because he was outstanding in his field."},
    {"setup": "What do you call a bear with no teeth?", "punchline": "A gummy bear."},
    {"setup": "Why don't skeletons fight each other?", "punchline": "They don't have the guts."},
    {"setup": "What do you call cheese that isn't yours?", "punchline": "Nacho cheese."},
    {"setup": "Why did the bicycle fall over?", "punchline": "Because it was two-tired."},
    {"setup": "What do you call a fake noodle?", "punchline": "An impasta."},
    {"setup": "Why can't you give Elsa a balloon?", "punchline": "Because she will let it go."},
    {"setup": "What did one wall say to the other wall?", "punchline": "I'll meet you at the corner."},
    {"setup": "Why did the math book look so sad?", "punchline": "Because it had too many problems."},
    {"setup": "What do you call a sleeping dinosaur?", "punchline": "A dino-snore."},
    {"setup": "Why do cows wear bells?", "punchline": "Because their horns don't work."},
    {"setup": "What has ears but cannot hear?", "punchline": "A cornfield."},
]

RIDDLES: list[dict[str, str]] = [
    {"question": "What has to be broken before you can use it?", "answer": "An egg."},
    {"question": "I'm tall when I'm young, and I'm short when I'm old. What am I?", "answer": "A candle."},
    {"question": "What has hands but can't clap?", "answer": "A clock."},
    {"question": "What has a head and a tail but no body?", "answer": "A coin."},
    {"question": "What gets wetter the more it dries?", "answer": "A towel."},
    {"question": "What can you catch but not throw?", "answer": "A cold."},
    {"question": "What has many keys but can't open a single lock?", "answer": "A piano."},
    {"question": "What goes up but never comes down?", "answer": "Your age."},
    {"question": "What has words but never speaks?", "answer": "A book."},
    {"question": "What can travel around the world while staying in a corner?", "answer": "A stamp."},
]


def _mark_kid_safe(items: list[dict[str, str]], kind: str) -> list[dict[str, Any]]:
    marked: list[dict[str, Any]] = []
    for item in items:
        entry: dict[str, Any] = dict(item)
        entry["kind"] = kind
        entry["kid_safe"] = True
        marked.append(entry)
    return marked


_LIBRARY: list[dict[str, Any]] = _mark_kid_safe(JOKES, "joke") + _mark_kid_safe(RIDDLES, "riddle")


def kid_safe_items(items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return only items that pass the kid-safe filter.

    This is the explicit filter gate: selection never serves anything that does
    not pass. The bundled library is entirely kid-safe, but the filter is kept
    as a real check so the guarantee is enforced in code.
    """
    source = _LIBRARY if items is None else items
    return [item for item in source if item.get("kid_safe") is True]


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

_LEAD = r"^(?:(?:hey|ok(?:ay)?|alright|jarvis)[,\s]+)*"
_PLEASE = r"(?:\s+(?:please|for\s+me|now))?"

_JOKE_RE = re.compile(
    rf"{_LEAD}(?:"
    r"tell\s+(?:me|us)\s+(?:a\s+)?(?:funny\s+|good\s+|silly\s+|short\s+)?joke"
    r"|(?:say|give\s+(?:me|us)|got|have\s+you\s+got)\s+(?:a\s+)?(?:funny\s+|good\s+|silly\s+|short\s+)?joke"
    r"|make\s+(?:me|us)\s+laugh"
    r"|i\s+(?:want|need)\s+(?:to\s+hear\s+)?(?:a\s+)?joke"
    r"|(?:a\s+)?joke(?:\s+please)?"
    r"|joke\s+time"
    rf"){_PLEASE}\s*[.!?]*$",
    re.IGNORECASE,
)

_RIDDLE_RE = re.compile(
    rf"{_LEAD}(?:"
    r"tell\s+(?:me|us)\s+(?:a\s+)?(?:funny\s+|good\s+|silly\s+|short\s+)?riddle"
    r"|(?:say|give\s+(?:me|us)|got|have\s+you\s+got)\s+(?:a\s+)?(?:funny\s+|good\s+|silly\s+|short\s+)?riddle"
    r"|i\s+(?:want|need)\s+(?:to\s+hear\s+)?(?:a\s+)?riddle"
    r"|(?:a\s+)?riddle(?:\s+please)?"
    r"|riddle\s+(?:me|time)"
    rf"){_PLEASE}\s*[.!?]*$",
    re.IGNORECASE,
)

# "tell me a joke or riddle" / "joke or a riddle"
_EITHER_RE = re.compile(
    rf"{_LEAD}(?:"
    r"tell\s+(?:me|us)\s+(?:a\s+)?(?:joke|riddle)\s+or\s+(?:a\s+)?(?:joke|riddle)"
    r"|(?:joke|riddle)\s+or\s+(?:a\s+)?(?:joke|riddle)"
    rf"){_PLEASE}\s*[.!?]*$",
    re.IGNORECASE,
)

# Questions ABOUT jokes/riddles (not a request to tell one now).
_ASKING_ABOUT = re.compile(
    r"\b(?:why\s+(?:do|are|is|did)|how\s+(?:do|does|did|are)|who\s+(?:wrote|invented|made|told)|"
    r"what\s+is\s+(?:a|the)\s+(?:joke|riddle)|define|meaning\s+of|history\s+of)\b",
    re.IGNORECASE,
)
# "Do you know any jokes about cats?" -> asking about a topic, not a plain request.
_ABOUT_TOPIC = re.compile(r"\b(?:joke|riddle)s?\s+(?:about|on)\b", re.IGNORECASE)


@dataclass(frozen=True)
class JokeAsk:
    kind: str  # "joke" | "riddle" | "either"


def parse(query: str | None) -> JokeAsk | None:
    """Return a JokeAsk when the query is clearly asking for a joke/riddle, else None."""
    text = (query or "").strip()
    if not text or len(text) > 120:
        return None
    lowered = text.lower().strip()
    # Allow plain "what's a good joke?" style requests through; reject other about-questions.
    if _ASKING_ABOUT.search(lowered) and not re.match(
        rf"{_LEAD}what'?s\s+a\s+(?:good\s+|funny\s+)?(?:joke|riddle)\s*\??$",
        lowered,
    ):
        return None
    if _ABOUT_TOPIC.search(lowered):
        return None
    if _EITHER_RE.match(text):
        return JokeAsk(kind="either")
    if _RIDDLE_RE.match(text):
        return JokeAsk(kind="riddle")
    if _JOKE_RE.match(text):
        return JokeAsk(kind="joke")
    # "do you know any jokes?" / "know any good riddles?"
    if re.match(rf"{_LEAD}(?:do\s+you\s+know|know)\s+(?:any\s+|a\s+)?(?:good\s+|funny\s+|silly\s+)?(?:joke|riddle)s?\s*\??$", lowered):
        if "riddle" in lowered:
            return JokeAsk(kind="riddle")
        return JokeAsk(kind="joke")
    # "what's a good joke?" / "what is a good joke?"
    if re.match(rf"{_LEAD}what(?:'?s|\s+is)\s+a\s+(?:good\s+|funny\s+|silly\s+)?(?:joke|riddle)\s*\??$", lowered):
        if "riddle" in lowered:
            return JokeAsk(kind="riddle")
        return JokeAsk(kind="joke")
    return None


# ---------------------------------------------------------------------------
# Selection / formatting
# ---------------------------------------------------------------------------

def _pick(items: list[dict[str, Any]], *, rng: random.Random | None = None) -> dict[str, Any]:
    chooser = rng or random
    return chooser.choice(items)


def format_item(item: dict[str, Any]) -> str:
    if item.get("kind") == "riddle":
        return f"{item['question']} ... {item['answer']}"
    return f"{item['setup']} {item['punchline']}"


def pick_joke(*, rng: random.Random | None = None, kid_safe_only: bool = True) -> dict[str, Any]:
    pool = kid_safe_items() if kid_safe_only else list(_LIBRARY)
    jokes = [i for i in pool if i.get("kind") == "joke"]
    return _pick(jokes or pool, rng=rng)


def pick_riddle(*, rng: random.Random | None = None, kid_safe_only: bool = True) -> dict[str, Any]:
    pool = kid_safe_items() if kid_safe_only else list(_LIBRARY)
    riddles = [i for i in pool if i.get("kind") == "riddle"]
    return _pick(riddles or pool, rng=rng)


def pick_any(*, rng: random.Random | None = None, kid_safe_only: bool = True) -> dict[str, Any]:
    pool = kid_safe_items() if kid_safe_only else list(_LIBRARY)
    return _pick(pool, rng=rng)


def handle(ask: JokeAsk, user_context: dict | None = None, *, rng: random.Random | None = None) -> str:
    """Return a family-friendly joke/riddle answer. Never uses a model or network."""
    _ = user_context
    pool_picker = {"joke": pick_joke, "riddle": pick_riddle, "either": pick_any}[ask.kind]
    item = pool_picker(rng=rng, kid_safe_only=True)
    return format_item(item)
