"""RV / multi-network resilience for Echo, TV, and ESPHome devices.

Covers the real behaviors that keep nomadic (RV) hardware usable across:
- home WiFi, RV park WiFi, and mobile hotspot connectivity profiles
- IP changes when a device roams to a new network (address follow by MAC)
- disconnected / offline state and Echo offline-grace notification transitions

Every address/MAC/identifier is documentation-only (192.0.2.0/24, 02:00:00:00:00:xx).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from services.execution import playback_target
from services.homehub import address_follow as af
from services.homehub import device_archive as da
from services.homehub import hassmic_health
from services.homehub.core import Area, ConfigEntry, DeviceEntry, EntityEntry, Hub, State
from services.homehub.device_archive import DeviceArchive
from services.homehub.store import Store
from services.homehub.tests.test_flows import FakeRuntime

SECRET = "internal-secret"
H = {"Authorization": f"Bearer {SECRET}"}
T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)

# Documentation MACs / addresses (never real hardware).
ECHO_MAC = "02:00:00:00:00:10"
TV_MAC = "02:00:00:00:00:20"
ESP_MAC = "02:00:00:00:00:30"
HOME_IP = "192.0.2.10"
RV_PARK_IP = "192.0.2.60"
HOTSPOT_IP = "192.0.2.110"


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **kw) -> None:
        self.at += timedelta(**kw)


class FakeStore:
    """Minimal KV store for hassmic offline-grace bookkeeping."""

    def __init__(self) -> None:
        self._kv: dict[str, object] = {}

    def get_kv(self, key: str, default: object = None) -> object:
        return self._kv.get(key, default)

    def set_kv(self, key: str, value: object) -> None:
        self._kv[key] = value


# ---------------------------------------------------------------------------
# Echo (hassmic) stand-ins: only the fields hassmic_health reads.
# ---------------------------------------------------------------------------


class _EchoEntry:
    def __init__(self) -> None:
        self.entry_id = "echo-rv"
        self.options: dict[str, object] = {"echo_wake_models": ["hey_jarvis"]}


class _EchoEntity:
    def __init__(self, entity_id: str, unique_id: str) -> None:
        self.entity_id = entity_id
        self.unique_id = unique_id


class _EchoManager:
    def __init__(self, driver: _EchoDriver) -> None:
        self.driver = driver
        self.engine = "microwakeword"
        self.online_updates = "release"
        self.in_network = True
        self.logged_in = True
        self.reason: str | None = None
        self.models_reason: str | None = None
        self.sensitivity_reason: str | None = None
        self.web_url = f"http://{HOME_IP}:28931"
        self.mic = SimpleNamespace(dead=False, since=None, rebooted_at=None, notified=False)
        self.mww: dict[str, object] = {"models": [{"id": "hey_jarvis"}], "active": "hey_jarvis"}
        self._entities = {
            "hassmic_microphone": _EchoEntity("binary_sensor.echo_mic", "rv-hassmic_microphone"),
            "hassmic_wake_detections": _EchoEntity("sensor.echo_det", "rv-hassmic_wake_detections"),
        }

    def _entity(self, key: str):
        return self._entities.get(key)

    def _sensitivity_level(self) -> str | None:
        return None

    def installed_models(self) -> list[str]:
        return ["hey_jarvis"]


class _EchoRestarts:
    def public(self, *, lines: int = 50) -> dict[str, object]:
        return {
            "connected": True,
            "events": [],
            "current": {"uptime": 3600.0},
            "counts_24h": {"restart": 0, "drop": 0, "unknown": 0},
            "guidance": None,
            "recent_lines": [],
        }


class _EchoDriver:
    def __init__(self) -> None:
        self.entry = _EchoEntry()
        self._connected = True
        self.host = HOME_IP
        self.port = 6053
        self.device_name = "rv-echo"
        self._device_info = SimpleNamespace(esphome_version="2026.4.0", project_name="hassmic.echo-dot-assist")
        self.restarts = _EchoRestarts()
        self.entities: list[object] = []
        self.hassmic = _EchoManager(self)

    @property
    def connected(self) -> bool:
        return self._connected


def _make_hub(domain: str = "test", *, entry_id: str = "entry1") -> tuple[Hub, ConfigEntry]:
    hub = Hub(time_zone="UTC")
    entry = ConfigEntry(entry_id=entry_id, domain=domain, title=f"{domain} rv", data={}, options={})
    hub.config_entries[entry.entry_id] = entry
    return hub, entry


def _echo_hub() -> tuple[Hub, DeviceEntry, _EchoDriver]:
    hub, entry = _make_hub("esphome", entry_id="echo-rv")
    device = DeviceEntry(
        id="echo-dev",
        name="RV Echo",
        config_entries=[entry.entry_id],
        connections=[["mac", ECHO_MAC]],
        nomadic=True,
        connectivity_profile="home_wifi",
        connectivity_profiles=["home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local"],
    )
    hub.devices[device.id] = device
    driver = _EchoDriver()
    hub.drivers[entry.entry_id] = driver
    return hub, device, driver


def _echo_snapshot(hub: Hub, device: DeviceEntry) -> dict[str, object]:
    snap = hassmic_health.snapshot(hub, device)
    assert snap is not None
    return snap


# ---------------------------------------------------------------------------
# Connectivity profile / nomadic model
# ---------------------------------------------------------------------------


def test_connectivity_profiles_cover_home_rv_hotspot_and_offline_local() -> None:
    # The hub models the nomadic/RV network states explicitly (not ad hoc strings).
    from services.homehub.core import CONNECTIVITY_PROFILES

    assert CONNECTIVITY_PROFILES == ("home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local")

    dev = DeviceEntry("d1", name="RV Echo", nomadic=True, connectivity_profile="home_wifi", connectivity_profiles=list(CONNECTIVITY_PROFILES))
    # The profile can move across each nomadic network state without losing identity.
    for profile in CONNECTIVITY_PROFILES:
        dev.connectivity_profile = profile
        assert dev.connectivity_profile == profile
    assert dev.nomadic is True


def test_nomadic_device_profile_transitions_across_networks_do_not_archive(tmp_path) -> None:
    """A nomadic Echo/ESPHome that roams or goes offline is NOT archived as spurious offline.

    Covers: home WiFi -> RV park WiFi -> mobile hotspot (IP changes) -> offline_local (disconnected).
    A non-nomadic device that stays silent past the threshold IS archived (control).
    """
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub = Hub(time_zone="UTC")
    hub.store = store
    hub.areas["rv"] = Area("rv", "RV")
    store.save_area(hub.areas["rv"])

    # Nomadic ESPHome/Echo device (roams across networks).
    echo_entry = ConfigEntry("echo-e", "esphome", "RV Echo", {"host": HOME_IP})
    echo_entry.state = "loaded"
    hub.config_entries[echo_entry.entry_id] = echo_entry
    store.save_config_entry(echo_entry)
    echo = DeviceEntry(
        "echo-dev",
        name="RV Echo",
        config_entries=["echo-e"],
        nomadic=True,
        connectivity_profile="home_wifi",
        connections=[["mac", ECHO_MAC]],
        connectivity_profiles=["home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local"],
    )
    hub.devices[echo.id] = echo
    store.save_device(echo)
    echo_ent = EntityEntry("binary_sensor.rv_echo_online", "esphome", "echo-online", "echo-e", "echo-dev")
    hub.entities[echo_ent.entity_id] = echo_ent
    store.save_entity(echo_ent)
    hub.states.set(echo_ent.entity_id, "on", {}, restore=State(echo_ent.entity_id, "on", {}, T0, T0))

    # Non-nomadic control device on the same hub (should be archived when silent).
    plug_entry = ConfigEntry("plug-e", "tasmota", "Garage plug", {"host": "192.0.2.200"})
    plug_entry.state = "loaded"
    hub.config_entries[plug_entry.entry_id] = plug_entry
    store.save_config_entry(plug_entry)
    plug = DeviceEntry("plug-dev", name="Garage plug", config_entries=["plug-e"])
    hub.devices[plug.id] = plug
    store.save_device(plug)
    plug_ent = EntityEntry("switch.garage_plug", "tasmota", "plug-relay", "plug-e", "plug-dev")
    hub.entities[plug_ent.entity_id] = plug_ent
    store.save_entity(plug_ent)
    hub.states.set(plug_ent.entity_id, "on", {}, restore=State(plug_ent.entity_id, "on", {}, T0, T0))

    rt = FakeRuntime(hub, store)
    clock = Clock(T0 + timedelta(days=120))  # well past the archive threshold
    archive = DeviceArchive(rt, clock=clock)
    archive.load()

    archive._started_at = clock() - timedelta(seconds=da.STARTUP_GRACE_S + 1)
    for entry_id in list(archive._loaded_since):
        archive._loaded_since[entry_id] = archive._started_at

    # Walk the nomadic device through the real RV network states.
    for profile in ("home_wifi", "rv_park_wifi", "mobile_hotspot", "offline_local"):
        echo.connectivity_profile = profile
        store.save_device(echo)
        candidates = archive.candidates(clock())
        ids = {c["id"] for c in candidates}
        assert "echo-dev" not in ids, f"nomadic echo must not be archived while on {profile}"
        assert "echo-e" not in ids, f"nomadic echo entry must not be archived while on {profile}"

    # The non-nomadic silent plug IS a candidate (control: archiving still works).
    candidates = archive.candidates(clock())
    ids = {c["id"] for c in candidates}
    assert "plug-e" in ids

    store.close()


# ---------------------------------------------------------------------------
# IP changes across home WiFi / RV park WiFi / mobile hotspot
# ---------------------------------------------------------------------------


def _esp_home_hub(*, ip: str = HOME_IP, mac: str = ESP_MAC, state: str = "on") -> tuple[Hub, ConfigEntry]:
    hub = Hub(time_zone="UTC")
    entry = ConfigEntry("esphome-rv", "esphome", "RV Node", {"host": ip})
    entry.state = "loaded"
    hub.config_entries[entry.entry_id] = entry
    hub.devices["d-esp"] = DeviceEntry(
        id="d-esp",
        name="RV Node",
        config_entries=["esphome-rv"],
        connections=[["mac", mac]],
        nomadic=True,
        connectivity_profile="home_wifi",
        connectivity_profiles=["home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local"],
    )
    hub.entities["sensor.rv_temp"] = EntityEntry("sensor.rv_temp", "esphome", "temp", "esphome-rv", "d-esp")
    hub.publish("sensor.rv_temp", state, {})
    return hub, entry


def test_address_follow_plans_ip_change_when_roaming_between_networks() -> None:
    """Roaming (home WiFi -> RV park WiFi -> mobile hotspot) changes IP; address follow detects it.

    The device's MAC is the stable identity; when the neighbour table shows that MAC at a new IP,
    address_follow plans a move and apply_move rewrites the entry's host. When the device is
    disconnected (not in the neighbour table), no move is planned (offline state is stable).
    """
    hub, entry = _esp_home_hub(ip=HOME_IP, mac=ESP_MAC, state="on")

    # Home WiFi: device is answering at HOME_IP and the MAC is already known (stable identity).
    learn, moves = af.plan(hub, {HOME_IP: ESP_MAC}, set())
    assert learn == []
    assert moves == []  # already at the right IP

    # Roam to RV park WiFi: device went offline during the network swap, then came back on a new IP.
    hub.publish("sensor.rv_temp", "unavailable", {})
    # Disconnected/offline while roaming: no neighbour-table sighting -> no move planned.
    learn, moves = af.plan(hub, {}, set())
    assert moves == []

    # It reconnects on RV park WiFi at a new IP; the same MAC identifies it.
    hub.publish("sensor.rv_temp", "on", {})
    learn, moves = af.plan(hub, {RV_PARK_IP: ESP_MAC}, set())
    assert learn == []
    assert len(moves) == 1
    assert (moves[0].old_ip, moves[0].new_ip) == (HOME_IP, RV_PARK_IP)
    af.apply_move(hub, moves[0])
    assert entry.data["host"] == RV_PARK_IP

    # Roam again to mobile hotspot: another IP change, same MAC.
    hub.publish("sensor.rv_temp", "on", {})
    learn, moves = af.plan(hub, {HOTSPOT_IP: ESP_MAC}, set())
    assert len(moves) == 1
    assert (moves[0].old_ip, moves[0].new_ip) == (RV_PARK_IP, HOTSPOT_IP)
    af.apply_move(hub, moves[0])
    assert entry.data["host"] == HOTSPOT_IP

    # Disconnected / offline: device not present in neighbour table -> no move, no crash.
    hub.publish("sensor.rv_temp", "unavailable", {})
    learn, moves = af.plan(hub, {}, set())
    assert learn == []
    assert moves == []


# ---------------------------------------------------------------------------
# Echo offline-grace transitions (brief blip vs sustained disconnect)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_echo_offline_grace_brief_blip_vs_sustained_disconnect() -> None:
    """A brief WiFi/network blip during a roam does NOT notify; sustained offline does (once).

    This is the hassmic health offline-grace contract: severity is offline immediately, but the
    admin notification is deferred for OFFLINE_NOTIFY_GRACE_S so a reconnect blip (home->hotspot
    swap, RV park WiFi renegotiation) does not page admins. Recovery clears the episode.
    """
    hub, device, driver = _echo_hub()
    hub.store = FakeStore()
    sent: list[dict[str, object]] = []

    async def notifier(payload: dict[str, object]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0

    # --- Brief blip (e.g. switching home WiFi -> mobile hotspot) ---
    driver._connected = False
    down = _echo_snapshot(hub, device)
    assert down["severity"] == "offline"  # live severity is immediate
    # First sighting opens the grace window only.
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now) is False
    # Comes back before the grace period (a 2-second reconnect blip).
    assert await hassmic_health.maybe_notify(hub, down, notifier=notifier, now=now + 2) is False
    driver._connected = True
    ok = _echo_snapshot(hub, device)
    assert ok["severity"] != "offline"
    assert await hassmic_health.maybe_notify(hub, ok, notifier=notifier, now=now + 3) is False
    assert sent == []  # no notification for a blip

    # --- Sustained disconnect (e.g. RV park WiFi down / truly offline_local) ---
    driver._connected = False
    down2 = _echo_snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 100) is False  # opens window
    # Still offline but not past grace yet.
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 100 + hassmic_health.OFFLINE_NOTIFY_GRACE_S - 1) is False
    # Past grace: notify once.
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 100 + hassmic_health.OFFLINE_NOTIFY_GRACE_S) is True
    assert len(sent) == 1
    # Continued offline does not spam.
    assert await hassmic_health.maybe_notify(hub, down2, notifier=notifier, now=now + 100 + hassmic_health.OFFLINE_NOTIFY_GRACE_S + 30) is False
    assert len(sent) == 1

    # Recovery clears the episode tracking but keeps a cooldown marker (anti-flap) while the
    # cooldown is active. The marker carries no offline_since, so the next blip starts fresh.
    driver._connected = True
    ok2 = _echo_snapshot(hub, device)
    assert await hassmic_health.maybe_notify(hub, ok2, notifier=notifier, now=now + 1000) is False
    record = hub.store.get_kv(hassmic_health.NOTICE_KV_KEY)
    assert record == {"echo-rv": {"at": now + 100 + hassmic_health.OFFLINE_NOTIFY_GRACE_S, "severity": "offline"}}
    # After the cooldown window elapses, recovery clears the marker completely.
    assert await hassmic_health.maybe_notify(hub, ok2, notifier=notifier, now=now + 1000 + hassmic_health.NOTICE_COOLDOWN_S) is False
    assert hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) == {}


@pytest.mark.asyncio
async def test_echo_degraded_grace_brief_blip_vs_sustained_degraded() -> None:
    """A single transient degraded poll (one missed UDP 28930 arbitration beacon) does NOT notify;
    a sustained degraded condition past DEGRADED_NOTIFY_GRACE_S does (once), with a specific title.
    """
    hub, device, driver = _echo_hub()
    hub.store = FakeStore()
    sent: list[dict[str, object]] = []

    async def notifier(payload: dict[str, object]) -> None:
        sent.append(payload)

    now = 1_800_000_000.0
    driver.hassmic.in_network = False
    driver.hassmic.reason = "no arbitration beacon from rv-echo on UDP 28930"

    # --- Brief blip: one missed arbitration beacon, then recovery before the grace period ---
    bad = _echo_snapshot(hub, device)
    assert bad["severity"] == "degraded"
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now) is False
    assert await hassmic_health.maybe_notify(hub, bad, notifier=notifier, now=now + 2) is False
    driver.hassmic.in_network = True
    driver.hassmic.reason = None
    ok = _echo_snapshot(hub, device)
    assert ok["severity"] != "degraded"
    assert await hassmic_health.maybe_notify(hub, ok, notifier=notifier, now=now + 3) is False
    assert sent == []  # no notification for a blip
    assert hub.store.get_kv(hassmic_health.NOTICE_KV_KEY) == {}

    # --- Sustained degraded (the missed arbitration beacon persists) ---
    driver.hassmic.in_network = False
    driver.hassmic.reason = "no arbitration beacon from rv-echo on UDP 28930"
    bad2 = _echo_snapshot(hub, device)
    assert bad2["severity"] == "degraded"
    assert await hassmic_health.maybe_notify(hub, bad2, notifier=notifier, now=now + 100) is False
    # Still degraded but not past the grace period.
    assert await hassmic_health.maybe_notify(
        hub, bad2, notifier=notifier, now=now + 100 + hassmic_health.DEGRADED_NOTIFY_GRACE_S - 1) is False
    # Past the grace period: notify once, with a title that names the specific problem.
    assert await hassmic_health.maybe_notify(
        hub, bad2, notifier=notifier, now=now + 100 + hassmic_health.DEGRADED_NOTIFY_GRACE_S) is True
    assert len(sent) == 1
    assert "arbitration beacon missing" in sent[0]["title"]
    assert "needs attention" not in sent[0]["title"].lower()
    assert "28930" in sent[0]["body"]
    # Continued degraded does not spam.
    assert await hassmic_health.maybe_notify(
        hub, bad2, notifier=notifier, now=now + 100 + hassmic_health.DEGRADED_NOTIFY_GRACE_S + 30) is False
    assert len(sent) == 1


# ---------------------------------------------------------------------------
# TV / Echo playback target: disconnected offline state is surfaced, not used
# ---------------------------------------------------------------------------


class _FakeIndex:
    """Minimal capability index for playback_target.sibling_candidates."""

    def __init__(self, caps: dict[str, dict[str, object]], *, device_of: dict[str, str] | None = None) -> None:
        self._caps = caps
        self._device_of = device_of or {}
        self._media = [eid for eid, c in caps.items() if c.get("play_media")]

    def has(self, entity_id: str, ability: str) -> bool:
        cap = self._caps.get(entity_id) or {}
        if ability == "play_media":
            return bool(cap.get("play_media"))
        return bool(cap.get(ability))

    def device_of(self, entity_id: str) -> str | None:
        return self._device_of.get(entity_id)

    def media_targets(self) -> list[str]:
        return list(self._media)

    def get(self, entity_id: str) -> dict[str, object] | None:
        return self._caps.get(entity_id)


@pytest.mark.asyncio
async def test_offline_tv_or_echo_sibling_reported_unreachable_not_selected() -> None:
    """An offline/unavailable TV or Echo speaker is reported unreachable, never selected for playback.

    Models a nomadic Echo/TV that dropped off the network (disconnected offline state) or is on a
    different hotspot/RV WiFi and currently unavailable: sibling_candidates must exclude it from
    usable targets and surface it as unreachable so the caller can explain the failure.
    """
    # Two speakers on the same device: one announce-only (satellite), one playable but offline.
    caps = {
        "media_player.rv_echo_announce": {"announce": True, "play_media": False, "available": True},
        "media_player.rv_echo": {"announce": False, "play_media": True, "available": False},
    }
    idx = _FakeIndex(
        caps,
        device_of={
            "media_player.rv_echo_announce": "dev-echo",
            "media_player.rv_echo": "dev-echo",
        },
    )
    states = [
        {"entity_id": "media_player.rv_echo_announce", "state": "idle", "attributes": {"friendly_name": "RV Echo Announce"}},
        {"entity_id": "media_player.rv_echo", "state": "unavailable", "attributes": {"friendly_name": "RV Echo"}},
    ]

    usable, denied, unreachable = await playback_target.sibling_candidates(
        idx,
        "media_player.rv_echo_announce",
        states,
        lambda _eid: True,
    )
    assert usable == []
    assert denied == []
    assert "media_player.rv_echo" in unreachable

    # When the same device comes back online (reconnected on home/RV/hotspot WiFi), it becomes usable.
    states_online = [
        {"entity_id": "media_player.rv_echo_announce", "state": "idle", "attributes": {"friendly_name": "RV Echo Announce"}},
        {"entity_id": "media_player.rv_echo", "state": "idle", "attributes": {"friendly_name": "RV Echo"}},
    ]
    caps_online = {
        "media_player.rv_echo_announce": {"announce": True, "play_media": False, "available": True},
        "media_player.rv_echo": {"announce": False, "play_media": True, "available": True},
    }
    idx_online = _FakeIndex(
        caps_online,
        device_of={
            "media_player.rv_echo_announce": "dev-echo",
            "media_player.rv_echo": "dev-echo",
        },
    )
    usable2, denied2, unreachable2 = await playback_target.sibling_candidates(
        idx_online,
        "media_player.rv_echo_announce",
        states_online,
        lambda _eid: True,
    )
    assert "media_player.rv_echo" in usable2
    assert denied2 == []
    assert unreachable2 == []
