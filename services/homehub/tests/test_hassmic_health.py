"""hassmic health and diagnostics: the per-Echo snapshot, its severity rules, and the admin notice.

The driver is a stand-in for ``ESPHomeDriver`` and the manager for ``HassmicManager``: only what the snapshot
reads is present, so a test never speaks to an Echo. Values are made up (an address in 192.168.10.0/24, a MAC
02:00:00:00:00:xx, project ``hassmic.echo-dot-assist``).
"""
from __future__ import annotations

import asyncio
import pathlib
import tempfile
from typing import Any

import pytest
from cryptography.fernet import Fernet

from services.homehub import hassmic_health
from services.homehub.core import DeviceEntry
from services.homehub.tests.conftest import make_hub

ENTRY_ID = "echo-entry"
DEVICE_ID = "dev-echo"
HOST = "192.168.10.21"


class FakeEntry:
    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self.entry_id = ENTRY_ID
        #: Named explicitly: an unset option means HomeHub's built-in wanted models, which a stand-in Echo lacks.
        self.options: dict[str, Any] = {"echo_wake_models": ["hey_jarvis"], **(options or {})}


class FakeEntity:
    def __init__(self, entity_id: str, unique_id: str) -> None:
        self.entity_id = entity_id
        self.unique_id = unique_id


class FakeInfo:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


class FakeManager:
    """Only what ``hassmic_health`` reads from ``HassmicManager``."""

    def __init__(self, driver: FakeDriver) -> None:
        self.driver = driver
        self.engine: str | None = "microwakeword"
        self.online_updates: str | None = "release"
        self.in_network = True
        self.logged_in = True
        self.reason: str | None = None
        self.models_reason: str | None = None
        self.sensitivity_reason: str | None = None
        self.web_url = f"http://{HOST}:28931"
        self.mic = FakeInfo(dead=False, since=None, rebooted_at=None, notified=False)
        self.mww: dict[str, Any] = {"models": [{"id": "hey_jarvis", "name": "Hey Jarvis"}], "active": "hey_jarvis"}
        self._levels = {"standard": "Standard"}
        self._entities = {
            "hassmic_microphone": FakeEntity("binary_sensor.echo_microphone", "AABB-hassmic_microphone"),
            "hassmic_wake_detections": FakeEntity("sensor.echo_detections", "AABB-hassmic_wake_detections"),
        }

    def _entity(self, key: str) -> FakeEntity | None:
        return self._entities.get(key)

    def _sensitivity_level(self) -> str | None:
        return self.driver.entry.options.get("echo_wake_sensitivity")

    def installed_models(self) -> list[str]:
        return sorted(str(m["id"]) for m in self.mww.get("models") or [])


class FakeRestarts:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.lines: list[list[str]] = []
        self.connected = True
        self.current: dict[str, Any] = {"uptime": 3600.0}
        self.guidance: dict[str, Any] | None = None

    def public(self, *, lines: int = 50) -> dict[str, Any]:
        return {"connected": self.connected, "events": list(self.events), "current": dict(self.current),
                "counts_24h": {"restart": len(self.events), "drop": 0, "unknown": 0},
                "guidance": self.guidance,
                "recent_lines": [list(x) for x in self.lines[-lines:]] if lines else []}


class FakeDriver:
    def __init__(self, hub: Any) -> None:
        self.hub = hub
        self.entry = FakeEntry()
        self.device_name = "echo-kitchen"
        self.host = HOST
        self.port = 6053
        self._connected = True
        self._device_info = FakeInfo(esphome_version="2026.11.1", project_name="hassmic.echo-dot-assist",
                                     name="echo-kitchen")
        self.restarts = FakeRestarts()
        self.entities: list[Any] = []
        self.hassmic = FakeManager(self)
        self.update_entity_id = "update.echo_firmware"

    @property
    def connected(self) -> bool:
        return self._connected


def _hub_with_echo(**manager_kw: Any) -> tuple[Any, Any, FakeDriver, Any]:
    hub, _entry = make_hub("esphome", data={"host": HOST}, entities=[], entry_id=ENTRY_ID)
    hub.devices[DEVICE_ID] = DeviceEntry(id=DEVICE_ID, name="Echo Kitchen", config_entries=[ENTRY_ID])
    driver = FakeDriver(hub)
    for key, value in manager_kw.items():
        setattr(driver.hassmic, key, value)
    hub.drivers[ENTRY_ID] = driver
    hub.states.set("binary_sensor.echo_microphone", "off", {})
    hub.states.set("sensor.echo_detections", "0", {"detections": []})
    return hub, hub.devices[DEVICE_ID], driver, driver.hassmic


