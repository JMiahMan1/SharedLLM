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
    await record_missed(redis, aid, targets, backoff_s=60, emergency_bypass=True)

    entry = _entry(redis, aid)
    assert entry["id"] == aid
    assert entry["targets"] == targets
    assert entry["attempts"] == 0
    assert entry["emergency_bypass"] is True
    assert time.time() < entry["retry_at"] <= time.time() + 61


@pytest.mark.asyncio
async def test_due_entries_only_returns_past_retry_and_not_yet_retried(redis):
    aid = new_id()
    await record_missed(redis, aid, [{"entity_id": "a", "label": "A", "why": "x"}], backoff_s=60)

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

    # Already retried (attempts >= 1): not due again.
    redis.strings[OUTBOX_PREFIX + aid] = json.dumps({
        "id": aid, "targets": [{"entity_id": "a", "label": "A", "why": "x"}],
        "retry_at": time.time() - 1, "attempts": 1, "emergency_bypass": False, "digest_sent": False,
    })
    assert await due_entries(redis) == []


@pytest.mark.asyncio
async def test_process_outbox_retries_each_missed_target_once(redis):
    aid = new_id()
    targets = [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
        {"entity_id": "media_player.den", "label": "Den TV", "why": "failed"},
    ]
    await record_missed(redis, aid, targets, backoff_s=0)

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
    # Den still missed: reported for the digest.
    assert summary["still_missed"] == ["Den TV"]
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
    ], backoff_s=0)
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
    ], backoff_s=0)

    seen_attempts = []

    async def retry_one(_announce_id, target, entry=None):
        # During the pass, the persisted attempts must still be 0.
        seen_attempts.append(_entry(redis, aid)["attempts"])
        return False

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        return None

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
    ], backoff_s=0)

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
    ], backoff_s=0)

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
    ], backoff_s=0)

    async def retry_one(_announce_id, target, entry=None):
        raise RetryDeferred("quiet hours")

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        raise AssertionError("digest must not be sent on deferral")

    summary = await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    # Deferred: attempt not consumed, entry still pending.
    entry = _entry(redis, aid)
    assert entry["attempts"] == 0
    assert summary["delivered_now"] == 0
    assert "Kitchen Speaker" in summary["still_missed"]


@pytest.mark.asyncio
async def test_delivered_keys_get_ttl(redis):
    aid = new_id()
    await record_missed(redis, aid, [
        {"entity_id": "media_player.kitchen", "label": "Kitchen Speaker", "why": "unavailable"},
    ], backoff_s=0)

    async def retry_one(_announce_id, target, entry=None):
        return True

    async def deliver_digest(_announce_id, missed, emergency_bypass):
        return None

    await process_outbox(redis, retry_one=retry_one, deliver_digest=deliver_digest)
    from services.execution.announce_outbox import DELIVERED_PREFIX
    assert redis.expires.get(DELIVERED_PREFIX + aid) == 86400


def test_main_announce_outbox_wiring():
    # Regression: main.py uses background outbox loop and stored payload, not inline process_outbox.
    with open("services/execution/main.py") as f:
        src = f.read()
    # Issue 1: dedicated background loop started in lifespan.
    assert "async def announce_outbox_loop(" in src
    assert "asyncio.create_task(announce_outbox_loop())" in src
    # Issue 1: do not call process_outbox inside _announce_fan_out.
    # The only process_outbox call should be in the outbox helper/loop.
    fanout_start = src.find("async def _announce_fan_out(")
    fanout_end = src.find("async def _announce_one(")
    fanout = src[fanout_start:fanout_end]
    assert "process_outbox(" not in fanout
    # Issue 2: original payload persisted.
    assert '"message": req.message' in fanout
    assert '"voice": req.voice' in fanout
    assert '"tts_engine": req.tts_engine' in fanout
    assert '"user": ctx.user' in fanout
    assert "payload=payload" in fanout
    # Issue 3: only targets_for_speech are recorded as missed.
    assert "for eid in targets_for_speech:" in fanout
    assert "Quiet-hours-suppressed targets" in fanout
    # Issue 7: digest addressed to @admins (parents/admins), not ctx.user.
    assert '"@admins"' in src
    assert "Announcement not delivered" in src


def test_retry_one_honors_quiet_hours_in_main():
    # Regression: retry_one re-checks quiet hours with emergency_bypass from entry.
    with open("services/execution/main.py") as f:
        src = f.read()
    assert "RetryDeferred" in src
    assert "emergency_bypass=emergency_bypass" in src
    assert "Honor quiet hours on retry" in src
