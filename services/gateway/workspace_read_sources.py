"""Record workspace and sandbox reads as citation sources.

A web fetch proves the whole fetched document. A file read proves only the
lines the mission actually saw, so this module stores each read window with
:data:`services.gateway.citations.UNREAD_LINE` placeholders for every line the
model did not see. The citation gate then refuses a citation of a placeholder
instead of treating the file name alone as evidence.

Parsing is deliberately conservative: a command that cannot be understood
records nothing, and an uncertain line number is never invented.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass

from services.gateway import citations

_TRUNCATION_MARKER = "...[TRUNCATED"
_NUMBERED_PREFIX_RE = re.compile(r"^\s*(\d+)\s*(?:\||\t)\s?(.*)$")
_GREP_HIT_RE = re.compile(r"^(?:(?P<path>.+?):)?(?P<line>\d+):")
_SED_RANGE_RE = re.compile(r"^(?P<start>\d+)(?:,(?P<end>\d+))?p$")


@dataclass(frozen=True)
class _ReadSpec:
    """One recognised file-reading command."""

    kind: str
    paths: tuple[str, ...]
    start: int | None = None
    end: int | None = None
    count: int | None = None
    numbered: bool = False


def _resolve_path(raw: str, cwd: str | None) -> str:
    """Make a command path comparable with a report's path suffix."""

    path = str(raw or "").strip().strip("`\"'").replace("\\", "/")
    if not path:
        return ""
    if path.startswith("/") or re.match(r"^[A-Za-z]:/", path):
        return posixpath.normpath(path)
    if cwd and str(cwd).strip():
        return posixpath.normpath(f"{str(cwd).strip().rstrip('/')}/{path}")
    return path


def _command_tokens(command: object) -> list[str]:
    """Tokenise a simple command, refusing pipelines and redirections."""

    try:
        tokens = shlex_split(str(command or ""))
    except ValueError:
        return []
    if not tokens:
        return []
    if any(token in {"|", "||", "&&", "&", ";"} for token in tokens):
        return []
    if any(token.startswith(">") or token.startswith("<") for token in tokens):
        return []
    return tokens


def shlex_split(text: str) -> list[str]:
    """Thin wrapper so a malformed quote is a parse failure, not an exception."""

    import shlex

    return shlex.split(text)


def _option_value(args: list[str], name: str) -> str | None:
    if name in args:
        index = args.index(name)
        if index + 1 < len(args):
            return args[index + 1]
    prefix = f"{name}="
    for arg in args:
        if arg.startswith(prefix):
            return arg[len(prefix):]
    return None


def _has_option(args: list[str], name: str) -> bool:
    return name in args or any(arg.startswith(f"{name}=") for arg in args)


def parse_read_command(command: object) -> list[_ReadSpec]:
    """Parse the file-reading commands the mission is allowed to use.

    Supported: ``sed -n 'A,Bp' FILE``, ``head -n N FILE``, ``tail -n N FILE``,
    ``cat [-n] FILE``, ``nl FILE``, and ``rg -n PATTERN FILE`` /
    ``grep -n PATTERN FILE``. Anything else yields no observations.
    """

    tokens = _command_tokens(command)
    if not tokens:
        return []
    binary = os.path.basename(tokens[0]).lower()
    args = tokens[1:]

    if binary == "sed":
        if not _has_option(args, "-n"):
            return []
        script = _option_value(args, "-n")
        if not script or any(part.startswith("-") for part in args if part not in (script, "-n")):
            return []
        match = _SED_RANGE_RE.match(script)
        if not match:
            return []
        path = args[-1] if not args[-1].startswith("-") and args[-1] != script else ""
        if args.count(script) + args.count("-n") + int(bool(path)) != len(args):
            return []
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        if end < start:
            return []
        return [_ReadSpec("sed", (path,), start=start, end=end)] if path else []

    if binary in ("head", "tail"):
        value = _option_value(args, "-n")
        if value is None or not value.isdigit():
            return []
        paths = [arg for arg in args if arg not in {value, "-n"} and not arg.startswith("-")]
        if len(paths) != 1:
            return []
        return [_ReadSpec(binary, (paths[0],), count=int(value))]

    if binary == "cat":
        numbered = "-n" in args
        paths = [arg for arg in args if not arg.startswith("-")]
        if len(paths) != 1 or any(arg not in {"-n"} and arg.startswith("-") for arg in args):
            return []
        return [_ReadSpec("cat", (paths[0],), numbered=numbered)]

    if binary == "nl":
        paths = [arg for arg in args if not arg.startswith("-")]
        if len(paths) != 1:
            return []
        return [_ReadSpec("nl", (paths[0],), numbered=True)]

    if binary in ("rg", "grep"):
        if not (_has_option(args, "-n") or "--line-number" in args):
            return []
        operands = [arg for arg in args if not arg.startswith("-")]
        if len(operands) < 2:
            return []
        return [_ReadSpec(binary, tuple(operands[1:]))]

    return []


