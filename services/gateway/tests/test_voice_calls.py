"""Tests for the voice-call registry (services/gateway/voice_calls.py).

Covers the lock/concurrency fix: every access to ``_calls`` (including
iteration in prune/snapshot/end_all) is guarded by ``self._lock`` so
concurrent ring / hang-up / prune never observe a half-mutated dict.
"""
from __future__ import annotations

import asyncio
import time

import pytest

from services.gateway.voice_calls import REGISTRY, VoiceCallRegistry, VoiceCallSession


def _session(call_id: str, caller: str = "alice", satellite: str = "sat-a") -> VoiceCallSession:
    return VoiceCallSession(
        call_id=call_id, room=call_id, caller=caller, caller_display=caller.title(),
        target="bob", target_display="Bob", satellite=satellite, target_node="bobs-echo",
        echo_ringing=True, app_ringing=True, drop_in=False,
    )


@pytest.mark.asyncio
async def test_open_and_snapshot_round_trip():
    reg = VoiceCallRegistry()
    s = _session("call-1")
    await reg.open(s)
    snap = await reg.snapshot()
    assert len(snap) == 1
    assert snap[0]["call_id"] == "call-1"
    assert snap[0]["room"] == "call-1"
    assert snap[0]["caller"] == "alice"
    assert snap[0]["target"] == "bob"
    assert snap[0]["satellite"] == "sat-a"
    assert snap[0]["echo_ringing"] is True
    assert snap[0]["app_ringing"] is True


@pytest.mark.asyncio
async def test_bind_source_node_and_find_by_satellite():
    reg = VoiceCallRegistry()
    s = _session("call-1")
    await reg.open(s)
    await reg.bind_source_node("sat-a", "call-1")
    found = await reg.find_by_satellite("sat-a")
    assert found is not None and found.call_id == "call-1"
    assert await reg.find_by_satellite("sat-unknown") is None


@pytest.mark.asyncio
async def test_end_all_removes_and_returns_calls():
    reg = VoiceCallRegistry()
    await reg.open(_session("call-1", caller="alice"))
    await reg.open(_session("call-2", caller="alice"))
    await reg.open(_session("call-3", caller="carol"))
    ended = await reg.end_all("alice")
    assert {s.call_id for s in ended} == {"call-1", "call-2"}
    snap = await reg.snapshot()
    assert [s["call_id"] for s in snap] == ["call-3"]
    # Calling again for the same caller returns nothing.
    assert (await reg.end_all("alice")) == []


@pytest.mark.asyncio
async def test_prune_removes_stale_calls():
    reg = VoiceCallRegistry()
    fresh = _session("call-fresh")
    stale = _session("call-stale")
    await reg.open(fresh)
    await reg.open(stale)
    # Backdate the stale call's start time beyond the TTL.
    stale.started_at = time.time() - 2 * 60 * 60
    await reg.prune(older_than=60.0)
    snap = await reg.snapshot()
    assert [s["call_id"] for s in snap] == ["call-fresh"]


@pytest.mark.asyncio
async def test_registry_singleton_is_shared():
    # REGISTRY is the module-level singleton used by the gateway.
    assert isinstance(REGISTRY, VoiceCallRegistry)


@pytest.mark.asyncio
async def test_concurrent_open_end_prune_does_not_corrupt():
    """Concurrent mutations under the lock must not raise or leave a torn dict."""
    reg = VoiceCallRegistry()

    async def worker(n: int) -> None:
        for i in range(50):
            cid = f"call-w{n}-{i}"
            await reg.open(_session(cid, caller=f"user{n}"))
            await reg.bind_source_node(f"sat-{n}-{i}", cid)
            # A snapshot mid-mutation must be consistent (no RuntimeError).
            await reg.snapshot()
            if i % 3 == 0:
                await reg.end_all(f"user{n}")
        await reg.prune(older_than=1.0)

    await asyncio.gather(*(worker(n) for n in range(8)))

    # After the storm the registry must be internally consistent.
    snap = await reg.snapshot()
    ids = [s["call_id"] for s in snap]
    assert len(ids) == len(set(ids))  # no duplicate call ids
    # Every satellite binding must point at a call that still exists.
    bound = await asyncio.gather(*(
        reg.find_by_satellite(f"sat-{n}-{i}")
        for n in range(8) for i in range(50)
    ))
    for f in bound:
        if f is not None:
            assert any(s["call_id"] == f.call_id for s in snap)


@pytest.mark.asyncio
async def test_registry_has_lock_attribute():
    # The lock exists and guards mutations (the concurrency fix).
    assert hasattr(REGISTRY, "_lock")
    assert isinstance(REGISTRY._lock, asyncio.Lock)
