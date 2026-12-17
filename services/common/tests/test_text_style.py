"""Unit tests for natural-prose sanitization (no em/en dashes or AI-isms)."""
from __future__ import annotations

from services.common.text_style import clean_jarvis_prose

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
