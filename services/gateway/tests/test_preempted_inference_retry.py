import asyncio
import inspect
import logging

import pytest

from services.gateway import agent_loop
from services.gateway.agent_loop import (
    _is_preempted_provider_error,
    _wait_for_preemption_clear,
    mission_paused,
    should_persist_learning,
)
from services.gateway.tests.test_mission_preemption import FakeRedis


class _FakeR:
    """Minimal redis shim for _get_redis_cmd."""

    def __init__(self, redis):
        self._redis = redis

    async def get(self, key):
        return await self._redis.get(key)


async def _no_events(_kind, _text):
    return None


def _preempted_error():
    return RuntimeError(
        "{'type': 'preempted', 'message': 'Interrupted for a voice request; retry later.'}"
    )


def test_preempted_provider_error_shape_is_detected():
    assert _is_preempted_provider_error(_preempted_error())
    assert _is_preempted_provider_error(RuntimeError("provider preempted: Interrupted for a voice request; retry later."))
    assert not _is_preempted_provider_error(RuntimeError("model returned empty output"))
    assert not _is_preempted_provider_error(RuntimeError("connection reset by peer"))


async def test_wait_for_preemption_clear_resumes_when_flag_lifts(monkeypatch):
    fake = FakeRedis()
    await fake.set("raven:mission:pause:11", "PREEMPTED")
    monkeypatch.setattr(agent_loop, "_get_redis_cmd", lambda: asyncio.sleep(0, result=_FakeR(fake)))
    monkeypatch.setattr(agent_loop, "_is_kill_flag_set", lambda _mid: asyncio.sleep(0, result=False))

    real_sleep = asyncio.sleep

    async def fast_sleep(_delay, result=None):
        await real_sleep(0)
        return result

    from services.common.tests.asyncio_stub import stub_sleep
    stub_sleep(monkeypatch, agent_loop, fast_sleep)

    async def clear_later():
        await real_sleep(0.05)
        await fake.delete("raven:mission:pause:11")

    events = []
    async def stream(kind, text):
        events.append((kind, text))

    task = asyncio.create_task(clear_later())
    cleared, waited = await _wait_for_preemption_clear(11, stream, cap_seconds=5)
    await task
    assert cleared is True
    assert waited >= 0
    assert ("system", "Mission paused for a household request.") in events
    assert ("system", "Mission resumed.") in events


async def test_wait_for_preemption_clear_hits_cap(monkeypatch):
    fake = FakeRedis()
    await fake.set("raven:mission:pause:12", "PREEMPTED")
    monkeypatch.setattr(agent_loop, "_get_redis_cmd", lambda: asyncio.sleep(0, result=_FakeR(fake)))
    monkeypatch.setattr(agent_loop, "_is_kill_flag_set", lambda _mid: asyncio.sleep(0, result=False))

    events = []
    async def stream(kind, text):
        events.append((kind, text))

    cleared, waited = await _wait_for_preemption_clear(12, stream, cap_seconds=0.01)
    assert cleared is False
    assert waited >= 0
    assert ("system", "Mission paused for a household request.") in events


