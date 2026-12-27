"""Internal entry-address endpoint: entity ids, entry ids, unknown entity, admin-only."""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.discovery import DiscoveryManager
from services.homehub.runtime import Runtime
from services.homehub.store import Store

SECRET = "made-up-internal-secret"
GOOD = {"Authorization": f"Bearer {SECRET}"}

#: A webOS TV's SSDP M-SEARCH reply (ST/USN/LOCATION), sender address separate.
WEBOS_REPLY = (
    "HTTP/1.1 200 OK\r\nST: urn:lge-com:service:webos-second:1\r\n"
    "USN: uuid:{uuid}::urn:lge-com:service:webos-second:1\r\n"
    "LOCATION: http://{host}:3001/\r\nServer: webOS/1.0 LG WebOS TV\r\n\r\n"
)


def _webos_description(friendly_name: str, udn: str) -> str:
    """The UPnP device description the TV serves at its LOCATION."""
    return (
        '<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
        f"<friendlyName>{friendly_name}</friendlyName>"
        "<manufacturer>LG Electronics</manufacturer><modelName>OLED55</modelName>"
        f"<UDN>uuid:{udn}</UDN></device></root>"
    )


def _real_discovery(hub, store, runtime, replies, descriptions, monkeypatch):
    """Wire the real DiscoveryManager the way main.py does; fake only network I/O.

    ``replies`` are canned SSDP M-SEARCH answers, ``descriptions`` maps a
    LOCATION URL to its canned device-description XML. The WiZ UDP sweep, the
    kernel's ARP table and the subnet sweep are emptied out; parsing,
    classification, description application, recording and matching all run
    for real.
    """
    notices: list[dict] = []

    async def notifier(payload):
        notices.append(payload)
        return True

    mgr = DiscoveryManager(hub, store, notifier=notifier)
    mgr.runtime = runtime
    runtime.discovery = mgr

    async def ssdp(hosts):
        return replies

    async def description(url):
        return descriptions.get(url)

    async def wiz(hosts):
        return []

    monkeypatch.setattr(mgr, "ssdp_search", ssdp)
    monkeypatch.setattr(mgr, "fetch_description", description)
    monkeypatch.setattr(mgr, "wiz_sweep", wiz)
    monkeypatch.setattr(mgr, "read_arp", lambda: "")
    monkeypatch.setattr(mgr, "subnet_hosts", lambda: ["192.0.2.1"])
    return mgr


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

def test_rescan_entry_address_finds_tv_by_stable_id_not_name(rt, monkeypatch):
    hub, store = rt
    # The hub knows nothing about the current host (entry has no host).
    hub.config_entries["entry-1"] = ConfigEntry("entry-1", "webostv", "Family Room", {}, options={})
    tv_uuid = "aabbccdd-1122-3344-5566-778899001122"
    hub.entities["media_player.living_room_tv"].unique_id = tv_uuid

    wrong_uuid = "ffffffff-0000-0000-0000-000000000000"
    runtime = Runtime(hub, store)
    _real_discovery(
        hub, store, runtime,
        replies=[
            # Answers with the entity's NAME but a DIFFERENT stable id: must NOT match.
            (WEBOS_REPLY.format(uuid=wrong_uuid, host="192.0.2.88"), "192.0.2.88"),
            # A different name but the RIGHT stable id (USN and its own description): must match.
            (WEBOS_REPLY.format(uuid=tv_uuid, host="192.0.2.77"), "192.0.2.77"),
        ],
        descriptions={
            "http://192.0.2.88:3001/": _webos_description("Living Room TV", wrong_uuid),
            "http://192.0.2.77:3001/": _webos_description("Some Other Screen", tv_uuid),
        },
        monkeypatch=monkeypatch,
    )
    client = TestClient(build_app(runtime, Auth(store, SECRET)))
    r = client.post("/hub/rescan_entry_address/media_player.living_room_tv", headers=GOOD)
    assert r.status_code == 200
    assert r.json() == {"host": "192.0.2.77", "id": "aabbccdd-1122-3344-5566-778899001122"}


def test_rescan_entry_address_requires_admin_and_returns_404_when_no_match(rt, monkeypatch):
    hub, store = rt
    hub.entities["media_player.living_room_tv"].unique_id = "aabbccdd-1122-3344-5566-778899001122"

    runtime = Runtime(hub, store)
    # Only a device with a foreign stable id answers the scan.
    _real_discovery(
        hub, store, runtime,
        replies=[(WEBOS_REPLY.format(uuid="ffffffff-0000-0000-0000-000000000000", host="192.0.2.88"), "192.0.2.88")],
        descriptions={},
        monkeypatch=monkeypatch,
    )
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
    # scanned, but no device with the entity's stable id answered
    r = client.post("/hub/rescan_entry_address/media_player.living_room_tv", headers=GOOD)
    assert r.status_code == 404

