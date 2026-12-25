"""Sound-event classification, confidence thresholds, cooldown dedup,
quiet-hours gating, and announcement routing tests for the household sound guard."""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest

from services.homehub import echo_ring, sound_guard, sound_router
from services.homehub.core import Hub
from services.homehub.sound_guard import (
    CLASSIFICATION,
    SoundAlert,
    SoundGuard,
    SoundGuardConfig,
    extract_sound_confidence,
)
from services.homehub.sound_router import RoutingPlan, SoundRouter, build_message


def _alert(event_type: str, priority: int, rooms: tuple[str, ...] = (),
           drop_in_room: str | None = None, confidence: float = 1.0) -> SoundAlert:
    return SoundAlert(
        event_type=event_type,
        priority=priority,
        corroborated=False,
        devices=["e1"],
        rooms=list(rooms),
        title=f"{event_type.replace('_', ' ').title()} detected",
        body=f"{event_type.replace('_', ' ')} detected",
        flash_rings=priority >= 5,
        drop_in_room=drop_in_room,
        confidence=confidence,
    )


class _QuietGate:
    """Records how the quiet-hours gate was consulted; answers ``quiet``."""

    def __init__(self, quiet: bool, raises: bool = False) -> None:
        self.quiet = quiet
        self.raises = raises
        self.calls: list[dict[str, Any]] = []

    def __call__(self, *, emergency_bypass: bool, room: str | None, tz: Any = None) -> bool:
        self.calls.append({"emergency_bypass": emergency_bypass, "room": room, "tz": tz})
        if self.raises:
            raise RuntimeError("identity unreachable")
        return self.quiet


class _RecordingDelivery:
    """Records the plans a delivery action was asked to carry out."""

    def __init__(self, fail: bool = False) -> None:
        self.plans: list[RoutingPlan] = []
        self.fail = fail

    async def __call__(self, plan: RoutingPlan) -> None:
        self.plans.append(plan)
        if self.fail:
            raise RuntimeError("delivery down")


class _RecordingRouter:
    """Stands in for SoundRouter so hub wiring tests never reach the network."""

    def __init__(self) -> None:
        self.dispatched: list[dict[str, Any]] = []

    async def dispatch(self, alert: Any) -> None:
        self.dispatched.append({"event_type": alert.event_type, "priority": alert.priority})


# ---------------------------------------------------------------------------
# Classification thresholds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("event_type,kind,urgency,announce,push", [
    ("smoke_or_co_alarm", "emergency", 5, True, True),
    ("glass_break", "emergency", 5, True, True),
    ("baby_cry", "routine", 3, True, True),
    ("dog_bark", "routine", 3, True, True),
    ("doorbell_or_knock", "routine", 3, True, True),
    ("appliance_chime", "chime", 2, True, False),
    ("beeping_appliance", "chime", 2, True, False),
])
def test_classification_table(event_type: str, kind: str, urgency: int,
                              announce: bool, push: bool) -> None:
    cls = CLASSIFICATION[event_type]
    assert cls.kind == kind
    assert cls.urgency == urgency
    assert cls.announce is announce
    assert cls.push is push


def test_push_settings_per_class() -> None:
    smoke = CLASSIFICATION["smoke_or_co_alarm"]
    assert (smoke.push_category, smoke.push_priority, smoke.push_audience) == ("family_safety", 5, "all")
    assert smoke.flash_rings is True
    doorbell = CLASSIFICATION["doorbell_or_knock"]
    assert (doorbell.push_category, doorbell.push_priority, doorbell.push_audience) == ("home", 3, "parents")
    assert doorbell.flash_rings is False
    chime = CLASSIFICATION["appliance_chime"]
    assert chime.push_category is None and chime.push_priority is None


@pytest.mark.parametrize("event_type", ["snoring", "cough", "water", "something_else"])
def test_unclassified_sounds_never_alert(event_type: str) -> None:
    guard = SoundGuard()
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                          event_type=event_type, now=0.0, nobody_home=True) is None


def test_extract_sound_confidence_parses_and_clamps() -> None:
    assert extract_sound_confidence({"state": "t", "attributes": {"confidence": 0.8}}) == 0.8
    assert extract_sound_confidence({"state": "t", "attributes": {"confidence": "0.4"}}) == 0.4
    assert extract_sound_confidence({"state": "t", "confidence": 1}) == 1.0
    assert extract_sound_confidence({"state": "t", "attributes": {"confidence": 1.7}}) == 1.0
    assert extract_sound_confidence({"state": "t", "attributes": {"confidence": -0.3}}) == 0.0
    assert extract_sound_confidence({"state": "t", "attributes": {"confidence": "abc"}}) is None
    assert extract_sound_confidence({"state": "t"}) is None
    assert extract_sound_confidence("2026-12-21T04:00:00Z") is None
    # A bool is never a confidence.
    assert extract_sound_confidence({"attributes": {"confidence": True}}) is None


