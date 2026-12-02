"""Evidence gate for Raven lessons.

A new reflection ("learning") lesson is written with an explicit ``candidate``
status and goes live (``active``) only when a second DISTINCT mission shows the
same gap. A legacy reflection with no status stays ``active`` until the
operator's migration flips it. Retrieval serves ``active`` lessons only;
outcome scoring flags lessons that keep showing up in failed missions; the
migration backfills the store idempotently.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest
from fastapi import HTTPException

from services.rag import db
from services.rag import main as rag_main
from services.rag.lesson_evidence import (
    LESSON_ACTIVE,
    LESSON_CANDIDATE,
    LESSON_REJECTED,
    LESSON_REVIEW,
    clean_evidence,
    evidence_confidence,
    lesson_status,
    normalized_gap_key,
)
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
        for t in texts:
            v = np.zeros(DIM, dtype=np.float32)
            for i, ch in enumerate(t):
                v[i % DIM] += ord(ch)
            out.append(v.tolist())
        return out

    rag_main.embed = fake_embed
    rag_main.EMBEDDING_DIM = DIM
    return conn


def _reflection(user_id, content, mission_id, gap_key, rule="Do the thing.", topic="t"):
    return {
        "topic": topic,
        "rule": rule,
        "root_cause": "because",
        "outcome": "success",
        "confidence": 0.8,
        "tags": ["raven"],
        "type": "learning",
        "mission_id": mission_id,
        "mission_evidence": [{"mission_id": mission_id, "quotes": ["a verbatim action log line"]}],
        "gap_key": gap_key,
    }


async def _ingest(user_id, content, mission_id, gap_key, rule="Do the thing.", topic="t"):
    resp = await rag_main.ingest(
        IngestRequest(
            user_id=user_id,
            content=content,
            collection_name="system_learnings",
            metadata=_reflection(user_id, content, mission_id, gap_key, rule, topic),
        )
    )
    assert resp["status"] == "SUCCESS", resp
    return resp["id"]


async def _items(user_id, **filters):
    return (await rag_main.list_learnings(user_id, **filters)).get("items", [])


# --------------------------------------------------------------------------- #
# 1. A reflection on one mission is a candidate and is not retrieved.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_candidate_on_one_mission_is_not_retrieved(tmp_path):
    conn = _install_fakes(tmp_path)
    lid = await _ingest("default", "reset the router before re-pairing", "mission-1", "gap-router")

    items = await _items("default")
    assert len(items) == 1
    assert items[0]["id"] == lid
    assert items[0]["status"] == LESSON_CANDIDATE
    assert items[0]["evidence"][0]["mission_id"] == "mission-1"

    # The status is stored explicitly, so a reader cannot mistake this for a
    # legacy reflection that predates the gate.
    stored = json.loads(
        conn.execute("SELECT metadata FROM rag_items WHERE id = ?", [lid]).fetchone()["metadata"]
    )
    assert stored["status"] == LESSON_CANDIDATE

    # Retrieval (both paths) serves active lessons only.
    assert lid not in rag_main._active_lesson_ids("default")
    vec = rag_main.embed(["reset the router"])[0]
    hits = rag_main._hybrid_search("system_learnings", "default", "reset the router", vec, 10, 0.5, True)
    assert lid not in {h.id for h in hits}


# --------------------------------------------------------------------------- #
# 1b. A legacy reflection written before the gate has no status: it stays live.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_legacy_reflection_without_status_is_still_retrieved(tmp_path):
    conn = _install_fakes(tmp_path)
    lid = "lesson-legacy"
    content = json.dumps({"id": lid, "rule": "reboot the hub after a firmware update"})
    now = int(time.time())
    rag_main._add_item(
        "system_learnings",
        lid,
        "default",
        content,
        {
            "id": lid,
            "topic": "legacy",
            "rule": "reboot the hub after a firmware update",
            "type": "learning",
            "tags": ["raven"],
        },
        now,
        "2026-01-01T00:00:00Z",
    )
    conn.commit()

    item = (await _items("default"))[0]
    assert item["status"] == LESSON_ACTIVE
    assert lid in rag_main._active_lesson_ids("default")

    vec = rag_main.embed(["reboot the hub"])[0]
    hits = rag_main._hybrid_search("system_learnings", "default", "reboot the hub", vec, 10, 0.5, True)
    assert lid in {h.metadata.get("id") for h in hits}


# --------------------------------------------------------------------------- #
# 1c. The gateway renderer applies the same rule: no status means live.
# --------------------------------------------------------------------------- #
def test_gateway_renderer_keeps_legacy_reflection_without_status():
    from services.gateway.lesson_evidence import render_lesson_hit

    legacy = {
        "id": "lesson-legacy",
        "content": json.dumps({"id": "lesson-legacy", "rule": "reboot the hub"}),
        "metadata": {"type": "learning"},
    }
    assert "reboot the hub" in render_lesson_hit(legacy)

    gated = {
        "id": "lesson-gated",
        "content": json.dumps({"id": "lesson-gated", "rule": "reboot the hub"}),
        "metadata": {"type": "learning", "status": LESSON_CANDIDATE},
    }
    assert render_lesson_hit(gated) == ""


# --------------------------------------------------------------------------- #
# 2. Promotion needs a second DISTINCT mission; the same mission twice does not.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_promotion_requires_a_second_distinct_mission(tmp_path):
    _install_fakes(tmp_path)
    await _ingest("default", "reset the router before re-pairing", "mission-a", "gap-router")
    assert (await _items("default"))[0]["status"] == LESSON_CANDIDATE

    # Same mission twice: still one distinct mission -> still a candidate.
    await _ingest("default", "reset the router before re-pairing", "mission-a", "gap-router")
    assert (await _items("default"))[0]["status"] == LESSON_CANDIDATE

    # A second distinct mission with the same gap -> promoted to active.
    await _ingest("default", "reset the router before re-pairing", "mission-b", "gap-router")
    item = (await _items("default"))[0]
    assert item["status"] == LESSON_ACTIVE
    assert len(item["evidence"]) == 2  # evidence lists merge, one entry per mission


# --------------------------------------------------------------------------- #
# 3. Manual promote / reject via the admin status endpoint.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_manual_promote_and_reject(tmp_path):
    _install_fakes(tmp_path)
    lid = await _ingest("default", "content", "mission-1", "gap-m")
    assert (await _items("default"))[0]["status"] == LESSON_CANDIDATE

    promoted = await rag_main.set_learning_status(lid, {"status": "active"})
    assert promoted["status"] == "SUCCESS"
    assert promoted["lesson_status"] == LESSON_ACTIVE
    assert (await _items("default"))[0]["status"] == LESSON_ACTIVE

    rejected = await rag_main.set_learning_status(lid, {"status": "rejected"})
    assert rejected["lesson_status"] == LESSON_REJECTED
    assert (await _items("default"))[0]["status"] == LESSON_REJECTED

    with pytest.raises(HTTPException) as exc:
        await rag_main.set_learning_status(lid, {"status": "bogus"})
    assert exc.value.status_code == 422


# --------------------------------------------------------------------------- #
# 4. Retrieval excludes candidate and review lessons.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_retrieval_excludes_candidate_and_review(tmp_path):
    _install_fakes(tmp_path)
    active_id = await _ingest("default", "power cycle the hub to clear the radio fault", "m1", "gap-active")
    await _ingest("default", "power cycle the hub to clear the radio fault", "m2", "gap-active")
    assert (await _items("default"))[0]["status"] == LESSON_ACTIVE

    cand_id = await _ingest("default", "unrelated candidate content", "m3", "gap-cand")
    await rag_main.set_learning_status(cand_id, {"status": "review"})

    vec = rag_main.embed(["power cycle the hub"])[0]
    hits = rag_main._hybrid_search("system_learnings", "default", "power cycle the hub", vec, 10, 0.5, True)
    ids = {h.metadata.get("id") for h in hits}
    assert active_id in ids
    assert cand_id not in ids


# --------------------------------------------------------------------------- #
# 5. Outcome counters and the review flag.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_outcome_counters_and_review_flag(tmp_path):
    _install_fakes(tmp_path)
    lid = await _ingest("default", "content", "m1", "gap-o")
    await rag_main.set_learning_status(lid, {"status": "active"})

    # A completed mission bumps the completed counter.
    await rag_main.record_lesson_injections(
        {"mission_id": "ok-1", "user_id": "default", "lesson_ids": [lid]}
    )
    await rag_main.record_lesson_outcome(
        {"mission_id": "ok-1", "user_id": "default", "status": "completed"}
    )
    # Three failed missions -> injected 4 times, 3 failures, rate 0.75 > 0.6.
    for i in range(3):
        await rag_main.record_lesson_injections(
            {"mission_id": f"fail-{i}", "user_id": "default", "lesson_ids": [lid]}
        )
        await rag_main.record_lesson_outcome(
            {"mission_id": f"fail-{i}", "user_id": "default", "status": "failed"}
        )

    item = (await _items("default"))[0]
    assert item["injected_count"] == 4
    assert item["injected_in_failed"] == 3
    assert item["injected_in_completed"] == 1
    # 3 failed missions, failure rate 0.75 > 0.6 -> flagged for review.
    assert item["status"] == LESSON_REVIEW


@pytest.mark.asyncio
async def test_outcome_does_not_count_once_a_lesson_is_reviewed(tmp_path):
    _install_fakes(tmp_path)
    lid = await _ingest("default", "content", "m1", "gap-o")
    await rag_main.set_learning_status(lid, {"status": "active"})
    for i in range(3):
        await rag_main.record_lesson_injections(
            {"mission_id": f"fail-{i}", "user_id": "default", "lesson_ids": [lid]}
        )
        await rag_main.record_lesson_outcome(
            {"mission_id": f"fail-{i}", "user_id": "default", "status": "failed"}
        )
    assert (await _items("default"))[0]["status"] == LESSON_REVIEW
    # Reviewed lessons are not re-counted on later injections.
    await rag_main.record_lesson_injections(
        {"mission_id": "later", "user_id": "default", "lesson_ids": [lid]}
    )
    assert (await _items("default"))[0]["injected_count"] == 3


# --------------------------------------------------------------------------- #
# 6. Failure (non-reflection) lessons are unaffected by the gate.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_failure_lessons_unaffected_by_gate(tmp_path):
    _install_fakes(tmp_path)
    resp = await rag_main.ingest(
        IngestRequest(
            user_id="default",
            content="db timeout on retry",
            collection_name="system_learnings",
            metadata={"topic": "db", "rule": "retry on timeout", "type": "avoid", "tags": ["failure"]},
        )
    )
    assert resp["status"] == "SUCCESS"
    item = (await _items("default"))[0]
    assert item["status"] == LESSON_ACTIVE
    # It stays active no matter how many missions reference it.
    await rag_main.set_learning_status(resp["id"], {"status": "active"})
    assert (await _items("default"))[0]["status"] == LESSON_ACTIVE


# --------------------------------------------------------------------------- #
# 7. Migration: dry-run prints counts only; --apply is idempotent.
# --------------------------------------------------------------------------- #
def _load_migrate() -> ModuleType:
    script = Path(__file__).resolve().parents[3] / "scripts" / "lessons_evidence_migrate.py"
    spec = importlib.util.spec_from_file_location("lessons_evidence_migrate_mod", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _seed_rows(conn):
    now = "2026-01-01T00:00:00Z"

    def insert(doc_id, content, metadata):
        conn.execute(
            "INSERT INTO rag_items(id, user_id, content, metadata, indexed_at, created_at, usage_count, applied_count, collection_name) "
            "VALUES(?, ?, ?, ?, ?, ?, 0, 0, 'system_learnings')",
            [doc_id, "default", content, json.dumps(metadata), now, now],
        )

    # Two single-mission reflections sharing a gap: exact duplicates.
    base = {"topic": "t", "type": "learning", "mission_id": "m1",
            "mission_evidence": [{"mission_id": "m1", "quotes": ["q"]}], "gap_key": "gap-dup"}
    insert("lesson-1", "rule a", dict(base, rule="rule a"))
    insert("lesson-2", "rule a", dict(base, rule="rule a"))
    # A legacy reflection already backed by two distinct missions: stays live.
    insert("lesson-5", "rule two", {
        "topic": "t", "rule": "rule two", "type": "learning", "gap_key": "gap-two",
        "mission_evidence": [
            {"mission_id": "m1", "quotes": ["q1"]},
            {"mission_id": "m2", "quotes": ["q2"]},
        ],
    })
    # A protocol lesson and a failure lesson: untouched by the gate.
    insert("lesson-3", "rule proto", {"topic": "t", "rule": "rule proto", "type": "learning", "tags": ["protocol"]})
    insert("lesson-4", "rule fail", {"topic": "t", "rule": "rule fail", "type": "failure"})
    conn.commit()


def _metadata_by_id(conn) -> dict[str, dict]:
    return {
        row["id"]: json.loads(row["metadata"])
        for row in conn.execute(
            "SELECT id, metadata FROM rag_items WHERE collection_name = 'system_learnings'"
        )
    }


def test_migration_dry_run_prints_counts_only_and_is_idempotent(tmp_path):
    migrate = _load_migrate().migrate
    conn = db.get_db_connection(str(tmp_path / "rag.db"))
    db.init_schema(conn, DIM)
    _seed_rows(conn)
    before = conn.execute("SELECT COUNT(*) FROM rag_items WHERE collection_name='system_learnings'").fetchone()[0]

    # Dry run: reports the count it would flip, changes nothing in the database.
    counts = migrate(conn, apply=False)
    assert counts["examined"] == 5
    assert counts["candidates"] == 1  # the duplicate pair, one distinct mission
    assert counts["active"] == 3  # two-mission legacy + protocol + failure
    assert conn.execute("SELECT COUNT(*) FROM rag_items WHERE collection_name='system_learnings'").fetchone()[0] == before
    # Nothing was written: the legacy rows still have no explicit status.
    dry = _metadata_by_id(conn)
    assert "status" not in dry["lesson-1"]
    assert "status" not in dry["lesson-5"]

    # Apply: duplicate reflections collapse, single-mission legacy reflections
    # become candidates, two-mission and non-reflection lessons stay active.
    counts = migrate(conn, apply=True)
    assert counts["changed"] > 0
    after = conn.execute("SELECT COUNT(*) FROM rag_items WHERE collection_name='system_learnings'").fetchone()[0]
    assert after < before  # duplicates collapsed
    applied = _metadata_by_id(conn)
    assert applied["lesson-1"]["status"] == LESSON_CANDIDATE
    assert applied["lesson-5"]["status"] == LESSON_ACTIVE
    # Protocol and failure lessons keep no explicit status and read as active.
    assert "status" not in applied["lesson-3"]
    assert "status" not in applied["lesson-4"]
    assert lesson_status(applied["lesson-3"]) == LESSON_ACTIVE
    assert lesson_status(applied["lesson-4"]) == LESSON_ACTIVE

    # Idempotent: a second apply changes nothing.
    counts_again = migrate(conn, apply=True)
    assert counts_again["changed"] == 0
    assert conn.execute("SELECT COUNT(*) FROM rag_items WHERE collection_name='system_learnings'").fetchone()[0] == after
    assert _metadata_by_id(conn) == applied


# --------------------------------------------------------------------------- #
# 8. Quotes are scrubbed and bounded before they leave the gateway.
# --------------------------------------------------------------------------- #
def test_quotes_are_scrubbed_and_bounded():
    from services.gateway.lesson_evidence import mission_evidence

    action_log = [
        "Step 1: call shelly at jeremiah@sumemail.com -> ok",
        "Step 2: write /home/jeremiah/.env -> failed",
        "Step 3: retry the same call -> ok",
        "Step 4: another line",
        "Step 5: yet another line",
    ]
    got = mission_evidence(action_log, "mission-1", names=("jeremiah", "shelly"))
    assert got == [{"mission_id": "mission-1", "quotes": got[0]["quotes"]}]
    quotes = got[0]["quotes"]
    assert len(quotes) <= 3  # capped at 3 per mission
    assert all(len(q) <= 300 for q in quotes)  # capped at 300 chars each
    assert all("jeremiah" not in q and "shelly" not in q for q in quotes)
    assert all("sumemail" not in q for q in quotes)

    # Empty mission id yields no evidence.
    assert mission_evidence(action_log, None) == []


# --------------------------------------------------------------------------- #
# Helper-level behaviour of the evidence gate.
# --------------------------------------------------------------------------- #
def test_clean_evidence_bounds_and_dedupes_by_mission():
    entries = [
        {"mission_id": "m1", "quotes": ["a", "a", "b"]},
        {"mission_id": "m1", "quotes": ["c"]},
        {"mission_id": "m2", "quotes": ["d"]},
        {"mission_id": "", "quotes": ["orphan"]},
    ]
    cleaned = clean_evidence(entries)
    by_mission = {e["mission_id"]: e["quotes"] for e in cleaned}
    assert set(by_mission) == {"m1", "m2"}
    assert len(by_mission["m1"]) <= 3
    assert len(by_mission["m2"]) == 1


def test_evidence_confidence_grows_with_distinct_missions():
    meta = {"evidence": [{"mission_id": "m1", "quotes": ["q"]}, {"mission_id": "m2", "quotes": ["q"]}]}
    assert evidence_confidence(meta) > evidence_confidence({"evidence": [{"mission_id": "m1", "quotes": ["q"]}]})


def test_normalized_gap_key_uses_explicit_key():
    assert normalized_gap_key({"gap_key": "gap-explicit"}) == "gap-explicit"


def test_normalized_gap_key_derives_from_shape():
    a = normalized_gap_key({"gap_kind": "tool_error", "gap_tool": "shell", "error_shape": "not found N"})
    b = normalized_gap_key({"gap_kind": "tool_error", "gap_tool": "shell", "error_shape": "not found N"})
    c = normalized_gap_key({"gap_kind": "tool_error", "gap_tool": "shell", "error_shape": "denied N"})
    assert a == b and a.startswith("gap-") and a != c