def _snapshot(hub: Any, device: Any) -> dict[str, Any]:
    snap = hassmic_health.snapshot(hub, device)
    assert snap is not None
    return snap


# -- the snapshot ----------------------------------------------------------------------------------------------

def test_a_healthy_echo_is_ok_and_names_what_it_runs():
    hub, device, _driver, _mgr = _hub_with_echo()
    snap = _snapshot(hub, device)
    assert snap["severity"] == "ok"
    assert snap["reasons"] == []
    assert snap["device_id"] == DEVICE_ID and snap["entry_id"] == ENTRY_ID
    assert snap["reachable"] is True
    assert snap["firmware"]["version"] == "2026.11.1"
    assert snap["wake"]["engine"] == "microwakeword"
    assert snap["wake"]["engine_label"] == "microWakeWord"
    assert snap["wake"]["installed_models"] == ["hey_jarvis"]
    assert snap["arbitration"] == {"in_network": True, "logged_in": True}
    assert snap["microphone"]["state"] == "off"
    assert snap["network"]["host"] == HOST
    assert snap["errors"] == []
    assert snap["checked_at"].endswith("Z")


def test_the_configured_wake_models_are_reported_missing_when_not_installed():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.entry.options["echo_wake_models"] = ["hey_jarvis", "okay_nabu"]
    snap = _snapshot(hub, device)
    assert snap["wake"]["wanted_models"] == ["hey_jarvis", "okay_nabu"]
    assert snap["wake"]["missing_models"] == ["okay_nabu"]
    assert snap["severity"] == "degraded"
    assert any("okay_nabu" in r for r in snap["reasons"])


def test_the_sensitivity_level_comes_from_the_entry_option():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.entry.options["echo_wake_sensitivity"] = "most"
    snap = _snapshot(hub, device)
    assert snap["wake"]["sensitivity"] == "most"
    assert snap["wake"]["sensitivity_label"] == "Most sensitive"
    assert snap["severity"] == "ok"


# -- degraded and offline -------------------------------------------------------------------------------------

def test_an_unreachable_echo_is_offline_with_its_reason():
    hub, device, driver, mgr = _hub_with_echo()
    driver._connected = False
    mgr.reason = "no arbitration beacon from echo-kitchen on UDP 2106"
    snap = _snapshot(hub, device)
    assert snap["severity"] == "offline"
    assert snap["reachable"] is False
    assert any("not connected" in r.lower() for r in snap["reasons"])
    assert mgr.reason in snap["reasons"]
    assert snap["errors"][0]["source"] == "hassmic"


def test_no_network_key_and_no_login_are_degraded_with_their_reasons():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.in_network = False
    mgr.logged_in = False
    mgr.reason = "the Echo did not join HomeHub's Echo network after it was handed the key"
    snap = _snapshot(hub, device)
    assert snap["severity"] == "degraded"
    joined = " ".join(snap["reasons"])
    assert "arbitration network key" in joined or mgr.reason in joined
    assert "settings API" in joined
    assert snap["arbitration"] == {"in_network": False, "logged_in": False}


def test_a_manager_reason_is_not_repeated_when_it_is_also_the_network_failure():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.in_network = False
    mgr.reason = "the Echo did not join HomeHub's Echo network after it was handed the key"
    snap = _snapshot(hub, device)
    assert snap["severity"] == "degraded"
    assert snap["reasons"].count(mgr.reason) == 1
    assert sum(1 for r in snap["reasons"] if mgr.reason in r) == 1


def test_a_manager_reason_shared_with_the_microphone_is_not_repeated():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.reason = "the Echo's processed microphone stream delivers nothing"
    mgr.mic = type("Mic", (), {"dead": True, "since": 1000.0, "rebooted_at": None, "notified": False})()
    hub.states.set("binary_sensor.echo_microphone", "on", {"reason": mgr.reason})
    snap = _snapshot(hub, device)
    assert snap["severity"] == "degraded"
    assert sum(1 for r in snap["reasons"] if mgr.reason in r) == 1


def test_a_manager_reason_shared_with_the_wake_models_is_not_repeated():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.reason = "the Echo did not report its wake word engine"
    mgr.models_reason = mgr.reason
    snap = _snapshot(hub, device)
    assert snap["severity"] == "degraded"
    assert sum(1 for r in snap["reasons"] if mgr.reason in r) == 1


