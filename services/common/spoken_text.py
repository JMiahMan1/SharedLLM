"""Plain spoken sentences out of anything the model wrote.

Voice satellites and the announcement speakers read text aloud, so Markdown that is only
meaningful to the eye must never reach the speech engine. ``plain_speech`` turns written
markup into the words a voice should say: emphasis, headings, list markers, code fences,
links, tables, emoji and stray symbols become plain sentences, while normal punctuation,
apostrophes, degrees, percent and other units are left for the voice to speak as written.

It runs before ``services.execution.tts._translate_ssmd`` and ``spoken_names.speakable``, so
it must not collapse ``...`` (an SSMD break token), strip ``[word]{props}`` annotations, or
touch the structure pause mark ``\\x02`` -- all three pass through unchanged.
"""
from __future__ import annotations

import re

__all__ = ["plain_speech"]

# The SSMD annotations the TTS reads later (`[word]{props}`): stashed and restored verbatim so the
# cleanup can never mistake one for a citation or a link.
_SSMD_ANNOTATION_RE = re.compile(r"\[([^\[\]]*)\]\{[^{}]*\}")

# A fenced code block (across lines or on one line) is dropped whole; a fence marker left after a
# sentence gate has already cut the code away goes too. Inline code keeps its words without ticks.
_FENCED_BLOCK_RE = re.compile(r"(?s)```[^\n]*\n.*?```")
_FENCED_LINE_RE = re.compile(r"```[^`\n]*```")
_FENCE_MARKER_RE = re.compile(r"(?m)^[ \t]*```.*$")
_FENCE_STRAY_RE = re.compile(r"```[\w+-]*")
_INLINE_CODE_RE = re.compile(r"`([^`\n]*)`")

# Links speak as their text, never their address. Bare URLs speak as the host (no www, no path),
# keeping only trailing sentence punctuation.
_IMAGE_RE = re.compile(r"!\[([^\[\]]*)\]\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
_IMAGE_REF_RE = re.compile(r"!\[([^\[\]]*)\]\[[^\[\]]*\]")
_LINK_RE = re.compile(r"\[([^\[\]]+)\]\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
_LINK_REF_RE = re.compile(r"\[([^\[\]]+)\]\[[^\[\]]*\]")
_ANGLE_URL_RE = re.compile(r"<https?://(?:www\.)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9.-]+)+)[^>\s]*>")
_BARE_URL_RE = re.compile(
    r"https?://(?:www\.)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9.-]+)+)(?:[/?#:][^\s()\[\]{}'\"]*)?"
)
_URL_PUNCT_TAIL_RE = re.compile(r"[.,;:!?\u2026]+$")

# Citations and footnote markers name no one; the footnote definition line is reference material.
_FOOTNOTE_DEF_RE = re.compile(r"(?m)^[ \t]*\[\^\w+\]:[^\n]*$")
_FOOTNOTE_REF_RE = re.compile(r"\[\^\w+\]")
_CITATION_RE = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]")

_HTML_COMMENT_RE = re.compile(r"(?s)<!--.*?-->")
_HTML_TAG_RE = re.compile(r"(?is)</?[A-Za-z][\w:-]*(?:\s[^<>]*)?/?>")

# A multiplication sign between numbers is a word, not emphasis.
_TIMES_RE = re.compile(r"(?<=\d)[ \t]*\*+[ \t]*(?=\d)")

# Emphasis pairs lose their marks, the words stay. A mark not flanked by word characters is
# decorative, so snake_case and (after the times rule) arithmetic survive untouched.
_BOLD_RE = re.compile(r"\*\*(\S(?:[^*]*\S)?)\*\*")
_ITALIC_RE = re.compile(r"(?<![\w\\])\*(\S(?:[^*]*\S)?)\*(?!\w)")
_BOLD_UNDER_RE = re.compile(r"(?<![\w\\])__(\S(?:[^_]*\S)?)__(?!\w)")
_ITALIC_UNDER_RE = re.compile(r"(?<![\w\\])_(\S(?:[^_]*\S)?)_(?!\w)")
_STRIKE_RE = re.compile(r"~~(\S(?:[^~]*\S)?)~~")

_AMP_ENTITY_RE = re.compile(r"&amp;", re.I)
_AMP_RE = re.compile(r"\s*&+\s*")
_ARROW_RE = re.compile(
    r"[ \t]*(?:\-{1,2}>|=>|\u2192|\u2794|\u279c|\u27a4|\u279f|\u21d2|\u21e8|\u27f6|\u21a6)[ \t]*"
)
_SLASH_RE = re.compile(r"(?<=[^\s/])\s+/\s+(?=[^\s/])")

_HEADING_RE = re.compile(r"(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET_RE = re.compile(r"([-*+\u2022\u2023\u2043]|\d{1,3}[.)])[ \t]+(.+)$")

# Pictographs, emoji, flags (with their joiners, selectors and zero-width marks) say nothing aloud.
_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001F0FF"
    "\U0001F100-\U0001F1FF"
    "\U0001F200-\U0001F2FF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U0001FB00-\U0001FBFF"
    "\u2600-\u27BF"
    "\u2B00-\u2BFF"
    "\u2190-\u21FF"
    "\u2300-\u23FF"
    "\u25A0-\u25FF"
    "\u2900-\u297F"
    "\u2049\u203C\u2139\u2122\u21A9\u21AA"
    "\u200B-\u200F\u202A-\u202E\u2060-\u2064\u206A-\u206F\uFE0E\uFE0F\u20E3"
    "]+"
)

