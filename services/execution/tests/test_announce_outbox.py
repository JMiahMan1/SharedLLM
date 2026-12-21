"""The announcement failure retry outbox: retry once, then tell the parent."""
from __future__ import annotations

import json
import time

import pytest

from services.execution.announce_outbox import (
    DEFAULT_BACKOFF_S,
    OUTBOX_PREFIX,
    due_entries,
    is_delivered,
    mark_delivered,
    new_id,
    process_outbox,
    record_missed,
)


class FakeRedis:
    """In-memory Redis double matching the outbox's subset of commands."""

    def __init__(self):
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.expires: dict[str, int] = {}
        self.deleted: list[str] = []

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, ex=None, nx=False):
        self.strings[key] = value
        if ex is not None:
            self.expires[key] = int(ex)
        return True

    async def delete(self, key):
        self.deleted.append(key)
        self.strings.pop(key, None)
        self.sets.pop(key, None)
        self.expires.pop(key, None)
        return 1

    async def expire(self, key, ttl):
        self.expires[key] = int(ttl)
        return True

    async def sismember(self, key, member):
        return member in self.sets.get(key, set())

    async def sadd(self, key, *members):
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(members)
        return len(bucket) - before

    async def scan_iter(self, match="*", count=100):
        prefix = match.rstrip("*")
        for key in list(self.strings):
            if key.startswith(prefix):
                yield key

    async def aclose(self):
        return None


@pytest.fixture
def redis():
    return FakeRedis()


def _entry(redis, announce_id):
    raw = redis.strings.get(OUTBOX_PREFIX + announce_id)
    return json.loads(raw) if raw else None


@pytest.mark.asyncio
async def test_record_missed_stores_entry_for_one_retry(redis):
    aid = new_id()
    targets = [{"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"}]
    await record_missed(redis, aid, targets, backoff_s=60, emergency_bypass=True, payload={"message": "Test"})

    entry = _entry(redis, aid)
    assert entry["id"] == aid
    assert entry["targets"] == targets
    assert entry["attempts"] == 0
    assert entry["emergency_bypass"] is True
    assert time.time() < entry["retry_at"] <= time.time() + 61


@pytest.mark.asyncio
async def test_due_entries_only_returns_past_retry_and_not_yet_retried(redis):
    aid = new_id()
    await record_missed(redis, aid, [{"entity_id": "a", "label": "A", "why": "x"}], backoff_s=60, payload={"message": "Test"})

    # Not due yet.
    assert await due_entries(redis) == []

    # Force the retry time into the past.
    redis.strings[OUTBOX_PREFIX + aid] = json.dumps({
        "id": aid, "targets": [{"entity_id": "a", "label": "A", "why": "x"}],
        "retry_at": time.time() - 1, "attempts": 0, "emergency_bypass": False, "digest_sent": False,
    })
    due = await due_entries(redis)
    assert len(due) == 1
    assert due[0][0] == aid

    # Already retried (attempts >= 1) with digest pending: due for digest retry.
    redis.strings[OUTBOX_PREFIX + aid] = json.dumps({
        "id": aid, "targets": [{"entity_id": "a", "label": "A", "why": "x"}],
        "retry_at": time.time() - 1, "attempts": 1, "emergency_bypass": False, "digest_sent": False,
    })
    due = await due_entries(redis)
    assert len(due) == 1

    # Digest already sent: not due again.
    redis.strings[OUTBOX_PREFIX + aid] = json.dumps({
        "id": aid, "targets": [{"entity_id": "a", "label": "A", "why": "x"}],
        "retry_at": time.time() - 1, "attempts": 1, "emergency_bypass": False, "digest_sent": True,
    })
    assert await due_entries(redis) == []


@pytest.mark.asyncio
async def test_process_outbox_retries_each_missed_target_once(redis):
    aid = new_id()
    targets = [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
        {"entity_id": "media_player.den", "label": "Den TV", "why": "failed"},
    ]
    await record_missed(redis, aid, targets, backoff_s=0, payload={"message": "Test"})

    calls = []

    async def retry_one(_announce_id, target):
        calls.append(target["entity_id"])
        return target["entity_id"] == "media_player.kitchen"  # kitchen recovers, den does not

    digest = []
    async def deliver_digest(_announce_id, missed, emergency_bypass):
        digest.append((missed, emergency_bypass))

    summary = await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert calls == ["media_player.kitchen", "media_player.den"]
    # Kitchen was delivered: recorded, never retried again.
    assert await is_delivered(redis, aid, "media_player.kitchen") is True
    # Digest was delivered for the genuinely missed target, so the entry is handled.
    assert digest == [([{"entity_id": "media_player.den", "label": "Den TV", "why": "failed"}], False)]
    # Issue 4: digest just delivered and entry deleted => not "still missed".
    assert summary["still_missed"] == []
    assert summary["retried"] == 2
    assert summary["delivered_now"] == 1
    assert digest == [([{"entity_id": "media_player.den", "label": "Den TV", "why": "failed"}], False)]

    # Bounded: a second pass does not retry (attempts already 1).
    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert calls == ["media_player.kitchen", "media_player.den"]  # no new calls


