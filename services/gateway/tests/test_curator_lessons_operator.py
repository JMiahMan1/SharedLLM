"""Operator wiring tests for review-miss lessons tools."""

from __future__ import annotations

import pytest

from services.gateway import cache as gateway_cache
from services.gateway import curator_operator as op


@pytest.fixture()
def redis_store(monkeypatch: pytest.MonkeyPatch):
    import fakeredis

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return store


@pytest.fixture(autouse=True)
def no_audit(monkeypatch: pytest.MonkeyPatch):
    from services.common import audit as audit_mod

    monkeypatch.setattr(audit_mod, "audit", lambda *a, **k: None)


@pytest.mark.asyncio
async def test_record_list_and_brief_lessons(redis_store):
    recorded = await op.execute_tool(
        "curator.record_lesson",
        {
            "job_id": "job_1",
            "miss": "Missed omitted-field validation on update.",
            "lesson": "Reject omitted required fields; never default them.",
            "source": "review",
            "workspace_id": "ws1",
            "evidence": "review found silent default write",
            "merged": "true",
        },
        user="admin",
        settings={},
    )
    assert recorded["ok"] is True
    assert recorded["data"]["lesson"]["job_id"] == "job_1"
    assert recorded["data"]["open_count"] == 1

    listed = await op.execute_tool("curator.list_lessons", {"limit": 10}, user="admin", settings={})
    assert listed["ok"] is True
    assert listed["data"]["total"] == 1
    assert listed["data"]["lessons"][0]["miss"].startswith("Missed omitted-field")

    brief = await op.execute_tool("curator.lessons_for_brief", {"max_items": 5}, user="admin", settings={})
    assert brief["ok"] is True
    assert "Lessons from previous review misses" in brief["data"]["brief_section"]
    assert "Reject omitted required fields" in brief["data"]["brief_section"]
    assert brief["data"]["open_count"] == 1


@pytest.mark.asyncio
async def test_record_lesson_rejects_missing_required_field(redis_store):
    with pytest.raises(op.OperatorError, match="Missing required arguments"):
        await op.execute_tool(
            "curator.record_lesson",
            {"job_id": "job_1", "miss": "x", "lesson": "y"},  # missing source
            user="admin",
            settings={},
        )


@pytest.mark.asyncio
async def test_list_repair_candidates_returns_open_merged_only(redis_store):
    # open + merged -> candidate
    await op.execute_tool(
        "curator.record_lesson",
        {
            "job_id": "job_open",
            "miss": "Missed a real bug.",
            "lesson": "Check the real failure mode.",
            "source": "review",
            "merged": "true",
        },
        user="admin",
        settings={},
    )
    # not merged -> not a candidate
    await op.execute_tool(
        "curator.record_lesson",
        {
            "job_id": "job_unmerged",
            "miss": "Unmerged miss.",
            "lesson": "Do not look back at unmerged work.",
            "source": "review",
            "merged": "false",
        },
        user="admin",
        settings={},
    )

    res = await op.execute_tool("curator.list_repair_candidates", {"max_items": 10}, user="admin", settings={})
    assert res["ok"] is True
    assert res["data"]["total_open_merged"] == 1
    assert res["data"]["count"] == 1
    assert res["data"]["candidates"][0]["job_id"] == "job_open"
    assert res["data"]["candidates"][0]["repair"]["status"] == "open"


@pytest.mark.asyncio
async def test_mark_repair_proven_requires_proof_and_marks(redis_store):
    recorded = await op.execute_tool(
        "curator.record_lesson",
        {
            "job_id": "job_fix",
            "miss": "Handler defaulted an omitted required field.",
            "lesson": "Reject omitted required fields with a clear error.",
            "source": "review",
            "merged": "true",
        },
        user="admin",
        settings={},
    )
    lesson_id = recorded["data"]["lesson"]["id"]

    # Missing proof is rejected (no silent proof).
    with pytest.raises(op.OperatorError, match="Missing required arguments"):
        await op.execute_tool(
            "curator.mark_repair_proven",
            {"lesson_id": lesson_id, "failing_test": "t.py::t", "repair_commit": "abc1234"},
            user="admin",
            settings={},
        )

    proven = await op.execute_tool(
        "curator.mark_repair_proven",
        {
            "lesson_id": lesson_id,
            "failing_test": "tests/test_handler.py::test_rejects_omitted",
            "failing_test_evidence": "FAILED - omitted field was defaulted",
            "repair_commit": "abc1234",
            "repair_job_id": "job_repair_1",
            "notes": "fixed by rejecting omitted required field",
        },
        user="admin",
        settings={},
    )
    assert proven["ok"] is True
    assert proven["data"]["lesson"]["repair"]["status"] == "proven"
    assert proven["data"]["lesson"]["repair"]["failing_test"].endswith("test_rejects_omitted")
    assert proven["data"]["open_count"] == 0

    # Proven lesson no longer shows up as a repair candidate.
    candidates = await op.execute_tool("curator.list_repair_candidates", {}, user="admin", settings={})
    assert candidates["data"]["total_open_merged"] == 0


@pytest.mark.asyncio
async def test_mark_repair_proven_rejects_unknown_lesson(redis_store):
    with pytest.raises(op.OperatorError, match="Unknown lesson_id"):
        await op.execute_tool(
            "curator.mark_repair_proven",
            {
                "lesson_id": "lesson_does_not_exist",
                "failing_test": "t.py::t",
                "failing_test_evidence": "FAILED",
                "repair_commit": "abc1234",
            },
            user="admin",
            settings={},
        )
