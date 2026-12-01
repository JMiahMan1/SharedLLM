"""Record workspace and sandbox reads as citation sources.

A web fetch proves the whole fetched document. A file read proves only the
lines the mission actually saw, so this module stores each read window with
:data:`services.gateway.citations.UNREAD_LINE` placeholders for every line the
model did not see. The citation gate then refuses a citation of a placeholder
instead of treating the file name alone as evidence.

Compound shell commands are parsed too: segments separated by ``&&``, ``||``,
``;`` or newlines, with ``cd`` chains in front and ``echo``/``printf`` marker
segments between reads. Each read segment is credited with the lines its own
output shows, splitting the shared stdout at the marker lines. A command that
cannot be understood, or a segment whose output cannot be isolated with
certainty, records nothing; an uncertain line number is never invented.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from services.gateway import citations

_TRUNCATION_MARKER = "...[TRUNCATED"
_NUMBERED_PREFIX_RE = re.compile(r"^\s*(\d+)\s*(?:\||\t)\s?(.*)$")
_GREP_HIT_RE = re.compile(r"^(?:(?P<path>.+?):)?(?P<line>\d+):")
# ``grep -n`` on the single file a sed/head read produced prints only
# ``LINE:content``; the content may itself start with digits and a colon, so
# the path-prefixed pattern above must not be used there.
_NUMBERED_HIT_RE = re.compile(r"^(?P<line>\d+):(?P<text>.*)$")
_SED_RANGE_RE = re.compile(r"^(?P<start>\d+)(?:,(?P<end>\d+))?p$")

# Operators a compound command is split on. Two-character operators are always
# consumed as a unit so ``||`` never splits as ``|`` twice.
_COMPOUND_OPS = ("&&", "||", ";", "\n")
_PIPE_OPS = ("|",)
_QUOTE_CHARS = ("'", '"', "`")
_SUBSTITUTION_OPS = ("$(", "${")
_CLOSERS = {"'": "'", '"': '"', "`": "`", "$(": ")", "${": "}"}

# Commands that never show mission source lines. A compound command routinely
# runs one of these next to the reads the mission meant, so the segment is
# ignored instead of failing the whole command. Their output is still opaque:
# it makes the surrounding stream unsynchronised until the next echo marker.
_NON_READ_SEGMENTS = frozenset({"git", "ls", "wc", "sort"})

# cwd chain states for a read segment. A ``str`` is the resolvable directory
# chain so far (absolute, or a relative tail when no base cwd is known).
# ``_RAW_CHAIN`` means no base cwd is known and no ``cd`` ran, so relative
# paths are recorded verbatim; ``_BROKEN_CHAIN`` means ``cd`` lost the thread
# (``cd -`` or ``cd`` with no argument) and relative paths can no longer be
# attributed.
_RAW_CHAIN = object()
_BROKEN_CHAIN = object()
# A read segment whose output slice has not been isolated yet; ``None`` is
# reserved for reads that share a stream and cannot be attributed at all.
_PENDING = object()


@dataclass(frozen=True)
class _ReadSpec:
    """One recognised file-reading command."""

    kind: str
    paths: tuple[str, ...]
    start: int | None = None
    end: int | None = None
    count: int | None = None
    numbered: bool = False


@dataclass(frozen=True)
class _Limiter:
    """One trailing pipe stage that only limits or reshapes the shown output."""

    kind: str  # head | tail | cut | grep | rg
    count: int | None = None  # lines shown by head/tail; irrelevant for the rest


@dataclass(frozen=True)
class _Segment:
    """One ordered command segment: a read, an echo/printf marker, cd or other."""

    kind: str  # "read" | "echo" | "cd" | "other"
    spec: _ReadSpec | None = None
    marker: str | None = None
    limiters: tuple[_Limiter, ...] = ()
    chain: object = _RAW_CHAIN  # cwd chain state after this segment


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


def _is_absolute(path: str) -> bool:
    return path.startswith("/") or bool(re.match(r"^[A-Za-z]:/", path))


def _resolve_read_path(raw: str, chain: object) -> str | None:
    """Resolve one read path against the cwd chain (None when unattributable)."""

    path = str(raw or "").strip()
    if not path:
        return None
    if _is_absolute(path):
        return _resolve_path(path, None)
    if chain is _BROKEN_CHAIN:
        return None
    return _resolve_path(path, None if chain is _RAW_CHAIN else str(chain))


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


def _split_operators(
    text: str, ops: tuple[str, ...]
) -> list[tuple[str, str]] | None:
    """Split on operator positions outside quotes/substitutions.

    Returns ``(operator, part_text)`` pairs in order (first operator empty).
    Returns ``None`` when quotes or quotes nesting cannot be balanced.
    """

    parts: list[tuple[str, str]] = []
    part: list[str] = []
    stack: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        closer = _CLOSERS.get(stack[-1]) if stack else None
        if closer is not None and char == closer:
            stack.pop()
            part.append(char)
            index += 1
            continue
        if stack and stack[-1] == "'":
            part.append(char)
            index += 1
            continue
        if char == "\\" and (not stack or stack[-1] in ('"', "`", "$(", "${")):
            part.append(text[index:index + 2])
            index += 2
            continue
        if (not stack or stack[-1] in ("$(", "${")) and (
            char in _QUOTE_CHARS or (char == "$" and text[index:index + 2] in _SUBSTITUTION_OPS)
        ):
            opener = char if char in _QUOTE_CHARS else text[index:index + 2]
            stack.append(opener)
            part.append(opener)
            index += len(opener)
            continue
        pair = text[index:index + 2]
        if pair in ("&&", "||"):
            if pair in ops:
                parts.append((pair, "".join(part)))
                part = []
                index += 2
                continue
            part.append(pair)
            index += 2
            continue
        if char in ops:
            parts.append((char, "".join(part)))
            part = []
            index += 1
            continue
        part.append(char)
        index += 1
    if stack:
        return None
    parts.append(("", "".join(part)))
    return parts


def _split_shell_segments(text: str) -> list[str] | None:
    """The command's compound pieces, split at top-level operators."""

    parts = _split_operators(text, _COMPOUND_OPS)
    if parts is None:
        return None
    return [part for _op, part in parts]


