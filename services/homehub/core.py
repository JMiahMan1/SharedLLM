"""The hub's core: states, events, the registry and service dispatch.

Shapes follow Home Assistant's own (state dicts, ``state_changed`` events,
service calls with ``entity_id``/``target``), because every Jarvis caller
already speaks that dialect and the point of the hub is that they keep working
when Home Assistant is gone.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
import json
import logging
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime, timedelta
from typing import Any

log = logging.getLogger("homehub")

UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"

#: How many service calls the hub keeps for its device history.
JOURNAL_MAX = 200
#: HA's UpdateEntityFeature.INSTALL: the integration can really install the latest version.
UPDATE_INSTALL = 1
#: The update services the hub answers itself (a skipped version is the hub's record, not the device's).
UPDATE_SKIP_SERVICES = ("skip", "clear_skipped")
#: How long a combined device's main copy has to carry out a command before the fallback gets it.
COMBINED_MAIN_TIMEOUT_S = 6.0
#: Commands that start playback are not handed to the fallback just because the main is slow: a Cast TV that
#: first switches app and then loads takes longer than 6 s, and the main's worker thread carries on after the
#: wait is given up, so the fallback played the same clip a few seconds after the main did (announcements
#: heard twice). They wait this long, past every media driver's own load timeout, and move on only on an error.
COMBINED_PLAY_SERVICES = frozenset({("media_player", "play_media")})
COMBINED_PLAY_TIMEOUT_S = 70.0

# Entity services a domain answers. A driver may support fewer; the hub only
# refuses a service no driver of that domain could ever handle.
ON_OFF_DOMAINS = {"light", "switch", "fan", "media_player", "remote", "siren", "input_boolean",
                  "automation", "script", "climate", "humidifier", "vacuum", "water_heater"}


#: Registry fields that say what an entity is or can do. They are the device's to tell: a driver (or the
#: flow that probed the device to add it) sets them through :meth:`Hub.confirm_entity` or by publishing a
#: state that carries them. A value that only the Home Assistant import supplied is a hint, never trusted
#: for capabilities, and is reported as ``imported`` (``EntityEntry.info_source``).
ENTITY_INFO_FIELDS = ("original_name", "original_device_class", "unit_of_measurement", "capabilities",
                      "supported_features", "entity_category", "original_icon", "translation_key")
#: The same for a device: what it is (maker, model, firmware, serial) and how it is reached (MAC, ids).
DEVICE_INFO_FIELDS = ("manufacturer", "model", "model_id", "sw_version", "hw_version", "serial_number",
                      "connections", "identifiers", "configuration_url")
#: Pseudo-field in ``EntityEntry.confirmed``: a driver has published this entity's state (so the state's
#: attributes, and a last state restored from the hub's own store, are the device's own).
STATE_CONFIRMED = "state"
#: The state attributes HA keeps in the entity registry's ``capabilities``, per domain. A driver publishing
#: them is the device telling the hub; ``Hub.publish`` copies them into the registry as confirmed.
CAPABILITY_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "light": ("supported_color_modes", "min_color_temp_kelvin", "max_color_temp_kelvin", "min_mireds",
              "max_mireds", "effect_list"),
    "climate": ("hvac_modes", "min_temp", "max_temp", "target_temp_step", "fan_modes", "preset_modes",
                "swing_modes", "min_humidity", "max_humidity"),
    "water_heater": ("min_temp", "max_temp", "operation_list"),
    "humidifier": ("min_humidity", "max_humidity", "available_modes"),
    "media_player": ("source_list", "sound_mode_list"),
    "number": ("min", "max", "step", "mode"),
    "select": ("options",),
    "sensor": ("state_class", "options"),
    "fan": ("preset_modes",),
    "vacuum": ("fan_speed_list",),
    "event": ("event_types",),
    "remote": ("activity_list",),
    "siren": ("available_tones",),
    "text": ("min", "max", "pattern", "mode"),
}


def _has_value(value: Any) -> bool:
    return value not in (None, "", [], {}, 0)


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_context_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Origin:
    """Who or what asked for a service call, kept with the call and its state changes.

    ``kind`` is ``user`` (a person through an app, voice or chat), ``automation``, ``script``,
    ``scene``, ``scheduler``, ``helper``, ``api`` (an HA-compatible token or ``mobile_app``
    webhook), ``device`` (an integration acting on its own) or ``unknown``. ``client`` names the
    client a person used (web, android-app, android-widget, voice, chat, raven, homekit). The
    journal stores this so a later question can say who opened a door, not just that it moved.
    """

    kind: str = "unknown"
    client: str | None = None
    user_id: str | None = None
    user_name: str | None = None
    detail: str | None = None
    automation_id: str | None = None
    automation_name: str | None = None
    trigger: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value not in (None, "")}

    @classmethod
    def parse(cls, value: Origin | dict[str, Any] | str | None) -> Origin:
        """Read an Origin, a plain dict, or a JSON object (the ``X-Jarvis-Origin`` header)."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return cls()
            if text.startswith("{"):
                try:
                    value = json.loads(text)
                except ValueError:
                    return cls(kind="user", client=text)
            else:
                return cls(kind="user", client=text)
        if isinstance(value, dict):
            known = {f.name for f in fields(cls)}
            return cls(**{str(k): v for k, v in value.items() if k in known and v not in (None, "")})
        return cls()

    def label(self) -> str:
        if self.kind == "user":
            who = self.user_name or self.user_id or "someone"
            return f"{who} from {self.client}" if self.client else who
        if self.kind in ("automation", "script"):
            name = self.automation_name or self.automation_id or "an automation"
            return f"{self.kind} {name}"
        if self.kind == "scene":
            return f"scene {self.detail}" if self.detail else "a scene"
        if self.kind == "scheduler":
            return f"schedule {self.detail}" if self.detail else "a schedule"
        if self.kind == "helper":
            return f"helper {self.detail}" if self.detail else "a helper"
        if self.kind == "api":
            return f"API client {self.detail}" if self.detail else "an API client"
        if self.kind == "device":
            return "the device itself"
        return self.detail or self.kind


#: The service call running in this task, read by ``Hub.publish`` so states carry its context and origin.
_call_context: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "homehub_call_context", default=None)


class HubError(Exception):
    """A service call the hub understood but could not carry out."""

    status = 400


class ServiceNotFound(HubError):
    status = 400


class EntityNotFound(HubError):
    status = 404


class DeviceUnavailable(HubError):
    """The device did not answer. Callers treat this like HA's 'unavailable'."""

    status = 503


class AuthRequired(DeviceUnavailable):
    """The device answered but wants a password the entry does not have, or refused the one it has.

    Raised from a driver's setup or poll, it parks the entry in ``setup_error`` with no retries (HA's
    ``ConfigEntryAuthFailed``): trying a refused password again only locks the account (a Reolink camera locks
    it after a few tries). The entry shows what it needs (``needs``, read by ``entries.needs_of``) until an
    admin enters it, which reloads the entry. ``needs`` is ``"password"`` (the device's own password),
    ``"login"`` (an account's username and password), ``"pairing"`` (pair again: a TV or accessory that
    forgot the hub) or ``"bindkey"`` (a BLE sensor's encryption key).
    """

    def __init__(self, message: str = "", *, needs: str = "password") -> None:
        super().__init__(message)
        self.needs = needs


class SetupError(HubError):
    """A setup that cannot succeed however often it is tried (a required setting is missing or wrong).

    The entry is parked in ``setup_error`` with this reason, with no retries, until an admin changes or
    reloads it (HA's ``ConfigEntryError``). Anything else a setup raises is retried.
    """


class ReloadNeeded(HubError):
    """Raised from a driver's poll: the device now has parts the driver was not set up with.

    The entry is set up again at once (a camera that came back to its hub, say).
    """


@dataclass
class State:
    entity_id: str
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)
    last_changed: datetime = field(default_factory=utcnow)
    last_updated: datetime = field(default_factory=utcnow)
    context_id: str = field(default_factory=new_context_id)
    #: The person whose command caused this state (None when the device or an automation did it).
    context_user_id: str | None = None
    #: Who or what caused this state (``Origin.as_dict()``), so the journal can attribute a change.
    context_origin: dict[str, Any] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def object_id(self) -> str:
        return self.entity_id.split(".", 1)[1]

    @property
    def name(self) -> str:
        return str(self.attributes.get("friendly_name") or self.object_id.replace("_", " "))

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "state": self.state,
            "attributes": dict(self.attributes),
            "last_changed": self.last_changed.isoformat(),
            "last_reported": self.last_updated.isoformat(),
            "last_updated": self.last_updated.isoformat(),
            "context": {
                "id": self.context_id,
                "parent_id": None,
                "user_id": self.context_user_id,
                **({"origin": dict(self.context_origin)} if self.context_origin else {}),
            },
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> State:
        def ts(v: Any) -> datetime:
            if isinstance(v, datetime):
                return v
            try:
                return datetime.fromisoformat(str(v))
            except (TypeError, ValueError):
                return utcnow()

        return cls(
            entity_id=d["entity_id"],
            state=str(d.get("state", UNKNOWN)),
            attributes=dict(d.get("attributes") or {}),
            last_changed=ts(d.get("last_changed")),
            last_updated=ts(d.get("last_updated") or d.get("last_changed")),
            context_id=(d.get("context") or {}).get("id") or new_context_id(),
            context_user_id=(d.get("context") or {}).get("user_id"),
            context_origin=dict((d.get("context") or {}).get("origin") or {}),
        )


