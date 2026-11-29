"""Raven edit safety: every edit syntax-checked, every chunk exact and atomic."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from services.execution import edit_checks
from services.execution.handlers import workspace
from services.execution.handlers.workspace import (
    handle_workspace_multi_edit,
    handle_workspace_patch,
    handle_workspace_read,
    handle_workspace_write,
)
from services.execution.schemas import (
    MultiFileEdit,
    MultiFileEditRequest,
    ReplacementChunk,
    UserContext,
    WorkspaceFilePatchRequest,
    WorkspaceFileReadRequest,
    WorkspaceFileWriteRequest,
)


@pytest.fixture(autouse=True)
def _fresh_views():
    edit_checks.forget_views()
    yield
    edit_checks.forget_views()


@pytest.fixture
def tmp_ws():
    directory = Path(tempfile.mkdtemp())
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


def _user():
    return UserContext(user="testuser")


def _resolve(tmp_path):
    return AsyncMock(return_value=(str(tmp_path), {}))


def _patch_req(path, chunks):
    return WorkspaceFilePatchRequest(user_context=_user(), path=path, chunks=chunks)


def _write_req(path, content, append=False):
    return WorkspaceFileWriteRequest(
        user_context=_user(), path=path, content=content, append=append,
    )


def _read_req(path):
    return WorkspaceFileReadRequest(
        user_context=_user(), path=path, offset_lines=0, limit_lines=300, line_numbers=True,
    )


def _fake_syntax(*, broken_marker="def broken(", code="SyntaxError", message="invalid syntax"):
    """A cheap stand-in for the sandbox checker, keyed on a marker in the content."""
    async def checker(workspace_id, ws_root, rel_path, content):
        if broken_marker in content:
            return [edit_checks.SyntaxIssue(1, None, code, message)], []
        return [], []

    return checker


# ---------------------------------------------------------------------------
# Gap #1: check every edit, keep only edits that add no new syntax errors
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_write_with_new_syntax_error_is_reverted_and_reported(tmp_ws, monkeypatch):
    target = tmp_ws / "app.py"
    target.write_text("value = 1\n")
    monkeypatch.setattr(workspace, "_syntax_issues", _fake_syntax())

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_write(_write_req("app.py", "def broken(\n"))

    assert result.status == "ERROR"
    assert "syntax error" in result.message.lower()
    assert target.read_text() == "value = 1\n"  # previous content restored/kept
    assert result.detail["reverted"] is True
    assert result.detail["syntax_errors"][0]["message"] == "invalid syntax"
    assert "   1|" in result.detail["edited_region"]


@pytest.mark.asyncio
async def test_patch_with_new_syntax_error_is_not_applied(tmp_ws, monkeypatch):
    target = tmp_ws / "app.py"
    target.write_text("value = 1\n")
    monkeypatch.setattr(workspace, "_syntax_issues", _fake_syntax())

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("app.py", [
            ReplacementChunk(old_text="value = 1", new_text="def broken("),
        ]))

    assert result.status == "ERROR"
    assert result.detail["reverted"] is True
    assert target.read_text() == "value = 1\n"
    # The model sees what it wrote: the broken line, numbered, with context.
    assert "def broken(" in result.detail["edited_region"]


@pytest.mark.asyncio
async def test_preexisting_syntax_error_does_not_block_an_edit(tmp_ws, monkeypatch):
    target = tmp_ws / "app.py"
    target.write_text("def broken(\nvalue = 1\n")
    monkeypatch.setattr(workspace, "_syntax_issues", _fake_syntax())

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("app.py", [
            ReplacementChunk(old_text="value = 1", new_text="value = 2"),
        ]))

    assert result.status == "SUCCESS"
    assert "value = 2" in target.read_text()


@pytest.mark.asyncio
async def test_successful_edit_returns_numbered_region_and_warnings(tmp_ws, monkeypatch):
    target = tmp_ws / "app.py"
    target.write_text("a = 1\nb = 2\nc = 3\n")

    async def checker(workspace_id, ws_root, rel_path, content):
        if "b = 9" in content:
            return [], [edit_checks.SyntaxIssue(2, 1, "F401", "unused import")]
        return [], []

    monkeypatch.setattr(workspace, "_syntax_issues", checker)

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("app.py", [
            ReplacementChunk(old_text="b = 2", new_text="b = 9"),
        ]))

    assert result.status == "SUCCESS"
    region = result.detail["edited_region"]
    assert "   1| a = 1" in region and "   2| b = 9" in region and "   3| c = 3" in region
    assert result.detail["syntax_warnings"][0]["code"] == "F401"


def test_syntax_output_parsers_read_real_tool_shapes():
    py = '  File "/tmp/x.py", line 3\n    def f(\n          ^\nSyntaxError: \'(\' was never closed\n'
    issue = edit_checks.parse_syntax_output("py_compile", py)[0]
    assert issue.line == 3 and issue.code == "SyntaxError" and "never closed" in issue.message

    ruff_out = "/tmp/x.py:4:5: E999 SyntaxError: Expected an expression\n/tmp/x.py:1:1: F401 unused\n"
    issues = edit_checks.parse_syntax_output("ruff", ruff_out)
    fatal, warnings = edit_checks.split_ruff_issues(issues)
    assert [i.code for i in fatal] == ["E999"]
    assert [i.code for i in warnings] == ["F401"]

    node = "/tmp/x.js:7\nconst = ;\n    ^\n\nSyntaxError: Unexpected token '='\n"
    issue = edit_checks.parse_syntax_output("node", node)[0]
    assert issue.line == 7 and issue.code == "SyntaxError"

    tsc = "/tmp/x.ts(2,9): error TS1005: ';' expected.\n"
    issue = edit_checks.parse_syntax_output("tsc", tsc)[0]
    assert issue.line == 2 and issue.code == "TS1005"


def test_new_issue_comparison_ignores_moved_lines():
    old = [edit_checks.SyntaxIssue(2, None, "SyntaxError", "invalid syntax")]
    moved = [edit_checks.SyntaxIssue(9, None, "SyntaxError", "invalid syntax")]
    assert edit_checks.new_issues_only(moved, old) == []
    introduced = [edit_checks.SyntaxIssue(9, None, "SyntaxError", "unexpected EOF")]
    assert len(edit_checks.new_issues_only(introduced, old)) == 1


# ---------------------------------------------------------------------------
# Gap #7: exact matches, insert_line, diagnostics
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_match_reports_closest_lines_and_whitespace_diff(tmp_ws):
    (tmp_ws / "f.py").write_text("def f():\n    value = 1\n    return value\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        # Tab instead of four spaces: the exact match fails.
        result = await handle_workspace_patch(_patch_req("f.py", [
            ReplacementChunk(old_text="\tvalue = 1", new_text="\tvalue = 2"),
        ]))

    assert result.status == "ERROR"
    hint = result.detail["closest_match"]
    assert hint["line"] == 2
    assert "value = 1" in hint["found"] and "value = 1" in hint["expected"]
    assert "   2|     value = 1" in hint["lines"]


@pytest.mark.asyncio
async def test_ambiguous_match_lists_every_occurrence(tmp_ws):
    (tmp_ws / "f.txt").write_text("x = 1\ny = 2\nx = 1\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("f.txt", [
            ReplacementChunk(old_text="x = 1", new_text="x = 9"),
        ]))

    assert result.status == "ERROR"
    assert result.detail["matches"] == [1, 3]
    assert [o["line"] for o in result.detail["closest_match"]["occurrences"]] == [1, 3]
    assert (tmp_ws / "f.txt").read_text() == "x = 1\ny = 2\nx = 1\n"


@pytest.mark.asyncio
async def test_insert_line_inserts_after_the_named_line(tmp_ws):
    (tmp_ws / "f.txt").write_text("a\nb\nc\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("f.txt", [
            ReplacementChunk(old_text="", new_text="inserted", insert_line=2),
        ]))

    assert result.status == "SUCCESS"
    assert (tmp_ws / "f.txt").read_text() == "a\nb\ninserted\nc\n"


@pytest.mark.asyncio
async def test_insert_line_past_end_is_an_error_not_a_guess(tmp_ws):
    (tmp_ws / "f.txt").write_text("a\nb\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("f.txt", [
            ReplacementChunk(old_text="", new_text="x", insert_line=99),
        ]))

    assert result.status == "ERROR"
    assert "beyond the end" in result.message
    assert result.detail["total_lines"] == 2
    assert (tmp_ws / "f.txt").read_text() == "a\nb\n"


# ---------------------------------------------------------------------------
# Gap #7: atomic multi-chunk and multi-file edits
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_multi_chunk_patch_is_atomic_when_a_later_chunk_fails(tmp_ws):
    (tmp_ws / "f.txt").write_text("alpha\nbeta\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("f.txt", [
            ReplacementChunk(old_text="alpha", new_text="ALPHA"),
            ReplacementChunk(old_text="missing", new_text="x"),
        ]))

    assert result.status == "ERROR"
    assert (tmp_ws / "f.txt").read_text() == "alpha\nbeta\n"


@pytest.mark.asyncio
async def test_multi_file_edit_applies_every_file_on_success(tmp_ws):
    (tmp_ws / "a.txt").write_text("alpha\n")
    (tmp_ws / "b.txt").write_text("beta\n")
    request = MultiFileEditRequest(user_context=_user(), edits=[
        MultiFileEdit(file_path="a.txt", chunks=[ReplacementChunk(old_text="alpha", new_text="ALPHA")]),
        MultiFileEdit(file_path="b.txt", chunks=[ReplacementChunk(old_text="beta", new_text="BETA")]),
    ])

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_multi_edit(request)

    assert result.status == "SUCCESS"
    assert result.detail["files_edited"] == 2
    assert (tmp_ws / "a.txt").read_text() == "ALPHA\n"
    assert (tmp_ws / "b.txt").read_text() == "BETA\n"


@pytest.mark.asyncio
async def test_multi_file_edit_writes_nothing_when_one_file_fails(tmp_ws):
    (tmp_ws / "a.txt").write_text("alpha\n")
    (tmp_ws / "b.txt").write_text("beta\n")
    request = MultiFileEditRequest(user_context=_user(), edits=[
        MultiFileEdit(file_path="a.txt", chunks=[ReplacementChunk(old_text="alpha", new_text="ALPHA")]),
        MultiFileEdit(file_path="b.txt", chunks=[ReplacementChunk(old_text="missing", new_text="X")]),
    ])

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_multi_edit(request)

    assert result.status == "ERROR"
    assert (tmp_ws / "a.txt").read_text() == "alpha\n"
    assert (tmp_ws / "b.txt").read_text() == "beta\n"


@pytest.mark.asyncio
async def test_multi_file_edit_rejects_a_syntax_error_in_any_file(tmp_ws, monkeypatch):
    (tmp_ws / "a.py").write_text("value = 1\n")
    (tmp_ws / "b.py").write_text("value = 1\n")
    monkeypatch.setattr(workspace, "_syntax_issues", _fake_syntax())
    request = MultiFileEditRequest(user_context=_user(), edits=[
        MultiFileEdit(file_path="a.py", chunks=[ReplacementChunk(old_text="value = 1", new_text="value = 2")]),
        MultiFileEdit(file_path="b.py", chunks=[ReplacementChunk(old_text="value = 1", new_text="def broken(")]),
    ])

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_multi_edit(request)

    assert result.status == "ERROR"
    assert result.detail["path"] == "b.py"
    assert (tmp_ws / "a.py").read_text() == "value = 1\n"
    assert (tmp_ws / "b.py").read_text() == "value = 1\n"


# ---------------------------------------------------------------------------
# Gap #7: stale-file guard (patch only)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_patch_from_a_stale_read_is_refused(tmp_ws):
    target = tmp_ws / "f.txt"
    target.write_text("alpha\nbeta\ngamma\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        read = await handle_workspace_read(_read_req("f.txt"))
    assert read.status == "SUCCESS"

    # A shell command (or another writer) changed the file after the read.
    target.write_text("alpha\nBETA\ngamma\ndelta\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_patch(_patch_req("f.txt", [
            ReplacementChunk(old_text="beta", new_text="BETA"),
        ]))

    assert result.status == "ERROR"
    assert "changed since you last read it" in result.message
    assert "re-read lines 1-3 first" in result.message
    assert target.read_text() == "alpha\nBETA\ngamma\ndelta\n"


@pytest.mark.asyncio
async def test_full_write_is_not_blocked_by_the_stale_guard(tmp_ws):
    target = tmp_ws / "f.txt"
    target.write_text("old\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        await handle_workspace_read(_read_req("f.txt"))
    target.write_text("changed by shell\n")

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_write(_write_req("f.txt", "replacement\n"))

    assert result.status == "SUCCESS"
    assert target.read_text() == "replacement\n"


# ---------------------------------------------------------------------------
# Registration: MultiFileEditRequest is a Raven write tool
# ---------------------------------------------------------------------------

def test_multi_file_edit_is_registered_as_a_raven_write_tool():
    from services.gateway import tool_registry
    from services.gateway.agent_loop import _WRITE_TOOL_ACTIONS, ALLOWED_TOOLS

    rows = {row[0]: row for row in tool_registry._RAVEN_TOOL_TABLE}
    assert "MultiFileEditRequest" in rows
    assert rows["MultiFileEditRequest"][4] is True  # requires a workspace
    assert "multifileeditrequest" in ALLOWED_TOOLS
    assert "multifileeditrequest" in _WRITE_TOOL_ACTIONS
