"""POST /api/telemetry/notify per docs/PUSH.md: categories, preferences,
actions, @admins fan-out and publishing to ntfy."""
import json
import logging

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from fakes import FakeRedis
from fastapi.testclient import TestClient

from services.telemetry import notices, ntfy
from services.telemetry.config import INTERNAL_SECRET as EXPECTED_SECRET
from services.telemetry.main import app

#: Where a tap goes: every notice has one (docs/PUSH.md, "Deep links").
LINKED = {"data": {"url": "/"}}
HEADERS = {"X-Internal-Secret": EXPECTED_SECRET}


@pytest.fixture
def rc(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    return fake


@pytest.fixture
def client():
    # No ``with``: the lifespan (scheduler and worker loops) is not started.
    return TestClient(app)


@pytest.fixture
def sent(monkeypatch):
    """Records web push and ntfy deliveries instead of making them."""
    out = {"webpush": [], "ntfy": []}

    async def send(user, title, body, data=None, **kw):
        out["webpush"].append(user)
        out.setdefault("webpush_extras", []).append(kw)
        return {"webpush": 1, "fcm": False, "pruned": 0}

    async def publish(session, topic, notice):
        out["ntfy"].append((topic, notice))
        return True

    monkeypatch.setattr("services.telemetry.main.push.send_to_user", send)
    monkeypatch.setattr(notices.ntfy, "publish", publish)
    return out


@pytest.fixture
def identity(monkeypatch):
    """A fake identity: preferences per user, admins, topics, users/roles."""
    state = {"prefs": {}, "admins": ["alex"], "users": [], "calls": []}

    async def get(session, path, params=None):
        state["calls"].append(path)
        user = (params or {}).get("username")
        if path == "/api/internal/push/preferences":
            return {"preferences": state["prefs"].get(user, {})}
        if path == "/api/internal/push/topic":
            return {"topic": f"jarvis-{user}-secret"}
        if path == "/api/internal/push/admins":
            return {"admins": state["admins"]}
        if path == "/api/users":
            return state["users"]
        raise AssertionError(path)

    monkeypatch.setattr(notices, "_identity_get", get)
    return state


def _outbox(client, user):
    return client.get(f"/api/telemetry/notifications/{user}", headers=HEADERS).json()["notifications"]


def test_a_full_notice_reaches_the_outbox_web_push_and_ntfy(client, rc, sent, identity):
    body = {
        "user": "sam", "category": "chat", "kind": "chat", "title": "Alex", "body": "On my way",
        "priority": 4, "tag": "chat:abc123", "data": {"url": "/family?chat=abc123"},
        "actions": [
            {"label": "Reply", "type": "reply", "callback": "chat_reply", "params": {"token": "abc123"}},
            {"label": "Open", "type": "view", "url": "/family?chat=abc123"},
        ],
    }
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body)
    assert resp.status_code == 200 and resp.json()["ntfy"] is True
    stored = _outbox(client, "sam")[-1]
    assert stored["category"] == "chat" and stored["priority"] == 4 and stored["tag"] == "chat:abc123"
    assert sent["webpush"] == ["sam"]
    # The browser's service worker shows the same buttons (push-sw.js).
    assert sent["webpush_extras"][0] == {"actions": body["actions"], "tag": "chat:abc123"}
    topic, notice = sent["ntfy"][0]
    assert topic == "jarvis-sam-secret"
    assert notice["id"] == stored["id"] and notice["created_at"] == stored["created_at"]
    assert notice["actions"][0] == {"label": "Reply", "type": "reply", "callback": "chat_reply",
                                    "params": {"token": "abc123"}}
    assert "read" not in notice


def test_category_defaults_to_general(client, rc, sent):
    client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "Hi"})
    assert _outbox(client, "sam")[-1]["category"] == "general"
    assert _outbox(client, "sam")[-1]["priority"] == 3


@pytest.mark.parametrize("bad", [
    {"priority": 0}, {"priority": 6}, {"priority": "3"}, {"priority": True},
    {"category": "Not A Category"},
    {"actions": "nope"},
    {"actions": [{"label": "x", "type": "view", "url": "/"}] * 4},
    {"actions": [{"label": "x", "type": "http", "url": "/"}]},
    {"actions": [{"label": "x", "type": "view"}]},
    {"actions": [{"label": "", "type": "view", "url": "/"}]},
    {"actions": [{"label": "x", "type": "callback"}]},
    {"actions": [{"label": "x", "type": "callback", "callback": "Bad Name"}]},
    {"actions": [{"label": "x", "type": "reply", "callback": "chat_reply", "params": "token"}]},
])
def test_invalid_notices_are_refused(client, rc, sent, bad):
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "x", **bad})
    assert resp.status_code == 422
    assert sent["webpush"] == [] and sent["ntfy"] == []


