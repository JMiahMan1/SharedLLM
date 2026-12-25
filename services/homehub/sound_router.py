"""Where a SoundGuard alert goes: room speakers and family phones.

One alert in, two deliveries out. :meth:`SoundRouter.dispatch` turns a
:class:`~services.homehub.sound_guard.SoundAlert` into a
:class:`RoutingPlan` and carries it out:

* **Room speakers** -- ``POST {EXECUTION_SVC_URL}/execute/announce`` speaks the
  alert on the speakers of the rooms the sound was heard in (everywhere when
  no room is known). Execution applies its own quiet-hours rule; the router
  passes ``emergency_bypass`` so safety alarms always speak.
* **Family phones** -- a telemetry notice (``services.common.notify``,
  docs/PUSH.md) to every family member: ``family_safety`` at priority 5 for
  emergencies, ``home`` at priority 3 for routine sounds, nothing for chimes.

Quiet hours are one rule for the whole household
(:mod:`services.common.quiet_hours`): high-urgency safety alarms bypass them,
routine sounds and chimes are held -- neither spoken nor pushed -- with the hold
recorded on the plan. Delivery failures are logged, never raised: a speaker
that cannot be reached must not silence the rest of the house.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from services.homehub.sound_guard import SoundAlert

log = logging.getLogger("homehub.sound_router")

#: How long execution has to finish an announcement. It answers after the clip has played and the
#: speaker is back as it was, so this covers waking a speaker, a long sentence and the restore.
ANNOUNCE_TIMEOUT_S = 90.0

#: How each classified sound reads when spoken or pushed, in plain words.
SOUND_NAMES: dict[str, str] = {
    "smoke_or_co_alarm": "smoke or carbon monoxide alarm",
    "glass_break": "glass breaking",
    "water_leak": "a water leak",
    "dog_bark": "dog barking",
    "baby_cry": "baby crying",
    "doorbell_or_knock": "a doorbell or knock",
    "appliance_chime": "an appliance chime",
    "beeping_appliance": "an appliance beeping",
    "snoring": "snoring",
    "cough": "coughing",
    "water": "water running",
}

#: The quiet-hours gate: ``(emergency_bypass, room, tz) -> is it quiet now?``
QuietHoursFn = Callable[..., bool]
#: A delivery action: carries out one :class:`RoutingPlan` half.
DeliveryFn = Callable[["RoutingPlan"], Awaitable[None]]


def sound_name(event_type: str) -> str:
    """The event's plain-words name, for speech and notice bodies."""
    return SOUND_NAMES.get(event_type, event_type.replace("_", " "))


@dataclass(frozen=True)
class RoutingPlan:
    """What should happen with one alert, decided before anything is sent."""

    event_type: str
    rooms: tuple[str, ...]
    message: str
    title: str
    body: str
    emergency: bool
    #: Passed to execution and telemetry so safety alarms always deliver.
    emergency_bypass: bool
    speak: bool
    push: bool
    push_category: str | None = None
    push_priority: int | None = None
    push_audience: str = "all"
    #: Why nothing was delivered (``"quiet_hours"``), or None to deliver.
    hold_reason: str | None = None


@dataclass
class RoutingResult:
    """What actually happened: per-action outcomes, never an exception."""

    spoke: bool = False
    pushed: bool = False
    held_reason: str | None = None
    errors: tuple[str, ...] = field(default_factory=tuple)


def build_message(alert: SoundAlert) -> str:
    """The deterministic sentence spoken (and pushed) for ``alert``."""
    name = sound_name(alert.event_type)
    if alert.priority >= 5:
        where = ", ".join(alert.rooms) if alert.rooms else "the house"
        return f"Emergency: {name} detected in {where}. Check now."
    where = alert.drop_in_room or (alert.rooms[0] if alert.rooms else "the house")
    return f"{name[0].upper()}{name[1:]} detected in {where}."


def default_quiet_hours(*, emergency_bypass: bool, room: str | None,
                        tz: ZoneInfo | None = None) -> bool:
    """The household quiet-hours rule (services/common/quiet_hours)."""
    from services.common.quiet_hours import is_quiet_hours

    return is_quiet_hours(tz=tz, emergency_bypass=emergency_bypass, room=room)