def _split_pipeline_stages(piece: str) -> list[str] | None:
    """A piece's pipe stages, split at top-level ``|`` only."""

    parts = _split_operators(piece, _PIPE_OPS)
    if parts is None:
        return None
    return [part for _op, part in parts]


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
    if name in args or any(arg.startswith(f"{name}=") for arg in args):
        return True
    # Combined short flags carry the letter too: ``grep -rn PATTERN DIR`` has
    # the ``-n`` that makes every hit line carry its number.
    if len(name) == 2 and name[0] == "-" and name[1].isalpha():
        return any(
            arg.startswith("-")
            and not arg.startswith("--")
            and name[1] in arg[1:]
            for arg in args
        )
    return False


def _head_tail(args: list[str]) -> tuple[int, str] | None:
    """The ``(count, path)`` a head/tail read showed, or None when unusable."""

    count: int | None = None
    path: str | None = None
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "-n":
            if index + 1 >= len(args) or not args[index + 1].isdigit():
                return None
            count = int(args[index + 1])
            index += 2
            continue
        if re.fullmatch(r"-n\d+", arg):
            count = int(arg[2:])
            index += 1
            continue
        if re.fullmatch(r"-\d+", arg):
            count = int(arg[1:])
            index += 1
            continue
        if not arg.startswith("-") and path is None:
            path = arg
        index += 1
    if not path:
        return None
    return (count if count is not None else 10, path)


def _is_regex_range(script: str) -> bool:
    """``/start/,/end/p`` sed ranges match lines by pattern instead of number."""

    if not script.startswith("/") or not script.endswith("p") or "," not in script:
        return False
    first, second = script.split(",", 1)
    return first.startswith("/") and second.startswith("/")


