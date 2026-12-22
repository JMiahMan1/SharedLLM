"""The "why did this not fire" trace (services/gateway/diagnostics_routes.py).

One view over the automation run history, the announce outbox and the push
outbox. The tests here cover the verdict wording, the visibility rules each
leg follows (owner/household/target_user for timers, audience for
announcements, owner for push), the payload sanitization that keeps hub
credentials out of the answer, and the route's auth and id validation.
"""
import json
import sys
import time
import types
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from services.gateway import diagnostics_routes as dr


def _timer(tid="t1", user="alice", expires=None, **extra):
    if expires is None:
        expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    elif not isinstance(expires, str):
        expires = expires.isoformat()
    base = {
        "id": tid,
        "user_id": user,
        "type": "alarm",
        "title": "Test timer",
        "expires_at": expires,
        "active": True,
        "recurrence": None,
        "target_device": "media_kitchen",
        "duration_sec": 600,
        "scope": "user",
    }
    base.update(extra)
    return base


def _outbox_entry(aid="aaa1", *, attempts=0, retry_in=300, payload=None, missed=None):
    now = time.time()
    entry = {
        "id": aid,
        "targets": [{"entity_id": "media_kitchen", "label": "Kitchen", "why": "speaker offline"}],
        "retry_at": now + retry_in,
        "next_attempt": now + retry_in,
        "backoff_s": 300,
        "attempts": attempts,
        "emergency_bypass": False,
        "digest_sent": False,
        "expires_at": now + 86400,
    }
    if payload is not None:
        entry["payload"] = payload
    if missed is not None:
        entry["missed"] = missed
    return entry


async def _redis():
    import fakeredis

    return fakeredis.FakeAsyncRedis(decode_responses=True)


def _fake_gateway(monkeypatch, *, user="alice", is_admin=False, telemetry=None):
    """Stand in for services.gateway.main so the route can be called directly.

    The route resolves the gateway lazily (``from services.gateway import main
    as gateway``), so a stand-in module is enough; the real 23k-line main is
    never imported by these tests.
    """
    import services.gateway as gateway_pkg

    fake = types.ModuleType("services.gateway.main")

    async def _user_id_from_request(request):
        return user

    async def _caller_is_admin(request):
        return is_admin

    async def _telemetry_call(method, path, **kwargs):
        if telemetry is None:
            raise RuntimeError("telemetry is down")
        return telemetry

    fake._user_id_from_request = _user_id_from_request
    fake._caller_is_admin = _caller_is_admin
    fake._telemetry_call = _telemetry_call
    monkeypatch.setitem(sys.modules, "services.gateway.main", fake)
    monkeypatch.setattr(gateway_pkg, "main", fake, raising=False)
    return fake


# --------------------------------------------------------------- timer verdicts


def test_parked_timer_says_it_gave_up():
    timer = _timer(failed=True, attempts=5, last_error="HTTP 502: bad gateway")
    trace = dr.timer_trace(timer, [], datetime.now(UTC))
    assert "Gave up after 5 attempts" in trace
    assert "HTTP 502" in trace


def test_invalid_target_timer_says_it_will_never_fire():
    timer = _timer(last_status="invalid_target", last_error="invalid target: target service not allowed: evil")
    trace = dr.timer_trace(timer, [], datetime.now(UTC))
    assert "Invalid dispatch target" in trace
    assert "will never fire" in trace


def test_retrying_timer_shows_the_attempt_budget():
    timer = _timer(attempts=2, last_error="ConnectionError: boom")
    trace = dr.timer_trace(timer, [], datetime.now(UTC))
    assert "2/5 attempts used" in trace
    assert "boom" in trace


def test_paused_timer_says_it_will_not_fire():
    trace = dr.timer_trace(_timer(active=False), [], datetime.now(UTC))
    assert "paused or inactive" in trace


def test_timer_that_has_not_come_due_says_so():
    future = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    trace = dr.timer_trace(_timer(expires=future), [], datetime.now(UTC))
    assert "Still scheduled" in trace


