"""Citation verification for Raven research reports.

A research report is only trustworthy when every URL and every line number it
cites points at something the mission actually fetched. This module is pure: the
agent loop records fetched sources here, then asks :func:`verify_citations`
whether a finished report is backed by them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

# Per-source and per-mission limits for fetched text kept for verification.
MAX_SOURCE_BYTES = 200 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

# Sentinel stored instead of text when a URL was known to be a dead page.
DEAD_SOURCE = "\x00__dead_page__"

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

_GITHUB_BLOB_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+)/blob/([^/?#]+)/([^?#]+)",
    re.IGNORECASE,
)

_URL_RE = re.compile(r"https?://[^\s<>)\]\"'`]+", re.IGNORECASE)
_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_FRAGMENT_LINES_RE = re.compile(r"#L(?P<start>\d+)(?:\s*-\s*L?(?P<end>\d+))?", re.IGNORECASE)

_HEDGE_RE = re.compile(
    r"(?:approximate(?:ly)?\s+location|approximately\s+line|around\s+line|"
    r"~\s*line|likely\s+(?:in|at)|probably\s+(?:in|at))",
    re.IGNORECASE,
)

# A query that asks for evidence makes citations mandatory, not merely optional.
_REQUIRED_CITATION_RE = re.compile(
    r"\bcite[ds]?\b|\bcitations?\b|\bline numbers?\b|\bsources?\b|\bwith references\b",
    re.IGNORECASE,
)

# Sections that summarise a report rather than assert new sourced claims.
_EXEMPT_SECTION_RE = re.compile(
    r"\b(?:executive\s+summary|summary|recommendations?|conclusions?|"
    r"unverified\s+citations)\b",
    re.IGNORECASE,
)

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
CITATIONS_OK_MESSAGE = "CITATIONS OK — call MissionCompleteRequest now."

_EXT = (
    r"(?:py|pyi|js|jsx|ts|tsx|go|rs|java|kt|rb|php|lua|c|cc|cpp|h|hpp|cs|"
    r"swift|scala|sh|bash|zsh|sql|md|txt|rst|json|ya?ml|toml|ini|cfg|html|"
    r"css|scss|vue|svelte|xml)"
)
_FILE = r"[\w./@+\-]+"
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
) -> None:
    """Remember fetched text for ``url``, honoring per-source and total caps."""

    key = normalize_url(url)
    if not key:
        return
    existing = sources.get(key)
    if existing is not None and not is_dead_source(existing) and not is_alias_source(existing):
        return

    payload = str(text or "")
    used = sum(
        _source_bytes(value)
        for value in sources.values()
        if not is_dead_source(value)
    )
    allowed = min(MAX_SOURCE_BYTES, max(0, MAX_TOTAL_BYTES - used))
    if allowed <= 0:
        return
    encoded = payload.encode("utf-8", "ignore")
    if len(encoded) > allowed:
        payload = encoded[:allowed].decode("utf-8", "ignore")
    sources[key] = payload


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
        url_match = re.search(r"https?://[^\s<>)\]\"'`]+$", prefix)
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        refs.append((url_match.group(0) if url_match else "", start, end, match.group(0)))
    return refs


def _source_file(sources: dict[str, str], file_ref: str) -> str | None:
    want = file_ref.replace("\\", "/").lstrip("./").lower()
    if not want:
        return None
    want_name = want.rsplit("/", 1)[-1]
    for key, text in sources.items():
        if is_dead_source(text):
            continue
        path = urlsplit(key).path.lower()
        if path.endswith("/" + want) or path.rsplit("/", 1)[-1] == want_name:
            return text
    return None


def _source_file_suffix(sources: dict[str, str], file_ref: str) -> str | None:
    """Resolve ``file_ref`` by path suffix only (never by bare basename).

    A citation of ``aiosendspin/server/server.py`` must match the raw URL of
    that exact file. Matching any fetched file with the same basename would let
    ``src/player/__init__.py`` pass just because some other ``__init__.py`` was
    fetched, which is precisely the wrong source.
    """

    want = file_ref.replace("\\", "/").strip().strip("`\"'").lstrip("./").lower()
    if not want:
        return None
    for key, text in sources.items():
        if is_dead_source(text):
            continue
        path = urlsplit(key).path.lower().lstrip("/")
        if path == want or path.endswith("/" + want):
            return text
    return None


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


def _section_has_verified_citation(section: str, sources: dict[str, str]) -> bool:
    """True when a section cites at least one fetched URL or fetched file path."""

    for url in _cited_urls(section):
        text = sources.get(normalize_url(url))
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
    return False


def _is_subtitle_section(index: int, heading: str, body: str) -> bool:
    """True for an H2 that is a subtitle, not a claiming section.

    A ``##`` line directly under the H1 with no body of its own is a subtitle
    (e.g. "## Music Assistant 2.10.9 + aiosendspin + Echo Dot 3"), not a
    section with claims that need citations.
    """

    title = (heading or "").strip()
    return index == 0 and len(title) <= 120 and not body.strip()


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
) -> str:
    """Append the Unverified citations appendix unless it is already present."""

    report = report_md or ""
    if not problems or UNVERIFIED_CITATIONS_HEADING in report:
        return report
    return report.rstrip() + "\n\n" + unverified_citations_section(problems)


def _line_count(text: str) -> int:
    return len(text.splitlines()) or 1


def _fmt_range(start: int, end: int) -> str:
    return str(start) if start == end else f"{start}-{end}"


def _has_location_ref(text: str) -> bool:
    return bool(
        _FILE_MENTION_RE.search(text)
        or _LINE_MENTION_RE.search(text)
        or _FRAGMENT_LINES_RE.search(text)
    )


def _normalize_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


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


def verify_citations(
    report_md: str,
    sources: dict[str, str],
    *,
    require_citations: bool = False,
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
    # Callers normally pass keys produced by normalize_url(); normalize again so
    # a hand-built dict with raw/blob URLs still compares correctly.
    normalized_sources: dict[str, str] = {}
    for key, text in (sources or {}).items():
        normalized_sources.setdefault(normalize_url(key) or key, text)
    # An auto-resolved URL is stored as an alias of the URL that was read; give
    # both spellings the resolved URL's text so either can be cited.
    sources = {
        key: resolved
        for key in normalized_sources
        if (resolved := _resolved_alias_value(normalized_sources, key)) is not None
    }

    # (a) Every cited URL must have been fetched, and must not be a dead page.
    for url in dict.fromkeys(_cited_urls(report)):
        key = normalize_url(url)
        if not key:
            continue
        source = sources.get(key)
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

    # Line fragments (#L120-L140) on an existing fetched URL.
    for url, start, end, raw in dict.fromkeys(_fragment_refs(report)):
        key = normalize_url(url)
        source = sources.get(key) if key else None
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
        if not is_dead_source(text)
        for line in text.splitlines()
        if _normalize_line(line)
    ]
    for block in _FENCE_RE.findall(report):
        lines = _code_lines(block)
        if len(lines) < 3:
            continue
        hits = sum(1 for line in lines if any(line in fetched for fetched in fetched_lines))
        if hits / len(lines) < 0.6:
            add(
                "unsourced_code",
                f"Unsourced code quote ({hits}/{len(lines)} lines match fetched sources): {lines[0][:120]}",
                "Quote only code you fetched, or cite the source URL and line range; "
                "otherwise label it as an example, not a source quote.",
            )

    if require_citations:
        # (e) A source line must name a URL or a file, not "official docs".
        for line in report.splitlines():
            match = _SOURCE_LINE_RE.match(line)
            if not match:
                continue
            value = match.group("value").strip()
            if not value:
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
            if _EXEMPT_SECTION_RE.search(heading) or _SOURCE_LIST_SECTION_RE.match(heading):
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