def test_extract_sound_confidence_from_state_object() -> None:
    from services.homehub.core import State
    st = State(entity_id="event.kitchen_sound", state="2026-12-21T04:00:00+00:00",
               attributes={"event_type": "glass_break", "confidence": 0.65})
    assert extract_sound_confidence(st) == 0.65


def test_min_confidence_drops_low_frames_before_they_count() -> None:
    guard = SoundGuard(SoundGuardConfig(min_confidence=0.5))
    # A low-confidence frame is dropped outright.
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                          event_type="smoke_or_co_alarm", now=0.0, confidence=0.2) is None
    # The dropped frame was never recorded: one good device while someone is
    # home still does not corroborate an emergency.
    assert guard.evaluate(device_id="e2", entity_id="event.e2_sound", room="Hall",
                          event_type="smoke_or_co_alarm", now=1.0, confidence=0.9) is None
    # A second good sighting corroborates, and the alert carries the best
    # confidence seen.
    alert = guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                           event_type="smoke_or_co_alarm", now=2.0, confidence=0.7)
    assert alert is not None
    assert alert.corroborated is True
    assert alert.confidence == 0.9


def test_missing_confidence_is_fully_confident() -> None:
    guard = SoundGuard(SoundGuardConfig(min_confidence=0.9))
    alert = guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                           event_type="baby_cry", now=0.0)
    assert alert is not None
    assert alert.confidence == 1.0


def test_routine_alert_carries_frame_confidence() -> None:
    guard = SoundGuard(SoundGuardConfig(min_confidence=0.3))
    alert = guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Front Door",
                           event_type="doorbell_or_knock", now=0.0, confidence=0.55)
    assert alert is not None
    assert alert.priority == 3
    assert alert.drop_in_room == "Front Door"
    assert alert.confidence == 0.55


def test_appliance_chime_alerts_on_first_frame() -> None:
    guard = SoundGuard()
    alert = guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                           event_type="appliance_chime", now=0.0)
    assert alert is not None
    assert alert.priority == 2
    assert alert.drop_in_room == "Kitchen"
    assert alert.flash_rings is False


# ---------------------------------------------------------------------------
# Cooldown deduplication
# ---------------------------------------------------------------------------


def test_repeated_frames_are_deduped_by_cooldown() -> None:
    guard = SoundGuard()  # default cooldown 60 s
    first = guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                           event_type="doorbell_or_knock", now=0.0)
    assert first is not None
    # Repeated frames from the same room inside the cooldown are silent.
    for t in (5.0, 30.0, 59.9):
        assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                              event_type="doorbell_or_knock", now=t) is None
    # Once the cooldown passes, the same doorbell alerts again.
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                          event_type="doorbell_or_knock", now=60.0) is not None


def test_monitor_cooldown_is_per_scope() -> None:
    guard = SoundGuard()
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Nursery",
                          event_type="baby_cry", now=0.0) is not None
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Nursery",
                          event_type="baby_cry", now=10.0) is None
    # A different room is a different scope: it alerts inside the cooldown.
    assert guard.evaluate(device_id="e2", entity_id="event.e2_sound", room="Living",
                          event_type="baby_cry", now=11.0) is not None


def test_emergency_cooldown_is_household_wide() -> None:
    guard = SoundGuard()
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Kitchen",
                          event_type="glass_break", now=0.0, nobody_home=True) is not None
    # Another satellite inside the cooldown cannot re-alert for one emergency.
    assert guard.evaluate(device_id="e2", entity_id="event.e2_sound", room="Hall",
                          event_type="glass_break", now=5.0, nobody_home=True) is None


# ---------------------------------------------------------------------------
# Quiet-hours gating (routing plans)
# ---------------------------------------------------------------------------


def test_emergency_bypasses_quiet_hours() -> None:
    gate = _QuietGate(quiet=True)
    plan = SoundRouter(quiet_hours=gate).plan(_alert("smoke_or_co_alarm", 5, rooms=("Kitchen",)))
    assert plan.speak is True and plan.push is True
    assert plan.emergency is True and plan.emergency_bypass is True
    assert plan.hold_reason is None
    # An emergency does not even consult the gate.
    assert gate.calls == []


