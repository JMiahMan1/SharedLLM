"""The continuous alarm loop: one claim per occurrence, repeat until stop, clean exit."""
import asyncio

import pytest

from services.execution import alarm_loops
from services.execution.handlers.alarm_content import ContentResolvers


class FakeRedis:
    """The Redis calls the loop makes (sets with TTL are recorded, not expired)."""

    def __init__(self):
        self.store: dict = {}
        self.sets: dict = {}
        self.ttls: dict = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.store:
            return None
        self.store[key] = value
        self.ttls[key] = ex
        return True

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, *keys):
        n = 0
        for key in keys:
            if key in self.store:
                del self.store[key]
                n += 1
        return n

    async def exists(self, key):
        return 1 if key in self.store else 0

    async def expire(self, key, ttl):
        self.ttls[key] = ttl
        return key in self.store

    async def sadd(self, key, *members):
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(members)
        return len(bucket) - before

    async def srem(self, key, *members):
        bucket = self.sets.get(key, set())
        n = 0
        for member in members:
            if member in bucket:
                bucket.discard(member)
                n += 1
        if not bucket:
            self.sets.pop(key, None)
        return n

    async def scard(self, key):
        return len(self.sets.get(key, set()))

    async def smembers(self, key):
        return set(self.sets.get(key, set()))


@pytest.fixture
def r(mocker):
    fake = FakeRedis()
    mocker.patch("services.execution.handlers.timer.get_redis", return_value=fake)
    # No real pauses between segments/cycles in tests.
    mocker.patch.object(alarm_loops, "LOOP_SEGMENT_GAP_S", 0)
    mocker.patch.object(alarm_loops, "LOOP_CYCLE_GAP_S", 0)
    return fake


def _resolvers():
    async def _w():
        return "Sunny."

    async def _m(item):
        return {"uri": "library://playlist/1", "name": "Wake Up"}

    return ContentResolvers(weather=_w, music_uri=_m)


async def _run(r, *, items=None, max_cycles=3, delivered=None, stopped_after=None, stop_music=None):
    """Run a loop in-process, recording segments; stop it after ``stopped_after`` segments."""
    delivered = delivered if delivered is not None else []
    fake = r

    async def deliver(segment, cycle_index):
        delivered.append((cycle_index, segment))
        if stopped_after is not None and len(delivered) >= stopped_after:
            await alarm_loops.mark_stopped(fake, "t1", "occ1")

    await alarm_loops.run_alarm_loop(
        timer_data={"id": "t1", "title": "Wake up", "user_id": "sam", "alarm_content": items
                    or [{"kind": "weather"}, {"kind": "funny"}]},
        occurrence="occ1",
        resolvers=_resolvers(),
        deliver=deliver,
        default_sound="classic_alarm",
        stop_music=stop_music,
    )
    return delivered


# -- claiming ------------------------------------------------------------------


async def test_one_occurrence_has_one_loop(r):
    assert await alarm_loops.claim_loop(r, "t1", "occ1", user_id="sam") is True
    # The scheduler's retry (or a restart re-entering the trigger) does not ring twice.
    assert await alarm_loops.claim_loop(r, "t1", "occ1", user_id="sam") is False
    assert await alarm_loops.user_active_timer_ids(r, "sam") == ["t1"]


async def test_a_stopped_occurrence_cannot_start_again(r):
    assert await alarm_loops.claim_loop(r, "t1", "occ1", user_id="sam") is True
    await alarm_loops.mark_stopped(r, "t1", "occ1")
    assert await alarm_loops.is_stopped(r, "t1", "occ1") is True
    # A retry after the person stopped it must not ring the phone/speakers again.
    assert await alarm_loops.claim_loop(r, "t1", "occ1", user_id="sam") is False


async def test_the_next_occurrence_of_a_recurring_alarm_rings(r):
    await alarm_loops.claim_loop(r, "t1", "monday", user_id="sam")
    await alarm_loops.mark_stopped(r, "t1")
    assert await alarm_loops.is_stopped(r, "t1", "monday") is True
    # A recurring alarm's next firing is a new occurrence: it rings normally.
    assert await alarm_loops.claim_loop(r, "t1", "tuesday", user_id="sam") is True
    assert await alarm_loops.is_stopped(r, "t1", "tuesday") is False


async def test_a_dead_loop_claim_is_taken_over(r):
    r.store[alarm_loops.claim_key("t1", "occ1")] = "0"
    r.store[alarm_loops.state_key("t1", "occ1")] = '{"heartbeat": 0}'
    assert await alarm_loops.claim_loop(r, "t1", "occ1", user_id="sam") is True


async def test_a_loop_claim_with_no_state_is_not_taken_over(r):
    """A claim written before the first heartbeat (state missing) is still a live loop."""
    r.store[alarm_loops.claim_key("t1", "occ1")] = "now"
    assert await alarm_loops.claim_loop(r, "t1", "occ1") is False