Listener = Callable[[str, dict[str, Any]], Any]


class EventBus:
    """Fire-and-forget events. Listeners may be sync or async; one failing never stops the others."""

    def __init__(self) -> None:
        self._listeners: list[tuple[str | None, Listener]] = []

    def subscribe(self, callback: Listener, event_type: str | None = None) -> Callable[[], None]:
        item = (event_type, callback)
        self._listeners.append(item)

        def unsubscribe() -> None:
            if item in self._listeners:
                self._listeners.remove(item)

        return unsubscribe

    def fire(self, event_type: str, data: dict[str, Any]) -> None:
        for wanted, cb in list(self._listeners):
            if wanted is not None and wanted != event_type:
                continue
            try:
                result = cb(event_type, data)
                if inspect.isawaitable(result):
                    task = asyncio.ensure_future(result)
                    task.add_done_callback(_log_task_error)
            except Exception:
                log.exception("event listener failed for %s", event_type)


def _log_task_error(task: asyncio.Future) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("async event listener failed: %r", task.exception())


class StateMachine:
    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._states: dict[str, State] = {}

    def get(self, entity_id: str) -> State | None:
        return self._states.get(entity_id)

    def all(self, domain: str | None = None) -> list[State]:
        if domain is None:
            return list(self._states.values())
        return [s for s in self._states.values() if s.domain == domain]

    def entity_ids(self) -> list[str]:
        return list(self._states)

    def set(self, entity_id: str, state: Any, attributes: dict[str, Any] | None = None, *,
            force: bool = False, context_id: str | None = None, restore: State | None = None,
            context_user_id: str | None = None, context_origin: dict[str, Any] | None = None) -> State:
        """Write a state; fires ``state_changed`` only when something changed (or ``force``).

        When the state is written during a service call, ``context_user_id`` and ``context_origin``
        (who asked and from where) fall back to the call's context, so every state change links to
        the command that caused it.
        """
        new_s = "" if state is None else str(state)
        attrs = dict(attributes or {})
        old = self._states.get(entity_id)
        if restore is not None:
            self._states[entity_id] = restore
            return restore
        if old is not None and not force and old.state == new_s and old.attributes == attrs:
            return old
        now = utcnow()
        last_changed = old.last_changed if old is not None and old.state == new_s else now
        if context_id is None or context_user_id is None or context_origin is None:
            ctx = _call_context.get()
            if ctx is not None:
                if context_id is None:
                    context_id = ctx.get("context_id")
                if context_user_id is None:
                    context_user_id = ctx.get("user_id")
                if context_origin is None:
                    context_origin = ctx.get("origin") or {}
        new = State(entity_id, new_s, attrs, last_changed, now, context_id or new_context_id(),
                    context_user_id=context_user_id, context_origin=context_origin or {})
        self._states[entity_id] = new
        self._bus.fire("state_changed", {"entity_id": entity_id, "old_state": old, "new_state": new})
        return new

    def remove(self, entity_id: str) -> None:
        old = self._states.pop(entity_id, None)
        if old is not None:
            self._bus.fire("state_changed", {"entity_id": entity_id, "old_state": old, "new_state": None})


@dataclass
class ConfigEntry:
    entry_id: str
    domain: str
    title: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    source: str = "import"
    disabled_by: str | None = None
    unique_id: str | None = None
    state: str = "not_loaded"  # loaded | setup_error | not_loaded | setup_retry
    reason: str | None = None
    #: What a parked entry needs from an admin (``AuthRequired.needs``); None otherwise. Not stored.
    needs: str | None = None
    #: When the entry was archived for going without contact (device_archive.py), ISO time; None while it is not.
    #: An archived entry is never set up or retried, and its entities are hidden and unavailable.
    archived_at: str | None = None

    def public(self) -> dict[str, Any]:
        """What HA's config_entries API shows: never the credentials in ``data``."""
        return {
            "entry_id": self.entry_id, "domain": self.domain, "title": self.title, "source": self.source,
            "state": self.state, "reason": self.reason, "disabled_by": self.disabled_by,
            "supports_options": False, "supports_remove_device": False, "supports_unload": True,
            "supports_reconfigure": False, "pref_disable_new_entities": False, "pref_disable_polling": False,
            "supported_subentry_types": {}, "num_subentries": 0,
        }


