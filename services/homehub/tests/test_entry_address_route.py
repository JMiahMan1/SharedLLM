"""Internal entry-address endpoint: entity ids, entry ids, unknown entity, admin-only."""
from __future__ import annotations

from typing import Any, ClassVar

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.runtime import Runtime
from services.homehub.store import Store

SECRET = "made-up-internal-secret"
GOOD = {"Authorization": f"Bearer {SECRET}"}


@pytest.fixture
def rt(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub = Hub(time_zone="Etc/GMT+7")
    hub.store = store
    entry = ConfigEntry("entry-1", "webostv", "Family Room", {"host": "192.0.2.50"}, options={})
    hub.config_entries["entry-1"] = entry
    hub.devices["d1"] = DeviceEntry(id="d1", name="Family Room", config_entries=["entry-1"])
    hub.entities["media_player.living_room_tv"] = EntityEntry(
        entity_id="media_player.living_room_tv", platform="webostv", unique_id="media_player.living_room_tv",
        config_entry_id="entry-1", device_id="d1")
    return hub, store


def test_address_endpoint_answers_through_the_real_route_with_an_entry_id_different_from_the_entity(rt):
    hub, store = rt
    client = TestClient(build_app(Runtime(hub, store), Auth(store, SECRET)))
    r = client.get("/hub/entry_address/media_player.living_room_tv", headers=GOOD)
    assert r.status_code == 200 and r.json() == {"host": "192.0.2.50", "id": "media_player.living_room_tv"}


def test_address_endpoint_answers_a_disabled_entry_or_unknown_entity_with_404(rt):
    hub, store = rt
    client = TestClient(build_app(Runtime(hub, store), Auth(store, SECRET)))
    # unknown entity: 404
    assert client.get("/hub/entry_address/media_player.unknown", headers=GOOD).status_code == 404
    # disabled entry: 404
    hub.config_entries["entry-1"].disabled_by = "user"
    assert client.get("/hub/entry_address/media_player.living_room_tv", headers=GOOD).status_code == 404


def test_address_endpoint_requires_admin(rt):
    hub, store = rt
    auth = Auth(store, SECRET)
    client = TestClient(build_app(Runtime(hub, store), auth))
    # a person who is not an admin gets 403
    from services.homehub.auth import Principal

    def fake_auth(tok):
        if tok == SECRET:
            return Principal("internal", "jarvis", is_admin=True)
        if not tok:
            return None
        return Principal("u1", "Robin", is_admin=False)

    auth.authenticate = fake_auth
    r = client.get("/hub/entry_address/media_player.living_room_tv", headers={"Authorization": "Bearer not-secret"})
    assert r.status_code == 403
    # an unauthenticated caller gets 401
    assert client.get("/hub/entry_address/media_player.living_room_tv").status_code == 401


def test_address_endpoint_uses_options_host_when_data_host_is_absent(rt):
    hub, store = rt
    hub.config_entries["entry-1"] = ConfigEntry(
        "entry-1", "webostv", "Family Room", {}, options={"host": "192.0.2.99"})
    client = TestClient(build_app(Runtime(hub, store), Auth(store, SECRET)))
    r = client.get("/hub/entry_address/media_player.living_room_tv", headers=GOOD)
    assert r.status_code == 200 and r.json() == {"host": "192.0.2.99", "id": "media_player.living_room_tv"}

def test_rescan_entry_address_finds_tv_by_stable_id_not_name(rt):
    hub, store = rt
    # The hub knows nothing about the current host (entry has no host).
    hub.config_entries["entry-1"] = ConfigEntry("entry-1", "webostv", "Family Room", {}, options={})
    hub.entities["media_player.living_room_tv"].unique_id = "aabbccdd-1122-3344-5566-778899001122"

    class FakeDiscovery:
        findings: ClassVar[dict[str, dict[str, Any]]] = {}

        async def scan(self, reason=""):
            self.findings = {
                # Same name-ish device but WRONG id: must NOT match.
                "webostv_other": {
                    "id": "webostv_other",
                    "integration": "webostv",
                    "name": "Living Room TV",
                    "host": "192.0.2.88",
                    "ids": ["ffffffff-0000-0000-0000-000000000000"],
                    "props": {"uuid": "ffffffff-0000-0000-0000-000000000000"},
                },
                # Different name but RIGHT stable id: must match.
                "webostv_right": {
                    "id": "webostv_right",
                    "integration": "webostv",
                    "name": "Some Other Name",
                    "host": "192.0.2.77",
                    "ids": ["aabbccdd-1122-3344-5566-778899001122"],
                    "props": {"uuid": "aabbccdd-1122-3344-5566-778899001122"},
                },
            }
            return {"found": {}}

    runtime = Runtime(hub, store)
    runtime.discovery = FakeDiscovery()
    client = TestClient(build_app(runtime, Auth(store, SECRET)))
    r = client.post("/hub/rescan_entry_address/media_player.living_room_tv", headers=GOOD)
    assert r.status_code == 200
    assert r.json() == {"host": "192.0.2.77", "id": "aabbccdd-1122-3344-5566-778899001122"}


def test_rescan_entry_address_requires_admin_and_returns_404_when_no_match(rt):
    hub, store = rt
    hub.entities["media_player.living_room_tv"].unique_id = "aabbccdd-1122-3344-5566-778899001122"

    class FakeDiscovery:
        findings: ClassVar[dict[str, dict[str, Any]]] = {}

        async def scan(self, reason=""):
            self.findings = {}
            return {"found": {}}

    runtime = Runtime(hub, store)
    runtime.discovery = FakeDiscovery()
    auth = Auth(store, SECRET)
    client = TestClient(build_app(runtime, auth))

    from services.homehub.auth import Principal

    def fake_auth(tok):
        if tok == SECRET:
            return Principal("internal", "jarvis", is_admin=True)
        if not tok:
            return None
        return Principal("u1", "Robin", is_admin=False)

    auth.authenticate = fake_auth
    # not admin
    r = client.post("/hub/rescan_entry_address/media_player.living_room_tv", headers={"Authorization": "Bearer not-secret"})
    assert r.status_code == 403
    # no match
    r = client.post("/hub/rescan_entry_address/media_player.living_room_tv", headers=GOOD)
    assert r.status_code == 404