def test_a_category_turned_off_is_dropped_and_recorded_nowhere(client, rc, sent, identity):
    identity["prefs"]["sam"] = {"bible": False}
    body = {**LINKED, "user": "sam", "category": "bible", "title": "Read Psalm 23", "once": "bible:1"}
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body).json()
    assert resp["dropped"] == "preference"
    assert _outbox(client, "sam") == []
    assert sent == {"webpush": [], "ntfy": []}
    assert not any(k.startswith("telemetry:notify_once") for k in rc.strings)


def test_a_games_notice_is_accepted_and_delivered(client, rc, sent, identity):
    identity["prefs"]["sam"] = {"games": True}
    body = {**LINKED, "user": "sam", "category": "games", "kind": "game_score", "title": "New high score",
            "data": {"url": "/family?tab=games&play=space-invaders"}}
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body)
    assert resp.status_code == 200
    assert resp.json()["ntfy"] is True
    assert sent["ntfy"]
    assert _outbox(client, "sam")[-1]["category"] == "games"


def test_a_games_notice_the_person_turned_off_is_dropped(client, rc, sent, identity):
    identity["prefs"]["sam"] = {"games": False}
    body = {**LINKED, "user": "sam", "category": "games", "kind": "game_score", "title": "New high score"}
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body).json()
    assert resp["dropped"] == "preference"
    assert _outbox(client, "sam") == []
    assert sent == {"webpush": [], "ntfy": []}


def test_sos_is_delivered_even_with_family_safety_off(client, rc, sent, identity):
    identity["prefs"]["sam"] = {"family_safety": False}
    sos = {**LINKED, "user": "sam", "category": "family_safety", "priority": 5, "title": "SOS from Alex"}
    assert "dropped" not in client.post("/api/telemetry/notify", headers=HEADERS, json=sos).json()
    calm = {**sos, "priority": 3, "title": "Battery low"}
    assert client.post("/api/telemetry/notify", headers=HEADERS, json=calm).json()["dropped"] == "preference"
    assert [n["title"] for n in _outbox(client, "sam")] == ["SOS from Alex"]


def test_guardian_apps_can_be_turned_off_but_an_urgent_flag_still_comes_through():
    off = {"guardian_apps": False}
    assert notices.wanted(off, "guardian_apps", 3) is False
    assert notices.wanted(off, "guardian_apps", 4) is False
    # Self-harm and exploitation flags are ALWAYS_ON at priority 5.
    assert notices.wanted(off, "guardian_apps", 5) is True


def test_family_safety_and_guardian_apps_are_independent_switches():
    assert notices.wanted({"guardian_apps": False}, "family_safety", 3) is True
    assert notices.wanted({"family_safety": False}, "guardian_apps", 3) is True


def test_preferences_are_cached_briefly(client, rc, sent, identity):
    for _ in range(3):
        client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "x"})
    assert identity["calls"].count("/api/internal/push/preferences") == 1
    assert identity["calls"].count("/api/internal/push/topic") == 1


def test_admins_fan_out_to_every_admin(client, rc, sent, identity):
    identity["admins"] = ["alex", "kate"]
    body = {**LINKED, "user": "@admins", "category": "admin", "title": "Disk nearly full", "once": "disk:root"}
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body).json()
    assert set(resp["recipients"]) == {"alex", "kate"}
    assert sent["webpush"] == ["alex", "kate"]
    assert [t for t, _ in sent["ntfy"]] == ["jarvis-alex-secret", "jarvis-kate-secret"]
    again = client.post("/api/telemetry/notify", headers=HEADERS, json=body).json()
    assert all(r == {"duplicate": True} for r in again["recipients"].values())


def test_a_system_notice_never_reaches_a_non_admin(client, rc, sent, identity):
    """Outage, network and error notices are for admins, whoever a sender named."""
    identity["admins"] = ["alex"]
    body = {**LINKED, "user": "sam", "category": "admin", "title": "The internet is down"}
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body).json()
    assert resp["dropped"] == "not_admin"
    assert sent["webpush"] == [] and sent["ntfy"] == [] and _outbox(client, "sam") == []
    to_admin = client.post("/api/telemetry/notify", headers=HEADERS, json={**body, "user": "Alex"}).json()
    assert set(to_admin["recipients"]) == {"alex"}
    # Other categories still go to the person named.
    family = client.post("/api/telemetry/notify", headers=HEADERS,
                         json={**LINKED, "user": "sam", "category": "home", "title": "Garage left open"}).json()
    assert "dropped" not in family and sent["webpush"][-1] == "sam"


