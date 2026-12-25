import time

import pytest
from fakes import FakeRedis

from services.telemetry import notices as telemetry_notices
from services.telemetry.device_tracker import DeviceTracker


class _Pipe:
    def __init__(self, r):
        self.r = r
        self.ops = []

    def lpush(self, key, value):
        self.ops.append(("lpush", key, value))
        return self

    def ltrim(self, key, start, end):
        self.ops.append(("ltrim", key, start, end))
        return self

    def expire(self, key, ttl):
        self.ops.append(("expire", key, ttl))
        return self

    async def execute(self):
        for op in self.ops:
            name = op[0]
            if name == "lpush":
                await self.r.lpush(op[1], op[2])
            elif name == "ltrim":
                await self.r.ltrim(op[1], op[2], op[3])
            elif name == "expire":
                await self.r.expire(op[1], op[2])
        self.ops.clear()
        return []


class TrackerFakeRedis(FakeRedis):
    def __init__(self):
        super().__init__()
        self.streams = {}

    async def lpush(self, key, value):
        self.lists.setdefault(key, []).insert(0, value)
        return len(self.lists[key])

    def pipeline(self):
        return _Pipe(self)

    async def xadd(self, name, fields, maxlen=None, approximate=False):
        entry_id = f"{len(self.streams.get(name, [])) + 1}-0"
        self.streams.setdefault(name, []).append((entry_id, dict(fields)))
        if maxlen is not None:
            self.streams[name] = self.streams[name][-maxlen:]
        return entry_id


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def json(self):
        return self._payload


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("GET", url))
        status, payload = self.routes.get(url, (404, {"error": "not found"}))
        return FakeResponse(status, payload)


def _status_snapshot(macs):
    # Minimal snapshot shape the tracker understands.
    return {
        "devices": [{"mac": mac} for mac in macs],
        "leases": [{"mac": mac, "hostname": f"host-{mac.replace(':', '')[-4:]}", "ipaddr": ""} for mac in macs],
        "radios": [],
        "hosts": {},
    }


@pytest.mark.asyncio
async def test_device_tracker_emits_arrival_and_departure_with_dedupe(monkeypatch):
    monkeypatch.setenv("AUTOMATION_EVENTS_STREAM", "automation:events")
    # Make debounce small for the test.
    monkeypatch.setattr("services.telemetry.device_tracker.AWAY_THRESHOLD", 60)
    monkeypatch.setattr("services.telemetry.device_tracker.AUTOMATION_EVENTS_STREAM", "automation:events")

    rc = TrackerFakeRedis()
    control = "http://control-plane.test"
    homehub = "http://homehub.test"
    mac = "aa:bb:cc:00:11:22"

    routes = {
        f"{control}/api/network/status": (200, _status_snapshot([mac])),
        f"{control}/api/network/devices": (200, {"devices": [{"mac": mac, "alias": "Test Device", "kind": "phone", "owner": "person-a"}]}),
        f"{homehub}/hub/network_devices": (200, {"devices": [{"mac": mac, "name": "Test Device", "user_id": "person-a", "device_type": "phone", "notify_on_arrival": True, "notify_on_departure": True}]}),
    }
    session = FakeSession(routes)

    notices = []

    async def notify(body):
        notices.append(body)
        return {"status": "SUCCESS"}

    # Patch config lookups used by module-level values.
    monkeypatch.setattr("services.telemetry.device_tracker.CONTROL_PLANE_URL", control)
    monkeypatch.setattr("services.telemetry.device_tracker.HOMEHUB_URL", homehub)
    monkeypatch.setattr("services.telemetry.device_tracker.INTERNAL_SECRET", "test-secret")

    tracker = DeviceTracker(rc, session, notify=notify)

    # First tick: seed prev_known_macs empty -> arrival.
    await tracker.tick()
    assert mac in tracker.prev_known_macs
    events = rc.streams.get("automation:events", [])
    assert len(events) == 1
    _, fields = events[0]
    assert fields["event"] == "device_arrival"
    assert fields["device_id"] == mac
    assert fields["name"] == "Test Device"
    assert fields["source"] == "telemetry.device_tracker"
    assert "dedupe_key" in fields
    assert len(notices) == 1
    assert notices[0]["data"]["event"] == "device_arrival"

    # Same snapshot again: no duplicate arrival.
    await tracker.tick()
    assert len(rc.streams.get("automation:events", [])) == 1

    # Device disappears but not long enough (debounce) -> no departure yet.
    routes[f"{control}/api/network/status"] = (200, _status_snapshot([]))
    # last_seen was just set by previous tick; force it to be recent
    await rc.set(f"device:last_seen:{mac}", str(time.time()))
    await tracker.tick()
    assert len(rc.streams.get("automation:events", [])) == 1

    # After threshold passes, departure is emitted.
    await rc.set(f"device:last_seen:{mac}", str(time.time() - 120))
    await tracker.tick()
    events = rc.streams.get("automation:events", [])
    assert len(events) == 2
    assert events[1][1]["event"] == "device_departure"
    assert events[1][1]["device_id"] == mac
    assert len(notices) == 2
    assert notices[1]["data"]["event"] == "device_departure"
    # The real check of the notice system: both were refused for having no link, so nobody ever got one.
    for sent in notices:
        assert telemetry_notices._data(sent["data"])["url"] == "/devices#family"


