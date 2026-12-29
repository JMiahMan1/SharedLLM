"""The house BLE relays' blind store of MeshRules sealed items (ble_family_relay.py):
the same AES-256-GCM envelope as the phones and the gateway, refused when plaintext,
expired or too far travelled, kept once by id, and handed back out still sealed."""
from __future__ import annotations

import base64
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.gateway.family_mesh import open_sealed, route_tag  # the gateway's own opener and tag
from services.homehub import bluetooth_api
from services.homehub.ble_family_relay import (
    HOP_LIMIT,
    ID_BYTES,
    ITEM_TYPES,
    RelayStore,
    get_relay_store,
    new_item_id,
    normalize_sensor_snapshot,
    open_mesh_item,
    seal_mesh_item,
    tag_period,
    validate_sealed_item,
)

KEY = base64.b64encode(bytes(range(32))).decode()
OTHER = base64.b64encode(bytes(range(32, 64))).decode()
SECRET = "relay-test-secret"


def snapshot_payload(now: float, temp: float = 4.2) -> dict:
    """What a house relay seals when it has heard Govee H5075 / TP359 / open-air sensors."""
    return {"sensor_snapshot": {"taken_at": now, "readings": [
        {"device": "govee-h5075", "area": "porch", "temp_c": temp, "humidity_pct": 81, "rssi": -71},
        {"device": "thermopro-tp359", "area": "kitchen", "temp_c": 21.5, "battery_pct": 64},
        {"device": "open-air", "temp_c": 3.8},
    ]}}


@pytest.fixture
def store():
    get_relay_store().clear()
    yield get_relay_store()
    get_relay_store().clear()


@pytest.fixture
def client():
    class Admin:
        is_admin = True

    class Auth:
        def authenticate(self, token: str | None):
            return Admin() if token == SECRET else None

    app = FastAPI()
    app.include_router(bluetooth_api.build_router(SimpleNamespace(hub=SimpleNamespace(bluetooth=None)), Auth()))
    return TestClient(app)


def push(client, items: list, key: str | None = KEY, secret: str = SECRET) -> Any:
    return client.post("/hub/bluetooth/family-relay/push",
                      headers={"x-internal-secret": secret} if secret else {},
                      json={"items": items, **({"key": key} if key else {})})


def test_the_sealed_envelope_matches_the_phones_and_the_gateway():
    now = time.time()
    payload = snapshot_payload(now)
    wire = seal_mesh_item(KEY, new_item_id(), "cache", payload, now)
    # Exactly the MeshRules item structure: a 32-hex id, a known type, an expiry, hops and the
    # private chat's envelope (AES-256-GCM, fresh 12-byte IV, the tag after the ciphertext).
    assert len(wire["id"]) == 2 * ID_BYTES and all(c in "0123456789abcdef" for c in wire["id"])
    assert wire["type"] in ITEM_TYPES and wire["hops"] == 0
    env = wire["env"]
    assert env["kind"] == "sealed" and env["v"] == 1
    assert len(base64.b64decode(env["iv"])) == 12 and base64.b64decode(env["ct"])
    # The same envelope opens with the gateway's opener and with the relay's.
    assert open_mesh_item(env, KEY) == payload
    assert open_sealed(env, KEY) == payload
    assert open_mesh_item(env, OTHER) is None and open_sealed(env, OTHER) is None
    # The routing tag rides in meta.rt, exactly where the phones put it (MeshRules.roomMessage),
    # and seal_mesh_item writes it there too when one is given.
    tag = route_tag(KEY, tag_period(now), wire["id"])
    assert validate_sealed_item({**wire, "meta": {"rt": tag}}, now=now) is None
    tagged = seal_mesh_item(KEY, new_item_id(), "chat", {"t": "text"}, now, route_tag=tag)
    assert tagged["meta"] == {"rt": tag}
    assert validate_sealed_item(tagged, now=now) is None


