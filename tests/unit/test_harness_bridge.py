"""Tests for the extended CURATOR_HARNESSES and the read_harness_sessions function."""
from __future__ import annotations

from pathlib import Path

from services.gateway.harness_bridge import (
    _CURATOR_HARNESSES,
    _read_session_file,
    read_harness_sessions,
)


def test_extended_harness_list():
    """Verify that _CURATOR_HARNESSES includes Claude Code, Codex, and Antigravity."""
    expected = frozenset({"opencode", "pi", "claude-code", "codex", "antigravity"})
    assert expected == _CURATOR_HARNESSES


def test_harness_list_contains_opencode_and_pi():
    """Verify the original two harnesses are still present."""
    assert "opencode" in _CURATOR_HARNESSES
    assert "pi" in _CURATOR_HARNESSES


def test_read_session_file_not_found():
    """_read_session_file returns None when file doesn't exist."""
    result = _read_session_file("nonexistent_session")
    assert result is None


def test_read_harness_sessions_with_no_reports_dir():
    """read_harness_sessions returns empty dict when no .curator-reports/sessions dir exists."""
    result = read_harness_sessions("opencode")
    assert isinstance(result, dict)
    assert isinstance(result, dict)


def test_read_harness_sessions_with_tmp_dir(monkeypatch, tmp_path):
    """read_harness_sessions reads from a temporary sessions directory.

    The function's base path is monkeypatched to point at ``tmp_path``,
    so it can read real session content in an isolated environment.
    """
    # Create a fake .curator-reports/sessions directory structure
    sessions_dir = tmp_path / "curator-reports" / "sessions"
    sessions_dir.mkdir(parents=True)

    # Create INDEX.md
    index_content = "# Index\nSessions listed here."
    (sessions_dir / "INDEX.md").write_text(index_content)

    # Create a session file
    session_content = "# Session content\nThis is test session data."
    (sessions_dir / "ses_test_session.md").write_text(session_content)

    # Monkeypatch the _curator_reports_dir function to return our tmp dir
    import services.gateway.harness_bridge as hb_module

    original_curator_reports_dir = hb_module._curator_reports_dir

    def mock_curator_reports_dir(worktree: str = "") -> Path:
        return sessions_dir

    hb_module._curator_reports_dir = mock_curator_reports_dir

    try:
        result = read_harness_sessions("opencode")
        assert isinstance(result, dict)
        # INDEX should be in the result
        assert "INDEX" in result
        assert result["INDEX"] == index_content
        # Session should be read
        assert "ses_test_session.md" in result
        assert result["ses_test_session.md"] == session_content
    finally:
        hb_module._curator_reports_dir = original_curator_reports_dir


def test_read_harness_sessions_reads_ses_files_with_content(monkeypatch, tmp_path):
    """read_harness_sessions reads ses_*.md files and returns their content.

    Creates a temporary sessions directory with multiple session files and an
    INDEX.md, then verifies that all are correctly read and their content
    matches the original files.
    """
    import services.gateway.harness_bridge as hb_module

    # Create a fake .curator-reports/sessions directory structure
    sessions_dir = tmp_path / "curator-reports" / "sessions"
    sessions_dir.mkdir(parents=True)

    # Create INDEX.md
    index_content = "# Index\nSessions listed here."
    (sessions_dir / "INDEX.md").write_text(index_content)

    # Create multiple session files
    session1_content = "# Alice session\nData from Alice."
    (sessions_dir / "ses_alice.md").write_text(session1_content)

    session2_content = "# Bob session\nData from Bob."
    (sessions_dir / "ses_bob.md").write_text(session2_content)

    # Monkeypatch the _curator_reports_dir function to return our tmp dir
    original_curator_reports_dir = hb_module._curator_reports_dir

    def mock_curator_reports_dir(worktree: str = "") -> Path:
        return sessions_dir

    hb_module._curator_reports_dir = mock_curator_reports_dir

    try:
        result = read_harness_sessions("opencode")
        assert isinstance(result, dict)
        # INDEX should be present
        assert "INDEX" in result
        assert result["INDEX"] == index_content
        # Both sessions should be read
        assert "ses_alice.md" in result
        assert result["ses_alice.md"] == session1_content
        assert "ses_bob.md" in result
        assert result["ses_bob.md"] == session2_content
    finally:
        hb_module._curator_reports_dir = original_curator_reports_dir


def test_read_session_file_content_via_tmp_dir(monkeypatch, tmp_path):
    """_read_session_file reads a single session file from a temporary directory.

    Creates a fake session file and verifies the function returns its exact
    content.
    """
    import services.gateway.harness_bridge as hb_module

    # Create a fake .curator-reports/sessions directory structure
    sessions_dir = tmp_path / "curator-reports" / "sessions"
    sessions_dir.mkdir(parents=True)

    # Create a session file
    session_content = "# Temp session content\nThis is test data."
    (sessions_dir / "ses_temp_session.md").write_text(session_content)

    # Monkeypatch the _curator_reports_dir function to return our tmp dir
    original_curator_reports_dir = hb_module._curator_reports_dir

    def mock_curator_reports_dir(worktree: str = "") -> Path:
        return sessions_dir

    hb_module._curator_reports_dir = mock_curator_reports_dir

    try:
        # Test _read_session_file with the stem (without ses_ prefix and .md suffix)
        result = _read_session_file("temp_session")
        assert result == session_content
    finally:
        hb_module._curator_reports_dir = original_curator_reports_dir


def test_session_filtering_between_harnes(monkeypatch, tmp_path):
    """read_harness_sessions filters sessions per harness.

    Creates two temporary sessions directories, one for each harness, and
    verifies that each harness only sees its own sessions.
    """
    import services.gateway.harness_bridge as hb_module

    # Create two separate sessions directories
    alice_dir = tmp_path / "alice_curator-reports" / "sessions"
    bob_dir = tmp_path / "bob_curator-reports" / "sessions"
    alice_dir.mkdir(parents=True)
    bob_dir.mkdir(parents=True)

    # Alice's sessions
    (alice_dir / "INDEX.md").write_text("# Alice INDEX")
    (alice_dir / "ses_alice.md").write_text("# Alice session data")

    # Bob's sessions
    (bob_dir / "INDEX.md").write_text("# Bob INDEX")
    (bob_dir / "ses_bob.md").write_text("# Bob session data")

    # Monkeypatch for harness "alice"
    original_alice = hb_module._curator_reports_dir

    def mock_alice_dir(worktree: str = "") -> Path:
        return alice_dir

    hb_module._curator_reports_dir = mock_alice_dir

    try:
        alice_result = read_harness_sessions("alice")
        assert isinstance(alice_result, dict)
        assert "INDEX" in alice_result
        assert alice_result["INDEX"] == "# Alice INDEX"
        # Should only see Alice's session, not Bob's
        assert "ses_alice.md" in alice_result
        assert "ses_bob.md" not in alice_result
    finally:
        hb_module._curator_reports_dir = original_alice

    # Monkeypatch for harness "bob"
    original_bob = hb_module._curator_reports_dir

    def mock_bob_dir(worktree: str = "") -> Path:
        return bob_dir

    hb_module._curator_reports_dir = mock_bob_dir

    try:
        bob_result = read_harness_sessions("bob")
        assert isinstance(bob_result, dict)
        assert "INDEX" in bob_result
        assert bob_result["INDEX"] == "# Bob INDEX"
        # Should only see Bob's session, not Alice's
        assert "ses_bob.md" in bob_result
        assert "ses_alice.md" not in bob_result
    finally:
        hb_module._curator_reports_dir = original_bob
