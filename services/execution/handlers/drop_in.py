"""Native Echo-to-Echo Drop In, through the hub's ``echo-dot-assist`` nodes.

Every Echo running ``echo-dot-assist`` (hassmic) exposes the same small surface:

* ``esphome.<node>_drop_in`` with ``{"target": "<node or name>"}`` starts a call;
* ``sensor.<node>_drop_in`` is ``idle``, ``calling``, ``ringing`` or ``connected``;
* ``sensor.<node>_drop_in_with`` names the peer;
* ``button.<node>_end_drop_in`` hangs up;
* ``event.<node>_drop_in_result`` reports why a call did or did not connect;
* ``switch.<node>_do_not_disturb`` and the node's mute switch gate a call.

This handler discovers those nodes from the hub's states, resolves the source
and destination Echoes (including a person's room through Bluetooth presence),
starts or ends the call, and speaks the hub's result. It never guesses a room,
a device or a hub: anything it cannot resolve is said plainly.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from services.execution import capability_index, ha_client, hardware_router, media_vocabulary, room_presence
from services.execution.schemas import ExecutionResult, UserContext
from services.execution.schemas_drop_in import DropInRequest

log = logging.getLogger("execution.drop_in")

#: How long the hub gets to report the result of a started Drop In.
DROP_IN_WAIT_S = 4.5
#: How often the result event is polled while waiting.
DROP_IN_POLL_S = 0.15

_SENSOR = re.compile(r"^sensor\.(.+)_drop_in$")
_BUTTON = re.compile(r"^button\.(.+)_end_drop_in$")
_EVENT = re.compile(r"^event\.(.+)_drop_in_result$")
_DND = re.compile(r"^switch\.(.+)_do_not_disturb$")
_ACTIVE_STATES = ("calling", "ringing", "connected")
#: A "mute" switch says muted when it is on; a "microphone" switch says muted
#: when it is off. A microphone switch that is on means the mic is enabled.
_MUTE_ON = frozenset({"mute", "muted", "mic_mute", "microphone_mute", "microphones_off"})
_MIC_OFF = frozenset({"microphone", "microphones", "mic"})


@dataclass
class DropInNode:
    """One Echo's Drop In entities and current state."""

    node: str
    sensor: str | None = None
    button: str | None = None
    event: str | None = None
    satellite: str | None = None
    area_id: str | None = None
    label: str = ""
    state: str = "unknown"
    peer: str = ""
    dnd: bool = False
    muted: bool = False
    #: The hub device the Drop In entities belong to (the registries' device_id).
    device_id: str | None = None
    #: The ESPHome hardware node with underscores ("echo_show_8_624568"): what the
    #: Drop In action is really called, renamed Echo or not.
    service_node: str | None = None
    #: The hardware node as hassmic names it ("echo-dot-3-1a5cba"): what the
    #: peer Echo answers to in its Drop In network.
    peer_node: str | None = None
    #: True when this node's HomeHub device is a Jarvis kiosk satellite, so the
    #: call is routed through the jarvis_kiosk service instead of esphome.
    is_kiosk: bool = False

    @property
    def active(self) -> bool:
        return self.state in _ACTIVE_STATES


def _slug(value: Any, sep: str) -> str:
    """Lowercase letters and digits joined by one ``sep`` ("Echo Show 8 624568" -> "echo_show_8_624568")."""
    return re.sub(r"[^a-z0-9]+", sep, str(value or "").strip().lower()).strip(sep)


def _norm(value: Any) -> str:
    return _slug(value, "_")


def _room_slug(value: Any) -> str:
    slug = _norm(value)
    return slug[4:] if slug.startswith("the_") else slug


def _humanize(value: Any) -> str:
    return " ".join(part.capitalize() for part in _norm(value).split("_") if part)


def _state_map(states: list[dict] | None) -> dict[str, dict]:
    return {
        str(state.get("entity_id") or ""): state
        for state in states or []
        if isinstance(state, dict) and state.get("entity_id")
    }


def _state_text(state: dict | None) -> str:
    return str((state or {}).get("state") or "").strip().lower()


def _friendly_name(state: dict | None) -> str:
    return str(((state or {}).get("attributes") or {}).get("friendly_name") or "").strip()


def _node_from_entity(entity_id: str) -> str | None:
    for pattern in (_SENSOR, _BUTTON, _EVENT):
        match = pattern.match(entity_id)
        if match:
            return match.group(1)
    return None


