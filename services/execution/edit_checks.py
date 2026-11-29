"""Safe-edit helpers for Raven: fast per-file syntax checks and match diagnostics.

Raven used to lint only at mission completion, so a broken edit was built on for
many turns. Two cheap checks run on every edit instead: the changed file is
syntax-checked before it is kept, and an exact-text patch that matches zero or
several places is refused with the closest lines instead of a guess (SWE-agent's
windowed edit linting, Aider's auto-lint, Claude Code's post-edit diagnostics).

Everything here is pure and synchronous except :func:`syntax_commands`, which
only names the commands the caller runs inside the workspace sandbox.
"""
from __future__ import annotations

import difflib
import hashlib
import os
import re
from dataclasses import dataclass

#: Total time one syntax-check pass may take. A full type-check is never worth
#: stalling an edit; on timeout the check is skipped (never a false failure).
EDIT_CHECK_TIMEOUT = 5.0
#: Lines of context shown around an edit, per the tool result contract.
CONTEXT_LINES = 5
#: Cap on how much of the edited region one result carries.
MAX_REGION_LINES = 80

#: Ruff codes that mean the file cannot be parsed/compiled, not style noise.
FATAL_RUFF_PREFIXES = ("E9", "F63", "F7", "F82")

PY_EXTS = {".py", ".pyi"}
JS_EXTS = {".js", ".jsx", ".mjs", ".cjs"}
TS_EXTS = {".ts", ".tsx"}
JSON_EXTS = {".json"}
YAML_EXTS = {".yaml", ".yml"}
SH_EXTS = {".sh", ".bash"}
#: Extensions worth checking at all; anything else is skipped, as specified.
CHECKED_EXTS = PY_EXTS | JS_EXTS | TS_EXTS | JSON_EXTS | YAML_EXTS | SH_EXTS


@dataclass(frozen=True)
class SyntaxIssue:
    """One fatal parse/compile problem in a file."""

    line: int | None
    column: int | None
    code: str
    message: str

    def to_dict(self) -> dict:
        return {
            "line": self.line,
            "column": self.column,
            "code": self.code,
            "message": self.message,
        }

    def signature(self) -> str:
        """Identity used to tell a new error from one the file already had.

        Line and column are deliberately excluded: an edit that shifts an
        existing broken line down must not look like a newly introduced error.
        """
        return f"{self.code}:{_normalize_message(self.message)}"


def _normalize_message(message: str) -> str:
    text = " ".join(str(message or "").split())
    text = re.sub(r"(?i)\bline \d+(?:, column \d+)?", "line ?", text)
    return text


def language_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in PY_EXTS:
        return "python"
    if ext in JS_EXTS:
        return "javascript"
    if ext in TS_EXTS:
        return "typescript"
    if ext in JSON_EXTS:
        return "json"
    if ext in YAML_EXTS:
        return "yaml"
    if ext in SH_EXTS:
        return "shell"
    return ""


def syntax_commands(path: str) -> list[tuple[str, list[str]]]:
    """``(label, argv_without_path)`` checks to run for this extension.

    The caller appends the temporary file path. JSON is parsed in-process and
    has no entry here.
    """
    lang = language_of(path)
    if lang == "python":
        return [
            ("py_compile", ["python3", "-m", "py_compile"]),
            ("ruff", ["ruff", "check", "--output-format=concise", "--no-cache"]),
        ]
    if lang == "javascript":
        return [("node", ["node", "--check"])]
    if lang == "typescript":
        return [("tsc", ["tsc", "--noEmit", "--skipLibCheck"])]
    if lang == "shell":
        return [("bash", ["bash", "-n"])]
    if lang == "yaml":
        return [(
            "yaml",
            ["python3", "-c", "import sys, yaml; yaml.safe_load(open(sys.argv[1], encoding='utf-8').read())"],
        )]
    return []


def parse_syntax_output(label: str, output: str) -> list[SyntaxIssue]:
    """Parse one checker's combined output. Unknown text yields no issues."""
    if not output:
        return []
    if label == "py_compile":
        return _parse_py_compile(output)
    if label == "ruff":
        return _parse_ruff(output)
    if label == "node":
        return _parse_node(output)
    if label == "tsc":
        return _parse_tsc(output)
    if label == "bash":
        return _parse_bash(output)
    if label == "yaml":
        return _parse_yaml(output)
    return []


def _parse_py_compile(output: str) -> list[SyntaxIssue]:
    line = None
    for match in re.finditer(r'File "[^"]*", line (\d+)', output):
        line = int(match.group(1))
    error = re.search(
        r"(?m)^(SyntaxError|IndentationError|TabError|ValueError|TypeError):\s*(.*)$",
        output,
    )
    if not error:
        return []
    # py_compile repeats "SyntaxError: ..." as the final line; the last match is
    # the message, the earlier text is the offending source line.
    matches = list(re.finditer(
        r"(?m)^(SyntaxError|IndentationError|TabError|ValueError|TypeError):\s*(.*)$",
        output,
    ))
    last = matches[-1]
    return [SyntaxIssue(line, None, last.group(1), last.group(2).strip())]