def test_routine_sound_held_during_quiet_hours() -> None:
    gate = _QuietGate(quiet=True)
    plan = SoundRouter(quiet_hours=gate).plan(
        _alert("doorbell_or_knock", 3, rooms=("Front Door",), drop_in_room="Front Door"))
    assert plan.speak is False and plan.push is False
    assert plan.hold_reason == "quiet_hours"
    assert plan.emergency_bypass is False
    assert gate.calls and gate.calls[0]["room"] == "Front Door"


def test_chime_held_during_quiet_hours() -> None:
    gate = _QuietGate(quiet=True)
    plan = SoundRouter(quiet_hours=gate).plan(
        _alert("appliance_chime", 2, rooms=("Kitchen",), drop_in_room="Kitchen"))
    assert plan.speak is False and plan.push is False
    assert plan.hold_reason == "quiet_hours"


def test_routine_sound_delivered_outside_quiet_hours() -> None:
    gate = _QuietGate(quiet=False)
    plan = SoundRouter(quiet_hours=gate).plan(
        _alert("baby_cry", 3, rooms=("Nursery",), drop_in_room="Nursery"))
    assert plan.speak is True and plan.push is True
    assert plan.hold_reason is None
    assert (plan.push_category, plan.push_priority, plan.push_audience) == ("home", 3, "parents")


def test_quiet_gate_failure_fails_open() -> None:
    gate = _QuietGate(quiet=True, raises=True)
    plan = SoundRouter(quiet_hours=gate).plan(
        _alert("doorbell_or_knock", 3, rooms=("Kitchen",), drop_in_room="Kitchen"))
    assert plan.speak is True and plan.push is True
    assert plan.hold_reason is None


def test_unclassified_event_has_no_delivery() -> None:
    plan = SoundRouter(quiet_hours=_QuietGate(False)).plan(_alert("snoring", 1, rooms=("Bedroom",)))
    assert plan.speak is False and plan.push is False


def test_spoken_messages_are_deterministic() -> None:
    assert build_message(_alert("smoke_or_co_alarm", 5, rooms=("Kitchen", "Hallway"))) == (
        "Emergency: smoke or carbon monoxide alarm detected in Kitchen, Hallway. Check now.")
    assert build_message(_alert("glass_break", 5)) == (
        "Emergency: glass breaking detected in the house. Check now.")
    assert build_message(_alert("baby_cry", 3, rooms=("Nursery",), drop_in_room="Nursery")) == (
        "Baby crying detected in Nursery.")
    assert build_message(_alert("appliance_chime", 2)) == (
        "An appliance chime detected in the house.")


# ---------------------------------------------------------------------------
# Announcement dispatch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dispatch_emergency_speaks_and_pushes() -> None:
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(True))
    result = await router.dispatch(_alert("smoke_or_co_alarm", 5, rooms=("Kitchen",)))
    assert result.spoke is True and result.pushed is True
    assert result.held_reason is None and result.errors == ()
    assert len(announce.plans) == 1
    assert announce.plans[0].emergency_bypass is True
    assert announce.plans[0].message.startswith("Emergency:")
    assert len(push.plans) == 1
    assert push.plans[0].push_category == "family_safety"
    assert push.plans[0].push_priority == 5


@pytest.mark.asyncio
async def test_dispatch_chime_speaks_but_never_pushes() -> None:
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(False))
    result = await router.dispatch(
        _alert("appliance_chime", 2, rooms=("Kitchen",), drop_in_room="Kitchen"))
    assert result.spoke is True and result.pushed is False
    assert len(announce.plans) == 1
    assert push.plans == []


@pytest.mark.asyncio
async def test_dispatch_held_in_quiet_hours_delivers_nothing() -> None:
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(True))
    result = await router.dispatch(
        _alert("doorbell_or_knock", 3, rooms=("Kitchen",), drop_in_room="Kitchen"))
    assert result.spoke is False and result.pushed is False
    assert result.held_reason == "quiet_hours"
    assert announce.plans == [] and push.plans == []


@pytest.mark.asyncio
async def test_dispatch_records_failures_without_raising() -> None:
    announce = _RecordingDelivery(fail=True)
    push = _RecordingDelivery(fail=True)
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(False))
    result = await router.dispatch(_alert("dog_bark", 3, rooms=("Yard",), drop_in_room="Yard"))
    assert result.spoke is False and result.pushed is False
    assert len(result.errors) == 2
    assert result.errors[0].startswith("announce:")
    assert result.errors[1].startswith("push:")


@pytest.mark.asyncio
async def test_dispatch_one_failure_does_not_stop_the_other() -> None:
    announce = _RecordingDelivery(fail=True)
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(False))
    result = await router.dispatch(_alert("dog_bark", 3, rooms=("Yard",), drop_in_room="Yard"))
    assert result.spoke is False and result.pushed is True
    assert len(result.errors) == 1


