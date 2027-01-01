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
