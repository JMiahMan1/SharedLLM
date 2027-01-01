"""Focused tests for the review-miss lessons core (Learns from misses)."""

from __future__ import annotations

import pytest

from services.gateway.curator_lessons import (
    dump_lessons,
    lessons_for_raven,
    load_lessons,
    make_lesson,
    mark_repair_proven,
    record_lesson,
    render_lessons_for_brief,
    render_lessons_for_raven_text,
    select_repair_candidates,
)


def _lesson(**overrides):
    base = dict(
        job_id="job_abc123",
        miss="Review missed that an omitted required field was defaulted on update.",
        lesson="On update, reject omitted required fields with a clear error; never substitute defaults.",
        source="review",
        workspace_id="ws_demo",
        evidence="reviewer note: handler wrote default when field missing",
        severity="error",
        merged=True,
        created_at="2026-12-30T12:00:00Z",
    )
    base.update(overrides)
    return make_lesson(**base)


def test_make_lesson_requires_core_fields():
    with pytest.raises(ValueError, match="miss is required"):
        make_lesson(job_id="job_1", miss="  ", lesson="x", source="review")
    with pytest.raises(ValueError, match="lesson is required"):
        make_lesson(job_id="job_1", miss="x", lesson="", source="review")
    with pytest.raises(ValueError, match="job_id is required"):
        make_lesson(job_id="", miss="x", lesson="y", source="review")
    with pytest.raises(ValueError, match="source is required"):
        make_lesson(job_id="job_1", miss="x", lesson="y", source="   ")


def test_record_lesson_is_idempotent_and_keeps_proven_repair():
    first = _lesson()
    again = _lesson(evidence="updated evidence")
    merged = record_lesson([first], again)
    assert len(merged) == 1
    assert merged[0].evidence == "updated evidence"

    proven = mark_repair_proven(
        first,
        failing_test="tests/test_handler.py::test_update_rejects_omitted_field",
        failing_test_evidence="FAILED - omitted field was defaulted",
        repair_commit="abc1234",
        repair_job_id="job_fix1",
        proven_at="2026-12-31T00:00:00Z",
    )
    # Re-recording the same miss must not erase the proven repair.
    after = record_lesson([proven], _lesson(evidence="new evidence"))
    assert len(after) == 1
    assert after[0].repair.status == "proven"
    assert after[0].repair.failing_test.endswith("test_update_rejects_omitted_field")
    assert after[0].evidence == "new evidence"


def test_mark_repair_proven_requires_failing_before_evidence():
    lesson = _lesson()
    with pytest.raises(ValueError, match="failing_test is required"):
        mark_repair_proven(
            lesson,
            failing_test="",
            failing_test_evidence="FAILED something",
            repair_commit="abc1234",
        )
    with pytest.raises(ValueError, match="failing_test_evidence is required"):
        mark_repair_proven(
            lesson,
            failing_test="tests/test_x.py::test_y",
            failing_test_evidence="   ",
            repair_commit="abc1234",
        )
    with pytest.raises(ValueError, match="repair_commit is required"):
        mark_repair_proven(
            lesson,
            failing_test="tests/test_x.py::test_y",
            failing_test_evidence="FAILED before fix",
            repair_commit="",
        )


def test_mark_repair_proven_rejects_unmerged_lesson():
    lesson = _lesson(merged=False)
    with pytest.raises(ValueError, match="not marked merged"):
        mark_repair_proven(
            lesson,
            failing_test="tests/test_x.py::test_y",
            failing_test_evidence="FAILED before fix",
            repair_commit="abc1234",
        )


def test_select_repair_candidates_only_open_merged_misses():
    open_merged = _lesson(job_id="job_open", miss="miss A", lesson="lesson A")
    proven = mark_repair_proven(
        _lesson(job_id="job_proven", miss="miss B", lesson="lesson B"),
        failing_test="tests/test_b.py::test_b",
        failing_test_evidence="FAILED before",
        repair_commit="deadbee",
        proven_at="2026-12-31T00:00:00Z",
    )
    not_merged = _lesson(job_id="job_nm", miss="miss C", lesson="lesson C", merged=False)

    candidates = select_repair_candidates([proven, not_merged, open_merged])
    assert [c.job_id for c in candidates] == ["job_open"]