def _parse_ruff(output: str) -> list[SyntaxIssue]:
    issues: list[SyntaxIssue] = []
    # Concise format: path:line:col: CODE message
    for match in re.finditer(r"(?m)^(.+?):(\d+):(\d+): ([A-Z]+\d+) (.*)$", output):
        issues.append(SyntaxIssue(
            int(match.group(2)), int(match.group(3)), match.group(4), match.group(5).strip(),
        ))
    # A parse failure sometimes prints only "path:line:col: SyntaxError: ...".
    for match in re.finditer(r"(?m)^(.+?):(\d+):(\d+): (SyntaxError|IndentationError): (.*)$", output):
        issues.append(SyntaxIssue(
            int(match.group(2)), int(match.group(3)), match.group(4), match.group(5).strip(),
        ))
    return _dedupe(issues)


def _parse_node(output: str) -> list[SyntaxIssue]:
    line = None
    head = re.search(r"(?m)^(?:.*?):(\d+)\s*$", output)
    if head:
        line = int(head.group(1))
    error = re.search(r"(?m)^(SyntaxError|ReferenceError|TypeError):\s*(.*)$", output)
    if not error:
        return []
    return [SyntaxIssue(line, None, error.group(1), error.group(2).strip())]


def _parse_tsc(output: str) -> list[SyntaxIssue]:
    issues = []
    for match in re.finditer(r"(?m)^(.+?)\((\d+),(\d+)\):\s+error\s+(TS\d+):\s*(.*)$", output):
        issues.append(SyntaxIssue(
            int(match.group(2)), int(match.group(3)), match.group(4), match.group(5).strip(),
        ))
    return issues


def _parse_bash(output: str) -> list[SyntaxIssue]:
    match = re.search(r"(?m)^(.+?):\s*line\s+(\d+):\s*(.*)$", output)
    if not match:
        return []
    return [SyntaxIssue(int(match.group(2)), None, "bash-syntax", match.group(3).strip())]


def _parse_yaml(output: str) -> list[SyntaxIssue]:
    match = re.search(r"(?m)^(?:.*?):\s*line (\d+), column (\d+)", output)
    error = re.search(r"(?m)^(?:yaml\.[\w.]+\.)?([A-Za-z]+Error):\s*(.*)$", output)
    if not error:
        return []
    return [SyntaxIssue(
        int(match.group(1)) if match else None,
        int(match.group(2)) if match else None,
        error.group(1),
        error.group(2).strip(),
    )]


def _dedupe(issues: list[SyntaxIssue]) -> list[SyntaxIssue]:
    seen: set[str] = set()
    out = []
    for issue in issues:
        key = issue.signature()
        if key in seen:
            continue
        seen.add(key)
        out.append(issue)
    return out


def split_ruff_issues(issues: list[SyntaxIssue]) -> tuple[list[SyntaxIssue], list[SyntaxIssue]]:
    """``(fatal, warnings)``: only E9/F63/F7/F82 block an edit.

    E902 (a file ruff could not read) is an environment problem, never a syntax
    error in what the model wrote, so it never blocks.
    """
    fatal, warnings = [], []
    for issue in issues:
        if issue.code == "E902":
            warnings.append(issue)
        elif issue.code.startswith(FATAL_RUFF_PREFIXES):
            fatal.append(issue)
        else:
            warnings.append(issue)
    return fatal, warnings


def new_issues_only(
    new_issues: list[SyntaxIssue], old_issues: list[SyntaxIssue] | None,
) -> list[SyntaxIssue]:
    """Issues not explained by the pre-edit state of the file."""
    old_signatures = {issue.signature() for issue in (old_issues or [])}
    return [issue for issue in new_issues if issue.signature() not in old_signatures]


# ---------------------------------------------------------------------------
# Edited region + closest-match diagnostics
# ---------------------------------------------------------------------------

def changed_regions(
    before: str | None, after: str, *, context: int = CONTEXT_LINES, max_regions: int = 3,
) -> list[tuple[int, int]]:
    """1-based inclusive line ranges in ``after`` that differ from ``before``."""
    after_lines = after.splitlines()
    if before is None:
        return [(1, len(after_lines))] if after_lines else []
    before_lines = before.splitlines()
    opcodes = difflib.SequenceMatcher(None, before_lines, after_lines, autojunk=False).get_opcodes()
    regions: list[tuple[int, int]] = []
    for tag, _i1, _i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        start = max(1, j1 + 1 - context)
        end = min(len(after_lines), max(j2, j1 + 1) + context)
        if end < start:
            continue
        if regions and start <= regions[-1][1] + 1:
            regions[-1] = (regions[-1][0], max(regions[-1][1], end))
        else:
            regions.append((start, end))
    return regions[:max_regions]


