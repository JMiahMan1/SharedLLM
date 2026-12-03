"""Per-mission live state stored outside the mission record.

A mission's durable record lives in Identity, but the live parts (event history,
section progress, owner claim, pause/steer/kill flags, loop probes and the
resume checkpoint) live in Redis under keys keyed by the mission id.  Mission
ids are reused after a delete, so anything left behind here would leak into the
next mission with the same id.  This module is the single place that names and
clears those keys.
"""
import contextlib
import logging

import redis.asyncio as redis

from services.gateway.config import REDIS_URL

log = logging.getLogger("gateway.mission_live_state")

#: Key kinds written under ``raven:mission:<kind>:<mission_id>``.
MISSION_KEY_KINDS = (
    "owner",
    "kill",
    "pause",
    "steer",
    "history",
    "loopstate",
    "sections",
    # The seconds the mission spent preempted: the worker reads them so a
    # preemption does not count against the mission's deadline.
    "preempted_s",
)


def mission_live_keys(mission_id, *, preserve=()) -> list[str]:
    """Return every Redis key holding live state for ``mission_id``.

    ``preserve`` holds key kinds that must survive, for example the owner claim
    a worker has just taken or user controls issued while a mission was queued.
    ``"checkpoint"`` names the resume checkpoint, the one key outside the
    ``raven:mission:`` namespace.
    """
    if not mission_id:
        return []
    keys = [
        f"raven:mission:{kind}:{mission_id}"
        for kind in MISSION_KEY_KINDS
        if kind not in preserve
    ]
    if "checkpoint" not in preserve:
        keys.append(f"raven:checkpoint:{mission_id}")
    return keys


async def clear_mission_live_state(mission_id, *, preserve=()) -> int:
    """Delete every live state key for ``mission_id``.

    Best effort by design: cleanup must not break mission creation or the
    response to a successful delete.  Returns the number of keys removed.
    """
    keys = mission_live_keys(mission_id, preserve=preserve)
    if not keys:
        return 0
    client = None
    try:
        client = redis.from_url(REDIS_URL, decode_responses=True)
        return int(await client.delete(*keys))
    except Exception as exc:  # pragma: no cover - Redis failure is environmental
        log.warning("Could not clear live state for mission %s: %s", mission_id, exc)
        return 0
    finally:
        if client is not None:
            with contextlib.suppress(Exception):  # pragma: no cover - close best effort
                await client.close()
