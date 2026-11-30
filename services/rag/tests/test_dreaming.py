"""Tests for the RAG dreaming mode (lesson consolidation)."""

import json

import pytest

from services.rag import db
from services.rag import main as rag_main
from services.rag.schemas import IngestRequest
from services.rag.store import NumpyVecAdapter

DIM = 8


def _install_fakes(tmp_path):
    conn = db.get_db_connection(str(tmp_path / "rag.db"))
    db.init_schema(conn, DIM)
    rag_main.conn = conn
    rag_main.adapter = NumpyVecAdapter(conn)
    rag_main.embedder = object()

    def fake_embed(texts):
        out = []
        for text in texts:
            v = [0.0] * DIM
            for i, ch in enumerate(text):
                v[i % DIM] += ord(ch)
            out.append(v)
        return out

    rag_main.embed = fake_embed
    rag_main.EMBEDDING_DIM = DIM
    return conn


def _lesson_content(rule: str, summary: str = "default summary") -> str:
    return json.dumps(
        {
            "id": "x",
            "topic": "topic",
            "rule": rule,
            "root_cause": "rc",
            "outcome": "success",
            "confidence": 0.5,
            "tags": ["test"],
            "summary": summary,
        },
        ensure_ascii=False,
    )


async def _ingest(rule: str, summary: str, lesson_id: str, confidence: float = 0.5) -> str:
    req = IngestRequest(
        user_id="default",
        content=_lesson_content(rule, summary),
        collection_name="system_learnings",
        metadata={
            "topic": "Raven lesson: test",
            "rule": rule,
            "root_cause": "rc",
            "outcome": "success",
            "confidence": confidence,
            "tags": ["test"],
            "type": "learning",
            "id": lesson_id,
        },
    )
    resp = await rag_main.ingest(req)
    assert resp["id"] == lesson_id
    return resp["id"]


async def _learnings() -> list[dict]:
    return (await rag_main.list_learnings())["items"]


@pytest.mark.asyncio
async def test_dream_merges_same_rule_lessons(tmp_path):
    _install_fakes(tmp_path)
    low = await _ingest("Always verify with tests", "low-confidence version", "lesson-low", 0.6)
    high = await _ingest("Always verify with tests", "high-confidence version", "lesson-high", 0.95)
    other = await _ingest("Different rule entirely", "untouched", "lesson-other", 0.8)

    report = await rag_main.dream_learnings()

    assert report["status"] == "SUCCESS"
    assert report["reviewed"] == 3
    # The 0.95-confidence lesson survives; the 0.6 one is merged away.
    assert list(report["merged"].keys()) == [high]
    assert report["merged"][high] == [low]

    items = await _learnings()
    ids = {i["id"] for i in items}
    assert ids == {high, other}
    survivor = next(i for i in items if i["id"] == high)
    assert survivor["supersedes"] == [low]
    assert survivor["metadata"]["supersedes"] == [low]


@pytest.mark.asyncio
async def test_dream_compacts_oversized_lessons(tmp_path):
    _install_fakes(tmp_path)
    big = await _ingest("Keep lessons short", "A" * 900, "lesson-big", 0.7)

    report = await rag_main.dream_learnings(compact_at=600, summary_len=400)

    assert report["status"] == "SUCCESS"
    assert report["compacted"] == [big]
    items = await _learnings()
    content = items[0]["content"]
    assert len(content) <= 700
    assert len(json.loads(content)["summary"]) == 400


@pytest.mark.asyncio
async def test_dream_flags_superseded_lessons_for_review_instead_of_deleting(tmp_path):
    conn = _install_fakes(tmp_path)
    keep = await _ingest("Use the current approach", "keeper", "lesson-keep", 0.9)
    old = await _ingest("Old approach superseded", "old version", "lesson-old", 0.5)
    # Make lesson-old superseded by lesson-keep.
    conn.execute(
        "UPDATE rag_items SET supersedes = ? WHERE id = ?",
        [json.dumps([old]), keep],
    )
    conn.commit()

    report = await rag_main.dream_learnings()

    assert report["status"] == "SUCCESS"
    assert report["flagged_for_review"] == [old]
    items = await _learnings()
    # Nothing was deleted: the superseded row survives, flagged for a person.
    assert {i["id"] for i in items} == {keep, old}
    stale = next(i for i in items if i["id"] == old)
    assert stale["metadata"]["status"] == "review"
    assert keep in stale["metadata"]["review_reason"]


@pytest.mark.asyncio
async def test_dream_makes_no_web_request(tmp_path, monkeypatch):
    _install_fakes(tmp_path)

    def explode(*args, **kwargs):
        raise AssertionError("dreaming must not send lesson text to the network")

    monkeypatch.setattr(rag_main.urllib.request, "urlopen", explode)
    await _ingest("Keep household data at home", "local only", "lesson-local", 0.8)

    report = await rag_main.dream_learnings()

    assert report["status"] == "SUCCESS"
    lesson = (await _learnings())[0]
    assert "web_context" not in lesson["metadata"]


@pytest.mark.asyncio
async def test_dream_sums_usage_and_applied_counts(tmp_path):
    conn = _install_fakes(tmp_path)
    low = await _ingest("Counts accumulate", "first", "lesson-low", 0.6)
    high = await _ingest("Counts accumulate", "second", "lesson-high", 0.9)
    conn.execute(
        "UPDATE rag_items SET usage_count = 5, applied_count = 2 WHERE id = ?", [low]
    )
    conn.execute(
        "UPDATE rag_items SET usage_count = 3, applied_count = 1 WHERE id = ?", [high]
    )
    conn.commit()

    await rag_main.dream_learnings()

    # Priority scoring favors higher applied+usage (RSI self-improvement signal)
    # over raw confidence: lesson-low has more reuse evidence.
    survivor = next(i for i in await _learnings() if i["id"] == low)
    assert survivor["usage_count"] == 8
    assert survivor["applied_count"] == 3


@pytest.mark.asyncio
async def test_dream_keeps_unrelated_lessons(tmp_path):
    _install_fakes(tmp_path)
    await _ingest("Rule one", "a", "lesson-a", 0.5)
    await _ingest("Rule two", "b", "lesson-b", 0.5)

    report = await rag_main.dream_learnings()

    assert report["compacted"] == []
    assert report["merged"] == {}
    assert report["flagged_for_review"] == []
    assert report["kept"] == 2
