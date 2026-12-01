"""The per-child screen-time rollup, its extra-time accounting and the
suggestions parents see. Aggregate numbers only, and only for a parent."""
import json
from datetime import UTC, date, datetime, time, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity import screen_metrics
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import (
    Device,
    DeviceEvent,
    ScreenRules,
    ScreenTimeMetric,
    ScreenTimeRequest,
    User,
)


@pytest.fixture
def family():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    main.engine = engine
    with Session(engine) as session:
        for person in (
            User(username="dad", family_role="father", display_name="Dad"),
            User(username="mom", family_role="mother", display_name="Mom"),
            User(username="kid", family_role="child", mother_username="mom", display_name="Kid"),
            User(username="sib", family_role="teen", mother_username="mom"),
            User(username="grown", family_role="adult_child"),
            User(username="admin", family_role="father", is_admin=True),
        ):
            session.add(person)
        session.commit()
        session.add(Device(device_key="phone-kid", kind="tablet", owner_username="kid"))
        session.add(ScreenRules(username="kid", data=json.dumps({
            "daily_limit_min": 180, "bedtime_start": "21:20", "bedtime_end": "06:00",
            "app_limits": {"com.google.android.youtube": 180},
        })))
        session.commit()
    acting = {"as": "dad"}

    def caller():
        with Session(engine) as s:
            return s.exec(select(User).where(User.username == acting["as"])).first()

    app.dependency_overrides[require_api_key] = caller
    app.dependency_overrides[require_internal] = lambda: True

    def act(name):
        acting["as"] = name
        return TestClient(app)

    yield act
    app.dependency_overrides = {}


def metric(day, **changes):
    values = {
        "username": "kid", "day": day, "limit_min": 180, "used_min": 120,
        "locks_by_reason": "{}", "unlocks_by_kind": "{}", "unlocks_by_parent": "{}",
        "app_limit_hits": "{}", "top_apps": "[]", "extra_grants": "[]",
    }
    values.update(changes)
    return ScreenTimeMetric(**values)


def test_build_day_counts_extra_granted_and_actually_used():
    day = date(2026, 11, 28)
    tz = UTC
    usage = {
        "millis": 200 * 60000,
        "first_use": int(datetime(2026, 11, 28, 21, 0, tzinfo=UTC).timestamp() * 1000),
        "last_use": int(datetime(2026, 11, 28, 22, 10, tzinfo=UTC).timestamp() * 1000),
        "apps": [{"package": "com.google.android.youtube", "millis": 100 * 60000}],
    }
    locks = [
        {"event": "lock_started", "device_key": "phone-kid", "at": "2026-11-28T21:20:00+00:00",
         "extra": {"lock_id": "l1", "reason": "bedtime"}},
        {"event": "lock_ended", "device_key": "phone-kid", "at": "2026-11-28T23:00:00+00:00",
         "extra": {"lock_id": "l1", "reason": "bedtime", "how": "expired", "duration_s": 6000}},
        {"event": "app_blocked", "device_key": "phone-kid", "at": "2026-11-28T22:00:00+00:00",
         "extra": {"block_id": "b1", "package": "com.google.android.youtube", "why": "limit"}},
        {"event": "app_unblocked", "device_key": "phone-kid", "at": "2026-11-28T22:05:00+00:00",
         "extra": {"block_id": "b1"}},
    ]
    unlocks = [{
        "parent": "dad", "kind": "bonus", "minutes": 30, "at": "2026-11-28T22:00:00+00:00",
        "until": "2026-11-28T22:30:00+00:00", "_at": datetime(2026, 11, 28, 22, 0, tzinfo=UTC),
    }]
    requests = [{
        "kind": "screen_time", "day": "2026-11-28", "status": "granted", "requested": 30,
        "granted": 30, "parent": "dad", "created": datetime(2026, 11, 28, 21, 50, tzinfo=UTC),
        "decided": datetime(2026, 11, 28, 22, 0, tzinfo=UTC),
    }]
    day_row = screen_metrics.build_day(
        day, tz=tz, rules={"daily_limit_min": 180, "bedtime_start": "21:20"},
        usage=usage, requests=requests, lock_rows=locks, unlocks=unlocks, seen=True,
        now=datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
    )
    assert day_row["used_min"] == 200
    assert day_row["limit_min"] == 180
    assert day_row["over_min"] == 20 and day_row["under_min"] == 0
    assert day_row["extra_min"] == 30 and day_row["extra_count"] == 1
    assert day_row["extra_used_min"] == 10  # 22:00->22:10 inside the 30-minute window
    assert day_row["requests_made"] == 1 and day_row["requests_granted"] == 1
    assert day_row["avg_decision_s"] == 600
    assert day_row["locks"] == 1 and day_row["locked_minutes"] == 100
    assert day_row["app_limit_hits"] == {"com.google.android.youtube": 1}
    assert day_row["bedtime_attempts"] >= 1
    assert day_row["data_issue"] is False


def test_a_zero_usage_day_with_a_status_read_is_a_data_issue():
    day = date(2026, 11, 28)
    row = screen_metrics.build_day(
        day, tz=UTC, rules={"daily_limit_min": 180}, usage=None, requests=[],
        lock_rows=[], unlocks=[], seen=True, now=datetime(2026, 11, 29, tzinfo=UTC),
    )
    assert row["used_min"] == 0
    assert row["usage_reported"] is False
    assert row["device_seen"] is True
    assert row["data_issue"] is True