def _satellite_score(entity_id: str, state: dict, node: DropInNode, idx: Any) -> int:
    """How strongly one ``assist_satellite.*`` entity belongs to one Drop In node."""
    obj = entity_id.split(".", 1)[-1]
    score = 0
    if obj == node.node:
        score = 100
    elif obj in node.node or node.node in obj:
        score = 80
    else:
        friendly = _norm(_friendly_name(state))
        if node.node.replace("_", " ") in friendly:
            score = 60
    if idx is not None:
        try:
            satellite_area = idx.area_of(entity_id)
            node_area = node.area_id or (idx.area_of(node.sensor) if node.sensor else None)
        except Exception:  # an index that cannot answer is no worse than no index
            satellite_area = node_area = None
        if satellite_area and node_area and satellite_area == node_area:
            score = max(score, 70)
    return score


def _discover(states: list[dict] | None, idx: Any = None) -> dict[str, DropInNode]:
    """Every Echo that exposes the Drop In surface, keyed by its ``<node>`` slug."""
    by_id = _state_map(states)
    nodes: dict[str, DropInNode] = {}
    for entity_id in by_id:
        node = _node_from_entity(entity_id)
        if node is None:
            continue
        entry = nodes.setdefault(node, DropInNode(node=node))
        if _SENSOR.match(entity_id):
            entry.sensor = entity_id
        elif _BUTTON.match(entity_id):
            entry.button = entity_id
        elif _EVENT.match(entity_id):
            entry.event = entity_id

    satellites = [
        (entity_id, state) for entity_id, state in by_id.items()
        if entity_id.startswith("assist_satellite.")
    ]
    for node in nodes.values():
        if idx is not None:
            for entity_id in (node.sensor, node.button, node.event):
                if entity_id:
                    node.area_id = node.area_id or idx.area_of(entity_id)
        node.state = _state_text(by_id.get(node.sensor or "")) or "unknown"
        node.peer = _state_text(by_id.get(f"sensor.{node.node}_drop_in_with"))
        if node.peer in ("unknown", "unavailable"):
            node.peer = ""
        dnd = by_id.get(f"switch.{node.node}_do_not_disturb")
        node.dnd = _state_text(dnd) == "on"
        for entity_id, state in by_id.items():
            obj = entity_id.split(".", 1)[-1]
            if not obj.startswith(f"{node.node}_"):
                continue
            rest = obj[len(node.node) + 1:]
            power = _state_text(state)
            if (rest in _MUTE_ON and power == "on") or (rest in _MIC_OFF and power == "off"):
                node.muted = True

    for entity_id, state in satellites:
        best: DropInNode | None = None
        best_score = 0
        for node in nodes.values():
            score = _satellite_score(entity_id, state, node, idx)
            if score > best_score:
                best, best_score = node, score
        if best is not None:
            best.satellite = entity_id

    for node in nodes.values():
        friendly = _friendly_name(by_id.get(node.satellite or ""))
        area_name = None
        if idx is not None and node.area_id:
            try:
                area_name = idx.area_name(node.area_id)
            except Exception:
                area_name = None
        node.label = str(friendly or area_name or _humanize(node.node)).strip()
    return nodes


async def _fetch_registries(hub_url: str, hub_token: str) -> tuple[list, list]:
    """The hub's entity and device registries; empty lists when either cannot be read."""
    entities, devices = await asyncio.gather(
        ha_client.hub_get_json(hub_url, hub_token, "/api/config/entity_registry/list"),
        ha_client.hub_get_json(hub_url, hub_token, "/api/config/device_registry/list"),
    )
    return (entities if isinstance(entities, list) else []), (devices if isinstance(devices, list) else [])


#: hassmic spells Latin-1 letters out when it makes a node name ("Küchen Echo"
#: gets the node "kuechen-echo"), so the device-name fallback spells them the
#: same way (main.c's latin1_ascii table, upper and lower case alike).
_LATIN1 = (
    "a", "a", "a", "a", "ae", "a", "ae", "c", "e", "e", "e", "e", "i", "i", "i", "i",
    "d", "n", "o", "o", "o", "o", "oe", "", "o", "u", "u", "u", "ue", "y", "th", "ss",
    "a", "a", "a", "a", "ae", "a", "ae", "c", "e", "e", "e", "e", "i", "i", "i", "i",
    "d", "n", "o", "o", "o", "o", "oe", "", "o", "u", "u", "u", "ue", "y", "th", "y",
)
_LATIN1_MAP = str.maketrans({chr(0xC0 + i): text for i, text in enumerate(_LATIN1)})