def test_a_dead_microphone_is_degraded_and_carries_its_reason_and_reboot():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.mic = type("Mic", (), {"dead": True, "since": 1000.0, "rebooted_at": 1000.0, "notified": True})()
    hub.states.set("binary_sensor.echo_microphone", "on",
                   {"reason": "the Echo's processed microphone stream delivers nothing",
                    "last_automatic_reboot": "2026-01-01T00:00:00Z"})
    snap = _snapshot(hub, device)
    assert snap["severity"] == "degraded"
    assert snap["microphone"]["state"] == "on"
    assert "delivers nothing" in (snap["microphone"]["reason"] or "")
    assert snap["microphone"]["dead_since"] == "1970-01-01T00:16:40Z"
    assert snap["microphone"]["last_automatic_reboot"] == "2026-01-01T00:00:00Z"
    assert any("delivers nothing" in e["text"] for e in snap["errors"])


def test_a_partly_loaded_echo_never_raises_and_is_unknown():
    """Connected, but the settings API was never reached: no engine, no microphone reading."""
    hub, device, driver, mgr = _hub_with_echo()
    mgr.engine = None
    mgr.logged_in = False
    mgr.in_network = True
    driver.hassmic.mic = type("Mic", (), {"dead": False, "since": None, "rebooted_at": None, "notified": False})()
    hub.states._states.pop("binary_sensor.echo_microphone", None)
    hub.states._states.pop("sensor.echo_detections", None)
    snap = _snapshot(hub, device)
    assert snap["severity"] in ("degraded", "unknown")
    assert snap["microphone"]["state"] is None
    assert snap["wake"]["last_detection"] is None


def test_an_echo_whose_manager_was_never_made_is_not_supported():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.hassmic = None
    hub.states.set("binary_sensor.echo_microphone", "off", {})
    assert hassmic_health.snapshot(hub, device) is None


def test_a_device_no_esphome_driver_serves_is_not_supported():
    hub, _device, _driver, _mgr = _hub_with_echo()
    other = DeviceEntry(id="dev-other", name="Other", config_entries=[])
    assert hassmic_health.snapshot(hub, other) is None


# -- secrets and bounded errors -------------------------------------------------------------------------------

@pytest.mark.parametrize("secret", [
    "the key: 0f1e2d3c4b5a6978",
    "noise_psk=d7a8b9c0d1e2f3a4",
    "token: abcdef0123456789",
])
def test_a_reason_never_carries_a_secret_through(secret):
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.in_network = False
    mgr.reason = f"its beacon does not verify ({secret})"
    snap = _snapshot(hub, device)
    text = json_of(snap)
    assert "0f1e2d3c4b5a6978" not in text and "d7a8b9c0d1e2f3a4" not in text and "abcdef0123456789" not in text
    assert "[hidden]" in text


def test_a_url_with_a_password_keeps_only_its_user():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.in_network = False
    mgr.reason = "it answered at http://admin:hunter2@192.168.10.21:28931/api/state"
    snap = _snapshot(hub, device)
    text = json_of(snap)
    assert "hunter2" not in text
    assert "admin@192.168.10.21" in text


def test_the_error_list_is_bounded_and_newest_first():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.restarts.lines = [
        [f"t{i}", "warning" if i % 2 else "info", f"line {i}"] for i in range(40)
    ] + [["t99", "error", "the wifi driver reset"]]
    snap = _snapshot(hub, device)
    errors = snap["errors"]
    assert len(errors) <= hassmic_health.MAX_ERRORS
    assert errors[0]["text"] == "the wifi driver reset"
    assert [e["source"] for e in errors[1:]] and all(e["source"] in ("warning", "error", "critical")
                                                     for e in errors[1:])


def test_a_long_error_line_is_cut():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.restarts.lines = [["t", "error", "x" * 900]]
    snap = _snapshot(hub, device)
    assert len(snap["errors"][0]["text"]) <= hassmic_health.ERROR_CHARS_MAX


# -- restarts and firmware ------------------------------------------------------------------------------------

def test_the_newest_restart_and_its_cause_are_shown():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.restarts.events = [{"at": "2026-01-01T12:00:00Z", "kind": "restart", "summary": "Restarted (SW reset)",
                               "cause": "Reset reason: SW reset", "reset_reason": "SW reset", "downtime_s": 12}]
    snap = _snapshot(hub, device)
    assert snap["restarts"]["supported"] is True
    assert snap["restarts"]["last"]["kind"] == "restart"
    assert snap["restarts"]["reset_reason"] == "SW reset"
    assert snap["restarts"]["counts_24h"]["restart"] == 1
    assert any("SW reset" in e["text"] for e in snap["errors"])


