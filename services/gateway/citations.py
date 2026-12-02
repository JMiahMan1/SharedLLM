"""Citation verification for Raven research reports.

A research report is only trustworthy when every URL and every line number it
cites points at something the mission actually fetched. This module is pure: the
agent loop records fetched sources here, then asks :func:`verify_citations`
whether a finished report is backed by them.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit, urlunsplit

# Per-source and per-mission limits for fetched text kept for verification.
MAX_SOURCE_BYTES = 200 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

# Sentinel stored instead of text when a URL was known to be a dead page.
DEAD_SOURCE = "\x00__dead_page__"

# A workspace/sandbox read only proves the lines the mission actually saw. Such
# a source keeps its real lines in place and fills every unshown line with this
# marker, so a later citation of an unshown line is refused. The trailing
# sentinel distinguishes a partially observed workspace file from a full web
# fetch without shifting any real line number.
UNREAD_LINE = "\x00__workspace_line_not_read__"
WORKSPACE_READ_TAIL = "\x00__workspace_read__"

# A requested URL that auto-resolved to another: value is this prefix + the
# resolved URL's normalized key. The citation layer expands it to the real text,
# so citing either the requested or the resolved URL verifies.
ALIAS_PREFIX = "\x00__alias__"

# Synthetic source key holding the mission query. The user's own log lines and
# requirements are legitimate evidence, so quoting them is a verified citation.
MISSION_SOURCE_KEY = "mission://query"

# Stop holding a report after this many citation reviews; report the rest instead.
MAX_CITATION_HOLDS = 3

UNVERIFIED_CITATIONS_HEADING = "## Unverified citations"

# Auto-corrected invented quotes are recorded here, so a delivered report says
# which code blocks the mission replaced with the real fetched span.
CORRECTIONS_HEADING = "## Corrections"

_FENCE_RE = re.compile(
    r"```(?P<info>[^\n]*)\n(?P<body>.*?)```",
    re.DOTALL,
)

# A fence's own recommendation, not a claim about a source: "Example:",
# "Suggested change:", "Proposed fix:", "Sketch:", "Pseudo-code:".
_EXAMPLE_LABEL_RE = re.compile(
    r"(?im)^\s*(?:example|suggested\s+change|proposed\s+fix|sketch|pseudo-?code)\b"
)
_EXAMPLE_INFO_STRINGS = frozenset({
    "example", "suggestion", "suggested", "suggested-change", "suggested_change",
    "proposed", "proposed-fix", "sketch", "pseudo", "pseudocode", "pseudo-code",
})

_LANGUAGE_BY_EXT = {
    "py": "python", "pyi": "python", "js": "javascript", "jsx": "jsx",
    "ts": "typescript", "tsx": "tsx", "go": "go", "rs": "rust",
    "java": "java", "kt": "kotlin", "rb": "ruby", "php": "php",
    "lua": "lua", "c": "c", "cc": "cpp", "cpp": "cpp", "h": "c",
    "hpp": "cpp", "cs": "csharp", "swift": "swift", "scala": "scala",
    "sh": "bash", "bash": "bash", "zsh": "bash", "sql": "sql",
    "json": "json", "yaml": "yaml", "yml": "yaml", "toml": "toml",
    "html": "html", "css": "css", "scss": "css", "xml": "xml",
}

_GITHUB_BLOB_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+)/blob/([^/?#]+)/([^?#]+)",
    re.IGNORECASE,
)

_URL_RE = re.compile(r"(?:https?|bible|calibre|workspace)://[^\s<>)\]\"'`]+", re.IGNORECASE)
_FRAGMENT_LINES_RE = re.compile(r"#L(?P<start>\d+)(?:\s*-\s*L?(?P<end>\d+))?", re.IGNORECASE)

_EXT = (
    r"(?:py|pyi|js|jsx|ts|tsx|go|rs|java|kt|rb|php|lua|c|cc|cpp|h|hpp|cs|"
    r"swift|scala|sh|bash|zsh|sql|md|txt|rst|json|ya?ml|toml|ini|cfg|html|"
    r"css|scss|vue|svelte|xml)"
)
_FILE = r"[\w./@+\-]+"

# A tilde is a guessed line location only when tied to a line reference: after
# "line(s)" (optionally ":") even when markdown emphasis/code wraps the word or
# its colon, directly before "L" + digits, or after a file path and ":" / "#".
# A bare "~395" is ordinary prose ("waits ~15 seconds"). Underscores are word
# characters to regex, so the leading edge uses an alphanumeric lookbehind
# instead of \b to keep `_line_` while still excluding words like "deadline".
_TILDE_MD_MARKER = r"(?:`+|_{1,2}|\*{1,2})"
_TILDE_LINE_RANGE = r"\d+(?:\s*-\s*(?:L\s*)?\d+)?"
_TILDE_LINE_RE = re.compile(
    rf"(?:(?<![A-Za-z0-9]){_TILDE_MD_MARKER}?\s*lines?\s*"
    rf"{_TILDE_MD_MARKER}?\s*:?\s*{_TILDE_MD_MARKER}?\s*"
    rf"~\s*(?:L\s*)?{_TILDE_LINE_RANGE}"
    rf"|~\s*L\s*{_TILDE_LINE_RANGE}"
    rf"|{_FILE}\.{_EXT}(?::|#)\s*~\s*(?:L\s*)?{_TILDE_LINE_RANGE})"
    r"(?!\.\d)",
    re.IGNORECASE,
)

_HEDGE_RE = re.compile(
    r"(?:approximate(?:ly)?\s+location|approximately\s+line|around\s+line|"
    r"~\s*line|likely\s+(?:in|at)|probably\s+(?:in|at))"
    rf"|{_TILDE_LINE_RE.pattern}",
    re.IGNORECASE,
)

# A query that asks for evidence makes citations mandatory, not merely optional.
# "a URL for every claim" is the same demand as "cite every claim", so a URL
# *per claim* counts. The bare word "URL" does not: "find the URL of the school
# calendar" is an ordinary lookup, not a demand for cited evidence.
_REQUIRED_CITATION_RE = re.compile(
    r"\bcite[ds]?\b|\bcitations?\b|\bline numbers?\b|\bsources?\b|\bwith references\b"
    r"|\burls?\s+for\s+(?:each|every|all)\b|\bwith\s+(?:source\s+)?urls?\b",
    re.IGNORECASE,
)

# Headings that summarise a report rather than assert new sourced claims.
# Anchored at the start of the heading (after stripping numbering) so that
# "## 3. Recommendations for slow single-core clients" is NOT exempt.
_SUMMARY_HEADING_RE = re.compile(
    r"^(?:executive\s+summary|summary|overview|key\s+findings|"
    r"tl;?dr|abstract|conclusions?|"
    r"table\s+of\s+contents|contents|sources|references|"
    r"unverified\s+citations|recommendations?)\s*(?:[:\-]|$)",
    re.IGNORECASE,
)


def _is_summary_heading(heading: str) -> bool:
    bare = re.sub(
        r"^\s*(?:\d+(?:\.\d+)*[.)]?|[ivx]+[.)])\s+",
        "",
        heading.strip(),
        flags=re.IGNORECASE,
    )
    return bool(_SUMMARY_HEADING_RE.match(bare))

# A pure bibliography heading. Anchored so "Source code analysis" stays gated.
_SOURCE_LIST_SECTION_RE = re.compile(
    r"^\s*(?:references?|sources?|bibliography|works\s+cited)\s*$",
    re.IGNORECASE,
)

# A section that points at the mission text as its evidence.
_MISSION_REFERENCE_RE = re.compile(
    r"\b(?:the\s+)?mission\s+(?:description|query|text|brief|requirements?|"
    r"log|logs|output|transcript|prompt|request)\b|"
    r"\bthe\s+mission\s+(?:says|asks|states|reported|shows)\b|"
    r"\bas\s+(?:specified|described|stated|reported|provided|shown)\s+in\s+the\s+mission\b|"
    r"\b(?:the\s+)?(?:user'?s?|provided|supplied)\s+(?:log|logs|output|transcript)\b",
    re.IGNORECASE,
)

# An inline quote the report attributes to a source (backticks or double quotes).
_QUOTED_SPAN_RE = re.compile(
    r"`(?P<backtick>[^`\n]{8,})`"
    r"|\"(?P<double>[^\"\n]{8,})\""
    r"|\u201c(?P<curly>[^\u201d\n]{8,})\u201d"
)

# "**Source:** ...", "Sources:", "- Reference: ..." lines.
_SOURCE_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?(?:sources?|references?)(?:\*\*)?\s*"
    r"(?:read|used|consulted)?\s*[:\-]\s*(?P<value>.*)$",
    re.IGNORECASE,
)

_BACKTICK_RE = re.compile(r"`(?P<content>[^`\n]+)`")
_HEADING_RE = re.compile(r"^##\s+(?P<title>.+?)\s*$")

# The message the agent loop repeats when a report is ready to submit.
CITATIONS_OK_MESSAGE = "CITATIONS OK: call MissionCompleteRequest now."

_FILE_LINE_RE = re.compile(
    rf"(?P<file>{_FILE}\.{_EXT}):(?P<start>\d+)(?:\s*[-\u2013]\s*(?P<end>\d+))?",
    re.IGNORECASE,
)
_LINES_OF_RE = re.compile(
    rf"\blines?\s+(?P<start>\d+)(?:\s*[-\u2013]\s*(?P<end>\d+))?\s+"
    rf"(?:of|in)\s+[`\"']?(?P<file>{_FILE}\.{_EXT})",
    re.IGNORECASE,
)
_FILE_LINES_RE = re.compile(
    rf"[`\"']?(?P<file>{_FILE}\.{_EXT})[`\"']?\s*(?:[:,]\s*)?"
    rf"\blines?\s+(?P<start>\d+)(?:\s*[-\u2013]\s*(?P<end>\d+))?",
    re.IGNORECASE,
)
_FILE_MENTION_RE = re.compile(rf"{_FILE}\.{_EXT}", re.IGNORECASE)
_LINE_MENTION_RE = re.compile(r"\blines?\s+\d+", re.IGNORECASE)
_CODE_PATH_RE = re.compile(
    rf"^(?P<path>[\w./@+\-]*/[\w./@+\-]*\.{_EXT})$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CitationProblem:
    """One unsupported claim in a report, with the fix the model should apply."""

    kind: str
    message: str
    fix: str = ""

    @property
    def detail(self) -> str:
        # Kept as an alias so callers can treat problems like execution details.
        return self.message

    def __str__(self) -> str:
        text = " ".join(str(self.message or "").split())
        fix = " ".join(str(self.fix or "").split())
        return f"{text} Fix: {fix}" if fix else text


def is_dead_source(text: str | None) -> bool:
    """True when ``text`` is the marker stored for a URL known to be a dead page."""

    return text == DEAD_SOURCE


def is_alias_source(text: str | None) -> bool:
    """True when ``text`` points at another URL's fetched text."""

    return isinstance(text, str) and text.startswith(ALIAS_PREFIX)


