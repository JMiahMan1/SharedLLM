"""Where playback lands: the one resolver every media playback path asks.

A voice satellite typically exposes two ``media_player`` entities on one HA
device: an announcement/TTS-only player (it can ``announce`` but has no
``play_media``) and the real speaker (a Music Assistant player, a Cast device,
an ESPHome speaker with ``play_media``). A request that names no device -- or
names the satellite -- must land on the playable one: never on the announcement
endpoint, never on another room's speaker or TV, never on a remote-only entity
that cannot take media at all.

Nothing here names a household's entities, rooms or integrations. Every choice
comes from the hub's capability index (abilities, ``device_id``, area,
availability, integration) and HA's states, through ``capability_index``; with
no index (a plain Home Assistant) the caller keeps its old behaviour and this
module changes nothing.

Precedence -- the whole feature, in order:

1. **An explicit target wins.** A named entity or device is never replaced by
   the initiating satellite. A target that can only announce is mapped to the
   playable entity on the same physical device: the player whose queue drives
   it, else a playable sibling on that ``device_id``, else a same-named twin
   (Music Assistant's twin of an HA player). When no playable sibling may be
   used, the request fails clearly -- it never falls back to another device.
2. **A satellite's own request plays on its own speaker.** The satellite
   entity itself when it can play media, else the playable sibling on its
   device. Never another room: a request with no target and no satellite keeps
   the house-wide choice among the players the caller may use.
3. **RBAC is never bypassed.** Only entities the caller may use are chosen. A
   sibling the caller may not use is a clear failure naming the problem, never
   a silent substitute.

Announcement/TTS separation: this module only answers "where does playback
go". Voice replies keep going to the satellite's own announcement endpoint
(``voice_context["media_player"]``); nothing here changes that contract.

Every decision is logged with its reason (``[media/target]``), so a voice
answer can be traced to the capability that chose it.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger("execution.playback_target")

#: The ability that makes an entity a place media can actually play (as opposed
#: to one that only announces over what it plays).
PLAYS_MEDIA = "play_media"


@dataclass(frozen=True)
class TargetResolution:
    """What a playback target resolved to, and why (for logs and detail)."""

    entity_id: str
    reason: str
    requested: str | None = None
    mapped: bool = False

    def log(self, tag: str = "media/target") -> None:
        what = self.requested or "(no target named)"
        if self.mapped:
            log.info(f"[{tag}] {what} -> {self.entity_id}: {self.reason}")
        else:
            log.info(f"[{tag}] {what}: {self.reason}")


class TargetUnusable(ValueError):
    """The requested target cannot play media and no playable sibling may be used.

    A ``ValueError`` so every existing caller that turns resolution failures into
    a clear spoken answer keeps working; the message names what is missing.
    """


def playable(idx, entities) -> list[str]:
    """Those among ``entities`` that can play media; announcement-only ones are dropped.

    ``media_targets()`` includes anything that can be sent sound -- an
    announcement endpoint included. Playback needs ``play_media``.
    """
    return [e for e in entities if idx.has(e, PLAYS_MEDIA)]


def _plain_name(text: str) -> str:
    from services.execution.handlers.media import _plain_name as strip

    return strip(text)


def _friendly_names(states: list[dict] | None) -> dict[str, str]:
    return {str(s.get("entity_id")): str((s.get("attributes") or {}).get("friendly_name") or "")
            for s in states or []}


def _rank(idx, states: list[dict] | None, eid: str) -> tuple:
    """Deterministic preference: playing/paused first, then available, then entity id."""
    from services.execution.capability_index import state_rank

    by_eid = {str(s.get("entity_id")): s.get("state") for s in states or []}
    cap = idx.get(eid) or {}
    return (state_rank(by_eid.get(eid)), 0 if cap.get("available") else 1, eid)


async def _allowed(ctx, may_use: Callable[[str], bool] | None) -> Callable[[str], bool]:
    """The RBAC check: the caller's own when given, else this user's entity permissions.

    Loaded lazily -- only a caller that maps a target pays for the Identity read.
    """
    if may_use is not None:
        return may_use
    from services.execution.entity_access import can_view, load_entity_permissions

    perms = await load_entity_permissions(getattr(ctx, "user", None), getattr(ctx, "is_admin", False))
    return lambda eid: can_view(perms, eid)


async def sibling_candidates(idx, entity_id: str, states: list[dict] | None,
                             allowed: Callable[[str], bool]) -> tuple[list[str], list[str], list[str]]:
    """(playable siblings the caller may use, RBAC-denied ones, offline ones), in preference order.

    Order: the player whose queue drives ``entity_id`` (Music Assistant's twin
    of an HA player), then the playable entities on the same physical device
    (``device_id``), then a same-named twin elsewhere. Hidden protocol legs are
    never candidates: only ``media_targets()`` (which drops hidden entities) and
    the states' own queues are consulted. A sibling whose state is unavailable
    or unknown, or that the index marks unavailable, is not usable for playback
    -- it is reported separately so the caller can say what is wrong.
    """
    queues = {str(s.get("entity_id")): (s.get("attributes") or {}).get("active_queue") for s in states or []}
    driving = [e for e, q in queues.items() if q == entity_id and idx.has(e, PLAYS_MEDIA)]
    dev = idx.device_of(entity_id)
    same_device = [e for e in idx.media_targets()
                   if dev and idx.device_of(e) == dev and idx.has(e, PLAYS_MEDIA) and e != entity_id]
    names = _friendly_names(states)
    own = _plain_name(names.get(entity_id, ""))
    same_name = [e for e in idx.media_targets()
                 if own and e not in same_device and e != entity_id and idx.has(e, PLAYS_MEDIA)
                 and _plain_name(names.get(e, "")) == own]
    seen: set[str] = set()
    ordered: list[str] = []
    for e in driving + same_device + same_name:
        if e not in seen:
            seen.add(e)
            ordered.append(e)

    by_eid = {str(s.get("entity_id")): s.get("state") for s in states or []}

    def offline(e: str) -> bool:
        cap = idx.get(e) or {}
        return by_eid.get(e) in (None, "unavailable", "unknown") or cap.get("available") is False

    usable = [e for e in ordered if allowed(e) and not offline(e)]
    denied = [e for e in ordered if not allowed(e)]
    unreachable = [e for e in ordered if allowed(e) and offline(e)]
    return usable, denied, unreachable


def _display_name(idx, entity_id: str, states: list[dict] | None) -> str:
    """The entity's friendly name when the states have it, else its id (never invented)."""
    return _friendly_names(states).get(entity_id) or entity_id