def _split_truncated(output: str) -> tuple[str, str]:
    """Return the trustworthy head and the tail after a truncation marker."""

    index = output.find(_TRUNCATION_MARKER)
    if index < 0:
        return output, ""
    return output[:index], output[index:].split("\n", 1)[-1]


def _visible_lines(raw: str) -> list[str]:
    return [
        line for line in raw.splitlines()
        if line and _TRUNCATION_MARKER not in line
    ]


def _numbered(line: str) -> tuple[int, str] | None:
    match = _NUMBERED_PREFIX_RE.match(line)
    if not match:
        return None
    return int(match.group(1)), match.group(2)


def _observe_sequential(
    spec: _ReadSpec,
    output: str,
    total_lines: int | None,
) -> dict[int, str]:
    """Map an unnumbered listing to real line numbers."""

    head, tail = _split_truncated(output)
    head_lines = _visible_lines(head)
    tail_lines = _visible_lines(tail)
    observed: dict[int, str] = {}

    if spec.kind == "sed":
        base = spec.start or 1
        for offset, text in enumerate(head_lines):
            observed[base + offset] = text
        if tail_lines and spec.end is not None:
            tail_start = max(base, spec.end - len(tail_lines) + 1)
            for offset, text in enumerate(tail_lines):
                observed[tail_start + offset] = text
        return observed

    if spec.kind == "head":
        count = spec.count or 0
        for offset, text in enumerate(head_lines[:count]):
            observed[1 + offset] = text
        if tail_lines:
            tail_start = max(1, count - len(tail_lines) + 1)
            for offset, text in enumerate(tail_lines):
                observed[tail_start + offset] = text
        return observed

    if spec.kind == "tail":
        if tail_lines or total_lines is None:
            # Without the file length the tail's absolute line numbers cannot
            # be known; claiming them would be an invented citation.
            return observed
        count = spec.count or len(head_lines)
        first = max(1, total_lines - len(head_lines) + 1)
        if len(head_lines) < count and total_lines is not None:
            first = max(1, total_lines - count + 1)
        for offset, text in enumerate(head_lines):
            observed[first + offset] = text
        return observed

    # cat without -n: the first line is line 1; a truncated tail is only
    # usable when the file length is known.
    for offset, text in enumerate(head_lines):
        observed[1 + offset] = text
    if tail_lines and total_lines is not None:
        tail_start = max(1, total_lines - len(tail_lines) + 1)
        for offset, text in enumerate(tail_lines):
            observed[tail_start + offset] = text
    return observed


def _observe_numbered(output: str) -> dict[int, str]:
    observed: dict[int, str] = {}
    for line in output.splitlines():
        parsed = _numbered(line)
        if parsed is not None:
            observed[parsed[0]] = parsed[1]
    return observed


def _observe_grep(
    spec: _ReadSpec,
    output: str,
    cwd: str | None,
) -> dict[str, dict[int, str]]:
    observed: dict[str, dict[int, str]] = {}
    fallback = _resolve_path(spec.paths[0] if spec.paths else "", cwd)
    for line in output.splitlines():
        match = _GREP_HIT_RE.match(line)
        if not match:
            continue
        raw_path = match.group("path")
        path = _resolve_path(raw_path, cwd) if raw_path else fallback
        if not path:
            continue
        observed.setdefault(path, {})[int(match.group("line"))] = line[match.end():]
    return observed