def is_workspace_read_source(text: str | None) -> bool:
    """True when ``text`` was recorded from workspace/sandbox reads."""

    return isinstance(text, str) and bool(text) and text.splitlines()[-1] == WORKSPACE_READ_TAIL


def unseen_lines(text: str | None, start: int, end: int) -> list[int]:
    """Line numbers in ``[start, end]`` that no recorded read displayed.

    Web fetches and SourceQuote results have full text, so nothing is unseen.
    Workspace reads use :data:`UNREAD_LINE` for every line the mission did not
    see; asking for those lines is never enough to verify a citation.
    """

    if not is_workspace_read_source(text):
        return []
    lines = (text or "").splitlines()[:-1]
    missing: list[int] = []
    for number in range(max(1, start), min(end, len(lines)) + 1):
        if lines[number - 1] == UNREAD_LINE:
            missing.append(number)
    return missing


def github_raw_url(url: str) -> str | None:
    """Return the raw.githubusercontent.com equivalent of a GitHub blob URL."""

    match = _GITHUB_BLOB_RE.match((url or "").strip())
    if not match:
        return None
    owner, repo, ref, path = match.groups()
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"


def normalize_url(url: str) -> str:
    """Normalize a URL so blob/raw views of one file compare equal.

    Lowercases scheme/host/path/query, drops fragments and default ports, folds
    ``www.`` and a trailing slash, and rewrites GitHub blob links to raw links.
    """

    raw = (url or "").strip().strip("<>()[]{}\"'")
    if not raw:
        return ""
    raw = github_raw_url(raw) or raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return re.sub(r"\s+", " ", raw).lower()
    if not parts.scheme or not parts.netloc:
        return re.sub(r"\s+", " ", raw).lower()

    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    host = re.sub(r":(?:80|443)$", "", host)
    path = (parts.path or "/").rstrip("/") or "/"
    # The fragment is a line locator, not part of the fetched resource.
    return urlunsplit((parts.scheme.lower(), host, path.lower(), parts.query.lower(), ""))


def _source_bytes(text: str) -> int:
    return len(text.encode("utf-8", "ignore"))


def record_source(
    sources: dict[str, str],
    url: str,
    text: str | None,
) -> str | None:
    """Remember fetched text for ``url``, honoring per-source and total caps.

    Returns the exact text now stored (after capping; the existing text when the
    URL was already fetched), or ``None`` when the URL was unusable or the total
    budget was exhausted. Callers that persist the source must use this value so
    the file's line N is the same line N cited.
    """

    key = normalize_url(url)
    if not key:
        return None
    existing = sources.get(key)
    if existing is not None and not is_dead_source(existing) and not is_alias_source(existing):
        return existing

    payload = str(text or "")
    used = sum(
        _source_bytes(value)
        for value in sources.values()
        if not is_dead_source(value)
    )
    allowed = min(MAX_SOURCE_BYTES, max(0, MAX_TOTAL_BYTES - used))
    if allowed <= 0:
        return None
    encoded = payload.encode("utf-8", "ignore")
    if len(encoded) > allowed:
        payload = encoded[:allowed].decode("utf-8", "ignore")
    sources[key] = payload
    return payload


def record_dead_source(sources: dict[str, str], url: str) -> None:
    """Remember that ``url`` is a dead page; a later real fetch may replace it."""

    key = normalize_url(url)
    if not key:
        return
    existing = sources.get(key)
    if existing is not None and not is_dead_source(existing) and not is_alias_source(existing):
        return
    sources[key] = DEAD_SOURCE


def record_url_alias(
    sources: dict[str, str],
    requested_url: str,
    resolved_url: str,
) -> None:
    """Treat ``requested_url`` as an alias of a URL that was actually fetched.

    A dead URL that auto-resolved to a working one is not unfetched: the report
    may cite either spelling without the citation gate flagging it.
    """

    requested_key = normalize_url(requested_url)
    resolved_key = normalize_url(resolved_url)
    if not requested_key or not resolved_key or requested_key == resolved_key:
        return
    existing = sources.get(requested_key)
    if existing is not None and not is_dead_source(existing) and not is_alias_source(existing):
        return
    if resolved_key not in sources:
        return
    sources[requested_key] = f"{ALIAS_PREFIX}{resolved_key}"


def _resolved_alias_value(sources: dict[str, str], key: str) -> str | None:
    """Follow an alias marker to the fetched text it points at (None if broken)."""
    value = sources.get(key)
    seen = {key}
    while is_alias_source(value):
        target = value[len(ALIAS_PREFIX):]
        if target in seen:
            return None
        seen.add(target)
        value = sources.get(target)
    return value


def _resolved_alias_target(sources: dict[str, str], key: str) -> str:
    """Follow an alias to the canonical key holding the text (else ``key``)."""
    value = sources.get(key)
    seen = {key}
    while is_alias_source(value):
        target = value[len(ALIAS_PREFIX):]
        if target in seen or target not in sources:
            return key
        seen.add(target)
        key = target
        value = sources.get(key)
    return key


def _matched_suffix_keys(
    sources: dict[str, str], want: str, base_name: str | None
) -> list[str]:
    """Canonical keys of recorded sources whose path matches ``want``.

    A key matches when its path equals ``want``, ends with ``/want``, or, when
    ``base_name`` is given, its last path component equals that name. Alias
    keys collapse onto the target they point at, so an alias and its target
    count once. More than one distinct target is ambiguity: the callers must
    refuse rather than which of the two recorded files a citation meant.
    """

    matches: list[str] = []
    targets: set[str] = set()
    for key, text in sources.items():
        if is_dead_source(text):
            continue
        path = urlsplit(key).path.lower().lstrip("/")
        ok = (
            path == want
            or (bool(want) and path.endswith("/" + want))
            or (base_name is not None and path.rsplit("/", 1)[-1] == base_name)
        )
        if not ok:
            continue
        target = _resolved_alias_target(sources, key)
        if target in targets:
            continue
        targets.add(target)
        matches.append(target if not is_dead_source(sources.get(target)) else key)
    return matches


def _strip_leading_dot_slash(raw: str) -> str:
    """Strip leading ./ and / prefixes without dropping a dotfile name."""
    return re.sub(r"^(?:\./|/)+", "", str(raw or ""))


def _source_path_suffix_key(sources: dict[str, str], file_ref: str) -> str | None:
    """The canonical key of a fetched file resolved by path suffix.

    Two recorded files matching the same suffix are ambiguous: refuse.
    """

    want = _strip_leading_dot_slash((file_ref or "").replace("\\", "/").strip().strip("`\"'")).lower()
    if not want:
        return None
    matches = _matched_suffix_keys(sources, want, None)
    return matches[0] if len(matches) == 1 else None


def resolve_quote_source(
    sources: dict[str, str],
    source: str,
) -> tuple[str, str] | None:
    """Return ``(canonical_key, fetched_text)`` for ``source``, or None.

    Accepts a fetched URL (blob or raw spelling), the mission sentinel
    (``mission://query``), or a fetched file path resolved by path suffix.
    """
    raw = str(source or "").strip()
    if not raw:
        return None
    if raw.lower().startswith("mission://"):
        key = raw
        text = sources.get(key)
        if text is None:
            key = next((k for k in sources if k.lower() == raw.lower()), raw)
            text = sources.get(key)
        if text is None or is_dead_source(text) or is_alias_source(text):
            if text is not None and is_alias_source(text):
                target = _resolved_alias_target(sources, key)
                resolved = sources.get(target)
                if resolved is not None and not is_dead_source(resolved):
                    return target, resolved
            return None
        return key, text
    key = normalize_url(raw)
    if key and key in sources:
        if is_dead_source(sources[key]):
            return None
        target = _resolved_alias_target(sources, key)
        text = sources.get(target)
        if text is not None and not is_dead_source(text):
            return target, text
        return None
    suffix_key = _source_path_suffix_key(sources, raw)
    if suffix_key is None:
        return None
    text = sources.get(suffix_key)
    if text is None or is_dead_source(text):
        return None
    return suffix_key, text


def _fence_language(source: str, fallback: str = "") -> str:
    """The fenced-block language for a source URL/path, else ``fallback``."""
    path = urlsplit(source).path
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    language = _LANGUAGE_BY_EXT.get(ext)
    if language:
        return language
    first = fallback.strip().split()[0].lower() if fallback.strip() else ""
    return first


def _fence(content: str, language: str = "") -> str:
    """A ready-to-paste fenced block; the fence grows if the code has backticks."""
    fence = "```"
    while fence in content:
        fence += "`"
    return f"{fence}{language}\n{content.rstrip()}\n{fence}"


def _source_quote_call(
    source: str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
    find: str | None = None,
) -> str:
    """The exact SourceQuoteRequest call that would quote this span."""
    payload: dict[str, object] = {"source": source}
    if find is not None:
        payload["find"] = find
        payload["context_lines"] = 15
    else:
        payload["start_line"] = start_line
        payload["end_line"] = end_line
    return f"SourceQuoteRequest({json.dumps(payload, ensure_ascii=False)})"


