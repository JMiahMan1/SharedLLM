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
    if existing is not None and not is_dead_source(existing):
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
    if existing is not None and not is_dead_source(existing):
        return
    sources[key] = DEAD_SOURCE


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
) -> list[CitationProblem]:
    """Return every citation in ``report_md`` that ``sources`` cannot support."""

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
    sources = normalized_sources

    # (a) Every cited URL must have been fetched, and must not be a dead page.
    for url in dict.fromkeys(_cited_urls(report)):
        key = normalize_url(url)
        if not key:
            continue
        source = sources.get(key)
        if source is None:
            add(
                "unfetched_url",
                f"Cited URL was never fetched: {url}",
                f"Fetch {url} and cite what it actually says, or remove the claim.",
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


def citation_completion_decision(
    hold_count: int,
    problems: list[CitationProblem],
) -> tuple[bool, list[CitationProblem]]:
    """Decide whether the mission may finish, and what to report if it does.

    Returns ``(may_complete, problems_to_append)``. Before the hold budget is
    exhausted the mission is held with no appendix; at the budget it completes
    and the remaining problems are written into the report.
    """

    remaining = list(problems or [])
    if not remaining:
        return True, []
    if hold_count >= MAX_CITATION_HOLDS:
        return True, remaining
    return False, []