async def test_preempted_twice_then_success_consumes_no_retries(monkeypatch, caplog):
    """A preempted provider error must not consume an inference retry."""
    attempts = {"n": 0}

    async def fake_execute(*_args, **_kwargs):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise _preempted_error()
        return {"message": {"content": "ok"}, "done_reason": "stop"}

    fake = FakeRedis()
    # Preemption is active for the first two attempts, then clears.
    await fake.set("raven:mission:pause:21", "PREEMPTED")
    preempted_reads = {"n": 0}

    orig_get = fake.get

    async def get_and_maybe_clear(key):
        if key == "raven:mission:pause:21":
            preempted_reads["n"] += 1
            # Lift after the wait helper has observed it a couple times.
            if preempted_reads["n"] >= 2:
                await fake.delete("raven:mission:pause:21")
        return await orig_get(key)

    fake.get = get_and_maybe_clear  # type: ignore[assignment]

    monkeypatch.setattr(agent_loop, "_get_redis_cmd", lambda: asyncio.sleep(0, result=_FakeR(fake)))
    monkeypatch.setattr(agent_loop, "_is_kill_flag_set", lambda _mid: asyncio.sleep(0, result=False))

    # Exercise the same retry pattern used by the agent loop.
    MAX_INFERENCE_RETRIES = 3
    preempted_total_seconds = 0.0
    events = []
    async def stream(kind, text):
        events.append((kind, text))

    retry_count = 0
    result = None
    with caplog.at_level(logging.INFO):
        while retry_count < MAX_INFERENCE_RETRIES:
            try:
                result = await fake_execute()
                break
            except Exception as e:
                if _is_preempted_provider_error(e):
                    cleared, waited = await _wait_for_preemption_clear(21, stream, 30)
                    preempted_total_seconds += waited
                    if not cleared:
                        result = "MISSION PAUSED"
                        break
                    continue
                retry_count += 1
                if retry_count >= MAX_INFERENCE_RETRIES:
                    raise

    assert result == {"message": {"content": "ok"}, "done_reason": "stop"}
    assert attempts["n"] == 3  # 2 preempted + 1 success; no retry consumed
    assert retry_count == 0
    assert preempted_total_seconds >= 0
    assert ("system", "Mission paused for a household request.") in events
    assert ("system", "Mission resumed.") in events
    assert any("paused for a household request" in r.message for r in caplog.records)
    assert any("resumed after household preemption" in r.message for r in caplog.records)


async def test_preempted_past_cap_returns_clean_pause(monkeypatch):
    fake = FakeRedis()
    await fake.set("raven:mission:pause:31", "PREEMPTED")
    monkeypatch.setattr(agent_loop, "_get_redis_cmd", lambda: asyncio.sleep(0, result=_FakeR(fake)))
    monkeypatch.setattr(agent_loop, "_is_kill_flag_set", lambda _mid: asyncio.sleep(0, result=False))

    events = []
    async def stream(kind, text):
        events.append((kind, text))

    cleared, waited = await _wait_for_preemption_clear(31, stream, cap_seconds=0.01)
    assert cleared is False
    assert waited >= 0

    pause_result = "MISSION PAUSED: Preempted by higher-priority household requests for longer than 1800s; paused cleanly."
    assert mission_paused(pause_result)
    assert not should_persist_learning(pause_result)


async def test_non_preempted_error_still_fails_after_three_attempts():
    attempts = {"n": 0}

    async def fake_execute():
        attempts["n"] += 1
        raise RuntimeError("provider boom")

    MAX_INFERENCE_RETRIES = 3
    retry_count = 0
    with pytest.raises(RuntimeError, match="provider boom"):
        while retry_count < MAX_INFERENCE_RETRIES:
            try:
                await fake_execute()
                break
            except Exception as e:
                if _is_preempted_provider_error(e):
                    continue
                retry_count += 1
                if retry_count >= MAX_INFERENCE_RETRIES:
                    raise

    assert attempts["n"] == 3
    assert retry_count == 3


def test_preempted_time_excluded_from_elapsed_deadline_math():
    """Elapsed time used for deadlines subtracts accumulated preempted time."""
    src = inspect.getsource(agent_loop.AgentLoop)
    assert "preempted_total_seconds = 0.0" in src
    assert "elapsed_total = max(0.0, iter_start - loop_start - preempted_total_seconds)" in src
    assert "preempted_total_seconds += max(0.0, asyncio.get_event_loop().time() - _pause_started)" in src
    assert "preempted_total_seconds += waited" in src


def test_retry_loop_does_not_consume_preempted_attempts():
    src = inspect.getsource(agent_loop.AgentLoop)
    # New structure: while loop with explicit retry_count increment.
    assert "while retry_count < MAX_INFERENCE_RETRIES:" in src
    assert "_is_preempted_provider_error(e)" in src
    assert "continue" in src
    # Preempted branch should wait and continue without incrementing retry_count.
    assert "_wait_for_preemption_clear(" in src
    assert "MISSION PAUSED: Preempted by higher-priority household requests" in src
