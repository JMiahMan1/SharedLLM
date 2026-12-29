import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from services.gateway import family_mesh, notices
from services.gateway import main as gateway_main
from services.gateway.main import app
from services.homehub import ble_family_relay

KEY = base64.b64encode(bytes(range(32))).decode()
store = {}

class FakeRedis:
    async def set(self, k, v, nx=False, ex=None):
        if nx and k in store:
            return None
        store[k] = v
        return True
    async def get(self, k): return store.get(k)
    async def delete(self, k): store.pop(k, None)
    async def mget(self, keys): return [store.get(k) for k in keys]
    async def zadd(self, k, mapping):
        z = store.setdefault(k, {})
        z.update({str(m): float(s) for m, s in mapping.items()})
        return len(mapping)
    async def zrange(self, k, a, b):
        z = store.get(k, {})
        order = sorted(z, key=z.get)
        return order[a:] if b == -1 else order[a:b+1]
    async def zremrangebyrank(self, k, a, b): return 0
    async def zremrangebyscore(self, k, a, b): return 0

@pytest.fixture
def env(monkeypatch):
    store.clear()
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def _redis(r=None): yield FakeRedis()
    async def _who(request): return {"user": "pat"}
    async def _config(method, path, **kw): return {"chat_key": KEY}
    monkeypatch.setattr(notices, "_redis", _redis)
    monkeypatch.setattr(gateway_main, "_resolve_identity_from_request", _who)
    monkeypatch.setattr(gateway_main, "_geo_proximity", _config)
    return store

def test_cross_compatible_seal_open(env):
    now = time.time()
    payload = {"t": "cache", "data": "test"}
    wire = ble_family_relay.seal_mesh_item(KEY, ble_family_relay.new_item_id(), "cache", payload, now)
    assert ble_family_relay.open_mesh_item(wire["env"], KEY) == payload
    assert family_mesh.open_sealed(wire["env"], KEY) == payload

def test_strict_rejection(env):
    now = time.time()
    wire = ble_family_relay.seal_mesh_item(KEY, ble_family_relay.new_item_id(), "cache", {"a":1}, now)
    # Plaintext
    plain = {**wire, "env": {"kind": "plain"}}
    assert ble_family_relay.validate_sealed_item(plain) == "plaintext"
    # Wrong key / Tampered
    tampered = json.loads(json.dumps(wire))
    tampered["env"]["ct"] = base64.b64encode(b"wrong").decode()
    assert ble_family_relay.validate_sealed_item(tampered, key_b64=KEY) == "unreadable"
    # Expired
    expired = {**wire, "expires_at": now - 100}
    assert ble_family_relay.validate_sealed_item(expired) == "expired"
    # Hops
    hop_wire = ble_family_relay.seal_mesh_item(KEY, ble_family_relay.new_item_id(), "chat", {"t":"text"}, now)
    hop_wire["hops"] = 5
    assert ble_family_relay.validate_sealed_item(hop_wire) == "too_many_hops"

def test_relay_endpoints_blind_dedup_and_snapshot(env):
    now = time.time()
    c = TestClient(app, headers={"X-Test-User": "pat"})
    snap = ble_family_relay.seal_mesh_item(KEY, ble_family_relay.new_item_id(), "cache",
        {"sensor_snapshot": {"taken_at": now, "readings": [{"device": "g", "temp_c": 1.1}]}}, now)

    # Push
    r = c.post("/api/family-mesh/relay/push", json={"items": [snap]})
    assert r.json()["results"][snap["id"]] == "stored"

    # Idempotent dedup: a second relay pushing the same id stores nothing twice.
    r2 = c.post("/api/family-mesh/relay/push", json={"items": [snap]})
    assert r2.json()["results"][snap["id"]] == "duplicate"

    # Pending is blind
    p = c.get("/api/family-mesh/relay/pending?include_snapshot=1").json()
    assert p["count"] == 1
    assert "env" in p["items"][0] and "sensor_snapshot" not in p["items"][0]
    assert p["snapshot"]["type"] == "cache"
    assert ble_family_relay.open_mesh_item(p["snapshot"]["env"], KEY)["sensor_snapshot"]["readings"][0]["device"] == "g"