# -- the loop body ---------------------------------------------------------------


async def test_the_cycle_repeats_until_stopped(r):
    delivered = await _run(r, stopped_after=5)
    assert [s["kind"] for _c, s in delivered] == ["speech", "speech", "speech", "speech", "speech"]
    assert {cycle for cycle, _s in delivered} == {0, 1, 2}, "a finished cycle starts again"
    # Its own state is released on the way out (no leaked claim/index).
    assert alarm_loops.claim_key("t1", "occ1") not in r.store
    assert r.sets.get(alarm_loops.active_key("t1")) is None
    assert r.sets.get(alarm_loops.user_index_key("sam")) is None


async def test_a_stop_during_a_segment_ends_the_loop_before_the_next(r):
    calls = []

    async def deliver(segment, cycle_index):
        calls.append(segment)
        await alarm_loops.mark_stopped(r, "t1")

    await alarm_loops.run_alarm_loop(
        timer_data={"id": "t1", "title": "Wake up", "user_id": "sam",
                    "alarm_content": [{"kind": "weather"}, {"kind": "funny"}]},
        occurrence="occ1",
        resolvers=_resolvers(),
        deliver=deliver,
    )
    assert len(calls) == 1, "the rest of the cycle is not played after a stop"


async def test_a_failed_segment_does_not_end_the_alarm(r):
    calls = []

    async def deliver(segment, cycle_index):
        calls.append(segment)
        if len(calls) == 1:
            raise RuntimeError("speaker offline")
        if len(calls) >= 4:
            await alarm_loops.mark_stopped(r, "t1")

    await alarm_loops.run_alarm_loop(
        timer_data={"id": "t1", "title": "Wake up", "alarm_content": [{"kind": "funny"}]},
        occurrence="occ1",
        resolvers=_resolvers(),
        deliver=deliver,
    )
    assert len(calls) == 4


async def test_music_started_by_the_loop_is_stopped_on_the_way_out(r):
    stopped = []

    async def stop_music():
        stopped.append(True)

    await _run(r, items=[{"kind": "music"}, {"kind": "weather"}], stopped_after=3, stop_music=stop_music)
    assert stopped == [True]


async def test_the_loop_stops_at_its_cap(r, mocker):
    mocker.patch.object(alarm_loops, "LOOP_MAX_SECONDS", 0)
    delivered = await _run(r, stopped_after=None)
    assert delivered == []
    assert alarm_loops.claim_key("t1", "occ1") not in r.store


async def test_a_crashing_cycle_build_still_rings_the_default_chime(r, mocker):
    def boom(*_a, **_k):
        raise RuntimeError("builder exploded")

    mocker.patch("services.execution.handlers.alarm_content.build_cycle", boom)
    delivered = await _run(r, stopped_after=1)
    assert delivered == [(0, {"kind": "chime", "sound": "classic_alarm"})]


# -- stop / snooze fan-out --------------------------------------------------------


async def test_stop_silences_a_running_task_at_once(r):
    started = asyncio.Event()

    async def deliver(segment, cycle_index):
        started.set()
        await asyncio.sleep(3600)

    task = alarm_loops.start_loop_task(
        timer_data={"id": "t1", "title": "Wake up", "alarm_content": [{"kind": "funny"}]},
        occurrence="occ1",
        resolvers=_resolvers(),
        deliver=deliver,
    )
    await asyncio.wait_for(started.wait(), 5)
    assert alarm_loops.loop_running("t1", "occ1") is True
    cancelled = alarm_loops.cancel_local_tasks("t1")
    assert cancelled == 1
    with pytest.raises(asyncio.CancelledError):
        await task
    assert alarm_loops.loop_running("t1", "occ1") is False


async def test_stop_user_loops_finds_every_loop_this_person_has(r):
    await alarm_loops.claim_loop(r, "t1", "occ1", user_id="sam")
    await alarm_loops.claim_loop(r, "t2", "occ1", user_id="sam")
    await alarm_loops.claim_loop(r, "other", "occ1", user_id="alex")
    stopped = await alarm_loops.stop_user_loops(r, "sam")
    assert stopped == ["t1", "t2"]
    assert await alarm_loops.is_stopped(r, "t1", "occ1")
    assert await alarm_loops.is_stopped(r, "t2", "occ1")
    # Someone else's alarm keeps ringing.
    assert await alarm_loops.is_stopped(r, "other", "occ1") is False


async def test_a_timer_stop_records_every_occurrence_it_had(r):
    await alarm_loops.claim_loop(r, "t1", "a", user_id="sam")
    await alarm_loops.claim_loop(r, "t1", "b", user_id="sam")
    await alarm_loops.mark_stopped(r, "t1")
    assert await alarm_loops.is_stopped(r, "t1", "a")
    assert await alarm_loops.is_stopped(r, "t1", "b")