def test_the_offered_firmware_version_comes_from_the_update_entity():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.entities = [FakeInfo(domain="update", entity_id=driver.update_entity_id)]
    hub.states.set(driver.update_entity_id, "on", {"installed_version": "2026.11.1", "latest_version": "2026.12.0"})
    snap = _snapshot(hub, device)
    assert snap["online_updates"] == {"available": True, "installed_version": "2026.11.1",
                                     "latest_version": "2026.12.0"}


def test_a_monitor_that_cannot_answer_does_not_break_the_snapshot():
    hub, device, driver, _mgr = _hub_with_echo()

    def boom(**kw: Any) -> dict[str, Any]:
        raise RuntimeError("no store")

    driver.restarts.public = boom
    snap = _snapshot(hub, device)
    assert snap["restarts"]["supported"] is True
    assert snap["restarts"]["last"] is None


# -- the list -------------------------------------------------------------------------------------------------

def test_the_list_has_an_echo_per_device_and_skips_the_others():
    hub, _device, _driver, _mgr = _hub_with_echo()
    hub.devices["dev-plain"] = DeviceEntry(id="dev-plain", name="A lamp", config_entries=[])
    out = hassmic_health.list_snapshots(hub)
    ids = [d["device_id"] for d in out["devices"]]
    # dev1 is the fixture hub's own device on the same entry, so it sees the Echo too; a lamp without a
    # driver does not.
    assert DEVICE_ID in ids and "dev1" in ids
    assert "dev-plain" not in ids
    assert out["checked_at"].endswith("Z")


# -- notices --------------------------------------------------------------------------------------------------

class FakeStore:
    def __init__(self) -> None:
        self._kv: dict[str, Any] = {}

    def get_kv(self, key: str, default: Any = None) -> Any:
        return self._kv.get(key, default)

    def set_kv(self, key: str, value: Any) -> None:
        self._kv[key] = value

    def kv(self, key: str) -> dict[str, Any]:
        return dict(self._kv.get(key) or {})


@pytest.mark.asyncio
async def test_a_degraded_echo_notifies_once_per_episode():
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    mgr.in_network = False
    snap = _snapshot(hub, device)
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    # First degraded observation starts the grace window.
    assert await hassmic_health.maybe_notify(hub, snap, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(
        hub, snap, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    assert len(sent) == 1
    assert sent[0]["tag"] == f"admin:hassmic-health:{ENTRY_ID}"
    assert "Echo Kitchen" in sent[0]["title"]
    assert "needs attention" not in sent[0]["title"].lower()
    # the same episode again: nothing
    assert await hassmic_health.maybe_notify(
        hub, snap, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 5) is False
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_an_ok_echo_clears_the_record_so_a_later_episode_notifies_again():
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    mgr.in_network = False
    bad = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(
        hub, bad, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    mgr.in_network = True
    good = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(
        hub, good, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 1) is False
    # Recovery clears active episode tracking. A cooldown marker may remain so a rapid flap-reconnect-flap
    # cannot spam, but it must not block a genuinely later episode past the cooldown.
    rec = (hub.store.get_kv("hassmic_health_notices") or {}).get(ENTRY_ID)
    assert rec is None or "episode" not in rec
    mgr.in_network = False
    later = _snapshot(hub, device)
    later_now = now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + hassmic_health.NOTICE_COOLDOWN_S + 10
    assert await hassmic_health.maybe_notify(hub, later, notifier=notifier, now=later_now) is False
    assert await hassmic_health.maybe_notify(
        hub, later, notifier=notifier, now=later_now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_a_flapping_echo_is_rate_limited():
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    mgr.in_network = False
    first = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, first, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(
        hub, first, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    # a different episode (a restart since) within the cooldown: still silent
    other = {**first, "restarts": {**first["restarts"], "last": {"at": "2026-01-02T00:00:00Z"}}}
    assert await hassmic_health.maybe_notify(
        hub, other, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 60) is False
    assert len(sent) == 1
    # after the cooldown: once more (grace already satisfied by the continuous degraded record)
    assert await hassmic_health.maybe_notify(
        hub, other, notifier=notifier,
        now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + hassmic_health.NOTICE_COOLDOWN_S + 1) is True
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_an_offline_echo_notifies_after_grace_and_an_ok_one_does_not():
    hub, device, driver, _mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    good = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, good, notifier=notifier, now=1000.0) is False
    driver._connected = False
    down = _snapshot(hub, device)
    # First sighting starts the grace window: no immediate notification for a brief blip.
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=1000.0) is False
    assert sent == []
    # Still offline past the grace period: notify once.
    assert await hassmic_health.maybe_notify(
        hub, down, notifier=notifier, now=1000.0 + hassmic_health.OFFLINE_NOTIFY_GRACE_S) is True
    assert len(sent) == 1
    assert sent[0]["priority"] == 3


@pytest.mark.asyncio
async def test_a_failed_notice_is_not_recorded_and_never_raises():
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    mgr.in_network = False
    snap = _snapshot(hub, device)

    async def notifier(payload: dict[str, Any]) -> None:
        raise RuntimeError("telemetry is down")

    now = 1000.0
    # The first degraded observation only opens the grace window: no notice yet.
    assert await hassmic_health.maybe_notify(hub, snap, notifier=notifier, now=now) is False
    # Past the grace period the notice is attempted, but the failing notifier is not recorded.
    assert await hassmic_health.maybe_notify(
        hub, snap, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is False
    doc = hub.store.kv(hassmic_health.NOTICE_KV_KEY) or {}
    for rec in doc.values():
        assert "episode" not in rec
        assert "at" not in rec


@pytest.mark.asyncio
async def test_a_hub_without_a_store_sends_nothing():
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = None
    mgr.in_network = False
    snap = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, snap) is False


# -- offline debounce / grace period --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_brief_offline_blip_does_not_notify():
    """A 2-second reconnect blip is not an episode: no notification, and the next blip starts fresh."""
    hub, device, driver, _mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    driver._connected = False
    down = _snapshot(hub, device)
    assert down["severity"] == "offline"  # live severity is still reported immediately

    # A 2-second reconnect blip: first sighting, then it comes back before the grace period.
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now + 2) is False
    driver._connected = True
    ok = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, ok, notifier=notifier, now=now + 2) is False
    assert sent == []
    # The record was only sub-grace tracking, so recovery cleared it completely.
    assert hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) == {}

    # A later blip is also silent (fresh grace window, no stale offline_since).
    driver._connected = False
    down2 = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 3600) is False
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 3602) is False
    assert sent == []


