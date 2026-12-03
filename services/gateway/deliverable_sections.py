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
import math
import os
import re
from collections.abc import Iterable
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
#: Steps with a pending section and no answered section before the escalation
#: is armed. Distinct from ``DELIVERABLE_STALL_STEPS``: new sources do not
#: reset this clock, so a model that keeps researching is still stopped.
SECTION_PROGRESS_STALL_STEPS_ENV = "SECTION_PROGRESS_STALL_STEPS"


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


_ITEM_LINE_RE = re.compile(r"^\s*(?:\(\d+\)|\d+[.)]|[-*+\u2022])\s+")
_PATH_TOKEN_BOUNDARY = r"(?<![\w./-]){}(?![\w.-])"


def _indent_width(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _path_tokens(path: str) -> list[str]:
    """Full normalized path and its basename, longest first (for removal)."""
    normalized = _norm_path(path)
    if not normalized:
        return []
    tokens = [normalized]
    basename = normalized.rsplit("/", 1)[-1]
    if basename and basename != normalized:
        tokens.append(basename)
    return tokens


def _line_mentions_path(line: str, path: str) -> bool:
    lowered = str(line or "").lower().replace("\\", "/")
    return any(
        re.search(_PATH_TOKEN_BOUNDARY.format(re.escape(token)), lowered)
        for token in _path_tokens(path)
    )


def _path_line_index(lines: list[str], path: str, all_paths: list[str]) -> int | None:
    """Line that introduces *path*: prefer a list item, else its first mention."""
    first_mention: int | None = None
    for index, line in enumerate(lines):
        if not _line_mentions_path(line, path):
            continue
        if first_mention is None:
            first_mention = index
        if _ITEM_LINE_RE.match(line):
            return index
    return first_mention


def _deliverable_block(
    lines: list[str], index: int, path: str, all_paths: list[str]
) -> list[str]:
    """The list item (with indented continuation lines) that introduces *path*."""
    base_indent = _indent_width(lines[index])
    start = index
    if not _ITEM_LINE_RE.match(lines[index]):
        # The path may sit on a continuation line of its item; walk back to the
        # item line that owns it.
        walk = index - 1
        while walk >= 0 and lines[walk].strip():
            if _ITEM_LINE_RE.match(lines[walk]) and _indent_width(lines[walk]) < base_indent:
                start = walk
                base_indent = _indent_width(lines[walk])
                break
            walk -= 1
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if not line.strip():
            following = next((rest for rest in lines[end + 1:] if rest.strip()), "")
            deeper = following and _indent_width(following) > base_indent
            other_name = any(
                _line_mentions_path(following, other)
                for other in all_paths
                if _norm_path(other) != _norm_path(path)
            )
            if deeper and not other_name:
                end += 1
                continue
            break
        if any(
            _line_mentions_path(line, other)
            for other in all_paths
            if _norm_path(other) != _norm_path(path)
        ):
            break
        if _ITEM_LINE_RE.match(line) and _indent_width(line) <= base_indent:
            break
        end += 1
    return lines[start:end]


#: Any file name in a description, not only the gated ``.md``/``.txt``/``.rst``
#: names (a shared item often also names its ``.docx`` twin).
_FILE_TOKEN_RE = re.compile(
    r"(?<![\w./-])(?:[\w.-]+/)*[\w-]+(?:\.[A-Za-z0-9]{1,8}){1,2}(?![\w.-])"
)
#: A bare extension mention (".docx"), left over after names are stripped.
_BARE_EXTENSION_RE = re.compile(r"(?<![\w-])\.[A-Za-z0-9]{2,8}\b")
_LEADING_SEPARATOR_RE = re.compile(r"^[\s,;:&+\-\u2013\u2014]+")
_LEADING_CONJUNCTION_RE = re.compile(r"^(?:and|or)\b[\s,;:&+\-\u2013\u2014]*", re.IGNORECASE)


def _tidy_line(line: str) -> str:
    """Remove stray separators left behind by stripped file names."""
    text = " ".join(str(line or "").split())
    text = re.sub(r"\s+([,;:.])", r"\1", text)
    text = re.sub(r"(?:\s*,\s*)+", ", ", text)
    text = re.sub(r",\s*(?:and|or)\s*", ", ", text)
    text = re.sub(r"\b(?:and|or)\b\s*([,;:])", r"\1", text)
    previous = None
    while previous != text:
        previous = text
        text = _LEADING_SEPARATOR_RE.sub("", text)
        text = _LEADING_CONJUNCTION_RE.sub("", text)
    return text.strip()


def _clean_description(block: list[str], all_paths: list[str]) -> str:
    """Strip the item marker and every deliverable name from the item text."""
    text = "\n".join(block)
    text = _ITEM_LINE_RE.sub("", text, count=1)
    for other in sorted(all_paths, key=lambda item: len(str(item)), reverse=True):
        for token in _path_tokens(other):
            text = re.sub(
                _PATH_TOKEN_BOUNDARY.format(re.escape(token)),
                " ",
                text,
                flags=re.IGNORECASE,
            )
    text = _FILE_TOKEN_RE.sub(" ", text)
    text = _BARE_EXTENSION_RE.sub(" ", text)
    return "\n".join(_tidy_line(line) for line in text.splitlines()).strip()


def _logical_deliverable_stems(paths: list[str]) -> list[str]:
    """Distinct basenames without extensions, in order (``A.md``/``A.docx``)."""
    stems: list[str] = []
    for path in paths:
        stem = os.path.splitext(os.path.basename(_norm_path(path)))[0]
        if stem and stem not in stems:
            stems.append(stem)
    return stems


def _split_shared_description(description: str) -> list[str]:
    """Split "a manuscript ... and a script ..." into its paired clauses.

    Only top-level " and <article> ..." boundaries split, so the conjunctions
    inside a parenthesized list (and inside the second clause's own list) keep
    their clause intact.
    """
    text = " ".join(str(description or "").split())
    parts: list[str] = []
    depth = 0
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith(" and ", index):
            tail = text[index + 5:]
            if re.match(r"(?:a|an|the)\s+\w", tail, re.IGNORECASE):
                parts.append(text[start:index].strip())
                start = index + 5
        index += 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def deliverable_descriptions(query: str, paths: list[str]) -> dict[str, str]:
    """The query text that describes each required deliverable.

    Every deliverable owns the list item (or sentence) that introduces it, with
    the file names removed.  A shared item that names several deliverables in
    order ("A.md ... and B.md ...: a manuscript ... and a script ...") gives
    each one its own paired clause; otherwise they keep the shared description.
    """
    clean = [str(path).strip() for path in paths if str(path).strip()]
    lines = str(query or "").splitlines()
    indexes: dict[str, int | None] = {
        path: _path_line_index(lines, path, clean) for path in clean
    }
    groups: dict[int | None, list[str]] = {}
    for path, index in indexes.items():
        groups.setdefault(index, []).append(path)

    descriptions: dict[str, str] = {}
    for index, group in groups.items():
        if index is None:
            for path in group:
                descriptions[path] = ""
            continue
        description = _clean_description(
            _deliverable_block(lines, index, group[0], clean), clean
        )
        stems = _logical_deliverable_stems(group)
        parts = _split_shared_description(description)
        if len(parts) >= 2 and len(parts) == len(stems):
            for stem in stems:
                for path in group:
                    if os.path.splitext(os.path.basename(_norm_path(path)))[0] == stem:
                        descriptions[path] = parts[stems.index(stem)]
        else:
            for path in group:
                descriptions[path] = description
    return descriptions


_LETTER_MARKER_RE = re.compile(r"(?<![\w(])\(([A-Ha-h])\)\s*")
_TALK_FORMAT_RE = re.compile(r"\b(?:manuscript|talk|script)\b", re.IGNORECASE)


def _lettered_items(text: str) -> list[str]:
    """Items of a lettered list, e.g. "(a) ... and (b) ...", in order."""
    matches = list(_LETTER_MARKER_RE.finditer(text))
    if not matches:
        return []
    sequences: list[list[re.Match[str]]] = []
    current: list[re.Match[str]] = []
    expected: str | None = None
    for match in matches:
        letter = match.group(1).lower()
        if current and letter == expected:
            current.append(match)
        else:
            if current:
                sequences.append(current)
            current = [match]
        expected = chr(ord(letter) + 1)
    sequences.append(current)
    best = max(sequences, key=len)
    if len(best) < 2:
        return []
    items: list[str] = []
    for position, match in enumerate(best):
        end = best[position + 1].start() if position + 1 < len(best) else len(text)
        items.append(text[match.end():end])
    return items


def _short_item_title(item: str) -> str:
    """A short section title from a lettered item's leading phrase."""
    original = " ".join(str(item or "").split())
    text = re.sub(r"\([^()]*\)", " ", original)
    text = " ".join(text.split()).strip(" .,;:")
    first, _, remainder = text.partition(",")
    segment = first.strip()
    if ";" in segment:
        segment = segment.split(";", 1)[0].strip()
    # "exegesis of A, B and C" heads a list; "history of D, explicitly ..." does not.
    head_match = re.match(r"^(?P<head>.+?)\s+of\s+(?P<object>\S+)$", segment)
    if (
        head_match
        and re.match(r"^[A-Z0-9]", remainder.strip())
        and re.search(r"\band\b", remainder, re.IGNORECASE)
    ):
        segment = head_match.group("head")
    segment = re.sub(
        r"\s+(?:using|including|covering|that|which|where|explicitly|especially|noting)\b.*$",
        "",
        segment,
        flags=re.IGNORECASE,
    )
    segment = re.sub(
        r"\s+(?:and|or|of|with|the|a|an)$", "", segment, flags=re.IGNORECASE
    )
    segment = re.sub(r"^(?:the|a|an)\s+", "", segment, flags=re.IGNORECASE)
    segment = segment.strip(" .,;:") or original
    return segment[:1].upper() + segment[1:]


def _list_item_title(item: str) -> str:
    """The full text of a parenthesized/"with ..." list item as a title."""
    text = " ".join(str(item or "").split()).strip(" .,;:")
    text = re.sub(r"^(?:and|or)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:the|a|an)\s+", "", text, flags=re.IGNORECASE)
    return text[:1].upper() + text[1:] if text else FALLBACK_SECTION_TITLE


def _split_list_items(text: str) -> list[str]:
    parts = re.split(r",|\s+and\s+|\s+&\s+", str(text or ""))
    return [part.strip(" .;:") for part in parts if part.strip(" .;:")]


def _parenthesized_list_items(text: str) -> list[str]:
    """The longest (a, b, c) parenthesized list in *text*, if any."""
    groups: list[str] = []
    stack: list[int] = []
    for position, char in enumerate(text):
        if char == "(":
            stack.append(position)
        elif char == ")" and stack:
            start = stack.pop()
            groups.append(text[start + 1:position])
    best: list[str] = []
    for group in groups:
        if "," not in group:
            continue
        items = _split_list_items(group)
        if len(items) >= 3 and len(items) > len(best):
            best = items
    return best


def _with_list_items(text: str) -> list[str]:
    """Items of a "with X, Y, Z" list (a length/format note never qualifies)."""
    best: list[str] = []
    for clause in re.split(r"[;\n]", text):
        for match in re.finditer(r"\bwith\s+(.+)", clause, re.IGNORECASE):
            tail = re.split(r"(?<!\.)\.\s", match.group(1))[0]
            items = _split_list_items(tail)
            if len(items) >= 2 and len(items) > len(best):
                best = items
    return best


def _talk_frame(sections: list[str]) -> list[str]:
    return ["Opening", *sections, "Closing"]


def derive_description_sections(description: str) -> list[str]:
    """Section titles from one deliverable's description in the query.

    Numbered/bulleted/question lists keep the existing derivation.  Otherwise
    the prose shapes a mission author actually writes are read: a lettered
    ``(a)/(b)/(c)`` list, a parenthesized ``(one, two, three)`` list, or a
    ``with X, Y and Z`` list (plus an opening/closing frame for a talk).
    """
    items = _query_items(description)
    if items:
        return [section_title(item, idx) for idx, item in enumerate(items, 1)]
    lettered = _lettered_items(description)
    if lettered:
        return [_short_item_title(item) for item in lettered]
    parenthesized = _parenthesized_list_items(description)
    if parenthesized:
        return [_list_item_title(item) for item in parenthesized]
    with_items = _with_list_items(description)
    if with_items:
        sections = [_list_item_title(item) for item in with_items]
        return _talk_frame(sections) if _TALK_FORMAT_RE.search(description) else sections
    if _TALK_FORMAT_RE.search(description):
        return _talk_frame([])
    return [FALLBACK_SECTION_TITLE]


def section_titles_for_deliverable(query: str, paths: list[str], path: str) -> list[str]:
    """Sections for one required deliverable.

    A single-deliverable mission keeps the whole-query derivation unchanged.
    With several deliverables, each one derives sections only from its own
    description, so one file's question list never lands on another file.
    """
    clean = [str(item).strip() for item in paths if str(item).strip()]
    if len(clean) <= 1:
        return derive_sections(query)
    description = deliverable_descriptions(query, clean).get(str(path).strip(), "")
    return derive_description_sections(description)


def first_pending_section(
    paths: list[str], progress: dict[str, tuple[int, int, list[str]]]
) -> tuple[str, list[str]]:
    """The earliest deliverable (in required order) that still has pending sections."""
    for raw_path in paths:
        key = str(raw_path).strip()
        entry = progress.get(key)
        if entry and entry[2]:
            return key, list(entry[2])
    return "", []


def salvage_deliverables(
    paths: list[str],
    *,
    missing: list[str] | tuple[str, ...] = (),
    progress: dict[str, tuple[int, int, list[str]]] | None = None,
) -> list[str]:
    """Every deliverable end-of-run salvage must fill, in required order.

    Missing files come first only when they are also in the required order;
    files that exist but still hold pending sections are included too, so one
    salvage pass cannot leave another deliverable untouched.
    """
    ordered = [str(path).strip() for path in paths if str(path).strip()]
    for path in missing:
        key = str(path).strip()
        if key and key not in ordered:
            ordered.append(key)
    wanted = {str(path).strip() for path in missing if str(path).strip()}
    found_progress = progress or {}
    targets: list[str] = []
    for key in ordered:
        entry = found_progress.get(key)
        if key in wanted or (entry and entry[2]):
            targets.append(key)
    return targets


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

#: Rough characters per model token, and the share of the live output limit a
#: single section write may use. A cut-off reply showed the model sizes its
#: writes against the whole output budget, so the harness states the per-section
#: budget explicitly instead of hardcoding a character count.
CHARS_PER_TOKEN = 3
SECTION_OUTPUT_FRACTION = 0.6


def section_write_max_chars(num_predict: object) -> int:
    """Characters one section write may add, derived from the live output limit."""
    try:
        tokens = int(num_predict)
    except (TypeError, ValueError):
        tokens = 0
    return max(0, int(tokens * CHARS_PER_TOKEN * SECTION_OUTPUT_FRACTION))


def section_budget_hint(num_predict: object, *, file_count: int = 1) -> str:
    """The "one section per write call, at most N chars" budget line."""
    limit = section_write_max_chars(num_predict)
    across = f" across {file_count} files" if file_count > 1 else ""
    return (
        f"Write one section per write call{across}, at most {limit} chars per "
        f"section (the live output limit allows about {limit})."
    )


def section_evidence_hint(
    skeleton: str, pending: Iterable[str], *, max_chars: int = 400
) -> str | None:
    """Any guidance already written inside the pending section of a skeleton.

    Skeletons normally hold only the pending marker, but a skeleton (or a file
    the mission already started) may carry a note about which source answers
    the section. Repeating that note after a cut-off saves a re-read.
    """
    title = _first_pending(pending)
    if not title or not skeleton:
        return None
    lines: list[str] = []
    collecting = False
    for line in skeleton.splitlines():
        if re.match(r"^## ", line):
            collecting = _match_section_heading(title, line)
            continue
        if not collecting:
            continue
        text = line.strip()
        if not text or is_pending_body(text):
            continue
        lines.append(text)
    if not lines:
        return None
    return " ".join(lines)[: max(0, int(max_chars))].strip() or None


SECTION_ANCHOR_MAX_CHARS = 1200


def _raw_section_anchor(text: str, title: str) -> tuple[str, str] | None:
    """Return the actual heading and its exact section text, without trailing gaps."""
    found: re.Match[str] | None = None
    end = len(text)
    for match in re.finditer(r"^## [^\n]*(?:\n|$)", text, re.MULTILINE):
        if found is not None:
            end = match.start()
            break
        if _match_section_heading(title, match.group(0).rstrip("\r\n")):
            found = match
    if found is None:
        return None
    heading = found.group(0).rstrip("\r\n")
    return heading, text[found.start():end].rstrip("\r\n")


def section_patch_guidance(
    text: str,
    path: str,
    pending: Iterable[str],
    workspace_id: object,
    *,
    max_chars: int = SECTION_ANCHOR_MAX_CHARS,
) -> str | None:
    """Show the exact current section anchor and a ready one-chunk patch."""
    section = _first_pending(pending)
    raw = _raw_section_anchor(text or "", section) if section else None
    if raw is None:
        return None
    heading, anchor = raw
    limit = max(1, int(max_chars))
    truncated = len(anchor) > limit
    old_text = anchor[:limit]
    patch = {
        "@type": "WorkspaceFilePatchRequest",
        "file_path": path,
        "workspace_id": str(workspace_id or ""),
        "chunks": [
            {
                "old_text": old_text,
                "new_text": f"{heading}\n\n<your section text>",
            }
        ],
    }
    bounds = (
        f"Section '{section}' in {path}. The anchor below is verbatim and bounded "
        f"to {limit} characters."
    )
    if truncated:
        bounds += f" ANCHOR TRUNCATED to the first {limit} characters."
    return (
        f"{bounds}\n"
        f"BEGIN EXACT SECTION ANCHOR\n{old_text}\nEND EXACT SECTION ANCHOR\n"
        "Replace <your section text> with the section answer and keep the heading.\n"
        "BEGIN READY PATCH TEMPLATE\n"
        f"{json.dumps(patch, ensure_ascii=False, indent=2)}\n"
        "END READY PATCH TEMPLATE"
    )


def _append_patch_anchor(message: str, patch_anchor: str | None) -> str:
    return f"{message}\n\n{patch_anchor}" if patch_anchor else message


def _first_pending(pending: Iterable[str]) -> str:
    for name in pending or ():
        text = " ".join(str(name or "").split())
        if text:
            return text
    return ""


def next_section_step(
    path: str,
    pending: Iterable[str],
    num_predict: object = 3072,
    *,
    evidence_hint: str | None = None,
    patch_anchor: str | None = None,
) -> str:
    """The concrete next step: ONE named pending section within the budget.

    Used both for the per-iteration budget hint and, after a cut-off reply,
    instead of the old generic "ask for a smaller step" guidance.
    """
    section = _first_pending(pending)
    limit = section_write_max_chars(num_predict)
    hint = (
        f" Evidence hint from the skeleton: {evidence_hint}."
        if evidence_hint
        else ""
    )
    return _append_patch_anchor(
        (
            f"Next step: write ONLY section '{section}' in {path} now, as a single "
            f"WorkspaceFilePatchRequest call that replaces that section's pending "
            f"body. Keep the new text at or below {limit} characters "
            f"(num_predict x {CHARS_PER_TOKEN} chars/token x {SECTION_OUTPUT_FRACTION}). "
            f"Do not re-read sources and do not resend the whole report.{hint}"
        ),
        patch_anchor,
    )


def cut_off_section_correction(
    char_count: int,
    path: str,
    pending: Iterable[str],
    num_predict: object = 3072,
    *,
    evidence_hint: str | None = None,
    patch_anchor: str | None = None,
) -> str:
    """Correction after a cut-off write: one named section within the budget."""
    return (
        f"Your write was cut off after {max(0, int(char_count or 0))} characters "
        f"(the reply hit the output limit). "
        + next_section_step(
            path,
            pending,
            num_predict,
            evidence_hint=evidence_hint,
            patch_anchor=patch_anchor,
        )
    )


def progress_notice(
    path: str,
    total: int,
    answered: int,
    pending: list[str],
    *,
    file_count: int = 1,
    max_chars: int | None = None,
) -> str:
    """Per-step "N of M sections answered" progress line for the deliverables."""
    names = ", ".join(pending) if pending else "none"
    across = f" across {file_count} files" if file_count > 1 else ""
    budget = (
        f" Write one section per write call, at most {int(max_chars)} chars per "
        f"section."
        if max_chars is not None
        else ""
    )
    return (
        f"DELIVERABLE PROGRESS {path}: {answered} of {total} sections"
        f" answered{across}; pending: {names}. {_HOW_TO_FILL}{budget}"
    )


def stall_notice(path: str, pending: list[str]) -> str:
    """Notice shown when consecutive steps add no new source and no section."""
    names = ", ".join(pending) if pending else "none"
    return (
        f"DELIVERABLE STALL: no new sources or answered sections for several steps. "
        f"Fill the pending sections ({names}) in {path} now with what you already "
        f"know, marking any gaps honestly inside those sections."
    )


# ---------------------------------------------------------------------------
# Named evidence: the items a brief or skeleton names explicitly
# ---------------------------------------------------------------------------
#
# A brief often names the passages, terms, URLs and files it expects the
# mission to fetch.  These helpers pull those names out generically so the loop
# can tell which were fetched, nudge the model to batch the rest, and excuse a
# bounded number of first fetches from the section-progress stall.

#: One reply normally carries about this many evidence calls when the model
#: batches them; used to size the first-fetch allowance.
EVIDENCE_BATCH_SIZE = 4

#: Cap on the cached-source digest attached to section guidance.
SOURCE_DIGEST_EXCERPT_CHARS = 400
SOURCE_DIGEST_TOTAL_CHARS = 1200

_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+", re.IGNORECASE)
_QUOTED_RE = re.compile(r"`([^`\n]{2,120})`|\"([^\"\n]{2,120})\"|'([^'\n]{2,120})'")
_PATH_RE = re.compile(
    r"(?<![\w/])(?:\.{0,2}/)?(?:[\w.-]+/)*[\w.-]+\.(?:md|markdown|txt|json|csv|tsv|"
    r"pdf|docx|doc|xlsx|xls|html?|xml|ya?ml|py|js|jsx|ts|tsx|go|rs|java|rb|sh|sql|"
    r"toml|ini|cfg|conf|log)(?![\w])",
    re.IGNORECASE,
)
_REFERENCE_RE = re.compile(
    r"\b(?:[Cc]hapter|[Ss]ection|[Pp]art|[Aa]ppendix|[Ff]igure|[Tt]able|"
    r"[Aa]rticle|[Cc]lause|[Rr]ule|[Ss]tep|[Pp]hase|[Vv]ersion|[Vv]olume|"
    r"[Ii]ssue)\s+[0-9IVXLC][\w.:-]*"
    r"|\b[A-Z]{2,6}[-\s]?\d{2,5}\b"
    r"|\b[A-Z][A-Za-z0-9]+(?:\s+[A-Z0-9][\w-]*){0,3}\s+\d+:\d+(?:-\d+)?\b"
)
_EVIDENCE_FIELD_ORDER = (
    "ref",
    "reference",
    "query",
    "q",
    "term",
    "topic",
    "title",
    "path",
    "file_path",
    "url",
)


@dataclass(frozen=True)
class NamedEvidence:
    """One item the brief names explicitly, with the shape that named it."""

    text: str
    kind: str  # "url" | "path" | "term" | "reference"


def _evidence_key(text: object) -> str:
    """Case- and whitespace-insensitive identity for a named evidence item."""
    return (
        re.sub(r"\s+", " ", str(text or ""))
        .strip()
        .strip(".,;:()[]{}<>\"'`")
        .lower()
    )


def extract_named_evidence(
    text: str, *, exclude: Iterable[str] = ()
) -> list[NamedEvidence]:
    """Pull the URLs, paths, quoted terms and reference-like tokens out of text.

    Order is stable and duplicates collapse to the first (strongest) kind, so a
    URL is not also reported as a bare path.  ``exclude`` drops deliverable
    paths, which are named in the brief but are outputs, not evidence.
    """
    if not text:
        return []
    excluded = {_evidence_key(item) for item in exclude if str(item or "").strip()}
    found: dict[str, NamedEvidence] = {}
    url_spans: list[tuple[int, int]] = []

    def add(raw: object, kind: str) -> None:
        value = str(raw or "").strip().strip(".,;:()[]{}<>\"'`")
        key = _evidence_key(value)
        if len(key) < 2 or len(key) > 120 or key in found or key in excluded:
            return
        if key.isdigit():
            return
        found[key] = NamedEvidence(value, kind)

    for match in _URL_RE.finditer(text):
        add(match.group(0), "url")
        url_spans.append(match.span())
    for match in _PATH_RE.finditer(text):
        if any(start <= match.start() < end for start, end in url_spans):
            continue
        add(match.group(0), "path")
    for match in _QUOTED_RE.finditer(text):
        add(next((group for group in match.groups() if group), ""), "term")
    for match in _REFERENCE_RE.finditer(text):
        add(match.group(0), "reference")
    return list(found.values())


def remaining_named_evidence(
    items: Iterable[NamedEvidence], fetched: Iterable[str]
) -> list[NamedEvidence]:
    """The named items whose identity is not in ``fetched``."""
    seen = {_evidence_key(item) for item in fetched}
    return [item for item in items if _evidence_key(item.text) not in seen]


def named_evidence_in_text(items: Iterable[NamedEvidence], text: object) -> list[str]:
    """The named items whose text appears in ``text`` (payload or result)."""
    haystack = _evidence_key(text)
    if not haystack:
        return []
    return [item.text for item in items if _evidence_key(item.text) in haystack]


def required_first_fetch_cap(named_count: object, stall_steps: object) -> int:
    """How many first fetches of named items may skip the stall clock.

    Sized by the number of named items divided by a typical batch size, or a
    quarter of the stall budget, whichever is smaller.  A brief that names any
    evidence always gets at least one exempt fetch.
    """
    try:
        count = max(0, int(named_count))
        budget = max(0, int(stall_steps))
    except (TypeError, ValueError):
        return 0
    if count <= 0:
        return 0
    by_batch = count // max(1, EVIDENCE_BATCH_SIZE)
    by_budget = max(1, budget // 4)
    return max(1, min(by_batch or 1, by_budget))


def _replace_in_strings(value: object, old_key: str, new_text: str) -> object:
    if isinstance(value, str):
        if not old_key:
            return value
        pattern = re.compile(re.escape(old_key), re.IGNORECASE)
        return pattern.sub(new_text, value) if pattern.search(value) else value
    if isinstance(value, list):
        return [_replace_in_strings(item, old_key, new_text) for item in value]
    if isinstance(value, dict):
        return {
            key: _replace_in_strings(item, old_key, new_text)
            for key, item in value.items()
        }
    return value


def evidence_batch_calls(
    template_call: object,
    fetched_item: object,
    remaining: Iterable[NamedEvidence],
    *,
    max_calls: int = 16,
) -> list[dict]:
    """Clone the single evidence call once per remaining item, ready to batch.

    The fetched item's text is substituted where it appeared in the template;
    when the template carried no such text, the first recognised evidence field
    (ref, query, path, url and so on) is set to the item instead.
    """
    template = template_call if isinstance(template_call, dict) else {}
    action = str(template.get("action") or template.get("@type") or "").strip()
    nested = template.get("payload")
    payload = (
        nested
        if isinstance(nested, dict)
        else {
            key: value
            for key, value in template.items()
            if key not in ("action", "@type", "payload")
        }
    )
    old_key = _evidence_key(fetched_item)
    calls: list[dict] = []
    for item in list(remaining)[: max(0, int(max_calls))]:
        clone = json.loads(json.dumps(payload, default=str))
        replaced = False
        if old_key:
            for key, value in list(clone.items()):
                new_value = _replace_in_strings(value, old_key, item.text)
                if new_value != value:
                    clone[key] = new_value
                    replaced = True
        if not replaced:
            field = next(
                (name for name in _EVIDENCE_FIELD_ORDER if name in clone), None
            )
            clone[field or "query"] = item.text
        calls.append({"action": action, **clone})
    return calls


def evidence_batch_nudge(
    template_call: object,
    fetched_item: object,
    remaining: Iterable[NamedEvidence],
    *,
    max_calls: int = 16,
) -> str | None:
    """A ready JSON array that fetches every remaining named item in one reply."""
    items = list(remaining)
    if len(items) < 2:
        return None
    calls = evidence_batch_calls(
        template_call, fetched_item, items, max_calls=max_calls
    )
    if not calls:
        return None
    shown = min(len(items), max(0, int(max_calls)))
    names = ", ".join(item.text for item in items[:shown])
    more = f" (and {len(items) - shown} more)" if len(items) > shown else ""
    return (
        f"BATCH NUDGE: you fetched one named item per reply. {len(items)} named "
        f"item(s) remain: {names}{more}. Fetch them all in ONE reply as a JSON "
        f"array of tool calls, one per item, instead of one call per step:\n"
        f"{json.dumps(calls, ensure_ascii=False)}"
    )


_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "again",
        "also",
        "and",
        "are",
        "because",
        "been",
        "before",
        "between",
        "both",
        "but",
        "can",
        "could",
        "does",
        "each",
        "from",
        "have",
        "how",
        "into",
        "its",
        "more",
        "most",
        "not",
        "now",
        "other",
        "our",
        "over",
        "same",
        "should",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "under",
        "until",
        "very",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "would",
        "your",
    }
)


