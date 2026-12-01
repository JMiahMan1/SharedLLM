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
    assert record["complete"] is True
    assert record["full_chars"] == len(TEXT)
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


def test_two_sources_persisted_sequentially(fake_workspace):
    """GAP 3 regression: the index must keep every fetched source, not just the last one."""
    url_a = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py"
    url_b = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/client.py"
    text_a = "class Connection:\n    async def _keepalive_loop(self):\n        await self.ping()\n"
    text_b = "class Client:\n    async def send(self):\n        return 'ok'\n"

    records_a: list[dict] = []
    sources_a: dict[str, str] = {}
    agent_loop.record_fetched_sources(
        {"status": "SUCCESS", "detail": {"content": text_a, "resolved_url": url_a}},
        "WebReadRequest",
        {"url": url_a},
        sources_a,
        persisted=records_a,
    )
    files_a = asyncio.run(agent_loop.persist_source_records("ws-1", records_a, {}))
    assert len(files_a) == 1

    records_b: list[dict] = []
    sources_b: dict[str, str] = {}
    agent_loop.record_fetched_sources(
        {"status": "SUCCESS", "detail": {"content": text_b, "resolved_url": url_b}},
        "WebReadRequest",
        {"url": url_b},
        sources_b,
        persisted=records_b,
    )
    files_b = asyncio.run(agent_loop.persist_source_records("ws-1", records_b, {}))
    assert len(files_b) == 1

    index = json.loads(fake_workspace[source_store.INDEX_PATH])
    assert len(index["sources"]) == 2
    key_a = citations.normalize_url(url_a)
    key_b = citations.normalize_url(url_b)
    assert key_a in index["sources"]
    assert key_b in index["sources"]
    assert fake_workspace[index["sources"][key_a]["file"]] == text_a
    assert fake_workspace[index["sources"][key_b]["file"]] == text_b


def test_truncated_content_persisted_full_not_capped(fake_workspace):
    """GAP 4 regression: model-visible content is capped but the persisted file is full."""
    url = "https://example.test/long.txt"
    long_text = f"line {0}\n"
    for i in range(1, 2000):
        long_text += f"line {i}\n"
    # WEB_READ_MAX_CHARS is 15000; 2000 lines at ~8 chars each ≈ 16400 chars -> truncated.

    records: list[dict] = []
    sources: dict[str, str] = {}
    agent_loop.record_fetched_sources(
        {
            "status": "SUCCESS",
            "detail": {
                "content": long_text[:15000] + "\n\n... (Content truncated due to size) ...",
                "full_content": long_text,
                "resolved_url": url,
            },
        },
        "WebReadRequest",
        {"url": url},
        sources,
        persisted=records,
    )
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    key = citations.normalize_url(url)
    index = json.loads(fake_workspace[source_store.INDEX_PATH])
    record = index["sources"][key]
    assert fake_workspace[record["file"]] == long_text
    assert len(fake_workspace[record["file"]]) > 15000
    assert sources[key] == long_text
    # The full bytes were saved, so the index says this source is complete.
    assert record["complete"] is True
    assert record["full_chars"] == len(long_text)


def test_truncated_fetch_without_full_content_is_indexed_incomplete(fake_workspace):
    """Only a capped slice was available: the index must say so for every reader."""
    url = "https://example.org/capped.txt"
    capped = "first page only\n"
    records: list[dict] = []
    agent_loop.record_fetched_sources(
        {
            "status": "SUCCESS",
            "detail": {
                "content": capped,
                "truncated": True,
                "full_chars": 50_000,
                "resolved_url": url,
            },
        },
        "WebReadRequest",
        {"url": url},
        {},
        persisted=records,
    )
    assert records[0]["complete"] is False
    assert records[0]["full_chars"] == 50_000
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    key = citations.normalize_url(url)
    record = json.loads(fake_workspace[source_store.INDEX_PATH])["sources"][key]
    assert record["complete"] is False
    assert record["full_chars"] == 50_000
    assert record["chars"] == len(capped)
    assert fake_workspace[record["file"]] == capped


def test_truncated_fetch_without_reported_size_has_null_full_chars(fake_workspace):
    url = "https://example.org/capped-unknown-size.txt"
    records: list[dict] = []
    agent_loop.record_fetched_sources(
        {
            "status": "SUCCESS",
            "detail": {"content": "cut", "truncated": True, "resolved_url": url},
        },
        "WebReadRequest",
        {"url": url},
        {},
        persisted=records,
    )
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))

    key = citations.normalize_url(url)
    record = json.loads(fake_workspace[source_store.INDEX_PATH])["sources"][key]
    assert record["complete"] is False
    assert record["full_chars"] is None


def test_no_root_gitignore_until_the_workspace_is_a_repo(fake_workspace):
    _sources, _payload, records = _web_fetch()
    asyncio.run(agent_loop.persist_source_records("ws-1", records, {}))
    # A plain workspace must not gain a deliverable .gitignore; the nested
    # .sources/.gitignore already hides the evidence if a repo appears later.
    assert ".gitignore" not in fake_workspace
    assert fake_workspace[source_store.GITIGNORE_PATH] == "*\n"