class SoundRouter:
    """Routes :class:`~services.homehub.sound_guard.SoundAlert` objects.

    ``announce`` and ``push`` are the two delivery actions (each takes the
    :class:`RoutingPlan`); ``quiet_hours`` is the gate consulted before a
    non-emergency alert. All three default to the real household mechanisms
    and exist as constructor arguments so tests can inject fakes. ``tz`` is
    the household time zone the quiet-hours gate resolves against.
    """

    def __init__(self, *, announce: DeliveryFn | None = None, push: DeliveryFn | None = None,
                 quiet_hours: QuietHoursFn | None = None, tz: ZoneInfo | None = None) -> None:
        self._announce: DeliveryFn = announce or announce_on_speakers
        self._push: DeliveryFn = push or push_to_family
        self._quiet: QuietHoursFn = quiet_hours or default_quiet_hours
        self._tz = tz

    def plan(self, alert: SoundAlert) -> RoutingPlan:
        """Decide what to do with ``alert`` without delivering anything."""
        from services.homehub.sound_guard import CLASSIFICATION

        cls = CLASSIFICATION.get(alert.event_type)
        rooms = tuple(alert.rooms or ())
        emergency = bool(alert.priority >= 5)
        want_speak = cls is not None and cls.announce
        want_push = cls is not None and cls.push
        quiet = False
        if (want_speak or want_push) and not emergency:
            try:
                quiet = bool(self._quiet(emergency_bypass=False,
                                         room=rooms[0] if rooms else None,
                                         tz=self._tz))
            except Exception as exc:
                # Fail open: a gate that cannot be consulted must not silently
                # swallow a household sound (services/common/quiet_hours).
                log.warning("sound router could not check quiet hours: %s", exc)
                quiet = False
        held = quiet and not emergency
        return RoutingPlan(
            event_type=alert.event_type,
            rooms=rooms,
            message=build_message(alert),
            title=alert.title,
            body=alert.body,
            emergency=emergency,
            emergency_bypass=emergency,
            speak=bool(want_speak) and not held,
            push=bool(want_push) and not held,
            push_category=cls.push_category if cls is not None else None,
            push_priority=cls.push_priority if cls is not None else None,
            push_audience=cls.push_audience if cls is not None else "all",
            hold_reason="quiet_hours" if held else None,
        )

    async def dispatch(self, alert: SoundAlert) -> RoutingResult:
        """Carry out :meth:`plan`: speak on room speakers, push to phones.

        Each action is attempted independently; a failure is recorded on the
        result and logged, never raised.
        """
        plan = self.plan(alert)
        result = RoutingResult(held_reason=plan.hold_reason)
        errors: list[str] = []
        async def speak() -> None:
            try:
                await self._announce(plan)
                result.spoke = True
            except Exception as exc:
                errors.append(f"announce: {exc}")
                log.warning("sound guard could not announce %s: %s", plan.event_type, exc)

        async def push() -> None:
            try:
                await self._push(plan)
                result.pushed = True
            except Exception as exc:
                errors.append(f"push: {exc}")
                log.warning("sound guard could not push %s: %s", plan.event_type, exc)

        # Together: a phone alert never waits for a sentence to finish on a speaker.
        await asyncio.gather(*([speak()] if plan.speak else []), *([push()] if plan.push else []))
        return RoutingResult(spoke=result.spoke, pushed=result.pushed,
                             held_reason=result.held_reason, errors=tuple(errors))


async def announce_on_speakers(plan: RoutingPlan) -> None:
    """Ask execution to speak ``plan`` on the speakers of the rooms heard.

    With no room known the announcement goes everywhere: a sound heard
    somewhere in the house is better announced house-wide than dropped.
    """
    import os

    import aiohttp

    from services.homehub.core import HubError

    url_base = (os.getenv("EXECUTION_SVC_URL") or "").strip()
    secret = (os.getenv("INTERNAL_SECRET") or "").strip()
    if not url_base:
        raise HubError("sound guard announcements need EXECUTION_SVC_URL "
                       "(where Jarvis's execution service is reached)")
    if not secret:
        raise HubError("sound guard announcements need INTERNAL_SECRET "
                       "(to call Jarvis's execution service)")
    body: dict[str, Any] = {
        "user_context": {"user": "household"},
        "message": plan.message,
        "emergency_bypass": plan.emergency_bypass,
    }
    if plan.rooms:
        body["rooms"] = list(plan.rooms)
    else:
        body["everywhere"] = True
    headers = {"X-Internal-Secret": secret}
    timeout = aiohttp.ClientTimeout(total=ANNOUNCE_TIMEOUT_S)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session, \
                session.post(f"{url_base.rstrip('/')}/execute/announce", json=body,
                             headers=headers) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise HubError(f"execution answered HTTP {resp.status} to the announcement: {text[:200]}")
    except TimeoutError as exc:
        raise HubError(f"execution did not finish the announcement within {ANNOUNCE_TIMEOUT_S:.0f} seconds") from exc
    except aiohttp.ClientError as exc:
        raise HubError(f"execution did not answer the announcement: {exc}") from exc


async def push_to_family(plan: RoutingPlan) -> None:
    """Notify every family member's phone through telemetry (docs/PUSH.md).

    Emergencies go out as ``family_safety`` at priority 5 to everyone; routine
    sounds as ``home`` at priority 3 to parents only (telemetry withholds a
    parents notice from a minor). Chimes are never pushed.
    """
    from services.common import notify
    from services.homehub.core import HubError

    if not plan.push_category:
        raise HubError(f"sound guard has no push category for {plan.event_type!r}")
    users = await notify.family()
    if not users:
        log.info("sound guard found no family members to push %s to", plan.event_type)
        return
    tag = f"sound-guard-{plan.event_type}"

    async def tell(user: str) -> str:
        payload = notify.notice(
            user,
            plan.push_category,
            plan.title,
            plan.body,
            link=notify.link("home"),
            priority=plan.push_priority,
            tag=tag,
            audience=plan.push_audience,
            emergency_bypass=plan.emergency_bypass,
            sender="homehub.sound_guard",
        )
        # A person's own quiet hours may still hold a routine notice; an emergency is never held,
        # and one that does not get through is sent once more.
        outcome = await notify.send_result(payload)
        if outcome.status == "failed" and plan.emergency_bypass:
            outcome = await notify.send_result(payload)
        return outcome.status

    # Together: one phone that does not answer never holds up the others.
    outcomes = await asyncio.gather(*(tell(user) for user in users))
    failed = outcomes.count("failed")
    if failed:
        raise HubError(f"{failed} of {len(users)} phone notices did not get through")
    if "sent" not in outcomes:
        raise HubError("every phone notice was held by personal quiet hours")