def _observed_by_path(
    spec: _ReadSpec,
    output: str,
    cwd: str | None,
    total_lines: int | None,
) -> dict[str, dict[int, str]]:
    if spec.kind in ("rg", "grep"):
        return _observe_grep(spec, output, cwd)
    path = _resolve_path(spec.paths[0] if spec.paths else "", cwd)
    if not path:
        return {}
    if spec.kind in ("nl", "cat") and spec.numbered:
        return {path: _observe_numbered(output)}
    return {path: _observe_sequential(spec, output, total_lines)}


def _record_lines(
    sources: dict[str, str],
    path: str,
    observed: dict[int, str],
    persisted: list[dict] | None,
) -> str | None:
    """Merge one read window into the source index for ``path``."""

    if not observed:
        return None
    key = citations.normalize_url(path)
    if not key:
        return None
    existing = sources.get(key)
    if existing is not None and not citations.is_dead_source(existing) and not citations.is_workspace_read_source(existing):
        # A complete web fetch already proves every line; do not replace it.
        return None
    seen: dict[int, str] = {}
    if citations.is_workspace_read_source(existing):
        for number, text in enumerate(existing.splitlines()[:-1], 1):
            if text != citations.UNREAD_LINE:
                seen[number] = text
    seen.update({number: text for number, text in observed.items() if number > 0 and text})
    if not seen:
        return None
    last = max(seen)
    payload = "\n".join(
        [seen.get(number, citations.UNREAD_LINE) for number in range(1, last + 1)]
        + [citations.WORKSPACE_READ_TAIL]
    )
    # record_source never overwrites an existing fetch; a later read window must
    # be merged into the text already recorded, so replace the old entry first.
    previous = sources.pop(key, None)
    stored = citations.record_source(sources, key, payload + "\n")
    if stored is None and previous is not None:
        sources[key] = previous
    if stored is not None and persisted is not None:
        persisted.append({
            "source": key,
            "text": stored,
            "resolved_url": key,
            "aliases": [],
            # Only some lines were seen; say so in the persisted index too.
            "complete": False,
            "full_chars": None,
        })
    return stored


def record_workspace_file_read(
    sources: dict[str, str],
    payload: object,
    detail: object,
    persisted: list[dict] | None = None,
) -> str | None:
    """Record a ``WorkspaceFileReadRequest`` result's visible numbered lines."""

    if not isinstance(payload, Mapping) or not isinstance(detail, Mapping):
        return None
    content = detail.get("content")
    if not isinstance(content, str) or not content:
        return None
    raw_path = (
        payload.get("path") or payload.get("file_path")
        or detail.get("path") or detail.get("file_path")
    )
    path = _resolve_path(str(raw_path or ""), None)
    if not path:
        return None
    try:
        start = int(detail.get("start_line") or 0)
    except (TypeError, ValueError):
        start = 0
    observed: dict[int, str] = {}
    for index, line in enumerate(content.splitlines()):
        if _TRUNCATION_MARKER in line:
            continue
        parsed = _numbered(line)
        if parsed is not None:
            number, text = parsed
        elif start > 0:
            number, text = start + index, line
        else:
            continue
        observed[number] = text
    return _record_lines(sources, path, observed, persisted)


def record_workspace_shell_read(
    sources: dict[str, str],
    payload: object,
    detail: object,
    persisted: list[dict] | None = None,
) -> list[str]:
    """Record file lines displayed by a read-only shell command."""

    if not isinstance(payload, Mapping) or not isinstance(detail, Mapping):
        return []
    specs = parse_read_command(payload.get("command"))
    if not specs:
        return []
    output = detail.get("stdout")
    if not isinstance(output, str) or not output:
        output = detail.get("full_output")
    if not isinstance(output, str) or not output:
        return []
    cwd = detail.get("cwd") or payload.get("cwd")
    try:
        total_lines = int(detail["total_lines"])
    except (KeyError, TypeError, ValueError):
        total_lines = None
    keys: list[str] = []
    for spec in specs:
        for path, observed in _observed_by_path(spec, output, cwd, total_lines).items():
            if _record_lines(sources, path, observed, persisted) is not None:
                keys.append(citations.normalize_url(path))
    return keys