# A find string with any of these is worth trying as a regex if it did not match
# literally. `|` is the common case (models ask for "ping|pong|keepalive").
_REGEX_FIND_CHARS = frozenset("|*+?()[]{}^$\\.")


def _quote_find_matches(
    lines: list[str], needle: str, lo: int, hi: int
) -> tuple[list[int], bool]:
    """0-based indices in ``lo..hi`` (1-based, inclusive) matching *needle*.

    Returns the matches and whether the regex fallback found them. A literal,
    case-insensitive match always wins; regex is only tried when the literal is
    absent and the string looks like a pattern. An invalid pattern is ignored
    rather than raised, so a half-typed regex degrades to literal-only.
    """
    folded = needle.casefold()
    normalized = _normalize_line(needle).casefold()
    literal = [
        index
        for index in range(lo - 1, hi)
        if folded in lines[index].casefold()
        or (normalized and normalized in _normalize_line(lines[index]).casefold())
    ]
    if literal:
        return literal, False
    if not any(char in needle for char in _REGEX_FIND_CHARS):
        return [], False
    try:
        pattern = re.compile(needle, re.IGNORECASE)
    except re.error:
        return [], False
    return [index for index in range(lo - 1, hi) if pattern.search(lines[index])], True


def quote_source(
    sources: dict[str, str],
    source: str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
    find: str | None = None,
    context_lines: int = 15,
) -> dict:
    """Copy exact fetched lines as a ready-to-paste fence plus its citation.

    ``source`` is a URL the mission fetched, ``mission://query``, or a fetched
    file path. Give either ``start_line``/``end_line`` (1-based, inclusive) or
    ``find`` (a literal snippet such as ``def _keepalive_loop``, or a regex such
    as ``ping|pong|keepalive``). Find mode is case-insensitive, searches only
    inside a given range, and returns up to the first 10 matches with context
    and their line numbers. When nothing matches but the range is valid, the
    range is returned with a note so the model gets lines instead of an error
    it can only retry.
    """
    raw_source = str(source or "").strip()
    resolved = resolve_quote_source(sources, raw_source)
    if resolved is None:
        return {
            "status": "ERROR",
            "message": (
                f"Source was never fetched: {raw_source or '(missing)'}. "
                "Fetch it first (raw.githubusercontent.com for GitHub files), then call "
                "SourceQuoteRequest with that exact URL."
            ),
        }
    key, text = resolved
    lines = text.splitlines()
    if is_workspace_read_source(text):
        # The trailing sentinel is bookkeeping, not a source line.
        lines = lines[:-1]
    if not lines:
        return {"status": "ERROR", "message": f"Fetched source {key} has no text to quote."}

    range_given = start_line is not None or end_line is not None
    lo = hi = None
    if range_given:
        try:
            lo = int(start_line) if start_line is not None else 0
            hi = int(end_line) if end_line is not None else lo
        except (TypeError, ValueError):
            return {
                "status": "ERROR",
                "message": "start_line and end_line must be integers (1-based, inclusive).",
            }
        if lo < 1 or hi < lo or hi > len(lines):
            return {
                "status": "ERROR",
                "message": f"Line range L{lo or '?'}-L{hi or '?'} is outside {key} (1-{len(lines)}).",
            }
        missing = unseen_lines(text, lo, hi)
        if missing:
            return {
                "status": "ERROR",
                "message": (
                    f"Lines {_unseen_note(missing)} of {key} were not shown by any workspace read. "
                    "Read those lines again before quoting them."
                ),
            }

    needle = str(find) if find is not None and str(find).strip() else ""
    note = ""
    matched_lines: list[int] = []
    plain_single = False
    if needle:
        try:
            half = max(0, int(context_lines))
        except (TypeError, ValueError):
            half = 15
        searchable = [
            "" if line == UNREAD_LINE else line for line in lines
        ]
        found, used_regex = _quote_find_matches(
            searchable, needle, lo if lo is not None else 1, hi if hi is not None else len(lines)
        )
        if not found:
            if not range_given:
                return {
                    "status": "ERROR",
                    "message": f"'{needle}' was not found in {key}. Use start_line/end_line with a range inside 1-{len(lines)}.",
                }
            # A dead end the model cannot fix by retrying the same call: hand
            # back the lines it already asked for instead of another error.
            note = f"'{needle}' was not found; showing L{lo}-L{hi} instead."
            start, end = lo, hi
        else:
            matched_lines = [index + 1 for index in found]
            if len(found) == 1 and not used_regex:
                # Preserve the original single-literal result exactly, including
                # its message and context, now with case-insensitive matching.
                plain_single = True
                start = max(lo if lo is not None else 1, found[0] + 1 - half)
                end = min(hi if hi is not None else len(lines), found[0] + 1 + half)
            else:
                # Several matches: one exact span covers the first 10 matches
                # plus their context; the message lists every shown line number
                # and how many there were in total. If that span would be too
                # large, quote only a window around the first match so the model
                # can ask for any other match by start_line/end_line.
                shown = found[:10]
                start = max(lo if lo is not None else 1, shown[0] + 1 - half)
                end = min(hi if hi is not None else len(lines), shown[-1] + 1 + half)
                max_span = max(2 * half + 1, 120)
                if end - start + 1 > max_span:
                    start = max(lo if lo is not None else 1, shown[0] + 1 - half)
                    end = min(hi if hi is not None else len(lines), shown[0] + 1 + half)
                    note = (
                        "Matches are far apart; showing a window around the first match. "
                        "Ask for any other match by start_line/end_line."
                    )
    else:
        start = lo if lo is not None else 0
        end = hi if hi is not None else start

    body = "\n".join(lines[start - 1:end])
    citation = f"{key}#L{start}-L{end}"
    language = _fence_language(key)
    if needle and matched_lines and not plain_single:
        shown_numbers = matched_lines[:10]
        listed = ", ".join(f"L{n}" for n in shown_numbers)
        found_note = (
            f"Found {len(matched_lines)} match{'es' if len(matched_lines) != 1 else ''} "
            f"for '{needle}' in {key}: {listed}"
        )
        if len(matched_lines) > len(shown_numbers):
            found_note += f" (showing first {len(shown_numbers)} of {len(matched_lines)})"
        matched_text = "\n".join(f"L{n}: {lines[n - 1].strip()}" for n in shown_numbers)
        message = (
            f"{found_note}.\nMatching lines:\n{matched_text}\n"
            f"Paste the fenced block and cite {citation}."
        )
        if note:
            message = f"{note}\n{message}"
    else:
        message = f"Exact lines L{start}-L{end} of {key}. Paste the fenced block and cite {citation}."
        if note:
            message = f"{note} {message}"

    result = {
        "status": "SUCCESS",
        "message": message,
        "source": key,
        "start_line": start,
        "end_line": end,
        "citation": citation,
        "quote": _fence(body, language),
        "content": body,
    }
    if needle:
        result["find"] = needle
        result["match_count"] = len(matched_lines)
        result["matches"] = matched_lines
    return result


def record_mission_source(sources: dict[str, str], query: str | None) -> None:
    """Remember the mission query itself as a citable source ("mission")."""

    text = str(query or "").strip()
    if not text:
        return
    sources[MISSION_SOURCE_KEY] = text


def _cited_urls(report_md: str) -> list[str]:
    urls: list[str] = []
    for match in _URL_RE.finditer(report_md or ""):
        url = match.group(0).rstrip(".,;:!?)]}")
        if url:
            urls.append(url)
    return urls


def _line_refs(report_md: str) -> list[tuple[str, int, int]]:
    refs: list[tuple[str, int, int]] = []
    for regex in (_FILE_LINE_RE, _LINES_OF_RE, _FILE_LINES_RE):
        for match in regex.finditer(report_md or ""):
            start = int(match.group("start"))
            end = int(match.group("end") or start)
            refs.append((match.group("file"), start, end))
    return refs


def _fragment_refs(report_md: str) -> list[tuple[str, int, int, str]]:
    """Return ``(url, start, end, raw)`` for ``#L120-L140`` locators."""

    refs: list[tuple[str, int, int, str]] = []
    for match in _FRAGMENT_LINES_RE.finditer(report_md or ""):
        line_start = report_md.rfind("\n", 0, match.start()) + 1
        prefix = report_md[line_start:match.start()]
        url_match = re.search(r"(?:https?|bible|calibre|workspace)://[^\s<>)\]\"'`]+$", prefix, re.IGNORECASE)
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        refs.append((url_match.group(0) if url_match else "", start, end, match.group(0)))
    return refs


def _source_file(sources: dict[str, str], file_ref: str) -> str | None:
    """Resolve ``file_ref`` by path suffix (or basename) to a source's text.

    Several recorded files matching the same reference are ambiguous: refuse
    rather than verify a citation that may point at the wrong file.
    """

    want = _strip_leading_dot_slash(file_ref.replace("\\", "/")).lower()
    if not want:
        return None
    matches = _matched_suffix_keys(sources, want, want.rsplit("/", 1)[-1])
    return _resolved_alias_value(sources, matches[0]) if len(matches) == 1 else None


def _source_file_suffix(sources: dict[str, str], file_ref: str) -> str | None:
    """Resolve ``file_ref`` by path suffix only (never by bare basename).

    A citation of ``aiosendspin/server/server.py`` must match the raw URL of
    that exact file. Matching any fetched file with the same basename would let
    ``src/player/__init__.py`` pass just because some other ``__init__.py`` was
    fetched, which is precisely the wrong source. Two recorded files matching
    the same suffix are ambiguous: refuse.
    """

    want = _strip_leading_dot_slash(file_ref.replace("\\", "/").strip().strip("`\"'")).lower()
    if not want:
        return None
    matches = _matched_suffix_keys(sources, want, None)
    return _resolved_alias_value(sources, matches[0]) if len(matches) == 1 else None


def _backticked_code_paths(text: str) -> list[str]:
    """Backticked file paths that contain a directory and a code extension."""

    paths: list[str] = []
    for match in _BACKTICK_RE.finditer(text or ""):
        candidate = match.group("content").strip()
        if _CODE_PATH_RE.match(candidate):
            paths.append(candidate)
    return paths