def test_admins_unresolvable_is_503(client, rc, sent):
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "@admins", "title": "x"})
    assert resp.status_code == 503


def test_a_parents_only_notice_never_reaches_a_minor(client, rc, sent, identity):
    """Updates, system and ops notices are for parents: a minor gets nothing."""
    identity["users"] = [
        {"username": "sam", "is_minor": False},
        {"username": "leo", "is_minor": True},
    ]
    body = {**LINKED, "user": "leo", "category": "app_updates", "title": "Jarvis app 2.4.1 is available",
            "audience": "parents"}
    assert client.post("/api/telemetry/notify", headers=HEADERS, json=body).json() == {
        "status": "SUCCESS", "dropped": "audience"}
    assert sent == {"webpush": [], "ntfy": []} and _outbox(client, "leo") == []

    to_parent = client.post("/api/telemetry/notify", headers=HEADERS, json={**body, "user": "sam"}).json()
    assert "dropped" not in to_parent and sent["webpush"] == ["sam"]


def test_a_parents_only_notice_to_admins_skips_a_minor(client, rc, sent, identity):
    identity["admins"] = ["alex", "teen_admin"]
    identity["users"] = [
        {"username": "alex", "is_minor": False},
        {"username": "teen_admin", "is_minor": True},
    ]
    body = {**LINKED, "user": "@admins", "category": "admin", "title": "The internet is down", "audience": "parents"}
    recipients = client.post("/api/telemetry/notify", headers=HEADERS, json=body).json()["recipients"]
    assert recipients["teen_admin"] == {"dropped": "audience"}
    assert "dropped" not in recipients["alex"]
    assert sent["webpush"] == ["alex"]


def test_an_unknown_audience_is_refused(client, rc, sent):
    resp = client.post("/api/telemetry/notify", headers=HEADERS,
                       json={**LINKED, "user": "sam", "title": "x", "audience": "kids"})
    assert resp.status_code == 422
    assert sent == {"webpush": [], "ntfy": []}


def test_a_parents_only_notice_is_refused_when_identity_cannot_say(client, rc, sent):
    """Never deliver blind: an unreadable role list refuses the notice."""
    resp = client.post("/api/telemetry/notify", headers=HEADERS,
                       json={**LINKED, "user": "sam", "title": "x", "audience": "parents"})
    assert resp.status_code == 503
    assert sent == {"webpush": [], "ntfy": []} and _outbox(client, "sam") == []


def test_unreachable_identity_still_delivers_to_the_outbox(client, rc, sent):
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "x"}).json()
    assert resp["ntfy"] is False and sent["webpush"] == ["sam"]
    assert len(_outbox(client, "sam")) == 1


def test_ntfy_failure_does_not_fail_the_request_and_logs_once(client, rc, identity, monkeypatch, caplog):
    async def send(user, title, body, data=None, **_):
        return {}

    monkeypatch.setattr("services.telemetry.main.push.send_to_user", send)
    monkeypatch.setattr(ntfy, "NTFY_TOKEN", "tk_test")
    monkeypatch.setattr(ntfy, "NTFY_URL", "http://127.0.0.1:9")
    with caplog.at_level(logging.WARNING, logger="telemetry.ntfy"):
        for title in ("one", "two"):
            resp = client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": title})
            assert resp.status_code == 200 and resp.json()["ntfy"] is False
    assert len([r for r in caplog.records if "ntfy publish failed" in r.getMessage()]) == 1
    assert [n["title"] for n in _outbox(client, "sam")] == ["one", "two"]


async def test_publish_sends_the_notice_as_the_message(monkeypatch):
    received = []

    async def handler(request):
        received.append((request.headers.get("Authorization"), await request.json()))
        return web.json_response({"id": "abc", "event": "message"})

    server_app = web.Application()
    server_app.router.add_post("/", handler)
    async with TestServer(server_app) as server:
        monkeypatch.setattr(ntfy, "NTFY_URL", str(server.make_url("")).rstrip("/"))
        monkeypatch.setattr(ntfy, "NTFY_TOKEN", "tk_test")
        notice = {"id": "n1", "title": "Leak", "category": "home", "priority": 5, "created_at": "t"}
        async with aiohttp.ClientSession() as session:
            assert await ntfy.publish(session, "jarvis-kate-x", notice) is True
    auth, body = received[0]
    assert auth == "Bearer tk_test"
    assert body["topic"] == "jarvis-kate-x" and body["priority"] == 5
    assert body["title"] == "Leak" and body["tags"] == ["home"]
    assert json.loads(body["message"]) == notice