@pytest.mark.asyncio
async def test_sustained_offline_past_grace_notifies_once():
    """Continuous offline past the grace period notifies once, not on every poll."""
    hub, device, driver, _mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    driver._connected = False
    down = _snapshot(hub, device)
    assert down["severity"] == "offline"

    # Within the grace window: no notification.
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now + 30) is False
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now + 89) is False
    assert sent == []

    # Past the grace period: notify once.
    assert await hassmic_health.maybe_notify(
        hub, down, notifier=notifier, now=now + hassmic_health.OFFLINE_NOTIFY_GRACE_S) is True
    assert len(sent) == 1
    assert sent[0]["title"] == "Echo Kitchen: offline"

    # Still offline, same episode: no repeat.
    assert await hassmic_health.maybe_notify(
        hub, down, notifier=notifier, now=now + hassmic_health.OFFLINE_NOTIFY_GRACE_S + 5) is False
    assert await hassmic_health.maybe_notify(
        hub, down, notifier=notifier, now=now + hassmic_health.OFFLINE_NOTIFY_GRACE_S + 600) is False
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_offline_recovery_then_flap_is_protected_by_cooldown():
    """After a real offline notification, recovery clears tracking but cooldown blocks flap-reconnect-flap spam."""
    hub, device, driver, _mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    driver._connected = False
    down = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(
        hub, down, notifier=notifier, now=now + hassmic_health.OFFLINE_NOTIFY_GRACE_S) is True
    assert len(sent) == 1

    # Recovery: clears active episode tracking.
    driver._connected = True
    ok = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, ok, notifier=notifier, now=now + 120) is False
    rec = (hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) or {}).get(ENTRY_ID)
    assert rec is None or "episode" not in rec

    # Rapid flap: goes offline again and stays past grace, but still within cooldown -> no spam.
    driver._connected = False
    down2 = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 130) is False
    assert await hassmic_health.maybe_notify(
        hub, down2, notifier=notifier, now=now + 130 + hassmic_health.OFFLINE_NOTIFY_GRACE_S) is False
    assert len(sent) == 1

    # After the cooldown window, a sustained offline episode notifies again.
    assert await hassmic_health.maybe_notify(
        hub, down2, notifier=notifier,
        now=now + hassmic_health.NOTICE_COOLDOWN_S + hassmic_health.OFFLINE_NOTIFY_GRACE_S + 1) is True
    assert len(sent) == 2


# -- the admin API ---------------------------------------------------------------------------------------------

def _client(hub: Any) -> Any:
    from fastapi.testclient import TestClient

    from services.homehub.api import build_app
    from services.homehub.auth import Auth
    from services.homehub.runtime import Runtime
    from services.homehub.store import Store

    store = Store(str(pathlib.Path(tempfile.mkdtemp()) / "h.db"), Fernet.generate_key().decode())
    hub.store = store
    return TestClient(build_app(Runtime(hub, store), Auth(store, "secret")))