@pytest.mark.asyncio
async def test_process_outbox_skips_already_delivered_targets(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, payload={"message": "Test"})
    # Already delivered: idempotent, never announce twice.
    await mark_delivered(redis, aid, "media_player.kitchen")

    calls = []
    async def retry_one(_announce_id, target):
        calls.append(target["entity_id"])
        return True
    digest = []
    async def deliver_digest(_announce_id, missed, emergency_bypass):
        digest.append(missed)

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert calls == []  # nothing retried: already delivered
    assert digest == []  # nothing still missed: no digest


@pytest.mark.asyncio
async def test_default_backoff_is_five_minutes():
    assert DEFAULT_BACKOFF_S == 300


@pytest.mark.asyncio
async def test_new_id_is_unique():
    assert new_id() != new_id()


@pytest.mark.asyncio
async def test_record_missed_stores_payload_and_ttl(redis):
    aid = new_id()
    targets = [{"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"}]
    payload = {"message": "Dinner is ready", "voice": "af_nicole", "tts_engine": "kokoro",
               "user": "alex", "emergency_bypass": False}
    await record_missed(redis, aid, targets, backoff_s=60, emergency_bypass=False, payload=payload)

    entry = _entry(redis, aid)
    assert entry["payload"] == payload
    # TTL is bounded.
    assert redis.expires.get(OUTBOX_PREFIX + aid) == 86400


@pytest.mark.asyncio
async def test_process_outbox_passes_entry_with_original_payload(redis):
    aid = new_id()
    payload = {"message": "Original message", "voice": "v1", "tts_engine": "kokoro",
               "user": "alex", "emergency_bypass": True, "user_context": {"user": "alex"}}
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, emergency_bypass=True, payload=payload)

    seen = {}

    async def retry_one(_announce_id, target, entry):
        seen["target"] = target
        seen["entry"] = entry
        return True

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise AssertionError("no digest expected")

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert seen["entry"]["payload"]["message"] == "Original message"
    assert seen["entry"]["emergency_bypass"] is True
    assert seen["target"]["entity_id"] == "media_player.kitchen"


@pytest.mark.asyncio
async def test_attempts_updated_after_retry_pass_finishes(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.a", "label": "A", "why": "x"},
        {"entity_id": "media_player.b", "label": "B", "why": "x"},
    ], backoff_s=0, payload={"message": "Test"})

    seen_attempts = []

    async def retry_one(_announce_id, target, entry=None):
        # During the pass, the persisted attempts must still be 0.
        seen_attempts.append(_entry(redis, aid)["attempts"])
        return False

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise RuntimeError("digest failed")

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    # Both retries saw attempts==0 during the pass.
    assert seen_attempts == [0, 0]
    # After the pass finishes, attempts is incremented.
    assert _entry(redis, aid)["attempts"] == 1


@pytest.mark.asyncio
async def test_digest_not_marked_sent_when_delivery_fails(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.den", "label": "Den TV", "why": "failed"},
    ], backoff_s=0, payload={"message": "Test"})

    async def retry_one(_announce_id, target, entry=None):
        return False

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise RuntimeError("digest failed")

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    # Digest failed: must NOT be marked sent.
    from services.execution.announce_outbox import DELIVERED_PREFIX
    assert "1" not in redis.sets.get(DELIVERED_PREFIX + aid + ":digest", set())
    # Entry remains (still missed) and attempts consumed by the retry pass.
    assert _entry(redis, aid)["attempts"] == 1
    assert _entry(redis, aid)["digest_sent"] is False


@pytest.mark.asyncio
async def test_completed_entry_deleted_after_full_delivery(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, payload={"message": "Test"})

    async def retry_one(_announce_id, target, entry=None):
        return True

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise AssertionError("no digest")

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    # Fully delivered: entry deleted to bound Redis.
    assert _entry(redis, aid) is None
    assert (OUTBOX_PREFIX + aid) in redis.deleted