def _hardware_node(device: dict) -> str | None:
    """An ESPHome device's hardware node name, from its registry entry.

    The ``configuration_url`` host is the node itself (``echo-dot-3-1a5cba.local``
    is the Echo whose node is ``echo-dot-3-1a5cba``); an address without a name
    (an IP) says nothing, and the device's registry name ("Echo Show 8 624568")
    is the next best.
    """
    host = ""
    url = str(device.get("configuration_url") or "")
    if url:
        try:
            host = (urlparse(url).hostname or "").strip().strip(".").lower()
        except ValueError:
            host = ""
    if host.endswith(".local"):
        host = host[: -len(".local")]
    if not any(c.isalpha() for c in host):  # an IP address is not a node name
        host = ""
    return host or _slug(str(device.get("name") or "").translate(_LATIN1_MAP), "-") or None


def _link_hardware(nodes: dict[str, DropInNode], states: list[dict] | None, entities: list, devices: list) -> None:
    """Join each node to its ESPHome hardware through the hub's registries.

    Renaming an Echo in the hub renames its entities, not its ESPHome node: the
    Drop In action stays ``esphome.<hardware_node>_drop_in`` while the sensor
    becomes ``sensor.<new_name>_drop_in`` (the live bug for "Jarvis Show", whose
    action is ``esphome.echo_show_8_624568_drop_in``). The registries say which
    device each entity belongs to and what that device's hardware is; they also
    settle which ``assist_satellite.*`` and which room belong to the node, where
    the states only ever suggest. Without a registry answer nothing is changed:
    the entity slugs stay the only truth, as before.
    """
    by_entity = {str(e.get("entity_id")): e for e in entities or []
                 if isinstance(e, dict) and e.get("entity_id")}
    by_device = {str(d.get("id")): d for d in devices or [] if isinstance(d, dict) and d.get("id")}
    if not by_entity or not by_device:
        return
    device_entities: dict[str, list[str]] = {}
    for entity_id, entry in by_entity.items():
        device_id = str(entry.get("device_id") or "")
        if device_id:
            device_entities.setdefault(device_id, []).append(entity_id)
    present = set(_state_map(states))
    for node in nodes.values():
        device_id = ""
        for entity_id in (node.sensor, node.button, node.event):
            entry = by_entity.get(entity_id or "")
            if entry and entry.get("device_id"):
                device_id = str(entry["device_id"])
                break
        device = by_device.get(device_id)
        if device is None:
            continue
        node.device_id = device_id
        # A Jarvis kiosk satellite device routes its Drop In through the
        # jarvis_kiosk service instead of esphome.{node}_drop_in.
        manufacturer = str(device.get("manufacturer") or "")
        model = str(device.get("model") or "")
        identifiers = device.get("identifiers") or []
        is_kiosk = (
            manufacturer == "Jarvis"
            or model == "Jarvis Android Kiosk"
            or any(
                isinstance(ident, (list, tuple)) and len(ident) >= 1 and str(ident[0]) == "jarvis_kiosk"
                for ident in identifiers
            )
        )
        node.is_kiosk = bool(is_kiosk)
        hardware = _hardware_node(device)
        if hardware:
            node.service_node = _slug(hardware, "_")
            node.peer_node = _slug(hardware, "-")
        owned = device_entities.get(device_id, [])
        satellites = sorted(e for e in owned if e.startswith("assist_satellite.") and (not present or e in present))
        if satellites:  # an authoritative satellite beats a fuzzy match, and a stale imported copy
            node.satellite = next((e for e in satellites if e.split(".", 1)[-1] == node.node), satellites[0])
        area = next((str(by_entity[e].get("area_id") or "") for e in owned if by_entity[e].get("area_id")), "")
        if not area:
            area = str(device.get("area_id") or "")
        if area:
            node.area_id = area


def _source_node(nodes: dict[str, DropInNode], satellite: str | None) -> DropInNode | None:
    """The Drop In node behind an ``assist_satellite.*`` entity (or a node slug)."""
    wanted = str(satellite or "").strip().lower()
    if not wanted:
        return None
    obj = wanted.split(".", 1)[-1]
    for node in nodes.values():
        if node.satellite and node.satellite.lower() == wanted:
            return node
    for node in nodes.values():
        if node.node == obj:
            return node
    matches = [node for node in nodes.values() if node.node in obj or obj in node.node]
    return sorted(matches, key=lambda node: node.node)[0] if matches else None


