"""Registry of active voice calls started from an Echo / voice satellite.

Tracks one record per voice call: call id / room, caller, target, the
satellite that asked, the target's Echo node, and whether each side rings.
This is what lets "hang up" at the voice device that asked end both sides:
the CallHub room (app side) and the native Echo Drop In on the target's Echo
(Echo side).

Every access to ``_calls`` (including iteration) is guarded by ``self._lock``,
so concurrent ring / hang-up / prune never observe a half-mutated dict.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

_DEFAULT_TTL_SECONDS = 15 * 60.0  # a call whose hang-up never arrives is pruned


@dataclass
class VoiceCallSession:
    """One in-progress voice call started from a voice device."""

    call_id: str
    room: str
    caller: str
    caller_display: str
    target: str
    target_display: str
    satellite: str
    target_node: str = ""
    #: The target's Echo rang through the native Echo Drop In transport.
    echo_ringing: bool = False
    #: The target's Jarvis app was rung through a real CallHub room.
    app_ringing: bool = False
    #: The caller was allowed to drop in on the target (auto-answer).
    drop_in: bool = False
    started_at: float = field(default_factory=time.time)


class VoiceCallRegistry:
    def __init__(self) -> None:
        self._calls: dict[str, VoiceCallSession] = {}   # call_id -> session
        self._by_satellite: dict[str, str] = {}         # satellite -> call_id
        self._lock = asyncio.Lock()

    async def open(self, session: VoiceCallSession, *, older_than: float = _DEFAULT_TTL_SECONDS) -> None:
        """Record a newly opened voice call, pruning stale ones first."""
        await self.prune(older_than=older_than)
        async with self._lock:
            self._calls[session.call_id] = session
            if session.satellite:
                self._by_satellite[session.satellite] = session.call_id

    async def bind_source_node(self, satellite: str, call_id: str) -> None:
        """Remember which call the Echo that took the command is on (for its hang-up)."""
        async with self._lock:
            if satellite:
                self._by_satellite[satellite] = call_id

    async def find_by_satellite(self, satellite: str) -> VoiceCallSession | None:
        """The open voice call (if any) bound to ``satellite``."""
        async with self._lock:
            call_id = self._by_satellite.get(str(satellite or ""))
            if not call_id:
                return None
            return self._calls.get(call_id)

    async def end_all(self, caller: str) -> list[VoiceCallSession]:
        """End every voice call ``caller`` has open; returns the ended sessions.

        The sessions are removed from the registry while holding the lock, then
        returned to the caller so it can end the CallHub rooms and Echo sides
        outside the lock (no deadlock).
        """
        async with self._lock:
            ended = [s for s in self._calls.values() if s.caller == str(caller).strip().lower()]
            for s in ended:
                self._calls.pop(s.call_id, None)
                if s.satellite:
                    self._by_satellite.pop(s.satellite, None)
            return ended

    async def prune(self, *, older_than: float = _DEFAULT_TTL_SECONDS) -> None:
        """Drop calls whose hang-up never arrived (stale after ``older_than``)."""
        async with self._lock:
            now = time.time()
            stale = [
                cid for cid, s in self._calls.items()
                if now - s.started_at > older_than
            ]
            for cid in stale:
                s = self._calls.pop(cid, None)
                if s and s.satellite:
                    self._by_satellite.pop(s.satellite, None)

    async def snapshot(self) -> list[dict]:
        async with self._lock:
            return [
                {
                    "call_id": s.call_id, "room": s.room, "caller": s.caller,
                    "target": s.target, "satellite": s.satellite,
                    "target_node": s.target_node, "echo_ringing": s.echo_ringing,
                    "app_ringing": s.app_ringing, "drop_in": s.drop_in,
                }
                for s in self._calls.values()
            ]


REGISTRY = VoiceCallRegistry()
