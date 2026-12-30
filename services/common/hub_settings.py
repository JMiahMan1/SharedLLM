"""What may be changed through the hub's settings routes, and how to read the change back.

One table for both sides of every settings call: the hub refuses a key it does not know
(``PATCH /hub/entities/{id}``, ``PATCH /hub/devices/{id}``, ``PATCH /hub/entries/{id}``,
``PATCH /hub/entries/{id}/options``), and the gateway forwards exactly the same keys and then reads the
resource back. Keeping the sets here means a key can never be accepted by one side and dropped by the
other: a new setting is added once, and both the hub and the gateway start carrying it.

``READBACK`` says, per route, how a key's stored value is compared with what was asked for. It exists
because the hub normalises some values on the way in (a name is trimmed, an area may be given by name and
is stored by id, a label list loses duplicates), so a naive "did the answer equal the request" check would
refuse good changes. A key with no comparison is still carried through; it is only left out of the
"the hub did not keep this" answer, never silently dropped.

The audit matrix in ``docs/SETTINGS_READBACK.md`` lists the routes, fields and callers this covers.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

#: ``PATCH /hub/entities/{entity_id}``: the registry fields plus Assist exposure (``hardware.update_entity``).
ENTITY_FIELDS: frozenset[str] = frozenset({
    "name", "aliases", "area_id", "hidden", "disabled", "rotation", "labels", "voice",
    "unit_of_measurement",
})

#: ``PATCH /hub/devices/{device_id}/restarts``: the level of the node's log lines the hub keeps.
RESTART_FIELDS: frozenset[str] = frozenset({"log_level"})

#: ``PATCH /hub/devices/{device_id}``: what a device may be renamed, moved, labelled or hidden with.
DEVICE_FIELDS: frozenset[str] = frozenset({
    "name_by_user", "aliases", "area_id", "labels", "hidden",
    "sub_categories", "breaker_groups", "nomadic", "connectivity_profile", "connectivity_profiles",
})

#: ``PATCH /hub/entries/{entry_id}``: the title and the setup fields the entry already has.
ENTRY_FIELDS: frozenset[str] = frozenset({"title", "data"})

#: The option each integration's driver reads; an entry may only be given the ones its integration knows
#: (``entries.ENTRY_OPTIONS``, plus any it already keeps). The set of integrations is open on purpose: a
#: driver added later takes its options without a change here.
OPTION_FIELD = "options"

#: Every option key the hub's drivers read today, for the audit matrix and the gateway's documentation. Not
#: a filter: the hub checks an option patch against the entry's own integration (``entries.ENTRY_OPTIONS``).
KNOWN_OPTION_KEYS: frozenset[str] = frozenset({
    "host", "url", "mac", "cert_file", "key_file", "known_hosts", "allow_service_calls", "restart_log_level",
    "echo_mesh_vouch", "echo_wake_models", "echo_wake_sensitivity", "group_type", "entities", "all",
    "hide_members", "mjpeg_url", "still_image_url", "username", "password", "authentication", "verify_ssl",
    "jarvis_user", "jarvis_fallback", "protocol", "time_zone", "statistics", "statistics_backfill_days",
    "tou_backfill_days", "entity_id", "target_domain", "invert", "state_entity_id", "momentary", "device_class",
    "travel_s",
})


def unknown(fields: frozenset[str] | set[str], body: dict[str, Any]) -> list[str]:
    """The keys of ``body`` this route cannot change, sorted (the hub's own "cannot change" list)."""
    return sorted(set(body) - set(fields))


def _same_text(wanted: Any, got: Any) -> bool:
    if wanted is None or (isinstance(wanted, str) and not wanted.strip()):
        return got in (None, "")
    return isinstance(got, str) and got.strip() == str(wanted).strip()


def _same_flag(wanted: Any, got: Any) -> bool:
    return bool(wanted) == bool(got)


def _same_area(wanted: Any, got: Any) -> bool:
    """An area is asked for by id or by name and stored by id: a non-empty answer is the hub's own id."""
    if wanted is None or (isinstance(wanted, str) and not wanted.strip()):
        return got in (None, "")
    return isinstance(got, str) and bool(got.strip())


def _same_list(wanted: Any, got: Any) -> bool:
    if wanted is None:
        return not got
    if not isinstance(got, (list, tuple)):
        return False
    return sorted(str(v) for v in got) == sorted(str(v) for v in wanted)


def _same_rotation(wanted: Any, got: Any) -> bool:
    """A camera keeps its rotation in its options; 0 is the same as no rotation at all."""
    return int(got or 0) == int(wanted or 0)


def _same_voice(wanted: Any, readback: Any) -> bool:
    """The entity's Assist exposure comes back as ``{"exposed", "default", "chosen"}``."""
    if not isinstance(readback, dict):
        return False
    if wanted is None:
        return not readback.get("chosen")
    return bool(readback.get("exposed")) == bool(wanted)


def _same_unit(wanted: Any, got: Any) -> bool:
    """A sensor display unit is stored normalized to °C/°F, or absent for the local default."""
    def clean(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return {"C": "°C", "F": "°F"}.get(text, text) or None
    return clean(wanted) == clean(got)


#: Per resource: key -> how the stored value is compared with the one asked for. A key absent here is
#: carried through without a comparison (the hub's own answer is still what the caller gets back).
READBACK: dict[str, dict[str, Callable[[Any, Any], bool]]] = {
    "entity": {
        "name": _same_text,
        "area_id": _same_area,
        "hidden": _same_flag,
        "disabled": _same_flag,
        "rotation": _same_rotation,
        "labels": _same_list,
        "aliases": _same_list,
        "voice": _same_voice,
        "unit_of_measurement": _same_unit,
    },
    "device": {
        "name_by_user": _same_text,
        "area_id": _same_area,
        "labels": _same_list,
        "aliases": _same_list,
        "hidden": _same_flag,
    },
    "options": {},
}


def kept(resource: str, sent: dict[str, Any], readback: dict[str, Any]) -> list[str]:
    """The keys of ``sent`` the hub's answer does not show, so the caller can say so instead of "saved".

    Only compared keys that are present in ``readback`` count; a key the answer omits cannot be judged and
    is not reported (the hub's answer is passed on as it is either way).
    """
    comparisons = READBACK.get(resource, {})
    missing: list[str] = []
    for key, wanted in sent.items():
        check = comparisons.get(key)
        if check is None or key not in readback:
            continue
        if not check(wanted, readback.get(key)):
            missing.append(key)
    return sorted(missing)


def kept_options(sent: dict[str, Any], readback: dict[str, Any]) -> list[str]:
    """The option keys an options patch sent that the entry does not keep afterwards."""
    stored = readback.get("options") if isinstance(readback, dict) else None
    if not isinstance(stored, dict):
        return []
    missing: list[str] = []
    for key, wanted in sent.items():
        got = stored.get(key)
        same = (got is None and wanted is None) or _json_equal(wanted, got)
        if not same:
            missing.append(key)
    return sorted(missing)


def _json_equal(a: Any, b: Any) -> bool:
    if isinstance(a, list) and isinstance(b, (list, tuple)):
        return [str(v) for v in a] == [str(v) for v in b]
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    return a == b
