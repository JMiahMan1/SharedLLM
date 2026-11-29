"""Fetched sources survive restarts as workspace files and stay quotable.

Mission #8's model could not copy code verbatim, and the in-memory source map
vanished on restart. These tests pin the persisted ``.sources/`` contract: raw
text with stable line numbers, an index, restart quote fallback, resume rebuild,
and exclusion from deliverables/lint/git.
"""

from __future__ import annotations

import asyncio
import inspect
import json

import pytest

from services.execution.handlers.git import DEFAULT_GITIGNORE
from services.gateway import agent_loop, citations, source_store

URL = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py"
TEXT = "class Connection:\n    async def _keepalive_loop(self):\n        await self.ping()\n"


@pytest.fixture
def fake_workspace(monkeypatch):
    """An in-memory workspace wired through the real persist/restore functions."""
    files: dict[str, str] = {}

    async def read_raw(workspace_id, relative_path, user_context, **_kwargs):
        return files.get(relative_path)

    async def write_raw(workspace_id, relative_path, content, user_context):
        files[relative_path] = content
        return True

    monkeypatch.setattr(agent_loop, "_workspace_read_raw", read_raw)
    monkeypatch.setattr(agent_loop, "_workspace_write_raw", write_raw)
    return files


def _web_fetch(text: str = TEXT) -> tuple[dict, dict, list[dict]]:
    exec_data = {"status": "SUCCESS", "detail": {"content": text}}
    payload = {"url": URL}
    records: list[dict] = []
    sources: dict[str, str] = {}
    agent_loop.record_fetched_sources(
        exec_data, "WebReadRequest", payload, sources, persisted=records
    )
    return sources, payload, records


def test_source_persisted_with_index_and_raw_line_numbered_file(fake_workspace):
    fake_workspace[".git/HEAD"] = "ref: refs/heads/main\n"
    _sources, _payload, records = _web_fetch()
    files = asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    key = citations.normalize_url(URL)
    assert key in files
    path = files[key]
    assert path.startswith(".sources/") and path.endswith(".txt")
    # Raw fetched text: line N of the file is line N cited, with no prefixes.
    assert fake_workspace[path] == TEXT

    index = json.loads(fake_workspace[source_store.INDEX_PATH])
    record = index["sources"][key]
    assert record["url"] == key
    assert record["file"] == path
    assert record["chars"] == len(TEXT)
    assert record["lines"] == len(TEXT.splitlines())
    assert record["aliases"] == []
    assert fake_workspace[source_store.GITIGNORE_PATH] == "*\n"
    assert ".sources/" in fake_workspace[".gitignore"]


def test_quote_works_from_persisted_file_with_empty_in_memory_store(fake_workspace):
    _sources, _payload, records = _web_fetch()
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    memory: dict[str, str] = {}
    quote_files: dict[str, str] = {}
    result = asyncio.run(
        agent_loop._source_quote_result(
            {"source": URL, "start_line": 2, "end_line": 3},
            memory,
            workspace_id="ws-1",
            user_context={},
            source_files=quote_files,
        )
    )

    key = citations.normalize_url(URL)
    assert result["status"] == "SUCCESS"
    assert "async def _keepalive_loop" in result["message"]
    assert "Also at .sources/" in result["message"]
    assert "offset_lines=1" in result["message"]
    assert "limit_lines=2" in result["message"]
    assert result["detail"]["file"] == quote_files[key]
    assert "line N of the file is line N cited" not in result["message"]
    # The lazy fallback restored the citation gate's in-memory text as well.
    assert memory[key] == TEXT


def test_resume_rebuilds_sources_and_citation_gate(fake_workspace):
    _sources, _payload, records = _web_fetch()
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    resumed: dict[str, str] = {}
    files = asyncio.run(
        agent_loop.restore_sources_from_workspace("ws-1", resumed, {})
    )

    key = citations.normalize_url(URL)
    assert resumed[key] == TEXT
    assert files[key].startswith(".sources/")
    report = (
        f"See [connection.py]({URL}#L2-L3):\n"
        "```python\n"
        "async def _keepalive_loop(self):\n"
        "    await self.ping()\n"
        "```\n"
    )
    problems = citations.verify_citations(report, resumed, require_citations=True)
    assert not [p for p in problems if p.kind == "unsourced_code"]


def test_calibre_fetch_text_is_persisted_as_raw_book_text(fake_workspace):
    exec_data = {
        "status": "SUCCESS",
        "message": "Read Wild at Heart by John Eldredge (10 characters):\n\nChapter one.",
        "detail": {
            "book_id": 617,
            "title": "Wild at Heart",
            "chapter": {"number": 1, "part": 1},
        },
    }
    sources: dict[str, str] = {}
    records: list[dict] = []
    agent_loop.record_calibre_fetch_text(
        exec_data,
        "CalibreRequest",
        {"action": "fetch_text", "book_id": 617, "chapter": 1},
        sources,
        persisted=records,
    )
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    key = next(k for k in sources if k.startswith("calibre://book/617"))
    assert sources[key] == "Chapter one."
    path = records[0]["source"]
    assert citations.normalize_url(path) == key
    assert fake_workspace[source_store.source_path(key)] == "Chapter one."


def test_sources_are_excluded_from_deliverables_lint_and_git():
    entries = [
        {"path": ".sources/abc-connection.py.txt"},
        {"path": "report.md"},
        ".sources/def-book.txt",
    ]
    assert agent_loop.deliverable_entries(entries) == [{"path": "report.md"}]

    from services.execution.handlers.workspace import handle_workspace_lint

    lint_source = inspect.getsource(handle_workspace_lint)
    assert ".sources/" in lint_source and "lint_skipped" in lint_source
    from services.execution.handlers.workspace import handle_workspace_search

    # An explicit .sources search must bypass the .gitignore that hides it.
    assert "--no-ignore" in inspect.getsource(handle_workspace_search)
    assert ".sources/" in DEFAULT_GITIGNORE


def test_skips_persistence_without_a_workspace():
    _sources, _payload, records = _web_fetch()
    assert asyncio.run(agent_loop.persist_source_records(None, records, {})) == {}
    assert source_store.is_source_path(".sources/index.json")
    assert not source_store.is_source_path("reports/sendspin.md")


def test_no_root_gitignore_until_the_workspace_is_a_repo(fake_workspace):
    _sources, _payload, records = _web_fetch()
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))
    # A plain workspace must not gain a deliverable .gitignore; the nested
    # .sources/.gitignore already hides the evidence if a repo appears later.
    assert ".gitignore" not in fake_workspace
    assert fake_workspace[source_store.GITIGNORE_PATH] == "*\n"
