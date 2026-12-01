"""Deliverable-section helpers shared by the agent loop and background worker.

Missions whose queries contain required deliverable files plus numbered
questions/parts are supported "deliverable driven": the harness derives a
section list (one per numbered item, falling back to a single ``Findings``
section), writes a skeleton deliverable before any model call, and tracks
progress by which sections still hold the pending marker.  Everything here is
pure so it stays trivially testable and mission-agnostic.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from .citations import _norm_heading, _strip_trailing_paren

# Body text the harness writes for every skeleton section.
PENDING_MARKER = "_Pending: no cited answer yet._"

# Heading used when the query has no numbered/bulleted questions.
FALLBACK_SECTION_TITLE = "Findings"

_HEADING_NUMBER_RE = re.compile(r"^\s*(?:\(\d+\)|\d+\s*[.):]|\d+\s*-)\s*")
_NUMBERED_ITEM_RE = re.compile(
    r"^\s*(?:\(\d+\)|\d+[.)])\s+(.+)$", re.MULTILINE
)
#: Numbered items may also follow sentence text on the same line, e.g.
#: "Research it. 1. First question? 2. Second question?".  The lazy capture plus
#: a lookahead that stops at the next numbered item keeps one question per item.
_NUMBERED_INLINE_RE = re.compile(
    r"(?m)(?<=[.!?])[ \t]*(?:\(\d+\)|\d+[.)])\s+(.+?)(?=\s*(?:\(\d+\)|\d+[.)])\s|\s*\Z)"
)
_BULLET_ITEM_RE = re.compile(r"^\s*[-*" + "\u2022" + r"]\s+(.+)$", re.MULTILINE)

_LENGTH_LIMIT_ENV = "DELIVERABLE_MAX_WRITE_CHARS"
_STALL_STEPS_ENV_ALIASES = (
    "DELIVERABLE_STALL_STEPS",
    "DELLIVERABLE_STALL_STEPS",
)  # first spelling is authoritative


@dataclass(frozen=True)
class SectionStatus:
    """Status of one derived deliverable section within a draft."""

    heading: str  # heading as derived from the query ("1. Question text")
    matched_heading: str | None  # heading actually found in the draft
    answered: bool  # body exists and is not (only) the pending marker
    content: str  # the body currently in the draft ("" when heading missing)


def section_title(item: str, number: int | None = None) -> str:
    """Return the heading title for a derived section.

    ``number`` prefixes "N. " when the item does not already carry a leading
    number, so skeleton headings stay aligned with the query's numbering.
    """
    text = " ".join((item or "").split())
    if number is None or _HEADING_NUMBER_RE.match(text):
        return text or FALLBACK_SECTION_TITLE
    return f"{number}. {text}"


def section_heading(title: str, number: int | None = None) -> str:
    return f"## {section_title(title, number)}"


def _clean_numbered_item(item: str) -> str:
    """Trim prose instructions that trail a numbered question.

    A query such as ``"... 3. What did the logs show about the reconnect? Write
    findings as report.md with a URL for every claim."`` carries the deliverable
    instruction after the last question; only the question names the section.
    """
    text = " ".join((item or "").split())
    head, sep, tail = text.partition("?")
    if not sep or not tail.strip():
        return text
    return f"{head.strip()}?" if head.strip() else text


def _query_items(query: str) -> list[str]:
    """Numbered questions/parts from *query*, else a list of 2+ bullets."""
    numbered: list[tuple[int, int, str]] = []
    for regex in (_NUMBERED_ITEM_RE, _NUMBERED_INLINE_RE):
        for match in regex.finditer(query or ""):
            item = _clean_numbered_item(_strip_trailing_paren(match.group(1)))
            if not item:
                continue
            num_match = re.match(r"\s*(?:\((\d+)\)|(\d+)[.)])", match.group(0))
            num = int(num_match.group(1) or num_match.group(2)) if num_match else 0
            numbered.append((match.start(), num, item))
    numbered.sort(key=lambda pair: pair[0])
    if numbered:
        sequences: list[list[str]] = []
        current: list[tuple[int, str]] = []
        for _pos, num, item in numbered:
            if current and (num == 1 or num <= current[-1][0]):
                sequences.append([entry[1] for entry in current])
                current = []
            current.append((num, item))
        if current:
            sequences.append([entry[1] for entry in current])
        if len(sequences) == 1:
            return sequences[0][:12]
        return sequences[-1][:12]
    bullets = [
        _strip_trailing_paren(match.group(1))
        for match in _BULLET_ITEM_RE.finditer(query or "")
    ]
    bullets = [item for item in bullets if item]
    if len(bullets) >= 2:
        return bullets[:12]
    return []


def derive_sections(query: str) -> list[str]:
    """Derive the section titles for a deliverable from the mission query.

    Numbered questions/parts become one section each; when the request lists
    no numbers but at least two bullets, those become the sections.  Anything
    else falls back to a single ``Findings`` section.  Returns raw titles
    (numbers are reattached when rendering headings).
    """
    items = _query_items(query)
    if not items:
        return [FALLBACK_SECTION_TITLE]
    return [section_title(item, idx) for idx, item in enumerate(items, 1)]


def render_skeleton(title: str, sections: list[str]) -> str:
    """Render the skeleton deliverable the harness writes before any model call."""
    parts = [f"# {' '.join((title or '').split()) or 'Deliverable'}", ""]
    for idx, sec in enumerate(sections, 1):
        item = re.sub(_HEADING_NUMBER_RE, "", sec).strip()
        # Numbered sections keep their derived number ("## 1. <question>"); a
        # fallback title (no numbered questions in the query) is not numbered.
        heading = section_title(item, idx) if _HEADING_NUMBER_RE.match(sec.strip()) else item
        parts.append(f"## {heading}")
        parts.append("")
        parts.append(PENDING_MARKER)
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def deliverable_title_from_path(path: str) -> str:
    """Turn a required-deliverable path into a human-friendly report title."""
    stem = os.path.basename(path or "")
    stem = os.path.splitext(stem)[0].replace("_", " ").replace("-", " ").strip()
    if not stem:
        stem = "Deliverable"
    return stem[0].upper() + stem[1:]


def _heading_number(heading: str) -> str | None:
    """Return the leading number of a heading ("Q1." / "1.Clearing" / "(1)") or None."""
    clean = re.sub(r"^#+\s*", "", heading.strip())
    m = re.match(
        r"^(?:q(?:uestion)?\s*)?\(?(\d+)\)?(?:\s*[.):\-\u2013\u2014]\s*|\s+|$)",
        clean,
        re.IGNORECASE,
    )
    return m.group(1) if m else None


def _match_section_heading(section_title_text: str, heading: str) -> bool:
    """True when *heading* refers to the same section as *section_title_text*.

    Matches by equal leading number (the stable key the skeleton derives from
    the query), falling back to normalized-text equality.
    """
    if not heading:
        return False
    wanted = _norm_heading(section_title_text)
    found = _norm_heading(heading)
    if wanted and wanted == found:
        return True
    wanted_num = _heading_number(section_title_text)
    found_num = _heading_number(heading)
    return bool(wanted_num and found_num and wanted_num == found_num)


def _body_after_heading(text: str, heading: str) -> str:
    """Return the raw body lines that follow *heading* (until the next "## ")."""
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        return ""
    body: list[str] = []
    for line in lines[start + 1:]:
        if re.match(r"^## ", line):
            break
        body.append(line)
    return "\n".join(body).strip("\n")


def is_pending_body(body: str) -> bool:
    """True when the body is empty or consists only of the pending marker."""
    stripped = (body or "").strip()
    if not stripped:
        return True
    single = " ".join(stripped.split())
    return single == PENDING_MARKER


def section_statuses(text: str, titles: list[str]) -> list[SectionStatus]:
    """Map each derived section title onto the draft's actual state."""
    text = text or ""
    headings = re.findall(r"^## .*$", text, re.MULTILINE)
    statuses: list[SectionStatus] = []
    for title in titles:
        matched: str | None = None
        for heading in headings:
            if _match_section_heading(title, heading):
                matched = heading
                break
        if matched is None:
            statuses.append(SectionStatus(title, None, False, ""))
            continue
        body = _body_after_heading(text, matched)
        statuses.append(SectionStatus(title, matched, not is_pending_body(body), body))
    return statuses