@pytest.mark.asyncio
async def test_retry_deferred_does_not_consume_attempt(redis):
    from services.execution.announce_outbox import RetryDeferred

    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, payload={"message": "Test"})

    async def retry_one(_announce_id, target, entry=None):
        raise RetryDeferred("quiet hours")

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise AssertionError("digest must not be sent on deferral")

    summary = await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    # Deferred: attempt not consumed, entry still pending.
    entry = _entry(redis, aid)
    assert entry["attempts"] == 0
    assert summary["delivered_now"] == 0
    # Quiet-hours deferral is not a genuine failure (issue 4).
    assert "Kitchen Speaker" not in summary["still_missed"]


@pytest.mark.asyncio
async def test_delivered_keys_get_ttl(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, payload={"message": "Test"})

    async def retry_one(_announce_id, target, entry=None):
        return True

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        return None

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    from services.execution.announce_outbox import DELIVERED_PREFIX
    assert redis.expires.get(DELIVERED_PREFIX + aid) == 86400



@pytest.mark.asyncio
async def test_retry_one_defers_during_quiet_hours_and_uses_target_room(monkeypatch):
    """Behavioral: retry_one (from main) defers on quiet hours and passes target room."""
    from services.execution import announce_outbox as outbox
    from services.execution import main as exec_main

    captured = {}

    async def fake_process_outbox(redis, *, retry_one, deliver_digest):
        captured["retry_one"] = retry_one
        captured["deliver_digest"] = deliver_digest
        return {"retried": 0, "delivered_now": 0, "still_missed": []}

    monkeypatch.setattr(outbox, "process_outbox", fake_process_outbox)

    async def fake_fetch_settings(client):
        return {"quiet_hours_window": '{"start": 0, "end": 23}'}

    monkeypatch.setattr("services.common.quiet_hours.fetch_settings", fake_fetch_settings)
    monkeypatch.setattr("services.common.quiet_hours.cached_settings", lambda: {})

    # Make Redis.from_url return our fake redis.
    class _FakeRedis(FakeRedis):
        @classmethod
        def from_url(cls, *a, **k):
            return cls()

    monkeypatch.setattr("redis.asyncio.Redis", _FakeRedis)

    # get_client async context manager
    class _Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False

    class _GetClient:
        def __call__(self):
            return _Client()
        async def __aenter__(self):
            return _Client()
        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr("services.common.http.get_client", lambda: _Client())

    await exec_main._process_announce_outbox_once()
    retry_one = captured["retry_one"]

    # Quiet hours active: retry_one must defer (not attempt delivery).
    called = {"announce": 0}

    async def fake_announce_one(req):
        called["announce"] += 1
        return type("R", (), {"status": "SUCCESS"})()

    monkeypatch.setattr(exec_main, "_announce_one", fake_announce_one)
    # Force is_quiet_hours to return True when room is passed.
    seen = {}

    def spy_is_quiet_hours(*args, **kwargs):
        seen["kwargs"] = kwargs
        return True

    monkeypatch.setattr("services.common.quiet_hours.is_quiet_hours", spy_is_quiet_hours)

    entry = {
        "emergency_bypass": False,
        "payload": {"message": "Dinner", "user": "alex", "room": "kitchen",
                    "user_context": {"user": "alex"}},
    }
    target = {"entity_id": "media_player.kitchen", "label": "Kitchen", "room": "nursery"}
    with pytest.raises(outbox.RetryDeferred):
        await retry_one("aid1", target, entry)
    assert called["announce"] == 0
    assert seen["kwargs"]["room"] == "nursery"  # target room wins
    assert seen["kwargs"]["emergency_bypass"] is False


@pytest.mark.asyncio
async def test_deliver_digest_sends_to_admins_and_defers_on_quiet_hours(monkeypatch):
    """Behavioral: deliver_digest (from main) targets @admins and defers during quiet hours."""
    from services.execution import announce_outbox as outbox
    from services.execution import main as exec_main

    captured = {}

    async def fake_process_outbox(redis, *, retry_one, deliver_digest):
        captured["deliver_digest"] = deliver_digest
        return {"retried": 0, "delivered_now": 0, "still_missed": []}

    monkeypatch.setattr(outbox, "process_outbox", fake_process_outbox)
    monkeypatch.setattr("services.common.quiet_hours.fetch_settings", lambda client: _async_return({}))
    monkeypatch.setattr("services.common.quiet_hours.cached_settings", lambda: {})

    class _FakeRedis(FakeRedis):
        @classmethod
        def from_url(cls, *a, **k):
            return cls()
    monkeypatch.setattr("redis.asyncio.Redis", _FakeRedis)

    class _Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr("services.common.http.get_client", lambda: _Client())

    await exec_main._process_announce_outbox_once()
    deliver_digest = captured["deliver_digest"]

    sent = []
    async def fake_send(payload, **kw):
        sent.append(payload)
        return True
    monkeypatch.setattr("services.common.notify.send", fake_send)

    # Quiet hours -> defers (raises).
    monkeypatch.setattr("services.common.quiet_hours.is_quiet_hours", lambda **kw: True)
    with pytest.raises(outbox.RetryDeferred):
        await deliver_digest("aid1", [{"label": "Den TV"}], False)
    assert sent == []

    # Not quiet -> sends to @admins (parents digest).
    monkeypatch.setattr("services.common.quiet_hours.is_quiet_hours", lambda **kw: False)
    await deliver_digest("aid1", [{"label": "Den TV"}], False)
    assert len(sent) == 1
    assert sent[0]["user"] == "@admins"
    assert "Announcement not delivered" in sent[0]["title"]
    assert "Den TV" in sent[0]["body"]