def _section_reference_tokens(text: str) -> set[str]:
    """Words and named items a pending section refers to."""
    tokens = {_evidence_key(item.text) for item in extract_named_evidence(text)}
    for word in re.findall(r"[A-Za-z][A-Za-z0-9'-]{3,}", text or ""):
        lowered = word.lower()
        if lowered not in _STOPWORDS:
            tokens.add(lowered)
    return {token for token in tokens if len(token) >= 4}


def first_section_research_notice(
    action_name: object,
    payload: object,
    *,
    pending_sections: Iterable[str],
    reason: str | None = None,
    num_predict: object = 3072,
) -> str | None:
    """Allow one research fetch that names an item in the pending section.

    The section-progress stall can arm before any section exists, and the very
    first section then needs the fetch its own heading names.  This returns a
    notice (never a refusal) for that single fetch; the caller consumes the
    one-shot allowance afterwards.
    """
    if _normalized_action(action_name) not in _EXTERNAL_RESEARCH_ACTIONS:
        return None
    section = _first_pending(pending_sections)
    if not section:
        return None
    wanted = _section_reference_tokens(section)
    if not wanted:
        return None
    haystack = _evidence_key(json.dumps(payload or {}, ensure_ascii=False, default=str))
    if not any(token in haystack for token in wanted):
        return None
    limit = section_write_max_chars(num_predict)
    label = f"WRITE MODE ({reason})" if reason else "WRITE MODE"
    return (
        f"{label}: this research names an item from the pending section "
        f"'{section}', so the first fetch is allowed once. After it lands, "
        f"write section '{section}' in the deliverable as one "
        f"WorkspaceFilePatchRequest call (at most {limit} chars)."
    )


