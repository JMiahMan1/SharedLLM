# services/execution/alarm_loops.py
"""Continuous rich-alarm loops: Redis-safe state, idempotent claims, stop/snooze.

When an alarm fires with ``alarm_content`` configured, the trigger starts ONE loop
for that occurrence (``timer_id`` + the record's ``expires_at``). The loop rebuilds
the content cycle every pass and delivers it to the alarm's hardware targets until:

*   the alarm is **stopped** (``mark_stopped`` - phone notice Stop, kiosk dismiss,
    voice stop, timer delete): the loop silences and releases its state;
*   the alarm is **snoozed** (the snooze path calls ``mark_stopped`` for the fired
    occurrence, then the new occurrence fires its own loop later);
*   the hard cap ``LOOP_MAX_SECONDS`` is reached (a runaway-loop guard: an alarm
    nobody answers must not ring forever).

Safety properties the brief requires:

*   **Idempotent** - the Automation scheduler retries ``/execute/trigger`` on
    failure and a service restart can re-enter it. ``claim_loop`` is a Redis
    ``SET NX`` per occurrence, so one occurrence can only ever have one loop; a
    retry sees the fresh claim and does nothing, and a retry *after* a stop sees
    the occurrence's stop flag and does not ring again. After a restart the
    claim's heartbeat goes stale and the next trigger takes the loop over.
*   **No leaked tasks** - the in-process registry (``_LOOP_TASKS``) lets a stop in
    this process cancel the task immediately; the Redis stop flag covers every
    other process and late cycles. ``finally`` always releases claim/state and
    stops any Music Assistant playback the loop started.
*   **No overlapping loops** - one claim per occurrence, plus per-timer and
    per-user indexes so "stop" and "snooze" find and silence every loop this
    alarm/person has running, on every device, exactly once.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger("execution.alarm_loops")

#: A claim lives as long as any loop for that occurrence could.
LOOP_CLAIM_TTL_S = 6 * 3600
#: A stop flag outlives the loop briefly so a late cycle cannot resurrect it.
LOOP_STOP_TTL_S = 600
#: Hard cap on one loop: an unanswered alarm must not ring forever.
LOOP_MAX_SECONDS = 2 * 3600
#: Pause between segments (also a stop-check point) and between cycles.
LOOP_SEGMENT_GAP_S = 1.2
LOOP_CYCLE_GAP_S = 2.0
#: A loop heartbeats every segment/cycle; a claim older than this without a
#: heartbeat means the loop died (service restart) and may be taken over.
LOOP_HEARTBEAT_STALE_S = 180
LOOP_STATE_TTL_S = 6 * 3600


def claim_key(timer_id: str, occurrence: str) -> str:
    return f"alarm_loop:claim:{timer_id}:{occurrence}"


def stop_key(timer_id: str, occurrence: str) -> str:
    return f"alarm_loop:stop:{timer_id}:{occurrence}"


def last_occurrence_key(timer_id: str) -> str:
    """The occurrence this timer last rang, so a stop naming no occurrence has a target."""
    return f"alarm_loop:last:{timer_id}"


def state_key(timer_id: str, occurrence: str) -> str:
    return f"alarm_loop:state:{timer_id}:{occurrence}"


def active_key(timer_id: str) -> str:
    """The occurrences of this timer that have a loop (stop needs all of them)."""
    return f"alarm_loop:active:{timer_id}"


def user_index_key(user_id: str) -> str:
    return f"alarm_loop:user:{user_id}"


def ringing_key(timer_id: str, occurrence: str) -> str:
    """What is ringing now for this occurrence: what the kiosk/phone screen shows."""
    return f"alarm_loop:ringing:{timer_id}:{occurrence}"


#: In-process task registry: "timer_id:occurrence" -> Task (same-process stops cancel at once).
_LOOP_TASKS: dict[str, asyncio.Task] = {}


def _task_key(timer_id: str, occurrence: str) -> str:
    return f"{timer_id}:{occurrence}"


async def _sadd(r: Any, key: str, member: str, ttl: int) -> None:
    with contextlib.suppress(Exception):
        await r.sadd(key, member)
        await r.expire(key, ttl)


async def _srem(r: Any, key: str, member: str) -> None:
    with contextlib.suppress(Exception):
        await r.srem(key, member)
        if not await r.scard(key):
            await r.delete(key)


async def claim_loop(r: Any, timer_id: str, occurrence: str, *, user_id: str | None = None) -> bool:
    """Try to become THE loop for this occurrence.

    False when the occurrence was already stopped (a retry must not ring again), or
    when a loop with a fresh heartbeat already holds the claim (a retry/restart
    duplicate: do not ring twice). A stale claim (loop died with the process) is
    taken over.
    """
    if await is_stopped(r, timer_id, occurrence):
        log.info("alarm loop for %s not started: occurrence %s was stopped", timer_id, occurrence)
        return False
    key = claim_key(timer_id, occurrence)
    claimed = bool(await r.set(key, str(time.time()), nx=True, ex=LOOP_CLAIM_TTL_S))
    if not claimed:
        state = await loop_state(r, timer_id, occurrence)
        if state and time.time() - float(state.get("heartbeat") or 0) > LOOP_HEARTBEAT_STALE_S:
            # The loop that held this claim is gone (restart/crash): take it over.
            await r.delete(key)
            claimed = bool(await r.set(key, str(time.time()), nx=True, ex=LOOP_CLAIM_TTL_S))
            if claimed:
                log.warning("alarm loop for %s took over a stale claim (occurrence %s)", timer_id, occurrence)
        else:
            return False
    await _sadd(r, active_key(timer_id), occurrence, LOOP_CLAIM_TTL_S)
    if user_id:
        await _sadd(r, user_index_key(user_id), timer_id, LOOP_CLAIM_TTL_S)
    # Remember this firing, so a stop that names no occurrence (a recurring
    # alarm's phone button) can target it even after the loop has ended.
    with contextlib.suppress(Exception):
        await r.set(last_occurrence_key(timer_id), occurrence, ex=LOOP_CLAIM_TTL_S)
    await _heartbeat(r, timer_id, occurrence, cycles=0, status="starting")
    return True


async def user_active_timer_ids(r: Any, user_id: str) -> list[str]:
    """Timer ids with a loop running for this user (stop/snooze fan-out)."""
    with contextlib.suppress(Exception):
        members = await r.smembers(user_index_key(user_id))
        return sorted(str(m) for m in members)
    return []


async def active_occurrences(r: Any, timer_id: str) -> list[str]:
    """The occurrences of this timer that a loop is (or was) running for."""
    with contextlib.suppress(Exception):
        members = await r.smembers(active_key(timer_id))
        return sorted(str(m) for m in members)
    return []


async def mark_stopped(r: Any, timer_id: str, occurrence: str | None = None) -> None:
    """Silence every loop for this timer (any device), or just one occurrence.

    A stop is recorded per occurrence - the firing it silences - so:

    *   a scheduler retry of the *same* firing cannot start ringing again;
    *   the timer's *next* firing (a recurring alarm tomorrow, or the snoozed
        occurrence's own new timer) rings normally, because it has a new
        occurrence value and therefore a new stop key.

    A stop that names no occurrence (a recurring alarm's phone button) targets
    the occurrences that are ringing now, plus the one this timer last rang, so
    a loop that already ended between cycles still cannot be restarted by a
    retried trigger. The in-process task is cancelled at once; other processes
    see the flags.
    """
    if not timer_id:
        return
    if occurrence:
        occurrences = [occurrence]
    else:
        occurrences = await active_occurrences(r, timer_id)
        last = None
        with contextlib.suppress(Exception):
            last = await r.get(last_occurrence_key(timer_id))
        if last and str(last) not in occurrences:
            occurrences.append(str(last))
    for occ in occurrences:
        with contextlib.suppress(Exception):
            await r.set(stop_key(timer_id, occ), "1", ex=LOOP_STOP_TTL_S)
    with contextlib.suppress(Exception):
        await r.delete(active_key(timer_id))
    cancel_local_tasks(timer_id, occurrence)


async def is_stopped(r: Any, timer_id: str, occurrence: str) -> bool:
    """Whether this firing was stopped (per occurrence: the next firing rings)."""
    try:
        return bool(await r.exists(stop_key(timer_id, occurrence)))
    except Exception:
        return False


def cancel_local_tasks(timer_id: str, occurrence: str | None = None) -> int:
    """Cancel this process's loops for a timer (or one occurrence); returns how many.

    A loop that stops itself (a test deliverer, or a segment that sees the stop
    flag) must not cancel the task it is running in - that raises
    ``CancelledError`` inside the loop's own ``await`` instead of letting it
    unwind through its ``finally``.
    """
    prefix = f"{timer_id}:"
    current = asyncio.current_task()
    cancelled = 0
    for key, task in list(_LOOP_TASKS.items()):
        if not key.startswith(prefix) or task.done() or task is current:
            continue
        if occurrence is not None and key != _task_key(timer_id, occurrence):
            continue
        task.cancel()
        cancelled += 1
    return cancelled


async def loop_state(r: Any, timer_id: str, occurrence: str) -> dict | None:
    try:
        raw = await r.get(state_key(timer_id, occurrence))
        return json.loads(raw) if raw else None
    except Exception:
        return None


async def _heartbeat(r: Any, timer_id: str, occurrence: str, *, cycles: int, status: str,
                     last_segment: str | None = None) -> None:
    state = {
        "timer_id": timer_id,
        "occurrence": occurrence,
        "status": status,
        "cycles": cycles,
        "heartbeat": time.time(),
        "started_at": time.time(),
    }
    if last_segment is not None:
        state["last_segment"] = last_segment
    with contextlib.suppress(Exception):
        await r.set(state_key(timer_id, occurrence), json.dumps(state), ex=LOOP_STATE_TTL_S)


async def release_loop(r: Any, timer_id: str, occurrence: str, *, user_id: str | None = None) -> None:
    with contextlib.suppress(Exception):
        await r.delete(claim_key(timer_id, occurrence))
        await r.delete(state_key(timer_id, occurrence))
        await _srem(r, active_key(timer_id), occurrence)
    if user_id:
        await _srem(r, user_index_key(user_id), timer_id)


async def stop_user_loops(r: Any, user_id: str) -> list[str]:
    """Stop every loop this user has running (Stop with no id: recurring alarms)."""
    timer_ids = await user_active_timer_ids(r, user_id)
    for timer_id in timer_ids:
        await mark_stopped(r, timer_id)
    await _srem(r, user_index_key(user_id), "")  # keep the set tidy when it empties
    return timer_ids


async def run_alarm_loop(
    *,
    timer_data: dict,
    occurrence: str,
    resolvers: Any,
    deliver: Callable[[dict, int], Awaitable[None]],
    default_sound: str | None = None,
    stop_music: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """The loop body: build one cycle, deliver every segment, repeat until stopped.

    ``deliver(segment, cycle_index)`` plays one segment on all of the alarm's
    targets (``services/execution/alarm_delivery.py``). ``stop_music`` (optional)
    silences Music Assistant playback the loop started, once, on the way out.
    """
    from services.execution.handlers import timer as _timer
    from services.execution.handlers.alarm_content import build_cycle

    timer_id = str(timer_data.get("id") or "")
    items = timer_data.get("alarm_content") or []
    user_id = str(timer_data.get("user_id") or "")
    r = await _timer.get_redis()
    key = _task_key(timer_id, occurrence)
    started = time.monotonic()
    cycle_index = 0
    title = timer_data.get("title") or timer_id
    # Register in the indexes stop/snooze fan out through, even if this task was
    # started without ``claim_loop`` (a hand-started loop in tests, or an
    # operator retry): a stop naming no occurrence must still find it.
    await _sadd(r, active_key(timer_id), occurrence, LOOP_CLAIM_TTL_S)
    if user_id:
        await _sadd(r, user_index_key(user_id), timer_id, LOOP_CLAIM_TTL_S)
    log.info("ALARM LOOP start: %r (%s) occurrence %s, %d content item(s)",
             title, timer_id, occurrence, len(items))

    try:
        while True:
            if await is_stopped(r, timer_id, occurrence):
                log.info("ALARM LOOP stopped: %r", title)
                break
            if time.monotonic() - started > LOOP_MAX_SECONDS:
                log.info("ALARM LOOP reached its %ds cap: %r", LOOP_MAX_SECONDS, title)
                break
            try:
                segments = await build_cycle(items, resolvers=resolvers, cycle_index=cycle_index,
                                             default_sound=default_sound)
            except Exception as e:
                log.error("ALARM LOOP cycle build failed for %r: %s: %s", title, type(e).__name__, e)
                segments = [{"kind": "chime", "sound": default_sound}]
            for segment in segments:
                if await is_stopped(r, timer_id, occurrence):
                    break
                await _heartbeat(r, timer_id, occurrence, cycles=cycle_index, status="ringing",
                                 last_segment=segment.get("kind"))
                try:
                    await deliver(segment, cycle_index)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    # One failed segment (TTS blip, speaker offline) must not kill the loop.
                    log.warning("ALARM LOOP segment failed for %r: %s: %s", title, type(e).__name__, e)
                await asyncio.sleep(LOOP_SEGMENT_GAP_S)
            if await is_stopped(r, timer_id, occurrence):
                break
            cycle_index += 1
            log.info("ALARM LOOP cycle %d done for %r", cycle_index, title)
            await _heartbeat(r, timer_id, occurrence, cycles=cycle_index, status="ringing")
            await asyncio.sleep(LOOP_CYCLE_GAP_S)
    except asyncio.CancelledError:
        log.info("ALARM LOOP cancelled: %r", title)
        raise
    except Exception as e:
        log.error("ALARM LOOP crashed for %r: %s: %s", title, type(e).__name__, e)
    finally:
        _LOOP_TASKS.pop(key, None)
        if stop_music is not None:
            try:
                await stop_music()
            except Exception as e:
                log.debug("alarm loop music stop failed: %s", e)
        try:
            await release_loop(r, timer_id, occurrence, user_id=user_id)
        except Exception as e:
            log.debug("alarm loop release failed: %s", e)
        log.info("ALARM LOOP end: %r after %d cycle(s)", title, cycle_index)


def start_loop_task(**kwargs: Any) -> asyncio.Task:
    """Register and start a loop task (idempotency is the caller's claim_loop)."""
    timer_id = str(kwargs.get("timer_data", {}).get("id") or "")
    occurrence = str(kwargs.get("occurrence") or "")
    key = _task_key(timer_id, occurrence)
    task = asyncio.create_task(run_alarm_loop(**kwargs))
    _LOOP_TASKS[key] = task
    task.add_done_callback(lambda _t, k=key: _LOOP_TASKS.pop(k, None))
    return task


def loop_running(timer_id: str, occurrence: str) -> bool:
    """Whether this process holds a live loop for the occurrence (tests/ops)."""
    task = _LOOP_TASKS.get(_task_key(timer_id, occurrence))
    return task is not None and not task.done()