# ---------------------------------------------------------------------------
# Hub wiring: the router is attached, injectable, and optionally absent
# ---------------------------------------------------------------------------


def _hub_with_nursery() -> Hub:
    from services.homehub.core import Area, DeviceEntry, EntityEntry
    hub = Hub(time_zone="UTC")
    hub.areas["nursery"] = Area(area_id="nursery", name="Nursery")
    hub.devices["dev_nursery"] = DeviceEntry(id="dev_nursery", name="Nursery Echo", area_id="nursery")
    hub.entities["event.nursery_echo_sound"] = EntityEntry(
        entity_id="event.nursery_echo_sound", platform="esphome", device_id="dev_nursery",
        unique_id="nursery_sound", original_name="Nursery Sound")
    return hub


@pytest.mark.asyncio
async def test_attach_to_hub_router_none_routes_nowhere(monkeypatch) -> None:
    monkeypatch.setattr(echo_ring, "flash_all", AsyncMock(return_value={"targeted": [], "failed": []}))

    def _boom(**_kwargs: Any) -> Any:
        raise AssertionError("no router should be built when router=None")

    monkeypatch.setattr(sound_router, "SoundRouter", _boom)

    hub = _hub_with_nursery()
    alerts: list[dict] = []
    hub.bus.subscribe(lambda _et, data: alerts.append(dict(data)), "echo_sound_alert")
    detach = sound_guard.attach_to_hub(hub, router=None)
    try:
        hub.states.set("event.nursery_echo_sound", "2026-12-21T04:00:00Z", {"event_type": "baby_cry"})
        if detach.tasks:
            await asyncio.gather(*list(detach.tasks))
        # The alert still fires on the bus; only the routing is skipped.
        assert len(alerts) == 1
        assert alerts[0]["event_type"] == "baby_cry"
        assert alerts[0]["confidence"] == 1.0
    finally:
        detach()


def test_attach_to_hub_default_router_uses_hub_time_zone(monkeypatch) -> None:
    constructed: dict[str, Any] = {}

    def _make_router(**kwargs: Any) -> Any:
        constructed.update(kwargs)
        return _RecordingRouter()

    monkeypatch.setattr(sound_router, "SoundRouter", _make_router)
    hub = Hub(time_zone="America/New_York")
    detach = sound_guard.attach_to_hub(hub)
    try:
        assert constructed["tz"] is not None
        assert str(constructed["tz"]) == "America/New_York"
    finally:
        detach()


def test_attach_to_hub_unusable_time_zone_falls_back_to_none(monkeypatch) -> None:
    constructed: dict[str, Any] = {}

    def _make_router(**kwargs: Any) -> Any:
        constructed.update(kwargs)
        return _RecordingRouter()

    monkeypatch.setattr(sound_router, "SoundRouter", _make_router)
    hub = Hub(time_zone="Not/AZone")
    detach = sound_guard.attach_to_hub(hub)
    try:
        assert constructed["tz"] is None
    finally:
        detach()


# ---------------------------------------------------------------------------
# Water leaks: a flood is a safety emergency heard by one satellite
# ---------------------------------------------------------------------------


def test_water_leak_is_a_safety_emergency() -> None:
    cls = CLASSIFICATION["water_leak"]
    assert cls.kind == "emergency"
    assert cls.urgency == 5
    assert cls.announce is True and cls.push is True
    assert (cls.push_category, cls.push_priority, cls.push_audience) == ("family_safety", 5, "all")
    assert cls.flash_rings is True
    # One satellite hears a leaking pipe: the leak never waits for a second device.
    assert cls.corroborate is False
    assert "water_leak" in sound_guard.EMERGENCY_EVENTS


def test_water_leak_alerts_on_the_first_satellite_while_someone_is_home() -> None:
    guard = SoundGuard()
    alert = guard.evaluate(device_id="e1", entity_id="event.laundry_sound", room="Laundry",
                           event_type="water_leak", now=0.0, nobody_home=False)
    assert alert is not None
    assert alert.priority == 5
    assert alert.rooms == ["Laundry"]
    assert alert.flash_rings is True
    # Corroboration is reported honestly: one device heard it.
    assert alert.corroborated is False


def test_smoke_still_waits_for_corroboration_while_someone_is_home() -> None:
    guard = SoundGuard()
    assert guard.evaluate(device_id="e1", entity_id="event.kitchen_sound", room="Kitchen",
                          event_type="smoke_or_co_alarm", now=0.0, nobody_home=False) is None