def test_the_health_routes_are_admin_only():
    hub, _device, _driver, _mgr = _hub_with_echo()
    client = _client(hub)
    for method, path in (("get", f"/hub/devices/{DEVICE_ID}/hassmic"),
                         ("get", "/hub/hassmic/health"),
                         ("post", f"/hub/devices/{DEVICE_ID}/hassmic/refresh")):
        r = getattr(client, method)(path)
        assert r.status_code in (401, 403), (method, path, r.status_code)


def test_the_health_route_answers_a_snapshot_and_404_for_an_unknown_device():
    hub, _device, _driver, _mgr = _hub_with_echo()
    client = _client(hub)
    headers = {"authorization": "Bearer secret"}
    r = client.get(f"/hub/devices/{DEVICE_ID}/hassmic", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["severity"] == "ok" and body["device_id"] == DEVICE_ID
    listed = client.get("/hub/hassmic/health", headers=headers)
    assert listed.status_code == 200
    assert DEVICE_ID in [d["device_id"] for d in listed.json()["devices"]]
    assert client.get("/hub/devices/nope/hassmic", headers=headers).status_code == 404


def test_a_device_that_is_not_an_echo_is_answered_unsupported():
    hub, _device, _driver, _mgr = _hub_with_echo()
    hub.devices["dev-plain"] = DeviceEntry(id="dev-plain", name="A lamp", config_entries=[])
    client = _client(hub)
    headers = {"authorization": "Bearer secret"}
    body = client.get("/hub/devices/dev-plain/hassmic", headers=headers).json()
    assert body == {"supported": False, "device_id": "dev-plain"}


def test_refresh_answers_the_snapshot_without_waiting_for_the_echo():
    """A refresh starts the manager's own bring-up in the background and answers at once."""
    hub, _device, _driver, mgr = _hub_with_echo()
    calls: list[str] = []

    async def bring_up() -> None:
        calls.append("bring_up")

    mgr.bring_up = bring_up
    client = _client(hub)
    r = client.post(f"/hub/devices/{DEVICE_ID}/hassmic/refresh", headers={"authorization": "Bearer secret"})
    assert r.status_code == 200
    body = r.json()
    assert body["refreshing"] is True
    assert body["device_id"] == DEVICE_ID


def json_of(value: Any) -> str:
    import json

    return json.dumps(value, default=str)



class _FakeStore:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get_kv(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set_kv(self, key: str, value: Any) -> None:
        self.data[key] = value


def test_maybe_notify_dedupes_concurrent_same_entry_episode():
    hub, _dev, _driver, _manager = _hub_with_echo()
    hub.store = _FakeStore()
    # The degraded grace period has already elapsed, so the concurrent calls may notify.
    hub.store.set_kv(hassmic_health.NOTICE_KV_KEY, {
        ENTRY_ID: {"degraded_since": 0.0, "severity": "degraded"},
    })

    calls: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        calls.append(payload)
        await asyncio.sleep(0)  # yield so the other task can try to run

    snap = {
        "entry_id": ENTRY_ID,
        "name": "Echo Kitchen",
        "severity": "degraded",
        "reasons": ["The microphone is not hearing."],
        "restarts": {"last": {"at": "2026-01-01T00:00:00Z"}},
    }

    async def go() -> tuple[bool, bool]:
        r1, r2 = await asyncio.gather(
            hassmic_health.maybe_notify(hub, snap, notifier=notifier, now=1000.0),
            hassmic_health.maybe_notify(hub, snap, notifier=notifier, now=1000.0),
        )
        return r1, r2

    r1, r2 = asyncio.run(go())
    assert sorted([r1, r2]) == [False, True]
    assert len(calls) == 1
    doc = hub.store.get_kv(hassmic_health.NOTICE_KV_KEY, {})
    assert ENTRY_ID in doc


def test_maybe_notify_concurrent_different_entries_do_not_clobber():
    hub, _dev, _driver, _manager = _hub_with_echo()
    hub.store = _FakeStore()

    calls: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        calls.append(payload)
        await asyncio.sleep(0)

    snap_a = {
        "entry_id": "echo-a",
        "name": "Echo A",
        "severity": "degraded",
        "reasons": ["The microphone is not hearing."],
        "restarts": {"last": {"at": "2026-01-01T00:00:00Z"}},
    }
    snap_b = {
        "entry_id": "echo-b",
        "name": "Echo B",
        "severity": "offline",
        "reasons": ["It is not connected."],
        "restarts": {"last": {"at": "2026-01-02T00:00:00Z"}},
    }
    # echo-b was already offline long enough to pass the grace period; echo-a is
    # degraded past its grace period too.
    hub.store.set_kv(hassmic_health.NOTICE_KV_KEY, {
        "echo-a": {"degraded_since": 0.0, "severity": "degraded"},
        "echo-b": {"offline_since": 0.0, "severity": "offline"},
    })

    async def go() -> tuple[bool, bool]:
        r1, r2 = await asyncio.gather(
            hassmic_health.maybe_notify(hub, snap_a, notifier=notifier, now=1000.0),
            hassmic_health.maybe_notify(hub, snap_b, notifier=notifier, now=1000.0),
        )
        return r1, r2

    r1, r2 = asyncio.run(go())
    assert (r1, r2) == (True, True)
    assert len(calls) == 2
    doc = hub.store.get_kv(hassmic_health.NOTICE_KV_KEY, {})
    assert set(doc.keys()) == {"echo-a", "echo-b"}
    assert doc["echo-a"]["severity"] == "degraded"
    assert doc["echo-b"]["severity"] == "offline"

# -- degraded debounce / grace period --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_brief_degraded_blip_does_not_notify():
    """A single transient degraded poll (e.g. missed UDP 28930 beacon) that recovers quickly is silent."""
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    mgr.in_network = False
    mgr.reason = "no arbitration beacon from echo-kitchen on UDP 28930"
    bad = _snapshot(hub, device)
    assert bad["severity"] == "degraded"  # live severity is still reported immediately

    # A single blip: first sighting, then it recovers before the grace period.
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now + 2) is False
    mgr.in_network = True
    mgr.reason = None
    ok = _snapshot(hub, device)
    assert ok["severity"] == "ok"
    assert await hassmic_health.maybe_notify(hub, ok, notifier=notifier, now=now + 2) is False
    assert sent == []
    # The record was only sub-grace tracking, so recovery cleared it completely.
    assert hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) == {}

    # A later blip is also silent (fresh grace window, no stale degraded_since).
    mgr.in_network = False
    mgr.reason = "no arbitration beacon from echo-kitchen on UDP 28930"
    bad2 = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, bad2, notifier=notifier, now=now + 3600) is False
    assert await hassmic_health.maybe_notify(hub, bad2, notifier=notifier, now=now + 3602) is False
    assert sent == []