def format_region(content: str, regions: list[tuple[int, int]], *, max_lines: int = MAX_REGION_LINES) -> str:
    """Numbered ``NNNNN| text`` lines for the given 1-based ranges."""
    lines = content.splitlines()
    out: list[str] = []
    emitted = 0
    for start, end in regions:
        if emitted >= max_lines:
            out.append(f"... (region truncated; showing {max_lines} lines)")
            break
        start = max(1, start)
        end = min(len(lines), end)
        for number in range(start, end + 1):
            if emitted >= max_lines:
                out.append(f"... (region truncated; showing {max_lines} lines)")
                return "\n".join(out)
            out.append(f"{number:>6}| {lines[number - 1]}")
            emitted += 1
    return "\n".join(out)


def format_edited_region(before: str | None, after: str) -> str:
    return format_region(after, changed_regions(before, after))


def _numbered_snippet(lines: list[str], start: int, end: int) -> str:
    start = max(1, start)
    end = min(len(lines), end)
    return "\n".join(f"{n:>6}| {lines[n - 1]}" for n in range(start, end + 1))


def _first_character_difference(expected: str, found: str) -> int | None:
    for index, (a, b) in enumerate(zip(expected, found, strict=False)):
        if a != b:
            return index
    if len(expected) != len(found):
        return min(len(expected), len(found))
    return None


def closest_match_report(content: str, old_text: str, positions: list[int] | None = None) -> dict:
    """A short, concrete report of where ``old_text`` almost matches.

    Used instead of guessing when a chunk matches zero or several times: the
    model gets line numbers plus a repr diff so whitespace differences are
    visible (the usual reason an "exact" match fails).
    """
    lines = content.splitlines()
    old_lines = old_text.splitlines()
    window = max(1, len(old_lines))
    report: dict = {"old_text": old_text, "occurrences": []}

    for pos in (positions or []):
        line_no = content.count("\n", 0, pos) + 1
        end = min(len(lines), line_no + window - 1 + 2)
        report["occurrences"].append({
            "line": line_no,
            "lines": _numbered_snippet(lines, line_no - 2, end),
        })

    if not lines or not old_text:
        return report

    best_ratio = -1.0
    best_start = 0
    last_start = max(0, len(lines) - window)
    for start in range(last_start + 1):
        candidate = [line.strip() for line in lines[start:start + window]]
        if len(candidate) < window:
            candidate += [""] * (window - len(candidate))
        ratio = difflib.SequenceMatcher(
            None, [line.strip() for line in old_lines], candidate, autojunk=False,
        ).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_start = start
    candidate_lines = lines[best_start:best_start + window]

    expected_line, found_line, char_at = "", "", None
    for expected, found in zip(old_lines, candidate_lines, strict=False):
        if expected != found:
            expected_line, found_line = expected, found
            char_at = _first_character_difference(expected, found)
            break

    report.update({
        "line": best_start + 1,
        "ratio": round(best_ratio, 2) if best_ratio >= 0 else 0.0,
        "lines": _numbered_snippet(lines, best_start + 1 - 2, best_start + window + 2),
        "expected": repr(expected_line),
        "found": repr(found_line),
    })
    if char_at is not None:
        report["first_difference_at_char"] = char_at
    return report


# ---------------------------------------------------------------------------
# Stale-file guard: what the model last saw of a file
# ---------------------------------------------------------------------------

#: abs path -> {"hash": str, "start_line": int, "end_line": int, "total_lines": int}
_FILE_VIEWS: dict[str, dict] = {}


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()


def total_lines(content: str) -> int:
    return content.count("\n") + (0 if content.endswith("\n") or not content else 1)


def remember_view(abs_path: str, content: str, start_line: int = 1, end_line: int | None = None) -> None:
    """Record that the model has seen this exact version of the file."""
    _FILE_VIEWS[abs_path] = {
        "hash": content_hash(content),
        "start_line": max(1, int(start_line or 1)),
        "end_line": int(end_line or total_lines(content)),
        "total_lines": total_lines(content),
    }


def changed_since_view(abs_path: str, content: str) -> dict | None:
    """The recorded view when the on-disk content no longer matches it, else None.

    A file the model never read or wrote has no view and is never blocked; the
    guard exists to catch a patch built from an old read after a shell command
    (or another writer) changed the file.
    """
    view = _FILE_VIEWS.get(abs_path)
    if view is None:
        return None
    if view["hash"] == content_hash(content):
        return None
    return dict(view)


def forget_views() -> None:
    """Clear the guard (tests, and a fresh process has nothing to remember)."""
    _FILE_VIEWS.clear()