@pytest.mark.asyncio
async def test_device_tracker_uses_canonical_and_pref_sources_no_redis_registry(monkeypatch):
    monkeypatch.setattr("services.telemetry.device_tracker.AWAY_THRESHOLD", 0)
    monkeypatch.setattr("services.telemetry.device_tracker.AUTOMATION_EVENTS_STREAM", "automation:events")

    rc = TrackerFakeRedis()
    control = "http://control-plane.test"
    homehub = "http://homehub.test"
    mac = "11:22:33:44:55:66"

    routes = {
        f"{control}/api/network/status": (200, _status_snapshot([mac])),
        # Canonical identity comes from control plane.
        f"{control}/api/network/devices": (200, {"devices": [{"mac": mac, "alias": "Canon Name", "kind": "tablet", "owner": "owner-x"}]}),
        # Preferences come from homehub.
        f"{homehub}/hub/network_devices": (200, {"devices": [{"mac": mac, "name": "Pref Name", "user_id": "owner-x", "device_type": "tablet", "notify_on_arrival": False, "notify_on_departure": True}]}),
    }
    session = FakeSession(routes)
    notices = []

    async def notify(body):
        notices.append(body)
        return {"status": "SUCCESS"}

    monkeypatch.setattr("services.telemetry.device_tracker.CONTROL_PLANE_URL", control)
    monkeypatch.setattr("services.telemetry.device_tracker.HOMEHUB_URL", homehub)
    monkeypatch.setattr("services.telemetry.device_tracker.INTERNAL_SECRET", "test-secret")

    tracker = DeviceTracker(rc, session, notify=notify)
    await tracker.tick()

    # Event was emitted using canonical identity.
    events = rc.streams.get("automation:events", [])
    assert len(events) == 1
    assert events[0][1]["name"] == "Canon Name"
    assert events[0][1]["kind"] == "tablet"
    assert events[0][1]["owner"] == "owner-x"

    # notify_on_arrival is false -> no notice.
    assert notices == []

    # No Redis device:registry:* keys written (retired duplicate).
    assert not any(k.startswith("device:registry:") for k in rc.strings)
    assert not any(k.startswith("device:registry:") for k in rc.hashes)

    # Control plane and homehub were consulted (config lookup / source of truth).
    assert ("GET", f"{control}/api/network/status") in session.calls
    assert ("GET", f"{control}/api/network/devices") in session.calls
    assert ("GET", f"{homehub}/hub/network_devices") in session.calls


@pytest.mark.asyncio
async def test_emit_event_dedupe_key_prevents_repeat(monkeypatch):
    monkeypatch.setattr("services.telemetry.device_tracker.AWAY_THRESHOLD", 300)
    monkeypatch.setattr("services.telemetry.device_tracker.AUTOMATION_EVENTS_STREAM", "automation:events")
    rc = TrackerFakeRedis()
    session = FakeSession({})
    tracker = DeviceTracker(rc, session, notify=None)
    monkeypatch.setattr("services.telemetry.device_tracker.CONTROL_PLANE_URL", "http://x")
    monkeypatch.setattr("services.telemetry.device_tracker.HOMEHUB_URL", "")

    device = {"mac": "aa:bb:cc:dd:ee:ff", "name": "X"}
    first = await tracker._emit_event("device_arrival", "aa:bb:cc:dd:ee:ff", device, previous="away", current="home")
    second = await tracker._emit_event("device_arrival", "aa:bb:cc:dd:ee:ff", device, previous="away", current="home")
    assert first is not None
    assert second is None
    assert len(rc.streams.get("automation:events", [])) == 1
