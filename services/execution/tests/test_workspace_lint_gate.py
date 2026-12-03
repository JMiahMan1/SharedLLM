"""Raven post-write lint gate: only real errors block a write, not style findings."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from services.execution import edit_checks
from services.execution.handlers import workspace
from services.execution.handlers.workspace import handle_workspace_lint
from services.execution.schemas import UserContext, WorkspaceLintRequest


@pytest.fixture
def tmp_ws():
    directory = Path(tempfile.mkdtemp())
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


def _resolve(tmp_path):
    return AsyncMock(return_value=(str(tmp_path), {}))


def _lint_req(path: str, workspace_id: str | None = "ws-test") -> WorkspaceLintRequest:
    return WorkspaceLintRequest(
        user_context=UserContext(user="testuser"), path=path, workspace_id=workspace_id,
    )


def _fake_sandbox(ruff_rc: int, ruff_out: str):
    async def fake_run(workspace_id, host_path, cmd, cwd=None, timeout=30.0, shell=False, env=None):
        argv = [str(c) for c in cmd] if isinstance(cmd, list) else [str(cmd)]
        joined = " ".join(argv)
        if argv and argv[0] == "ruff":
            return ruff_rc, ruff_out, ""
        if "py_compile" in joined:
            return 0, "", ""
        if "pyflakes" in joined:
            return 0, "", ""
        return 0, "", ""

    return fake_run


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ruff_rc", "ruff_out", "should_pass"),
    [
        pytest.param(1, "helper.py:1:1: EXE001 The shebang is present but the file is not executable\n", True, id="exe001_style_does_not_block"),
        pytest.param(1, "helper.py:2:1: E501 Line too long\n", True, id="e501_style_does_not_block"),
        pytest.param(1, "helper.py:4:1: F821 Undefined name 'broken'\n", False, id="f821_blocks"),
        pytest.param(1, "helper.py:2:1: E999 SyntaxError: invalid syntax\n", False, id="e999_blocks"),
    ],
)
async def test_post_write_lint_style_findings_do_not_block_a_write(tmp_ws, monkeypatch, ruff_rc, ruff_out, should_pass):
    target = tmp_ws / "helper.py"
    target.write_text("#!/usr/bin/env python3\nprint('hi')\n")
    monkeypatch.setattr(workspace, "_sandbox_run", _fake_sandbox(ruff_rc, ruff_out))

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_lint(_lint_req("helper.py"))

    assert result.status == "SUCCESS"
    assert result.detail["passed"] is should_pass
    assert ("Lint ISSUES_FOUND" in result.message) is (not should_pass)


async def test_post_write_lint_clean_ruff_run_passes(tmp_ws, monkeypatch):
    target = tmp_ws / "helper.py"
    target.write_text("print('hi')\n")
    monkeypatch.setattr(workspace, "_sandbox_run", _fake_sandbox(0, ""))

    with patch("services.execution.handlers.workspace._resolve_workspace_info", _resolve(tmp_ws)):
        result = await handle_workspace_lint(_lint_req("helper.py"))

    assert result.status == "SUCCESS"
    assert result.detail["passed"] is True
    assert result.detail["verified"] is True


def test_split_ruff_issues_separates_fatal_from_style_findings():
    fatal, warnings = edit_checks.split_ruff_issues([
        edit_checks.SyntaxIssue(1, 1, "EXE001", "Shebang is present but the file is not executable"),
        edit_checks.SyntaxIssue(2, 1, "E501", "Line too long"),
        edit_checks.SyntaxIssue(3, 1, "F821", "Undefined name 'broken'"),
        edit_checks.SyntaxIssue(4, 1, "E999", "SyntaxError: invalid syntax"),
    ])
    assert [i.code for i in fatal] == ["F821", "E999"]
    assert {i.code for i in warnings} == {"EXE001", "E501"}