def test_water_leak_bypasses_quiet_hours() -> None:
    gate = _QuietGate(quiet=True)
    plan = SoundRouter(quiet_hours=gate).plan(_alert("water_leak", 5, rooms=("Laundry",)))
    assert plan.speak is True and plan.push is True
    assert plan.emergency is True and plan.emergency_bypass is True
    assert plan.hold_reason is None
    assert gate.calls == []


def test_water_leak_spoken_message() -> None:
    assert build_message(_alert("water_leak", 5, rooms=("Laundry",))) == (
        "Emergency: a water leak detected in Laundry. Check now.")


@pytest.mark.asyncio
async def test_water_leak_dispatch_speaks_bypasses_and_pushes_family_safety() -> None:
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(True))
    result = await router.dispatch(_alert("water_leak", 5, rooms=("Laundry",)))
    assert result.spoke is True and result.pushed is True
    assert result.held_reason is None
    assert announce.plans[0].emergency_bypass is True
    assert push.plans[0].push_category == "family_safety"
    assert push.plans[0].push_priority == 5
    assert push.plans[0].push_audience == "all"


def test_water_leak_cooldown_is_household_wide() -> None:
    guard = SoundGuard()
    assert guard.evaluate(device_id="e1", entity_id="event.e1_sound", room="Laundry",
                          event_type="water_leak", now=0.0) is not None
    assert guard.evaluate(device_id="e2", entity_id="event.e2_sound", room="Bathroom",
                          event_type="water_leak", now=5.0) is None
    assert guard.evaluate(device_id="e2", entity_id="event.e2_sound", room="Bathroom",
                          event_type="water_leak", now=60.0) is not None


# ---------------------------------------------------------------------------
# Satellite event-name aliases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("reported,canonical", [
    ("smoke_or_co_alarm", "smoke_or_co_alarm"),
    ("smoke_alarm", "smoke_or_co_alarm"),
    ("smoke", "smoke_or_co_alarm"),
    ("CO_Alarm", "smoke_or_co_alarm"),
    ("co_alarm", "smoke_or_co_alarm"),
    ("carbon_monoxide_alarm", "smoke_or_co_alarm"),
    ("glass_break", "glass_break"),
    ("glassbreak", "glass_break"),
    ("water_leak", "water_leak"),
    ("water_leak_detected", "water_leak"),
    ("Water Leak", "water_leak"),
    ("baby_cry", "baby_cry"),
])
def test_extract_sound_event_normalizes_aliases(reported: str, canonical: str) -> None:
    assert sound_guard.extract_sound_event(
        "event.kitchen_sound", {"state": "t", "attributes": {"event_type": reported}}) == canonical


@pytest.mark.parametrize("reported", ["something_else", "unknown", "unavailable", ""])
def test_extract_sound_event_rejects_unknown_and_empty(reported: str) -> None:
    assert sound_guard.extract_sound_event(
        "event.kitchen_sound", {"state": "t", "attributes": {"event_type": reported}}) is None


def test_every_alias_targets_a_classified_or_known_sound() -> None:
    for canonical in sound_guard.EVENT_ALIASES.values():
        assert canonical in sound_guard.ALL_SOUND_EVENTS


@pytest.mark.asyncio
async def test_water_leak_state_change_reaches_the_router(monkeypatch) -> None:
    from services.homehub.core import Area, DeviceEntry, EntityEntry

    monkeypatch.setattr(echo_ring, "flash_all", AsyncMock(return_value={"targeted": [], "failed": []}))
    hub = Hub(time_zone="UTC")
    hub.areas["laundry"] = Area(area_id="laundry", name="Laundry")
    hub.devices["dev_laundry"] = DeviceEntry(id="dev_laundry", name="Laundry Echo", area_id="laundry")
    hub.entities["event.laundry_echo_sound"] = EntityEntry(
        entity_id="event.laundry_echo_sound", platform="esphome", device_id="dev_laundry",
        unique_id="laundry_sound", original_name="Laundry Sound")
    router = _RecordingRouter()
    detach = sound_guard.attach_to_hub(hub, router=router)
    try:
        # The satellite reports its own name for the sound; the guard still
        # classifies it as a water leak and routes it as an emergency.
        hub.states.set("event.laundry_echo_sound", "2026-12-21T03:00:00Z",
                       {"event_type": "water_leak_detected"})
        if detach.tasks:
            await asyncio.gather(*list(detach.tasks))
    finally:
        detach()
    assert router.dispatched == [{"event_type": "water_leak", "priority": 5}]