@dataclass
class DeviceEntry:
    id: str
    name: str | None = None
    name_by_user: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    model_id: str | None = None
    sw_version: str | None = None
    hw_version: str | None = None
    serial_number: str | None = None
    area_id: str | None = None
    config_entries: list[str] = field(default_factory=list)
    identifiers: list[list[str]] = field(default_factory=list)
    connections: list[list[str]] = field(default_factory=list)
    via_device_id: str | None = None
    disabled_by: str | None = None
    #: ``"user"`` when a person hid the device (a duplicate another integration also sees). A hidden device
    #: keeps working; only the lists people and Jarvis browse leave it out (``set_device_hidden``).
    hidden_by: str | None = None
    entry_type: str | None = None
    labels: list[str] = field(default_factory=list)
    #: Names a person gave this device (an alias or ``name_by_user`` becomes its canonical display name).
    aliases: list[str] = field(default_factory=list)
    configuration_url: str | None = None
    #: The ``DEVICE_INFO_FIELDS`` the device itself reported (through its driver or the flow that added it).
    confirmed: list[str] = field(default_factory=list)
    #: When this one device was archived (a device of an entry shared by many, a Matter node or a Cast device;
    #: device_archive.py), ISO time. A device of an archived entry is archived with it without this being set.
    archived_at: str | None = None
    #: Hierarchical sub-categories, e.g. ["lighting", "recessed"].
    sub_categories: list[str] = field(default_factory=list)
    #: Cross-room logical groups (e.g. breaker/circuit names shared across rooms).
    breaker_groups: list[str] = field(default_factory=list)
    #: Portable/RV hardware: preserves stable identity across network changes.
    nomadic: bool = False
    #: Current connectivity profile for nomadic hardware (home_wifi/mobile_hotspot/rv_park_wifi/offline_local).
    connectivity_profile: str | None = None
    #: Allowed connectivity profiles for this nomadic device.
    connectivity_profiles: list[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        return self.name_by_user or (self.aliases[0] if self.aliases else None) or self.name or ""

    def info_source(self) -> dict[str, str]:
        """``field -> "device" | "imported"`` for every info field that has a value."""
        return {f: "device" if f in self.confirmed else "imported"
                for f in DEVICE_INFO_FIELDS if _has_value(getattr(self, f))}

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["primary_config_entry"] = self.config_entries[0] if self.config_entries else None
        d["info_source"] = self.info_source()
        return d


#: The turns a camera's picture can be given (clockwise degrees), for a camera mounted on its side or upside down.
CAMERA_ROTATIONS = (0, 90, 180, 270)


def camera_rotation(entity: EntityEntry) -> int:
    """How far to turn this camera's picture, from its entity options (``{"camera": {"rotation": 90}}``)."""
    value = ((entity.options or {}).get("camera") or {}).get("rotation", 0)
    return int(value) if value in CAMERA_ROTATIONS and not isinstance(value, bool) else 0


@dataclass
class EntityEntry:
    entity_id: str
    platform: str
    unique_id: str = ""
    config_entry_id: str | None = None
    device_id: str | None = None
    area_id: str | None = None
    name: str | None = None
    original_name: str | None = None
    has_entity_name: bool = False
    icon: str | None = None
    original_icon: str | None = None
    device_class: str | None = None
    original_device_class: str | None = None
    unit_of_measurement: str | None = None
    capabilities: dict[str, Any] | None = None
    supported_features: int = 0
    disabled_by: str | None = None
    hidden_by: str | None = None
    entity_category: str | None = None
    aliases: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    translation_key: str | None = None
    #: The ``ENTITY_INFO_FIELDS`` the device itself reported, plus ``STATE_CONFIRMED`` once a driver published
    #: its state. Anything else in those fields came from the Home Assistant import and is only a hint.
    confirmed: list[str] = field(default_factory=list)
    #: Hierarchical sub-categories, e.g. ["power", "main_panel"].
    sub_categories: list[str] = field(default_factory=list)
    #: Cross-room logical groups (e.g. breaker/circuit names shared across rooms).
    breaker_groups: list[str] = field(default_factory=list)

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    def trusted(self, name: str) -> Any:
        """An info field's value when the device reported it; ``None`` when only the import did."""
        return getattr(self, name) if name in self.confirmed else None

    @property
    def state_confirmed(self) -> bool:
        return STATE_CONFIRMED in self.confirmed

    def info_source(self) -> dict[str, str]:
        """``field -> "device" | "imported"`` for every info field that has a value."""
        return {f: "device" if f in self.confirmed else "imported"
                for f in ENTITY_INFO_FIELDS if _has_value(getattr(self, f))}

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["id"] = self.unique_id
        d["info_source"] = self.info_source()
        return d


#: Known area categories. "whole_house" is the house-wide scope (spans all rooms).
AREA_CATEGORIES = ("room", "whole_house", "outdoor", "utility", "other")
WHOLE_HOUSE_AREA_ID = "whole_house"

#: Nomadic connectivity profiles for portable/RV hardware.
CONNECTIVITY_PROFILES = ("home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local")


@dataclass
class Area:
    area_id: str
    name: str
    floor_id: str | None = None
    aliases: list[str] = field(default_factory=list)
    icon: str | None = None
    labels: list[str] = field(default_factory=list)
    #: "room" (default) or "whole_house" for house-wide infrastructure spanning all rooms.
    category: str = "room"
    #: Hierarchical sub-categories, e.g. ["bathroom", "upstairs"].
    sub_categories: list[str] = field(default_factory=list)
    #: Cross-room logical groups (e.g. breaker/circuit names shared across rooms).
    breaker_groups: list[str] = field(default_factory=list)


@dataclass
class ServiceCall:
    domain: str
    service: str
    data: dict[str, Any]
    entity_ids: list[str]
    context_id: str = field(default_factory=new_context_id)
    return_response: bool = False
    #: Who asked (``X-Jarvis-Origin``), for the device history; None for the hub's own calls.
    origin: str | None = None


ServiceHandler = Callable[["Hub", ServiceCall], Awaitable[Any]]


class Driver:
    """One integration instance (one HA config entry) talking to real devices.

    A driver owns the entities whose ``config_entry_id`` is its entry. It sets
    their states through :meth:`publish` and carries out entity service calls
    in :meth:`async_call`. It must never block the event loop: wrap blocking
    libraries in ``asyncio.to_thread``.
    """

    platform: str = ""
    #: Seconds between :meth:`async_poll` calls; ``None`` means push-only.
    poll_interval: float | None = 30.0
    #: Seconds one :meth:`async_poll` may take before it counts as failed; ``None`` uses the runtime's default.
    poll_timeout: float | None = None
    #: Attributes of this driver's entities that history leaves out (HA's ``_unrecorded_attributes``), on top of
    #: the recorder's per-domain ones (recorder.py): values that churn without meaning anything later, such as a
    #: rotating token or a signal reading. The live state and the restored state keep them.
    unrecorded_attributes: frozenset[str] = frozenset()

    def __init__(self, hub: Hub, entry: ConfigEntry) -> None:
        self.hub = hub
        self.entry = entry
        self.log = logging.getLogger(f"homehub.{self.platform or entry.domain}")

    @property
    def entities(self) -> list[EntityEntry]:
        return [e for e in self.hub.entities.values()
                if e.config_entry_id == self.entry.entry_id and not e.disabled_by]

    def entity(self, entity_id: str) -> EntityEntry | None:
        e = self.hub.entities.get(entity_id)
        return e if e is not None and e.config_entry_id == self.entry.entry_id else None

    async def async_setup(self) -> None:
        """Connect and publish the first states. Raise to mark the entry ``setup_retry``."""

    async def async_poll(self) -> None:
        """Refresh states (called every ``poll_interval`` seconds)."""

    async def async_unload(self) -> None:
        """Close connections."""

    async def async_call(self, entity: EntityEntry, domain: str, service: str, data: dict[str, Any]) -> Any:
        raise ServiceNotFound(f"{self.platform} cannot run {domain}.{service} on {entity.entity_id}")

    def publish(self, entity: EntityEntry | str, state: Any, attributes: dict[str, Any] | None = None) -> State:
        return self.hub.publish(entity, state, attributes)

    def confirm_device(self, device: DeviceEntry | EntityEntry | str | None, **info: Any) -> DeviceEntry | None:
        """Record what the device itself reported about itself (maker, model, firmware, serial, MAC...).

        ``device`` is a device, its id, or one of its entities. The values overwrite whatever the import
        held and are marked as the device's own. ``None`` values are skipped (the protocol did not say).
        """
        if isinstance(device, EntityEntry):
            device = device.device_id
        dev_id = device.id if isinstance(device, DeviceEntry) else device
        if not dev_id:
            return None
        return self.hub.confirm_device(str(dev_id), **info)

    def confirm_entity(self, entity: EntityEntry | str, **info: Any) -> EntityEntry | None:
        """Record what the device reported about one entity (device class, unit, feature flags, ranges...)."""
        return self.hub.confirm_entity(entity, **info)

    def gone_entities(self) -> dict[str, str]:
        """``entity_id -> why`` for this entry's registry entities the integration says no longer exist.

        Not "unavailable" (a device that is off or away comes back): only what the integration's own,
        complete listing no longer has (Music Assistant dropped the player, the ESPHome node's firmware
        no longer has the entity). The prune dry run lists them (``entity_gone``) for a person to review;
        nothing is removed on this word alone. Empty until the driver has a complete listing.
        """
        return {}

    # -- entities the integration itself creates ----------------------------------------------------
    def registry_entity(self, domain: str, unique_id: str) -> EntityEntry | None:
        """This entry's registry entity of ``domain`` with ``unique_id`` (case-insensitive), disabled ones too."""
        want = str(unique_id).lower()
        return next((e for e in self.hub.entities.values()
                     if e.config_entry_id == self.entry.entry_id and e.domain == domain
                     and str(e.unique_id).lower() == want), None)

    def ensure_device(self, name: str, *, identifiers: list[list[str]] | None = None,
                      connections: list[list[str]] | None = None, reuse_single: bool = True,
                      **info: Any) -> DeviceEntry:
        """The device this entry's entities belong to, registering it the first time (HA's device_info).

        A device of this entry sharing one of the ``identifiers`` or ``connections`` is reused, else
        the entry's only device (unless ``reuse_single`` is False), else (as HA's device registry
        merges them) another integration's device with one of those ``connections``, which this entry
        then joins. ``info`` (manufacturer, model...) is confirmed as the device's own.
        ``reuse_single=False`` is for an integration with several devices: a new player with no
        identifier of its own must not be folded into whichever device the entry happened to have.
        """
        pairs = {tuple(map(str, p)) for p in (identifiers or []) + (connections or [])}
        mine = [d for d in self.hub.devices.values() if self.entry.entry_id in d.config_entries]
        dev = next((d for d in mine if pairs & {tuple(map(str, p)) for p in d.identifiers + d.connections}), None)
        if dev is None and reuse_single and len(mine) == 1:
            dev = mine[0]
        conns = {tuple(map(str, p)) for p in connections or []}
        if dev is None and conns:
            dev = next((d for d in self.hub.devices.values()
                        if conns & {tuple(map(str, p)) for p in d.connections}), None)
            if dev is not None:
                dev.config_entries.append(self.entry.entry_id)
                self.hub._save("device", dev)
                self.hub.bus.fire("device_registry_updated", {"action": "update", "device_id": dev.id})
        if dev is None:
            dev = DeviceEntry(id=uuid.uuid4().hex, name=name, config_entries=[self.entry.entry_id])
            self.hub.devices[dev.id] = dev
            self.hub._save("device", dev)
            self.hub.bus.fire("device_registry_updated", {"action": "create", "device_id": dev.id})
            self.log.info("%s: registered device %s", self.entry.title, name)
        fields = {k: v for k, v in info.items() if v not in (None, "")}
        if identifiers:
            fields["identifiers"] = identifiers
        if connections:
            fields["connections"] = connections
        if fields:
            self.hub.confirm_device(dev.id, **fields)
        if not dev.area_id:
            area = inherited_area_id(self.hub, dev)
            if area:
                dev.area_id = area
                self.hub._save("device", dev)
                self.hub.bus.fire("device_registry_updated", {"action": "update", "device_id": dev.id})
        return dev

    def ensure_entity(self, domain: str, unique_id: str, name: str | None = None, *,
                      device: DeviceEntry | None = None, disabled: bool = False, **info: Any) -> EntityEntry:
        """This entry's entity with ``unique_id``, registering it when the registry has none.

        HA's integrations create their entities when they set up; the hub's registry came from HA's,
        so an entity HA lost (or one a device gained since) would otherwise never appear. A registry
        entity that exists, disabled or not, is returned untouched: a person's choices win. ``name``
        is the entity's own name (``None`` for the device's main entity); ``info`` holds registry info
        fields (``original_device_class``, ``unit_of_measurement``...), confirmed as the device's own.
        ``disabled`` registers it disabled by the integration (diagnostics HA also hides).
        """
        ent = self.registry_entity(domain, unique_id)
        if ent is not None:
            return ent
        from services.homehub.flows import free_entity_id, slugify

        dev_name = (device.display_name if device else "") or self.entry.title
        base = slugify(f"{dev_name} {name}" if name else dev_name)
        ent = EntityEntry(entity_id=free_entity_id(self.hub, domain, base, set()), platform=self.entry.domain,
                          unique_id=unique_id, config_entry_id=self.entry.entry_id,
                          device_id=device.id if device else None, has_entity_name=device is not None,
                          disabled_by="integration" if disabled else None)
        self.hub.entities[ent.entity_id] = ent
        self.hub.inherit_device_hidden(ent)
        self.hub.confirm_entity(ent, original_name=name, **info)
        self.hub._save("entity", ent)
        self.hub.bus.fire("entity_registry_updated", {"action": "create", "entity_id": ent.entity_id})
        self.log.info("%s: registered %s (%s)", self.entry.title, ent.entity_id, unique_id)
        return ent

    @staticmethod
    def user_unit(entity: EntityEntry) -> str | None:
        """The display unit a person chose for a sensor (HA's ``options.sensor.unit_of_measurement``), if any.

        A person's choice may come from the import; the unit the integration reported there may not.
        """
        chosen = (entity.options.get("sensor") or {}).get("unit_of_measurement") if entity.options else None
        return str(chosen) if chosen else None

    def push_fed_entities(self) -> set[str]:
        """Entity ids a live push keeps current even while polls fail; the runtime leaves them available.

        Empty by default: a driver says which (and only while its push is actually connected).
        """
        return set()

    def mark_unavailable(self, entities: Iterable[EntityEntry] | None = None) -> None:
        for e in entities if entities is not None else self.entities:
            cur = self.hub.states.get(e.entity_id)
            attrs = dict(cur.attributes) if cur else {}
            self.hub.publish(e, UNAVAILABLE, attrs)


def _norm_device_pair(pair: Any) -> tuple[str, str] | None:
    if isinstance(pair, (list, tuple)) and len(pair) == 2:
        return (str(pair[0]).lower(), str(pair[1]).lower())
    return None


def _device_pair_set(values: list[list[str]] | None) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for p in values or []:
        pair = _norm_device_pair(p)
        if pair is not None:
            out.add(pair)
    return out


def inherited_area_id(hub: Hub, dev: DeviceEntry, *, _seen: set[str] | None = None) -> str | None:
    """Room for a device that has none: parent (via_device_id) or a linked primary twin.

    "Linked primary twin" is another device representing the same hardware (shares an identifier or
    connection) that already has a room. Top-level devices are preferred over via-device children.
    A device that already has an explicit area is never changed.
    """
    if dev.area_id:
        return dev.area_id
    seen = _seen or set()
    if dev.id in seen:
        return None
    seen.add(dev.id)

    if dev.via_device_id:
        parent = hub.devices.get(dev.via_device_id)
        if parent is not None:
            area = parent.area_id or inherited_area_id(hub, parent, _seen=seen)
            if area:
                return area

    idents = _device_pair_set(dev.identifiers)
    conns = _device_pair_set(dev.connections)
    if not idents and not conns:
        return None
    fallback: str | None = None
    for other in hub.devices.values():
        if other.id == dev.id or not other.area_id:
            continue
        if not (idents & _device_pair_set(other.identifiers) or conns & _device_pair_set(other.connections)):
            continue
        if other.via_device_id is None:
            return other.area_id
        if fallback is None:
            fallback = other.area_id
    return fallback


def propagate_inherited_area(hub: Hub, parent_id: str) -> list[str]:
    """Give a parent/primary device's room to unroomed child/twin devices.

    Only devices with no explicit manual area_id (None/empty) are changed. Propagates through
    via_device_id children and through "twin" devices sharing an identifier/connection.
    """
    parent = hub.devices.get(parent_id)
    if parent is None or not parent.area_id:
        return []
    updated: list[str] = []
    pidents = _device_pair_set(parent.identifiers)
    pconns = _device_pair_set(parent.connections)

    def _apply(dev: DeviceEntry) -> None:
        if dev.id == parent_id or dev.area_id or dev.id in updated:
            return
        dev.area_id = parent.area_id
        hub._save("device", dev)
        hub.bus.fire("device_registry_updated", {"action": "update", "device_id": dev.id})
        updated.append(dev.id)

    # Children linked via via_device_id (direct and nested).
    changed = True
    while changed:
        changed = False
        for dev in hub.devices.values():
            if dev.id == parent_id or dev.area_id or dev.id in updated:
                continue
            if dev.via_device_id and (dev.via_device_id == parent_id or dev.via_device_id in updated):
                _apply(dev)
                changed = True

    # Linked twins (same physical device) that are unroomed.
    if pidents or pconns:
        for dev in hub.devices.values():
            if dev.id == parent_id or dev.area_id or dev.id in updated:
                continue
            if pidents & _device_pair_set(dev.identifiers) or pconns & _device_pair_set(dev.connections):
                _apply(dev)

    return updated


class Hub:
    """Everything the API, the drivers and the automation engine share."""

    def __init__(self, *, time_zone: str = "UTC", location: dict[str, Any] | None = None) -> None:
        self.bus = EventBus()
        self.states = StateMachine(self.bus)
        self.config_entries: dict[str, ConfigEntry] = {}
        self.devices: dict[str, DeviceEntry] = {}
        self.entities: dict[str, EntityEntry] = {}
        self.areas: dict[str, Area] = {}
        self.floors: dict[str, dict[str, Any]] = {}
        self.drivers: dict[str, Driver] = {}
        #: Drivers for entities with no config entry, by platform: HA's helpers (helpers.py) keep their
        #: registry shape (no config entry), and their entity services reach the manager through this.
        self.platform_drivers: dict[str, Any] = {}
        self.services: dict[tuple[str, str], ServiceHandler] = {}
        self.service_schemas: dict[tuple[str, str], dict[str, Any]] = {}
        #: Services only an admin may call over the API (HA's ``async_register_admin_service``): recorder purges.
        self.admin_services: set[tuple[str, str]] = set()
        self.time_zone = time_zone
        self.location = location or {}
        self.started_at = utcnow()
        #: The Store, when the service runs with one (drivers keeping their own data use it).
        self.store: Any = None
        #: The folder drivers keep files in (camera clips waiting for upload), set by the service.
        self.data_dir: str | None = None
        #: Jarvis's own Nextcloud account (url, username, password), read once at start; None when unset.
        self.household_nextcloud: dict[str, str] | None = None
        #: HA entity-registry uuid -> entity_id; HA device triggers name entities by that uuid.
        self.entity_registry_ids: dict[str, str] = {}
        #: Entities a driver has published a state for since the hub started.
        self.live: set[str] = set()
        #: Combined duplicates (duplicates.py): each copy's entity id -> ``(main, fallback)`` entity ids. Both ids
        #: show one shared state, the main's while it is available, else the fallback's; commands go to the main
        #: and, when it fails, to the fallback (``_call_combined``).
        self.combined: dict[str, tuple[str, str]] = {}
        #: Each combined copy's own last state, as its driver published it.
        self.copy_states: dict[str, State] = {}
        #: Combined mains whose last command the fallback carried out: the fallback's state is the true one until
        #: the main says something new.
        self.fallback_active: set[str] = set()
        #: The most recent service calls, newest last: who asked (``X-Jarvis-Origin``), what, and which entities.
        #: The device history: a person, a routine, a weather rule or the hub itself.
        self.journal: list[dict[str, Any]] = []

    # -- registry -----------------------------------------------------------
    def entity_area_id(self, entity_id: str) -> str | None:
        e = self.entities.get(entity_id)
        if e is None:
            return None
        if e.area_id:
            return e.area_id
        dev = self.devices.get(e.device_id or "")
        if dev is None:
            return None
        if dev.area_id:
            return dev.area_id
        # An unroomed child entity/device inherits its parent device's room (via_device).
        seen: set[str] = set()
        current = dev
        while current.via_device_id and current.via_device_id not in seen:
            seen.add(current.id)
            parent = self.devices.get(current.via_device_id)
            if parent is None:
                return None
            if parent.area_id:
                return parent.area_id
            current = parent
        return None

    def area_name(self, entity_id_or_area: str) -> str | None:
        if entity_id_or_area in self.areas:
            return self.areas[entity_id_or_area].name
        area_id = self.entity_area_id(entity_id_or_area)
        if area_id is None and entity_id_or_area in self.devices:
            area_id = self.devices[entity_id_or_area].area_id
        return self.areas[area_id].name if area_id in self.areas else None

    def area_id_by_name(self, name: str) -> str | None:
        if name in self.areas:
            return name
        low = name.strip().lower()
        for a in self.areas.values():
            if a.name.lower() == low or low in (x.lower() for x in a.aliases):
                return a.area_id
        return None

    def area_entities(self, area: str) -> list[str]:
        area_id = self.area_id_by_name(area)
        if area_id is None:
            return []
        return [eid for eid in self.entities if self.entity_area_id(eid) == area_id]

    def device_entities(self, device_id: str) -> list[str]:
        return [e.entity_id for e in self.entities.values() if e.device_id == device_id]

    # -- hidden devices --------------------------------------------------------
    def is_hidden(self, entity_id: str) -> bool:
        """Left out of what people and Jarvis browse: hidden itself, on a hidden device, or archived. A hidden
        entity still works; an archived one does not (``archived_reason``)."""
        e = self.entities.get(entity_id)
        if e is None:
            return False
        if e.hidden_by:
            return True
        dev = self.devices.get(e.device_id or "")
        return bool(dev and dev.hidden_by) or self.archived_reason(entity_id) is not None

    # -- archived devices (device_archive.py) ----------------------------------------------
    def device_archived(self, dev: DeviceEntry) -> bool:
        """Archived on its own, or every config entry it belongs to is archived."""
        if dev.archived_at:
            return True
        links = [self.config_entries[x] for x in dev.config_entries if x in self.config_entries]
        return bool(links) and all(e.archived_at for e in links)

    def archived_reason(self, entity_id: str) -> str | None:
        """Why a command to ``entity_id`` cannot run because its device is archived; None when it is not."""
        e = self.entities.get(entity_id)
        if e is None:
            return None
        entry = self.config_entries.get(e.config_entry_id or "")
        dev = self.devices.get(e.device_id or "")
        if entry is not None and entry.archived_at:
            since = entry.archived_at
            name = entry.title or entry.domain
        elif dev is not None and dev.archived_at:
            since = dev.archived_at
            name = dev.display_name or dev.id
        else:
            return None
        return (f"device archived: {name} was archived on {str(since)[:10]} after going without contact; "
                "restore it under Devices > Setup > Archived devices")

    def device_action_source(self, domain: str, service: str) -> tuple[str, bool] | None:
        """The device that would offer ``domain.service`` and whether it is connected now.

        An ESPHome node's user-defined actions come and go with its connection, so a missing one can mean the
        node is offline or that its firmware does not define that action. The name is what a person calls the
        device; ``False`` means no loaded driver is connected (or the entry is not loaded at all).
        """
        if not self.is_device_action(domain, service):
            return None
        for entry in self.config_entries.values():
            if entry.archived_at:
                continue
            if domain == "esphome" and entry.domain == "esphome":
                prefix = str(entry.data.get("device_name") or "").replace("-", "_")
                if not prefix or not (service == prefix or service.startswith(prefix + "_")):
                    continue
            elif domain == "notify" and entry.domain == "mobile_app":
                name = unicodedata.normalize("NFKD", str(entry.data.get("device_name") or entry.title or ""))
                slug = re.sub(r"[^a-z0-9]+", "_", name.encode("ascii", "ignore").decode().lower()).strip("_")
                prefix = f"mobile_app_{slug}" if slug else ""
                if not prefix or not (service == prefix or service.startswith(prefix + "_")):
                    continue
            else:
                continue
            driver = self.drivers.get(entry.entry_id)
            connected = bool(getattr(driver, "connected", driver is not None))
            return str(entry.title or entry.data.get("device_name") or entry.domain), connected
        return None

    def archived_action_reason(self, domain: str, service: str) -> str | None:
        """Why a device's own action (``esphome.<node>_<action>``, ``notify.mobile_app_<phone>``) is not offered
        because its device is archived; None when no archived device would offer it."""
        if not self.is_device_action(domain, service):
            return None
        for entry in self.config_entries.values():
            if not entry.archived_at:
                continue
            if domain == "esphome" and entry.domain == "esphome":
                # As the ESPHome driver names them: the node name with dashes as underscores.
                prefix = str(entry.data.get("device_name") or "").replace("-", "_")
            elif domain == "notify" and entry.domain == "mobile_app":
                # As the mobile_app driver names them: ``mobile_app_<slug of the phone's name>``.
                name = unicodedata.normalize("NFKD", str(entry.data.get("device_name") or entry.title or ""))
                slug = re.sub(r"[^a-z0-9]+", "_", name.encode("ascii", "ignore").decode().lower()).strip("_")
                prefix = f"mobile_app_{slug}" if slug else ""
            else:
                continue
            if prefix and (service == prefix or service.startswith(prefix + "_")):
                return (f"device archived: {entry.title or entry.domain} was archived on {entry.archived_at[:10]} "
                        "after going without contact; restore it under Devices > Setup > Archived devices")
        return None

    def hidden_entity_ids(self) -> list[str]:
        """Every hidden entity, sorted."""
        return sorted(eid for eid in self.entities if self.is_hidden(eid))

    def inherit_device_hidden(self, ent: EntityEntry) -> bool:
        """An entity on a hidden device is hidden by it (``hidden_by: device``, HA's rule for disabling).

        Answers whether it changed; the caller saves. A person's own choice (``user``) is left alone.
        """
        dev = self.devices.get(ent.device_id or "")
        if dev is not None and dev.hidden_by and not ent.hidden_by:
            ent.hidden_by = "device"
            return True
        return False

    def reconcile_hidden(self) -> list[str]:
        """Bring every entity in line with its device's hidden flag (at start, after an import or a resync).

        An entity on a hidden device gains ``hidden_by: device``; one left marked ``device`` by a device that is
        no longer hidden loses it. Answers the entity ids that changed (saved).
        """
        changed = []
        for ent in self.entities.values():
            dev = self.devices.get(ent.device_id or "")
            if self.inherit_device_hidden(ent):
                changed.append(ent.entity_id)
            elif ent.hidden_by == "device" and not (dev is not None and dev.hidden_by):
                ent.hidden_by = None
                changed.append(ent.entity_id)
        for eid in changed:
            self._save("entity", self.entities[eid])
        return changed

    def friendly_name(self, entity: EntityEntry) -> str:
        """HA's naming: a user's name wins; else device name + the entity's own name."""
        if entity.name:
            return entity.name
        dev = self.devices.get(entity.device_id or "")
        dev_name = dev.display_name if dev else ""
        own = entity.original_name or ""
        if entity.has_entity_name or (dev_name and own and not own.lower().startswith(dev_name.lower())):
            if dev_name and own:
                return f"{dev_name} {own}"
            return dev_name or own or entity.entity_id.split(".", 1)[1].replace("_", " ")
        return own or dev_name or entity.entity_id.split(".", 1)[1].replace("_", " ")

    def spoken_name_for(self, entity_id: str) -> str:
        """Clean user-facing name for an entity: a device's ``name_by_user`` or first alias wins,
        then the entity's own name or first alias, then the device name, then the state's
        ``friendly_name``, then the original name, and finally a humanized slug. Never a raw
        entity_id or hardware id such as "echo show 8 624568"."""
        ent = self.entities.get(entity_id)
        dev = self.devices.get(ent.device_id) if (ent is not None and ent.device_id) else None
        if dev is not None:
            if dev.name_by_user:
                return dev.name_by_user
            if dev.aliases:
                return dev.aliases[0]
        if ent is not None:
            if ent.name:
                return ent.name
            if ent.aliases:
                return ent.aliases[0]
        if dev is not None and dev.name:
            return dev.name
        if ent is not None:
            st = self.states.get(entity_id)
            fn = (st.attributes or {}).get("friendly_name") if st is not None else None
            if fn:
                return fn
            if ent.original_name:
                return ent.original_name
        return entity_id.split(".", 1)[1].replace("_", " ")

    # -- states -------------------------------------------------------------
    def publish(self, entity: EntityEntry | str, state: Any, attributes: dict[str, Any] | None = None) -> State:
        """Set a state with the registry's naming and metadata applied.

        A live state (anything but ``unavailable``, which only carries the last attributes along) is the
        device speaking: its feature flags, device class, unit and the attributes HA keeps as registry
        ``capabilities`` are written to the registry as confirmed (``confirm_entity``). Registry values are
        then filled in only when the device confirmed them or a person chose them (``device_class``,
        ``icon``); a value only the import held never reaches a state.
        """
        entry = self.entities.get(entity) if isinstance(entity, str) else entity
        entity_id = entity if isinstance(entity, str) else entity.entity_id
        attrs = dict(attributes or {})
        if entry is not None:
            if str(state) != UNAVAILABLE:
                self._confirm_from_state(entry, attrs)
            attrs.setdefault("friendly_name", self.friendly_name(entry))
            device_class = entry.device_class or entry.trusted("original_device_class")
            if device_class:
                attrs.setdefault("device_class", device_class)
            unit = entry.trusted("unit_of_measurement")
            if unit:
                attrs.setdefault("unit_of_measurement", unit)
            if entry.icon:
                attrs.setdefault("icon", entry.icon)
            features = entry.trusted("supported_features")
            if features and "supported_features" not in attrs:
                attrs["supported_features"] = features
            caps = entry.trusted("capabilities") or {}
            if entry.domain == "sensor" and caps.get("state_class") and "state_class" not in attrs:
                attrs["state_class"] = caps["state_class"]
            if entry.domain == "update" and str(state) != UNAVAILABLE:
                state = update_state(state, attrs, skipped_version(entry))
        if entity_id in self.combined:
            self.copy_states[entity_id] = State(entity_id, "" if state is None else str(state), attrs)
            if self.combined[entity_id][0] == entity_id:
                self.fallback_active.discard(entity_id)
            return self.publish_combined(entity_id)
        return self.states.set(entity_id, state, attrs)

    # -- combined duplicates (duplicates.py) -----------------------------------
    def combined_source(self, entity_id: str) -> tuple[str | None, State | None]:
        """Which copy a combined entity shows: ``("main" | "fallback" | None, that copy's own state)``.

        The main while it is available (unless the fallback carried out the last command and the main has said
        nothing since); else the fallback while that is; else whichever copy has said anything (unavailable).
        """
        main, fallback = self.combined[entity_id]
        ms, fs = self.copy_states.get(main), self.copy_states.get(fallback)
        if main in self.fallback_active and fs is not None and fs.state != UNAVAILABLE:
            return "fallback", fs
        if ms is not None and ms.state != UNAVAILABLE:
            return "main", ms
        if fs is not None and fs.state != UNAVAILABLE:
            return "fallback", fs
        if ms is not None:
            return "main", ms
        return ("fallback", fs) if fs is not None else (None, None)

    def publish_combined(self, entity_id: str) -> State:
        """Write the shared state of a combined entity under both copies' ids (each keeps its own name)."""
        main, fallback = self.combined[entity_id]
        _which, src = self.combined_source(entity_id)
        if src is None:
            current = self.states.get(entity_id)
            return current if current is not None else self.states.set(entity_id, UNKNOWN, {})
        out: State | None = None
        for eid in (main, fallback):
            attrs = dict(src.attributes)
            entry = self.entities.get(eid)
            if entry is not None:
                attrs["friendly_name"] = self.friendly_name(entry)
                if entry.icon:
                    attrs["icon"] = entry.icon
            st = self.states.set(eid, src.state, attrs)
            if eid == entity_id:
                out = st
        assert out is not None
        return out

    def _driver_for(self, entry: EntityEntry) -> Driver | None:
        return self.drivers.get(entry.config_entry_id or "") if entry.config_entry_id \
            else self.platform_drivers.get(entry.platform)

    async def _call_combined(self, main_id: str, fallback_id: str, domain: str, service: str,
                             data: dict[str, Any]) -> Any:
        """Send a command to a combined entity's main copy, and to its fallback when the main fails.

        A main whose own state is unavailable while the fallback's is not is skipped (it would only time out).
        The main gets ``COMBINED_MAIN_TIMEOUT_S`` to answer; an error or a timeout sends the same command to the
        fallback, logged at INFO. Only when both fail does the call fail, with both reasons.
        """
        order: list[tuple[EntityEntry, Driver]] = []
        missing: list[str] = []
        for eid in (main_id, fallback_id):
            ent = self.entities.get(eid)
            drv = self._driver_for(ent) if ent is not None and not ent.disabled_by else None
            if ent is None or drv is None:
                missing.append(f"{eid}: no driver is running for it")
                continue
            order.append((ent, drv))
        if not order:
            raise HubError("; ".join(missing))
        ms, fs = self.copy_states.get(main_id), self.copy_states.get(fallback_id)
        skipped_main = (len(order) == 2 and ms is not None and ms.state == UNAVAILABLE
                        and fs is not None and fs.state != UNAVAILABLE)
        if skipped_main:
            order.reverse()
        errors: list[tuple[str, BaseException]] = []
        main_timeout = COMBINED_PLAY_TIMEOUT_S if (domain, service) in COMBINED_PLAY_SERVICES \
            else COMBINED_MAIN_TIMEOUT_S
        for i, (ent, drv) in enumerate(order):
            try:
                job = drv.async_call(ent, domain, service, dict(data))
                if i == 0 and len(order) > 1:
                    result = await asyncio.wait_for(job, main_timeout)
                else:
                    result = await job
            except Exception as exc:  # any failure of one copy is a reason to try the other
                if isinstance(exc, TimeoutError):
                    exc = DeviceUnavailable(f"did not answer in {main_timeout:g} s")
                errors.append((ent.entity_id, exc))
                continue
            if ent.entity_id != main_id:
                why = "the main copy is unavailable" if skipped_main else \
                    "; ".join(f"{eid}: {exc}" for eid, exc in errors) or "the main copy has no driver"
                log.info("%s.%s on %s used fallback %s (%s)", domain, service, main_id, ent.entity_id, why)
                self.fallback_active.add(main_id)
                if main_id in self.combined:
                    self.publish_combined(main_id)
            return result
        first = errors[0][1]
        exc_type = type(first) if isinstance(first, HubError) else HubError
        raise exc_type("; ".join([*missing, *(f"{eid}: {exc}" for eid, exc in errors)]))

    def _confirm_from_state(self, entry: EntityEntry, attrs: dict[str, Any]) -> None:
        info: dict[str, Any] = {}
        if "supported_features" in attrs:
            with contextlib.suppress(TypeError, ValueError):  # a flag value that is not a number says nothing
                info["supported_features"] = int(attrs["supported_features"] or 0)
        if attrs.get("device_class") and attrs.get("device_class") != entry.device_class:
            info["original_device_class"] = attrs["device_class"]
        if attrs.get("unit_of_measurement"):
            info["unit_of_measurement"] = attrs["unit_of_measurement"]
        keys = CAPABILITY_ATTRIBUTES.get(entry.domain, ())
        caps = {k: attrs[k] for k in keys if attrs.get(k) is not None}
        if caps:
            info["capabilities"] = caps
        self.live.add(entry.entity_id)
        self.confirm_entity(entry, _state=True, **info)

    # -- confirmed registry information ---------------------------------------
    def _save(self, kind: str, record: Any) -> None:
        saver = getattr(self.store, f"save_{kind}", None) if self.store is not None else None
        if callable(saver):
            try:
                saver(record)
            except Exception:  # the registry in memory is right; the next confirmation saves it again
                log.exception("saving the %s %s failed", kind, getattr(record, "entity_id", getattr(record, "id", "")))

    def confirm_entity(self, entity: EntityEntry | str, *, _state: bool = False, **info: Any) -> EntityEntry | None:
        """Write what the device reported about an entity into the registry, marked as the device's own.

        ``capabilities`` merges into what the device confirmed before and replaces anything imported.
        Unknown field names raise (a typo must not pass silently). Saved only when something changed.
        """
        ent = self.entities.get(entity) if isinstance(entity, str) else entity
        if ent is None:
            return None
        unknown = sorted(set(info) - set(ENTITY_INFO_FIELDS))
        if unknown:
            raise ValueError(f"not entity info fields: {', '.join(unknown)} (known: {', '.join(ENTITY_INFO_FIELDS)})")
        changed = False
        confirmed = list(ent.confirmed)
        for name, value in info.items():
            if value is None:
                continue
            if name == "capabilities":
                base = dict(ent.capabilities or {}) if name in confirmed else {}
                value = {**base, **dict(value)}
            if name == "supported_features":
                value = int(value or 0)
            if getattr(ent, name) != value:
                setattr(ent, name, value)
                changed = True
            if name not in confirmed:
                confirmed.append(name)
                changed = True
        if _state and STATE_CONFIRMED not in confirmed:
            confirmed.append(STATE_CONFIRMED)
            changed = True
        if changed:
            ent.confirmed = confirmed
            self._save("entity", ent)
        return ent

    def confirm_device(self, device_id: str, **info: Any) -> DeviceEntry | None:
        """Write what a device reported about itself into the registry, marked as the device's own.

        ``connections`` and ``identifiers`` are merged (the device's pairs first): an imported pair stays as
        a hint discovery matches on. Everything else overwrites. ``None`` values are skipped.
        """
        dev = self.devices.get(device_id)
        if dev is None:
            return None
        unknown = sorted(set(info) - set(DEVICE_INFO_FIELDS))
        if unknown:
            raise ValueError(f"not device info fields: {', '.join(unknown)} (known: {', '.join(DEVICE_INFO_FIELDS)})")
        changed = False
        confirmed = list(dev.confirmed)
        for name, value in info.items():
            if value is None or value == "":
                continue
            if name in ("connections", "identifiers"):
                pairs = [[str(a), str(b)] for a, b in value]
                if not pairs:
                    continue
                merged = list(pairs)
                for old in getattr(dev, name) or []:
                    if [str(x) for x in old] not in merged:
                        merged.append(list(old))
                value = merged
            else:
                value = str(value)
            if getattr(dev, name) != value:
                setattr(dev, name, value)
                changed = True
            if name not in confirmed:
                confirmed.append(name)
                changed = True
        if changed:
            dev.confirmed = confirmed
            self._save("device", dev)
            self.bus.fire("device_registry_updated", {"action": "update", "device_id": dev.id})
        if not dev.area_id:
            area = inherited_area_id(self, dev)
            if area:
                dev.area_id = area
                self._save("device", dev)
                self.bus.fire("device_registry_updated", {"action": "update", "device_id": dev.id})
        return dev

    # -- services -----------------------------------------------------------
    def register_service(self, domain: str, service: str, handler: ServiceHandler,
                         schema: dict[str, Any] | None = None) -> None:
        new = (domain, service) not in self.services
        self.services[(domain, service)] = handler
        self.service_schemas[(domain, service)] = schema or {}
        if new:
            # HA's event: automations waiting for a device's own action resume on it.
            self.bus.fire("service_registered", {"domain": domain, "service": service})

    def unregister_service(self, domain: str, service: str) -> None:
        if self.services.pop((domain, service), None) is not None:
            self.bus.fire("service_removed", {"domain": domain, "service": service})
        self.service_schemas.pop((domain, service), None)

    def is_device_action(self, domain: str, service: str) -> bool:
        """Whether ``domain.service`` names an action a device brings with it (it exists only while the device
        is connected or set up), as opposed to a service the hub or an integration always has. Which names are
        device actions is declared by the drivers that register them (``drivers.DEVICE_ACTIONS``)."""
        from services.homehub.drivers import DEVICE_ACTIONS

        return any(service.startswith(prefix) and len(service) > len(prefix)
                   for prefix in DEVICE_ACTIONS.get(domain, ()))

    def resolve_targets(self, data: dict[str, Any], domain: str | None = None) -> list[str]:
        """``entity_id`` / ``target`` / ``area_id`` / ``device_id`` -> entity ids (HA's rules).

        With ``domain``, what an area, a device or ``all`` expands to is limited to that
        domain's entities, as in HA: ``light.turn_on`` on a room or a bulb's device runs on
        its lights, not on the bulb's signal-strength and uptime sensors. Entity ids named
        outright are kept as given. ``homeassistant`` services take every domain.
        """
        ids: list[str] = []
        prefix = f"{domain}." if domain and domain != "homeassistant" else ""

        def expanded(eids: Any) -> list[str]:
            return [e for e in eids if not prefix or e.startswith(prefix)]
        sources = [data, data.get("target") or {}]

        def as_list(v: Any) -> list[str]:
            if v is None:
                return []
            if isinstance(v, str):
                return [x.strip() for x in v.split(",") if x.strip()]
            return [str(x) for x in v]

        for src in sources:
            for eid in as_list(src.get("entity_id")):
                if eid == "all":
                    ids.extend(expanded(self.states.entity_ids()))
                else:
                    ids.append(eid)
            for area in as_list(src.get("area_id")):
                # A hidden device's entities are left out of a room (it is the duplicate of one that stays);
                # named by entity or device id they still run (HA skips hidden entities in areas too).
                ids.extend(expanded(eid for eid in self.area_entities(area)
                                    if (e := self.entities.get(eid)) is None or e.hidden_by != "device"))
            for dev in as_list(src.get("device_id")):
                ids.extend(expanded(self.device_entities(dev)))
        seen: set[str] = set()
        out = []
        for i in ids:
            if i not in seen:
                seen.add(i)
                out.append(i)
        return out

    def _journal(self, domain: str, service: str, entity_ids: list[str], origin: str | None) -> None:
        """Keep the last ``JOURNAL_MAX`` service calls, for "who changed this?"."""
        self.journal.append({"ts": utcnow().isoformat(), "origin": origin, "domain": domain,
                             "service": service, "entity_ids": entity_ids})
        if len(self.journal) > JOURNAL_MAX:
            del self.journal[: len(self.journal) - JOURNAL_MAX]

    async def call_service(self, domain: str, service: str, data: dict[str, Any] | None = None, *,
                           context_id: str | None = None, return_response: bool = False,
                           origin: Origin | dict[str, Any] | str | None = None,
                           source_device: str | None = None,
                           caller_address: str | None = None,
                           caller_token: str | None = None) -> dict[str, Any]:
        """Run a service. Returns ``{"changed_states": [...], "response": ...}``.

        ``origin`` (who or what asked: a Jarvis user through the gateway's forwarded headers,
        an automation, a script, the scheduler, the HomeKit bridge, an API token / mobile_app,
        voice...) is stamped on every state change this call causes and journaled so Jarvis can
        answer who opened a door and from where. A call whose path does not identify itself is
        still journaled with ``origin: unknown`` plus the caller address and token it
        authenticated with; it is never skipped.
        """
        data = dict(data or {})
        targets = self.resolve_targets(data, domain)
        if isinstance(origin, str):
            origin_label: str | None = origin.strip()[:120] or None
        elif isinstance(origin, Origin):
            origin_label = (origin.detail or origin.automation_name or origin.user_name or origin.user_id or origin.kind or "").strip()[:120] or None
        elif isinstance(origin, dict):
            _parsed_lbl = Origin.parse(origin)
            origin_label = (_parsed_lbl.detail or _parsed_lbl.automation_name or _parsed_lbl.user_name or _parsed_lbl.user_id or _parsed_lbl.kind or "").strip()[:120] or None
        else:
            origin_label = None
        call = ServiceCall(domain, service, data, targets, context_id or new_context_id(), return_response,
                           origin_label)
        changed: list[State] = []

        if origin is None:
            # No caller passed an origin: ask the runtime whose code is on the stack, so an
            # automation's, script's or scene's own calls name it (see AutomationEngine.run_origin).
            hook = getattr(self, "run_origin", None)
            if callable(hook):
                try:
                    origin = hook() or None
                except Exception:  # a broken hook never blocks a call
                    log.exception("run_origin hook failed")
                    origin = None
        inherited = None if origin is not None else (_call_context.get() or {}).get("origin")
        origin = Origin.parse(origin or inherited)
        #: who asked, in the same shape the journal records it (user_name first, falling back to user_id),
        #: so state context.user_id and the journal user always match.
        who = origin.user_name or origin.user_id
        ctx = {"context_id": call.context_id, "user_id": who, "origin": origin.as_dict()}
        token_var = _call_context.set(ctx)

        def note(event_type: str, ev: dict[str, Any]) -> None:
            if ev.get("new_state") is not None:
                changed.append(ev["new_state"])

        unsub = self.bus.subscribe(note, "state_changed")
        response: Any = None
        self._journal(domain, service, list(targets), call.origin)
        try:
            # entity_ids: the entities the call resolved to (areas, devices and labels
            # included), so a listener need not resolve targets itself.
            self.bus.fire("call_service", {"domain": domain, "service": service, "service_data": data,
                                           "entity_ids": list(targets), "origin": call.origin})
            handler = self.services.get((domain, service))
            if handler is not None:
                response = await handler(self, call)
            elif domain == "update" and service in UPDATE_SKIP_SERVICES:
                self._update_skip(call)
            elif domain == "update" and service == "install":
                self._check_installable(call)
                await self._dispatch_entities(call)
            elif domain == "homeassistant" and service in ("turn_on", "turn_off", "toggle"):
                await self._dispatch_entities(call, by_entity_domain=True)
            else:
                await self._dispatch_entities(call)
        finally:
            unsub()
            _call_context.reset(token_var)

        # Journal every state-changing service call: time, user, origin, source device, client.
        # No path is exempt; an unidentified caller is journaled as origin "unknown".
        try:
            if self.store is not None:
                await asyncio.to_thread(self._journal_call, call, origin, source_device,
                                        caller_address, caller_token, changed)
        except Exception:
            log.exception("device event journal failed for %s.%s", domain, service)

        return {"changed_states": changed, "response": response}

    def _journal_call(self, call: ServiceCall, origin: Origin, source_device: str | None,
                      caller_address: str | None, caller_token: str | None,
                      changed: list[State]) -> None:
        """Persist one row to the command journal for this state-changing call."""
        user = origin.user_name or origin.user_id or "unknown"
        entity_ids = ",".join(call.entity_ids)
        event_id = self.store.append_device_event(
            time=utcnow().isoformat(),
            domain=call.domain, service=call.service,
            entity_ids=entity_ids,
            data_summary=self._data_summary(call.service, call.data),
            context_id=call.context_id,
            origin=origin.kind,
            user=user,
            source_device=source_device,
            client=origin.client,
            kind=origin.kind,
            automation_id=origin.automation_id,
            automation_name=origin.automation_name,
            trigger=origin.trigger,
            caller_address=caller_address,
            token=caller_token,
        )
        self.store.link_event_targets(event_id, call.entity_ids)
        self._link_related_events(event_id, call.entity_ids, utcnow().isoformat())

    def _link_related_events(self, event_id: int, entity_ids: list[str], when: str) -> None:
        """Link a command to nearby physical changes and camera motion/clips (best effort)."""
        try:
            window_s = 60.0
            related: list[int] = []
            for eid in entity_ids:
                for row in self.store.recent_commands(eid, within_s=window_s, before=when):
                    if row.get("origin") == "device":
                        related.append(int(row["id"]))
            if related:
                self.store.link_events(event_id, related, "related")
            self._link_camera_evidence(event_id, entity_ids, when, window_s)
        except Exception:
            log.exception("event linking failed for %s", entity_ids)

    def _link_camera_evidence(self, event_id: int, entity_ids: list[str], when: str, window_s: float) -> None:
        """Attach nearby camera motion/person/vehicle events and clips to a journal row."""
        try:
            ref = datetime.fromisoformat(when)
            if ref.tzinfo is None:
                ref = ref.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            return
        start = (ref - timedelta(seconds=window_s)).isoformat()
        end = (ref + timedelta(seconds=window_s)).isoformat()
        # Camera entities in the same area/device as the target.
        cam_ids: list[str] = []
        areas = set()
        for eid in entity_ids:
            ent = self.entities.get(eid)
            if ent is not None:
                if ent.area_id:
                    areas.add(ent.area_id)
                dev = self.devices.get(ent.device_id) if ent.device_id else None
                if dev is not None and dev.area_id:
                    areas.add(dev.area_id)
        for ent in self.entities.values():
            if not ent.entity_id.startswith("camera."):
                continue
            if ent.area_id in areas or (ent.device_id and any(
                self.devices.get(ent.device_id) and self.devices.get(ent.device_id).area_id == a for a in areas
            )):
                cam_ids.append(ent.entity_id)
        if not cam_ids and not areas:
            return
        # Link camera motion/person/vehicle state changes from history.
        motion_classes = {"motion", "person", "vehicle", "occupancy", "presence"}
        for cam in cam_ids:
            try:
                rows = self.store.history_rows(start, end, [cam], significant_only=False, limit=50)
            except Exception:
                rows = []
            for r in rows:
                attrs = r.get("attributes") or {}
                dc = str(attrs.get("device_class") or "")
                if dc in motion_classes or r.get("entity_id", "").startswith("camera."):
                    pass
            # Clip metadata from camera_recording if available.
            try:
                rec = self.drivers.get("camera_recording")
                clips = []
                if rec is not None and hasattr(rec, "recent_clips"):
                    clips = rec.recent_clips(cam, start, end)
                for clip in clips or []:
                    if isinstance(clip, dict):
                        self.store.link_clip(event_id, cam, clip)
            except Exception:
                pass

    @staticmethod
    def _data_summary(service: str, data: dict[str, Any]) -> str:
        """A short, secret-free summary of what a service call asked for."""
        parts: list[str] = []
        for key in ("entity_id", "target", "area_id", "device_id"):
            if key in data and data[key] not in (None, "", [], {}):
                parts.append(f"{key}={data[key]!r}")
        for key in ("to", "command", "temperature", "hvac_mode", "position", "percentage",
                    "volume_level", "speed", "mode"):
            if key in data and data[key] not in (None, "", [], {}):
                parts.append(f"{key}={data[key]!r}")
        return "; ".join(parts) or service

    # -- update entities: the skipped version is the hub's own record ----------
    def _update_targets(self, call: ServiceCall) -> list[EntityEntry]:
        if not call.entity_ids:
            raise ServiceNotFound(f"update.{call.service} needs a target entity")
        out = []
        for eid in call.entity_ids:
            ent = self.entities.get(eid)
            if ent is None or ent.disabled_by:
                raise EntityNotFound(f"{eid}: unknown entity")
            if ent.domain == "update":
                out.append(ent)
        if not out:
            raise ServiceNotFound(f"update.{call.service} needs an update entity")
        return out

    def _update_skip(self, call: ServiceCall) -> None:
        """``update.skip`` / ``update.clear_skipped`` with HA's rules, kept in the entity's options.

        Every target is checked before any is changed, so a refused call changes nothing.
        """
        targets = self._update_targets(call)
        skips: dict[str, str | None] = {}
        for ent in targets:
            st = self.states.get(ent.entity_id)
            if st is None or st.state == UNAVAILABLE:
                raise DeviceUnavailable(f"{ent.entity_id} is unavailable")
            if call.service == "skip":
                latest = st.attributes.get("latest_version")
                if not latest or latest == st.attributes.get("installed_version"):
                    raise HubError(f"{ent.entity_id} has no update to skip")
                skips[ent.entity_id] = str(latest)
            else:
                skips[ent.entity_id] = None
        for ent in targets:
            opts = dict(ent.options or {})
            upd = {k: v for k, v in dict(opts.get("update") or {}).items() if k != "skipped_version"}
            if skips[ent.entity_id]:
                upd["skipped_version"] = skips[ent.entity_id]
            if upd:
                opts["update"] = upd
            else:
                opts.pop("update", None)
            ent.options = opts
            self._save("entity", ent)
            st = self.states.get(ent.entity_id)
            if st is not None:
                self.publish(ent, st.state, dict(st.attributes))

    def _check_installable(self, call: ServiceCall) -> None:
        """Refuse ``update.install`` on an entity whose integration cannot install (it does not advertise it)."""
        for ent in self._update_targets(call):
            st = self.states.get(ent.entity_id)
            try:
                features = int((st.attributes.get("supported_features") if st else None) or 0)
            except (TypeError, ValueError):
                features = 0
            if not features & UPDATE_INSTALL:
                raise HubError(f"{ent.entity_id} cannot be installed from the hub: its integration has no way "
                               "to install firmware")

    async def _dispatch_entities(self, call: ServiceCall, by_entity_domain: bool = False) -> None:
        if not call.entity_ids:
            if not by_entity_domain and call.domain not in ENTITY_SERVICES \
                    and not any(e.domain == call.domain for e in self.entities.values()):
                # Not an entity service either: a device's own action whose device has not connected
                # (ESPHome registers its actions on connect), or a typo. Say so instead of asking for a target.
                raise ServiceNotFound(f"Service {call.domain}.{call.service} not found (no integration provides it "
                                      "right now; a device's own actions appear once the device connects)")
            raise ServiceNotFound(f"{call.domain}.{call.service} needs a target entity")
        data = {k: v for k, v in call.data.items() if k not in ("entity_id", "target", "area_id", "device_id")}
        errors: list[str] = []
        ran = 0
        jobs = []
        combined_done: set[str] = set()
        for eid in call.entity_ids:
            pair = self.combined.get(eid)
            if pair is not None:
                # Either copy's id is the combined device: one command, to the main (then the fallback).
                main_entry = self.entities.get(pair[0])
                if pair[0] in combined_done or main_entry is None:
                    continue
                domain = main_entry.domain if by_entity_domain else call.domain
                if not by_entity_domain and main_entry.domain != call.domain and call.domain != "homeassistant":
                    continue
                combined_done.add(pair[0])
                jobs.append((pair[0], self._call_combined(pair[0], pair[1], domain, call.service, dict(data))))
                continue
            entry = self.entities.get(eid)
            if entry is None or entry.disabled_by:
                errors.append(f"{eid}: unknown entity")
                continue
            domain = entry.domain if by_entity_domain else call.domain
            if not by_entity_domain and entry.domain != call.domain and call.domain != "homeassistant":
                # HA silently skips entities of another domain; so do we.
                continue
            archived = self.archived_reason(eid)
            if archived is not None:
                # Said plainly, so an automation's trace names the cause instead of "no driver is running".
                errors.append(f"{eid}: {archived}")
                continue
            driver = self._driver_for(entry)
            if driver is None:
                errors.append(f"{eid}: no driver is running for {entry.platform}")
                continue
            jobs.append((eid, driver.async_call(entry, domain, call.service, dict(data))))
        results = await asyncio.gather(*(j for _, j in jobs), return_exceptions=True)
        for (eid, _), res in zip(jobs, results, strict=True):
            if isinstance(res, BaseException):
                errors.append(f"{eid}: {res}")
            else:
                ran += 1
        if errors and not ran:
            first = next((r for r in results if isinstance(r, HubError)), None)
            exc_type = type(first) if first is not None else HubError
            raise exc_type("; ".join(errors))
        if errors:
            log.warning("%s.%s partly failed: %s", call.domain, call.service, "; ".join(errors))

    def list_services(self) -> list[dict[str, Any]]:
        """``/api/services`` shape: registered services plus the entity services drivers serve."""
        by_domain: dict[str, dict[str, Any]] = {}
        for (domain, service), schema in self.service_schemas.items():
            by_domain.setdefault(domain, {})[service] = {"name": service, "description": "", "fields": schema}
        for e in self.entities.values():
            for service in ENTITY_SERVICES.get(e.domain, ()):
                by_domain.setdefault(e.domain, {}).setdefault(service, {"name": service, "description": "", "fields": {}})
        return [{"domain": d, "services": s} for d, s in sorted(by_domain.items())]


def skipped_version(entity: EntityEntry) -> str | None:
    """The version a person chose to skip for an update entity (``options.update.skipped_version``)."""
    value = ((entity.options or {}).get("update") or {}).get("skipped_version")
    return str(value) if value else None


def _version_key(version: Any) -> tuple[int, ...] | None:
    """The leading dotted numbers of a version ("2026.11.18", "1.5.20", "2024.12.1-dev" -> (2024, 12, 1)),
    or None when it does not start with one."""
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(version or ""))
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer_version(latest: Any, installed: Any) -> bool:
    """Whether ``latest`` is an upgrade over ``installed``. Two readable versions compare by number, so
    an older one is never offered (2026-11-25: an Echo on 2026.11.18 was offered 2026.10.17, and the
    nightly rollout would have installed it). Unreadable versions fall back to "different"."""
    if not latest or not installed or str(latest) == str(installed):
        return False
    a, b = _version_key(latest), _version_key(installed)
    if a is not None and b is not None:
        width = max(len(a), len(b))
        return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))
    return True


