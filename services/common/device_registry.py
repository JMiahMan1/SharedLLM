"""Which service owns which part of a device's record (docs/NETWORK.md).

The canonical device registry is the control plane's ``router.db``
(``services/control_plane/network_devices.py``): the MAC-keyed record of
alias, kind, make, model, OS, owner, notes and first/last seen, identified
from the router, OUI, DHCP, mDNS, DNS and hostname.

HomeHub keeps a *derived* per-device record for the notification preferences
(``/hub/network_devices``): who to tell on arrival/departure, by push or
email, and the device type its owner picked. That record must never become a
second source of truth for the identity fields. These helpers spell out the
split and let either side join a preference record to the canonical one by
MAC without copying authority::

    from services.common import device_registry as dr

    canonical = dr.canonical_fields(record)      # the identity half
    prefs = dr.preference_fields(record)         # the notify half
    view = dr.merged_view(canonical, prefs)      # joined for a display

The module is pure (no I/O), so the control plane, HomeHub and the telemetry
tracker can all use it.
"""
from __future__ import annotations

import re
from typing import Any

#: Fields the canonical registry owns; a derived store must not redefine them.
CANONICAL_FIELDS = (
    "mac", "alias", "kind", "make", "model", "os", "owner", "notes",
    "first_seen", "last_seen", "private_mac",
)

#: Fields HomeHub's derived store owns (notification preferences + the label
#: its owner chose). ``name``/``user_id``/``device_type`` are the hub's older
#: spelling of alias/owner/kind and are accepted when joining.
PREFERENCE_FIELDS = (
    "notify_on_arrival", "notify_on_departure",
    "email_on_arrival", "email_on_departure",
    "name", "user_id", "device_type",
)

#: Every key the merged view can carry.
MERGED_FIELDS = (
    "mac", "device_id", "name", "alias", "kind", "device_type", "make",
    "model", "os", "owner", "user_id", "notes", "first_seen", "last_seen",
    "private_mac", "notify_on_arrival", "notify_on_departure",
    "email_on_arrival", "email_on_departure",
)

_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def normalize_mac(value: Any) -> str:
    """A MAC in the registry's canonical form (lower-case, colon separated).

    Accepts the dash and dotted (Cisco) spellings a phone or router may send;
    raises ``ValueError`` for anything that is not a 48-bit MAC, so a caller
    never stores a garbage key.
    """
    text = str(value or "").strip().lower()
    if "-" in text and ":" not in text:
        text = text.replace("-", ":")
    elif "." in text and ":" not in text:
        raw = text.replace(".", "")
        if len(raw) != 12:
            raise ValueError(f"not a MAC address: {value!r}")
        text = ":".join(raw[i:i + 2] for i in range(0, 12, 2))
    if not _MAC.match(text):
        raise ValueError(f"not a MAC address: {value!r}")
    return text


def canonical_fields(record: dict[str, Any] | None) -> dict[str, Any]:
    """The identity half of a record, from either store's spelling.

    ``name``/``user_id``/``device_type`` are translated to
    alias/owner/kind so a HomeHub preference record can be read with the same
    function as a ``router.db`` row.
    """
    r = record or {}
    alias = r.get("alias")
    if alias is None:
        alias = r.get("name")
    owner = r.get("owner")
    if owner is None:
        owner = r.get("user_id")
    kind = r.get("kind")
    if kind is None:
        kind = r.get("device_type")
    mac = r.get("mac") or r.get("device_id")
    try:
        mac = normalize_mac(mac) if mac else None
    except ValueError:
        mac = str(mac).strip().lower() or None
    return {
        "mac": mac,
        "alias": alias,
        "kind": kind,
        "make": r.get("make"),
        "model": r.get("model"),
        "os": r.get("os"),
        "owner": owner,
        "notes": r.get("notes"),
        "first_seen": r.get("first_seen"),
        "last_seen": r.get("last_seen"),
        "private_mac": bool(r.get("private_mac", False)),
    }


def preference_fields(record: dict[str, Any] | None) -> dict[str, Any]:
    """The notification half of a record with HomeHub's defaults.

    The defaults are the ones ``/hub/network_devices`` already documents: push
    on both arrival and departure, email on departure only.
    """
    r = record or {}
    return {
        "notify_on_arrival": bool(r.get("notify_on_arrival", True)),
        "notify_on_departure": bool(r.get("notify_on_departure", True)),
        "email_on_arrival": bool(r.get("email_on_arrival", False)),
        "email_on_departure": bool(r.get("email_on_departure", True)),
    }


def merged_view(canonical: dict[str, Any] | None,
                preferences: dict[str, Any] | None = None) -> dict[str, Any]:
    """A display view with canonical identity and the derived preferences.

    ``preferences`` may also carry the hub's older ``name``/``user_id``/
    ``device_type``; they are used only where the canonical record has no
    value (an un-enriched canonical row still gets the hub's label).
    """
    ident = canonical_fields(canonical)
    prefs = preferences or {}
    ident.update(preference_fields({**(canonical or {}), **prefs}))
    for key, canonical_key in (("name", "alias"), ("user_id", "owner"), ("device_type", "kind")):
        value = ident.get(canonical_key)
        if value is None:
            value = prefs.get(key)
        ident[key] = value
    ident["device_id"] = ident["mac"]
    ident["name"] = ident.get("name") or ident.get("mac")
    return {k: ident.get(k) for k in MERGED_FIELDS if k in ident}


def canonical_record(record: dict[str, Any] | None) -> dict[str, Any]:
    """The fields that belong in the canonical registry, dropping the rest."""
    r = record or {}
    out = canonical_fields(r)
    # A canonical row keeps its own spelling of alias/kind/owner.
    for key in ("alias", "kind", "owner"):
        if key in r:
            out[key] = r[key]
    return {k: v for k, v in out.items() if k in CANONICAL_FIELDS}