def deliverable_progress(text: str, titles: list[str]) -> tuple[int, int, list[str]]:
    """Return (total, answered, pending_titles) for a deliverable draft."""
    statuses = section_statuses(text, titles)
    total = len(statuses)
    answered = sum(1 for st in statuses if st.answered)
    return total, answered, [
        st.matched_heading.lstrip("# ").strip() if st.matched_heading else st.heading
        for st in statuses
        if not st.answered
    ]


def pending_titles(text: str, titles: list[str]) -> list[str]:
    """Plain pending section titles (the heading text or the derived title)."""
    return deliverable_progress(text or "", titles)[2]


def merge_pending_section_bodies(existing: str, incoming: str, titles: list[str]) -> str:
    """Replace the bodies of still-pending sections with content from *incoming*.

    Used by the salvage path: only sections that still hold the pending marker
    take text from the salvage write; answered sections are never overwritten.
    Returns the merged markdown.
    """
    existing = (existing or "").rstrip() + "\n"
    incoming = incoming or ""

    def sections_of(md: str) -> list[tuple[str, str]]:
        lines = md.splitlines()
        out: list[tuple[str, str]] = []
        cur_head: str | None = None
        cur_body: list[str] = []
        for line in lines:
            if re.match(r"^## ", line):
                if cur_head is not None:
                    out.append((cur_head, "\n".join(cur_body).strip("\n")))
                cur_head, cur_body = line, []
            elif cur_head is not None:
                cur_body.append(line)
        if cur_head is not None:
            out.append((cur_head, "\n".join(cur_body).strip("\n")))
        return out

    statuses = section_statuses(existing, titles)
    status_by_heading = {
        st.matched_heading: st for st in statuses if st.matched_heading is not None
    }
    merged_sections = []
    for head, body in sections_of(existing):
        status = status_by_heading.get(head)
        if status is not None and not status.answered:
            replacement = next(
                (
                    ib_body
                    for ib_head, ib_body in sections_of(incoming)
                    if (
                        _match_section_heading(status.heading, ib_head)
                        or ib_head == head
                    )
                    and not is_pending_body(ib_body)
                ),
                None,
            )
            if replacement is not None:
                merged_sections.append((head, replacement))
                continue
        merged_sections.append((head, body))

    # Preserve any preamble before the first "## " heading.
    preamble = ""
    m = re.match(r"^(.*?)(?=\n## )", existing, re.DOTALL)
    if m:
        preamble = m.group(1)
    if not merged_sections:
        return existing
    rebuilt = [preamble.rstrip("\n")] if preamble.strip() else []
    for head, body in merged_sections:
        rebuilt.append(head.rstrip())
        if body:
            rebuilt.append("")
            rebuilt.append(body)
        rebuilt.append("")
    new = "\n".join(rebuilt).rstrip() + "\n"
    return new


