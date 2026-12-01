import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_text_chars  # noqa: E402


@pytest.mark.unit
def test_repo_has_no_banned_chars() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/check_text_chars.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        "Found banned characters in tracked files:\n" + result.stdout + result.stderr
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "sample",
    [
        "hello \u2014 world",
        "en \u2013 dash",
        "curly \u2018quote\u2019",
        "curly \u201cdouble\u201d",
        "angle \u00abquote\u00bb",
        "wait\u2026",
        "go \u2192 there",
        "bullet \u2022 item",
        "dot \u00b7 sep",
        "sec \u00a7 1",
        "nbsp\u00a0here",
        "zwsp\u200bhere",
    ],
)
def test_banned_char_is_caught(sample: str) -> None:
    violations = check_text_chars.check_text(sample, "sample.py")
    assert len(violations) >= 1


@pytest.mark.unit
def test_allowed_unicode_passes() -> None:
    # Hebrew (with points), Greek, emoji, degree, minus, box-drawing, fractions, check mark
    sample = (
        "\u05e9\u05b8\u05c1\u05dc\u05d5\u05b9\u05dd "
        "\u03b1\u03b2\u03b3 "
        "\U0001f680 "
        "25\u00b0C "
        "x \u2212 y "
        "\u2500\u2502\u2588 "
        "\u00bd \u00d7 \u2713 \u2264 \u2265"
    )
    assert check_text_chars.check_text(sample, "allowed.py") == []


@pytest.mark.unit
def test_zwj_inside_emoji_sequence_passes() -> None:
    # Woman technologist: U+1F469 U+200D U+1F4BB
    sample = "dev = '\U0001f469\u200d\U0001f4bb'"
    assert check_text_chars.check_text(sample, "emoji.py") == []


@pytest.mark.unit
def test_lone_zwj_fails() -> None:
    sample = "sneaky\u200dtext"
    violations = check_text_chars.check_text(sample, "sneaky.py")
    assert len(violations) == 1
    assert "U+200D" in violations[0]