async def test_publish_without_a_token_does_nothing(monkeypatch):
    monkeypatch.setattr(ntfy, "NTFY_TOKEN", "")
    async with aiohttp.ClientSession() as session:
        assert await ntfy.publish(session, "t", {"id": "n"}) is False


async def test_oversized_notices_are_not_published(monkeypatch):
    monkeypatch.setattr(ntfy, "NTFY_TOKEN", "tk_test")
    async with aiohttp.ClientSession() as session:
        assert await ntfy.publish(session, "t", {"id": "n", "data": {"x": "y" * 5000}}) is False


def test_the_topic_is_cached_for_ten_minutes(client, rc, sent, identity, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(notices.time, "monotonic", lambda: now[0])
    client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "x"})
    now[0] += notices.TOPIC_CACHE_SECONDS - 1
    client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "x"})
    assert identity["calls"].count("/api/internal/push/topic") == 1
    now[0] += 2
    client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "x"})
    assert identity["calls"].count("/api/internal/push/topic") == 2


def test_a_failed_outbox_write_does_not_mark_the_notice_sent(rc, sent, identity, monkeypatch):
    """The ``once`` key is released, so the sender's retry is delivered."""
    import asyncio

    real = notices.store.push_notification
    failures = [1]

    async def flaky(rc_, user, notification):
        if failures:
            failures.pop()
            raise ConnectionError("redis went away")
        await real(rc_, user, notification)

    monkeypatch.setattr(notices.store, "push_notification", flaky)
    fields = notices.parse({**LINKED, "user": "sam", "category": "bible", "title": "Read Psalm 23", "once": "bible:1"})

    async def run():
        with pytest.raises(ConnectionError):
            await notices.deliver(rc, None, "sam", fields)
        assert not any(k.startswith("telemetry:notify_once") for k in rc.strings)
        retry = await notices.deliver(rc, None, "sam", fields)
        assert retry.get("duplicate") is None and sent["webpush"] == ["sam"]
        assert await notices.deliver(rc, None, "sam", fields) == {"duplicate": True}

    asyncio.run(run())


def test_a_replacing_notice_supersedes_unread_ones_with_its_tag(client, rc, sent, identity):
    base = {**LINKED, "user": "sam", "category": "family_safety", "tag": "screen-time:chores-approved:sam", "replace": True}
    client.post("/api/telemetry/notify", headers=HEADERS, json={**base, "title": "Chore approved"})
    client.post("/api/telemetry/notify", headers=HEADERS, json={**LINKED, "user": "sam", "title": "Other", "tag": "other"})
    client.post("/api/telemetry/notify", headers=HEADERS, json={**base, "title": "2 chores approved today"})
    titles = [n["title"] for n in _outbox(client, "sam")]
    assert titles.count("Chore approved") == 0 and "2 chores approved today" in titles and "Other" in titles


def test_a_data_only_signal_goes_to_the_phone_only(client, rc, sent, identity):
    """A screen-time refresh signal (a parent changed a child's rules) is for
    the phone to act on: it reaches the push stream and nothing else."""
    body = {**LINKED, "user": "sam", "category": "family_safety", "kind": "screen_time_refresh",
            "title": "Screen time updated", "body": "A parent changed your screen time settings.",
            "priority": 2, "tag": "screen-time:rules:sam", "replace": True, "signal": True}
    resp = client.post("/api/telemetry/notify", headers=HEADERS, json=body)
    assert resp.status_code == 200
    assert resp.json()["signal"] is True and resp.json()["ntfy"] is True
    assert _outbox(client, "sam") == []
    assert sent["webpush"] == []
    topic, notice = sent["ntfy"][0]
    assert topic == "jarvis-sam-secret"
    assert notice["kind"] == "screen_time_refresh" and notice["signal"] is True
    assert notice["tag"] == "screen-time:rules:sam" and notice["id"]


def test_signal_must_be_exactly_true():
    fields = notices.parse({**LINKED, "user": "sam", "title": "x", "signal": "yes"})
    assert fields["signal"] is False