def _parse_read_tokens(tokens: list[str]) -> _ReadSpec | None:
    """Parse one simple file-reading command the mission is allowed to use."""

    binary = os.path.basename(tokens[0]).lower()
    # Redirections such as ``2>/dev/null`` survive shlex as one token; they do
    # not name a file, so they are not operands.
    args = [arg for arg in tokens[1:] if not any(char in arg for char in "><")]

    if binary == "sed":
        if not _has_option(args, "-n"):
            return None
        script = _option_value(args, "-n")
        if not script or any(part.startswith("-") for part in args if part not in (script, "-n")):
            return None
        path = args[-1] if not args[-1].startswith("-") and args[-1] != script else ""
        if args.count(script) + args.count("-n") + int(bool(path)) != len(args):
            return None
        if path and _is_regex_range(script):
            # ``sed -n '/start/,/end/p`` matches lines by pattern, so the window
            # it shows cannot be attributed to real line numbers without the file.
            # Yield the read but record nothing rather than invent a window.
            return _ReadSpec("sed", (path,), start=None, end=None)
        match = _SED_RANGE_RE.match(script)
        if not match:
            return None
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        if end < start:
            return None
        return _ReadSpec("sed", (path,), start=start, end=end) if path else None

    if binary in ("head", "tail"):
        parsed = _head_tail(args)
        if parsed is None:
            return None
        count, path = parsed
        return _ReadSpec(binary, (path,), count=count)

    if binary == "cat":
        numbered = "-n" in args
        paths = [arg for arg in args if not arg.startswith("-")]
        if len(paths) != 1 or any(arg not in {"-n"} and arg.startswith("-") for arg in args):
            return None
        return _ReadSpec("cat", (paths[0],), numbered=numbered)

    if binary == "nl":
        paths = [arg for arg in args if not arg.startswith("-")]
        if len(paths) != 1:
            return None
        return _ReadSpec("nl", (paths[0],), numbered=True)

    if binary in ("rg", "grep"):
        if not (_has_option(args, "-n") or "--line-number" in args):
            return None
        operands = [arg for arg in args if not arg.startswith("-")]
        if len(operands) < 2:
            return None
        return _ReadSpec(binary, tuple(operands[1:]))

    return None


def parse_read_command(command: object) -> list[_ReadSpec]:
    """Parse the file-reading commands the mission is allowed to use.

    One spec per read segment, in command order. Supported: ``sed -n 'A,Bp'
    FILE``, ``head -n N FILE``, ``tail -n N FILE``, ``cat [-n] FILE``,
    ``nl FILE``, and ``rg -n PATTERN FILE`` / ``grep -n PATTERN FILE``.
    Compound commands (segments joined by ``&&``, ``||``, ``;`` or newlines,
    with ``cd`` in front and ``echo``/``printf`` marker segments between the
    reads, and trailing ``head``/``tail``/``cut``/``grep`` limit pipes) yield
    every read segment they contain. Anything else yields no observations.
    """

    segments = _parse_chain(command, _RAW_CHAIN)
    if segments is None:
        return []
    return [segment.spec for segment in segments if segment.kind == "read"]


def _cd_chain(chain: object, tokens: list[str]) -> object | None:
    """The cwd chain after ``cd``; None when the cd itself is unusable."""

    if len(tokens) > 2 or (len(tokens) == 2 and not tokens[1].strip()):
        return None
    target = tokens[1] if len(tokens) == 2 else None
    # ``cd`` with no argument and ``cd -`` both land in an unknown directory.
    if target in (None, "-"):
        return _BROKEN_CHAIN
    if target.startswith("-"):
        return None
    if _is_absolute(target):
        return posixpath.normpath(target)
    if chain is _BROKEN_CHAIN:
        return _BROKEN_CHAIN
    if chain is _RAW_CHAIN:
        return posixpath.normpath(target)
    return posixpath.normpath(f"{str(chain).rstrip('/')}/{target}")


def _echo_marker(tokens: list[str]) -> str | None:
    """The exact line an echo/printf segment prints, None when unusable."""

    args = tokens[1:]
    if any(token.startswith("-") for token in args):
        return None
    if any("$(" in token or "${" in token or "`" in token for token in args):
        return None
    if tokens[0].lower() == "echo":
        text = " ".join(args)
        return text or None
    if len(args) != 1:
        return None
    # printf: only a plain literal format with one trailing ``\n`` is a
    # dependable single-line marker.
    fmt = args[0]
    if "%" in fmt or not fmt.endswith("\\n"):
        return None
    text = fmt[:-2]
    if "\\" in text:
        return None
    return text or None


def _line_count_option(args: list[str]) -> int | None:
    """The ``-n N``/``-nN``/``-N`` line count of a head/tail stage."""

    count: int | None = None
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "-n" and index + 1 < len(args) and args[index + 1].isdigit():
            count = int(args[index + 1])
            index += 2
            continue
        if re.fullmatch(r"-n\d+", arg):
            count = int(arg[2:])
            index += 1
            continue
        if re.fullmatch(r"-\d+", arg):
            count = int(arg[1:])
            index += 1
            continue
        return None
    return count


def _parse_limiter(tokens: list[str]) -> _Limiter | None:
    """Parse one trailing pipe stage that only limits the shown output."""

    binary = os.path.basename(tokens[0]).lower()
    args = tokens[1:]
    if binary in ("head", "tail"):
        count = _line_count_option(args)
        # head/tail show ten lines by default; the shell default still limits.
        return _Limiter(binary, count if count is not None else 10)
    if binary == "cut":
        return _Limiter("cut", None)
    if binary in ("grep", "rg"):
        return _Limiter(binary, None)
    return None


