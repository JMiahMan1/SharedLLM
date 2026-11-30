"""Compound shell reads record only the lines they actually showed."""

from __future__ import annotations

import pytest

from services.gateway import agent_loop, citations
from services.gateway.workspace_read_sources import parse_read_command


def _record(
    sources: dict[str, str],
    command: str,
    stdout: str,
    *,
    cwd: str | None = None,
) -> dict[str, str]:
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


def _fresh_sources() -> dict[str, str]:
    return {}


# --- Parsing: every supported operator splits a compound command. ----------


@pytest.mark.parametrize(
    ("command", "kinds"),
    [
        ("sed -n '10,20p' src/a.py && cat -n docs/b.md", [("sed", 10, 20), ("cat", None, None)]),
        ("sed -n '10,20p' src/a.py; cat -n docs/b.md", [("sed", 10, 20), ("cat", None, None)]),
        (
            "sed -n '10,20p' src/a.py\ncat -n docs/b.md",
            [("sed", 10, 20), ("cat", None, None)],
        ),
        (
            "sed -n '10,20p' src/a.py || grep -n needle docs/b.md",
            [("sed", 10, 20), ("grep", None, None)],
        ),
    ],
)
def test_compound_segments_split_on_every_supported_operator(command, kinds):
    specs = parse_read_command(command)
    assert len(specs) == len(kinds)
    for spec, (kind, start, end) in zip(specs, kinds, strict=True):
        assert spec.kind == kind
        assert spec.start == start
        if end is None:
            assert spec.end is None
        else:
            assert spec.end == end


def test_compound_command_yields_one_spec_per_read_segment():
    specs = parse_read_command("cat -n docs/a.md && sed -n '1,5p' docs/a.md")
    assert [spec.kind for spec in specs] == ["cat", "sed"]


# --- Reads inside a compound command attribute their own lines. ------------


def test_compound_reads_split_on_a_verbatim_echo_marker():
    sources = _fresh_sources()
    sources = _record(
        sources,
        "sed -n '1,3p' src/a.py && echo MARKER && sed -n '10,12p' src/b.py",
        "alpha\nbeta\ngamma\nMARKER\ndelta\nepsilon\nzeta\n",
    )

    key_a = citations.normalize_url("src/a.py")
    key_b = citations.normalize_url("src/b.py")
    assert key_a in sources
    assert key_b in sources
    # The first sed only proved lines 1-3 of src/a.py.
    assert citations.unseen_lines(sources[key_a], 1, 3) == []
    # The second sed only proved lines 10-12 of src/b.py.
    assert citations.unseen_lines(sources[key_b], 10, 12) == []
    assert citations.unseen_lines(sources[key_b], 9, 9) == [9]


def test_compound_cd_chain_resolves_the_read_path():
    sources = _fresh_sources()
    sources = _record(
        sources,
        "cd src && sed -n '5,8p' lib.py",
        "one\ntwo\nthree\nfour\n",
        cwd="/workspace",
    )

    key = citations.normalize_url("/workspace/src/lib.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 5, 8) == []
    assert citations.unseen_lines(sources[key], 3, 4) == [3, 4]


def test_double_cd_chain_resolves_the_read_path():
    sources = _fresh_sources()
    sources = _record(
        sources,
        "cd src && cd lib && sed -n '5,8p' util.py",
        "one\ntwo\nthree\nfour\n",
        cwd="/workspace",
    )

    key = citations.normalize_url("/workspace/src/lib/util.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 5, 8) == []
    assert citations.unseen_lines(sources[key], 2, 2) == [2]


def test_unknown_cd_stops_relative_path_attribution():
    sources = _fresh_sources()
    sources = _record(sources, "cd - && sed -n '5,8p' lib.py", "one\ntwo\nthree\nfour\n")

    assert sources == {}


def test_unparseable_compound_records_nothing():
    sources = _fresh_sources()
    sources = _record(
        sources,
        "find . -name '*.py' && sed -n '1,5p' file.txt",
        "anything\n",
    )

    assert sources == {}


# --- Trailing limit pipes record only the shown lines. ----------------------


def test_trailing_head_limiter_on_sed_range_records_only_the_shown_lines():
    sources = _fresh_sources()
    sources = _record(sources, "sed -n '1,10p' file.txt | head -n 3", "one\ntwo\nthree\n")

    key = citations.normalize_url("file.txt")
    assert key in sources
    assert citations.unseen_lines(sources[key], 1, 3) == []
    assert citations.unseen_lines(sources[key], 4, 10) == [4, 5, 6, 7, 8, 9, 10]


def test_grep_pipe_head_keeps_only_the_shown_hits():
    sources = _fresh_sources()
    sources = _record(
        sources,
        "grep -rn needle src | head -n 1",
        "src:2:needle two\nsrc:9:needle nine\n",
    )

    key = citations.normalize_url("src")
    assert key in sources
    assert citations.unseen_lines(sources[key], 2, 2) == []
    assert citations.unseen_lines(sources[key], 5, 5) == [5]


def test_grep_hit_evidence_uses_the_printed_line_number():
    sources = _fresh_sources()
    sources = _record(
        sources,
        "grep -n needle src/a.py",
        "src/a.py:12:needle one\nsrc/a.py:40:needle two\n",
    )

    key = citations.normalize_url("src/a.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 12, 12) == []
    assert citations.unseen_lines(sources[key], 40, 40) == []
    assert citations.unseen_lines(sources[key], 13, 39) == list(range(13, 40))


# --- Sandbox paths and citation resolution. ---------------------------------


def test_absolute_sandbox_read_is_recorded_under_its_absolute_key():
    sources = _fresh_sources()
    sources = _record(sources, "sed -n '1,2p' /srv/app/config.py", "one\ntwo\n")

    key = citations.normalize_url("/srv/app/config.py")
    assert key in sources
    assert citations.unseen_lines(sources[key], 1, 2) == []
    assert citations.unseen_lines(sources[key], 2, 2) == []

    # A shorter-path suffix citation resolves like any workspace path suffix.
    assert citations._source_file(sources, "config.py") is not None
    assert citations._source_file_suffix(sources, "/srv/app/config.py") is not None


def test_ambiguous_line_suffix_is_refused():
    sources = _fresh_sources()
    sources = _record(sources, "sed -n '1,2p' src/player/__init__.py", "one\ntwo\n")
    sources = _record(sources, "sed -n '1,2p' lib/player/__init__.py", "three\nfour\n")

    assert citations._source_file(sources, "src/player/__init__.py") is None
    assert citations._source_file(sources, "__init__.py") is None
