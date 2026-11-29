"""Workspace reads say when a file ends, and flag sources the index marks partial."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from services.execution.handlers.workspace import handle_workspace_read
from services.execution.schemas import UserContext, WorkspaceFileReadRequest

INCOMPLETE_NOTE = "this saved source is INCOMPLETE"


@pytest.fixture
def tmp_ws():
    directory = Path(tempfile.mkdtemp())
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


def _read_req(tmp_path: Path, path: str, offset_lines: int = 1, limit_lines: int = 2):
    return WorkspaceFileReadRequest(
        user_context=UserContext(user="testuser"),
        path=path,
        offset_lines=offset_lines,
        limit_lines=limit_lines,
        line_numbers=True,
    )


async def _read(tmp_ws: Path, path: str, **kwargs):
    with patch(
        "services.execution.handlers.workspace._resolve_workspace_info",
        AsyncMock(return_value=(str(tmp_ws), {})),
    ):
        return await handle_workspace_read(_read_req(tmp_ws, path, **kwargs))


def _write_source(tmp_ws: Path, path: str, text: str):
    target = tmp_ws / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def _write_index(tmp_ws: Path, path: str, complete: object, *, include_complete: bool = True):
    source_dir = tmp_ws / ".sources"
    source_dir.mkdir(exist_ok=True)
    entry = {"file": path}
    if include_complete:
        entry["complete"] = complete
    (source_dir / "index.json").write_text(json.dumps({"sources": {"https://example.org/f": entry}}))


@pytest.mark.asyncio
async def test_last_page_says_end_of_file(tmp_ws):
    (tmp_ws / "f.txt").write_text("one\ntwo\nthree\n")
    result = await _read(tmp_ws, "f.txt", offset_lines=2, limit_lines=10)
    assert result.status == "SUCCESS"
    assert "end of file: line 3 is the last line; there is nothing more to read" in result.message
    assert "file continues" not in result.message


@pytest.mark.asyncio
async def test_middle_page_says_file_continues_without_end_or_incomplete_notes(tmp_ws):
    (tmp_ws / "f.txt").write_text("\n".join(f"line{i}" for i in range(1, 8)))
    result = await _read(tmp_ws, "f.txt", offset_lines=1, limit_lines=2)
    assert result.status == "SUCCESS"
    assert "file continues: read again with offset_lines=3" in result.message
    assert "end of file" not in result.message
    assert INCOMPLETE_NOTE not in result.message
    assert "incomplete_source" not in result.detail


@pytest.mark.asyncio
async def test_index_entry_complete_false_flags_the_saved_source(tmp_ws):
    path = ".sources/partial.txt"
    _write_source(tmp_ws, path, "first line\nsecond line\n")
    _write_index(tmp_ws, path, False)
    result = await _read(tmp_ws, path, offset_lines=1, limit_lines=10)
    assert result.status == "SUCCESS"
    assert INCOMPLETE_NOTE in result.message
    assert "the URL is in .sources/index.json" in result.message
    assert result.detail["incomplete_source"] is True


@pytest.mark.asyncio
async def test_index_entry_complete_true_does_not_flag_the_saved_source(tmp_ws):
    path = ".sources/full.txt"
    _write_source(tmp_ws, path, "first line\nsecond line\n")
    _write_index(tmp_ws, path, True)
    result = await _read(tmp_ws, path, offset_lines=1, limit_lines=10)
    assert result.status == "SUCCESS"
    assert result.detail.get("incomplete_source") is None
    assert INCOMPLETE_NOTE not in result.message


@pytest.mark.asyncio
async def test_source_without_index_entry_is_not_guessed_incomplete(tmp_ws):
    path = ".sources/unknown.txt"
    _write_source(tmp_ws, path, "first line\nsecond line\n")
    result = await _read(tmp_ws, path, offset_lines=1, limit_lines=10)
    assert result.status == "SUCCESS"
    assert result.detail.get("incomplete_source") is None
    assert INCOMPLETE_NOTE not in result.message


@pytest.mark.asyncio
async def test_index_entry_without_complete_field_is_not_guessed_incomplete(tmp_ws):
    path = ".sources/legacy.txt"
    _write_source(tmp_ws, path, "first line\nsecond line\n")
    _write_index(tmp_ws, path, False, include_complete=False)
    result = await _read(tmp_ws, path, offset_lines=1, limit_lines=10)
    assert result.status == "SUCCESS"
    assert result.detail.get("incomplete_source") is None
    assert INCOMPLETE_NOTE not in result.message