def _report_sections(report_md: str) -> list[tuple[str, str]]:
    """Split a report into ``(heading, body)`` for its top-level ``##`` sections.

    Headings inside fenced code blocks are not sections. Text before the first
    ``##`` heading belongs to no section and is not checked.
    """

    sections: list[tuple[str, str]] = []
    title: str | None = None
    body: list[str] = []
    in_fence = False
    for line in (report_md or "").splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if not in_fence:
            match = _HEADING_RE.match(line)
            if match:
                if title is not None:
                    sections.append((title, "\n".join(body)))
                title = match.group("title")
                body = []
                continue
        if title is not None:
            body.append(line)
    if title is not None:
        sections.append((title, "\n".join(body)))
    return sections


_BIBLE_REF_TAIL_RE = re.compile(r"^(?P<book>.+?)-(?P<chapter>\d+)-(?P<start>\d+)-(?P<end>\d+)$")
_BIBLE_REF_SINGLE_RE = re.compile(r"^(?P<book>.+?)-(?P<chapter>\d+)-(?P<verse>\d+)$")
_BIBLE_REF_CHAPTER_RE = re.compile(r"^(?P<book>.+?)-(?P<chapter>\d+)$")


def _bible_ref_from_source_key(key: str) -> tuple[str, int, int, int] | None:
    raw = str(key or "").strip()
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    if scheme != "bible":
        return None
    host = (parts.netloc or "").lower()
    path = [unquote(p) for p in (parts.path or "").split("/") if p]
    if host in {"votd", "search"}:
        return None
    ref_slug = (
        (path[1] if len(path) >= 2 else "")
        if host in {"study-notes", "study_notes"}
        else (path[0] if path else "")
    )
    ref_slug = str(ref_slug or "").strip().lower()
    ref_slug = re.sub(r"[\s:]+", "-", ref_slug)
    ref_slug = re.sub(r"[^a-z0-9\-]+", "-", ref_slug).strip("-")
    if not ref_slug:
        return None
    match = _BIBLE_REF_TAIL_RE.match(ref_slug)
    if match:
        book = match.group("book")
        chapter = int(match.group("chapter"))
        start = int(match.group("start"))
        end = int(match.group("end"))
        if end < start:
            start, end = end, start
        return book, chapter, start, end
    match = _BIBLE_REF_SINGLE_RE.match(ref_slug)
    if match:
        book = match.group("book")
        chapter = int(match.group("chapter"))
        verse = int(match.group("verse"))
        return book, chapter, verse, verse
    match = _BIBLE_REF_CHAPTER_RE.match(ref_slug)
    if match:
        book = match.group("book")
        chapter = int(match.group("chapter"))
        return book, chapter, 1, 999
    return None


def _bible_book_pattern(book_slug: str) -> str:
    words = [w for w in re.split(r"[^a-z0-9]+", str(book_slug or "").lower()) if w]
    if not words:
        return ""
    return r"\s+".join(re.escape(w) for w in words)


def _fetched_bible_refs(sources: dict[str, str]) -> list[tuple[str, str, int, int, int]]:
    refs: list[tuple[str, str, int, int, int]] = []
    for key, value in (sources or {}).items():
        if is_dead_source(value) or is_alias_source(value):
            continue
        parsed = _bible_ref_from_source_key(key)
        if parsed is None:
            continue
        book, chapter, start, end = parsed
        refs.append((key, book, chapter, start, end))
    return refs


def _section_fetched_bible_citation_keys(section: str, sources: dict[str, str]) -> set[str]:
    body = section or ""
    if not body:
        return set()
    cited: set[str] = set()
    for key, book_slug, chapter, start, end in _fetched_bible_refs(sources):
        book_pat = _bible_book_pattern(book_slug)
        if not book_pat:
            continue
        # Match "Book Chapter:Verse", "Book Chapter:Start-End", or whole-chapter "Book Chapter".
        ref_re = re.compile(
            rf"\b{book_pat}\s+{chapter}\s*:\s*(?P<start>\d+)(?:\s*[-\u2013\u2014]\s*(?P<end>\d+))?\b",
            re.IGNORECASE,
        )
        matched = False
        for match in ref_re.finditer(body):
            m_start = int(match.group("start"))
            m_end = int(match.group("end") or m_start)
            lo, hi = (m_start, m_end) if m_end >= m_start else (m_end, m_start)
            if lo <= end and hi >= start:
                cited.add(key)
                matched = True
                break
        if not matched and start == 1 and end == 999:
            chapter_re = re.compile(rf"\b{book_pat}\s+{chapter}\b(?!\s*:)", re.IGNORECASE)
            if chapter_re.search(body):
                cited.add(key)
    return cited


def _section_has_verified_citation(section: str, sources: dict[str, str]) -> bool:
    """True when a section cites at least one fetched URL or fetched file path."""

    for url in _cited_urls(section):
        text = _resolved_alias_value(sources, normalize_url(url))
        if text is not None and not is_dead_source(text):
            return True
    for file_ref, _start, _end in _line_refs(section):
        if _source_file_suffix(sources, file_ref) is not None:
            return True
    for file_ref in _backticked_code_paths(section):
        if _source_file_suffix(sources, file_ref) is not None:
            return True
    if any(
        _source_file_suffix(sources, file_ref) is not None
        for file_ref in _FILE_MENTION_RE.findall(section)
    ):
        return True
    # The mission text is a source: a section that attributes a quote to "the
    # mission description" is verified when the quote really appears there.
    mission_text = sources.get(MISSION_SOURCE_KEY) or sources.get(
        normalize_url(MISSION_SOURCE_KEY)
    )
    if mission_text and _MISSION_REFERENCE_RE.search(section):
        normalized_mission = _normalize_line(mission_text)
        for match in _QUOTED_SPAN_RE.finditer(section):
            quote = next((value for value in match.groups() if value), "")
            normalized_quote = _normalize_line(quote)
            if normalized_quote and normalized_quote in normalized_mission:
                return True
    return bool(_section_fetched_bible_citation_keys(section, sources))


_METADATA_RE = re.compile(
    r"^\*?\*?[\w\s\-.]{1,40}\*?\*?\s*:\s*.+$",
    re.IGNORECASE,
)