def test_refresh_backfills_every_day_in_the_local_window(family):
    with Session(main.engine) as session:
        rows = screen_metrics.refresh(
            session, "kid", rules={"daily_limit_min": 180}, usage_days=[], tz=UTC,
            now=datetime(2026, 11, 28, 12, 0, tzinfo=UTC), days=3,
        )
        assert [r.day for r in rows] == ["2026-11-26", "2026-11-27", "2026-11-28"]
        assert rows[0].final and rows[1].final and not rows[2].final
        assert rows[0].username == "kid"
        assert all(r.limit_min == 180 for r in rows)


def test_local_midnight_splits_the_day_at_the_household_timezone(family):
    with Session(main.engine) as session:
        # 03:00 UTC on the 29th is 22:00 on the 28th in New York.
        rows = screen_metrics.refresh(
            session, "kid", rules={"daily_limit_min": 180}, usage_days=[], tz=UTC,
            now=datetime(2026, 11, 28, 12, 0, tzinfo=UTC), days=1,
        )
        assert rows[0].day == "2026-11-28"
        assert screen_metrics._at("2026-11-29T03:00:00Z", timezone(timedelta(hours=-5))).date() == date(2026, 11, 28)
        assert screen_metrics._near_bedtime(datetime(2026, 11, 28, 21, 10), time(21, 20)) is True
        assert screen_metrics._near_bedtime(datetime(2026, 11, 28, 20, 40), time(21, 20)) is False


def test_insights_suggest_a_limit_from_hit_days_and_extra_time():
    rows = []
    for index in range(14):
        hit = index < 9
        rows.append(metric(
            f"2026-11-{index + 1:02d}", used_min=200 if hit else 90,
            extra_min=30 if index < 7 else 0,
            bedtime_attempts=1 if index == 0 else 0,
            data_issue=index == 13, usage_reported=index != 13,
            requests_expired=2 if index == 0 else 0,
            unlocks_by_parent="{}",
        ))
    insights = screen_metrics.build_insights(
        rows, rules={"app_limits": {"com.google.android.youtube": 60}}, name="Kid",
        device_word="tablet", days=14,
    )
    by_id = {insight["id"]: insight for insight in insights}
    assert "limit_fit" in by_id
    assert by_id["limit_fit"]["action"]["minutes"] == 225  # median 230, rounded to 15
    assert "hit their limit 9" in by_id["limit_fit"]["detail"]
    assert "got extra time on 7" in by_id["limit_fit"]["detail"]
    assert by_id["app_limit_com.google.android.youtube"]["title"].startswith(
        "com.google.android.youtube limit reached 0 times"
    )
    assert "bedtime_pressure" in by_id
    assert "data_health" in by_id and "Usage Access" in by_id["data_health"]["detail"]
    assert "unanswered" in by_id


def test_insights_do_not_suggest_raising_a_limit_that_fits():
    rows = [metric(f"2026-11-{i + 1:02d}", used_min=40) for i in range(14)]
    insights = screen_metrics.build_insights(rows, rules={}, name="Kid", device_word="phone", days=14)
    by_id = {insight["id"]: insight for insight in insights}
    assert "limit_fit" not in by_id
    assert "limit_room" in by_id


def test_parents_see_insights_and_others_do_not(family, monkeypatch):
    monkeypatch.setattr(main, "_metrics_timezone", lambda: UTC)

    async def usage(_username, _days):
        return [{"day": "2026-11-28", "millis": 90 * 60000, "first_use": None, "last_use": None, "apps": []}]

    monkeypatch.setattr(main, "_usage_for_metrics", usage)
    assert family("dad").get("/api/guardian/insights/kid?days=14").status_code == 200
    assert family("mom").get("/api/guardian/insights/kid?days=14").status_code == 200
    assert family("kid").get("/api/guardian/insights/kid?days=14").status_code == 403
    assert family("sib").get("/api/guardian/insights/kid?days=14").status_code == 403
    assert family("dad").get("/api/guardian/insights/kid?days=3").status_code == 422


def test_admin_family_overview_is_admin_only(family, monkeypatch):
    monkeypatch.setattr(main, "_metrics_timezone", lambda: UTC)

    async def usage(_username, _days):
        return []

    monkeypatch.setattr(main, "_usage_for_metrics", usage)
    denied = family("dad").get("/api/admin/guardian/metrics")
    assert denied.status_code == 403
    allowed = family("admin").get("/api/admin/guardian/metrics?days=30")
    assert allowed.status_code == 200
    body = allowed.json()
    assert body["days"] == 30
    kids = {row["username"]: row for row in body["children"]}
    assert "kid" in kids and "grown" not in kids
    assert kids["kid"]["avg_used_min"] == 0
    assert kids["kid"]["data_issue"] is False


def test_unanswered_screen_time_requests_expire_after_their_day(family):
    with Session(main.engine) as session:
        session.add(ScreenTimeRequest(
            username="kid", day="2026-11-20", minutes=30, note="please",
            status="pending", created_at="2026-11-20T12:00:00+00:00",
        ))
        session.commit()
        main._expire_screen_time_requests(session, datetime(2026, 11, 28, 12, 0, tzinfo=UTC))
        session.commit()
        row = session.exec(select(ScreenTimeRequest)).first()
        assert row.status == "expired"


def test_every_day_row_is_kept_for_the_account_export(family):
    from services.identity import account_export

    names = {table.name for table in account_export.specs()}
    assert "screen_time_metrics" in names


def test_a_status_read_is_remembered_once_so_zero_usage_can_be_told_apart(family):
    client = family("kid")
    for _ in range(2):
        response = client.get("/api/screen-time/kid/rules", params={"device_key": "phone-kid"})
        assert response.status_code == 200
    with Session(main.engine) as session:
        seen = session.exec(select(DeviceEvent).where(DeviceEvent.event == "device_seen")).all()
    assert len(seen) == 1
    assert seen[0].device_key == "phone-kid"
    assert seen[0].username == "kid"
    assert seen[0].client_id.startswith("status:")