def test_past_due_timer_blames_the_automation_service():
    past = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    trace = dr.timer_trace(_timer(expires=past), [], datetime.now(UTC))
    assert "automation service may not be running" in trace


def test_unreadable_expiry_is_reported_not_guessed():
    trace = dr.timer_trace(_timer(expires="not-a-date"), [], datetime.now(UTC))
    assert "could not be read" in trace


def test_fired_one_time_timer_is_gone_but_its_history_speaks():
    history = [{"fired_at": "2026-12-20T10:00:00+00:00", "status": "success", "http_status": 200}]
    trace = dr.timer_trace(None, history, datetime.now(UTC))
    assert "Fired successfully and was removed" in trace


def test_missing_timer_and_history_say_nothing_was_found():
    assert dr.timer_trace(None, [], datetime.now(UTC)) == "No timer record or history found for this id."


# ----------------------------------------------------------- announce verdicts


def test_pending_announcement_says_retry_is_scheduled():
    entry = _outbox_entry(retry_in=300)
    trace = dr.announce_trace(entry, set(), False, time.time())
    assert "retry scheduled" in trace
    assert "Kitchen" in trace


def test_due_announcement_blames_the_outbox_loop():
    entry = _outbox_entry(retry_in=-10)
    trace = dr.announce_trace(entry, set(), False, time.time())
    assert "outbox loop has not run" in trace


def test_retried_announcement_with_digest_sent():
    entry = _outbox_entry(attempts=1, missed=[{"entity_id": "media_kitchen", "label": "Kitchen"}])
    trace = dr.announce_trace(entry, set(), True, time.time())
    assert "digest went to the parents" in trace


def test_retried_announcement_with_pending_digest():
    entry = _outbox_entry(attempts=1, missed=[{"entity_id": "media_kitchen", "label": "Kitchen"}])
    trace = dr.announce_trace(entry, set(), False, time.time())
    assert "digest is still pending" in trace


def test_retried_announcement_with_nothing_missed_is_bounded():
    entry = _outbox_entry(attempts=1)
    trace = dr.announce_trace(entry, {"media_kitchen"}, False, time.time())
    assert "bounded" in trace


# ------------------------------------------------------------ payload sanitizing


def test_safe_payload_drops_replay_credentials():
    payload = {
        "message": "Dinner is ready",
        "room": "kitchen",
        "user": "alice",
        "emergency_bypass": True,
        "user_context": {"ha_url": "http://homeassistant:8123", "ha_token": "secret-token"},
        "voice": "en_US",
    }
    safe = dr._safe_payload(payload)
    assert safe == {"message": "Dinner is ready", "room": "kitchen", "user": "alice", "emergency_bypass": True}
    assert "secret-token" not in json.dumps(safe)


def test_safe_payload_bounds_the_message():
    safe = dr._safe_payload({"message": "x" * 500, "user": "alice"})
    assert len(safe["message"]) == 200


# ----------------------------------------------------------------- automation leg


async def test_automation_section_shows_only_visible_timers():
    r = await _redis()
    await r.set("timer:alice:t1", json.dumps(_timer("t1", "alice")))
    await r.set("timer:__household__:t2", json.dumps(_timer("t2", "alice", scope="household")))
    await r.set("timer:bob:t3", json.dumps(_timer("t3", "bob", target_user="alice")))
    await r.set("timer:bob:t4", json.dumps(_timer("t4", "bob")))
    member = await dr._automation_section(r, user="alice", is_admin=False, timer_id=None, limit=20)
    assert {t["key"] for t in member["timers"]} == {"timer:alice:t1", "timer:__household__:t2", "timer:bob:t3"}
    admin = await dr._automation_section(r, user="root", is_admin=True, timer_id=None, limit=20)
    assert len(admin["timers"]) == 4


async def test_automation_section_history_is_newest_first_and_capped():
    r = await _redis()
    await r.set("timer:alice:t1", json.dumps(_timer("t1")))
    for i in range(3):
        await r.rpush("timer:alice:t1:history", json.dumps({"fired_at": f"2026-12-2{i}T10:00:00", "status": "retry"}))
    section = await dr._automation_section(r, user="alice", is_admin=False, timer_id=None, limit=2)
    history = section["timers"][0]["history"]
    assert len(history) == 2
    assert history[0]["fired_at"] == "2026-12-22T10:00:00"  # newest first
    assert history[1]["fired_at"] == "2026-12-21T10:00:00"