def _parse_chain(command: object, base: object) -> list[_Segment] | None:
    """Split a shell command into cd/echo/read segments; None when unusable."""

    text = str(command or "").strip()
    if not text:
        return []
    pieces = _split_shell_segments(text)
    if pieces is None:
        return None
    chain = base
    segments: list[_Segment] = []
    for piece in pieces:
        if not piece.strip():
            continue
        stages = _split_pipeline_stages(piece)
        if stages is None:
            return None
        tokens = _command_tokens(stages[0])
        if tokens is None or not tokens:
            return None
        binary = os.path.basename(tokens[0]).lower()
        if binary == "cd":
            if len(stages) != 1:
                return None
            new_chain = _cd_chain(chain, tokens)
            if new_chain is None:
                return None
            chain = new_chain
            segments.append(_Segment("cd", chain=chain))
            continue
        if binary in ("echo", "printf"):
            if len(stages) != 1:
                return None
            marker = _echo_marker(tokens)
            if marker is None:
                return None
            segments.append(_Segment("echo", marker=marker))
            continue
        if binary in _NON_READ_SEGMENTS:
            # git/ls/wc/sort segments never show mission source lines, but their
            # output still sits in the shared stream, so keep a placeholder that
            # stops the neighbouring reads from being attributed by position.
            segments.append(_Segment("other"))
            continue
        spec = _parse_read_tokens(tokens)
        if spec is None:
            return None
        limiters: list[_Limiter] = []
        for stage in stages[1:]:
            stage_tokens = _command_tokens(stage)
            if stage_tokens is None or not stage_tokens:
                return None
            limiter = _parse_limiter(stage_tokens)
            if limiter is None:
                return None
            limiters.append(limiter)
        segments.append(_Segment("read", spec=spec, limiters=tuple(limiters), chain=chain))
    return segments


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
        if spec.start is None:
            # A pattern range's first line number is unknown without the file,
            # so nothing in its output can be mapped back to a real line.
            return observed
        base = spec.start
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


def _attributable_path(raw_path: str, cwd: str | None, relative_ok: bool) -> str:
    """A hit path resolved when the cwd chain lets it be attributed."""

    path = _resolve_path(raw_path, cwd)
    if not path:
        return ""
    if relative_ok or _is_absolute(path):
        return path
    return ""


def _limit_hits(
    hits: list[tuple[str, int, str]], limiters: tuple[_Limiter, ...]
) -> list[tuple[str, int, str]]:
    """Keep only the hits the command's trailing limit pipes let the mission see."""

    kept = list(hits)
    for limiter in limiters:
        if limiter.kind in ("head", "tail"):
            count = limiter.count or 0
            if count <= 0:
                return []
            kept = kept[:count] if limiter.kind == "head" else kept[-count:]
        # A cut reshapes characters rather than dropping lines, so it never
        # removes a hit the mission was shown.
    return kept


def _observe_grep(
    spec: _ReadSpec,
    output: str,
    cwd: str | None,
    relative_ok: bool = True,
    limiters: tuple[_Limiter, ...] = (),
) -> dict[str, dict[int, str]]:
    observed: dict[str, dict[int, str]] = {}
    single = len(spec.paths) == 1
    # A hit line without a path prefix can only be attributed to one named
    # file; with several operands it would be a guess.
    fallback = (
        _attributable_path(spec.paths[0], cwd, relative_ok) if single else ""
    )
    hits: list[tuple[str, int, str]] = []
    for line in output.splitlines():
        match = _GREP_HIT_RE.match(line)
        if not match:
            continue
        raw_path = match.group("path")
        path = _attributable_path(raw_path, cwd, relative_ok) if raw_path else fallback
        if not path:
            continue
        hits.append((path, int(match.group("line")), line[match.end():]))
    for path, number, text in _limit_hits(hits, limiters):
        observed.setdefault(path, {})[number] = text
    return observed


def _observed_by_path(
    spec: _ReadSpec,
    output: str,
    cwd: str | None,
    total_lines: int | None,
    relative_ok: bool = True,
    limiters: tuple[_Limiter, ...] = (),
) -> dict[str, dict[int, str]]:
    if spec.kind in ("rg", "grep"):
        return _observe_grep(spec, output, cwd, relative_ok, limiters)
    path = _resolve_path(spec.paths[0] if spec.paths else "", cwd)
    if not path:
        return {}
    if spec.kind in ("nl", "cat") and spec.numbered:
        return {path: _observe_numbered(output)}
    return {path: _observe_sequential(spec, output, total_lines)}