# Marks left over after the pairs above: removed only where words do not sit on both sides,
# so a snake_case underscore or a C# hash is kept.
_STRAY_RE = re.compile(r"(?<!\w)[*#`|~_]+|[*#`|~_]+(?!\w)")

_PUNCT_RUN_RE = re.compile(r"([;,!?:]){2,}")
_DOUBLE_DOT_RE = re.compile(r"(?<!\.)\.\.(?!\.)")  # a run of three or more stays an ellipsis
_HSPACE_RE = re.compile(r"[^\S\n]+")
_BLANK_LINE_RE = re.compile(r"\n{2,}")


def _sentence(text: str) -> str:
    """A heading or list item line as its own sentence, with a full stop when it has none."""
    text = text.strip()
    if not text:
        return ""
    return text if text[-1] in ".!?\u2026:" else f"{text}."


def _url_host(match: re.Match) -> str:
    """The host of a bare URL (``www.`` dropped, path and query never), trailing punctuation kept."""
    host = match.group(1).lower()
    host = host[4:] if host.startswith("www.") else host
    tail = _URL_PUNCT_TAIL_RE.search(match.group(0))
    return f"{host}{tail.group(0) if tail else ''}"


def _clean_line(line: str) -> str:
    """One visual line of written text as a spoken line: quotes, tables, headings, list markers."""
    text = line.strip()
    if not text:
        return ""
    if text.startswith(">"):  # blockquote: keep the quoted words, drop the chevrons
        text = text.lstrip(">").strip()
        if not text:
            return ""
    if text.startswith("|") and text.count("|") >= 2:
        cells = [cell.strip() for cell in text.strip("|").split("|")]
        if all(re.fullmatch(r"[-: =]+", cell or " ") for cell in cells):
            return ""  # a table's separator rule says nothing
        return _sentence(", ".join(cell for cell in cells if cell))
    heading = _HEADING_RE.match(text)
    if heading:
        return _sentence(heading.group(2))
    item = _BULLET_RE.match(text)
    if item:
        return _sentence(item.group(2))
    return text


def plain_speech(text: str | None) -> str:
    """``text`` as the plain spoken sentences a voice should say (Markdown and symbols out)."""
    if text is None:
        return ""
    cleaned = str(text)
    if not cleaned.strip():
        return ""
    keep: list[str] = []

    def _stash(match: re.Match) -> str:
        keep.append(match.group(0))
        return f"\x03{len(keep) - 1}\x03"

    cleaned = _SSMD_ANNOTATION_RE.sub(_stash, cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _FENCED_BLOCK_RE.sub(" ", cleaned)
    cleaned = _FENCED_LINE_RE.sub(" ", cleaned)
    cleaned = _FENCE_MARKER_RE.sub(" ", cleaned)
    cleaned = _FENCE_STRAY_RE.sub(" ", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _IMAGE_RE.sub(r"\1", cleaned)
    cleaned = _IMAGE_REF_RE.sub(r"\1", cleaned)
    cleaned = _LINK_RE.sub(r"\1", cleaned)
    cleaned = _LINK_REF_RE.sub(r"\1", cleaned)
    cleaned = _ANGLE_URL_RE.sub(r"\1", cleaned)
    cleaned = _BARE_URL_RE.sub(_url_host, cleaned)
    cleaned = _FOOTNOTE_DEF_RE.sub(" ", cleaned)
    cleaned = _FOOTNOTE_REF_RE.sub(" ", cleaned)
    cleaned = _CITATION_RE.sub(" ", cleaned)
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _TIMES_RE.sub(" times ", cleaned)
    cleaned = _BOLD_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _STRIKE_RE.sub(r"\1", cleaned)
    cleaned = _AMP_ENTITY_RE.sub(" and ", cleaned)
    cleaned = _AMP_RE.sub(" and ", cleaned)
    cleaned = _ARROW_RE.sub(", ", cleaned)
    # An arrow that began a new line becomes a sentence boundary, not a leading comma.
    cleaned = re.sub(r"(?<=[^\n.!?\u2026:])\n[ \t]*,[ \t]*", ". ", cleaned)
    cleaned = re.sub(r"(?<=[.!?\u2026:])\n[ \t]*,[ \t]*", " ", cleaned)
    # Collapse repeated commas from consecutive arrows (e.g. "A -> -> B" -> "A, B").
    cleaned = re.sub(r",[ \t]*(?:,[ \t]*)+", ", ", cleaned, flags=re.MULTILINE)
    # Remove leading/trailing stray commas left by arrows at line edges.
    cleaned = re.sub(r"^[ \t]*,[ \t]*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"[ \t]*,[ \t]*$", "", cleaned, flags=re.MULTILINE)
    cleaned = _SLASH_RE.sub(" or ", cleaned)
    cleaned = "\n".join(_clean_line(line) for line in cleaned.split("\n"))
    cleaned = _EMOJI_RE.sub("", cleaned)
    cleaned = _STRAY_RE.sub(" ", cleaned)
    cleaned = _PUNCT_RUN_RE.sub(r"\1", cleaned)
    cleaned = _DOUBLE_DOT_RE.sub(".", cleaned)
    cleaned = _HSPACE_RE.sub(" ", cleaned)
    cleaned = "\n".join(line for line in cleaned.split("\n") if line.strip())
    cleaned = _BLANK_LINE_RE.sub("\n", cleaned)
    for index, token in enumerate(keep):
        cleaned = cleaned.replace(f"\x03{index}\x03", token)
    return cleaned.strip()
