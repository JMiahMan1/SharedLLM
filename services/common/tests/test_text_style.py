"""Unit tests for natural-prose sanitization (no em/en dashes or AI-isms)."""
from __future__ import annotations

from services.common.text_style import StreamingProseSanitizer, clean_jarvis_prose

EM = "\u2014"
EN = "\u2013"


def test_replaces_em_and_en_dashes_in_prose_only():
    raw = f"Your bedtime is 22:30{EN}06:30 {EM} no lock right now.\n```json\n{{\"note\": \"keep {EM} inside code\"}}\n```"
    cleaned = clean_jarvis_prose(raw)
    prose, code = cleaned.split("```json", 1)
    assert EM not in prose
    assert EN not in prose
    assert "22:30-06:30" in prose
    assert EM in code


def test_strips_sycophantic_ai_ism_openers_when_body_follows():
    raw = f"You're absolutely right, Jeremiah {EM} I should check Guardian read-only first."
    cleaned = clean_jarvis_prose(raw)
    assert cleaned == "I should check Guardian read-only first."

    raw2 = f"Great question! I hear you loud and clear {EM} telemetry is offline right now."
    cleaned2 = clean_jarvis_prose(raw2)
    assert cleaned2 == "Telemetry is offline right now."


def test_preserves_short_reply_if_nothing_follows_opener():
    assert clean_jarvis_prose("Certainly!") == "Certainly!"
    assert clean_jarvis_prose("No worries at all!") == "No worries at all!"


def _stream(*chunks: str) -> str:
    """Feed chunks through a sanitizer exactly as the gateway would."""
    sz = StreamingProseSanitizer()
    out = [sz.feed(c) for c in chunks]
    out.append(sz.flush())
    return "".join(out)


def test_streaming_sanitizer_replaces_dashes_split_across_chunks():
    # The spaced em dash arrives split across three chunks.
    joined = _stream("It was fine", " " + EM, " really fine")
    assert EM not in joined
    assert ", really fine" in joined

    # A spaced en dash whose leading space lands at the end of a chunk.
    joined2 = _stream("Left side ", EN, " right side")
    assert EN not in joined2
    assert "Left side - right side" in joined2


def test_streaming_sanitizer_handles_numeric_ranges_across_chunks():
    # A range dash split off from both of its numbers.
    assert _stream("Bedtime is 22:30", EN, "06:30 today") == "Bedtime is 22:30-06:30 today"
    assert _stream("Take ", "5", EN, "10 ml") == "Take 5-10 ml"
    # A whole range inside one chunk still becomes a plain hyphen.
    assert _stream(f"between 5{EN}10 minutes") == "between 5-10 minutes"


def test_streaming_sanitizer_preserves_code_blocks_verbatim():
    chunks = (
        "Run this:\n```python\nx = a" + EM + "b  # keep" + EN + "this\n",
        "```\nThen the answer" + EM + "clearly.",
    )
    joined = _stream(*chunks)
    assert "x = a" + EM + "b  # keep" + EN + "this" in joined, "code block must stay verbatim"
    assert "Then the answer, clearly." in joined


def test_streaming_sanitizer_preserves_inline_code_and_fence_markers():
    joined = _stream("use `x " + EM + " y` here, then done")
    assert "`x " + EM + " y`" in joined, "inline code must stay verbatim"
    assert EM not in joined.replace("x " + EM + " y", "")

    # Fence markers themselves must survive so the client still renders code.
    joined2 = _stream("text\n```", "js\nvalue" + EM, "pair\n```\nafter" + EM + "that")
    assert joined2.count("```") == 2
    assert "value" + EM + "pair" in joined2
    assert "after, that" in joined2


def test_streaming_sanitizer_flush_releases_held_tail():
    sz = StreamingProseSanitizer()
    emitted = sz.feed("done" + EN)
    assert emitted == "done", "a trailing dash must be held, not flashed"
    assert sz.flush() == "-"


def test_streaming_sanitizer_empty_and_plain_chunks():
    sz = StreamingProseSanitizer()
    assert sz.feed("") == ""
    assert sz.feed("plain words") == "plain words"
    assert sz.flush() == ""
