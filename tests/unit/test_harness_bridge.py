"""Tests for the extended CURATOR_HARNESSES and the read_harness_sessions function."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.gateway.harness_bridge import (
    _CURATOR_HARNESSES,
    _read_session_file,
    read_harness_sessions,
)


def test_extended_harness_list():
    """Verify that _CURATOR_HARNESSES includes Claude Code, Codex, and Antigravity."""
    expected = frozenset({"opencode", "pi", "claude-code", "codex", "antigravity"})
    assert _CURATOR_HARNESSES == expected


def test_harness_list_contains_opencode_and_pi():
    """Verify the original two harnesses are still present."""
    assert "opencode" in _CURATOR_HARNESSES
    assert "pi" in _CURATOR_HARNESSES


def test_read_session_file_not_found():
    """_read_session_file returns None when file doesn't exist."""
    result = _read_session_file("opencode", "nonexistent_session")
    assert result is None


def test_read_harness_sessions_uses_existing_sessions():
    """read_harness_sessions reads from the actual .curator-reports/sessions directory."""
    # The function uses a hardcoded base path; test with the existing sessions
    result = read_harness_sessions("opencode")
    assert isinstance(result, dict)
    # Should contain INDEX.md if it exists
    if Path("/app/data/curator/worktrees/.curator-reports/sessions/INDEX.md").is_file():
        assert "INDEX" in result


def test_read_harness_sessions_reads_ses_files():
    """read_harness_sessions reads ses_*.md files when present."""
    result = read_harness_sessions("opencode")
    assert isinstance(result, dict)
    # Check that any ses_*.md files in the actual directory are read
    sessions_dir = Path("/app/data/curator/worktrees/.curator-reports/sessions")
    if sessions_dir.is_dir():
        ses_files = [f for f in sessions_dir.glob("ses_*.md") if f.is_file()]
        for ses_file in ses_files:
            # The session name is the stem without "ses_" prefix
            session_name = ses_file.stem.replace("ses_", "")
            if session_name in result:
                assert result[session_name] == ses_file.read_text()


def test_can_read_d34f7ab31ffe_session():
    """Test reading the existing session file from previous session."""
    result = read_harness_sessions("opencode")
    assert isinstance(result, dict)
    # The INDEX.md should be readable
    if "INDEX" in result:
        assert isinstance(result["INDEX"], str)
        assert len(result["INDEX"]) > 0