def update_state(state: Any, attrs: dict[str, Any], skipped: str | None) -> Any:
    """HA's update state: ``on`` while a version newer than the installed one is offered and not skipped.

    ``attrs`` gets the ``skipped_version`` the hub holds. Without both versions, or while the driver says it
    does not know yet (``unknown``: it has not asked for the latest version), the driver's state stands.
    """
    attrs["skipped_version"] = skipped
    latest, installed = attrs.get("latest_version"), attrs.get("installed_version")
    if not latest or not installed or str(state) == UNKNOWN:
        return state
    return "on" if is_newer_version(latest, installed) and str(latest) != skipped else "off"


ENTITY_SERVICES: dict[str, tuple[str, ...]] = {
    "light": ("turn_on", "turn_off", "toggle"),
    "switch": ("turn_on", "turn_off", "toggle"),
    "fan": ("turn_on", "turn_off", "toggle", "set_percentage"),
    "cover": ("open_cover", "close_cover", "stop_cover", "toggle", "set_cover_position"),
    "valve": ("open_valve", "close_valve", "toggle"),
    "lock": ("lock", "unlock"),
    "climate": ("set_temperature", "set_hvac_mode", "set_fan_mode", "set_humidity", "turn_on", "turn_off"),
    "media_player": ("turn_on", "turn_off", "toggle", "play_media", "media_play", "media_pause", "media_stop",
                     "media_play_pause", "media_next_track", "media_previous_track", "volume_set", "volume_up",
                     "volume_down", "volume_mute", "select_source", "media_seek", "shuffle_set", "repeat_set",
                     "clear_playlist", "join", "unjoin"),
    "remote": ("turn_on", "turn_off", "send_command"),
    "button": ("press",),
    "number": ("set_value",),
    "select": ("select_option",),
    "siren": ("turn_on", "turn_off"),
    "vacuum": ("start", "pause", "stop", "return_to_base", "locate", "clean_spot", "set_fan_speed",
               "send_command", "clean_area"),
    "time": ("set_value",),
    "update": ("install", "skip", "clear_skipped"),
    "todo": ("add_item", "update_item", "remove_item", "remove_completed_items", "get_items"),
    "camera": ("snapshot",),
    "assist_satellite": ("announce", "start_conversation", "timer_event"),
}