async def _async_return(value):
    return value


@pytest.mark.asyncio
async def test_record_missed_stores_expires_at(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=60, payload={"message": "Test"})
    entry = _entry(redis, aid)
    now = time.time()
    assert now + 86300 <= entry["expires_at"] <= now + 86500
    assert redis.expires.get(OUTBOX_PREFIX + aid) == 86400


@pytest.mark.asyncio
async def test_deferred_resave_uses_remaining_ttl_not_full(redis):
    # Issue 3: deferral must not extend TTL indefinitely.
    from services.execution.announce_outbox import RetryDeferred

    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, payload={"message": "Test"})

    # Simulate an entry that is already close to expiry.
    entry = _entry(redis, aid)
    entry["expires_at"] = time.time() + 120
    entry["retry_at"] = time.time() - 1
    entry["next_attempt"] = time.time() - 1
    redis.strings[OUTBOX_PREFIX + aid] = json.dumps(entry)

    async def retry_one(_announce_id, target, entry=None):
        raise RetryDeferred("quiet hours")

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise AssertionError("no digest")

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    saved = _entry(redis, aid)
    assert saved is not None
    # Remaining TTL should be bounded near 120s, not reset to 86400.
    ttl = redis.expires.get(OUTBOX_PREFIX + aid)
    assert ttl is not None
    assert ttl <= 121
    assert ttl >= 1
    # expires_at preserved (not extended).
    assert saved["expires_at"] <= time.time() + 121


@pytest.mark.asyncio
async def test_expired_entry_is_deleted_not_resaved(redis):
    # Issue 3: expired entries are deleted instead of being retried forever.
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0, payload={"message": "Test"})
    entry = _entry(redis, aid)
    entry["expires_at"] = time.time() - 10
    entry["retry_at"] = time.time() - 5
    entry["next_attempt"] = time.time() - 5
    redis.strings[OUTBOX_PREFIX + aid] = json.dumps(entry)

    called = {"n": 0}

    async def retry_one(_announce_id, target, entry=None):
        called["n"] += 1
        return True

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        return None

    summary = await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert called["n"] == 0
    assert _entry(redis, aid) is None
    assert (OUTBOX_PREFIX + aid) in redis.deleted
    assert summary["still_missed"] == []


@pytest.mark.asyncio
async def test_still_missed_excludes_quiet_hours_deferral_but_keeps_failures(redis):
    # Issue 4: deferred for quiet hours is not "still missed"; genuine failures are.
    from services.execution.announce_outbox import RetryDeferred

    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
        {"entity_id": "media_player.den", "label": "Den TV", "why": "failed"},
    ], backoff_s=0, payload={"message": "Test"})

    async def retry_one(_announce_id, target, entry=None):
        if target["entity_id"] == "media_player.kitchen":
            raise RetryDeferred("quiet hours")
        return False  # genuine failure

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise AssertionError("no digest on deferral")

    summary = await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert "Kitchen Speaker" not in summary["still_missed"]
    assert "Den TV" in summary["still_missed"]
    entry = _entry(redis, aid)
    assert entry["attempts"] == 0  # deferral kept attempt


@pytest.mark.asyncio
async def test_still_missed_excludes_digest_quiet_hours_deferral(redis):
    # Issue 4: digest deferred for quiet hours => not "still missed".
    from services.execution.announce_outbox import RetryDeferred

    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.den", "label": "Den TV", "why": "failed"},
    ], backoff_s=0, payload={"message": "Test"})

    async def retry_one(_announce_id, target, entry=None):
        return False  # genuine failure

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise RetryDeferred("quiet hours")

    summary = await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    assert summary["still_missed"] == []
    entry = _entry(redis, aid)
    assert entry is not None
    assert entry["attempts"] == 1
    assert entry["digest_sent"] is False