def _is_metadata_only_section(body: str) -> bool:
    """True when a section body contains only metadata lines, rules, or is empty.

    Metadata lines match ``**Key:** value`` or ``Key: value``; horizontal rules
    (``---``) and blank lines are also allowed.  Anything substantive makes the
    section a claiming section that needs citations.
    """
    for line in (body or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == "---":
            continue
        if _METADATA_RE.match(stripped):
            continue
        return False
    return True


def _is_subtitle_section(index: int, heading: str, body: str) -> bool:
    """True for an H2 that is a subtitle, not a claiming section.

    A ``##`` line directly under the H1 with no body of its own is a subtitle
    (e.g. "## Music Assistant 2.10.9 + aiosendspin + Echo Dot 3"), not a
    section with claims that need citations.  A body made entirely of metadata
    lines (``**Date:**``, ``---``, blank lines) is also treated as a title block.
    """

    title = (heading or "").strip()
    if index == 0 and len(title) <= 120:
        return not body.strip() or _is_metadata_only_section(body)
    return False


def citations_required(query: str, report_only: bool = False) -> bool:
    """True when a mission's report must carry verified citations.

    Report-only research always requires them; any mission whose query asks for
    citations, sources, references or line numbers requires them too.
    """

    return bool(report_only) or bool(_REQUIRED_CITATION_RE.search(query or ""))


def citation_write_feedback(
    problems: list[CitationProblem],
    limit: int = 10,
) -> str:
    """The observation shown after a gated report is written."""

    problems = list(problems or [])
    if not problems:
        return CITATIONS_OK_MESSAGE
    lines = [
        f"CITATION CHECK FAILED ({len(problems)} problem(s)). Fix every item below "
        "and write the report again:"
    ]
    for index, problem in enumerate(problems[:limit], 1):
        lines.append(f"{index}. {problem}")
    if len(problems) > limit:
        lines.append(f"... and {len(problems) - limit} more problem(s).")
    return "\n".join(lines)


def append_unverified_section(
    report_md: str,
    problems: list[CitationProblem],
    corrections: list[str] | None = None,
) -> str:
    """Append the Unverified citations appendix and any correction notes.

    Existing sections are never duplicated, so a salvage re-run is idempotent.
    """
    report = report_md or ""
    problems = list(problems or [])
    corrections = list(corrections or [])
    if not problems and not corrections:
        return report
    if problems and UNVERIFIED_CITATIONS_HEADING not in report:
        report = report.rstrip() + "\n\n" + unverified_citations_section(problems)
    if corrections and CORRECTIONS_HEADING not in report:
        report = report.rstrip() + "\n\n" + corrections_section(corrections)
    return report


def corrections_section(corrections: list[str]) -> str:
    """Render the note that says which invented quotes were replaced."""
    lines = [
        CORRECTIONS_HEADING,
        "",
        "Invented code quotes were replaced automatically with the exact fetched spans:",
    ]
    for correction in corrections:
        lines.append(f"- {correction}")
    return "\n".join(lines).rstrip() + "\n"


def salvage_report(
    report_md: str,
    problems: list[CitationProblem],
    sources: dict[str, str],
) -> str:
    """Replace invented quotes in a report being delivered, then note them.

    Called only when the citation-hold budget is spent: the report may go out,
    but it must not carry code that no fetched source contains.
    """
    updated, corrections = replace_invented_code_quotes(report_md, sources)
    if corrections:
        # Re-verify so the appendix lists only what is still unsupported.
        problems = verify_citations(updated, sources, require_citations=True)
    return append_unverified_section(updated, problems, corrections=corrections)


def _line_count(text: str) -> int:
    lines = text.splitlines()
    if is_workspace_read_source(text):
        lines = lines[:-1]
    return len(lines) or 1


def _fmt_range(start: int, end: int) -> str:
    return str(start) if start == end else f"{start}-{end}"


def _unseen_note(numbers: list[int]) -> str:
    """Compact ``L1, L3-L5`` description of lines no mission read displayed."""

    if not numbers:
        return ""
    spans: list[str] = []
    first = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        spans.append(f"L{first}" if first == previous else f"L{first}-L{previous}")
        first = previous = number
    spans.append(f"L{first}" if first == previous else f"L{first}-L{previous}")
    return ", ".join(spans)


def _source_lines(text: str, start: int, end: int, tolerance: int = 3) -> list[str]:
    """Return the source lines in ``[start-tolerance, end+tolerance]`` (1-based)."""
    all_lines = text.splitlines()
    if is_workspace_read_source(text):
        all_lines = all_lines[:-1]
    lo = max(1, start - tolerance)
    hi = min(len(all_lines), end + tolerance)
    return all_lines[lo - 1:hi]


def _has_matching_fence(
    report_md: str,
    ref: str,
    start: int,
    end: int,
    cited_lines: list[str],
    source_text: str | None,
) -> tuple[bool, int]:
    """Return (True, 0) when no fenced block in the same section mismatches.

    Each fence is judged only against the citation that owns it (within ±6
    lines before or after).  Quoted lines shorter than 12 chars are ignored.
    When a mismatch is found, returns ``(False, actual_line)`` where
    ``actual_line`` is the 1-based line number in the source of the first
    non-trivial quoted line that was found anywhere in the source.
    """
    ref_lower = ref.lower()
    report_lines = (report_md or "").splitlines()
    _HEADING_RE_LOCAL = re.compile(r"^##\s+(?P<title>.+?)\s*$")

    # Walk report lines once, tracking section indices and fenced blocks.
    section_idx = 0
    fences: list[tuple[int, int, int, str]] = []
    in_fence = False
    fence_body: list[str] = []
    fence_open = 0
    for i, line in enumerate(report_lines):
        if line.strip().startswith("```"):
            if not in_fence:
                in_fence = True
                fence_body = []
                fence_open = i
            else:
                in_fence = False
                fences.append((section_idx, fence_open, i, "\n".join(fence_body)))
        elif in_fence:
            fence_body.append(line)
        elif _HEADING_RE_LOCAL.match(line):
            section_idx += 1

    # Find every citation occurrence whose line contains ref and "l{start}".
    occurrences: list[tuple[int, int]] = []
    for i, line in enumerate(report_lines):
        if ref_lower in line.lower() and f"l{start}" in line.lower():
            sec = 0
            for j in range(i):
                if report_lines[j].strip().startswith("```"):
                    continue
                if _HEADING_RE_LOCAL.match(report_lines[j]):
                    sec += 1
            occurrences.append((i, sec))

    # For each occurrence, find its owned fence in the same section.
    owned_fences: set[int] = set()
    for i, occ_sec in occurrences:
        best_fence: int | None = None
        best_dist = float("inf")
        for fi, (f_sec, open_line, close_line, _body) in enumerate(fences):
            if f_sec != occ_sec:
                continue
            dist_above = 0 <= i - close_line <= 6
            dist_below = 0 <= open_line - i <= 6
            if not (dist_above or dist_below):
                continue
            d = min(
                (i - close_line if dist_above else 7),
                (open_line - i if dist_below else 7),
            )
            if d < best_dist:
                best_dist = d
                best_fence = fi
        if best_fence is not None:
            owned_fences.add(best_fence)

    # Check each owned fence (deduped).
    for fi in owned_fences:
        _f_sec, _open, _close, body_text = fences[fi]
        quoted = [q for q in _code_lines(body_text) if len(q) >= 12]
        if not quoted:
            continue
        matched = any(
            q in _normalize_line(_strip_line_number(c))
            for q in quoted
            for c in cited_lines
        )
        if matched:
            continue
        actual_line = _find_first_quoted_line(source_text, quoted)
        return False, actual_line

    return True, 0


def _find_first_quoted_line(source_text: str | None, lines: list[str]) -> int:
    """Return the 1-based source line of the first quoted line found anywhere.

    Quoted lines are checked in fence order; the first one that matches
    anywhere in the source determines the reported line number.
    Short quoted lines are still locatable so the error message can point
    to their actual position.
    """
    if source_text is None:
        return 0
    all_lines = source_text.splitlines()
    for quoted in lines:
        if not quoted:
            continue
        for i, line in enumerate(all_lines):
            normalized = _normalize_line(_strip_line_number(line))
            if quoted in normalized:
                return i + 1
    return 0


def _has_location_ref(text: str) -> bool:
    return bool(
        _FILE_MENTION_RE.search(text)
        or _LINE_MENTION_RE.search(text)
        or _FRAGMENT_LINES_RE.search(text)
        or _TILDE_LINE_RE.search(text)
    )


def _normalize_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strip_line_number(line: str) -> str:
    """Remove a leading line-number prefix like ``  346| `` or ``346| ``."""
    return re.sub(r"^\s*\d+\|\s?", "", line)


def _code_lines(block: str) -> list[str]:
    lines: list[str] = []
    for line in block.splitlines():
        normalized = _normalize_line(line)
        if len(normalized) < 3:
            continue
        if not re.search(r"[A-Za-z0-9]", normalized):
            continue
        lines.append(normalized)
    return lines


def _is_labeled_example(report_md: str, match: re.Match, info: str) -> bool:
    """True when a fence is the report's own example, not a source quote.

    A label on either of the two lines before the fence, or an info string of
    ``example``/``suggestion``, marks the block as a recommendation.
    """
    info_token = (info or "").strip().split()[0].lower() if (info or "").strip() else ""
    if info_token in _EXAMPLE_INFO_STRINGS:
        return True
    prefix = report_md[:match.start()]
    preceding = "\n".join(prefix.splitlines()[-2:])
    return bool(_EXAMPLE_LABEL_RE.search(preceding))


def _fenced_blocks(report_md: str):
    """Yield ``(match, info, body)`` for every fenced block in a report."""
    for match in _FENCE_RE.finditer(report_md or ""):
        yield match, match.group("info"), match.group("body")


def _code_identity(block: str) -> str | None:
    """The function/class name a quoted block claims to show."""
    for line in block.splitlines():
        stripped = line.strip()
        match = re.match(r"(?:async\s+)?def\s+([A-Za-z_]\w*)", stripped)
        if not match:
            match = re.match(r"class\s+([A-Za-z_]\w*)", stripped)
        if match:
            return match.group(1)
    return None


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _definition_span(lines: list[str], index: int) -> tuple[int, int]:
    """The 0-based inclusive span of the definition starting at ``index``."""
    base = _indent_of(lines[index])
    end = index
    for probe in range(index + 1, len(lines)):
        line = lines[probe]
        stripped = line.strip()
        if not stripped:
            end = probe
            continue
        if _indent_of(line) <= base:
            # A closing bracket belongs to a multi-line signature; anything
            # else at the definition's indentation starts the next statement.
            if stripped[0] in ")]}":
                end = probe
                continue
            break
        end = probe
    return index, end


@dataclass(frozen=True)
class QuoteMatch:
    """A real span of fetched text that best matches an invented block."""

    source: str
    start_line: int
    end_line: int
    overlap: float

    @property
    def citation(self) -> str:
        return f"{self.source}#L{self.start_line}-L{self.end_line}"

    def request(self) -> str:
        return _source_quote_call(
            self.source, start_line=self.start_line, end_line=self.end_line
        )


def find_quote_match(
    block: str,
    sources: dict[str, str],
    *,
    min_overlap: float = 0.4,
) -> QuoteMatch | None:
    """Find the best fetched span for a block that failed the quote check.

    A span with the same function/class name wins even when the block's own
    body was garbled; otherwise the best sliding-window line overlap at or
    above ``min_overlap`` is used.
    """
    block_lines = _code_lines(block)
    if len(block_lines) < 3:
        return None
    identity = _code_identity(block)
    best_named: QuoteMatch | None = None
    best_overlap: QuoteMatch | None = None
    window = len(block_lines)

    for raw_key, text in (sources or {}).items():
        if is_dead_source(text) or is_alias_source(text) or not text:
            continue
        key = _resolved_alias_target(sources, raw_key)
        resolved_text = _resolved_alias_value(sources, key)
        if resolved_text is None or is_dead_source(resolved_text) or is_alias_source(resolved_text):
            continue
        source_lines = [
            "" if line in (UNREAD_LINE, WORKSPACE_READ_TAIL) else line
            for line in resolved_text.splitlines()
        ]
        normalized = [_normalize_line(line) for line in source_lines]
        if not source_lines:
            continue

        if identity:
            name_re = re.compile(rf"\b(?:def|class)\s+{re.escape(identity)}\b")
            for index, line in enumerate(normalized):
                if not name_re.search(line):
                    continue
                start, end = _definition_span(source_lines, index)
                span = [_normalize_line(value) for value in source_lines[start:end + 1]]
                hits = sum(
                    1
                    for wanted in block_lines
                    if any(wanted in candidate or candidate in wanted for candidate in span if candidate)
                )
                candidate = QuoteMatch(key, start + 1, end + 1, hits / len(block_lines))
                if best_named is None or candidate.overlap > best_named.overlap:
                    best_named = candidate

        for start in range(0, max(1, len(source_lines) - window + 1)):
            span = normalized[start:start + window]
            if not span:
                continue
            hits = sum(
                1
                for wanted in block_lines
                if any(wanted in candidate or candidate in wanted for candidate in span if candidate)
            )
            overlap = hits / len(block_lines)
            if overlap < min_overlap:
                continue
            candidate = QuoteMatch(key, start + 1, start + len(span), overlap)
            if best_overlap is None or candidate.overlap > best_overlap.overlap:
                best_overlap = candidate

    if best_named is not None and (identity and best_named.overlap > 0):
        return best_named
    if best_overlap is not None:
        # A garbled block often matches a window in the middle of a function;
        # quote the whole enclosing definition rather than a fragment.
        key = best_overlap.source
        source_lines = (sources.get(key) or "").splitlines()
        start, end = _expand_to_definition(
            source_lines, best_overlap.start_line - 1, best_overlap.end_line - 1
        )
        return QuoteMatch(key, start + 1, end + 1, best_overlap.overlap)
    return None


def _expand_to_definition(lines: list[str], start: int, end: int) -> tuple[int, int]:
    """Grow a matched window out to the definition that encloses it."""
    definition_re = re.compile(r"^\s*(?:async\s+)?def\s+\w+|^\s*class\s+\w+")
    first = next((line for line in lines[start:end + 1] if line.strip()), "")
    base = _indent_of(first)
    for index in range(start, -1, -1):
        line = lines[index]
        if not definition_re.match(line):
            continue
        if _indent_of(line) <= base:
            return _definition_span(lines, index)
        break
    return start, end


def auto_correct_hint(match: QuoteMatch) -> str:
    """The exact instruction a citation hold gives for an invented block."""
    return (
        f"Replace this block with lines L{match.start_line}-L{match.end_line} "
        f"of {match.source} ({match.request()})"
    )


def replace_invented_code_quotes(
    report_md: str,
    sources: dict[str, str],
) -> tuple[str, list[str]]:
    """Replace every invented source quote with the real fetched span.

    Returns ``(updated_report, corrections)``. Only fenced blocks that are not
    labeled examples and that fail the same 60 % quote check are touched.
    """
    report = report_md or ""
    fetched_lines = [
        _normalize_line(line)
        for text in (sources or {}).values()
        if not is_dead_source(text) and not is_alias_source(text)
        for line in str(text).splitlines()
        if _normalize_line(line)
    ]
    parts: list[str] = []
    corrections: list[str] = []
    last = 0
    for match, info, block in _fenced_blocks(report):
        lines = _code_lines(block)
        if len(lines) < 3 or _is_labeled_example(report, match, info):
            continue
        hits = sum(1 for line in lines if any(line in fetched for fetched in fetched_lines))
        if hits / len(lines) >= 0.6:
            continue
        found = find_quote_match(block, sources)
        if found is None:
            # A delivered report must never carry code no fetched source
            # contains. With no real span to substitute, drop the block and say
            # why rather than keep the invention.
            parts.append(report[last:match.start()])
            parts.append(
                "> Removed an invented code quote: no fetched source contains it.\n"
            )
            last = match.end()
            corrections.append(
                "Removed an invented code block because no fetched source "
                "contains a matching span."
            )
            continue
        source_text = _resolved_alias_value(sources, found.source) or sources.get(found.source, "")
        body = "\n".join(str(source_text).splitlines()[found.start_line - 1:found.end_line])
        replacement = _fence(body, _fence_language(found.source, info))
        parts.append(report[last:match.start()])
        parts.append(replacement)
        last = match.end()
        corrections.append(
            f"Replaced an invented code block with lines L{found.start_line}-L{found.end_line} "
            f"of {found.source} ({found.citation})."
        )
    if not corrections:
        return report, []
    parts.append(report[last:])
    return "".join(parts), corrections


def verify_citations(
    report_md: str,
    sources: dict[str, str],
    *,
    require_citations: bool = False,
    required_items: list[str] | None = None,
) -> list[CitationProblem]:
    """Return every citation in ``report_md`` that ``sources`` cannot support.

    With ``require_citations=True`` the report must also *carry* evidence: every
    claiming section needs a verified citation, source lines must name a URL or
    file, and backticked file paths must resolve to a fetched source.
    """

    problems: list[CitationProblem] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, message: str, fix: str) -> None:
        clean_message = " ".join(str(message or "").split())
        key = (kind, clean_message)
        if key in seen:
            return
        seen.add(key)
        problems.append(CitationProblem(kind=kind, message=clean_message, fix=fix))

    report = report_md or ""
    sources = _prepare_sources(sources)

    # (a) Every cited URL must have been fetched, and must not be a dead page.
    for url in dict.fromkeys(_cited_urls(report)):
        key = normalize_url(url)
        if not key:
            continue
        source = _resolved_alias_value(sources, key)
        if source is None:
            fetch_url = github_raw_url(url) or url
            add(
                "unfetched_url",
                f"Cited URL was never fetched: {url}",
                f"Fetch {fetch_url} and cite what it actually says, or remove the claim.",
            )
        elif is_dead_source(source):
            add(
                "unfetched_url",
                f"Cited URL returned 404: {url}",
                f"Remove {url} or find the correct path; do not cite a dead page.",
            )

    # (b) Line citations must name a fetched file and stay inside it.
    for file_ref, start, end in dict.fromkeys(_line_refs(report)):
        label = f"{file_ref}:{_fmt_range(start, end)}"
        source = _source_file(sources, file_ref)
        if source is None:
            add(
                "unfetched_line_source",
                f"Line citation {label} has no fetched source.",
                "Fetch the file (use raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>) "
                "and cite exact lines, or remove the claim.",
            )
            continue
        length = _line_count(source)
        if start < 1 or end < start or end > length:
            add(
                "line_range",
                f"Line citation {label} exceeds the fetched file ({length} lines).",
                f"Cite a line range within 1-{length}, or fetch the current file and re-check the lines.",
            )
            continue
        # A workspace read is evidence only for the lines it displayed.
        missing = unseen_lines(source, start, end)
        if missing:
            add(
                "unseen_line_source",
                f"Line citation {label} was not shown by any read ({_unseen_note(missing)}).",
                "Read those exact lines again (WorkspaceFileReadRequest with offset_lines, "
                "or a shell read such as sed -n 'A,Bp' FILE), then cite them or remove the claim.",
            )

    # Line fragments (#L120-L140) on an existing fetched URL.
    for url, start, end, raw in dict.fromkeys(_fragment_refs(report)):
        key = normalize_url(url)
        source = _resolved_alias_value(sources, key) if key else None
        if source is None or is_dead_source(source):
            # Detector (a) reports the URL; this reports the line citation itself
            # so a report cannot treat a dead link's line range as sourced.
            where = f" on {url}" if url else ""
            add(
                "unfetched_line_source",
                f"Line locator {raw}{where} has no fetched source.",
                f"Fetch {url} (raw.githubusercontent.com for GitHub files) and cite exact lines, or remove the line citation."
                if url
                else "Fetch the file this line locator refers to and cite it with its URL, or remove the line citation.",
            )
            continue
        length = _line_count(source)
        if start < 1 or end < start or end > length:
            add(
                "line_range",
                f"Line locator {raw} on {url} exceeds the fetched file ({length} lines).",
                f"Cite a line range within 1-{length}, or fetch the current file and re-check the lines.",
            )
            continue
        missing = unseen_lines(source, start, end)
        if missing:
            add(
                "unseen_line_source",
                f"Line locator {raw} on {url} was not shown by any read ({_unseen_note(missing)}).",
                "Read those exact lines again, then cite them or remove the line citation.",
            )

    # (b2) Line citations within bounds must have their quoted code actually
    # present in the cited range (±3 lines tolerance).
    for file_ref, start, end in dict.fromkeys(_line_refs(report)):
        source = _source_file(sources, file_ref)
        if source is None:
            continue
        length = _line_count(source)
        if start < 1 or end < start or end > length:
            continue
        if unseen_lines(source, start, end):
            continue
        # Find the section containing this citation and its fenced blocks.
        cited_lines = _source_lines(source, start, end, tolerance=3)
        matched, actual_line = _has_matching_fence(report, file_ref, start, end, cited_lines, source)
        if not matched:
            label = f"{file_ref}:{_fmt_range(start, end)}"
            if actual_line:
                add(
                    "line_range_mismatch",
                    f"Line citation {label} does not contain the quoted code; it is at L{actual_line}.",
                    f"Cite L{actual_line} (SourceQuoteRequest gives exact lines).",
                )
            else:
                add(
                    "line_range_mismatch",
                    f"Line citation {label} cites code not found in the cited range.",
                    f"Fetch the file and verify the quoted code appears within lines {start}-{end}; "
                    "adjust the line range or remove the claim.",
                )

    for url, start, end, raw in dict.fromkeys(_fragment_refs(report)):
        key = normalize_url(url)
        source = _resolved_alias_value(sources, key) if key else None
        if source is None or is_dead_source(source):
            continue
        length = _line_count(source)
        if start < 1 or end < start or end > length:
            continue
        if unseen_lines(source, start, end):
            continue
        cited_lines = _source_lines(source, start, end, tolerance=3)
        matched, actual_line = _has_matching_fence(report, url, start, end, cited_lines, source)
        if not matched:
            where = f" on {url}" if url else ""
            if actual_line:
                add(
                    "line_range_mismatch",
                    f"Line locator {raw}{where} does not contain the quoted code; it is at L{actual_line}.",
                    f"Cite L{actual_line} (SourceQuoteRequest gives exact lines).",
                )
            else:
                add(
                    "line_range_mismatch",
                    f"Line locator {raw}{where} cites code not found in the cited range.",
                    f"Fetch {url} and verify the quoted code appears within lines {start}-{end}; "
                    "adjust the line range or remove the claim.",
                )

    # (c) Hedged locations are guesses, not citations.
    for line in report.splitlines():
        if not _HEDGE_RE.search(line) or not _has_location_ref(line):
            continue
        add(
            "hedged",
            f"Hedged location: {line.strip()[:300]}",
            "Do not guess: fetch the file and cite the exact lines, or remove the location claim.",
        )

    # (d) Fenced blocks presented as source quotes must appear in fetched text.
    fetched_lines = [
        _normalize_line(line)
        for text in sources.values()
        if not is_dead_source(text) and not is_alias_source(text)
        for line in text.splitlines()
        if line not in (UNREAD_LINE, WORKSPACE_READ_TAIL) and _normalize_line(line)
    ]
    for fence_match, info, block in _fenced_blocks(report):
        if _is_labeled_example(report, fence_match, info):
            continue
        lines = _code_lines(block)
        if len(lines) < 3:
            continue
        hits = sum(1 for line in lines if any(line in fetched for fetched in fetched_lines))
        if hits / len(lines) < 0.6:
            found = find_quote_match(block, sources)
            if found is not None:
                fix = auto_correct_hint(found)
            else:
                fix = (
                    "Use SourceQuoteRequest against a fetched source (source plus "
                    "start_line/end_line or find) and paste its exact lines; otherwise "
                    "remove the quote or label it as an example, not a source quote."
                )
            add(
                "unsourced_code",
                f"Unsourced code quote ({hits}/{len(lines)} lines match fetched sources): {lines[0][:120]}",
                fix,
            )

    if require_citations:
        # (e) A source line must name a URL or a file, not "official docs".
        for line in report.splitlines():
            match = _SOURCE_LINE_RE.match(line)
            if not match:
                continue
            value = match.group("value").strip()
            if not value:
                add(
                    "empty_source",
                    "this Source line is empty; put the fetched URL there",
                    "Add the URL you fetched to this Source line.",
                )
                continue
            if (
                _URL_RE.search(value)
                or _FILE_MENTION_RE.search(value)
                or _backticked_code_paths(value)
            ):
                continue
            add(
                "vague_source",
                f"Vague source: {value[:200]}",
                "Name the URL you fetched (or a fetched file path and line range); "
                "'official docs' or 'the library repository' is not a source.",
            )

        # (f) A backticked path must resolve to a file the mission fetched.
        for path in dict.fromkeys(_backticked_code_paths(report)):
            if _source_file_suffix(sources, path) is not None:
                continue
            add(
                "unfetched_file_path",
                f"Unfetched file path: {path}",
                f"Fetch {path} (raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>) "
                "and cite it, or remove the path.",
            )

        # (g) Every claiming top-level section must carry a verified citation.
        for index, (heading, body) in enumerate(_report_sections(report)):
            if _is_summary_heading(heading) or _SOURCE_LIST_SECTION_RE.match(heading):
                continue
            if _is_subtitle_section(index, heading, body):
                continue
            if _section_has_verified_citation(body, sources):
                continue
            add(
                "uncited_section",
                f"Uncited section: {heading}",
                "Add at least one verified citation (a fetched URL or a fetched "
                "file path/line range) to this section, or remove its claims.",
            )

    # (h) Required items extracted from the mission query must be answered.
    if require_citations and required_items:
        for problem in verify_required_items(report_md, required_items, sources):
            add(problem.kind, problem.message, problem.fix)

    return problems