def _shown_window(
    spec: _ReadSpec, limiters: tuple[_Limiter, ...]
) -> tuple[_ReadSpec, int | None] | None:
    """The span of ``spec`` that trailing limit pipes actually showed.

    Returns the spec describing the shown lines plus the last line the
    underlying read asked for (so unshown lines inside it keep placeholders),
    or None when the shown lines cannot be mapped back to file line numbers.
    """

    if not limiters:
        return spec, None
    if spec.kind in ("rg", "grep") or spec.numbered:
        # Hit lines and printed numbers name their own line numbers, so any
        # supported limit pipe is fine as-is.
        return spec, None
    if spec.kind == "tail":
        return None  # the window's own end is unknown: never attribute a crop
    if spec.kind == "sed" and spec.start is None:
        return None  # a regex range has no attributable window
    if spec.kind in ("sed", "head") and any(limiter.kind in ("grep", "rg") for limiter in limiters):
        # The read's lines went through a grep filter, which numbered its input,
        # so the lines the mission saw are the hits at their window positions.
        return spec, spec.end if spec.kind == "sed" else spec.count
    if spec.kind == "sed":
        window_start, window_end = spec.start, spec.end
    elif spec.kind == "head":
        window_start, window_end = 1, spec.count
    else:
        window_start, window_end = 1, None  # cat: the file's end is unknown
    begin, finish = 0, window_end
    for limiter in limiters:
        if limiter.kind == "cut":
            continue  # cut reshapes characters, not the line count
        if limiter.kind in ("grep", "rg"):
            return None  # filtering unnumbered lines loses their numbers
        count = limiter.count or 0
        if limiter.kind == "head":
            finish = begin + count
        elif finish is None:
            return None
        else:
            begin = max(begin, finish - count)
    if finish is None:
        return spec, None  # cut only: line positions unchanged
    if finish <= begin:
        return None  # nothing shown
    shown = replace(spec, kind="sed", start=window_start + begin, end=window_start + finish - 1)
    return shown, window_end


def _isolate_outputs(
    chain: list[_Segment], output: str
) -> list[str | None]:
    """Attribute runs of stdout lines to the read segments; None when unsure.

    Each read's output ends where the next echo/printf marker line begins.
    Reads with no marker between them share one continuous stream, so neither
    is isolated. A non-read segment's output has an unknown length, so it
    desynchronises the stream until the next marker line can be found; an
    unnumbered read next to it records nothing, while the reads after that
    marker still do. A grep hit names its own file and line, so it survives.
    Once a marker cannot be found at all, nothing later can be attributed.
    """

    lines = output.splitlines()
    pieces: list = [_PENDING] * len(chain)
    for index, segment in enumerate(chain):
        if segment.kind != "read":
            continue
        previous = index - 1
        while previous >= 0 and chain[previous].kind == "cd":
            previous -= 1
        if previous >= 0 and chain[previous].kind == "read":
            pieces[previous] = None
            pieces[index] = None

    def _has_other(start: int, stop: int) -> bool:
        return any(chain[k].kind == "other" for k in range(start, stop))

    pos = 0
    synced = True
    for index, segment in enumerate(chain):
        if segment.kind == "other":
            synced = False
            continue
        if segment.kind == "echo":
            if synced and pos < len(lines) and lines[pos] == segment.marker:
                pos += 1
                continue
            # The stream is out of step (a non-read segment printed an unknown
            # number of lines, or a marker did not match). The marker itself is
            # still a dependable boundary, so resynchronise on it.
            found = next(
                (k for k in range(pos, len(lines)) if lines[k] == segment.marker),
                None,
            )
            if found is None:
                return [None] * len(chain)
            pos = found + 1
            synced = True
            continue
        if segment.kind != "read":
            continue
        if (
            not synced
            and segment.spec is not None
            and segment.spec.kind not in ("rg", "grep")
            and not (segment.spec.kind == "sed" and segment.spec.start is not None)
        ):
            # An unnumbered read's first line cannot be placed in the stream
            # after opaque output; a grep hit names its own file and line. A sed
            # read with an explicit line range already names its window, so it
            # stays attributable even when an earlier segment was opaque (a
            # `git clone ... && sed -n 'A,Bp' file` command).
            continue
        follow = next(
            (k for k in range(index + 1, len(chain)) if chain[k].kind == "echo"),
            None,
        )
        if follow is None:
            if pieces[index] is not None and not _has_other(index + 1, len(chain)):
                pieces[index] = lines[pos:]
            pos = len(lines)
            continue
        boundary = next(
            (k for k in range(pos, len(lines)) if lines[k] == chain[follow].marker),
            None,
        )
        if boundary is None:
            return [None] * len(chain)  # where this read's output ends is unknown
        if pieces[index] is not None and not _has_other(index + 1, follow):
            pieces[index] = lines[pos:boundary]
        pos = boundary
    return [None if piece is _PENDING else piece for piece in pieces]


