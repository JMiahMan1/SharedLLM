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

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, ex=None, nx=False):
        self.strings[key] = value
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
