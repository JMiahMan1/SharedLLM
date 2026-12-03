"""Tests for Raven Bible/Calibre/RAG fixes.

Covers ContextSearchRequest user_id injection, Bible/Calibre source recording,
and bible:// and calibre:// citation acceptance.
"""

from __future__ import annotations

import pytest

from services.gateway import citations
from services.gateway.agent_loop import (
    record_bible_source,
    record_calibre_fetch_text,
    source_reuse_result,
)


class _FakeResp:
    status = 200

    async def json(self, content_type=None):
        return {"status": "SUCCESS", "message": "ok", "detail": {"hits": []}}

    async def text(self):
        return '{"status":"SUCCESS"}'


class _FakeClient:
    def __init__(self):
        self.calls = []

    async def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return _FakeResp()


class _FakeCtx:
    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_execute_read_only_group_injects_user_and_defaults_for_context_search(monkeypatch):
    from services.gateway import agent_loop
    from services.gateway.config import RAG_SEARCH_MIN_SIMILARITY
    from services.gateway.tool_registry import (
        KNOWLEDGE_SEARCH_DEFAULT_K,
        KNOWLEDGE_SEARCH_MAX_K,
    )

    client = _FakeClient()
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeCtx(client))

    call = {
        "@type": "ContextSearchRequest",
        "action": "ContextSearchRequest",
        "query": "joy advent",
        "collection_name": "calibre_files",
    }
    result = await agent_loop._execute_read_only_group(
        [call],
        user_context={"user": "alice"},
        workspace_id=None,
    )

    assert result["status"] == "SUCCESS"
    assert len(client.calls) == 1
    sent = client.calls[0]
    assert sent["url"].endswith("/rag/search")
    body = sent["json"]
    assert body["user_id"] == "alice"
    assert body["k"] == KNOWLEDGE_SEARCH_DEFAULT_K
    assert body["k"] <= KNOWLEDGE_SEARCH_MAX_K
    assert body["min_similarity"] == RAG_SEARCH_MIN_SIMILARITY
    assert body["query"] == "joy advent"
    assert body["collection_name"] == "calibre_files"


@pytest.mark.asyncio
async def test_execute_read_only_group_rag_defaults_preserve_explicit_values(monkeypatch):
    from services.gateway import agent_loop

    client = _FakeClient()
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeCtx(client))

    call = {
        "action": "RagSearchRequest",
        "payload": {
            "query": "test",
            "user_id": "explicit-user",
            "k": 3,
            "min_similarity": 0.42,
        },
    }
    result = await agent_loop._execute_read_only_group(
        [call],
        user_context={"user": "alice"},
        workspace_id=None,
    )

    assert result["status"] == "SUCCESS"
    body = client.calls[0]["json"]
    assert body["user_id"] == "explicit-user"
    assert body["k"] == 3
    assert body["min_similarity"] == 0.42


def _bible_exec(message="In the beginning", **detail):
    return {"status": "SUCCESS", "message": message, "detail": detail}


def test_record_bible_source_read_stores_deterministic_key():
    sources: dict[str, str] = {}
    persisted: list[dict] = []
    record_bible_source(
        _bible_exec(version="NKJV", ref="Isaiah 9:2-3"),
        "biblerequest",
        {"action": "read", "ref": "Isaiah 9:2-3", "version": "NKJV"},
        sources,
        persisted=persisted,
    )
    key = citations.normalize_url("bible://nkjv/isaiah-9-2-3")
    assert key in sources
    assert sources[key] == "In the beginning"
    assert persisted and persisted[0]["source"] == key


def test_record_bible_source_study_notes_votd_search():
    sources: dict[str, str] = {}

    record_bible_source(
        _bible_exec("Study note text", edition="SCOFIELD", ref="John 3:16"),
        "biblerequest",
        {"action": "study_notes", "edition": "SCOFIELD", "ref": "John 3:16"},
        sources,
    )
    assert citations.normalize_url("bible://study-notes/scofield/john-3-16") in sources

    record_bible_source(
        _bible_exec("VOTD text", version="NKJV", day="2026-12-01"),
        "biblerequest",
        {"action": "votd", "version": "NKJV", "day": "2026-12-01"},
        sources,
    )
    assert citations.normalize_url("bible://votd/nkjv/2026-12-01") in sources

    record_bible_source(
        _bible_exec("Search text", version="NKJV", q="light"),
        "biblerequest",
        {"action": "search", "version": "NKJV", "q": "light"},
        sources,
    )
    assert citations.normalize_url("bible://search/nkjv/light") in sources


def test_record_bible_source_handles_promoted_sub_action():
    sources: dict[str, str] = {}
    record_bible_source(
        _bible_exec("Promoted read", version="NKJV", ref="Psalm 23:1"),
        "biblerequest",
        {"action": "BibleRequest", "sub_action": "read", "ref": "Psalm 23:1", "version": "NKJV"},
        sources,
    )
    assert citations.normalize_url("bible://nkjv/psalm-23-1") in sources