def _find_device(nodes: dict[str, DropInNode], device: str) -> DropInNode | None:
    """The node a person named, by node slug, entity id or friendly name."""
    raw = str(device or "").strip().lower()
    if "." in raw:
        raw = raw.split(".", 1)[-1]
    wanted = re.sub(r"_(?:end_)?drop_in(?:_result)?$", "", _norm(raw))
    if not wanted:
        return None
    for node in nodes.values():
        candidates = {_norm(node.node), _norm(node.label)}
        if node.satellite:
            candidates.add(_norm(node.satellite.split(".", 1)[-1]))
        if wanted in candidates:
            return node
    partial = [node for node in nodes.values() if wanted in _norm(node.node) or _norm(node.node) in wanted]
    return sorted(partial, key=lambda node: node.node)[0] if partial else None


def _room_matches(nodes: dict[str, DropInNode], room: str) -> list[DropInNode]:
    """Echoes whose own names or registry area say this room (a slug the index may not carry)."""
    wanted = _room_slug(room)
    if not wanted:
        return []
    found = []
    for node in nodes.values():
        haystacks = [_norm(node.node), _room_slug(node.label)]
        if node.satellite:
            haystacks.append(_norm(node.satellite.split(".", 1)[-1]))
        if node.area_id:
            haystacks.append(_norm(node.area_id))
        if any(wanted in haystack for haystack in haystacks if haystack):
            found.append(node)
    return sorted(found, key=lambda node: node.node)


def _nodes_in_room(nodes: dict[str, DropInNode], room: str, idx: Any) -> list[DropInNode]:
    """The Echoes in one room. An explicitly named room never falls back to another."""
    if idx is not None:
        area_id = idx.area_id_for(room)
        if area_id is not None:
            return sorted(
                (node for node in nodes.values() if node.area_id == area_id),
                key=lambda node: node.node,
            )
        # The index does not carry this room (a spelling only the devices know,
        # or an area the registry names differently). Match the Echo's own
        # names and registry area before refusing, so a room is never dropped
        # just because the hub's area list spells it another way.
        found = _room_matches(nodes, room)
        if found:
            return found
        idx.require_area(room)  # raises UnknownAreaError naming the hub's areas
        return []
    return _room_matches(nodes, room)


def _room_label(room: str, idx: Any) -> str:
    if idx is not None:
        try:
            name = idx.area_name(idx.require_area(room))
        except Exception:
            name = None
        if name:
            return str(name)
    return _humanize(room)


def _pick_destination(candidates: list[DropInNode], source: DropInNode) -> DropInNode:
    """A free Echo first: not the source, not in Do Not Disturb, not busy, not muted."""
    others = [node for node in candidates if node.node != source.node]
    return sorted(others, key=lambda node: (node.dnd, node.active, node.muted, node.node))[0]


