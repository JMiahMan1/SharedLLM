"""Service logins (long-lived tokens) and linking Music Assistant's HA plugin to the hub."""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from services.homehub.auth import Auth
from services.homehub.core import ConfigEntry, Hub
from services.homehub.ha_auth import HAAuth
from services.homehub.runtime import Runtime
from services.homehub.service_logins_api import (
    MA_CLIENT,
    MA_USER,
    default_hub_url,
    link_music_assistant,
)
from services.homehub.store import Store


@pytest.fixture
def parts(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    auth = Auth(store, "internal")
    return store, auth, HAAuth(store, auth)


def test_a_service_login_is_its_own_non_admin_user_and_revocable(parts):
    _store, auth, ha = parts
    uid = ha.ensure_service_user("Music Assistant")
    assert ha.ensure_service_user("Music Assistant") == uid  # created once
    token = ha.create_long_lived_token(uid, "ma")
    p = auth.authenticate(token)
    assert p is not None and p.user_id == uid and p.is_admin is False
    assert ha.revoke_long_lived(uid, "ma") == 1
    assert auth.authenticate(token) is None  # revoked at once, not after a cache minute


class FakeMA:
    def __init__(self, errors=None, providers=None):
        self.entry = ConfigEntry("ma", "music_assistant")
        self.calls = []
        self.errors = errors or {}
        self.providers = providers if providers is not None else [
            {"domain": "spotify", "instance_id": "spotify--1"}, {"domain": "hass", "instance_id": "hass--x"}]

    async def command(self, command, **args):
        self.calls.append((command, args))
        if command == "config/providers":
            return self.providers
        if command == "config/providers/reconfigure":
            return {"flow_id": "f1", "type": "form", "errors": {}}
        if command == "config/flows/submit":
            return {"flow_id": "f1", "type": "form" if self.errors else "finish", "errors": self.errors}
        return None


async def test_link_gives_music_assistant_a_fresh_login_and_the_hub_url(parts):
    store, auth, ha = parts
    hub = Hub()
    runtime = Runtime(hub, store)
    ma = FakeMA()
    hub.drivers["ma"] = ma
    first = await link_music_assistant(runtime, ha, "http://127.0.0.1:8123")
    submit = next(a for c, a in ma.calls if c == "config/flows/submit")
    token1 = submit["values"]["token"]
    assert submit["values"]["url"] == "http://127.0.0.1:8123" and first["instance_id"] == "hass--x"
    assert auth.authenticate(token1).is_admin is False
    await link_music_assistant(runtime, ha, "http://127.0.0.1:8123")  # linking again replaces the login
    tokens = [a["values"]["token"] for c, a in ma.calls if c == "config/flows/submit"]
    auth._cache.clear()
    assert auth.authenticate(tokens[0]) is None and auth.authenticate(tokens[1]) is not None
    users = [u for u in store.get_kv("users", []) if u.get("service")]
    assert [u["name"] for u in users] == [MA_USER]
    assert MA_CLIENT


async def test_a_refused_link_revokes_the_login_and_aborts_the_flow(parts):
    store, auth, ha = parts
    hub = Hub()
    ma = FakeMA(errors={"base": "cannot_connect"})
    hub.drivers["ma"] = ma
    with pytest.raises(HTTPException) as err:
        await link_music_assistant(Runtime(hub, store), ha, "http://127.0.0.1:8123")
    assert err.value.status_code == 502
    token = next(a for c, a in ma.calls if c == "config/flows/submit")["values"]["token"]
    assert auth.authenticate(token) is None
    assert ("config/flows/abort", {"flow_id": "f1"}) in ma.calls


async def test_link_uses_the_drivers_live_connection(parts):
    """The real driver keeps its MA connection in ``conn``; the link must talk through it."""
    store, _auth, ha = parts
    hub = Hub()

    class Driver:
        entry = ConfigEntry("ma", "music_assistant")
        conn = FakeMA()

    hub.drivers["ma"] = Driver()
    out = await link_music_assistant(Runtime(hub, store), ha, "http://127.0.0.1:8123")
    assert out["instance_id"] == "hass--x" and Driver.conn.calls


async def test_link_needs_music_assistant_connected(parts):
    store, _auth, ha = parts
    with pytest.raises(HTTPException) as err:
        await link_music_assistant(Runtime(Hub(), store), ha, "http://127.0.0.1:8123")
    assert err.value.status_code == 503


def test_the_hub_address_prefers_one_other_machines_can_reach(monkeypatch):
    """HOMEHUB_EXTERNAL_URL first, then the execution host; loopback only as a last resort."""
    monkeypatch.setenv("HOMEHUB_EXTERNAL_URL", "http://hub.example.lan:8123/")
    for name in ("EXECUTION_EXTERNAL_HOST", "HOMEHUB_LOCAL_URL"):
        monkeypatch.delenv(name, raising=False)
    assert default_hub_url() == "http://hub.example.lan:8123"
    monkeypatch.delenv("HOMEHUB_EXTERNAL_URL", raising=False)
    monkeypatch.setenv("EXECUTION_EXTERNAL_HOST", "192.0.2.10")
    assert default_hub_url() == "http://192.0.2.10:8123"
    monkeypatch.delenv("EXECUTION_EXTERNAL_HOST", raising=False)
    monkeypatch.setenv("HOMEHUB_LOCAL_URL", "http://127.0.0.1:8123")
    assert default_hub_url() == "http://127.0.0.1:8123"


async def test_a_loopback_address_warns_and_points_at_local_passwords(parts, caplog):
    """A loopback hub URL works server-to-server but not as a browser sign-in origin."""
    import logging

    store, _auth, ha = parts
    hub = Hub()
    hub.drivers["ma"] = FakeMA()
    with caplog.at_level(logging.WARNING, logger="homehub.service_logins"):
        out = await link_music_assistant(Runtime(hub, store), ha, "http://127.0.0.1:8123")
    assert "browser_signin" in out and "passwords" in out["browser_signin"]
    assert any("loopback" in record.getMessage() for record in caplog.records)
    assert "token" not in out  # the login itself is never in the answer
    out = await link_music_assistant(Runtime(hub, store), ha, "http://192.0.2.10:8123")
    assert "browser_signin" not in out


def test_ha_ws_commands_music_assistant_asks_for(tmp_path):
    from fastapi.testclient import TestClient

    from services.homehub.api import build_app
    from services.homehub.core import Area, EntityEntry

    store = Store(str(tmp_path / "h.db"), Fernet.generate_key().decode())
    store.set_kv("persons", [{"id": "p1", "name": "Pat", "user_id": "u1", "device_trackers": ["device_tracker.p"]}])
    store.set_kv("users", [{"id": "u1", "name": "Pat", "is_active": True, "group_ids": []}])
    hub = Hub()
    hub.areas["office"] = Area("office", "Office")
    hub.entities["light.desk"] = EntityEntry("light.desk", "wiz", "x", area_id="office", entity_category=None)
    with TestClient(build_app(Runtime(hub, store), Auth(store, "s"))) as client, \
            client.websocket_connect("/api/websocket") as ws:
        ws.receive_json()
        ws.send_json({"type": "auth", "access_token": "s"})
        ws.receive_json()
        ws.send_json({"id": 99, "type": "config/entity_registry/get_entries",
                      "entity_ids": ["light.desk", "light.gone"]})
        got = ws.receive_json()["result"]
        assert got["light.gone"] is None and got["light.desk"]["entity_id"] == "light.desk"
        for i, cmd in enumerate(["person/list", "network/url", "config/entity_registry/list_for_display",
                                 "config/auth/list"], start=1):
            ws.send_json({"id": i, "type": cmd})
            r = ws.receive_json()
            assert r["success"], (cmd, r)
            if cmd == "person/list":
                assert r["result"]["storage"][0]["device_trackers"] == ["device_tracker.p"]
            if cmd == "config/entity_registry/list_for_display":
                assert r["result"]["entities"][0] == {"ei": "light.desk", "pl": "wiz", "ai": "office"}
            if cmd == "config/auth/list":
                assert "credentials" in r["result"][0] and r["result"][0]["credentials"] == []


# -- Music Assistant link status (docs/UNIFIED_LOGIN.md: linked means pointed AT this hub) --------

def _clear_hub_env(monkeypatch):
    """The address must come only from what a test pins: the root conftest sets
    EXECUTION_EXTERNAL_HOST=localhost for every test, and a leftover value here
    would make the expected address disagree with the route's."""
    for name in ("HOMEHUB_EXTERNAL_URL", "EXECUTION_EXTERNAL_HOST", "HOMEHUB_LOCAL_URL", "HOMEHUB_PORT"):
        monkeypatch.delenv(name, raising=False)


def _link_status(tmp_path, monkeypatch, *, providers=None, with_driver=True, hub_env=None,
                 sso_factory=None):
    """GET /hub/music_assistant/link_ha/status through the real router, as the internal caller."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from services.homehub.service_logins_api import build_router

    _clear_hub_env(monkeypatch)
    for name, value in (hub_env or {}).items():
        monkeypatch.setenv(name, value)
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    auth = Auth(store, "internal")
    hub = Hub()
    if with_driver:
        hub.drivers["ma"] = FakeMA(providers=providers if providers is not None else [])
    runtime = Runtime(hub, store)
    if sso_factory is not None:
        runtime.ha_sso = sso_factory(store, auth)
    app = FastAPI()
    app.include_router(build_router(runtime, auth))
    with TestClient(app) as client:
        return client.get("/hub/music_assistant/link_ha/status",
                          headers={"x-internal-secret": "internal"}).json()


def test_link_status_counts_only_a_plugin_pointed_at_this_hub(tmp_path, monkeypatch):
    _clear_hub_env(monkeypatch)
    hub_url = default_hub_url()  # the loopback default with no environment set
    out = _link_status(tmp_path, monkeypatch,
                       providers=[{"domain": "hass", "instance_id": "hass--x", "url": hub_url}])
    assert out["connected"] is True
    assert out["hub_url"] == hub_url
    # The same origin spelled differently (default port elided) still counts.
    out = _link_status(tmp_path, monkeypatch,
                       hub_env={"HOMEHUB_EXTERNAL_URL": "https://hub.example.lan:443"},
                       providers=[{"domain": "hass", "instance_id": "hass--x",
                                   "url": "https://hub.example.lan"}])
    assert out["connected"] is True and out["hub_url"] == "https://hub.example.lan:443"


def test_link_status_a_plugin_pointed_elsewhere_is_not_linked(tmp_path, monkeypatch):
    # Pointed at another Home Assistant (the direct-HA case) is NOT a hub link.
    out = _link_status(tmp_path, monkeypatch,
                       providers=[{"domain": "hass", "instance_id": "hass--x",
                                   "url": "http://192.0.2.20:8123"}])
    assert out["connected"] is False
    # A plugin whose URL cannot be discovered cannot be proved linked, so it is not.
    out = _link_status(tmp_path, monkeypatch,
                       providers=[{"domain": "hass", "instance_id": "hass--x"}])
    assert out["connected"] is False
    # Another domain never counts, however it is pointed.
    out = _link_status(tmp_path, monkeypatch,
                       providers=[{"domain": "spotify", "instance_id": "s--1",
                                   "url": default_hub_url()}])
    assert out["connected"] is False


def test_link_status_without_music_assistant_is_not_linked(tmp_path, monkeypatch):
    out = _link_status(tmp_path, monkeypatch, with_driver=False)
    assert out["connected"] is False


def test_link_status_says_why_jarvis_sign_in_is_off(tmp_path, monkeypatch):
    """A sign-in leg that cannot run says which setting is missing (never silently off)."""
    from services.homehub.ha_auth import HAAuth
    from services.homehub.ha_auth_sso import SSOManager

    def make_sso(store, auth):
        return SSOManager(HAAuth(store, auth), None, "http://identity.test:8001", "",
                          "http://homehub.test:8123")

    out = _link_status(tmp_path, monkeypatch, sso_factory=make_sso)
    assert out["sso_available"] is False
    assert "JARVIS_UI_URL" in out.get("sso_reason", "")


def test_link_status_carries_no_reason_when_sign_in_is_available(tmp_path, monkeypatch):
    from services.homehub.ha_auth import HAAuth
    from services.homehub.ha_auth_sso import SSOManager

    class _ActiveProviders:
        def is_active(self, kind):
            return True

    def make_sso(store, auth):
        return SSOManager(HAAuth(store, auth), _ActiveProviders(), "http://identity.test:8001",
                          "http://ui.test", "http://homehub.test:8123")

    out = _link_status(tmp_path, monkeypatch, sso_factory=make_sso)
    assert out["sso_available"] is True
    assert "sso_reason" not in out