def unverified_citations_section(problems: list[CitationProblem]) -> str:
    """Render the report appendix used after the citation-hold budget runs out."""

    lines = [
        UNVERIFIED_CITATIONS_HEADING,
        "",
        "These claims could not be verified against sources fetched during the mission:",
    ]
    for problem in problems:
        lines.append(f"- {problem}")
    return "\n".join(lines).rstrip() + "\n"


@dataclass(frozen=True)
class CitationGateResult:
    """The single completion decision shared by every mission exit path."""

    may_complete: bool
    unverified: bool = False
    problems: tuple[CitationProblem, ...] = ()


def citation_gate(
    problems: list[CitationProblem] | None,
    hold_count: int,
    *,
    stopping: bool = False,
) -> CitationGateResult:
    """Decide completion for a gated report the same way on every path.

    * No problems: complete cleanly.
    * Problems and a stop (kill, loop, iteration cap): complete, but the report
      must carry the "Unverified citations" appendix.
    * Problems and the hold budget is spent: same unverified completion.
    * Otherwise: hold the mission so the model can fix the citations.
    """

    remaining = tuple(problems or ())
    if not remaining:
        return CitationGateResult(True)
    if stopping or hold_count >= MAX_CITATION_HOLDS:
        return CitationGateResult(True, unverified=True, problems=remaining)
    return CitationGateResult(False, problems=remaining)


