"""Corroborated sound detection (Alexa Guard+) for Echo satellites.

Stateful processor for ``event.*_sound`` states reported by Echo satellites.
Each recognized sound is classified (:data:`CLASSIFICATION`) by urgency and by
what should happen with it: safety emergencies (smoke/CO, glass break) are
corroborated across satellites before alerting and flash the Echo rings;
routine sounds (baby cry, dog bark, doorbell or knock) and appliance chimes
alert on the first frame. Confidence reported with a frame gates whether it
counts at all (:attr:`SoundGuardConfig.min_confidence`), and a per-event
cooldown keeps repeated frames from spamming alerts. Alerts are routed to room
speakers and family phones by ``services.homehub.sound_router``, which holds
routine sounds during quiet hours and lets emergencies bypass.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("homehub.sound_guard")

ALL_SOUND_EVENTS = frozenset({
    "smoke_or_co_alarm",
    "glass_break",
    "water_leak",
    "dog_bark",
    "baby_cry",
    "doorbell_or_knock",
    "appliance_chime",
    "snoring",
    "cough",
    "water",
    "beeping_appliance",
})

#: Satellite event names that mean the same thing as one classified sound.
#: Echo satellites and other sound-event providers do not agree on names: some
#: report ``smoke_alarm``/``co_alarm`` separately, some report the combined
#: ``smoke_or_co_alarm``, and water is reported as ``water_leak`` or
#: ``water_leak_detected``. ``extract_sound_event`` normalizes every alias to
#: the canonical name in :data:`CLASSIFICATION` so one table decides the
#: urgency, the announcement and the push.
EVENT_ALIASES: dict[str, str] = {
    "smoke_alarm": "smoke_or_co_alarm",
    "smoke": "smoke_or_co_alarm",
    "co_alarm": "smoke_or_co_alarm",
    "carbon_monoxide_alarm": "smoke_or_co_alarm",
    "glassbreak": "glass_break",
    "water_leak_detected": "water_leak",
    "leak": "water_leak",
}


@dataclass(frozen=True)
class SoundClass:
    """How one recognized sound is treated: how urgent it is, and whether it is
    announced on speakers, pushed to phones, or flashed on the Echo rings."""

    #: 1-5, the same scale as a push priority: 5 a safety emergency, 3 a routine
    #: household sound, 2 a gentle chime.
    urgency: int
    #: ``"emergency"`` (corroborated before alerting) or ``"routine"``/``"chime"``
    #: (alert on the first frame heard).
    kind: str
    announce: bool
    push: bool
    push_category: str | None = None
    push_priority: int | None = None
    push_audience: str = "all"
    flash_rings: bool = False
    #: Whether an emergency needs a second satellite to corroborate it before
    #: it alerts. A fire or a break-in is heard by several Echos; a leak is
    #: often heard by only the one in the room it is flooding, so it alerts on
    #: the first frame even while someone is home.
    corroborate: bool = True


#: Every sound the guard classifies, and what each one means. Sounds not listed
#: here (``snoring``, ``cough``, ``water``) are recognized but never alerted on.
CLASSIFICATION: dict[str, SoundClass] = {
    "smoke_or_co_alarm": SoundClass(urgency=5, kind="emergency", announce=True, push=True,
                                    push_category="family_safety", push_priority=5,
                                    push_audience="all", flash_rings=True),
    "glass_break": SoundClass(urgency=5, kind="emergency", announce=True, push=True,
                              push_category="family_safety", push_priority=5,
                              push_audience="all", flash_rings=True),
    # A leaking pipe or a running toilet is a household emergency: it floods
    # the house overnight, so it bypasses quiet hours like a fire alarm does,
    # but it is heard by one satellite only and therefore never waits for a
    # second device to agree.
    "water_leak": SoundClass(urgency=5, kind="emergency", announce=True, push=True,
                             push_category="family_safety", push_priority=5,
                             push_audience="all", flash_rings=True, corroborate=False),
    "baby_cry": SoundClass(urgency=3, kind="routine", announce=True, push=True,
                           push_category="home", push_priority=3, push_audience="parents"),
    "dog_bark": SoundClass(urgency=3, kind="routine", announce=True, push=True,
                           push_category="home", push_priority=3, push_audience="parents"),
    "doorbell_or_knock": SoundClass(urgency=3, kind="routine", announce=True, push=True,
                                    push_category="home", push_priority=3, push_audience="parents"),
    "appliance_chime": SoundClass(urgency=2, kind="chime", announce=True, push=False),
    "beeping_appliance": SoundClass(urgency=2, kind="chime", announce=True, push=False),
}

EMERGENCY_EVENTS = frozenset(name for name, cls in CLASSIFICATION.items() if cls.kind == "emergency")
MONITOR_EVENTS = frozenset(name for name, cls in CLASSIFICATION.items() if cls.kind == "routine")
CHIME_EVENTS = frozenset(name for name, cls in CLASSIFICATION.items() if cls.kind == "chime")


@dataclass
class SoundGuardConfig:
    corroboration_window_s: float = 15.0
    emergency_events: frozenset[str] = EMERGENCY_EVENTS
    monitor_events: frozenset[str] = MONITOR_EVENTS
    chime_events: frozenset[str] = CHIME_EVENTS
    require_corroboration_when_home: bool = True
    cooldown_s: float = 60.0
    #: Frames below this confidence are dropped outright: never recorded, never
    #: alerted. 0.0 accepts every frame; a satellite that reports no confidence
    #: at all is treated as fully confident.
    min_confidence: float = 0.0


@dataclass
class SoundAlert:
    event_type: str
    priority: int
    corroborated: bool
    devices: list[str]
    rooms: list[str]
    title: str
    body: str
    flash_rings: bool
    drop_in_room: str | None
    #: Confidence of the frame(s) behind the alert, 0.0-1.0; 1.0 when the
    #: satellite reports none.
    confidence: float = 1.0


def _state_value(state: Any) -> Any:
    # Home Assistant event.* entities store the sound type in attributes['event_type'],
    # while state.state is just an ISO-8601 timestamp. Check attributes first.
    attrs = None
    if hasattr(state, "attributes"):
        attrs = getattr(state, "attributes", None)
    elif isinstance(state, dict):
        attrs = state.get("attributes")
    if isinstance(attrs, dict) and "event_type" in attrs:
        return attrs["event_type"]
    if isinstance(state, dict) and "event_type" in state:
        return state["event_type"]
    if hasattr(state, "state"):
        return state.state
    if isinstance(state, dict) and "state" in state:
        return state["state"]
    return state


def extract_sound_event(entity_id: str, state: Any) -> str | None:
    if not isinstance(entity_id, str):
        return None
    if not entity_id.startswith("event."):
        return None
    if "_sound" not in entity_id:
        return None
    value = _state_value(state)
    if value is None:
        return None
    value = str(value).strip()
    if value == "":
        return None
    low = value.lower()
    if low in ("unavailable", "unknown", "none", "off", "on", "idle"):
        return None
    if value not in ALL_SOUND_EVENTS:
        # Satellites name the same sound differently: normalize the aliases to
        # the canonical name the classification table knows.
        normalized = low.replace(" ", "_")
        canonical = EVENT_ALIASES.get(low) or EVENT_ALIASES.get(normalized)
        if canonical is None and normalized in ALL_SOUND_EVENTS:
            canonical = normalized
        if canonical is None:
            return None
        return canonical
    return value


def extract_sound_confidence(state: Any) -> float | None:
    """The detection confidence a satellite reported with a sound event.

    Echo satellites may attach ``confidence`` (0.0-1.0) to the event's
    attributes; a state without one yields None, meaning "no confidence
    reported" and treated as fully confident by :meth:`SoundGuard.evaluate`.
    Values outside 0.0-1.0 are clamped; unreadable values yield None.
    """
    attrs = None
    if hasattr(state, "attributes"):
        attrs = getattr(state, "attributes", None)
    elif isinstance(state, dict):
        attrs = state.get("attributes")
    raw = None
    if isinstance(attrs, dict) and "confidence" in attrs:
        raw = attrs["confidence"]
    elif isinstance(state, dict) and "confidence" in state:
        raw = state["confidence"]
    if raw is None or isinstance(raw, bool):
        return None
    try:
        confidence = float(raw)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, confidence))


class SoundGuard:
    def __init__(self, config: SoundGuardConfig | None = None) -> None:
        self.config = config or SoundGuardConfig()
        self._observations: list[dict[str, Any]] = []
        self._last_alert: dict[tuple[str, str], float] = {}

    def _scope(self, room: str | None, device_id: str) -> str:
        return room if room else device_id

    def _prune(self, event_type: str, now: float) -> None:
        cutoff = now - self.config.corroboration_window_s
        self._observations = [o for o in self._observations
                              if not (o["event_type"] == event_type and o["now"] < cutoff)]

    def evaluate(self, *, device_id: str, entity_id: str, room: str | None,
                event_type: str, now: float, nobody_home: bool = False,
                confidence: float | None = None) -> SoundAlert | None:
        cls = CLASSIFICATION.get(event_type)
        if cls is None:
            # Not classified (snoring, cough, water, or unknown): never alerted.
            return None
        cfg = self.config
        # A satellite that reports no confidence is treated as fully confident;
        # a reported one below the threshold is dropped before anything is
        # recorded, so low-confidence noise cannot corroborate an emergency.
        frame_confidence = 1.0 if confidence is None else max(0.0, min(1.0, float(confidence)))
        if frame_confidence < cfg.min_confidence:
            return None
        scope = self._scope(room, device_id)
        is_emergency = event_type in cfg.emergency_events
        is_monitor = event_type in cfg.monitor_events
        is_chime = event_type in cfg.chime_events
        cooldown_key = (event_type, "__emergency__") if is_emergency else (event_type, scope)

        # cooldown check
        last = self._last_alert.get(cooldown_key)
        if last is not None and (now - last) < cfg.cooldown_s:
            return None

        if is_emergency:
            return self._evaluate_emergency(event_type, cls, device_id, room, now, nobody_home,
                                            frame_confidence, cooldown_key)

        if is_monitor or is_chime:
            # Routine sounds and chimes alert on the first frame heard.
            self._last_alert[cooldown_key] = now
            rooms = [room] if room else []
            return SoundAlert(
                event_type=event_type,
                priority=cls.urgency,
                corroborated=False,
                devices=[device_id],
                rooms=rooms,
                title=f"{event_type.replace('_', ' ').title()} detected",
                body=f"{event_type.replace('_', ' ')} detected in {room or 'unknown room'}",
                flash_rings=cls.flash_rings,
                drop_in_room=room,
                confidence=frame_confidence,
            )

        return None

    def _evaluate_emergency(self, event_type: str, cls: SoundClass, device_id: str,
                            room: str | None, now: float, nobody_home: bool,
                            frame_confidence: float, cooldown_key: tuple[str, str]) -> SoundAlert | None:
        cfg = self.config
        # record observation
        self._prune(event_type, now)
        self._observations.append({
            "device_id": device_id,
            "room": room,
            "now": now,
            "event_type": event_type,
            "confidence": frame_confidence,
        })
        self._prune(event_type, now)

        # distinct devices within window
        obs = [o for o in self._observations
               if o["event_type"] == event_type and now - o["now"] <= cfg.corroboration_window_s]
        devices = []
        rooms = []
        alert_confidence = 0.0
        for o in obs:
            if o["device_id"] not in devices:
                devices.append(o["device_id"])
            if o["room"] is not None and o["room"] not in rooms:
                rooms.append(o["room"])
            alert_confidence = max(alert_confidence, float(o.get("confidence", 1.0)))

        # determine escalation
        escalate = False
        corroborated = len(devices) >= 2
        needs_corroboration = cfg.require_corroboration_when_home and cls.corroborate
        if nobody_home or not needs_corroboration or len(devices) >= 2:
            escalate = True
        # if require_corroboration_when_home and not nobody_home and len<2 and not cls.corroborate: not escalate

        if not escalate:
            return None

        # cooldown global? apply per scope of triggering device; also suppress other scopes?
        self._last_alert[cooldown_key] = now
        title = f"{event_type.replace('_', ' ').title()} detected"
        body = f"{event_type.replace('_', ' ')} detected in {', '.join(rooms) if rooms else 'unknown room'}"
        return SoundAlert(
            event_type=event_type,
            priority=cls.urgency,
            corroborated=corroborated,
            devices=devices,
            rooms=rooms,
            title=title,
            body=body,
            flash_rings=cls.flash_rings,
            drop_in_room=None,
            confidence=alert_confidence,
        )


_UNSET = object()


def attach_to_hub(
    hub: Any,
    guard: SoundGuard | None = None,
    *,
    clock: Callable[[], float] = time.monotonic,
    router: Any = _UNSET,
) -> Callable[[], None]:
    """Subscribe a ``SoundGuard`` to ``hub.bus`` ``state_changed`` events.

    Every alert is flashed on the Echo rings, kept as a persistent
    notification, and routed to room speakers and family phones by
    ``services.homehub.sound_router.SoundRouter``: safety emergencies bypass
    quiet hours, routine sounds and chimes respect them. Omit ``router`` to
    route with the default HTTP router; pass a router-like object (anything
    with ``async dispatch(alert)``) to control routing yourself; pass None to
    route nowhere.

    Returns a cleanup callable that unsubscribes from the bus and cancels any
    in-flight alert action tasks.
    """
    from services.homehub import echo_ring

    if router is _UNSET:
        from services.homehub import sound_router

        tz = None
        zone = str(getattr(hub, "time_zone", "") or "").strip()
        if zone:
            try:
                from zoneinfo import ZoneInfo

                tz = ZoneInfo(zone)
            except Exception as exc:
                log.warning("sound guard could not use the hub time zone %r: %s", zone, exc)
        router = sound_router.SoundRouter(tz=tz)
    sg = guard or SoundGuard()
    tasks: set[asyncio.Task[Any]] = set()

    async def _handle_alert(alert: SoundAlert) -> None:
        if alert.flash_rings:
            try:
                await echo_ring.flash_all(hub, color="red", repeat=8)
            except Exception as exc:
                log.warning("sound guard could not flash Echo rings: %s", exc)
        if ("persistent_notification", "create") in getattr(hub, "services", {}):
            try:
                await hub.call_service("persistent_notification", "create", {
                    "notification_id": f"sound_guard_{alert.event_type}",
                    "title": alert.title,
                    "message": alert.body,
                })
            except Exception as exc:
                log.warning("sound guard could not create notification: %s", exc)
        if router is not None:
            try:
                await router.dispatch(alert)
            except Exception as exc:
                log.warning("sound guard could not route alert: %s", exc)

    def _spawn(coro: Any) -> None:
        task = asyncio.create_task(coro, name="sound-guard-alert")
        tasks.add(task)

        def _done(done_task: asyncio.Task[Any]) -> None:
            tasks.discard(done_task)
            if not done_task.cancelled():
                exc = done_task.exception()
                if exc is not None:
                    log.warning("sound guard alert action failed: %r", exc)

        task.add_done_callback(_done)

    def _on_state_changed(_event_type: str, data: dict[str, Any]) -> None:
        entity_id = str((data or {}).get("entity_id") or "")
        new_state = (data or {}).get("new_state")
        sound_type = extract_sound_event(entity_id, new_state)
        if sound_type is None:
            return
        entry = hub.entities.get(entity_id)
        device_id = (entry.device_id if entry is not None and entry.device_id else None) or entity_id
        room = hub.area_name(entity_id)
        persons = hub.states.all("person")
        nobody_home = bool(persons) and not any(
            str(p.state or "").strip().lower() == "home" for p in persons
        )
        alert = sg.evaluate(
            device_id=device_id,
            entity_id=entity_id,
            room=room,
            event_type=sound_type,
            now=clock(),
            nobody_home=nobody_home,
        )
        if alert is None:
            return
        hub.bus.fire("echo_sound_alert", {
            "event_type": alert.event_type,
            "priority": alert.priority,
            "corroborated": alert.corroborated,
            "devices": list(alert.devices),
            "rooms": list(alert.rooms),
            "title": alert.title,
            "body": alert.body,
            "flash_rings": alert.flash_rings,
            "drop_in_room": alert.drop_in_room,
            "confidence": alert.confidence,
        })
        _spawn(_handle_alert(alert))

    unsub = hub.bus.subscribe(_on_state_changed, "state_changed")

    def detach() -> None:
        unsub()
        for t in list(tasks):
            t.cancel()
        tasks.clear()

    detach.tasks = tasks  # type: ignore[attr-defined]
    return detach