def test_render_lessons_for_brief_is_bounded_and_actionable():
    lessons = [
        _lesson(job_id=f"job_{i}", miss=f"miss {i}", lesson=f"lesson {i}", created_at=f"2026-12-30T12:00:0{i}Z")
        for i in range(3)
    ]
    rendered = render_lessons_for_brief(lessons, max_items=2)
    assert "## Lessons from previous review misses" in rendered
    assert "lesson 0" in rendered
    assert "lesson 1" in rendered
    assert "lesson 2" not in rendered
    assert "job_0" in rendered


def test_lessons_for_raven_prefers_open_merged_and_is_compact():
    open_merged = _lesson(job_id="job_open", miss="open miss", lesson="open lesson")
    proven = mark_repair_proven(
        _lesson(job_id="job_proven", miss="proven miss", lesson="proven lesson", created_at="2026-12-30T11:00:00Z"),
        failing_test="tests/test_b.py::test_b",
        failing_test_evidence="FAILED before",
        repair_commit="deadbee",
        proven_at="2026-12-31T00:00:00Z",
    )
    payload = lessons_for_raven([proven, open_merged])
    assert payload["count"] == 2
    assert payload["open_count"] == 1
    # open merged miss comes first
    assert payload["lessons"][0]["job_id"] == "job_open"
    text = render_lessons_for_raven_text([proven, open_merged])
    assert "[OPEN]" in text
    assert "open lesson" in text


def test_dump_and_load_round_trip():
    lessons = [_lesson(job_id="job_1"), _lesson(job_id="job_2", miss="miss 2", lesson="lesson 2")]
    raw = dump_lessons(lessons)
    loaded = load_lessons(raw)
    assert len(loaded) == 2
    assert loaded[0].job_id == "job_1"
    assert loaded[1].miss == "miss 2"


def test_load_lessons_rejects_malformed_record():
    with pytest.raises(ValueError):
        load_lessons('{"lessons": [{"id": "x"}]}')  # missing required fields


@pytest.mark.asyncio
async def test_redis_round_trip_and_raven_payload():
    import fakeredis

    from services.gateway.curator_lessons import (
        RAVEN_LESSONS_REDIS_KEY,
        load_lessons_from_redis,
        record_lesson_to_redis,
    )

    redis = fakeredis.FakeRedis(decode_responses=True)
    assert await load_lessons_from_redis(redis) == []

    lesson = _lesson()
    saved = await record_lesson_to_redis(redis, lesson)
    assert len(saved) == 1

    loaded = await load_lessons_from_redis(redis)
    assert len(loaded) == 1
    assert loaded[0].job_id == "job_abc123"

    # Same miss is idempotent (no duplicate); evidence updates.
    await record_lesson_to_redis(redis, _lesson(evidence="updated"))
    loaded2 = await load_lessons_from_redis(redis)
    assert len(loaded2) == 1
    assert loaded2[0].evidence == "updated"

    payload = lessons_for_raven(loaded2)
    assert payload["open_count"] == 1
    assert "OPEN" in payload["summary"]
    assert "job_abc123" in payload["summary"]

    # Stored at the Raven recall key (shared with agent_loop).
    raw = redis.get(RAVEN_LESSONS_REDIS_KEY)
    assert raw is not None
    assert "job_abc123" in raw


@pytest.mark.asyncio
async def test_redis_load_save_require_redis_handle():
    from services.gateway.curator_lessons import load_lessons_from_redis, save_lessons_to_redis

    with pytest.raises(ValueError, match="redis is required"):
        await load_lessons_from_redis(None)
    with pytest.raises(ValueError, match="redis is required"):
        await save_lessons_to_redis(None, [])
