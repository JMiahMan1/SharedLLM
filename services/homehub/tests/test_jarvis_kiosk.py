"""Jarvis kiosk satellite hub: WS hello, entities, services, device list and relays."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import ConfigEntry, EntityEntry, Hub
from services.homehub.drivers.esphome import ESPHomeDriver
from services.homehub.echo_dropin_bridge import DROPIN_PORT, EchoDropInBridge
from services.homehub.runtime import Runtime
from services.homehub.store import Store

SECRET = "internal-secret"


class _FakeResp:
    def __init__(self, status, json_data):
        self.status = status
        self._json = json_data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self._json


class _FakeSession:
    def __init__(self, *args, **kwargs):
        self.json_data = kwargs.pop("json_data", {"pub": "02" * 32})
        self.status = kwargs.pop("status", 200)
        self.raise_on_get = kwargs.pop("raise_on_get", False)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def get(self, url, **kwargs):
        if self.raise_on_get:
            raise OSError("unreachable")
        return _FakeResp(self.status, self.json_data)


def _build_app():
    store = Store(":memory:", Fernet.generate_key().decode())
    hub = Hub(time_zone="UTC")
    hub.store = store
    runtime = Runtime(hub, store)
    auth = Auth(store, SECRET)
    app = build_app(runtime, auth)
    return app, runtime, hub, store


@contextlib.contextmanager
def _connect_kiosk(client, node="jarvis-show", name="Jarvis Show", area="kitchen",
                   sendspin_client_id="sendspin-jarvis-show", token=SECRET):
    with client.websocket_connect(f"/hub/kiosk/ws?token={token}") as ws:
        ws.send_json({
            "type": "hello", "node": node, "name": name, "area": area,
            "sendspin_client_id": sendspin_client_id,
            "capabilities": ["wake", "timers", "announce", "drop_in", "video_call"],
        })
        msg = ws.receive_json()
        assert msg["type"] == "hello_ack", msg
        yield ws


def _call(hub, domain, service, data):
    return asyncio.run(hub.call_service(domain, service, data))


def _devices(client):
    return client.get("/hub/kiosk/devices", headers={"X-Internal-Secret": SECRET}).json()


def test_hello_registers_device_and_entities():
    app, _runtime, hub, _store = _build_app()
    with TestClient(app) as client, _connect_kiosk(client):
        devices = _devices(client)
        assert len(devices) == 1
        d = devices[0]
        assert d["node"] == "jarvis-show"
        assert d["name"] == "Jarvis Show"
        assert d["area"] == "kitchen"
        assert d["connected"] is True
        assert d["assist_state"] == "idle"
        assert d["dnd"] is False
        assert d["muted"] is False
        assert d["drop_in_state"] == "idle"
        assert d["drop_in_with"] is None
        assert d["sendspin_client_id"] == "sendspin-jarvis-show"
        assert d["device_id"]
        ids = {e.split(".", 1)[0] for e in d["entity_ids"]}
        assert ids == {"assist_satellite", "switch", "sensor", "button"}
        dev = hub.devices[d["device_id"]]
        assert dev.manufacturer == "Jarvis"
        assert dev.model == "Jarvis Android Kiosk"
        assert ["jarvis_kiosk", "jarvis-show"] in dev.identifiers
        assert dev.area_id == "kitchen"


def test_hello_reconnect_is_idempotent():
    app, _runtime, hub, _store = _build_app()
    with TestClient(app) as client:
        with _connect_kiosk(client, node="jarvis-show"):
            dev_id_1 = _devices(client)[0]["device_id"]
        with _connect_kiosk(client, node="jarvis-show"):
            devices = _devices(client)
            assert len(devices) == 1
            assert devices[0]["device_id"] == dev_id_1
            assert devices[0]["connected"] is True
    assert hub.devices[dev_id_1].manufacturer == "Jarvis"
    st = hub.states.get("assist_satellite.jarvis_show")
    assert st is not None and st.state == "unavailable"


def test_assist_satellite_services_drive_the_kiosk():
    app, _runtime, hub, _store = _build_app()
    with TestClient(app) as client, _connect_kiosk(client, node="jarvis-show") as ws:
        entity = "assist_satellite.jarvis_show"
        _call(hub, "assist_satellite", "announce", {
            "entity_id": entity, "message": "Dinner is ready", "media_id": "m1", "preannounce": True,
        })
        assert ws.receive_json() == {
            "type": "announce", "message": "Dinner is ready", "media_id": "m1", "preannounce": True,
        }

        _call(hub, "assist_satellite", "start_conversation", {
            "entity_id": entity, "start_message": "What's the weather", "preannounce": False,
        })
        assert ws.receive_json() == {
            "type": "start_conversation", "start_message": "What's the weather", "preannounce": False,
        }

        _call(hub, "assist_satellite", "timer_event", {
            "entity_id": entity, "event": "started", "timer_id": "t1", "name": "Pasta",
            "total_seconds": 600, "seconds_left": 600, "is_active": True,
        })
        msg = ws.receive_json()
        assert msg["type"] == "timer_event"
        assert msg["event"] == "started" and msg["timer_id"] == "t1"
        assert msg["is_active"] is True


def test_switch_dnd_and_mute_drive_the_kiosk():
    app, _runtime, hub, _store = _build_app()
    with TestClient(app) as client, _connect_kiosk(client, node="jarvis-show") as ws:
        _call(hub, "switch", "turn_on", {"entity_id": "switch.jarvis_show_do_not_disturb"})
        assert ws.receive_json() == {"type": "set_dnd", "enabled": True}

        _call(hub, "switch", "turn_off", {"entity_id": "switch.jarvis_show_do_not_disturb"})
        assert ws.receive_json() == {"type": "set_dnd", "enabled": False}

        _call(hub, "switch", "turn_on", {"entity_id": "switch.jarvis_show_mute"})
        assert ws.receive_json() == {"type": "set_mute", "muted": True}

        _call(hub, "switch", "turn_off", {"entity_id": "switch.jarvis_show_mute"})
        assert ws.receive_json() == {"type": "set_mute", "muted": False}


def test_button_end_drop_in_drive_the_kiosk():
    app, _runtime, hub, _store = _build_app()
    with TestClient(app) as client, _connect_kiosk(client, node="jarvis-show") as ws:
        _call(hub, "button", "press", {"entity_id": "button.jarvis_show_end_drop_in"})
        assert ws.receive_json() == {"type": "end_drop_in"}


def test_jarvis_kiosk_drop_in_forwards_to_source_kiosk():
    app, _runtime, hub, _store = _build_app()
    from services.homehub.core import ServiceCall

    with TestClient(app) as client, _connect_kiosk(client, node="jarvis-show") as ws:
        handler = hub.services[("jarvis_kiosk", "drop_in")]
        asyncio.run(handler(hub, ServiceCall("jarvis_kiosk", "drop_in", {
            "source": "jarvis-show", "target": "kitchen-echo", "target_kind": "echo", "room": "kitchen",
        }, [])))
        assert ws.receive_json() == {
            "type": "start_drop_in", "target": "kitchen-echo", "target_kind": "echo", "room": "kitchen",
        }


def test_timer_stop_all_and_duck_relay_between_kiosks():
    app, _runtime, _hub, _store = _build_app()
    with (TestClient(app) as client,
          _connect_kiosk(client, node="jarvis-show-1", name="Jarvis Show 1", area="kitchen") as ws1,
          _connect_kiosk(client, node="jarvis-show-2", name="Jarvis Show 2", area="den") as ws2):
        ws1.send_json({"type": "timer_stop_all"})
        assert ws2.receive_json() == {"type": "timer_stop_all", "from": "jarvis-show-1"}

        ws1.send_json({"type": "duck", "active": True})
        assert ws2.receive_json() == {"type": "duck", "active": True, "from": "jarvis-show-1"}

        ws2.send_json({"type": "duck", "active": False})
        assert ws1.receive_json() == {"type": "duck", "active": False, "from": "jarvis-show-2"}

        ws1.send_json({"type": "ping"})
        assert ws1.receive_json() == {"type": "pong"}


def test_state_updates_mirror_onto_entities():
    app, _runtime, _hub, _store = _build_app()
    with TestClient(app) as client, _connect_kiosk(client, node="jarvis-show") as ws:
        ws.send_json({
            "type": "state", "assist_state": "speaking", "dnd": True, "muted": False,
            "drop_in_state": "ringing", "drop_in_with": "jarvis-show-2",
        })
        devices = _devices(client)
        d = devices[0]
        assert d["assist_state"] == "speaking"
        assert d["dnd"] is True
        assert d["muted"] is False
        assert d["drop_in_state"] == "ringing"
        assert d["drop_in_with"] == "jarvis-show-2"


def test_sendspin_player_joins_kiosk_device():
    app, _runtime, hub, _store = _build_app()
    ent = EntityEntry(
        entity_id="media_player.sendspin_jarvis_show", platform="music_assistant",
        unique_id="sendspin-jarvis-show", config_entry_id="jarvis_kiosk_hub", name="Jarvis Show")
    hub.entities["media_player.sendspin_jarvis_show"] = ent
    with TestClient(app) as client, _connect_kiosk(client, node="jarvis-show",
                                                   sendspin_client_id="sendspin-jarvis-show"):
        dev = hub.devices[_devices(client)[0]["device_id"]]
        assert hub.entities["media_player.sendspin_jarvis_show"].device_id == dev.id


def test_echo_dropin_bridge_auto_registers_hassmic_peer_from_hello(monkeypatch):
    """Discovering a hassmic Echo registers it into EchoDropInBridge with pub[:8] from /api/hello."""
    store = Store(":memory:", Fernet.generate_key().decode())
    hub = Hub(time_zone="UTC")
    hub.store = store
    bridge = EchoDropInBridge()
    hub.echo_dropin_bridge = bridge
    _runtime = Runtime(hub, store)

    entry = ConfigEntry(entry_id="e1", domain="esphome", title="Echo Dot 3",
                        data={"host": "192.168.2.165", "device_name": "echo-dot-3-1a5cba"})
    with patch("services.homehub.voice_pipeline.SatelliteVoice"), \
         patch("services.homehub.esphome_restarts.RestartMonitor"):
        driver = ESPHomeDriver(hub, entry)

    monkeypatch.setattr("aiohttp.ClientSession", lambda *a, **k: _FakeSession(json_data={"pub": "02" * 32}))
    asyncio.run(driver._register_drop_in_peer("echo-dot-3-1a5cba", "192.168.2.165", "02:00:00:00:3E:F8"))

    peer = bridge.get_peer("echo-dot-3-1a5cba")
    assert peer.ip == "192.168.2.165"
    assert peer.port == DROPIN_PORT
    assert peer.peer_id == bytes.fromhex("02" * 32)[:8]


def test_echo_dropin_bridge_auto_registers_hassmic_peer_sha256_fallback(monkeypatch):
    """Unreachable /api/hello falls back to sha256(mac)[:8]."""
    store = Store(":memory:", Fernet.generate_key().decode())
    hub = Hub(time_zone="UTC")
    hub.store = store
    bridge = EchoDropInBridge()
    hub.echo_dropin_bridge = bridge
    _runtime = Runtime(hub, store)

    entry = ConfigEntry(entry_id="e2", domain="esphome", title="Echo Dot 3",
                        data={"host": "192.168.2.166", "device_name": "echo-dot-3-1a5cba"})
    with patch("services.homehub.voice_pipeline.SatelliteVoice"), \
         patch("services.homehub.esphome_restarts.RestartMonitor"):
        driver = ESPHomeDriver(hub, entry)

    monkeypatch.setattr("aiohttp.ClientSession", lambda *a, **k: _FakeSession(raise_on_get=True))
    asyncio.run(driver._register_drop_in_peer("echo-dot-3-1a5cba", "192.168.2.166", "02:00:00:00:3E:F8"))

    peer = bridge.get_peer("echo-dot-3-1a5cba")
    expected = hashlib.sha256(b"02:00:00:00:3E:F8").digest()[:8]
    assert peer.peer_id == expected
    assert peer.ip == "192.168.2.166"
