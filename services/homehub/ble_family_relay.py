"""The MeshRules sealed item format in Python: the same AES-256-GCM envelopes
the family phones exchange (services/ui/android MeshRules.java, FamilyMesh),
so stationary house BLE relays (Linux/Pi relays, kiosks, the HomeHub) can
store-and-forward them blindly and the backends can open the Jarvis data ones.

The item on the wire is exactly what a blind relay needs and nothing more::

    {"id": 32-hex, "type": one of chat/rq/rs/cache/gc/ga/own/gs,
     "exp": unix seconds, "hops": int, "meta": {"rt"?: 32-hex},
     "ver"?: int (versioned types only),
     "env": {"kind": "sealed", "v": 1, "iv": 12-byte b64, "ct": b64}}

``env`` is the private chat's envelope (services/common/sealed.py,
PrivateEnvelope.java): AES-256-GCM, a fresh 12-byte IV, the 16-byte tag after
the ciphertext. ``chat`` and ``own`` items are room- and user-keyed: a relay
that does not hold the key forwards them by ``id``, ``type``, ``exp``,
``hops`` and the routing tag (in meta.rt, an HMAC of the key, the period and
the id - the same tag as ``family_mesh.route_tag`` / MeshRules.routeTag) without
seeing a byte of the payload. The backend only opens ``cache`` / ``rq`` / ``rs``
(Jarvis data, sealed with the household chat key), never ``chat`` / ``own``.

Nothing here logs a key or a decrypted payload. Validation fails closed: a
plaintext item, a missing or tampered envelope, an expired item, an unknown
type or a hop count past HOP_LIMIT is refused with a reason, never kept.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import threading
import time
from typing import Any

#: The MeshRules item types (MeshRules.java T_*): a chat message; a Jarvis
#: request, answer and cached household item; a command, its acknowledgement,
#: a person's own item, a Guardian schedule.
ITEM_TYPES = ("chat", "rq", "rs", "cache", "gc", "ga", "own", "gs")
#: Types a store keeps by version (newest wins) and with no hop limit.
VERSIONED_TYPES = ("cache", "own", "gs")
#: Types the household Jarvis key opens (Jarvis data, never a private chat).
JARVIS_DATA_TYPES = ("cache", "rq", "rs")

HOP_LIMIT = 4
ID_BYTES = 16
#: MeshRules.TTL_S / CACHE_TTL_S: how long each kind may travel.
TTL_S = 72 * 3600
CACHE_TTL_S = 7 * 86400
#: A store may keep an item this far past its expiry before calling it junk
#: (MeshRules.Store.add allows the same grace).
EXPIRY_GRACE_S = 3600
#: MeshRules.ROOM_TAG_PERIOD_S.
ROOM_TAG_PERIOD_S = 6 * 3600
#: How many sealed items one relay store holds at most.
STORE_MAX = 500
#: Relayed sensor snapshot limits (a reading outside these is dropped, not trusted).
TEMP_MIN_C, TEMP_MAX_C = -60.0, 85.0
RSSI_MIN, RSSI_MAX = -100, 25

_ID = re.compile(r"[0-9a-f]{32}")
_TAG = re.compile(r"[0-9a-f]{32}")


def route_tag(key_b64: str, period: int, item_id: str) -> str:
    """The clear routing tag beside an item (MeshRules.routeTag, family_mesh.route_tag)."""
    mac = hmac.new(base64.b64decode(key_b64), f"jarvis-mesh-room-v1|{period}|{item_id}".encode(), hashlib.sha256)
    return mac.hexdigest()[:32]


def tag_period(sent_at: float) -> int:
    return math.floor(sent_at / ROOM_TAG_PERIOD_S)


def ttl_for(item_type: str) -> int:
    """How long an item of this type may travel from the moment it is sealed."""
    return CACHE_TTL_S if item_type in VERSIONED_TYPES else TTL_S


def new_item_id() -> str:
    return os.urandom(ID_BYTES).hex()


def seal_mesh_item(key_b64: str, item_id: str, item_type: str, payload: dict,
                   now_s: float, version: int = 0, iv: bytes | None = None) -> dict:
    """A fresh MeshRules sealed item: {id, type, expires_at, hops, env} (plus ver when versioned).

    The envelope is exactly MeshRules.seal / PrivateEnvelope: a new 12-byte IV,
    AES-256-GCM, the tag appended to the ciphertext.
    """
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if item_type not in ITEM_TYPES:
        raise ValueError(f"unknown mesh item type: {item_type!r}")
    iv = iv if iv is not None else os.urandom(12)
    ct = AESGCM(base64.b64decode(key_b64)).encrypt(iv, json.dumps(payload).encode(), None)
    wire = {"id": item_id, "type": item_type, "exp": now_s + ttl_for(item_type), "hops": 0,
            "env": {"kind": "sealed", "v": 1,
                    "iv": base64.b64encode(iv).decode(), "ct": base64.b64encode(ct).decode()}}
    if version:
        wire["ver"] = version
    return wire


def open_mesh_item(env: Any, key_b64: str) -> dict | None:
    """The payload inside a sealed envelope, or None when it does not open with the key."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not isinstance(env, dict) or env.get("kind") != "sealed":
        return None
    try:
        iv = base64.b64decode(str(env.get("iv") or ""))
        ct = base64.b64decode(str(env.get("ct") or ""))
        if len(iv) != 12 or not ct:
            return None
        plain = AESGCM(base64.b64decode(key_b64)).decrypt(iv, ct, None)
        payload = json.loads(plain.decode("utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def validate_sealed_item(item: Any, key_b64: str | None = None, now: float | None = None) -> str | None:
    """Why ``item`` must be refused, or None when it is a well-formed unexpired sealed item.

    Fails closed: junk, plaintext, a missing or tampered envelope, an expired
    item, an unknown type or too many hops all get a reason. With ``key_b64``,
    the envelope must also open with it (a tampered IV/ciphertext/tag fails).
    Never logs anything.
    """
    now = time.time() if now is None else now
    if not isinstance(item, dict):
        return "not_an_object"
    item_id = item.get("id")
    if not isinstance(item_id, str) or not _ID.fullmatch(item_id):
        return "bad_id"
    item_type = item.get("type", "chat")
    if item_type not in ITEM_TYPES:
        return "bad_type"
    env = item.get("env")
    if not isinstance(env, dict):
        return "missing_envelope"
    if env.get("kind") != "sealed":
        # No plaintext fallback: a relay stores sealed items only.
        return "plaintext"
    try:
        iv = base64.b64decode(str(env.get("iv") or ""))
        ct = base64.b64decode(str(env.get("ct") or ""))
    except Exception:
        return "bad_envelope"
    if len(iv) != 12 or not ct:
        return "bad_envelope"
    expires = item.get("exp")
    if isinstance(expires, bool) or not isinstance(expires, (int, float)) or not math.isfinite(expires):
        return "bad_expiry"
    if expires <= now:
        return "expired"
    if expires > now + ttl_for(item_type) + EXPIRY_GRACE_S:
        return "expiry_too_far"
    hops = item.get("hops", 0)
    if isinstance(hops, bool) or not isinstance(hops, int) or hops < 0:
        return "bad_hops"
    if item_type not in VERSIONED_TYPES and hops > HOP_LIMIT:
        return "too_many_hops"
    tag = item.get("meta", {}).get("rt") if isinstance(item.get("meta"), dict) else None
    if tag is not None and (not isinstance(tag, str) or not _TAG.fullmatch(tag)):
        return "bad_route_tag"
    version = item.get("ver")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 0):
        return "bad_version"
    if key_b64 is not None and open_mesh_item(env, key_b64) is None:
        # The tag is right but the envelope does not open: tampered, or not this household's.
        return "unreadable"
    return None


def normalize_sensor_snapshot(raw: Any) -> dict | None:
    """A sensor snapshot payload, cleaned; None when it holds no usable reading.

    The payload inside a sealed ``cache`` item Jarvis data carries:
    ``{"taken_at": seconds, "readings": [{"device": str, "temp_c": number,
    "area"?, "humidity_pct"?, "battery_pct"?, "rssi"?}]}`` - relayed Govee
    H5075 / ThermoPro TP359 / open-air temperature readings. A reading outside
    the sensor's plausible range is dropped rather than trusted.
    """
    if not isinstance(raw, dict):
        return None
    readings = raw.get("readings")
    if not isinstance(readings, list):
        return None
    good = []
    for r in readings[:200]:
        if not isinstance(r, dict):
            continue
        device = str(r.get("device") or "").strip()[:40]
        temp = r.get("temp_c")
        if not device or not isinstance(temp, (int, float)) or isinstance(temp, bool):
            continue
        if not math.isfinite(temp) or not TEMP_MIN_C <= temp <= TEMP_MAX_C:
            continue
        clean: dict[str, Any] = {"device": device, "temp_c": float(temp)}
        area = str(r.get("area") or "").strip()[:80]
        if area:
            clean["area"] = area
        for field, lo, hi in (("humidity_pct", 0.0, 100.0), ("battery_pct", 0.0, 100.0),
                              ("rssi", float(RSSI_MIN), float(RSSI_MAX))):
            v = r.get(field)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi:
                clean[field] = float(v)
        good.append(clean)
    if not good:
        return None
    out: dict[str, Any] = {"readings": good}
    taken = raw.get("taken_at")
    if isinstance(taken, (int, float)) and not isinstance(taken, bool) and math.isfinite(taken) and taken > 0:
        out["taken_at"] = float(taken)
    return out


def _valid_key(key_b64: Any) -> str | None:
    """The key when it decodes to 32 bytes, else None (never raises, never logs)."""
    if not isinstance(key_b64, str) or not key_b64:
        return None
    try:
        return key_b64 if len(base64.b64decode(key_b64)) == 32 else None
    except Exception:
        return None


class RelayStore:
    """A house relay's blind store: sealed items in, sealed items out, by id.

    Items are kept exactly as their sealed wire ({id, type, exp, hops,
    route_tag?, ver?, env}); a store that does not hold a key cannot read any
    of them. With the household Jarvis key (``key_b64`` at ingest) the
    ``cache`` / ``rq`` / ``rs`` items are additionally opened for live Jarvis
    data - a sensor snapshot or an offline request - never a ``chat``/``own``
    payload, and never logged.
    """

    def __init__(self, cap: int = STORE_MAX):
        self._cap = cap
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}
        self._snapshot: dict | None = None
        self._requests: list[dict] = []

    def ingest(self, items: Any, now: float | None = None, key_b64: Any = None) -> dict[str, str]:
        """Take a batch of sealed items; each id gets its fate: stored, duplicate, or a reason."""
        now = time.time() if now is None else now
        results: dict[str, str] = {}
        if not isinstance(items, list):
            return {"_": "items_must_be_a_list"}
        key = _valid_key(key_b64)
        opened: dict[str, dict | None] = {}
        for item in items[:STORE_MAX]:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "").lower()
            reason = validate_sealed_item(item, now=now)
            if reason is not None:
                results[item_id or "?"] = reason
                continue
            if not isinstance(item_id, str) or not _ID.fullmatch(item_id):
                results[item_id or "?"] = "bad_id"
                continue
            wire = {k: item[k] for k in ("id", "type", "exp", "hops", "ver", "env")
                    if k in item}
            wire["id"] = item_id
            wire.setdefault("type", "chat")
            # Extract route_tag from meta.rt if present (Java wire format)\n            if isinstance(item.get("meta"), dict) and "rt" in item.get("meta", {}):\n                wire["route_tag"] = item["meta"]["rt"]
            with self._lock:
                had = self._items.get(item_id)
                if had is not None:
                    new_ver = int(item.get("ver") or 0)
                    same_kind = wire.get("type", "chat") == had["wire"].get("type", "chat")
                    if not same_kind or new_ver <= int(had["wire"].get("ver") or 0):
                        results[item_id] = "duplicate"
                        continue
                self._items[item_id] = {"wire": wire, "stored_at": now,
                                        "ver": int(item.get("ver") or 0)}
                self._prune(now)
            results[item_id] = "stored"
            # Open Jarvis data only for items actually stored (not duplicates), so dispatch
            # side-effects (live snapshot / request log) stay idempotent across relays.
            if key is not None:
                item_type = wire.get("type", "chat")
                if item_type in JARVIS_DATA_TYPES:
                    opened[item_id] = open_mesh_item(item.get("env"), key)
        if key is not None:
            self._dispatch(opened, now)
        return results

    def _dispatch(self, opened: dict[str, dict | None], now: float) -> None:
        """Jarvis data items open with the household key: update the live snapshot / requests."""
        for payload in opened.values():
            if not payload:
                continue
            snap = normalize_sensor_snapshot(payload.get("sensor_snapshot"))
            if snap is not None:
                with self._lock:
                    self._snapshot = snap
            elif payload.get("kind") or payload.get("t"):
                with self._lock:
                    self._requests.append({"kind": str(payload.get("kind") or payload.get("t"))[:40],
                                           "at": now})
                    del self._requests[:-50]

    def _prune(self, now: float) -> None:
        for item_id in [i for i, e in self._items.items() if float(e["wire"].get("exp") or 0) <= now]:
            del self._items[item_id]
        while len(self._items) > self._cap:
            oldest = min(self._items, key=lambda i: float(self._items[i]["wire"].get("exp") or 0))
            del self._items[oldest]

    def pending(self, now: float | None = None, limit: int = 200, key_b64: Any = None) -> dict:
        """Unexpired sealed items for the relays to rebroadcast: ciphertext and blind headers only."""
        now = time.time() if now is None else now
        with self._lock:
            live = sorted((e["wire"] for e in self._items.values()
                           if float(e["wire"].get("exp") or 0) > now),
                          key=lambda w: float(w.get("exp") or 0))
            out = [w for w in live[:max(0, min(limit, STORE_MAX))]]
        answer: dict[str, Any] = {"items": out, "count": len(out)}
        if key_b64 is not None and self._snapshot is not None:
            key = _valid_key(key_b64)
            if key is not None:
                answer["snapshot"] = seal_mesh_item(key, new_item_id(), "cache",
                                                    {"sensor_snapshot": self._snapshot}, now,
                                                    version=int(now * 1000))
        return answer

    def snapshot(self) -> dict | None:
        """The latest opened sensor snapshot (Jarvis data), or None."""
        with self._lock:
            return dict(self._snapshot) if self._snapshot else None

    def requests(self) -> list[dict]:
        """The offline Jarvis requests heard (kind and time only), oldest first."""
        with self._lock:
            return list(self._requests)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._snapshot = None
            self._requests.clear()


_STORE = RelayStore()


def get_relay_store() -> RelayStore:
    """The house relay's store (module-level: every endpoint shares one)."""
    return _STORE
