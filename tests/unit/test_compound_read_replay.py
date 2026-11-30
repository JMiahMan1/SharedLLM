"""Replay a real mission's read commands: every read must yield a spec.

The fixture is the set of compound read commands a local model actually wrote
in one mission, one JSON-encoded command per line. The brief for this work was
"still misses most real commands", so this test is the regression net: a
command that contains a file read must produce at least one spec, and the
output-attribution tests below prove the recorded lines are the ones the
mission really saw.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.gateway import agent_loop, citations
from services.gateway.workspace_read_sources import parse_read_command

_FIXTURE = Path(__file__).parent / "fixtures" / "compound_read_cmds.txt"


def _commands() -> list[str]:
    return [
        json.loads(line)
        for line in _FIXTURE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# Commands with no file read at all, so there is nothing to attribute.
# Index 0: git clone / git ls-remote / echo only.
# Index 3: git fetch / git tag / ls / find / echo only (find also makes the
#          compound unparseable, and recording nothing is the honest answer).
_NO_READ = {
    0: "git clone and git ls-remote only: no file read",
    3: "git fetch/tag, ls and find only: no file read",
}


def test_every_real_command_with_a_file_read_yields_specs():
    commands = _commands()
    assert len(commands) == 24

    for index, command in enumerate(commands):
        specs = parse_read_command(command)
        if index in _NO_READ:
            assert specs == [], f"command {index}: {_NO_READ[index]}"
            continue
        assert specs, f"command {index} has a file read but parsed none: {command}"
        for spec in specs:
            assert spec.paths, f"command {index} yielded a spec with no path: {command}"


# --- Output attribution for the shapes the fixture contains. ---------------


def _record(
    command: str,
    stdout: str,
    *,
    cwd: str | None = None,
) -> dict[str, str]:
    sources: dict[str, str] = {}
    detail: dict[str, object] = {"command": command, "stdout": stdout, "returncode": 0}
    if cwd is not None:
        detail["cwd"] = cwd
    agent_loop.record_workspace_read_sources(
        {"status": "SUCCESS", "detail": detail},
        "workspaceshellrequest",
        {"command": command},
        sources,
    )
    return sources


def _key(path: str) -> str:
    return citations.normalize_url(path)


def test_sed_then_echo_then_grep_attributes_each_segment():
    """Shape: ``sed -n 'A,Bp' FILE; echo MARK; grep -n P FILE``."""

    sources = _record(
        "sed -n '10,12p' /abs/a.py; echo '=== x ==='; grep -n needle /abs/a.py",
        "ten\neleven\ntwelve\n=== x ===\n/abs/a.py:40:needle here\n",
    )

    key = _key("/abs/a.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 10, 12) == []
    assert citations.unseen_lines(sources[key], 40, 40) == []
    assert citations.unseen_lines(sources[key], 13, 39) == list(range(13, 40))
    assert citations.unseen_lines(sources[key], 1, 9) == list(range(1, 10))


def test_grep_pipe_head_then_echo_then_grep_attributes_both_segments():
    """Shape: ``grep -rn P DIR/ | head; echo MARK; grep -n P2 FILE``."""

    sources = _record(
        "grep -rn needle /abs/dir/ | head -2; echo '=== y ==='; grep -n other /abs/dir/b.py",
        "/abs/dir/a.py:3:needle one\n"
        "/abs/dir/b.py:7:needle two\n"
        "=== y ===\n"
        "/abs/dir/b.py:9:other\n",
    )

    key_a = _key("/abs/dir/a.py")
    key_b = _key("/abs/dir/b.py")
    assert key_a in sources
    assert key_b in sources
    assert citations.unseen_lines(sources[key_a], 3, 3) == []
    assert citations.unseen_lines(sources[key_b], 7, 7) == []
    assert citations.unseen_lines(sources[key_b], 9, 9) == []
    # The two grep segments wrote to two files; each hit is credited only to
    # the file its own line names.
    assert "needle two" not in sources[key_a]
    assert "needle one" not in sources[key_b]


def test_cd_head_then_echo_then_grep_attributes_the_reads():
    """Shape: ``cd X && head -60 FILE; echo MARK; grep -rn P FILE | head -30``."""

    sources = _record(
        "cd pkg && head -60 mod.py; echo '=== ==='; grep -rn '^import' mod.py | head -30",
        "line1\nline2\n=== ===\nmod.py:2:import os\nmod.py:5:import sys\n",
        cwd="/workspace",
    )

    key = _key("/workspace/pkg/mod.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 1, 2) == []
    assert citations.unseen_lines(sources[key], 5, 5) == []
    # The head showed lines 1-2, so line 3 (inside the recorded span) is unseen.
    assert citations.unseen_lines(sources[key], 3, 3) == [3]


def test_sed_piped_into_grep_maps_window_positions_to_file_lines():
    """Shape: ``sed -n '1,95p' FILE | grep -n P``.

    grep numbers the lines of the sed window, so hit ``n`` is window line
    ``A + n - 1``. Nothing outside the window may be claimed.
    """

    sources = _record(
        "sed -n '90,95p' /abs/a.py | grep -n needle",
        "3:needle x\n5:needle y\n",
    )

    key = _key("/abs/a.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 92, 92) == []
    assert citations.unseen_lines(sources[key], 94, 94) == []
    assert citations.unseen_lines(sources[key], 90, 90) == [90]
    assert citations.unseen_lines(sources[key], 95, 95) == [95]
    assert citations.unseen_lines(sources[key], 1, 89) == list(range(1, 90))


def test_non_read_segment_output_does_not_hide_the_reads_after_a_marker():
    """``ls`` prints an unknown number of lines before the first marker."""

    sources = _record(
        "cd app && ls; echo '=== pyproject ==='; grep -n netlib pyproject.toml | head; "
        "echo '=== logs ==='; grep -rn 'No ACK' --include='*.py' . 2>/dev/null | head",
        "acme\npyproject.toml\n"
        "=== pyproject ===\n"
        "pyproject.toml:4:netlib\n"
        "=== logs ===\n"
        "./acme/x.py:7:No ACK\n",
        cwd="/w",
    )

    assert citations.unseen_lines(sources[_key("/w/app/pyproject.toml")], 4, 4) == []
    assert citations.unseen_lines(sources[_key("/w/app/acme/x.py")], 7, 7) == []


def test_a_segment_that_cannot_be_attributed_does_not_drop_the_others():
    """A pattern-range sed piped to head has no attributable line numbers.

    Its output is skipped, but the grep after the marker is still recorded.
    """

    sources = _record(
        "cd libx && sed -n '/def start/,/^    async def /p' srv.py | head -60; "
        "echo '=== done ==='; grep -n beat srv.py",
        "def start(self):\n    pass\n=== done ===\nsrv.py:50:beat\n",
        cwd="/w",
    )

    key = _key("/w/libx/srv.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 50, 50) == []
    # The regex-range sed contributed nothing: line 1 is still a placeholder.
    assert citations.unseen_lines(sources[key], 1, 1) == [1]


@pytest.mark.parametrize("index", sorted(_NO_READ))
def test_known_read_free_commands_parse_to_nothing(index):
    assert parse_read_command(_commands()[index]) == []