# ---------------------------------------------------------------------------
# Notice / refusal text builders (pure; used by agent loop guidance + gates)
# ---------------------------------------------------------------------------

_HOW_TO_FILL = (
    "Fill sections one at a time: use WorkspaceFilePatchRequest to replace a "
    "single pending section's body with your cited answer for that section "
    "(never rewrite the whole report in one write)."
)


def progress_notice(path: str, total: int, answered: int, pending: list[str]) -> str:
    """Per-step "N of M sections answered" progress line for the deliverable."""
    names = ", ".join(pending) if pending else "none"
    return (
        f"DELIVERABLE PROGRESS {path}: {answered} of {total} sections answered; "
        f"pending: {names}. {_HOW_TO_FILL}"
    )


def stall_notice(path: str, pending: list[str]) -> str:
    """Notice shown when consecutive steps add no new source and no section."""
    names = ", ".join(pending) if pending else "none"
    return (
        f"DELIVERABLE STALL: no new sources or answered sections for several steps. "
        f"Fill the pending sections ({names}) in {path} now with what you already "
        f"know, marking any gaps honestly inside those sections."
    )


def oversized_write_notice(path: str, length: int, limit: int) -> str:
    return (
        f"DELIVERABLE WRITE TOO LARGE: your write to {path} was {length} characters "
        f"(limit {limit}). Write one section at a time: replace a single pending "
        f"section per WorkspaceFilePatchRequest instead of re-sending the whole report."
    )


def truncated_write_notice(path: str = "") -> str:
    tail = f" destined for {path}" if path else ""
    return (
        f"Your last write{tail} was cut off before it could be saved. "
        f"Write one section at a time: replace a single pending section per "
        f"WorkspaceFilePatchRequest instead of writing the whole report."
    )


def gate_refusal(action: str, path: str, pending: list[str], *, hard: bool) -> str:
    """Refusal returned by the deliverable driving/writing gate."""
    names = ", ".join(pending) if pending else "none"
    phase = (
        "The research phase is over and the deliverable still has pending sections"
        if hard
        else "You have reached the write-the-deliverable point"
    )
    why = (
        f"{phase}; every other action is refused until you fill the pending "
        f"sections: {names}."
        if hard
        else f"{phase}; use this turn to answer a pending section ({names})."
    )
    return (
        f"ACTION REFUSED ({action}): {why} Target {path} with "
        f"WorkspaceFilePatchRequest - one section per write - and cite your "
        f"sources inside each answer."
    )