def test_record_bible_source_no_version_uses_default_not_named_translation():
    sources: dict[str, str] = {}
    record_bible_source(
        _bible_exec(ref="John 3:16"),
        "biblerequest",
        {"action": "read", "ref": "John 3:16"},
        sources,
    )
    default_key = citations.normalize_url("bible://default/john-3-16")
    assert default_key in sources
    assert citations.normalize_url("bible://nkjv/john-3-16") not in sources
    assert citations.normalize_url("bible://kjv/john-3-16") not in sources


def test_record_bible_source_default_not_reused_for_named_version():
    sources: dict[str, str] = {}
    record_bible_source(
        _bible_exec(ref="John 3:16"),
        "biblerequest",
        {"action": "read", "ref": "John 3:16"},
        sources,
    )
    named = source_reuse_result(
        "biblerequest",
        {"action": "read", "ref": "John 3:16", "version": "kjv"},
        sources,
    )
    assert named is None
    default = source_reuse_result(
        "biblerequest",
        {"action": "read", "ref": "John 3:16"},
        sources,
    )
    assert default is not None
    assert default["detail"]["reused_source"] is True


def test_record_bible_source_reply_version_cached_under_that_version():
    sources: dict[str, str] = {}
    record_bible_source(
        _bible_exec(version="ESV", ref="John 3:16"),
        "biblerequest",
        {"action": "read", "ref": "John 3:16"},
        sources,
    )
    assert citations.normalize_url("bible://esv/john-3-16") in sources
    assert citations.normalize_url("bible://default/john-3-16") not in sources


def test_record_calibre_fetch_text_handles_promoted_sub_action():
    sources: dict[str, str] = {}
    persisted: list[dict] = []
    exec_data = {
        "status": "SUCCESS",
        "message": "Book Title:\n\nChapter text here",
        "detail": {"book_id": 42, "chapter": {"number": 1}, "title": "Book Title"},
    }
    record_calibre_fetch_text(
        exec_data,
        "calibrerequest",
        {"action": "CalibreRequest", "sub_action": "fetch_text", "book_id": 42, "chapter": 1},
        sources,
        persisted=persisted,
    )
    key = citations.normalize_url("calibre://book/42/chapter/1/part/1")
    assert key in sources
    assert sources[key] == "Chapter text here"
    assert persisted and persisted[0]["source"] == key


def test_verify_citations_accepts_bible_and_calibre_urls_when_recorded():
    sources: dict[str, str] = {}
    citations.record_source(sources, "bible://nkjv/isaiah-9-2-3", "The people who walked in darkness")
    citations.record_source(sources, "calibre://book/42/chapter/1/part/1", "Chapter one text")
    report = (
        "## Scripture\n\n"
        "Isaiah says the people saw light (bible://nkjv/isaiah-9-2-3).\n\n"
        "## Commentary\n\n"
        "The commentary discusses this (calibre://book/42/chapter/1/part/1).\n"
    )
    problems = citations.verify_citations(report, sources, require_citations=True)
    kinds = {p.kind for p in problems}
    assert "unfetched_url" not in kinds
    assert "uncited_section" not in kinds


def test_verify_citations_rejects_unfetched_bible_and_calibre_urls():
    report = (
        "## Scripture\n\n"
        "See bible://nkjv/john-3-16 for the verse.\n\n"
        "## Commentary\n\n"
        "See calibre://book/99/chapter/2/part/1 for context.\n"
    )
    problems = citations.verify_citations(report, {}, require_citations=True)
    unfetched = [p for p in problems if p.kind == "unfetched_url"]
    messages = " ".join(p.message for p in unfetched)
    assert "bible://nkjv/john-3-16" in messages
    assert "calibre://book/99/chapter/2/part/1" in messages


def test_verify_citations_accepts_natural_scripture_refs_for_fetched_bible_source():
    sources: dict[str, str] = {}
    citations.record_source(sources, "bible://nkjv/Isaiah 9:2-3", "The people who walked in darkness")

    report = (
        "## Scripture\n\n"
        "The prophecy points to hope (Isaiah 9:2-3, NKJV).\n"
    )
    problems = citations.verify_citations(report, sources, require_citations=True)
    assert not [p for p in problems if p.kind == "uncited_section"]

    report_single = (
        "## Scripture\n\n"
        "The prophecy points to hope (Isaiah 9:2, NKJV).\n"
    )
    problems_single = citations.verify_citations(report_single, sources, require_citations=True)
    assert not [p for p in problems_single if p.kind == "uncited_section"]

    report_unfetched = (
        "## Scripture\n\n"
        "Another passage says something (John 3:16, NKJV).\n"
    )
    problems_unfetched = citations.verify_citations(report_unfetched, sources, require_citations=True)
    assert any(p.kind == "uncited_section" for p in problems_unfetched)