def _segment_observations(
    spec: _ReadSpec,
    piece: list[str],
    segment: _Segment,
    total_lines: int | None,
) -> dict[str, dict[int, str]]:
    """The observed lines of one read segment from its isolated output."""

    text = "\n".join(piece)
    if spec.kind in ("rg", "grep"):
        cwd = segment.chain if isinstance(segment.chain, str) else None
        relative_ok = segment.chain is not _BROKEN_CHAIN
        # The piece is the pipeline's own stdout, so a trailing head/tail has
        # already cropped it: applying the limiter again would be redundant.
        return _observed_by_path(spec, text, cwd, total_lines, relative_ok)
    if spec.kind in ("sed", "head") and any(limiter.kind in ("grep", "rg") for limiter in segment.limiters):
        # The read's window was filtered through grep, which numbered its input,
        # so a hit at position n is the read's window line ``n`` counting from the
        # window's first line. Limit pipes after the grep still narrow the hits.
        path = _resolve_read_path(spec.paths[0] if spec.paths else "", segment.chain)
        if not path:
            return {}
        base = spec.start if spec.kind == "sed" else 1
        hits: list[tuple[str, int, str]] = []
        for line in text.splitlines():
            match = _NUMBERED_HIT_RE.match(line)
            if not match:
                continue
            hits.append((path, base + int(match.group("line")) - 1, match.group("text")))
        kept = _limit_hits(hits, segment.limiters)
        observed = {number: content for _hit_path, number, content in kept}
        return {path: observed}
    resolved = _resolve_read_path(spec.paths[0] if spec.paths else "", segment.chain)
    if not resolved:
        return {}
    shown = replace(spec, paths=(resolved,))
    return _observed_by_path(shown, text, None, total_lines)


def _record_lines(
    sources: dict[str, str],
    path: str,
    observed: dict[int, str],
    persisted: list[dict] | None,
    seen_through: int | None = None,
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
    end = max(last, int(seen_through or 0))
    payload = "\n".join(
        [seen.get(number, citations.UNREAD_LINE) for number in range(1, end + 1)]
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


def _base_chain(cwd: object) -> object:
    """The cwd chain a command starts from, from the run detail's cwd."""

    text = str(cwd or "").strip()
    if not text:
        return _RAW_CHAIN
    return _resolve_path(text, None)


def record_workspace_shell_read(
    sources: dict[str, str],
    payload: object,
    detail: object,
    persisted: list[dict] | None = None,
) -> list[str]:
    """Record file lines displayed by a read-only shell command."""

    if not isinstance(payload, Mapping) or not isinstance(detail, Mapping):
        return []
    base = _base_chain(detail.get("cwd") or payload.get("cwd"))
    segments = _parse_chain(payload.get("command"), base)
    if segments is None or not segments:
        return []
    output = detail.get("stdout")
    if not isinstance(output, str) or not output:
        output = detail.get("full_output")
    if not isinstance(output, str) or not output:
        return []
    total_lines = None
    if len(segments) == 1 and segments[0].kind == "read":
        try:
            total_lines = int(detail["total_lines"])
        except (KeyError, TypeError, ValueError):
            total_lines = None
    pieces = _isolate_outputs(segments, output)
    keys: list[str] = []
    for segment, piece in zip(segments, pieces, strict=False):
        if segment.kind != "read" or piece is None:
            continue
        shown = _shown_window(segment.spec, segment.limiters)
        if shown is None:
            continue
        spec, seen_through = shown
        for path, observed in _segment_observations(
            spec, piece, segment, total_lines
        ).items():
            if _record_lines(sources, path, observed, persisted, seen_through) is not None:
                keys.append(citations.normalize_url(path))
    return keys
