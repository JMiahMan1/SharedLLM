import time
from datetime import UTC, datetime

import pytest
from fakes import FakeRedis

from services.telemetry import store
from services.telemetry.alpaca import evaluate_slots
from services.telemetry.main import process_job
from services.telemetry.schedule import next_run_at, window_for


@pytest.fixture
def rc(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    return fake


def make_job(user="alex", report_type="health", period="daily", enabled=True):
    return store.make_job(user, report_type, period, "21:00", "UTC", enabled=enabled)


# schedule math

def test_daily_job_fires_next_occurrence_at_local_time():
    after = datetime(2026, 5, 10, 9, 0, tzinfo=UTC)
    nxt = next_run_at("daily", "21:00", "UTC", after)
    assert nxt == datetime(2026, 5, 10, 21, 0, tzinfo=UTC)


def test_daily_job_rolls_to_tomorrow_when_time_passed():
    after = datetime(2026, 5, 10, 22, 0, tzinfo=UTC)
    nxt = next_run_at("daily", "21:00", "UTC", after)
    assert nxt == datetime(2026, 5, 11, 21, 0, tzinfo=UTC)


def test_weekly_and_monthly_and_yearly_anchor_correctly():
    after = datetime(2026, 5, 10, 22, 0, tzinfo=UTC)
    assert next_run_at("weekly", "21:00", "UTC", after) == datetime(2026, 5, 17, 21, 0, tzinfo=UTC)
    assert next_run_at("monthly", "21:00", "UTC", after) == datetime(2026, 6, 10, 21, 0, tzinfo=UTC)
    assert next_run_at("yearly", "21:00", "UTC", after) == datetime(2027, 5, 10, 21, 0, tzinfo=UTC)


def test_monthly_clamps_to_last_valid_day():
    after = datetime(2026, 1, 31, 22, 0, tzinfo=UTC)
    nxt = next_run_at("monthly", "21:00", "UTC", after)
    assert (nxt.month, nxt.day) == (2, 28)


def test_timezone_is_respected():
    # 21:00 in a UTC-7 zone is 04:00 UTC the next day
    after = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    nxt = next_run_at("daily", "21:00", "Etc/GMT+7", after)
    assert nxt == datetime(2026, 5, 11, 4, 0, tzinfo=UTC)


def test_window_sizes_match_period():
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    for period, days in (("daily", 1), ("weekly", 7), ("monthly", 30), ("yearly", 365)):
        start, end = window_for(period, now=now, tz="UTC")
        assert end == now
        assert (end - start).days == days


# alpaca admission

def test_slots_busy_detection():
    assert evaluate_slots({"slots": [{"is_processing": True}]})[0] is True
    assert evaluate_slots({"slots": [{"is_processing": False}]})[0] is False
    assert evaluate_slots({"slots": [{"state": 1}]})[0] is True
    assert evaluate_slots({"slots": [{"state": 0}]})[0] is False
    assert evaluate_slots({"slots": []})[0] is True
    assert evaluate_slots({})[0] is True


async def test_job_defers_without_consuming_attempt_when_alpaca_busy(rc, monkeypatch):
    job = make_job()
    await store.save_job(rc, job)
    await store.enqueue(rc, job["id"])

    async def busy(_model=None):
        return True, "2/2 slots busy"

    monkeypatch.setattr("services.telemetry.main.is_busy", busy)

    outcome = await process_job(job["id"])
    assert outcome == "deferred"

    stored = await store.get_job(rc, job["id"])
    assert stored["attempts"] == 0  # a busy machine is not a failure
    assert stored["last_status"] == "deferred_busy"
    # requeued with a defer delay rather than dropped
    assert job["id"] in rc.zsets[store.QUEUE]


async def test_job_runs_when_alpaca_idle(rc, monkeypatch):
    job = make_job()
    await store.save_job(rc, job)
    await store.enqueue(rc, job["id"])

    async def idle(_model=None):
        return False, "slots idle"

    async def fake_generate(_client, user, report_type, period, tz):
        return {
            "id": "r1",
            "user": user,
            "type": report_type,
            "period": period,
            "status": "ready",
            "analysis": "Solid week.",
            "stats": {"days_with_data": 7},
            "generated_ts": 1,
        }

    monkeypatch.setattr("services.telemetry.main.is_busy", idle)
    monkeypatch.setattr("services.telemetry.main.generate_report", fake_generate)

    outcome = await process_job(job["id"])
    assert outcome == "ready"

    report = await store.latest_report(rc, "alex", "health")
    assert report["analysis"] == "Solid week."

    notifications = await store.list_notifications(rc, "alex")
    assert notifications[-1]["kind"] == "report_ready"
    assert notifications[-1]["data"]["report_id"] == "r1"

    stored = await store.get_job(rc, job["id"])
    assert stored["attempts"] == 0
    assert stored["last_status"] == "ready"
    assert stored["next_run_at"] > store.utcnow_iso()


async def test_failure_retries_then_disables_and_notifies(rc, monkeypatch):
    job = make_job()
    job["max_attempts"] = 2
    await store.save_job(rc, job)
    await store.enqueue(rc, job["id"])

    async def idle(_model=None):
        return False, "idle"

    async def boom(*_args, **_kwargs):
        raise RuntimeError("gateway down")

    monkeypatch.setattr("services.telemetry.main.is_busy", idle)
    monkeypatch.setattr("services.telemetry.main.generate_report", boom)

    assert await process_job(job["id"]) == "error"
    first = await store.get_job(rc, job["id"])
    assert first["attempts"] == 1
    assert first["enabled"] is True  # will retry

    await store.enqueue(rc, job["id"])
    assert await process_job(job["id"]) == "error"
    second = await store.get_job(rc, job["id"])
    assert second["attempts"] >= 2
    assert second["enabled"] is False
    assert second["last_status"] == "failed"

    notifications = await store.list_notifications(rc, "alex")
    assert notifications[-1]["kind"] == "report_failed"


async def test_no_data_window_reports_no_data_without_analysis(rc, monkeypatch):
    job = make_job()
    await store.save_job(rc, job)
    await store.enqueue(rc, job["id"])

    async def idle(_model=None):
        return False, "idle"

    async def no_data(_client, user, report_type, period, tz):
        return {
            "id": "r-empty",
            "user": user,
            "type": report_type,
            "period": period,
            "status": "no_data",
            "analysis": None,
            "stats": {"days_with_data": 0},
            "generated_ts": 2,
        }

    monkeypatch.setattr("services.telemetry.main.is_busy", idle)
    monkeypatch.setattr("services.telemetry.main.generate_report", no_data)

    outcome = await process_job(job["id"])
    assert outcome == "no_data"
    notifications = await store.list_notifications(rc, "alex")
    assert all(n["kind"] != "report_ready" for n in notifications)


# store

async def test_jobs_are_scoped_per_user(rc):
    await store.save_job(rc, make_job(user="alex"))
    await store.save_job(rc, make_job(user="work"))
    mine = await store.list_jobs(rc, "alex")
    assert len(mine) == 1 and mine[0]["user"] == "alex"


async def test_reports_are_filtered_by_type_and_period(rc):
    await store.save_report(rc, {"id": "a", "user": "u", "type": "health", "period": "daily", "generated_ts": 1})
    await store.save_report(rc, {"id": "b", "user": "u", "type": "power", "period": "monthly", "generated_ts": 2})
    assert len(await store.list_reports(rc, "u", "health")) == 1
    assert len(await store.list_reports(rc, "u", period="monthly")) == 1
    assert len(await store.list_reports(rc, "u")) == 2


async def test_dequeue_respects_defer_time(rc):
    await store.enqueue(rc, "now-job")
    await store.enqueue(rc, "later-job", available_at=time.time() + 600)
    claimed = await store.dequeue_due(rc)
    assert claimed == ["now-job"]


async def test_a_daily_health_report_counts_only_todays_workouts(monkeypatch):
    """Geo hands back the latest workouts of any age; a daily report used to
    count all of them as today's."""
    from services.telemetry import reports

    now = time.time()
    answers = {
        "/steps": {"daily_steps": {"2026-10-15": 4000}, "today": 4000, "goal": 10000},
        "/workouts": {"workouts": [
            {"activity_type": "walking", "start_time": now - 600, "distance_miles": 1.0},
            {"activity_type": "running", "start_time": now - 5 * 86400, "distance_miles": 3.0},
        ]},
    }

    async def fake_get(session, url, params=None):
        return answers[url[url.rindex("/"):]]

    monkeypatch.setattr(reports, "_get_json", fake_get)
    stats = await reports.collect_health_stats(None, "alex", "daily", "Etc/GMT+7")
    assert stats["workout_count"] == 1
    assert stats["workout_types"] == ["walking"]
    assert stats["workout_distance_miles"] == 1.0


def test_report_notices_carry_the_reports_category():
    from services.telemetry.main import _report_notice

    note = _report_notice(make_job(), "report_ready", "Ready", "Solid week.", {"report_id": "r1"})
    assert note["category"] == "reports" and note["user"] == "alex"
    assert note["tag"] == "report:health:daily"
    assert note["data"]["report_id"] == "r1" and note["data"]["report_type"] == "health"


async def test_transient_503_during_generate_defers_without_disabling_job(rc, monkeypatch):
    job = make_job()
    job["max_attempts"] = 2
    await store.save_job(rc, job)
    await store.enqueue(rc, job["id"])

    async def idle(_model=None):
        return False, "idle"

    async def busy_503(*_args, **_kwargs):
        raise RuntimeError('analysis failed HTTP 503: {"error":{"code":"queue_timeout"}}')

    monkeypatch.setattr("services.telemetry.main.is_busy", idle)
    monkeypatch.setattr("services.telemetry.main.generate_report", busy_503)

    for _ in range(3):
        assert await process_job(job["id"]) == "deferred"
        stored = await store.get_job(rc, job["id"])
        assert stored["attempts"] == 0
        assert stored["enabled"] is True
        assert stored["last_status"] == "deferred_busy"
        assert job["id"] in rc.zsets[store.QUEUE]


def test_evaluate_slots_supports_api_ps_summary_shape():
    assert evaluate_slots({"slots": {"available": 0, "total": 2}})[0] is True
    assert evaluate_slots({"slots": {"available": 1, "total": 2}})[0] is False
