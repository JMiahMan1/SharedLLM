"""Natural-prose sanitizer for Jarvis chat and voice replies.

Prevents em/en dashes and robotic AI-ism filler openers from leaking into
household conversations while keeping code blocks, inline code, URLs, and
jarvis-envelope fences completely untouched.
"""
from __future__ import annotations

import re

# Built via Unicode escapes so source files contain zero literal em/en dashes.
_EM_DASH = "\u2014"
_EN_DASH = "\u2013"

# Split around fenced code blocks (including ```jarvis-envelope) and inline code.
_CODE_SPLIT_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")

# Numeric or time ranges like 22:30<en-dash>06:30 or 5<en-dash>10.
_RANGE_DASH_RE = re.compile(rf"(?<=\d)\s*[{_EN_DASH}{_EM_DASH}]\s*(?=\d)")

# Spaced em/en dashes in prose ("word <dash> word") -> ", ".
_SPACED_EM_RE = re.compile(rf"\s+{_EM_DASH}\s+")
_SPACED_EN_RE = re.compile(rf"\s+{_EN_DASH}\s+")

# Leading sycophantic / canned AI-ism opener sentences or clauses.
_AI_ISM_OPENERS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:you(?:'|\u2019)?re\s+)?absolutely\s+right(?:,\s*[A-Z][a-zA-Z]+)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:that(?:'|\u2019)?s\s+a\s+)?(?:great|excellent|good|fair|wonderful|valid)\s+"
        r"(?:question|point|catch|observation|distinction)(?:,\s*[A-Z][a-zA-Z]+)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^that(?:'|\u2019)?s\s+a\s+fair\s+and\s+useful\s+distinction\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:certainly|of\s+course|sure\s+thing|absolutely)(?:,\s*[A-Z][a-zA-Z]+)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^i\s+hear\s+you(?:\s+loud\s+and\s+clear)?(?:,\s*[A-Z][a-zA-Z]+)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^no\s+worries\s+at\s+all(?:,\s*[A-Z][a-zA-Z]+)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^i(?:'|\u2019)?d\s+be\s+(?:happy|glad|delighted)\s+to\s+help(?:\s+with\s+that)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^thanks?\s+for\s+(?:clarifying|asking|sharing|letting\s+me\s+know)(?:,\s*[A-Z][a-zA-Z]+)?\s*[.!,:;-]+\s*",
        re.IGNORECASE,
    ),
)


def _replace_dashes(chunk: str) -> str:
    if _EM_DASH not in chunk and _EN_DASH not in chunk:
        return chunk
    out = _RANGE_DASH_RE.sub("-", chunk)
    out = _SPACED_EM_RE.sub(", ", out)
    out = _SPACED_EN_RE.sub(" - ", out)
    out = out.replace(_EM_DASH, ", ").replace(_EN_DASH, "-")
    # Clean accidental ", ," or "., " produced by adjacent punctuation.
    out = re.sub(r",\s*,", ",", out)
    out = re.sub(r"([.!?]),\s*", r"\1 ", out)
    return out


def _strip_ai_openers(text: str) -> str:
    """Remove repetitive sycophantic filler openers only when real content follows."""
    stripped = text.lstrip()
    lead_ws = text[: len(text) - len(stripped)]
    current = stripped
    for _ in range(3):
        changed = False
        for pattern in _AI_ISM_OPENERS:
            match = pattern.match(current)
            if not match:
                continue
            remainder = current[match.end() :].lstrip()
            # Never erase the entire message if the opener was the whole reply.
            if len(remainder) >= 12:
                current = remainder[0].upper() + remainder[1:]
                changed = True
                break
        if not changed:
            break
    return lead_ws + current


def clean_jarvis_prose(text: str) -> str:
    """Normalize em/en dashes and strip canned AI-ism openers outside code blocks."""
    if not text or not isinstance(text, str):
        return text or ""
    parts = _CODE_SPLIT_RE.split(text)
    for idx in range(0, len(parts), 2):
        parts[idx] = _replace_dashes(parts[idx])
    if parts:
        parts[0] = _strip_ai_openers(parts[0])
    return "".join(parts)