async def map_to_playable(entity_id: str, ctx, *, purpose: str | None = None,
                          may_use: Callable[[str], bool] | None = None,
                          idx=None, states: list[dict] | None = None) -> TargetResolution:
    """The playable entity ``entity_id`` means.

    ``entity_id`` itself when it can play media (or the hub has no capability
    index to ask -- a plain Home Assistant keeps its old behaviour). Otherwise
    the playable sibling on the same physical device, chosen by what it can do
    (``purpose`` "video" prefers a screen, else the first deterministic
    candidate). Raises :class:`TargetUnusable` when the target can only announce
    and no playable sibling may be used -- never a silent fallback.
    """
    from services.execution import ha_client

    if idx is None:
        from services.execution.handlers.media import _routing_index

        try:
            idx = await _routing_index(getattr(ctx, "ha_url", None), getattr(ctx, "ha_token", None),
                                       "playback target")
        except Exception as e:
            # The hub did not answer (it is not a plain HA's 404). Guessing at
            # siblings would be worse than keeping what was named; the caller's
            # own resolution already ran, so playback proceeds as before.
            log.warning(f"[media/target] capability index did not answer for {entity_id}: {e}")
            return TargetResolution(entity_id=entity_id,
                                    reason="the hub's index did not answer; keeping the named target",
                                    requested=entity_id)
    if idx is None:
        return TargetResolution(entity_id=entity_id, reason="no capability index to map by",
                                requested=entity_id)
    if entity_id not in idx:
        return TargetResolution(entity_id=entity_id, reason="the capability index does not know it",
                                requested=entity_id)
    if idx.has(entity_id, PLAYS_MEDIA):
        return TargetResolution(entity_id=entity_id, reason="it can play media", requested=entity_id)

    if states is None:
        states = await ha_client.get_states(getattr(ctx, "ha_url", None), getattr(ctx, "ha_token", None)) or []
    allowed = await _allowed(ctx, may_use)
    usable, denied, unreachable = await sibling_candidates(idx, entity_id, states, allowed)
    name = _display_name(idx, entity_id, states)
    kind = "can only announce" if idx.has(entity_id, "announce") else "cannot play media"
    if not usable:
        if denied:
            raise TargetUnusable(
                f"{name} {kind}; the playable speaker that shares its device is not one you may use, "
                f"so I can't play media there.")
        if unreachable:
            raise TargetUnusable(
                f"{name} {kind}; the playable speaker that shares its device is unavailable, "
                f"so I can't play media there.")
        raise TargetUnusable(
            f"{name} {kind} and has no playable speaker of its own, "
            f"so I can't play media there. Name a speaker that can play media.")

    def rank(eid: str) -> tuple:
        screen = 0 if (purpose == "video" and idx.is_screen(eid)) else 1
        return (screen, *_rank(idx, states, eid))

    picked = sorted(usable, key=rank)[0]
    queues = {str(s.get("entity_id")): (s.get("attributes") or {}).get("active_queue") for s in states or []}
    if queues.get(picked) == entity_id:
        reason = "the player whose queue drives it"
    elif idx.device_of(picked) == idx.device_of(entity_id):
        reason = "the playable speaker on the same device"
    else:
        reason = "a playable twin of it"
    if purpose == "video" and idx.is_screen(picked):
        reason += " (it shows video)"
    return TargetResolution(entity_id=picked, reason=reason, requested=entity_id, mapped=True)