def test_plaintext_wrong_key_tampering_expiry_and_hops_are_refused(store):
    now = time.time()
    good = seal_mesh_item(KEY, new_item_id(), "cache", snapshot_payload(now), now)
    assert validate_sealed_item(good, key_b64=KEY, now=now) is None
    # A plaintext item never enters the store.
    assert validate_sealed_item({**good, "env": {"kind": "plain", "text": "hello"}}, now=now) == "plaintext"
    assert validate_sealed_item({"id": good["id"], "exp": now + 60, "hops": 0}, now=now) == "missing_envelope"
    # A wrong key (or a tampered IV/ciphertext/tag) does not open.
    tampered = json.loads(json.dumps(good))
    tampered["env"]["ct"] = base64.b64encode(b"broken").decode()
    assert validate_sealed_item(tampered, key_b64=KEY, now=now) == "unreadable"
    assert open_mesh_item(tampered["env"], KEY) is None
    iv_flipped = json.loads(json.dumps(good))
    iv_flipped["env"]["iv"] = base64.b64encode(b"\0" * 12).decode()
    assert validate_sealed_item(iv_flipped, key_b64=KEY, now=now) == "unreadable"
    # Expired, and an expiry no item of its type could have.
    assert validate_sealed_item({**good, "exp": now - 1}, now=now) == "expired"
    assert validate_sealed_item({**good, "exp": now + 400 * 86400}, now=now) == "expiry_too_far"
    # Hop-limited types stop at HOP_LIMIT; versioned ones have no limit but not negative hops.
    chat = seal_mesh_item(KEY, new_item_id(), "chat", {"t": "text", "text": "hi"}, now)
    assert validate_sealed_item({**chat, "hops": HOP_LIMIT}, now=now) is None
    assert validate_sealed_item({**chat, "hops": HOP_LIMIT + 1}, now=now) == "too_many_hops"
    assert validate_sealed_item({**good, "hops": -1}, now=now) == "bad_hops"
    # Junk ids, types and tags are named, not guessed at.
    assert validate_sealed_item({**good, "id": "not-hex"}, now=now) == "bad_id"
    assert validate_sealed_item({**good, "type": "nope"}, now=now) == "bad_type"
    assert validate_sealed_item({**good, "meta": {"rt": "zz"}}, now=now) == "bad_route_tag"


def test_a_relay_stores_blindly_and_only_once(store, client):
    now = time.time()
    chat = seal_mesh_item(OTHER, new_item_id(), "chat", {"t": "text", "from": "pat", "text": "See you at six"}, now)
    own = seal_mesh_item(OTHER, new_item_id(), "own", {"note": "private to pat's own devices"}, now)
    snap = seal_mesh_item(KEY, new_item_id(), "cache", snapshot_payload(now), now)
    # No key on this relay: everything is kept for store-and-forward, nothing is opened.
    results = push(client, [chat, own, snap, {"id": "junk", "env": {"kind": "sealed"}}], key=None)
    assert results.json()["results"] == {chat["id"]: "stored", own["id"]: "stored", snap["id"]: "stored",
                                         "junk": "bad_id"}
    # A second relay brings the same items: each id is stored once.
    again = push(client, [chat, own, snap], key=None)
    assert set(again.json()["results"].values()) == {"duplicate"}
    # What the relays broadcast: the sealed envelope and the blind headers only. A word of
    # the chat or the own payload appears nowhere, and no plaintext field exists at all.
    pending = client.get("/hub/bluetooth/family-relay/pending", headers={"x-internal-secret": SECRET}).json()
    assert pending["count"] == 3
    plain = json.dumps(pending["items"])
    assert "See you at six" not in plain and "private to pat" not in plain and "sensor_snapshot" not in plain
    for wire in pending["items"]:
        assert set(wire) <= {"id", "type", "exp", "hops", "meta", "ver", "env"}
        assert wire["env"]["kind"] == "sealed"
    # A newer version of a cached item replaces the older copy, from whichever relay it came.
    newer = seal_mesh_item(KEY, snap["id"], "cache", snapshot_payload(now, temp=5.5), now, version=2)
    replaced = push(client, [newer], key=None)
    assert replaced.json()["results"][snap["id"]] == "stored"
    again = push(client, [newer], key=None)
    assert again.json()["results"][snap["id"]] == "duplicate"
    older = seal_mesh_item(KEY, snap["id"], "cache", snapshot_payload(now, temp=1.0), now, version=1)
    assert push(client, [older], key=None).json()["results"][snap["id"]] == "duplicate"
    # An expired item is not handed to anyone.
    expired = seal_mesh_item(KEY, new_item_id(), "chat", {"t": "text", "text": "old"}, now - 2 * 86400)
    expired["exp"] = now - 1
    assert push(client, [expired], key=None).json()["results"][expired["id"]] == "expired"