def _utc(value: datetime) -> datetime:
    """Make a datetime comparable with an aware one; a naive stamp is read as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _timestamp(state: dict | None) -> datetime | None:
    """The newest ISO timestamp for an entity, for spotting a fresh result event.

    Home Assistant's ``event.*`` entities keep the monotonic firing time in
    ``state["state"]`` (and may repeat it in ``last_changed``/``last_updated``).
    """
    if not state:
        return None
    stamps: list[datetime] = []
    for key in ("state", "last_changed", "last_updated"):
        raw = state.get(key)
        if not raw:
            continue
        try:
            stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        stamps.append(_utc(stamp))
    return max(stamps) if stamps else None


def _advanced(state: dict | None, before: datetime | None) -> bool:
    """Whether ``state`` is a new event, not the stale event already on the hub."""
    after = _timestamp(state)
    if after is None:
        return False  # no timestamp means no evidence of a new event
    if before is None:
        return True
    return after > _utc(before)


def _event_type(state: dict | None) -> str:
    if not state:
        return ""
    attrs = state.get("attributes") or {}
    event = str(attrs.get("event_type") or state.get("state") or "").strip().lower()
    return "" if event in ("", "unknown", "unavailable") else event


def _reply(event: str, label: str) -> ExecutionResult:
    """The spoken answer for one ``drop_in_result`` event type."""
    service = "drop_in"
    detail = {"event": event}
    if event == "connected":
        return ExecutionResult.ok(f"Dropping in on {label}.", service=service, detail=detail)
    if event == "ringing":
        return ExecutionResult.ok(f"Ringing {label}.", service=service, detail=detail)
    if event == "do_not_disturb":
        return ExecutionResult.fail(f"{label} is in Do Not Disturb.", service=service, detail=detail)
    if event == "microphones_off":
        return ExecutionResult.fail(f"{label} has its microphones muted.", service=service, detail=detail)
    if event == "drop_in_off":
        return ExecutionResult.fail(f"Drop In is turned off on {label}.", service=service, detail=detail)
    if event == "busy":
        return ExecutionResult.fail(f"{label} is already on another call.", service=service, detail=detail)
    if event in ("declined", "not_answered", "no_answer"):
        return ExecutionResult.fail(f"{label} did not answer.", service=service, detail=detail)
    if event == "not_found":
        return ExecutionResult.fail(
            f"{label} is not in this Echo's Drop In network.", service=service, detail=detail
        )
    if event == "busy_here":
        return ExecutionResult.fail("This Echo is already on another call.", service=service, detail=detail)
    if event == "microphones_off_here":
        return ExecutionResult.fail("This Echo's microphones are muted.", service=service, detail=detail)
    if event == "cancelled":
        return ExecutionResult.fail("The Drop In was cancelled.", service=service, detail=detail)
    if event == "failed":
        return ExecutionResult.fail("The Drop In failed.", service=service, detail=detail)
    return ExecutionResult.fail("The Drop In failed.", service=service, detail=detail)


async def _wait_for_result(hub_url: str, hub_token: str, source: DropInNode,
                           before: datetime | None) -> str:
    """Poll the source's result event until it reports a new outcome or time runs out."""
    if not source.event:
        return ""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + DROP_IN_WAIT_S
    while True:
        state = await ha_client.get_state(hub_url, hub_token, source.event)
        event = _event_type(state)
        if event and _advanced(state, before):
            return event
        if loop.time() >= deadline:
            return ""
        await asyncio.sleep(DROP_IN_POLL_S)


def _precheck(source: DropInNode, destination: DropInNode) -> str | None:
    """Why a call cannot start, learned from states before asking the hub."""
    if source.active:
        return "This Echo is already on another call."
    if destination.dnd:
        return f"{destination.label} is in Do Not Disturb."
    if destination.state in ("off", "disabled"):
        return f"Drop In is turned off on {destination.label}."
    if destination.active:
        return f"{destination.label} is already on another call."
    if destination.muted:
        return f"{destination.label} has its microphones muted."
    return None


async def _person_room(req: DropInRequest, hub_url: str, hub_token: str,
                       person: str = "") -> tuple[str | None, str | None]:
    """``(room, person)`` for a person's current room, or the room as spoken."""
    person = (person or "").strip().lower() or str(req.target_user_id or "").strip().lower()
    named = room_presence.room_of_target(req.target_room or "")
    if not person and named:
        person = named
    if not person:
        return (str(req.target_room).strip() or None), None
    presence = await room_presence.resolve_room_target(person, hub_url, hub_token)
    return (presence.area_id or presence.room), person


#: Accounts that are not people, so never a name to resolve or an Echo's owner.
_NOT_PEOPLE = frozenset({"household", "default", "admin", "system", "guest", "jarvis", "raven"})


async def _identity_json(path: str, params: dict | None = None) -> Any:
    """One internal GET to Identity (name roster, device assignments); None when it cannot answer."""
    import aiohttp

    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    base = (IDENTITY_SVC_URL or "").rstrip("/")
    if not base:
        return None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client, client.get(
            f"{base}{path}", params=params, headers={"X-Internal-Secret": INTERNAL_SECRET},
        ) as resp:
            if resp.status != 200:
                log.info("[drop_in] identity %s answered HTTP %s", path, resp.status)
                return None
            return await resp.json(content_type=None)
    except Exception as exc:
        log.info("[drop_in] identity %s unavailable: %s", path, type(exc).__name__)
        return None


async def _resolve_person(spoken: str) -> str:
    """The username a spoken person's name means, or the name as heard.

    Speech hears "Michelle" for "michele", and a model may send a display name
    where Identity wants the username. Identity's name roster is the truth; when
    it cannot answer, the name as heard is used and the presence lookup says
    plainly if it matches nobody.
    """
    name = (spoken or "").strip().lower()
    if not name or name in _NOT_PEOPLE:
        return name
    roster = await _identity_json("/api/internal/name-roster")
    if not isinstance(roster, list):
        return name
    forms: dict[str, str] = {}
    for entry in roster:
        if not isinstance(entry, dict):
            continue
        username = str(entry.get("username") or "").strip().lower()
        if not username or username in _NOT_PEOPLE:
            continue
        display = str(entry.get("display_name") or username).strip()
        for form in (username, display.lower(), *(display.lower().split()[:1])):
            if form and form not in forms:
                forms[form] = username
    if name in forms:
        return forms[name]
    hit = media_vocabulary.best_match(name, list(forms))
    resolved = forms.get(hit, name) if hit else name
    if resolved != name:
        log.info("[drop_in] heard %r, looking for %s", name, resolved)
    return resolved


