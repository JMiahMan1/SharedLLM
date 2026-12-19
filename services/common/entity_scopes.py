"""Generic entity scopes shared by Identity, Execution, Gateway and HomeHub.

A scope is a small, role-controlled bundle of entity kinds that applies to
every user who holds the matching permission, without enumerating individual
entity IDs in the database. It is intentionally independent of household
configuration: adding a new weather provider or sun sensor does not require a
migration or an admin re-assignment.

Keep the predicates deterministic and side-effect free: HomeHub stores a
snapshot of the resulting scope names, and all services evaluate the same
rules on the entity ID at request time.
"""
from __future__ import annotations

from collections.abc import Iterable

WEATHER_SCOPE = "weather"
WEATHER_PERMISSION = "entities.weather"

#: Permission key -> scope name it grants. Order is stable for API payloads.
PERMISSION_SCOPES: dict[str, str] = {WEATHER_PERMISSION: WEATHER_SCOPE}
KNOWN_SCOPES: frozenset[str] = frozenset(PERMISSION_SCOPES.values())


def _split_entity_id(entity_id: str) -> tuple[str, str]:
    cleaned = str(entity_id or "").strip().lower()
    if "." not in cleaned:
        return "", ""
    domain, object_id = cleaned.split(".", 1)
    return domain, object_id


def entity_in_scope(entity_id: str, scope: str) -> bool:
    """Whether ``entity_id`` belongs to ``scope``.

    Weather covers weather-domain entities (for example weather.home and
    forecast providers), the sun integration's ``sun.sun`` entity, and the sun
    platform's ``sun_*`` sensor/binary_sensor entities (solar position and next
    rise/set/dawn/dusk values). This is a naming/domain rule, not a list of
    household entity IDs.
    """
    domain, object_id = _split_entity_id(entity_id)
    if not domain:
        return False
    if str(scope or "").strip().lower() == WEATHER_SCOPE:
        if domain in {"weather", "sun"}:
            return True
        return domain in {"sensor", "binary_sensor"} and object_id.startswith("sun_")
    return False


def entity_in_any_scope(entity_id: str, scopes: Iterable[str] | None) -> bool:
    if not scopes:
        return False
    return any(entity_in_scope(entity_id, scope) for scope in scopes)


def clean_scopes(raw: object) -> frozenset[str]:
    """Validate scope names from a request/snapshot, ignoring unknown junk."""
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset()
    out: set[str] = set()
    for item in raw:
        scope = str(item).strip().lower()
        if scope in KNOWN_SCOPES:
            out.add(scope)
    return frozenset(out)


def scopes_for_permissions(permissions: Iterable[str] | None) -> list[str]:
    """Map a user's permission keys to scope names in stable catalog order."""
    held = set(permissions or ())
    return [scope for permission, scope in PERMISSION_SCOPES.items() if permission in held]