async def test_automation_section_focus_finds_record_and_history():
    r = await _redis()
    await r.set("timer:alice:t1", json.dumps(_timer("t1", failed=True, attempts=5, last_error="boom")))
    await r.rpush("timer:alice:t1:history", json.dumps({"fired_at": "2026-12-20T10:00:00", "status": "failed"}))
    section = await dr._automation_section(r, user="alice", is_admin=False, timer_id="t1", limit=20)
    assert len(section["timers"]) == 1
    assert section["timers"][0]["timer"]["id"] == "t1"
    assert "Gave up" in section["timers"][0]["trace"]


async def test_automation_section_focus_finds_history_of_a_fired_timer():
    # A one-time timer that fired is deleted; only its history survives.
    r = await _redis()
    await r.rpush("timer:alice:t9:history", json.dumps({"fired_at": "2026-12-20T10:00:00", "status": "success"}))
    section = await dr._automation_section(r, user="alice", is_admin=False, timer_id="t9", limit=20)
    assert len(section["timers"]) == 1
    assert section["timers"][0]["timer"] is None
    assert "Fired successfully" in section["timers"][0]["trace"]


async def test_automation_section_focus_notes_when_nothing_is_found():
    r = await _redis()
    section = await dr._automation_section(r, user="alice", is_admin=False, timer_id="nope", limit=20)
    assert section["timers"] == []
    assert "No timer or run history found" in section["note"]


async def test_automation_section_focus_does_not_leak_another_members_timer():
    r = await _redis()
    await r.set("timer:bob:t1", json.dumps(_timer("t1", "bob")))
    await r.rpush("timer:bob:t1:history", json.dumps({"fired_at": "2026-12-20T10:00:00", "status": "success"}))
    section = await dr._automation_section(r, user="alice", is_admin=False, timer_id="t1", limit=20)
    assert section["timers"] == []
    assert "note" in section


# ------------------------------------------------------------ announcements leg


def _payload(user="alice", **extra):
    payload = {"message": "Dinner is ready", "user": user, "room": "kitchen"}
    payload.update(extra)
    return payload


async def test_announcements_section_shows_only_the_callers_audience():
    r = await _redis()
    await r.set(dr.OUTBOX_PREFIX + "aaa1", json.dumps(_outbox_entry("aaa1", payload=_payload("alice"))))
    await r.set(dr.OUTBOX_PREFIX + "aaa2", json.dumps(_outbox_entry("aaa2", payload=_payload("bob"))))
    await r.set(dr.OUTBOX_PREFIX + "aaa3", json.dumps(_outbox_entry("aaa3")))  # legacy, no payload
    member = await dr._announcements_section(r, user="alice", is_admin=False, announce_id=None, limit=20)
    assert [e["id"] for e in member["entries"]] == ["aaa1"]
    admin = await dr._announcements_section(r, user="root", is_admin=True, announce_id=None, limit=20)
    assert {e["id"] for e in admin["entries"]} == {"aaa1", "aaa2", "aaa3"}


async def test_announcements_section_never_exposes_replay_credentials():
    r = await _redis()
    entry = _outbox_entry("aaa1", payload=_payload("alice", user_context={"ha_token": "secret-token"}))
    await r.set(dr.OUTBOX_PREFIX + "aaa1", json.dumps(entry))
    section = await dr._announcements_section(r, user="alice", is_admin=False, announce_id=None, limit=20)
    dumped = json.dumps(section)
    assert "secret-token" not in dumped
    assert "user_context" not in dumped
    assert section["entries"][0]["payload"]["message"] == "Dinner is ready"