def test_a_phones_wire_item_round_trips_with_its_routing_tag(store, client):
    """MeshRules.java's exact wire (exp + meta.rt) validates, stores and comes back intact."""
    now = time.time()
    phone_id = new_item_id()
    room_tag = route_tag(KEY, tag_period(now), phone_id)
    # What a phone actually puts on the air (MeshRules.Item.wire / roomMessage):
    # exp, not expires_at; the routing tag inside meta.rt, not at the top level.
    phone_wire = {
        "id": phone_id,
        "type": "chat",
        "exp": now + 72 * 3600,
        "hops": 1,
        "meta": {"rt": room_tag},
        "env": seal_mesh_item(KEY, new_item_id(), "chat", {"t": "text", "text": "hi"}, now)["env"],
    }
    assert validate_sealed_item(phone_wire, now=now) is None
    results = push(client, [phone_wire], key=None)
    assert results.json()["results"] == {phone_id: "stored"}
    pending = client.get("/hub/bluetooth/family-relay/pending", headers={"x-internal-secret": SECRET}).json()
    out = next(w for w in pending["items"] if w["id"] == phone_id)
    # The tag survives store-and-forward byte for byte, where the phones look for it.
    assert out["exp"] == phone_wire["exp"] and out["hops"] == phone_wire["hops"]
    assert out["meta"] == {"rt": room_tag}


def test_the_household_key_opens_only_jarvis_data_and_keeps_a_snapshot(store, client):
    now = time.time()
    # A chat and an own item sealed with keys the hub does hold: still never opened, only Jarvis data is.
    chat = seal_mesh_item(KEY, new_item_id(), "chat", {"t": "text", "from": "pat", "text": "secret words"}, now)
    own = seal_mesh_item(KEY, new_item_id(), "own", {"note": "pat's own"}, now)
    rq = seal_mesh_item(KEY, new_item_id(), "rq", {"kind": "weather", "q": "is it going to rain"}, now)
    snap = seal_mesh_item(KEY, new_item_id(), "cache", snapshot_payload(now), now)
    results = push(client, [chat, own, rq, snap])
    assert set(results.json()["results"].values()) == {"stored"}
    assert store.snapshot() and store.snapshot()["readings"][0]["device"] == "govee-h5075"
    assert [r["kind"] for r in store.requests()] == ["weather"]
    # The snapshot is cleaned: readings outside a sensor's plausible range never enter it.
    assert normalize_sensor_snapshot({"readings": [{"device": "govee-h5075", "temp_c": 400}]}) is None
    assert normalize_sensor_snapshot({"readings": [{"device": "govee-h5075", "temp_c": -2.5, "rssi": 99, "humidity_pct": 180}]}) == {
        "readings": [{"device": "govee-h5075", "temp_c": -2.5}]}
    # Pending hands out a freshly sealed T_CACHE snapshot, still ciphertext on the wire.
    pending = client.get("/hub/bluetooth/family-relay/pending?include_snapshot=1&key=" + KEY,
                         headers={"x-internal-secret": SECRET}).json()
    sealed_snapshot = pending["snapshot"]
    assert sealed_snapshot["type"] == "cache" and sealed_snapshot["ver"] >= 1
    assert "See you" not in json.dumps(pending) and "sensor_snapshot" not in json.dumps(pending["items"])
    opened = open_mesh_item(sealed_snapshot["env"], KEY)
    assert opened["sensor_snapshot"]["readings"][0]["temp_c"] == 4.2
    assert opened["sensor_snapshot"]["readings"][1]["battery_pct"] == 64
    # Without the admin secret, no relay talks to the hub at all.
    assert push(client, [snap], secret=None).status_code == 401
    assert client.get("/hub/bluetooth/family-relay/pending").status_code == 401
    # A bad key degrades to blind relaying instead of failing the push.
    bad_key = push(client, [snap], key="not-a-key")
    assert bad_key.status_code == 200 and bad_key.json()["results"][snap["id"]] == "duplicate"


def test_the_store_is_bounded_and_prunes_what_expired():
    now = time.time()
    tiny = RelayStore(cap=3)
    # Cached items may be handed out with whatever unexpired time they have left on the wire.
    def cache_item(expires_in: float) -> dict:
        wire = seal_mesh_item(KEY, new_item_id(), "cache", {"note": "temperature summary"}, now)
        wire["exp"] = now + expires_in
        return wire

    items = [cache_item(k) for k in (100, 200, 300)]
    assert tiny.ingest(items, now=now) == {i["id"]: "stored" for i in items}
    fourth = cache_item(600)
    tiny.ingest([fourth], now=now)
    # The cap kept three: the oldest expiry went, the newest arrival stayed.
    kept = [w["id"] for w in tiny.pending(now=now)["items"]]
    assert len(kept) == 3 and fourth["id"] in kept and items[0]["id"] not in kept
    # Only the item that expires at now+600 survives now+400.
    assert tiny.pending(now=now + 400)["count"] == 1
