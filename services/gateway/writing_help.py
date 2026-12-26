"""Shared writing help ("Improve my text") for mail and documents.

One function, :func:`improve_text`, holds every rule the mail route always
had: local model only, the improvement prompt, the protected
names/numbers/dates/links check and the marked changes. Both
``POST /api/mail/improve`` and ``POST /api/documents/improve`` call it, so
there is only one version of the behaviour to keep honest.

Text is never logged or stored. Model busy or down: 503 with a plain
"Try again" sentence. A changed name, number, date or link: 422.
"""
from __future__ import annotations

import difflib
import logging
import re
from collections import Counter

from fastapi import HTTPException

from services.gateway import local_ai
from services.gateway.llm_providers import get_provider, strip_thinking_blocks
from services.gateway.messaging import PRIORITY_LOW

log = logging.getLogger("gateway.writing_help")

#: One paragraph longer than this is refused even when splitting: the model
#: cannot stay honest about names, numbers, dates and links in one huge block.
MAX_SEGMENT = 3000

#: Longest total text the documents route will improve in one request; each
#: paragraph is a separate model call, so an unbounded document would wait
#: forever. The UI only ever sends a selection or a few paragraphs.
MAX_TOTAL = 20000

#: At most this many paragraphs are sent to the model at once; a long document
#: is improved in groups of up to two, not one paragraph after another.
MAX_PARAGRAPHS_PER_CALL = 2

_TOO_LONG = "The text is too long to improve right now. Try a shorter passage."

_KEEP_NOTE = (
    "Some paragraphs kept their original words because the improvement changed "
    "a name, number, date or link."
)


def _changed_fact(original: str, improved: str) -> str:
    """The first link, address, number or name the improved text lost, changed or made up, or ``""``.

    Links, addresses and numbers must be the same ones, equally often. A name must still be there; writing
    one the person wrote in small letters with a capital ("monday", "robin") is what they asked for.
    """
    before, after = _exact_facts(original), _exact_facts(improved)
    for fact in [*(before - after), *(after - before)]:
        return fact
    words_after = set(re.findall(r"\w+", improved))
    for name in _names(original):
        if name not in words_after:
            return name
    words_before = {word.casefold() for word in re.findall(r"\w+", original)}
    return next((name for name in _names(improved) if name.casefold() not in words_before), "")


def _exact_facts(text: str) -> Counter[str]:
    """Links, mail addresses and numbers (dates and times are numbers too)."""
    links = [link.rstrip(".,;:!?)\"'") for link in re.findall(r"https?://\S+|www\.\S+|\S+@\S+", text)]
    return Counter([*links, *re.findall(r"\d+", text)])


def _names(text: str) -> list[str]:
    """Capitalized words in the middle of a sentence, in any alphabet: not at its start, not after a line
    break or a greeting's comma, and not ``I`` or very short words."""
    tokens: list[str] = []
    for match in re.finditer(r"\b\w+\b", text, re.UNICODE):
        word = match.group(0)
        start = match.start()
        if start == 0:
            continue
        if word == "I" or len(word) <= 2:
            continue
        if not (word[0].isupper() and word[1:].islower()):
            continue
        prev = _char_before(text, start)
        if prev in ".!?:\n\r":
            continue
        if prev == ",":
            comma_pos = text.rfind(",", 0, start)
            if comma_pos >= 0:
                before = text[:comma_pos].rstrip()
                last_word = before.split()[-1] if before.split() else ""
                if last_word.lower() in _GREETING_WORDS:
                    continue
        tokens.append(word)
    return tokens


#: Short greeting/closing words: a capitalized word right after one of these
#: followed by a comma is being addressed, not a mid-sentence name.
_GREETING_WORDS = frozenset({
    "hi", "hello", "hey", "dear", "good", "thanks", "thank", "regards",
    "best", "cheers", "sincerely", "yours", "morning", "evening", "afternoon",
})


def _char_before(text: str, pos: int) -> str:
    """The nearest non-space character before ``pos``, or ``''``."""
    i = pos - 1
    while i >= 0 and text[i] in " \t":
        i -= 1
    return text[i] if i >= 0 else ""


