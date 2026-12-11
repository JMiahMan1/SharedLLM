"""The activity feed: what each person did inside Jarvis (a profile reads it back)."""
import pytest
from fakes import FakeRedis
from fastapi.testclient import TestClient

from services.telemetry import store
from services.telemetry.config import INTERNAL_SECRET as EXPECTED_SECRET
from services.telemetry.main import app

HEADERS = {"X-Internal-Secret": EXPECTED_SECRET}


@pytest.fixture
def rc(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    return fake


@pytest.fixture
def client():
    # Lifespan is skipped so no scheduler/worker loops run during tests.
    with TestClient(app) as c:
        yield c


def test_records_and_reads_back_an_event(client, rc):
    resp = client.post(
        "/api/telemetry/activity",
        headers=HEADERS,
        json={"user": "kiddo", "feature": "music", "item": "Way Maker", "action": "play"},
    )
    assert resp.status_code == 200
    event = resp.json()["event"]
    assert event["user"] == "kiddo"
    assert event["at"]  # stamped with the current time

    listed = client.get("/api/telemetry/activity/kiddo", headers=HEADERS).json()["events"]
    assert len(listed) == 1
    assert listed[0]["feature"] == "music"
    assert listed[0]["item"] == "Way Maker"


def test_newest_events_come_first(client, rc):
    for i in range(3):
        client.post(
            "/api/telemetry/activity",
            headers=HEADERS,
            json={"user": "kiddo", "feature": "game", "item": f"game {i}", "action": "finish"},
        )

    listed = client.get("/api/telemetry/activity/kiddo?limit=2", headers=HEADERS).json()["events"]
    assert [e["item"] for e in listed] == ["game 2", "game 1"]


def test_requires_user_and_feature(client, rc):
    assert client.post(
        "/api/telemetry/activity", headers=HEADERS, json={"feature": "music"}
    ).status_code == 422
    assert client.post(
        "/api/telemetry/activity", headers=HEADERS, json={"user": "kiddo"}
    ).status_code == 422


def test_requires_the_internal_secret(client):
    assert client.post(
        "/api/telemetry/activity", json={"user": "x", "feature": "music"}
    ).status_code == 401
    assert client.get("/api/telemetry/activity/x").status_code == 401


def test_feed_is_capped(client, rc, monkeypatch):
    monkeypatch.setattr(store, "ACTIVITY_MAX", 3)
    for i in range(5):
        client.post(
            "/api/telemetry/activity",
            headers=HEADERS,
            json={"user": "kiddo", "feature": "page", "item": f"page {i}"},
        )

    listed = client.get("/api/telemetry/activity/kiddo", headers=HEADERS).json()["events"]
    assert [e["item"] for e in listed] == ["page 4", "page 3", "page 2"]


def test_use_summarizes_in_app_features_without_the_raw_stream(client, rc):
    for feature in ("media", "music", "bible", "sms"):
        client.post(
            "/api/telemetry/activity",
            headers=HEADERS,
            json={"user": "kiddo", "feature": feature, "item": "x"},
        )
    body = client.get("/api/telemetry/use/kiddo", headers=HEADERS).json()["use"]
    # Music/video/podcasts group into one line; the phone's own collection (sms) is left out.
    assert body["top"] == [{"label": "Music, video and podcasts", "count": 2}, {"label": "Bible", "count": 1}]
    assert body["total"] == 3
    assert "events" not in body


def test_use_needs_the_internal_secret(client):
    assert client.get("/api/telemetry/use/kiddo").status_code == 401



def test_a_call_keeps_the_time_it_happened_not_the_upload_time(client, rc):
    from datetime import UTC, datetime, timedelta

    happened = datetime.now(UTC) - timedelta(hours=5)
    body = {"user": "kiddo", "feature": "calls", "item": "Grandma",
            "detail": {"direction": "in", "at": int(happened.timestamp() * 1000)}}
    event = client.post("/api/telemetry/activity", headers=HEADERS, json=body).json()["event"]
    assert abs(datetime.fromisoformat(event["at"]) - happened) < timedelta(seconds=1)

    # A time in the future, or far in the past, is not believed.
    for bad in (int((datetime.now(UTC) + timedelta(days=1)).timestamp() * 1000), 1, True, "yesterday"):
        event = client.post("/api/telemetry/activity", headers=HEADERS,
                            json={**body, "detail": {"at": bad}}).json()["event"]
        assert abs(datetime.fromisoformat(event["at"]) - datetime.now(UTC)) < timedelta(minutes=1)


def test_comms_returns_a_weeks_calls_and_messages_newest_first(client, rc):
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    def post(feature, days_ago, item):
        at = int((now - timedelta(days=days_ago)).timestamp() * 1000)
        assert client.post("/api/telemetry/activity", json={"user": "kid", "feature": feature, "item": item, "detail": {"at": at}},
                           headers=HEADERS).status_code == 200
    post("sms", 2, "Leo")
    post("bible", 1, "John 3")
    post("calls", 1, "Mom")
    post("sms", 20, "old")       # outside the week
    post("social", 0, "Snapchat")
    body = client.get("/api/telemetry/comms/kid", params={"days": 7}, headers=HEADERS).json()
    assert [e["item"] for e in body["events"]] == ["Snapchat", "Mom", "Leo"]


def _post_days_ago(client, feature, days_ago, item, hours=0):
    from datetime import UTC, datetime, timedelta

    at = int((datetime.now(UTC) - timedelta(days=days_ago, hours=hours)).timestamp() * 1000)
    assert client.post("/api/telemetry/activity", json={"user": "kid", "feature": feature, "item": item, "detail": {"at": at}},
                       headers=HEADERS).status_code == 200


def test_a_window_reads_an_earlier_day_past_the_newest_200(client, rc):
    """A busy texter records ~200 things a day; an earlier day must still be readable."""
    from datetime import UTC, datetime, timedelta

    _post_days_ago(client, "sms", 3, "three days ago")
    for i in range(250):
        _post_days_ago(client, "sms", 0, f"today {i}")
    day = (datetime.now(UTC) - timedelta(days=3)).replace(hour=0, minute=0, second=0, microsecond=0)
    body = client.get(
        "/api/telemetry/activity/kid",
        params={"since": (day - timedelta(days=1)).isoformat(), "until": (day + timedelta(days=2)).isoformat(), "limit": 2000},
        headers=HEADERS,
    ).json()
    assert [e["item"] for e in body["events"]] == ["three days ago"]
    assert body["truncated"] is False
    # Without a window it is still the newest 200.
    plain = client.get("/api/telemetry/activity/kid", params={"limit": 200}, headers=HEADERS).json()
    assert len(plain["events"]) == 200 and "three days ago" not in [e["item"] for e in plain["events"]]


def test_a_window_says_when_it_was_cut_short(client, rc):
    from datetime import UTC, datetime, timedelta

    for i in range(5):
        _post_days_ago(client, "sms", 0, f"m{i}")
    since = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    body = client.get("/api/telemetry/activity/kid", params={"since": since, "limit": 3}, headers=HEADERS).json()
    assert len(body["events"]) == 3 and body["truncated"] is True


def test_counts_cover_the_whole_record(client, rc):
    from datetime import UTC, datetime, timedelta

    for _ in range(3):
        _post_days_ago(client, "sms", 5, "old text")
    _post_days_ago(client, "calls", 1, "Mom")
    _post_days_ago(client, "sms", 40, "outside")
    since = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    body = client.get("/api/telemetry/activity/kid/counts", params={"since": since}, headers=HEADERS).json()
    assert body["counts"] == {"sms": 3, "calls": 1}


def test_an_unreadable_window_is_refused(client, rc):
    assert client.get("/api/telemetry/activity/kid", params={"since": "yesterday"}, headers=HEADERS).status_code == 422
    assert client.get("/api/telemetry/activity/kid/counts", params={"since": "soon"}, headers=HEADERS).status_code == 422


# --- a phone that re-reads its log (a cursor reset) ---------------------------

_AT = (int(__import__("time").time()) - 3600) * 1000  # an hour ago, ms (inside the 60-day window)


def _text(*, row=None, at=_AT, body="hello", mms=False, number="+15550100"):
    detail = {"number": number, "body": body, "direction": "in", "at": at, "source": "phone"}
    if mms:
        detail["mms"] = True
    if row is not None:
        detail["id"] = row
    return {"user": "kiddo", "feature": "sms", "item": "Sam", "detail": detail}


def _texts(client):
    return [e for e in client.get("/api/telemetry/activity/kiddo", headers=HEADERS).json()["events"]
            if e["feature"] == "sms"]


def test_a_text_sent_again_with_its_row_id_is_kept_once(client, rc):
    for _ in range(3):
        assert client.post("/api/telemetry/activity", headers=HEADERS, json=_text(row=41)).status_code == 200
    assert len(_texts(client)) == 1


def test_two_photos_in_the_same_second_stay_two_messages(client, rc):
    client.post("/api/telemetry/activity", headers=HEADERS, json=_text(row=7, body="", mms=True))
    client.post("/api/telemetry/activity", headers=HEADERS, json=_text(row=8, body="", mms=True))
    assert len(_texts(client)) == 2


def test_texts_recorded_before_the_check_are_not_recorded_again(client, rc):
    # Stored by an older app (no row id) before this check existed.
    import asyncio
    import json as _json

    from services.telemetry import store

    old = {**_text(), "at": "stored-by-an-older-app", "action": "view", "duration_s": None}
    asyncio.run(rc.rpush(f"{store.ACTIVITY_PREFIX}kiddo", _json.dumps(old)))
    # The phone's cursor was reset and it sends the same text, now with its row id.
    client.post("/api/telemetry/activity", headers=HEADERS, json=_text(row=41))
    assert len(_texts(client)) == 1


def test_notification_texts_are_not_deduplicated_by_the_phone_log_check(client, rc):
    rcs = _text()
    rcs["detail"]["rcs"] = True
    client.post("/api/telemetry/activity", headers=HEADERS, json=rcs)
    client.post("/api/telemetry/activity", headers=HEADERS, json=rcs)
    assert len(_texts(client)) == 2