# Only numbered items count as required questions; bullets are treated as
# context.  Patterns: "1.", "1)", "(1)".
_REQUIRED_ITEM_RE = re.compile(
    r"^\s*(?:\(\d+\)|\d+[.)])\s+(.+)$",
    re.MULTILINE,
)


# Common words that do not help distinguish one required item from another.
_SHORT = frozenset({
    "what", "how", "why", "when", "where", "which", "about", "the", "and", "for",
    "with", "from", "this", "that", "does", "should", "can", "will", "not",
    "any", "all", "each", "every", "some", "one", "two", "three", "first",
    "second", "last", "best", "next", "other", "same", "also", "then", "than",
    "into", "over", "after", "been", "have", "has", "had", "are", "was",
    "were", "be", "to", "of", "in", "on", "at", "by", "as", "or", "but", "if",
    "so", "up", "out", "its", "his", "her", "our", "their", "my", "your", "i",
    "me", "we", "you", "it", "he", "she", "they", "them", "him", "us", "do",
    "did", "done", "being", "get", "got", "would", "could", "might", "must",
    "shall", "may", "just", "only", "even", "still", "more", "most", "much",
    "many", "few", "less", "long", "new", "old", "great", "good", "right",
    "true", "real", "own", "such", "well", "back", "here", "there", "both",
    "no", "nor", "too", "very", "don", "now", "d", "ll", "m", "o", "re", "ve",
    "y", "ain", "aren", "couldn", "didn", "doesn", "hadn", "hasn", "haven",
    "isn", "ma", "mightn", "mustn", "needn", "shan", "shouldn", "wasn", "weren",
    "won", "wouldn",
})


def _strip_trailing_paren(item: str) -> str:
    """Strip a trailing parenthetical like ``(for example ...)``."""
    m = re.match(r"^(.+?)\s+\([^)]*\)\s*[.]*\s*$", item.strip())
    return m.group(1).strip() if m else item.strip()


def extract_required_items(query: str) -> list[str]:
    """Extract numbered questions/deliverables from a mission query.

    Only lines starting with a number followed by ``.``, ``)``, or parenthesised
    numbers are treated as required items.  Bullets (``-``, ``*``, ``bullet``) are
    ignored because in mission queries they usually convey context, not
    questions.  Returns ``[]`` when fewer than two numbered items are present.
    Trailing parentheticals such as ``(for example ...)`` are stripped from each
    item.  Up to twelve items are returned.
    """
    numbered: list[tuple[int, int, str]] = []
    for match in _REQUIRED_ITEM_RE.finditer(query or ""):
        text = _strip_trailing_paren(match.group(1))
        if not text:
            continue
        num_match = re.match(r"\s*(?:\((\d+)\)|(\d+)[.)])", match.group(0))
        num = int(num_match.group(1) or num_match.group(2)) if num_match else 0
        numbered.append((match.start(), num, text))
    numbered.sort(key=lambda pair: pair[0])
    if not numbered:
        return []
    sequences: list[list[str]] = []
    current: list[tuple[int, str]] = []
    for _pos, num, item in numbered:
        if current and (num == 1 or num <= current[-1][0]):
            sequences.append([entry[1] for entry in current])
            current = []
        current.append((num, item))
    if current:
        sequences.append([entry[1] for entry in current])
    items = sequences[0] if len(sequences) == 1 else sequences[-1]
    if len(items) < 2:
        return []
    return items[:12]


def verified_sections_with_citations(
    report_md: str, sources: dict[str, str]
) -> dict[str, frozenset[str]]:
    """Map H2 headings with verified citations to the citation strings they cite.

    The stored strings are the citation tokens as they literally appear in the
    report (URLs, fetched file paths, line refs), so a later rewrite can be
    matched against a previous version even when headings were renamed: a
    section counts as carried forward when all of a previous section's verified
    citations still appear somewhere in the new draft.
    """
    sources = _prepare_sources(sources)
    out: dict[str, frozenset[str]] = {}
    for heading, body in _report_sections(report_md or ""):
        cited: set[str] = set()
        for url in _cited_urls(body):
            key = normalize_url(url)
            text = sources.get(key)
            if text is not None and not is_dead_source(text):
                cited.add(url)
        for file_ref, _start, _end in _line_refs(body):
            if _source_file_suffix(sources, file_ref) is not None:
                cited.add(file_ref)
        for file_ref in _backticked_code_paths(body):
            if _source_file_suffix(sources, file_ref) is not None:
                cited.add(file_ref)
        for file_ref in _FILE_MENTION_RE.findall(body):
            if _source_file_suffix(sources, file_ref) is not None:
                cited.add(file_ref)
        cited.update(_section_fetched_bible_citation_keys(body, sources))
        if cited:
            out.setdefault(heading, frozenset(cited))
    return out


def _prepare_sources(sources: dict[str, str] | None) -> dict[str, str]:
    """Normalize URL keys and preserve aliases so suffix matching can collapse them.

    Callers normally produce keys via ``normalize_url()``; this helper is also
    applied to the dict passed by ``verified_section_headings`` so that a blob
    URL key and its raw equivalent are treated as the same source.
    """
    from services.gateway.source_store import source_path

    normalized: dict[str, str] = {}
    for key, text in (sources or {}).items():
        normalized.setdefault(normalize_url(key) or key, text)

    prepared: dict[str, str] = {}
    for key in list(normalized.keys()):
        target = _resolved_alias_target(normalized, key)
        resolved = _resolved_alias_value(normalized, key)
        if resolved is None:
            continue
        if is_alias_source(normalized.get(key)) and target != key:
            prepared[key] = f"{ALIAS_PREFIX}{target}"
            prepared.setdefault(target, resolved)
            continue

        prepared[key] = resolved
        if is_dead_source(resolved):
            continue
        if key == MISSION_SOURCE_KEY or normalize_url(MISSION_SOURCE_KEY) == key:
            continue
        persisted_path = normalize_url(source_path(key)) or source_path(key)
        if not persisted_path or persisted_path == key:
            continue
        if persisted_path in prepared or persisted_path in normalized:
            continue
        prepared[persisted_path] = f"{ALIAS_PREFIX}{key}"
    return prepared


def verified_section_headings(
    report_md: str, sources: dict[str, str]
) -> set[str]:
    """Return the set of H2 headings whose section has a verified citation.

    This is a public helper used by the agent loop to track which headings were
    present in a report that passed citation verification, so that later rewrites
    that drop such headings can be detected.
    """
    sources = _prepare_sources(sources)
    return {
        heading
        for heading, body in _report_sections(report_md or "")
        if _section_has_verified_citation(body, sources)
    }