@pytest.mark.asyncio
async def test_sustained_degraded_past_grace_notifies_once_with_specific_title_and_fix():
    """Continuous degraded past the grace period notifies once with a specific title and actionable body."""
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    mgr.in_network = False
    mgr.reason = "no arbitration beacon from echo-kitchen on UDP 28930"
    bad = _snapshot(hub, device)
    assert bad["severity"] == "degraded"

    # Within the grace window: no notification.
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now + 30) is False
    assert await hassmic_health.maybe_notify(
        hub, bad, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S - 1) is False
    assert sent == []

    # Past the grace period: notify once.
    assert await hassmic_health.maybe_notify(
        hub, bad, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    assert len(sent) == 1
    title = sent[0]["title"]
    body = sent[0]["body"]
    assert title == "Echo Kitchen: arbitration beacon missing"
    assert "needs attention" not in title.lower()
    assert "arbitration beacon" in body.lower()
    assert "28930" in body
    assert "wi-fi" in body.lower() or "wifi" in body.lower()
    assert "reboot" in body.lower()

    # Still degraded, same episode: no repeat.
    assert await hassmic_health.maybe_notify(
        hub, bad, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 5) is False
    assert len(sent) == 1

    # The saved record preserves degraded_since.
    rec = (hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) or {}).get(ENTRY_ID)
    assert rec is not None
    assert rec.get("degraded_since") == now
    assert rec.get("at") == now + hassmic_health.DEGRADED_NOTIFY_GRACE_S