def _marked_changes(original: str, improved: str) -> list[dict[str, str | int]]:
    """Word-level change spans between original and improved text.

    Compares words and spaces so that one changed word is one change. Positions
    refer to the original text so the UI can mark the exact span. Handles words
    added at the start, middle and end without reading past the buffer.
    """

    def tokenize(s: str) -> list[tuple[int, int, str]]:
        return [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", s)]

    before, after = tokenize(original), tokenize(improved)
    matcher = difflib.SequenceMatcher(None, [t[2] for t in before], [t[2] for t in after], autojunk=False)
    marked: list[dict[str, str | int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        new = improved[after[j1][0]:after[j2 - 1][1]] if j2 > j1 else ""
        if i2 > i1:
            start, end = before[i1][0], before[i2 - 1][1]
        elif i1 < len(before):  # words added before an existing one
            start = end = before[i1][0]
            new += improved[after[j2 - 1][1]:after[j2][0]]
        else:  # words added at the end
            start = end = before[-1][1] if before else 0
            new = improved[after[j1 - 1][1]:after[j1][0]] + new if j1 else new
        marked.append({"start": start, "end": end, "original": original[start:end], "improved": new})
    return marked


async def improve_text(text: str, *, source: str) -> dict:
    """Improve ``text`` with the household's local model; the shared payload.

    Texts at or under :data:`MAX_SEGMENT` characters are improved in one call,
    exactly as the mail route always behaved. Longer texts are improved
    paragraph by paragraph (split on newlines); a paragraph whose answer breaks
    the protected-token rule keeps the writer's original words and adds a note
    instead of refusing the whole text.
    """
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="No text to improve")
    if len(text) > MAX_TOTAL:
        raise HTTPException(status_code=422, detail=_TOO_LONG)

    segments = text.split("\n")
    if any(len(segment) > MAX_SEGMENT for segment in segments):
        raise HTTPException(status_code=422, detail=_TOO_LONG)

    if len(text) <= MAX_SEGMENT:
        improved_text = await _improve_once(text, source=source)
        return {
            "ok": True,
            "improved": improved_text,
            "marked": _marked_changes(text, improved_text),
            "notes": [],
        }

    # Long text: improve up to two paragraphs at a time so every model call
    # works on a piece small enough to stay honest about names, numbers,
    # dates and links. A paragraph whose answer breaks the protected-token
    # rule keeps the writer's own words and adds one note once.
    out: list[str] = []
    notes: list[str] = []
    kept = 0
    i = 0
    while i < len(segments):
        batch = segments[i:i + MAX_PARAGRAPHS_PER_CALL]
        i += MAX_PARAGRAPHS_PER_CALL
        batch_text = "\n".join(batch)
        try:
            improved_batch = await _improve_once(batch_text, source=source)
            out.append(improved_batch)
        except HTTPException as exc:
            if exc.status_code != 422:
                raise
            # The model changed something protected in this paragraph. The
            # writer's own words are already correct: keep them and say so.
            out.append(batch_text)
            kept += 1
    if kept:
        notes.append(_KEEP_NOTE)
    improved_text = "\n".join(out)
    return {
        "ok": True,
        "improved": improved_text,
        "marked": _marked_changes(text, improved_text),
        "notes": notes,
    }


async def _improve_once(text: str, *, source: str) -> str:
    """One model call: improve ``text`` or refuse with 422/503. Never logs it."""
    from services.gateway.main import get_assistant_model, get_llm_settings

    settings = await get_llm_settings()

    # Writing help stays on the local model: text is never sent to a cloud model.
    if not local_ai.uses_local_llm(settings):
        raise HTTPException(
            status_code=503,
            detail="Choose a local model in Admin > LLM Settings before improving text.",
        )

    provider = await get_provider(settings)
    model = await get_assistant_model()

    # Prompt the model to improve while keeping meaning/tone/language/length.
    messages = [
        {
            "role": "system",
            "content": (
                "You improve text while preserving the writer's meaning, tone, "
                "language and length. Never change names, numbers, dates, links, "
                "quoted mail, code or signatures. Return only the improved text, "
                "no analysis, no conversation, no prefixes."
            ),
        },
        {"role": "user", "content": text},
    ]

    try:
        # Scale the token budget to the text's length so the improvement is not
        # silently cut off by the model's output limit.
        num_predict = min(4000, max(512, len(text) * 2))
        improved = await provider.generate(
            model=model,
            messages=messages,
            options={
                "temperature": 0.35,
                "num_predict": num_predict,
                "priority": PRIORITY_LOW,
                "queue_timeout": 60.0,
                "request_source": source,
            },
        )
    except Exception as exc:
        # Never log the text being improved: log only the exception type name.
        log.warning("improve LLM call failed: %s", type(exc).__name__)
        detail = str(exc).strip()
        transient = (
            isinstance(exc, TimeoutError)
            or re.search(r"\bHTTP\s+(?:429|502|503|504)\b", detail) is not None
            or any(
                token in detail.lower()
                for token in (
                    "benchmark_busy",
                    "queue_timeout",
                    "no slots available",
                    "no llama-server slots",
                    "temporarily unavailable",
                    "waiting for model",
                    "model is currently loading",
                )
            )
        )
        from services.gateway.llm_providers import SlotBusyError

        if isinstance(exc, SlotBusyError) or transient:
            raise HTTPException(
                status_code=503,
                detail="The model is busy or unavailable right now. Try again.",
            ) from exc
        raise HTTPException(
            status_code=503,
            detail="The model is busy or unavailable right now. Try again.",
        ) from exc

    improved_text = strip_thinking_blocks(improved or "").strip()
    if not improved_text:
        raise HTTPException(
            status_code=503,
            detail="The model did not answer. Try again.",
        )

    # When the answer stopped because of the output limit, refuse with 503.
    done_reason = getattr(provider, "last_done_reason", None) or getattr(
        provider, "last_finish_reason", None
    )
    if done_reason == "length":
        raise HTTPException(
            status_code=503,
            detail="The improvement was cut off by the model limit. Try again.",
        )

    # --- Protected elements must survive unchanged ---------------------------
    # A changed name, number, date or link: refuse with 422.
    changed = _changed_fact(text, improved_text)
    if changed:
        raise HTTPException(
            status_code=422,
            detail=f'The suggestion changed "{changed}", so it was thrown away. Try again.',
        )

    return improved_text