# ---------------------------------------------------------------------------
# Brief-named household sound events: priority announce + push + bypass
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", ["smoke_or_co_alarm", "glass_break", "water_leak"])
def test_emergency_household_events_bypass_quiet_hours_with_priority_announce_and_push(event_type: str) -> None:
    gate = _QuietGate(quiet=True)
    plan = SoundRouter(quiet_hours=gate).plan(_alert(event_type, 5, rooms=("Hall",)))
    assert plan.speak is True and plan.push is True
    assert plan.emergency is True and plan.emergency_bypass is True
    assert plan.hold_reason is None
    assert (plan.push_category, plan.push_priority, plan.push_audience) == ("family_safety", 5, "all")
    # Emergency bypass means the quiet-hours gate is not consulted (matches is_alarm/emergency_bypass pattern).
    assert gate.calls == []


@pytest.mark.asyncio
async def test_baby_cry_announces_and_pushes_parents_but_holds_during_quiet_hours() -> None:
    gate = _QuietGate(quiet=True)
    plan = SoundRouter(quiet_hours=gate).plan(_alert("baby_cry", 3, rooms=("Nursery",), drop_in_room="Nursery"))
    assert plan.speak is False and plan.push is False
    assert plan.hold_reason == "quiet_hours"
    assert plan.emergency_bypass is False

    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(False))
    result = await router.dispatch(_alert("baby_cry", 3, rooms=("Nursery",), drop_in_room="Nursery"))
    assert result.spoke is True and result.pushed is True
    assert push.plans[0].push_category == "home"
    assert push.plans[0].push_priority == 3
    assert push.plans[0].push_audience == "parents"
    assert announce.plans[0].emergency_bypass is False


@pytest.mark.parametrize("reported,canonical", [
    ("smoke_alarm", "smoke_or_co_alarm"),
    ("co_alarm", "smoke_or_co_alarm"),
    ("smoke", "smoke_or_co_alarm"),
    ("glass_break", "glass_break"),
    ("glassbreak", "glass_break"),
    ("water_leak_detected", "water_leak"),
    ("baby_cry", "baby_cry"),
])
def test_brief_named_sound_events_normalize_to_supported_capabilities(reported: str, canonical: str) -> None:
    # Real household entities report these event_type names; the guard normalizes them
    # to the canonical classified sound so routing/quiet-hours bypass applies.
    assert sound_guard.extract_sound_event(
        "event.kitchen_sound", {"state": "2026-12-21T03:00:00Z", "attributes": {"event_type": reported}}) == canonical
    assert canonical in CLASSIFICATION


# ---------------------------------------------------------------------------
# Real household sensor entities (binary_sensor / event without _sound name)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("device_class,canonical", [
    ("smoke", "smoke_or_co_alarm"),
    ("carbon_monoxide", "smoke_or_co_alarm"),
    ("moisture", "water_leak"),
])
def test_extract_sensor_sound_event_maps_safety_device_classes(device_class: str, canonical: str) -> None:
    state = {"state": "on", "attributes": {"device_class": device_class}}
    assert sound_guard.extract_sensor_sound_event(
        f"binary_sensor.hall_{device_class}", state) == canonical


def test_extract_sensor_sound_event_uses_registry_device_class_when_state_has_none() -> None:
    state = {"state": "on", "attributes": {}}
    assert sound_guard.extract_sensor_sound_event(
        "binary_sensor.basement_leak", state, device_class="moisture") == "water_leak"


def test_extract_sensor_sound_event_ignores_off_state() -> None:
    state = {"state": "off", "attributes": {"device_class": "smoke"}}
    assert sound_guard.extract_sensor_sound_event("binary_sensor.kitchen_smoke", state) is None


def test_extract_sensor_sound_event_ignores_unknown_device_class() -> None:
    state = {"state": "on", "attributes": {"device_class": "motion"}}
    assert sound_guard.extract_sensor_sound_event("binary_sensor.hall_motion", state) is None


def test_extract_sensor_sound_event_maps_glass_break_by_name_hint() -> None:
    state = {"state": "on", "attributes": {"device_class": "vibration"}}
    assert sound_guard.extract_sensor_sound_event(
        "binary_sensor.living_room_glass_break", state) == "glass_break"
    # explicit name wins even when device_class is absent
    assert sound_guard.extract_sensor_sound_event(
        "binary_sensor.office_glassbreak", {"state": "on", "attributes": {}}) == "glass_break"


def test_extract_sensor_sound_event_does_not_map_unrelated_named_sensor() -> None:
    # A battery sensor whose name happens not to indicate glass break must not map.
    state = {"state": "on", "attributes": {"device_class": "battery"}}
    assert sound_guard.extract_sensor_sound_event("binary_sensor.sensor_battery", state) is None


