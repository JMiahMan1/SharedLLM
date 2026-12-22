"""Tests for Positive Routines (services/execution/routines.py and /execute/routines routes)."""
from __future__ import annotations

import fnmatch
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from services.execution import main as exec_main
from services.execution import routines


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.store:
            return False
        self.store[key] = value
        return True

    async def delete(self, key: str) -> int:
        return 1 if self.store.pop(key, None) is not None else 0

    async def exists(self, key: str) -> int:
        return 1 if key in self.store else 0

    async def keys(self, pattern: str) -> list[str]:
        return [k for k in self.store if fnmatch.fnmatch(k, pattern)]


def test_validate_routine_accepts_valid_and_rejects_bad_inputs():
    card, err = routines.validate_routine({
        "name": "Morning Launch",
        "time": "07:15",
        "days": [0, 1, 2, 3, 4],
        "steps": [
            {"id": "s1", "label": "Brush teeth", "minutes": 3},
            {"id": "s2", "label": "Pack backpack"},
        ],
        "announcement": "Good morning! Time to get ready.",
        "target_devices": ["media_player.bedroom"],
        "member": "noah",
    })
    assert err is None
    assert card is not None
    assert card["time"] == "07:15"
    assert len(card["steps"]) == 2
    assert card["steps"][0]["minutes"] == 3
    assert "minutes" not in card["steps"][1]

    # Rejects bool in days and minutes, colons in member, bad times
    assert routines.validate_routine({"name": "Bad", "time": "07:00", "days": [True]})[1] is not None
    assert routines.validate_routine({
        "name": "Bad", "time": "07:00", "steps": [{"label": "X", "minutes": True}],
    })[1] is not None
    assert routines.validate_routine({"name": "Bad", "time": "07:00", "member": "a:b"})[1] is not None
    assert routines.validate_routine({"name": "Bad", "time": "25:00"})[1] is not None


@pytest.mark.asyncio
async def test_save_move_member_deletes_old_key_and_checklist_progress():
    r = _FakeRedis()
    now = datetime(2026, 12, 22, 7, 30, tzinfo=UTC)

    card, err = await routines.save_routine(r, {
        "name": "Bedtime",
        "time": "20:00",
        "member": "noah",
        "steps": [{"id": "teeth", "label": "Brush teeth"}, {"id": "read", "label": "Read 15m", "minutes": 15}],
    })
    assert err is None and card is not None
    rid = card["id"]

    # Reject id with colon
    _, bad_id_err = await routines.save_routine(r, {"id": "bad:id", "name": "X", "time": "08:00"})
    assert bad_id_err is not None

    # Move card from noah to household: old key must be deleted so no duplicate exists
    moved, err2 = await routines.save_routine(r, {
        "id": rid,
        "name": "Family Bedtime",
        "time": "20:00",
        "member": "",
        "steps": card["steps"],
    })
    assert err2 is None and moved is not None
    assert await r.get(routines.routine_key("noah", rid)) is None
    assert await r.get(routines.routine_key(routines.HOUSEHOLD_BUCKET, rid)) is not None

    # Checklist toggle updates progress
    updated = await routines.toggle_step(r, moved, "teeth", True, now=now)
    assert updated["progress"] == {"done": 1, "total": 2, "complete": False}
    updated2 = await routines.toggle_step(r, moved, "read", True, now=now)
    assert updated2["progress"] == {"done": 2, "total": 2, "complete": True}
    updated3 = await routines.toggle_step(r, moved, "teeth", False, now=now)
    assert updated3["progress"] == {"done": 1, "total": 2, "complete": False}


@pytest.mark.asyncio
async def test_fire_routine_idempotent_announces_and_starts_timers():
    r = _FakeRedis()
    now = datetime(2026, 12, 22, 7, 30, tzinfo=UTC)  # Tuesday (weekday=1)
    card, _ = await routines.save_routine(r, {
        "name": "Morning",
        "time": "07:15",
        "days": [1],
        "member": "noah",
        "announcement": "Rise and shine",
        "target_devices": ["media_player.kitchen"],
        "steps": [
            {"id": "s1", "label": "Get dressed", "minutes": 5},
            {"id": "s2", "label": "Make bed"},
        ],
    })
    assert card is not None

    due = await routines.due_routines(r, now=now)
    assert [c["id"] for c in due] == [card["id"]]

    announce = AsyncMock(return_value={"status": "SUCCESS"})
    start_timer = AsyncMock(return_value={"status": "SUCCESS"})
    res1 = await routines.fire_routine(r, card, now=now, announce=announce, start_timer=start_timer)
    assert res1 == {"fired": True, "announced": True, "timers": 1}
    assert announce.await_count == 1
    assert start_timer.await_count == 1

    # Second fire on the same day is skipped (idempotent SET NX)
    res2 = await routines.fire_routine(r, card, now=now, announce=announce, start_timer=start_timer)
    assert res2 == {"fired": False, "already_fired": True}
    assert await routines.due_routines(r, now=now) == []


@pytest.mark.asyncio
async def test_execution_routine_routes_fire_member_specific_card(monkeypatch):
    r = _FakeRedis()
    monkeypatch.setattr(exec_main.timer, "get_redis", AsyncMock(return_value=r))
    monkeypatch.setattr(
        routines,
        "fire_routine",
        AsyncMock(return_value={"fired": True, "announced": False, "timers": 0}),
    )

    saved = await exec_main.save_routine_card({
        "name": "Noah Morning",
        "time": "07:00",
        "member": "noah",
        "steps": [{"id": "s1", "label": "Shoes"}],
    })
    rid = saved["routine"]["id"]

    # Member-specific routine must be found by /execute/routines/{id}/fire even without user param
    fired = await exec_main.fire_routine_card(rid)
    assert fired["status"] == "SUCCESS"
    assert fired["fired"] is True

    # Check step and list
    checked = await exec_main.check_routine_step(rid, {"user": "noah", "step_id": "s1", "checked": True})
    assert checked["routine"]["progress"]["complete"] is True

    listed = await exec_main.list_routine_cards(user="noah")
    assert len(listed["routines"]) == 1

    deleted = await exec_main.delete_routine_card(rid, user="noah")
    assert deleted["deleted"] == rid