async def test_announcements_section_marks_delivered_targets():
    r = await _redis()
    entry = _outbox_entry("aaa1", payload=_payload("alice"))
    entry["targets"].append({"entity_id": "media_hall", "label": "Hall", "why": "offline"})
    await r.set(dr.OUTBOX_PREFIX + "aaa1", json.dumps(entry))
    await r.sadd(dr.DELIVERED_PREFIX + "aaa1", "media_kitchen")
    section = await dr._announcements_section(r, user="alice", is_admin=False, announce_id=None, limit=20)
    targets = {t["entity_id"]: t["delivered"] for t in section["entries"][0]["targets"]}
    assert targets == {"media_kitchen": True, "media_hall": False}
    assert section["entries"][0]["delivered"] == ["media_kitchen"]


async def test_announcements_section_focus_and_missing_note():
    r = await _redis()
    await r.set(dr.OUTBOX_PREFIX + "aaa1", json.dumps(_outbox_entry("aaa1", payload=_payload("alice"))))
    found = await dr._announcements_section(r, user="alice", is_admin=False, announce_id="aaa1", limit=20)
    assert [e["id"] for e in found["entries"]] == ["aaa1"]
    missing = await dr._announcements_section(r, user="alice", is_admin=False, announce_id="gone", limit=20)
    assert missing["entries"] == []
    assert "No outbox entry found" in missing["note"]


# ------------------------------------------------------------------- push leg


async def test_push_section_trims_notifications_to_the_useful_fields():
    async def call():
        return {"status": "SUCCESS", "notifications": [{
            "id": "n1", "user": "alice", "category": "timer", "kind": "alarm", "title": "Timer",
            "body": "a long body", "priority": "high", "tag": "timer:t1:2026", "data": {"x": 1},
            "actions": [], "once": False, "created_at": "2026-12-20T10:00:00", "read": False,
        }]}

    section = await dr._push_section("alice", 20, call=call)
    assert section == {"notifications": [{
        "id": "n1", "kind": "alarm", "category": "timer", "title": "Timer",
        "tag": "timer:t1:2026", "created_at": "2026-12-20T10:00:00", "read": False,
    }]}


async def test_push_section_reports_telemetry_being_down_instead_of_failing():
    async def call():
        raise RuntimeError("connection refused")

    section = await dr._push_section("alice", 20, call=call)
    assert "error" in section
    assert "notifications" not in section


# ------------------------------------------------------------------ the route


@pytest.mark.asyncio
async def test_fire_trace_requires_authentication(monkeypatch):
    _fake_gateway(monkeypatch, user=None)
    with pytest.raises(HTTPException) as exc:
        await dr.fire_trace(request=object(), timer_id=None, announce_id=None, limit=20)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_fire_trace_rejects_ids_that_are_not_ids(monkeypatch):
    _fake_gateway(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        await dr.fire_trace(request=object(), timer_id="not an id!", announce_id=None, limit=20)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        await dr.fire_trace(request=object(), timer_id=None, announce_id="x" * 65, limit=20)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_fire_trace_assembles_all_three_legs(monkeypatch):
    r = await _redis()
    await r.set("timer:alice:t1", json.dumps(_timer("t1", failed=True, attempts=5, last_error="boom")))
    await r.set(dr.OUTBOX_PREFIX + "aaa1", json.dumps(
        _outbox_entry("aaa1", payload=_payload("alice", user_context={"ha_token": "secret-token"}))
    ))
    _fake_gateway(monkeypatch, telemetry={"status": "SUCCESS", "notifications": [
        {"id": "n1", "kind": "timer", "category": "timer", "title": "Timer", "tag": "t",
         "created_at": "2026-12-20T10:00:00", "read": True},
    ]})

    @asynccontextmanager
    async def fake_redis(ctx_r=None):
        yield r

    monkeypatch.setattr(dr, "_redis", fake_redis)
    result = await dr.fire_trace(request=object(), timer_id=None, announce_id=None, limit=20)
    assert result["status"] == "SUCCESS"
    assert result["generated_at"]
    assert "Gave up" in result["automation"]["timers"][0]["trace"]
    assert result["announcements"]["entries"][0]["id"] == "aaa1"
    assert "secret-token" not in json.dumps(result)
    assert len(result["push"]["notifications"]) == 1