async def _device_assignments(person: str) -> list[str] | None:
    """The entity ids Identity has assigned to ``person``, or None when it cannot say."""
    if not person:
        return None
    body = await _identity_json("/api/internal/user-device-assignments", {"username": person})
    if not isinstance(body, dict) or not isinstance(body.get("device_ids"), list):
        return None
    return [str(item) for item in body["device_ids"] if str(item).strip()]


def _words(value: Any) -> set[str]:
    """The words in a name ("Jeremiah's Office" -> {"jeremiah", "s", "office"})."""
    return {word for word in re.split(r"[^a-z0-9]+", str(value or "").lower()) if word}


async def _persons_echo(nodes: dict[str, DropInNode], person: str, source: DropInNode,
                        idx: Any = None) -> DropInNode | None:
    """The Echo that answers for a person with no usable room: their own, else one named for them.

    Identity's device assignments are the authority (the Echo assigned to the
    person); an Echo named or roomed for them is the fallback ("Jeremiah" and the
    office Echo called "Jeremiah's Office"). Only the house's own Echoes are
    considered, never the one being asked from, and nothing outside the house.
    """
    for node in await _assigned_echoes(nodes, person):
        if node.node != source.node:
            return node
    wanted = _slug(person, " ")
    if not wanted:
        return None
    forms: list[tuple[DropInNode, str]] = []
    for node in sorted(nodes.values(), key=lambda n: n.node):
        if node.node == source.node:
            continue
        area = ""
        if node.area_id and idx is not None:
            try:
                area = str(idx.area_name(node.area_id) or "")
            except Exception:
                area = ""
        forms.extend((node, str(text)) for text in (node.label, area, node.area_id or "") if text)
    spoken = wanted.split()
    for node, text in forms:
        if spoken and all(word in _words(text) for word in spoken):
            return node
    hit = media_vocabulary.best_match(wanted, [text for _, text in forms])
    if hit:
        for node, text in forms:
            if text == hit:
                return node
    return None


async def _assigned_echoes(nodes: dict[str, DropInNode], person: str) -> list[DropInNode]:
    """The discovered Echoes Identity says are assigned to ``person`` (none when it cannot say)."""
    assigned = await _device_assignments(person)
    if not assigned:
        return []
    wanted = {entity_id.strip().lower() for entity_id in assigned}
    found = []
    for node in nodes.values():
        owned = {node.satellite, node.sensor, node.button, node.event}
        if any(entity_id and entity_id.lower() in wanted for entity_id in owned):
            found.append(node)
    return sorted(found, key=lambda node: node.node)