def section_guidance_digest(
    section: str,
    required_items: Iterable[str] = (),
    sources: dict[str, str] | None = None,
    *,
    source_files: dict[str, str] | None = None,
    exclude: Iterable[str] = (),
    max_excerpt_chars: int = SOURCE_DIGEST_EXCERPT_CHARS,
    max_total_chars: int = SOURCE_DIGEST_TOTAL_CHARS,
) -> str | None:
    """The cached-source digest a pending section's guidance should carry.

    References come from the section heading and the brief items for its file,
    so a second deliverable that quotes the same sources gets their excerpts
    without the model re-reading its own cache.  Sources the section does not
    name are never included.
    """
    if not section or not sources:
        return None
    ref_text = "\n".join(
        [section]
        + [str(item) for item in required_items if str(item or "").strip()]
    )
    references = [
        item.text for item in extract_named_evidence(ref_text, exclude=exclude)
    ]
    if not references:
        return None
    return section_source_digest(
        references,
        sources,
        source_files=source_files,
        section=section,
        max_excerpt_chars=max_excerpt_chars,
        max_total_chars=max_total_chars,
    )


def section_source_digest(
    references: Iterable[str],
    sources: dict[str, str],
    *,
    source_files: dict[str, str] | None = None,
    section: str = "",
    max_excerpt_chars: int = SOURCE_DIGEST_EXCERPT_CHARS,
    max_total_chars: int = SOURCE_DIGEST_TOTAL_CHARS,
) -> str | None:
    """Bounded verbatim excerpts from cached sources the section references.

    Only sources whose key or text contains one of ``references`` are included,
    so a section never sees evidence it did not name.  Each excerpt is capped,
    the total is capped, and every entry names its cache file.
    """
    keys = [
        _evidence_key(item)
        for item in references
        if len(_evidence_key(item)) >= 4
    ]
    if not keys or not sources:
        return None
    excerpt_cap = max(80, int(max_excerpt_chars))
    total_cap = max(excerpt_cap, int(max_total_chars))
    lines: list[str] = []
    used = 0
    for source_key, text in sources.items():
        if not isinstance(text, str) or not text.strip():
            continue
        haystack = f"{source_key}\n{text}".lower()
        hit = next((key for key in keys if key in haystack), None)
        if hit is None:
            continue
        body = re.sub(r"\s+", " ", text).strip()
        index = body.lower().find(hit)
        start = max(0, index - excerpt_cap // 4) if index >= 0 else 0
        excerpt = body[start : start + excerpt_cap].strip()
        if not excerpt:
            continue
        label = str((source_files or {}).get(source_key) or source_key)
        entry = f"- {label}: \"{excerpt}\""
        if used + len(entry) > total_cap:
            break
        lines.append(entry)
        used += len(entry) + 1
    if not lines:
        return None
    where = f" for section '{section}'" if section else ""
    return (
        f"CACHED SOURCE DIGEST{where} (do not re-read these; quote from them):\n"
        + "\n".join(lines)
    )


@dataclass
class SectionProgressStall:
    """Steps taken with a pending section and no section answered.

    Sources are deliberately not part of this state.  A step that only adds a
    new web result, or re-reads a source already in the mission cache, is not
    progress: only an answered section resets the clock.  ``observe`` returns
    True exactly on the step that arms the stall (once per trigger); the
    ``armed`` flag stays up until a section is answered.

    ``required_first_fetch_cap`` exempts a bounded number of steps whose calls
    fetched a brief-named item for the first time.  Re-reads and open-ended
    searches pass ``required_first_fetch=False`` and still advance the clock.
    """

    threshold: int
    steps: int = 0
    answered_seen: int = 0
    armed: bool = False
    required_first_fetch_cap: int = 0
    required_first_fetch_steps: int = 0

    def observe(
        self,
        answered_total: int,
        *,
        pending: bool = True,
        required_first_fetch: bool = False,
    ) -> bool:
        """Record one step and return True when it trips the stall."""
        answered = max(0, int(answered_total or 0))
        if not pending:
            self.steps = 0
            self.answered_seen = answered
            self.armed = False
            return False
        if answered > self.answered_seen:
            # A section was answered: the next research run starts fresh.
            self.steps = 0
            self.answered_seen = answered
            self.armed = False
            return False
        self.answered_seen = answered
        if (
            required_first_fetch
            and self.required_first_fetch_steps < max(0, int(self.required_first_fetch_cap))
        ):
            # The brief named this evidence; fetching it first is progress,
            # within a cap so the model cannot research forever.
            self.required_first_fetch_steps += 1
            return False
        self.steps += 1
        if self.steps >= max(1, int(self.threshold)):
            crossed = not self.armed
            self.armed = True
            return crossed
        return False


def section_progress_stall_notice(
    path: str,
    pending: Iterable[str],
    num_predict: object = 3072,
    *,
    patch_anchor: str | None = None,
) -> str:
    """Steer to the named section once research has stopped producing answers.

    New evidence is explicitly not progress: the named section and its write
    budget are repeated until one section body is replaced.
    """
    section = _first_pending(pending)
    limit = section_write_max_chars(num_predict)
    return _append_patch_anchor(
        (
            f"SECTION-PROGRESS STALL: no section has been answered for several steps, "
            f"so more research is not progress. Write ONLY section '{section}' in "
            f"{path} now, as one WorkspaceFilePatchRequest call that replaces its "
            f"pending body (at most {limit} chars). Do not re-read sources and do not "
            f"start new research until that section is answered."
        ),
        patch_anchor,
    )


def oversized_write_notice(path: str, length: int, limit: int) -> str:
    return (
        f"DELIVERABLE WRITE TOO LARGE: your write to {path} was {length} characters "
        f"(limit {limit}). Write one section at a time: replace a single pending "
        f"section per WorkspaceFilePatchRequest instead of re-sending the whole report."
    )


def truncated_write_notice(path: str = "", *, next_step: str | None = None) -> str:
    tail = f" destined for {path}" if path else ""
    notice = (
        f"Your last write{tail} was cut off before it could be saved. "
        f"Write one section at a time: replace a single pending section per "
        f"WorkspaceFilePatchRequest instead of writing the whole report."
    )
    return f"{notice} {next_step}" if next_step else notice


# ---------------------------------------------------------------------------
# Write-mode after a cut-off reply (until a section is written)
# ---------------------------------------------------------------------------
#
# A reply cut off mid-write proves the model is still trying to write the whole
# deliverable at once. Until one section lands, reading a file it already read
# (or fetching new research) just burns the mission again, so those calls are
# refused with a note naming the section to write instead.

_WORKSPACE_READ_ACTIONS = frozenset({"workspacefilereadrequest"})
_EXTERNAL_RESEARCH_ACTIONS = frozenset(
    {"websearchrequest", "webreadrequest", "webscraperequest", "webscraperrequest"}
)


def _normalized_action(action_name: object) -> str:
    return re.sub(r"[\s_]+", "", str(action_name or "")).lower()


def _read_path(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("path", "file_path", "relative_path"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _read_window(payload: object) -> tuple[int, int | None]:
    """(first line, last line or None when unbounded) a read asks for."""
    start = 1
    limit: int | None = None
    if isinstance(payload, dict):
        try:
            offset = int(payload.get("offset_lines") or payload.get("offset") or 0)
        except (TypeError, ValueError):
            offset = 0
        start = max(1, offset)
        raw_limit = payload.get("limit_lines", payload.get("limit"))
        if raw_limit is not None:
            try:
                limit = int(raw_limit)
            except (TypeError, ValueError):
                limit = None
        if limit is not None and limit <= 0:
            limit = None
    return start, (start + limit - 1 if limit is not None else None)


def _ranges_cover(ranges: list[tuple[int, int | None]], first: int, last: int) -> bool:
    """True when the recorded read windows cover ``first..last`` with no gap."""
    covered_to = first - 1
    for start, end in sorted(ranges, key=lambda pair: pair[0]):
        if end is not None and end < covered_to + 1:
            continue
        if start > covered_to + 1:
            break
        covered_to = last if end is None else max(covered_to, end)
        if covered_to >= last:
            return True
    return covered_to >= last


def _window_already_read(entry: object, payload: object) -> bool:
    """True when a read asks for no lines beyond what the mission already saw."""
    if not isinstance(entry, dict):
        return False
    if entry.get("full"):
        return True
    start, end = _read_window(payload)
    if end is None:
        return False  # an unbounded re-read always asks for more
    ranges = [
        (int(pair[0]), None if pair[1] is None else int(pair[1]))
        for pair in entry.get("ranges") or ()
        if isinstance(pair, (list, tuple)) and len(pair) == 2
    ]
    return bool(ranges) and _ranges_cover(ranges, start, end)


def record_workspace_read(
    reads: dict[str, dict],
    action_name: object,
    payload: object,
    detail: object,
    step: int,
) -> None:
    """Record the line window a workspace read showed, for write-mode refusals."""
    if _normalized_action(action_name) not in _WORKSPACE_READ_ACTIONS:
        return
    path = _read_path(payload)
    if not path and isinstance(detail, dict):
        path = _read_path(detail)
    if not path:
        return
    key = _norm_path(path)
    entry = reads.get(key)
    if entry is None:
        entry = {"path": path, "step": max(0, int(step or 0)), "ranges": [], "full": False}
        reads[key] = entry
    else:
        entry["step"] = min(int(entry.get("step") or step), max(0, int(step or 0)))
    if not isinstance(detail, dict):
        return
    try:
        total = int(detail.get("total_lines") or 0)
    except (TypeError, ValueError):
        total = 0
    try:
        start = int(detail.get("start_line") or 0)
    except (TypeError, ValueError):
        start = 0
    if start <= 0:
        start = _read_window(payload)[0]
    content = detail.get("content")
    line_count = content.count("\n") + 1 if isinstance(content, str) and content else 0
    if line_count:
        entry["ranges"].append((start, start + line_count - 1))
    if total and _ranges_cover(entry["ranges"], 1, total):
        entry["full"] = True
    # A windowed read with no next page reached the end of the file.
    if total and start <= 1 and detail.get("next_offset") in (None, 0, ""):
        entry["full"] = True


def is_write_mode_deliverable_read(
    action_name: object, payload: object, deliverable_path: str
) -> bool:
    """True when a workspace read targets the deliverable currently being written."""
    if _normalized_action(action_name) not in _WORKSPACE_READ_ACTIONS:
        return False
    path = _read_path(payload)
    return bool(path and _norm_path(path) == _norm_path(deliverable_path))


def write_mode_refusal(
    action_name: object,
    payload: object,
    reads: dict[str, dict],
    *,
    deliverable_path: str,
    pending_sections: Iterable[str],
    num_predict: object = 3072,
    patch_anchor: str | None = None,
    previous_refusal: str | None = None,
    write_mode_reason: str | None = None,
) -> str | None:
    """Pause research and repeated source reads, but answer deliverable reads.

    Write-mode starts when a reply is cut off mid-write, when the
    section-progress stall arms, or at the write-now point, and ends as soon as
    one pending section is answered. Reading a file or range not read before
    stays allowed, since that is legitimate evidence gathering for the named
    section. ``write_mode_reason`` is echoed in the notice so the model knows
    which trigger is active.
    """
    section = _first_pending(pending_sections)
    if not deliverable_path or not section:
        return None
    normalized = _normalized_action(action_name)
    label = f"WRITE MODE ({write_mode_reason})" if write_mode_reason else "WRITE MODE"
    if (
        patch_anchor
        and is_write_mode_deliverable_read(normalized, payload, deliverable_path)
    ):
        return patch_anchor

    def anchored(message: str) -> str:
        candidate = _append_patch_anchor(message, patch_anchor)
        repeated = (
            f"{label}: this exact request was already refused; the anchor you "
            "need is below.\n\n"
        )
        if patch_anchor and previous_refusal in (candidate, repeated + candidate):
            return repeated + candidate
        return candidate

    limit = section_write_max_chars(num_predict)
    if normalized in _EXTERNAL_RESEARCH_ACTIONS:
        return anchored(
            f"{label}: new research is paused until a section is written. "
            f"Write ONLY section '{section}' in {deliverable_path} now, as one "
            f"WorkspaceFilePatchRequest call (at most {limit} chars)."
        )
    if normalized in _WORKSPACE_READ_ACTIONS:
        path = _read_path(payload)
        entry = reads.get(_norm_path(path)) if path else None
        if _window_already_read(entry, payload):
            return anchored(
                f"{label}: {path} was already read at step "
                f"{int(entry.get('step') or 0)}; write section '{section}' in "
                f"{deliverable_path} now, as one WorkspaceFilePatchRequest call "
                f"(at most {limit} chars) from what you already have."
            )
    return None


def write_mode_after_progress(
    write_mode: bool, prior_answered: int | None, answered: int
) -> bool:
    """Write-mode ends as soon as one section is answered."""
    if write_mode and prior_answered is not None and answered > prior_answered:
        return False
    return write_mode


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


def section_progress_stall_steps(max_iterations: object) -> int:
    """Steps with no answered section before the section escalation is armed.

    Derived from the step budget: 20% of it, never fewer than 8, so a short
    mission still gets a handful of evidence steps and a long one cannot spend
    most of its budget researching without writing.  Environment-overridable
    like ``DELIVERABLE_STALL_STEPS``.
    """
    raw = os.environ.get(SECTION_PROGRESS_STALL_STEPS_ENV, "")
    try:
        override = int(raw)
    except (TypeError, ValueError):
        override = 0
    if override > 0:
        return override
    try:
        total = int(max_iterations)
    except (TypeError, ValueError):
        total = 0
    return max(8, math.ceil(0.2 * max(0, total)))
