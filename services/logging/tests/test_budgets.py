"""Per-level budgets: a flood of INFO cannot evict warnings, errors or audit."""
import json
import time

import fakeredis.aioredis
import pytest

from services.logging import main as logging_main
from services.logging.main import LogEntry


def _member(**fields) -> str:
    return json.dumps(fields)


async def _fake_redis(monkeypatch):
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def get_redis():
        return r

    monkeypatch.setattr(logging_main, "get_redis", get_redis)
    return r


@pytest.mark.asyncio
async def test_fifty_thousand_info_lines_never_evict_warnings_errors_or_audit(monkeypatch):
    r = await _fake_redis(monkeypatch)
    monkeypatch.setattr(logging_main, "LOG_MAX_ENTRIES", 1000)
    monkeypatch.setattr(logging_main, "LOG_INFO_MAX_BYTES", 1_000_000_000)
    now = time.time()

    warning = _member(level="WARNING", message="the garage opened")
    error = _member(level="ERROR", message="the hub fell over")
    await r.zadd(logging_main.ENTRIES_KEY, {warning: now, error: now})
    await r.zadd(logging_main.IMPORTANT_KEY, {warning: now, error: now})

    info = {_member(level="INFO", message=f"GET /api/bible/daily -> 200 ({i})"): now + i / 100000
            for i in range(50_000)}
    await r.zadd(logging_main.ENTRIES_KEY, info)
    await r.zadd(logging_main.INFO_KEY, info)
    await r.set(logging_main.INFO_BYTES_KEY, sum(len(member) for member in info))

    # A single write trims a batch; repeated writes continue until the flood
    # is back under budget, exactly as normal traffic would.
    for _ in range(60):
        await logging_main._trim_info(r)
        if await r.zcard(logging_main.INFO_KEY) <= 1000:
            break

    assert await r.zcard(logging_main.INFO_KEY) == 1000
    assert await r.zscore(logging_main.ENTRIES_KEY, warning) is not None
    assert await r.zscore(logging_main.ENTRIES_KEY, error) is not None
    assert await r.zcard(logging_main.IMPORTANT_KEY) == 2


@pytest.mark.asyncio
async def test_audit_goes_to_its_own_stream_and_expires_later(monkeypatch):
    r = await _fake_redis(monkeypatch)
    monkeypatch.setattr(logging_main, "LOG_AUDIT_RETENTION_DAYS", 90)
    monkeypatch.setattr(logging_main, "LOG_RETENTION_DAYS", 30)

    await logging_main._store_entry(LogEntry(
        service="identity", level="INFO", message="user.create",
        audit=True, context={"event": "user.create", "user": "admin", "target": "sam"},
    ))
    audit_entries = await r.zrange(logging_main.AUDIT_KEY, 0, -1)
    assert len(audit_entries) == 1
    assert json.loads(audit_entries[0])["audit"] is True
    # It is not in the ordinary log at all.
    assert await r.zcard(logging_main.ENTRIES_KEY) == 0

    # An audit line older than 30 days is still kept (the ordinary window),
    # and one older than 90 days is purged.
    now = time.time()
    old_but_audited = _member(level="INFO", message="old sign-in", audit=True)
    too_old = _member(level="INFO", message="ancient sign-in", audit=True)
    await r.zadd(logging_main.AUDIT_KEY, {old_but_audited: now - 40 * 86400})
    await r.zadd(logging_main.AUDIT_KEY, {too_old: now - 91 * 86400})
    await logging_main.purge_expired(r, now=now)

    remaining = await r.zrange(logging_main.AUDIT_KEY, 0, -1)
    messages = [json.loads(member)["message"] for member in remaining]
    assert "old sign-in" in messages
    assert "ancient sign-in" not in messages


@pytest.mark.asyncio
async def test_ordinary_warnings_survive_the_time_window_but_expire_after_it(monkeypatch):
    r = await _fake_redis(monkeypatch)
    monkeypatch.setattr(logging_main, "LOG_RETENTION_DAYS", 30)
    now = time.time()
    fresh = _member(level="WARNING", message="fresh warning")
    old = _member(level="WARNING", message="month-old warning")
    await r.zadd(logging_main.ENTRIES_KEY, {fresh: now, old: now - 31 * 86400})
    await r.zadd(logging_main.IMPORTANT_KEY, {fresh: now, old: now - 31 * 86400})
    await logging_main.purge_expired(r, now=now)
    remaining = await r.zrange(logging_main.ENTRIES_KEY, 0, -1)
    assert [json.loads(member)["message"] for member in remaining] == ["fresh warning"]
