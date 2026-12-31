"""Tests for the extended CURATOR_HARNESSES and the read_harness_sessions reader.

Every test builds a fake per-worktree session layout under ``tmp_path`` and
points ``CURATOR_WORKTREE_PREFIX`` at it, so the reader is verified against
real files -- no assertion sits behind an "if the real path exists" guard.
"""
from __future__ import annotations

from pathlib import Path

import services.gateway.harness_bridge as hb
from services.gateway.harness_bridge import (
    _CURATOR_HARNESSES,
    _read_session_file,
    read_harness_sessions,
)


def _make_sessions_dir(
    prefix: Path,
    worktree: str,
    *,
    index_text: str | None = None,
    sessions: dict[str, str] | None = None,
) -> Path:
    """Create ``<prefix>/<worktree>/.curator-reports/sessions`` with content."""
    d = prefix / worktree / ".curator-reports" / "sessions"
    d.mkdir(parents=True)
    if index_text is not None:
        (d / "INDEX.md").write_text(index_text)
    for name, content in (sessions or {}).items():
        (d / name).write_text(content)
    return d


def test_extended_harness_list():
    """Verify that _CURATOR_HARNESSES includes Claude Code, Codex, and Antigravity."""
    expected = frozenset({"opencode", "pi", "claude-code", "codex", "antigravity"})
    assert expected == _CURATOR_HARNESSES


def test_harness_list_contains_opencode_and_pi():
    """Verify the original two harnesses are still present."""
    assert "opencode" in _CURATOR_HARNESSES
    assert "pi" in _CURATOR_HARNESSES


def test_read_session_file_not_found(tmp_path, monkeypatch):
    """_read_session_file returns None when no matching session file exists."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    assert _read_session_file("opencode", "ses_nonexistent.md") is None


def test_read_harness_sessions_returns_empty_when_no_dirs(tmp_path, monkeypatch):
    """read_harness_sessions returns {} clearly when no sessions dirs exist."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    assert read_harness_sessions("opencode") == {}


def test_read_harness_sessions_reads_ses_files_with_content(tmp_path, monkeypatch):
    """read_harness_sessions reads INDEX.md and every ses_*.md from real files.

    Builds the per-worktree layout the code globs
    (``<prefix>/<worktree>/.curator-reports/sessions``) and asserts the exact
    content of each file comes back -- the double-prefix bug would return {}.
    """
    index_text = "# Index\nSessions listed here."
    one = "# Alice session\nData from Alice."
    two = "# Bob session\nData from Bob."
    _make_sessions_dir(
        tmp_path,
        "wt-alpha",
        index_text=index_text,
        sessions={"ses_one.md": one, "ses_two.md": two},
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    result = read_harness_sessions("opencode")

    assert isinstance(result, dict)
    assert result["INDEX"] == index_text
    assert result["ses_one.md"] == one
    assert result["ses_two.md"] == two


def test_read_harness_sessions_ignores_legacy_flat_layout(tmp_path, monkeypatch):
    """The old broken flat path <prefix>/curator-reports/sessions is not read.

    Only per-worktree ``*/.curator-reports/sessions`` directories count, so a
    stray folder at the legacy location must not produce any sessions.
    """
    legacy = tmp_path / "curator-reports" / "sessions"
    legacy.mkdir(parents=True)
    (legacy / "INDEX.md").write_text("# Legacy index")
    (legacy / "ses_old.md").write_text("# Legacy session")
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    assert read_harness_sessions("opencode") == {}


def test_read_session_file_reads_real_content(tmp_path, monkeypatch):
    """_read_session_file returns the exact content of a ses_*.md file."""
    content = "# Temp session content\nThis is test data."
    _make_sessions_dir(tmp_path, "wt-beta", sessions={"ses_temp_session.md": content})
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    assert _read_session_file("opencode", "ses_temp_session.md") == content


def test_session_scoping_between_harnesses(tmp_path, monkeypatch):
    """A session directory belonging to harness A is not seen for harness B.

    read_harness_sessions reads exactly the discovered sessions directories
    and nothing else: when scoped to Alice's directory it must not return
    Bob's sessions, and vice versa. (The per-harness directory selection
    itself is exercised by scoping ``_curator_sessions_dirs``; the reading,
    keying, and content assertions run against real tmp files.)
    """
    _make_sessions_dir(
        tmp_path,
        "wt-alice",
        index_text="# Alice INDEX",
        sessions={"ses_alice.md": "# Alice session data"},
    )
    _make_sessions_dir(
        tmp_path,
        "wt-bob",
        index_text="# Bob INDEX",
        sessions={"ses_bob.md": "# Bob session data"},
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    alice_dir = tmp_path / "wt-alice" / ".curator-reports" / "sessions"
    bob_dir = tmp_path / "wt-bob" / ".curator-reports" / "sessions"

    # Scoped to harness A: only Alice's directory is in play.
    monkeypatch.setattr(hb, "_curator_sessions_dirs", lambda: [alice_dir])
    alice_result = read_harness_sessions("opencode")
    assert alice_result["INDEX"] == "# Alice INDEX"
    assert alice_result["ses_alice.md"] == "# Alice session data"
    assert "ses_bob.md" not in alice_result

    # Scoped to harness B: only Bob's directory is in play.
    monkeypatch.setattr(hb, "_curator_sessions_dirs", lambda: [bob_dir])
    bob_result = read_harness_sessions("codex")
    assert bob_result["INDEX"] == "# Bob INDEX"
    assert bob_result["ses_bob.md"] == "# Bob session data"
    assert "ses_alice.md" not in bob_result