async def _start(req: DropInRequest, user_context: UserContext, nodes: dict[str, DropInNode],
                 states: list[dict], hub_url: str, hub_token: str, idx: Any) -> ExecutionResult:
    source_satellite = str(req.source_satellite or user_context.voice_satellite or "").strip()
    if not source_satellite:
        return ExecutionResult.fail(
            "I need to be asked from an Echo to start a Drop In.", service="drop_in"
        )
    source = _source_node(nodes, source_satellite)
    if source is None:
        return ExecutionResult.fail("That speaker cannot start an Echo Drop In.", service="drop_in")

    # Who the call is for, as speech said it and then as Identity spells it
    # ("Michelle" is the account "michele"): permission is checked for the
    # account the presence lookup will need.
    spoken = str(req.target_user_id or "").strip() or room_presence.room_of_target(req.target_room or "") or ""
    person = await _resolve_person(spoken.lower()) if spoken else ""
    caller = str(user_context.user or "").strip().lower()
    # Check permission before asking the hub for the room: a failed presence
    # lookup ("no beacon", "not home") would otherwise tell the caller where
    # the family member is, or at least that their beacon is not set up. The
    # house's own voice (the shared "household" account acting through the
    # assistant, e.g. the kitchen Echo Show) may call another in-home Echo for
    # anyone in the family: Drop In resolves only in-home rooms and devices,
    # never a phone, a GPS fix or anything outside the house. Every other caller
    # still needs the identity rule to see where the person is.
    in_home_voice = caller == "household" and str(user_context.via or "").strip().lower() == "assistant"
    if person and not in_home_voice and not await room_presence.may_see_room(caller, person):
        # Never name the room of someone the caller may not see.
        return ExecutionResult.fail(f"I can't share where {person} is.", service="drop_in")
    try:
        room, person = await _person_room(req, hub_url, hub_token, person)
    except room_presence.RoomTargetError as exc:
        # No current room is not the end: the person's own Echo may still answer,
        # so the reason is kept for the failure when nothing can.
        if not person:
            return ExecutionResult.fail(f"Drop In not started: {exc}.", service="drop_in")
        room, room_error = None, exc
    else:
        room_error = None

    if req.target_device:
        destination = _find_device(nodes, req.target_device)
        if destination is None:
            return ExecutionResult.fail(
                f"I couldn't find an Echo called {req.target_device}.", service="drop_in"
            )
    else:
        destination = None
        room_candidates: list[DropInNode] = []
        if room:
            try:
                room_candidates = _nodes_in_room(nodes, room, idx)
            except Exception as exc:
                return ExecutionResult.fail(f"Drop In not started: {exc}.", service="drop_in")
            if any(node.node != source.node for node in room_candidates):
                destination = _pick_destination(room_candidates, source)
        if destination is None and person:
            # Not in a room with another Echo, or not home at all: the person's
            # own Echo answers, and never the one being asked from.
            destination = await _persons_echo(nodes, person, source, idx)
        if destination is None:
            if room_error is not None:
                return ExecutionResult.fail(f"Drop In not started: {room_error}.", service="drop_in")
            if room_candidates:
                return ExecutionResult.fail(
                    f"You are already in the {_room_label(room, idx)}.", service="drop_in"
                )
            if room:
                return ExecutionResult.fail(
                    f"I couldn't find an Echo in the {_room_label(room, idx)}.", service="drop_in"
                )
            return ExecutionResult.fail("Tell me which room or Echo to drop in on.", service="drop_in")

    if destination.node == source.node:
        return ExecutionResult.fail(
            f"You are already in the {_room_label(room or destination.label, idx)}.", service="drop_in"
        )

    problem = _precheck(source, destination)
    if problem:
        return ExecutionResult.fail(problem, service="drop_in", detail={"target": destination.node})

    by_id = _state_map(states)
    before = _timestamp(by_id.get(source.event or ""))
    # The action is named for the ESPHome hardware ("echo_show_8_624568"), not the
    # renamed Echo ("jarvis_show"); the target is the node name the peer's hassmic
    # matches on ("echo-dot-3-1a5cba"). Both fall back to the entity slugs when the
    # registries could not say. A Jarvis kiosk source is called through the
    # jarvis_kiosk.drop_in service instead of esphome.{node}_drop_in.
    if source.is_kiosk:
        try:
            called = await ha_client.call_service(
                hub_url, hub_token, "jarvis_kiosk", "drop_in",
                service_data={
                    "source": source.peer_node or source.node,
                    "target": destination.peer_node or destination.node,
                    "target_kind": "kiosk" if destination.is_kiosk else "echo",
                },
            )
        except Exception as exc:
            log.warning("[drop_in] kiosk %s -> %s could not be started: %s",
                        source.node, destination.node, exc)
            return ExecutionResult.fail(f"Drop In could not start: {exc}.", service="drop_in")
    else:
        try:
            called = await ha_client.call_service(
                hub_url, hub_token, "esphome", f"{source.service_node or source.node}_drop_in",
                service_data={"target": destination.peer_node or destination.node},
            )
        except Exception as exc:
            log.warning("[drop_in] %s -> %s could not be started: %s", source.service_node or source.node,
                        destination.peer_node or destination.node, exc)
            return ExecutionResult.fail(f"Drop In could not start: {exc}.", service="drop_in")
    if not called.get("ok"):
        error = str(called.get("error") or "the hub refused it")
        log.warning("[drop_in] %s -> %s failed: %s", source.service_node or source.node,
                    destination.peer_node or destination.node, error)
        return ExecutionResult.fail(f"Drop In could not start: {error}.", service="drop_in")

    event = await _wait_for_result(hub_url, hub_token, source, before)
    if not event:
        return ExecutionResult.fail(
            f"{destination.label} did not answer.", service="drop_in",
            detail={"target": destination.node, "timed_out": True},
        )
    result = _reply(event, destination.label)
    if result.detail is None:
        result.detail = {}
    result.detail.update({"target": destination.node, "source": source.node})
    if destination.peer_node and destination.peer_node != destination.node:
        result.detail["peer_node"] = destination.peer_node
    if source.service_node and source.service_node != source.node:
        result.detail["service_node"] = source.service_node
    return result