async def satellite_speaker(sat: str, ctx, *, may_use: Callable[[str], bool] | None = None,
                            idx=None) -> str | None:
    """The satellite's own playable speaker, or None when it has none the caller may use.

    The satellite entity itself when it can play media, else the playable sibling
    on its device. Never another room's player: this is the satellite's own
    speaker or nothing, so "play music" at a satellite never borrows the room's
    TV. RBAC applies to the sibling like everywhere else.
    """
    from services.execution import ha_client

    if idx is None:
        from services.execution.handlers.media import _routing_index

        try:
            idx = await _routing_index(getattr(ctx, "ha_url", None), getattr(ctx, "ha_token", None),
                                       "satellite speaker")
        except Exception as e:
            log.warning(f"[media/target] capability index did not answer for {sat}: {e}")
            return None
    if idx is None or sat not in idx:
        return None
    allowed = await _allowed(ctx, may_use)
    states = await ha_client.get_states(getattr(ctx, "ha_url", None), getattr(ctx, "ha_token", None)) or []
    by_eid = {str(s.get("entity_id")): s.get("state") for s in states or []}
    if (idx.has(sat, PLAYS_MEDIA) and allowed(sat)
            and by_eid.get(sat) not in (None, "unavailable", "unknown")):
        return sat
    dev = idx.device_of(sat)
    if not dev:
        return None
    usable, _denied, _unreachable = await sibling_candidates(idx, sat, states, allowed)
    same_device = [e for e in usable if idx.device_of(e) == dev]
    if not same_device:
        return None
    return sorted(same_device, key=lambda e: _rank(idx, states, e))[0]


async def resolve_request_target(req, *, purpose: str | None = None) -> TargetResolution | None:
    """Map a gateway-reachable handler's ``req.entity_id`` to a playable entity.

    For the handler entry points the gateway reaches directly (Audiobookshelf,
    podcast playback) that never pass through ``handle_media_play``. Returns
    None when there is no entity target to map; raises :class:`TargetUnusable`
    when the target can only announce and no playable sibling may be used.
    """
    entity_id = getattr(req, "entity_id", None)
    if not entity_id:
        return None
    from services.execution import ha_client

    entity_id = ha_client.sanitize_entity_id("media_player", entity_id)
    ctx = getattr(req, "user_context", None)
    return await map_to_playable(entity_id, ctx, purpose=purpose)