@pytest.mark.asyncio
async def test_degraded_recovery_then_flap_is_protected_by_cooldown():
    """After a real degraded notification, recovery clears tracking but cooldown blocks flap spam."""
    hub, device, _driver, mgr = _hub_with_echo()
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    mgr.in_network = False
    bad = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(
        hub, bad, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    assert len(sent) == 1

    # Recovery: clears active episode tracking.
    mgr.in_network = True
    ok = _snapshot(hub, device)
    assert await hassmic_health.maybe_notify(
        hub, ok, notifier=notifier, now=now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 1) is False
    rec = (hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) or {}).get(ENTRY_ID)
    assert rec is None or "episode" not in rec

    # Rapid flap: degraded again and stays past grace, but still within cooldown -> no spam.
    mgr.in_network = False
    bad2 = _snapshot(hub, device)
    flap_start = now + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 10
    assert await hassmic_health.maybe_notify(hub, bad2, notifier=notifier, now=flap_start) is False
    assert await hassmic_health.maybe_notify(
        hub, bad2, notifier=notifier, now=flap_start + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is False
    assert len(sent) == 1

    # After the cooldown window, a sustained degraded episode notifies again
    # (the flap's own grace window and the cooldown window have both elapsed).
    assert await hassmic_health.maybe_notify(
        hub, bad2, notifier=notifier,
        now=now + hassmic_health.NOTICE_COOLDOWN_S + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 1) is True
    assert len(sent) == 2


# -- actionable titles and bodies ------------------------------------------------------------------------------


async def _send_notice_for_snapshot(hub: Any, snap: dict[str, Any], *, now: float = 1_800_000_000.0) -> dict[str, Any]:
    hub.store = FakeStore()
    sent: list[dict[str, Any]] = []

    async def notifier(payload: dict[str, Any]) -> None:
        sent.append(payload)

    severity = snap.get("severity")
    grace = hassmic_health.OFFLINE_NOTIFY_GRACE_S if severity == "offline" else hassmic_health.DEGRADED_NOTIFY_GRACE_S
    assert await hassmic_health.maybe_notify(hub, snap, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(hub, snap, notifier=notifier, now=now + grace) is True
    assert len(sent) == 1
    return sent[0]


@pytest.mark.asyncio
async def test_offline_notification_title_and_body_are_actionable():
    hub, device, driver, _mgr = _hub_with_echo()
    driver._connected = False
    snap = _snapshot(hub, device)
    sent = await _send_notice_for_snapshot(hub, snap)
    assert sent["title"] == "Echo Kitchen: offline"
    assert "not connected" in sent["body"].lower()
    assert "power" in sent["body"].lower() or "wi-fi" in sent["body"].lower()
    assert "reboot" in sent["body"].lower() or "reconnect" in sent["body"].lower()


@pytest.mark.asyncio
async def test_dead_mic_notification_title_and_body_are_actionable():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.mic = type("Mic", (), {"dead": True, "since": 1000.0, "rebooted_at": None, "notified": False})()
    hub.states.set("binary_sensor.echo_microphone", "on",
                   {"reason": "the Echo's processed microphone stream delivers nothing"})
    snap = _snapshot(hub, device)
    sent = await _send_notice_for_snapshot(hub, snap)
    assert sent["title"] == "Echo Kitchen: microphone not streaming"
    assert "microphone" in sent["body"].lower()
    assert "reboot" in sent["body"].lower()
    assert "wake word" in sent["body"].lower()


@pytest.mark.asyncio
async def test_missing_arbitration_beacon_notification_title_and_body_are_actionable():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.in_network = False
    mgr.reason = "no arbitration beacon from echo-kitchen on UDP 28930"
    snap = _snapshot(hub, device)
    sent = await _send_notice_for_snapshot(hub, snap)
    assert sent["title"] == "Echo Kitchen: arbitration beacon missing"
    assert "28930" in sent["body"]
    assert "arbitration beacon" in sent["body"].lower()
    assert "wi-fi" in sent["body"].lower() or "wifi" in sent["body"].lower()
    assert "reboot" in sent["body"].lower()


@pytest.mark.asyncio
async def test_settings_login_failure_notification_title_and_body_are_actionable():
    hub, device, _driver, mgr = _hub_with_echo()
    mgr.logged_in = False
    snap = _snapshot(hub, device)
    sent = await _send_notice_for_snapshot(hub, snap)
    assert sent["title"] == "Echo Kitchen: wake-word settings unreachable"
    assert "settings" in sent["body"].lower()
    assert "credentials" in sent["body"].lower() or "re-authenticate" in sent["body"].lower()
    assert "devices" in sent["body"].lower()


@pytest.mark.asyncio
async def test_missing_wake_word_models_notification_title_and_body_are_actionable():
    hub, device, driver, _mgr = _hub_with_echo()
    driver.entry.options["echo_wake_models"] = ["hey_jarvis", "okay_nabu"]
    snap = _snapshot(hub, device)
    sent = await _send_notice_for_snapshot(hub, snap)
    assert sent["title"] == "Echo Kitchen: wake-word models missing"
    assert "okay_nabu" in sent["body"]
    assert "re-sync" in sent["body"].lower() or "reinstall" in sent["body"].lower()
    assert "devices" in sent["body"].lower()