async def _end(req: DropInRequest, user_context: UserContext, nodes: dict[str, DropInNode],
               hub_url: str, hub_token: str) -> ExecutionResult:
    source_satellite = str(req.source_satellite or user_context.voice_satellite or "").strip()
    if source_satellite:
        source = _source_node(nodes, source_satellite)
        if source is None:
            return ExecutionResult.fail("That speaker cannot end an Echo Drop In.", service="drop_in")
        target = source if source.active else None
    else:
        active = sorted((node for node in nodes.values() if node.active), key=lambda node: node.node)
        target = active[0] if active else None
    if target is None:
        return ExecutionResult.fail("No Drop-In is active.", service="drop_in")
    if not target.button:
        return ExecutionResult.fail("This Echo cannot hang up a Drop In.", service="drop_in")
    try:
        called = await ha_client.call_service(hub_url, hub_token, "button", "press", entity_id=target.button)
    except Exception as exc:
        log.warning("[drop_in] %s could not hang up: %s", target.node, exc)
        return ExecutionResult.fail(f"Drop In could not end: {exc}.", service="drop_in")
    if not called.get("ok"):
        error = str(called.get("error") or "the hub refused it")
        log.warning("[drop_in] %s could not hang up: %s", target.node, error)
        return ExecutionResult.fail(f"Drop In could not end: {error}.", service="drop_in")
    return ExecutionResult.ok("Drop In ended.", service="drop_in", detail={"node": target.node})


def _status(nodes: dict[str, DropInNode]) -> ExecutionResult:
    active = sorted((node for node in nodes.values() if node.active), key=lambda node: node.node)
    calls = [
        {"node": node.node, "label": node.label, "state": node.state, "with": node.peer or None}
        for node in active
    ]
    if not active:
        return ExecutionResult.ok("No Drop-In calls are active.", service="drop_in", detail={"calls": []})
    parts = []
    for node in active:
        if node.state == "connected" and node.peer:
            parts.append(f"{node.label} is connected with {_humanize(node.peer)}")
        elif node.state == "connected":
            parts.append(f"{node.label} is connected")
        elif node.state == "ringing":
            parts.append(f"{node.label} is ringing")
        elif node.state == "calling":
            parts.append(f"{node.label} is calling")
        else:
            parts.append(f"{node.label} is {node.state}")
    return ExecutionResult.ok(
        "Drop In active: " + "; ".join(parts) + ".", service="drop_in", detail={"calls": calls}
    )


async def handle_drop_in(req: DropInRequest, user_context: UserContext) -> ExecutionResult:
    """Start, end, or report native Echo Drop In calls."""
    hub_url, hub_token = hardware_router.hub_pair(user_context)
    if not hub_url:
        return ExecutionResult.fail(hardware_router.NO_HUB_MESSAGE, service="drop_in")
    if not hub_token:
        return ExecutionResult.fail("The home hub token is not configured for this user.", service="drop_in")

    try:
        states = await ha_client.get_states(hub_url, hub_token)
    except Exception as exc:
        log.warning("[drop_in] could not read the home hub: %s", exc)
        return ExecutionResult.fail(f"Could not read the home hub: {exc}", service="drop_in")

    idx = None
    try:
        idx = await capability_index.routing_index(hub_url, hub_token, "Echo Drop In")
    except capability_index.CapabilityIndexError as exc:
        # Plain HA returns None (logged by routing_index). A hub that cannot build
        # its index is still usable through entity and friendly-name matching.
        log.warning("[drop_in] capability index unavailable: %s", exc)

    nodes = _discover(states, idx)
    action = str(req.action or "start").strip().lower()
    if action == "status":
        return _status(nodes)
    if action == "end":
        return await _end(req, user_context, nodes, hub_url, hub_token)
    if action == "start":
        try:
            entities, devices = await _fetch_registries(hub_url, hub_token)
        except Exception as exc:  # no registries is no disaster: the slugs still answer
            log.warning("[drop_in] could not read the hub's registries: %s", exc)
            entities = devices = []
        if entities and devices:
            _link_hardware(nodes, states, entities, devices)
        return await _start(req, user_context, nodes, states or [], hub_url, hub_token, idx)
    return ExecutionResult.fail(f"Unknown Drop In action {req.action!r}.", service="drop_in")