# ---------------------------------------------------------------------------
# Config-from-env helpers (env-overridable, defaults per the brief)
# ---------------------------------------------------------------------------

def deliverable_max_write_chars() -> int:
    raw = os.environ.get(_LENGTH_LIMIT_ENV, "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 8000
    return max(1, value)


# ---------------------------------------------------------------------------
# Output-size guard (brief item 6): one huge deliverable write is exactly how
# a reply gets cut off before its tool call closes, so it is refused up front
# and the model is told to fill one section per write instead.
# ---------------------------------------------------------------------------

_FILL_WRITE_ACTIONS = frozenset({
    "workspacefilewriterequest",
    "multifileeditrequest",
    "workspacefilepatchrequest",
})
_PATH_KEYS = ("file_path", "path")


def _norm_path(path: object) -> str:
    """Lower-cased workspace path without a leading ``./`` or slashes."""
    cleaned = str(path or "").strip().strip('"').strip("'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/").strip().lower()


def _payload_write_paths(payload: dict) -> list[str]:
    paths: list[str] = []
    direct = next(
        (
            payload.get(key)
            for key in _PATH_KEYS
            if isinstance(payload.get(key), str) and payload.get(key).strip()
        ),
        None,
    )
    if isinstance(direct, str) and direct.strip():
        paths.append(direct)
    edits = payload.get("edits")
    if isinstance(edits, list):
        for edit in edits:
            if not isinstance(edit, dict):
                continue
            for key in _PATH_KEYS:
                value = edit.get(key)
                if isinstance(value, str) and value.strip():
                    paths.append(value)
                    break
    return paths


def _payload_added_chars(payload: dict) -> int:
    """How many characters the write/patch would save (worst case: everything)."""
    content = payload.get("content")
    if isinstance(content, str):
        return len(content)
    total = 0
    for key in ("chunks", "edits", "patch"):
        chunk_list = payload.get(key)
        if not isinstance(chunk_list, list):
            continue
        for chunk in chunk_list:
            if isinstance(chunk, str):
                total += len(chunk)
                continue
            if not isinstance(chunk, dict):
                continue
            for body_key in ("new_text", "replacement_content", "content", "body"):
                value = chunk.get(body_key)
                if isinstance(value, str):
                    total += len(value)
                    break
    return total


def deliverable_write_too_large(
    action_name: object,
    payload: object,
    deliverable_path: str,
    *,
    limit: int | None = None,
) -> str | None:
    """Refusal for a single deliverable write above the section-fill size limit.

    ``deliverable_path`` is only passed while sections of the deliverable are
    still pending, so fully answered reports keep falling outside this guard.
    Returns ``None`` when the write is small enough (or not a deliverable fill
    write at all).
    """
    if not deliverable_path or not isinstance(payload, dict):
        return None
    normalized = re.sub(r"[\s_]+", "", str(action_name or "")).lower()
    if normalized not in _FILL_WRITE_ACTIONS:
        return None
    paths = _payload_write_paths(payload)
    target = _norm_path(deliverable_path)
    if not paths or not target:
        return None
    matched = [
        path
        for path in paths
        if _norm_path(path) == target
        or _norm_path(path).rsplit("/", 1)[-1] == target.rsplit("/", 1)[-1]
    ]
    if not matched:
        return None
    maximum = deliverable_max_write_chars() if limit is None else max(1, int(limit))
    length = _payload_added_chars(payload)
    if length <= maximum:
        return None
    return oversized_write_notice(matched[0], length, maximum)


def parse_section_state(raw: object) -> dict | None:
    """Parse the persisted mission-state blob ``{"total": n, "answered": m}``.

    Returns ``{"sections_total": n, "sections_answered": m}`` (both non-negative
    ints, answered capped at total) or ``None`` when the blob is unusable.
    """
    data = raw
    if isinstance(data, (bytes, bytearray)):
        data = bytes(data).decode("utf-8", "ignore")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    try:
        total = max(0, int(data.get("total")))
        answered = max(0, int(data.get("answered")))
    except (TypeError, ValueError):
        return None
    return {
        "sections_total": total,
        "sections_answered": answered if answered <= total else total,
    }


def deliverable_stall_steps() -> int:
    for name in _STALL_STEPS_ENV_ALIASES:
        raw = os.environ.get(name, "")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
        break
    return 8
