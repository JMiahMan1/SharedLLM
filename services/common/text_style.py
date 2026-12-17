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


class StreamingProseSanitizer:
    """Stateful dash sanitizer for streamed chat tokens.

    Tracks fenced code blocks (``` markers) and inline code (backtick pairs)
    across chunk boundaries: text inside code passes through verbatim, prose
    text has Unicode em/en dashes rewritten in real time. A short tail is held
    back whenever it could still become part of a code marker or a dash
    pattern, so a dash split across two chunks never flashes mid-stream. Call
    :meth:`flush` when the stream ends to release whatever is still held.
    """

    #: Longest tail held back while its meaning is still ambiguous. A spaced
    #: dash pattern spans surrounding whitespace plus the dash itself, and a
    #: fence marker is three backticks; digits and spaces inside that window
    #: can all be waiting on what the next chunk adds.
    HOLD_MAX = 8

    _PROSE = "prose"
    _INLINE = "inline"
    _FENCE = "fence"

    def __init__(self) -> None:
        self._buffer = ""
        self._state = self._PROSE

    def feed(self, chunk: str) -> str:
        """Consume one streamed token and return the text safe to emit now."""
        text = str(chunk or "")
        if not text:
            return ""
        self._buffer += text
        out: list[str] = []
        while self._buffer:
            if self._state == self._FENCE:
                progressed = self._feed_fence(out)
            elif self._state == self._INLINE:
                progressed = self._feed_inline(out)
            else:
                progressed = self._feed_prose(out)
            if not progressed:
                break
        return "".join(out)

    def flush(self) -> str:
        """Release everything still held when the stream ends."""
        rest, self._buffer = self._buffer, ""
        if not rest:
            return ""
        return _replace_dashes(rest) if self._state == self._PROSE else rest

    # -- state machine --------------------------------------------------

    def _feed_prose(self, out: list[str]) -> bool:
        buf = self._buffer
        idx = buf.find("`")
        if idx == -1:
            hold = self._ambiguous_tail_len(buf)
            if hold:
                if len(buf) > hold:
                    out.append(_replace_dashes(buf[:-hold]))
                    self._buffer = buf[-hold:]
                return False
            out.append(_replace_dashes(buf))
            self._buffer = ""
            return True
        run = idx
        while run < len(buf) and buf[run] == "`":
            run += 1
        if run == len(buf) and run - idx < 3:
            # A backtick run that reaches the end may still grow into a
            # fence marker, so keep it held with the prose before it.
            if idx:
                out.append(_replace_dashes(buf[:idx]))
                self._buffer = buf[idx:]
            return False
        out.append(_replace_dashes(buf[:idx]))
        if run - idx >= 3:
            out.append("```")
            self._buffer = buf[idx + 3 :]
            self._state = self._FENCE
        else:
            out.append("`")
            self._buffer = buf[idx + 1 :]
            self._state = self._INLINE
        return True

    def _feed_inline(self, out: list[str]) -> bool:
        buf = self._buffer
        newline = buf.find("\n")
        tick = buf.find("`")
        if tick == -1 and newline == -1:
            out.append(buf)
            self._buffer = ""
            return True
        # Like the non-streaming splitter, inline code cannot span a newline:
        # an unclosed run ends at the line break and prose resumes after it.
        if newline != -1 and (tick == -1 or newline < tick):
            out.append(buf[: newline + 1])
            self._buffer = buf[newline + 1 :]
        else:
            out.append(buf[: tick + 1])
            self._buffer = buf[tick + 1 :]
        self._state = self._PROSE
        return True

    def _feed_fence(self, out: list[str]) -> bool:
        buf = self._buffer
        end = buf.find("```")
        if end == -1:
            # Verbatim inside the fence; hold a trailing partial closing
            # marker so "``" plus a later "`" cannot leak out as prose.
            hold = min(len(buf) - len(buf.rstrip("`")), 2)
            if hold:
                if len(buf) > hold:
                    out.append(buf[:-hold])
                    self._buffer = buf[-hold:]
                return False
            out.append(buf)
            self._buffer = ""
            return True
        out.append(buf[: end + 3])
        self._buffer = buf[end + 3 :]
        self._state = self._PROSE
        return True

    @staticmethod
    def _ambiguous_tail_len(buf: str) -> int:
        """Chars at the end that may still join a dash pattern once more arrives."""
        n = 0
        for ch in reversed(buf):
            if ch.isspace() or ch.isdigit() or ch in (_EM_DASH, _EN_DASH):
                n += 1
                if n >= StreamingProseSanitizer.HOLD_MAX:
                    break
            else:
                break
        return n