def test_extract_sound_event_accepts_event_entity_without_sound_suffix() -> None:
    # Real household integrations may expose smoke/glass events as event.* entities
    # that are not named *_sound but carry a recognized event_type.
    state = {"state": "2026-12-21T03:00:00Z", "attributes": {"event_type": "smoke_alarm"}}
    assert sound_guard.extract_sound_event("event.kitchen_smoke", state) == "smoke_or_co_alarm"
    state = {"state": "2026-12-21T03:00:00Z", "attributes": {"event_type": "glass_break"}}
    assert sound_guard.extract_sound_event("event.front_door_glass", state) == "glass_break"


def test_extract_sound_event_still_rejects_non_sound_event_without_known_type() -> None:
    state = {"state": "2026-12-21T03:00:00Z", "attributes": {"event_type": "button_press"}}
    assert sound_guard.extract_sound_event("event.kitchen_button", state) is None


@pytest.mark.asyncio
async def test_binary_sensor_smoke_routes_priority_announcement_and_parent_push(monkeypatch) -> None:
    from services.homehub.core import Area, DeviceEntry, EntityEntry

    monkeypatch.setattr(echo_ring, "flash_all", AsyncMock(return_value={"targeted": [], "failed": []}))
    hub = Hub(time_zone="UTC")
    hub.areas["kitchen"] = Area(area_id="kitchen", name="Kitchen")
    hub.devices["nest1"] = DeviceEntry(id="nest1", name="Nest Protect", area_id="kitchen")
    hub.entities["binary_sensor.kitchen_smoke"] = EntityEntry(
        entity_id="binary_sensor.kitchen_smoke", platform="nest", device_id="nest1",
        unique_id="kitchen_smoke", original_name="Kitchen Smoke", original_device_class="smoke")
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(True))
    detach = sound_guard.attach_to_hub(hub, router=router)
    try:
        hub.states.set("binary_sensor.kitchen_smoke", "on", {"device_class": "smoke"})
        if detach.tasks:
            await asyncio.gather(*list(detach.tasks))
    finally:
        detach()
    assert len(announce.plans) == 1
    assert len(push.plans) == 1
    assert announce.plans[0].emergency is True
    assert announce.plans[0].emergency_bypass is True
    assert announce.plans[0].message == "Emergency: smoke or carbon monoxide alarm detected in Kitchen. Check now."
    assert push.plans[0].push_category == "family_safety"
    assert push.plans[0].push_priority == 5
    assert push.plans[0].push_audience == "all"


@pytest.mark.asyncio
async def test_binary_sensor_water_leak_routes_emergency_bypass(monkeypatch) -> None:
    from services.homehub.core import Area, DeviceEntry, EntityEntry

    monkeypatch.setattr(echo_ring, "flash_all", AsyncMock(return_value={"targeted": [], "failed": []}))
    hub = Hub(time_zone="UTC")
    hub.areas["laundry"] = Area(area_id="laundry", name="Laundry")
    hub.devices["leak1"] = DeviceEntry(id="leak1", name="Leak Sensor", area_id="laundry")
    hub.entities["binary_sensor.laundry_water_leak"] = EntityEntry(
        entity_id="binary_sensor.laundry_water_leak", platform="zha", device_id="leak1",
        unique_id="laundry_leak", original_name="Laundry Water Leak", original_device_class="moisture")
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    # Quiet hours active: emergency water leak must still deliver.
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(True))
    detach = sound_guard.attach_to_hub(hub, router=router)
    try:
        hub.states.set("binary_sensor.laundry_water_leak", "on", {"device_class": "moisture"})
        if detach.tasks:
            await asyncio.gather(*list(detach.tasks))
    finally:
        detach()
    assert len(announce.plans) == 1
    assert announce.plans[0].emergency_bypass is True
    assert announce.plans[0].hold_reason is None
    assert push.plans[0].push_category == "family_safety"
    assert push.plans[0].push_priority == 5


@pytest.mark.asyncio
async def test_binary_sensor_off_does_not_trigger_alert(monkeypatch) -> None:
    from services.homehub.core import Area, DeviceEntry, EntityEntry

    monkeypatch.setattr(echo_ring, "flash_all", AsyncMock(return_value={"targeted": [], "failed": []}))
    hub = Hub(time_zone="UTC")
    hub.areas["kitchen"] = Area(area_id="kitchen", name="Kitchen")
    hub.devices["nest1"] = DeviceEntry(id="nest1", name="Nest Protect", area_id="kitchen")
    hub.entities["binary_sensor.kitchen_smoke"] = EntityEntry(
        entity_id="binary_sensor.kitchen_smoke", platform="nest", device_id="nest1",
        unique_id="kitchen_smoke", original_name="Kitchen Smoke", original_device_class="smoke")
    router = _RecordingRouter()
    detach = sound_guard.attach_to_hub(hub, router=router)
    try:
        hub.states.set("binary_sensor.kitchen_smoke", "off", {"device_class": "smoke"})
        if detach.tasks:
            await asyncio.gather(*list(detach.tasks))
    finally:
        detach()
    assert router.dispatched == []


