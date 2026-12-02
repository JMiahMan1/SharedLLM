"""Jarvis event journal: rows for sent notices, Private Chat / Beloved never
stored, retention purge, event kinds, the query filters and per-person
visibility."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeRedis
from fastapi.testclient import TestClient

from services.telemetry import notices, store
from services.telemetry.config import INTERNAL_SECRET as EXPECTED_SECRET
from services.telemetry.main import app

HEADERS = {"X-Internal-Secret": EXPECTED_SECRET}

BASE = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)


def _iso(when: datetime) -> str:
    return when.isoformat()


def _event(user, kind, category, title, ts, sender="gateway.notices", household=False):
    return store.journal_event(
        user=user, category=category, kind=kind, title=title, body="the body",
        link={"href": "/x"}, sender=sender, ts=ts, household=household,
    )


def asyncio_run(coro):
    return asyncio.run(coro)


@pytest.fixture
def rc(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    return fake


@pytest.fixture
def client():
    # No ``with``: the lifespan loops are not started.
    return TestClient(app)


@pytest.fixture
def sent(monkeypatch):
    """Record web push and ntfy deliveries instead of making them."""
    out = {"webpush": [], "ntfy": []}

    async def send(user, title, body, data=None, **kw):
        out["webpush"].append(user)
        return {"webpush": 1}

    async def publish(session, topic, notice):
        out["ntfy"].append((topic, notice))
        return True

    monkeypatch.setattr("services.telemetry.main.push.send_to_user", send)
    monkeypatch.setattr(notices.ntfy, "publish", publish)
    return out


def _post_notice(client, user="sam", category="games", kind="game_score", title="Scored",
                 sender="gateway.notices", data=None):
    body = {
        "user": user, "category": category, "kind": kind, "title": title,
        "data": data if data is not None else {"url": "/"}, "sender": sender,
    }
    return client.post("/api/telemetry/notify", headers=HEADERS, json=body)


def _post_events(client, viewer, **kw):
    body = {"user": viewer, **kw}
    return client.post("/api/telemetry/events", headers=HEADERS, json=body)


def test_a_sent_notice_is_journaled_for_its_recipient(client, rc, sent):
    _post_notice(client, "sam", "games", "game_score", "New high score",
                 sender="gateway.notices",
                 data={"url": "/family?tab=games&play=space-invaders"})
    resp = _post_events(client, "sam")
    assert resp.status_code == 200, resp.text
    events = resp.json()["events"]
    assert len(events) == 1
    ev = events[0]
    assert ev["user"] == "sam"
    assert ev["category"] == "games"
    assert ev["kind"] == "game_scores"
    assert ev["title"] == "New high score"
    assert ev["sender"] == "gateway.notices"
    assert ev["link"] == "/family?tab=games&play=space-invaders"
    assert ev["recipients"] == ["sam"]
    assert ev["household"] is False


def test_private_chat_and_beloved_are_never_stored(client, rc, sent):
    # By sender module: Private Chat (category chat) and Beloved (category nudge).
    _post_notice(client, "sam", "chat", "chat", "New private message",
                 sender="gateway.private_chat_messages", data={"url": "/", "private": True})
    _post_notice(client, "sam", "nudge", "nudge", "Beloved heartbeat",
                 sender="gateway.beloved", data={"url": "/", "beloved": True})
    # By category: the beloved category is excluded from the journal too.
    _post_notice(client, "sam", "beloved", "beloved", "Beloved note",
                 sender="gateway.beloved", data={"url": "/", "beloved": True})

    resp = _post_events(client, "sam")
    assert resp.status_code == 200
    assert resp.json()["events"] == []
    # Nothing was written to the journal at all.
    assert not asyncio_run(rc.zrangebyscore("tel:journal:sam", float("-inf"), float("inf")))


def test_private_chat_by_data_flag_is_excluded(client, rc, sent):
    # Private Chat stamps data.private on its notices; excluded even when the
    # sender module is not set.
    _post_notice(client, "sam", "chat", "chat", "New private message",
                 data={"url": "/", "private": True})
    assert _post_events(client, "sam").json()["events"] == []


def test_a_normal_chat_notice_is_stored(client, rc, sent):
    # Family chat (category chat, no private flag, not a private-chat sender)
    # is still journaled: only Private Chat and Beloved are excluded.
    _post_notice(client, "sam", "chat", "chat", "Hello family", sender="gateway.chat_notify")
    events = _post_events(client, "sam").json()["events"]
    assert len(events) == 1
    assert events[0]["title"] == "Hello family"


def test_game_score_mission_and_weather_events_are_recorded(client, rc, sent):
    _post_notice(client, "sam", "games", "game_score", "Top of the board in Space Invaders",
                 sender="gateway.notices")
    _post_notice(client, "sam", "raven", "raven", "Mission #3 finished",
                 sender="gateway.notices")
    _post_notice(client, "sam", "weather", "weather_rain", "Rain on the way",
                 sender="execution.weather")
    _post_notice(client, "sam", "app_updates", "app_update", "Jarvis app 2.4.1 is available",
                 sender="telemetry.app_updates")

    events = _post_events(client, "sam").json()["events"]
    kinds = {e["kind"] for e in events}
    assert kinds == {"game_scores", "missions", "weather", "updates"}
    titles = {e["title"] for e in events}
    assert "Top of the board in Space Invaders" in titles


def test_journal_row_has_all_required_fields(client, rc, sent):
    _post_notice(client, "sam", "games", "game_score", "Scored", sender="gateway.notices")
    ev = _post_events(client, "sam").json()["events"][0]
    for field in ("id", "at", "ts", "user", "recipients", "category", "kind",
                  "title", "body", "link", "sender", "household"):
        assert field in ev, field
    assert ev["recipients"] == ["sam"]
    assert isinstance(ev["ts"], float)
    assert ev["household"] is False


def _seed(rc, events):
    for ev in events:
        asyncio_run(store.append_event(rc, ev["user"], ev, household=ev.get("household", False)))


def test_list_events_filters_by_kind(rc):
    now = BASE.timestamp()
    _seed(rc, [
        _event("sam", "game_score", "games", "a", now),
        _event("sam", "weather_rain", "weather", "b", now),
        _event("sam", "chat", "chat", "c", now),
    ])
    out = asyncio_run(store.list_events(rc, "sam", kind="game_scores"))
    assert [e["title"] for e in out] == ["a"]
    out = asyncio_run(store.list_events(rc, "sam", kind="weather"))
    assert [e["title"] for e in out] == ["b"]
    out = asyncio_run(store.list_events(rc, "sam", kind="any"))
    assert len(out) == 3


def test_list_events_filters_by_time_range(rc):
    t1 = BASE.timestamp()
    t2 = (BASE + timedelta(hours=1)).timestamp()
    _seed(rc, [
        _event("sam", "chat", "chat", "early", t1),
        _event("sam", "chat", "chat", "late", t2),
    ])
    out = asyncio_run(store.list_events(
        rc, "sam", since=_iso(BASE + timedelta(minutes=30)),
        until=_iso(BASE + timedelta(hours=2))))
    assert [e["title"] for e in out] == ["late"]


def test_list_events_filters_by_person_and_game(rc):
    now = BASE.timestamp()
    _seed(rc, [
        _event("sam", "game_score", "games", "space-invaders win", now),
        _event("sam", "game_score", "games", "Pac-Man loss", now),
        _event("leo", "game_score", "games", "Leo's game", now),
    ])
    out = asyncio_run(store.list_events(rc, "sam", person="sam", game="space-invaders"))
    assert [e["title"] for e in out] == ["space-invaders win"]


def test_purge_journal_removes_old_rows(rc):
    old = (BASE - timedelta(days=40)).timestamp()
    fresh = BASE.timestamp()
    _seed(rc, [
        _event("sam", "chat", "chat", "old", old),
        _event("sam", "chat", "chat", "fresh", fresh),
        dict(_event("sam", "chat", "chat", "household old", old), household=True),
    ])
    removed = asyncio_run(store.purge_journal(rc, cutoff_ts=BASE.timestamp()))
    assert removed == 2
    remaining = asyncio_run(store.list_events(rc, "sam"))
    assert [e["title"] for e in remaining] == ["fresh"]


def test_visibility_own_plus_household_for_adult(rc):
    now = BASE.timestamp()
    _seed(rc, [
        _event("sam", "chat", "chat", "sam's own", now),
        dict(_event("sam", "games", "games", "household-wide", now), household=True),
    ])
    out = asyncio_run(store.list_events(rc, "sam", is_admin=False, is_child=False))
    titles = {e["title"] for e in out}
    assert titles == {"sam's own", "household-wide"}


def test_visibility_child_sees_only_own(rc):
    now = BASE.timestamp()
    _seed(rc, [
        _event("leo", "chat", "chat", "leo's own", now),
        dict(_event("sam", "games", "games", "household-wide", now), household=True),
    ])
    out = asyncio_run(store.list_events(rc, "leo", is_child=True))
    assert [e["title"] for e in out] == ["leo's own"]


def test_visibility_person_filter_self_or_admin(rc):
    now = BASE.timestamp()
    _seed(rc, [
        _event("sam", "chat", "chat", "sam's own", now),
        _event("leo", "chat", "chat", "leo's own", now),
    ])
    out = asyncio_run(store.list_events(rc, "sam", person="sam"))
    assert [e["title"] for e in out] == ["sam's own"]
    out = asyncio_run(store.list_events(rc, "sam", is_admin=True, person="leo"))
    assert [e["title"] for e in out] == ["leo's own"]
    out = asyncio_run(store.list_events(rc, "sam", person="leo"))
    assert out == []


def test_events_route_integration(client, rc, sent):
    _post_notice(client, "sam", "games", "game_score", "New high score",
                 sender="gateway.notices")
    resp = _post_events(client, "sam")
    assert resp.status_code == 200
    assert resp.json()["status"] == "SUCCESS"
    assert len(resp.json()["events"]) == 1
    assert resp.json()["events"][0]["title"] == "New high score"


def test_events_route_requires_user(client):
    resp = client.post("/api/telemetry/events", headers=HEADERS, json={})
    assert resp.status_code == 422