def _norm_heading(h: str) -> str:
    """Lowercase, strip leading '#', numbering and punctuation, collapse spaces."""
    h = h.lower().strip()
    # Strip leading '#'.
    h = re.sub(r"^#+\s*", "", h)
    # Strip optional numbering prefix like "1.", "Q1:", "(1)", "Question 1 -".
    h = re.sub(
        r"^(?:q(?:uestion)?\s+)?(?:(?:\d+)|(?:\(q?\d+\)))\s*[.):\-\u2013\u2014]\s*",
        "",
        h,
        flags=re.IGNORECASE,
    )
    # Strip trailing punctuation.
    h = re.sub(r"[^a-zA-Z0-9À-ÿ\s]$", "", h)
    # Collapse whitespace.
    return " ".join(h.split())


def _heading_number(h: str) -> str | None:
    """Return the leading number shown in *heading* ("Q1.", "1.", "(1)") or None."""
    clean = re.sub(r"^#+\s*", "", (h or "").strip())
    m = re.match(
        r"^(?:q(?:uestion)?\s*)?\(?(\d+)\)?(?:\s*[.):\-\u2013\u2014]\s*|\s+|$)",
        clean,
        flags=re.IGNORECASE,
    )
    return m.group(1) if m else None


def section_key(heading: str) -> tuple[str | None, str]:
    """Return the stable key of a heading: its leading number and normalized text."""
    return _heading_number(heading), _norm_heading(heading)


def dropped_verified_sections(
    previous: set[str],
    report_md: str,
    *,
    previous_citations: dict[str, frozenset[str]] | None = None,
) -> set[str]:
    """Return verified-section headings from *previous* that are absent in report_md.

    Matched by stable key rather than exact heading text:
    1. leading number - a heading showing the same number ("1." / "Q1." / "(1)")
       carries the old section even when the wording is renamed;
    2. otherwise normalized heading text;
    3. as a fallback, a previous section whose verified citations now appear in
       some other section counts as carried forward (requires *previous_citations*
       mapping previous headings to their verified citation URLs).

    A section is reported as dropped only when no later section carries its
    number, its normalized text, or its verified citations.
    """
    current_headings = set(re.findall(r"^## .+$", report_md or "", re.MULTILINE))
    cur_nums: dict[str, str | None] = {h: _heading_number(h) for h in current_headings}
    cur_norms = {_norm_heading(h) for h in current_headings}

    # Citation fallback: citations verified in previous sections that now appear
    # somewhere in the current draft keep those sections alive.
    carried_by_citation: set[str] = set()
    if previous_citations:
        current_bodies = report_md or ""
        cur_titles = _report_sections(current_bodies)
        for prev_heading, citations in previous_citations.items():
            if not citations:
                continue
            if all(c in current_bodies for c in citations):
                carried_by_citation.add(prev_heading)
                continue
            for _cur_heading, cur_body in cur_titles:
                if cur_body and all(c in cur_body for c in citations):
                    carried_by_citation.add(prev_heading)
                    break

    matched: set[str] = set()
    for h in previous:
        num = _heading_number(h)
        norm = _norm_heading(h)
        if (num is not None and any(n == num for n in cur_nums.values() if n)) or \
                (norm in cur_norms) or \
                (h in carried_by_citation):
            matched.add(h)
    return {h for h in previous if h not in matched}


_DELIVERABLE_EXTS = (
    "md|markdown|txt|docx|pdf|html|htm|json|yaml|yml|csv|py|ts|tsx|js|jsx|"
    "go|rs|java|rb|sh|sql|toml|xml|rst|tex|doc|pptx|xlsx"
)
_DELIVERABLE_FILE_RE = re.compile(
    rf"(?<![A-Za-z0-9_./\\-])"
    rf"(?P<path>(?:[A-Za-z0-9_./@+\-]+/)*[A-Za-z0-9_.@+\-]+\.({_DELIVERABLE_EXTS}))"
    rf"(?![A-Za-z0-9_./\\-])",
    re.IGNORECASE,
)


def _normalize_deliverable_path(path: str) -> str:
    normalized = str(path or "").strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lower()


def _deliverable_file_mentions(item: str) -> set[str]:
    text = str(item or "")
    # Strip backticks/asterisks so code-span and bold filenames are detected
    # without breaking underscores inside filenames like my_report.md.
    text = text.replace("`", " ").replace("*", " ")
    mentions: set[str] = set()
    for match in _DELIVERABLE_FILE_RE.finditer(text):
        raw = match.group("path").strip().strip(".,;:()[]{}\"'_")
        normalized = _normalize_deliverable_path(raw)
        if normalized:
            mentions.add(normalized)
    return mentions


def _has_bounded_path(item_norm: str, candidate: str) -> bool:
    if not candidate:
        return False
    return bool(
        re.search(
            rf"(?<![A-Za-z0-9_.\-]){re.escape(candidate)}(?![A-Za-z0-9_.\-/])",
            item_norm,
        )
    )


def required_items_for_file(required_items: list[str], relative_path: str) -> list[str]:
    """Filter required items to those that apply to a specific deliverable file.

    Items that mention no explicit deliverable filenames are kept for every file
    so single-report missions behave identically to before. Items that mention
    deliverable filenames are kept only when one of those filenames matches the
    target file by normalized relative path or basename.
    """
    target = _normalize_deliverable_path(relative_path)
    target_base = target.rsplit("/", 1)[-1] if target else ""
    filtered: list[str] = []
    for item in list(required_items or []):
        mentions = _deliverable_file_mentions(item)
        if not mentions:
            filtered.append(item)
            continue
        item_norm = _normalize_deliverable_path(str(item or "").replace("`", " ").replace("*", " "))
        if (
            _has_bounded_path(item_norm, target)
            or _has_bounded_path(item_norm, target_base)
            or any(
                mention == target
                or (target_base and mention.rsplit("/", 1)[-1] == target_base)
                for mention in mentions
            )
        ):
            filtered.append(item)
    return filtered


def verify_required_items(
    report_md: str,
    required_items: list[str],
    sources: dict[str, str],
) -> list[CitationProblem]:
    """Return a problem for every required item not answered by a cited section.

    An item is considered answered when the best-scoring verified section
    covers at least half of the item's distinctive keywords, or when the
    heading starts with the item's number and the section is verified.
    Missing items are listed under "## Unverified citations" as
    ``Not answered: ...``.
    """
    problems: list[CitationProblem] = []
    seen: set[tuple[str, str]] = set()

    def add(message: str, fix: str) -> None:
        clean = " ".join(str(message or "").split())
        key = ("required_item", clean)
        if key in seen:
            return
        seen.add(key)
        problems.append(CitationProblem("required_item", clean, fix))

    if not required_items:
        return problems

    sections = _report_sections(report_md or "")
    section_verified: dict[str, bool] = {}
    for heading, body in sections:
        section_verified[heading] = _section_has_verified_citation(body, sources)

    # Filter out summary-like sections: they summarise rather than assert
    # sourced claims, so they must not satisfy required-items checks.
    eligible = [
        (heading, body)
        for heading, body in sections
        if not _is_summary_heading(heading)
    ]

    # Pre-compute lowercased heading+body for each verified, non-summary section.
    section_text: dict[str, str] = {}
    for heading, body in eligible:
        if section_verified[heading]:
            section_text[heading] = (heading + "\n" + body).lower()

    # Track which sections have already been assigned to an item so that each
    # required item is answered by a *different* section.
    used_sections: set[str] = set()
    # Track which item indices were answered in the first pass.
    answered_indices: set[int] = set()

    # First pass: assign numbered headings to ALL items.
    # A numbered heading must be eligible (not a summary) and verified.
    for idx, _item in enumerate(required_items):
        item_num = idx + 1
        for heading, is_verified in section_verified.items():
            if heading in used_sections:
                continue
            if not is_verified:
                continue
            # Check eligibility (not a summary heading).
            if _is_summary_heading(heading):
                continue
            if re.match(
                rf"^\s*(?:q(?:uestion)?\s*)?{re.escape(str(item_num))}\s*[.):\-]",
                heading,
                re.IGNORECASE,
            ):
                used_sections.add(heading)
                answered_indices.add(idx)
                break

    # Second pass: assign remaining items by best keyword score over
    # unassigned verified sections.
    for idx, item in enumerate(required_items):
        if idx in answered_indices:
            continue
        item_lower = item.lower()
        # Distinctive tokens: length >= 4 and not in the shared stopword set.
        keywords = [
            t for t in re.findall(r"[a-zA-Z0-9À-ÿ]{4,}", item_lower)
            if t not in _SHORT
        ]
        if not keywords:
            keywords = [
                t for t in re.findall(r"[a-zA-Z0-9À-ÿ]{3,}", item_lower)
                if t not in _SHORT
            ]
        if not keywords:
            keywords = [t for t in re.findall(r"[a-zA-Z0-9À-ÿ]{2,}", item_lower)]

        answered = False
        if keywords and section_text:
            best_score = 0.0
            best_heading: str | None = None
            distinct_keywords = list(set(keywords))
            for heading, text in section_text.items():
                if heading in used_sections:
                    continue
                found_count = sum(
                    1 for kw in distinct_keywords if re.search(rf"\b{re.escape(kw)}\b", text, re.IGNORECASE)
                )
                score = found_count / len(distinct_keywords)
                if score > best_score:
                    best_score = score
                    best_heading = heading
            if best_score >= 0.5 and best_heading is not None:
                used_sections.add(best_heading)
                answered = True

        if not answered:
            add(
                f"Not answered: {item[:200]}",
                "Add a section with verified citations that addresses this required item.",
            )
    return problems


def citation_completion_decision(
    hold_count: int,
    problems: list[CitationProblem],
) -> tuple[bool, list[CitationProblem]]:
    """Decide whether the mission may finish, and what to report if it does.

    Returns ``(may_complete, problems_to_append)``. Before the hold budget is
    exhausted the mission is held with no appendix; at the budget it completes
    and the remaining problems are written into the report.
    """

    result = citation_gate(problems, hold_count)
    if not result.may_complete:
        return False, []
    return True, list(result.problems)