def test_trusted_sensor_source_bypasses_acoustic_corroboration() -> None:
    # A dedicated smoke sensor is a definitive signal: it must not wait for a
    # second acoustic corroboration even when someone is home.
    guard = SoundGuard()
    alert = guard.evaluate(device_id="nest1", entity_id="binary_sensor.kitchen_smoke", room="Kitchen",
                           event_type="smoke_or_co_alarm", now=0.0, nobody_home=False,
                           trusted_source=True)
    assert alert is not None
    assert alert.priority == 5
    assert alert.corroborated is True
    assert alert.rooms == ["Kitchen"]


@pytest.mark.asyncio
async def test_binary_sensor_co_routes_emergency_bypass(monkeypatch) -> None:
    from services.homehub.core import Area, DeviceEntry, EntityEntry

    monkeypatch.setattr(echo_ring, "flash_all", AsyncMock(return_value={"targeted": [], "failed": []}))
    hub = Hub(time_zone="UTC")
    hub.areas["hall"] = Area(area_id="hall", name="Hall")
    hub.devices["nest2"] = DeviceEntry(id="nest2", name="Nest Protect", area_id="hall")
    hub.entities["binary_sensor.hall_co"] = EntityEntry(
        entity_id="binary_sensor.hall_co", platform="nest", device_id="nest2",
        unique_id="hall_co", original_name="Hall CO", original_device_class="carbon_monoxide")
    announce = _RecordingDelivery()
    push = _RecordingDelivery()
    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(True))
    detach = sound_guard.attach_to_hub(hub, router=router)
    try:
        hub.states.set("binary_sensor.hall_co", "on", {"device_class": "carbon_monoxide"})
        if detach.tasks:
            await asyncio.gather(*list(detach.tasks))
    finally:
        detach()
    assert len(announce.plans) == 1
    assert announce.plans[0].emergency_bypass is True
    assert push.plans[0].push_priority == 5
    assert push.plans[0].push_audience == "all"


@pytest.mark.asyncio
async def test_a_phone_alert_does_not_wait_for_the_speaker_to_finish() -> None:
    pushed = asyncio.Event()

    async def announce(plan: RoutingPlan) -> None:
        await asyncio.wait_for(pushed.wait(), 2)  # the sentence only ends after the phones were told

    async def push(plan: RoutingPlan) -> None:
        pushed.set()

    router = SoundRouter(announce=announce, push=push, quiet_hours=_QuietGate(False))
    result = await router.dispatch(_alert("smoke_or_co_alarm", 5, rooms=("Kitchen",)))
    assert result.spoke is True and result.pushed is True and result.errors == ()


@pytest.mark.parametrize("event_type,priority,answers,expected_calls,problem", [
    ("smoke_or_co_alarm", 5, {"a": ["failed", "sent"], "b": ["sent"]}, 3, None),
    ("smoke_or_co_alarm", 5, {"a": ["failed", "failed"], "b": ["sent"]}, 3, "1 of 2"),
    ("baby_cry", 3, {"a": ["held_quiet_hours"], "b": ["sent"]}, 2, None),
    ("baby_cry", 3, {"a": ["held_quiet_hours"], "b": ["held_quiet_hours"]}, 2, "held"),
])
async def test_phone_notices_count_only_when_they_got_through(monkeypatch, event_type, priority, answers, expected_calls, problem) -> None:
    """The result of every notice was thrown away, so a failed smoke alarm notice counted as delivered."""
    from services.common import notify
    from services.homehub import sound_router
    from services.homehub.core import HubError

    asked: list[str] = []
    left = {user: list(statuses) for user, statuses in answers.items()}

    async def family():
        return list(answers)

    async def send_result(payload, **_):
        asked.append(payload["user"])
        return notify.NotifySendResult(left[payload["user"]].pop(0))

    monkeypatch.setattr(notify, "family", family)
    monkeypatch.setattr(notify, "send_result", send_result)
    plan = SoundRouter(quiet_hours=lambda **_: False).plan(_alert(event_type, priority))
    if problem:
        with pytest.raises(HubError, match=problem):
            await sound_router.push_to_family(plan)
    else:
        await sound_router.push_to_family(plan)
    assert len(asked) == expected_calls
