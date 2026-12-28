"""hassmic Echo management: the network key, the vouch login, signed calls and the device-page entities.

``FakeEcho`` is a settings API and an arbitration identity on 127.0.0.1 written from hassmic's C (``arb.c``
``take_key``, ``web.c`` vouch/signed_ok/respond_s, ``mww_store.c``) with hashlib, cryptography and PyNaCl directly,
not with ``hassmic.py``; its math is the math ``test_hassmic_crypto.py`` checks against hassmic's own C vectors.
Every value here is made up (MACs 02:00:00:00:00:xx, addresses 192.168.10.x).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import socket
import wave
from typing import Any, ClassVar

import pytest
from aioesphomeapi import (
    BinarySensorInfo,
    BinarySensorState,
    ButtonInfo,
    DeviceInfo,
    LightInfo,
    TextSensorInfo,
    TextSensorState,
    UserService,
    UserServiceArg,
    UserServiceArgType,
)
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_decrypt

from services.homehub import echo_ota, echo_timer_light, echo_timer_ring, hassmic, hassmic_health, wake_calibration
from services.homehub.core import HubError
from services.homehub.drivers.esphome import ESPHomeDriver
from services.homehub.tests.conftest import make_hub

MAC = "02:00:00:00:00:21"
NODE = "echo-kitchen"
DATA = {"host": "127.0.0.1", "port": 6053, "password": "", "noise_psk": "not-a-real-key", "device_name": NODE}
DEAD = "audio: micAsr delivers nothing (status 110), reopening"
REOPEN = "audio: micAsr rate=16000 ch=1 bits=16"
_clock = [100.0]


def stamped(*lines: str) -> list[str]:
    """Lines as hassmic writes them to boot.log (clock.c stamps each, here with seconds since boot)."""
    out = []
    for line in lines:
        _clock[0] += 1.5
        out.append(f"boot+{_clock[0]:.3f} {line}")
    return out


def _pub(sk: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(sk).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def _x(sk: bytes, pk: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(sk).exchange(X25519PublicKey.from_public_bytes(pk))


def _b2k(n: int, key: bytes, msg: bytes) -> bytes:
    return hashlib.blake2b(msg, key=key, digest_size=n).digest()


class FakeEcho:
    """One hassmic Echo: its arbitration identity and network, and its settings API."""

    def __init__(self, node: str = NODE) -> None:
        self.node = node
        self.arb_sk, self.web_sk = os.urandom(32), os.urandom(32)
        self.arb_pk, self.web_pk = _pub(self.arb_sk), _pub(self.web_sk)
        self.net_id = int.from_bytes(os.urandom(8), "little") | (1 << 63)  # a random network of its own
        self.net_key = os.urandom(32)
        self.arbitrating = True
        self.keys_taken = 0
        self.clients: dict[bytes, dict[str, Any]] = {}
        self.nonces: dict[bytes, bytes] = {}
        self.settings = {"wake_engine": "amazon", "online_updates": "off"}
        self.models: dict[str, dict[str, Any]] = {}
        self.manifests_added: list[bytes] = []
        self.edits: list[tuple[str, str]] = []
        self.timer_wavs: list[bytes] = []
        self.log_lines: list[str] = ["hassmic: started", "voice: listening"]
        self.reboots = 0
        self.github = True
        self.forge = False
        self.calls: list[tuple[str, str]] = []
        self.port = 0
        self._runner: web.AppRunner | None = None

    # -- arbitration --------------------------------------------------------------------------------------
    def take_key(self, network: str, key: str) -> None:
        """arb.c take_key: a lower id than ours, a blob that opens with our identity and that id."""
        blob = base64.b64decode(key)
        nid = int(network, 16)
        if not self.arbitrating or len(blob) != 104 or not nid or nid >= self.net_id or blob[:32] == self.arb_pk:
            return
        msg = b"hassmic arb key\x00" + blob[:32] + self.arb_pk + nid.to_bytes(8, "little")
        wrap = _b2k(32, _x(self.arb_sk, blob[:32]), msg)
        try:
            k = crypto_aead_xchacha20poly1305_ietf_decrypt(blob[72:] + blob[56:72], blob[:32], blob[32:56], wrap)
        except Exception:
            return
        self.net_key, self.net_id = k, nid
        self.keys_taken += 1

    def beacon(self) -> bytes:
        name = self.node.encode()
        raw = b"HMA1\x01" + self.arb_pk + self.net_id.to_bytes(8, "little") + bytes([len(name)]) + name
        raw += (12345).to_bytes(8, "little")
        return raw + _b2k(16, _b2k(32, self.net_key, b"hassmic arbitration mac"), raw)

    # -- web ----------------------------------------------------------------------------------------------
    def _session(self, pub: bytes) -> bytes:
        return _b2k(32, _x(self.web_sk, pub), b"hassmic web 1" + self.web_pk + pub)

    def _signed(self, req: web.Request, body: bytes) -> bytes | None:
        try:
            pub = bytes.fromhex(req.headers["X-HM-Pub"])
            ctr_s = req.headers["X-HM-Ctr"]
            ctr, mac = int(ctr_s), bytes.fromhex(req.headers["X-HM-Mac"])
        except (KeyError, ValueError):
            return None
        client = self.clients.get(pub)
        if client is None or ctr <= client["floor"] or ctr in client["seen"]:
            return None
        want = _b2k(16, self._session(pub), f"{req.method}\n{req.path}\n{ctr_s}\n".encode() + body)
        if want != mac:
            return None
        client["seen"].add(ctr)
        return pub

    def _answer(self, req: web.Request, pub: bytes, status: int, payload: Any, text: bool = False) -> web.Response:
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        mac = _b2k(16, self._session(pub), f"RESP\n{req.headers['X-HM-Ctr']}\n".encode() + body)
        if self.forge:
            mac = bytes(16)
        return web.Response(status=status, body=body, headers={"X-HM-Mac": mac.hex()},
                            content_type="text/plain" if text else "application/json")

    async def handle(self, req: web.Request) -> web.Response:
        body = await req.read()
        path = req.path
        self.calls.append((req.method, path))
        if path == "/api/hello":
            return web.json_response({"name": "Kitchen Echo", "node": self.node, "pub": self.web_pk.hex(), "members": []})
        if path == "/api/vouch/nonce":
            try:
                pub = bytes.fromhex(body.decode())
                assert len(pub) == 32
            except (ValueError, AssertionError):
                return web.json_response({"error": "key"}, status=400)
            nonce = os.urandom(16)
            self.nonces[nonce] = pub
            return web.json_response({"nonce": nonce.hex()})
        if path == "/api/vouch/login":
            parts = body.decode().split(" ", 4)
            pub, nonce, mac, via = (bytes.fromhex(p) for p in parts[:4])
            if self.nonces.pop(nonce, None) != pub or not self.arbitrating:
                return web.json_response({"login": "refused"})
            wk = _b2k(32, self.net_key, b"hassmic web voucher 1")
            if _b2k(16, wk, b"hassmic voucher 1" + self.web_pk + pub + nonce + via) != mac:
                return web.json_response({"login": "refused"})
            client = self.clients.setdefault(pub, {"floor": 0, "seen": set()})
            client["label"] = f"{parts[4][:30]} via {via.decode()[:28]}"
            return web.json_response({"login": "approved"})
        pub = self._signed(req, body)
        if pub is None:
            return web.json_response({"error": "not logged in"}, status=401)
        return self._route(req, pub, body)

    def _route(self, req: web.Request, pub: bytes, body: bytes) -> web.Response:
        path = req.path
        if path == "/api/state":
            choices = {"wake_engine": ["amazon", "microwakeword", "homeassistant"],
                       "online_updates": ["off", "beta", "release"]}
            settings = [{"name": n, "type": "choice", "choices": c, "value": c.index(self.settings[n])}
                        for n, c in choices.items()]
            if "screen_timers" in self.settings:
                settings.append({"name": "screen_timers", "type": "bool", "value": int(self.settings["screen_timers"] == "on")})
            if "ring_live" in self.settings:
                settings.append({"name": "ring_live", "type": "bool", "value": int(self.settings["ring_live"] == "on")})
            if "timer_sound" in self.settings:
                sounds = ["default", "bell", "custom"]
                settings.append({"name": "timer_sound", "type": "choice", "choices": sounds,
                                 "value": sounds.index(self.settings["timer_sound"])})
                settings += [{"name": n, "type": "bool", "value": int(self.settings[n] == "on")}
                             for n in ("timer_stop_any", "timer_stop_from_others")]
            return self._answer(req, pub, 200, {"settings": settings, "arbitration": {"network": f"{self.net_id:016x}"}})
        if path == "/api/set":
            name, _, value = body.decode().strip().partition("=")
            errors = ""
            if name == "wake_engine" and value == "microwakeword" and not self.models:
                errors = "wake_engine: no microWakeWord model on this Echo yet: add one first\n"
            elif name == "online_updates" and value != "off" and not self.github:
                errors = "online_updates: GitHub cannot be reached from this Echo (timeout), so they stay off\n"
            elif name not in self.settings:
                errors = f"{name}: no such setting on this Echo\n"
            else:
                self.settings[name] = value
            return self._answer(req, pub, 200, {"applied": 0 if errors else 1, "errors": errors, "github_unreachable": ""})
        if path == "/api/timer-sound":
            self.timer_wavs.append(body)
            return self._answer(req, pub, 200, {"ok": True})
        if path == "/api/mww":
            # mww_list_json: the cutoff as "%.2f", the window, the manifest's phrase as the name
            models = [{"id": i, "name": m["wake_word"], "cutoff": round(m["cutoff"], 2), "window": m["window"],
                       "size": m["size"]} for i, m in sorted(self.models.items())]
            return self._answer(req, pub, 200, {"engine": self.settings["wake_engine"], "active": None, "second": None,
                                                "max": 1 << 20, "models": models})
        if path.startswith("/api/mww/add/"):
            head, _, rest = body.partition(b"\n")
            n = int(head)
            manifest, model = json.loads(rest[:n]), rest[n:]
            if manifest.get("type") != "micro" or not manifest.get("wake_word") or not model:
                return self._answer(req, pub, 400, {"error": "manifest"})
            micro = manifest.get("micro") or {}
            self.manifests_added.append(rest[:n])
            self.models[path.rsplit("/", 1)[1]] = {  # mww_add clamps the cutoff to 0.50-0.99
                "wake_word": manifest["wake_word"], "size": len(model), "model": bytes(model),
                "cutoff": min(max(float(micro.get("probability_cutoff", 0.97)), 0.5), 0.99),
                "window": int(micro.get("sliding_window_size", 5))}
            return self._answer(req, pub, 200, {"ok": True})
        if path.startswith("/api/mww/edit/"):
            model_id = path.rsplit("/", 1)[1]
            if model_id not in self.models:
                return self._answer(req, pub, 400, {"error": "no such model"})
            self.edits.append((model_id, body.decode()))
            fields = dict(line.split("=", 1) for line in body.decode().splitlines() if "=" in line)
            if "cutoff" in fields:
                c = float(fields["cutoff"])
                if not 0.5 - 1e-6 <= c <= 0.99 + 1e-6:
                    return self._answer(req, pub, 400, {"error": "cutoff 0.50 to 0.99"})
                self.models[model_id]["cutoff"] = c
            if "window" in fields:
                self.models[model_id]["window"] = int(fields["window"])
            return self._answer(req, pub, 200, {"ok": True})
        if path == "/api/log/0":
            return self._answer(req, pub, 200, ("\n".join(self.log_lines) + "\n").encode(), text=True)
        if path == "/api/reboot":
            if body != b"reboot":
                return self._answer(req, pub, 400, {"error": "say reboot"})
            self.reboots += 1
            return self._answer(req, pub, 200, {"reboot": True})
        return web.json_response({"error": "not found"}, status=404)

    async def start(self) -> None:
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self.handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()


class FakeScanner:
    def __init__(self, *echos: FakeEcho, ip: str = "127.0.0.1") -> None:
        self.echos, self.ip, self.scans = list(echos), ip, 0
        self.announced: list[bytes] = []

    async def announce(self, packet):
        self.announced.append(packet)

    async def scan(self, own_pub, *, fresh=False, timeout=0.0):
        self.scans += 1
        return [b for b in (hassmic.parse_beacon(e.beacon(), self.ip) for e in self.echos if e.arbitrating) if b]


class FakeStore:
    def __init__(self) -> None:
        self.blobs: dict[str, Any] = {}
        self.kv: dict[str, Any] = {}

    def load_blob(self, name, default=None):
        return self.blobs.get(name, default)

    def save_blob(self, name, value):
        self.blobs[name] = json.loads(json.dumps(value))

    def get_kv(self, key, default=None):
        return self.kv.get(key, default)

    def set_kv(self, key, value):
        self.kv[key] = json.loads(json.dumps(value))


ARB_SERVICE = UserService(name="arbitration_key", key=19, args=[
    UserServiceArg(name="network", type=UserServiceArgType.STRING),
    UserServiceArg(name="key", type=UserServiceArgType.STRING)])
RESTART = ButtonInfo(object_id="restart", key=60, name="Restart")
WEB_UI = TextSensorInfo(object_id="web_ui_address", key=61, name="Web UI address")


class FakeClient:
    """The keyed ESPHome connection: ``arbitration_key`` reaches the fake Echo's ``take_key``."""

    echo: ClassVar[FakeEcho | None] = None
    project: ClassVar[str] = "hassmic.echo-dot-assist"
    services: ClassVar[list[Any]] = [ARB_SERVICE]

    def __init__(self) -> None:
        self.executed: list[dict[str, Any]] = []
        self.buttons: list[int] = []
        self.disconnected = False

    async def connect(self, on_stop=None, login=False):
        self.on_stop = on_stop

    async def device_info_and_list_entities(self):
        info = DeviceInfo(name=NODE, friendly_name="Kitchen Echo", mac_address=MAC, project_name=self.project)
        return info, [RESTART, WEB_UI], list(self.services)

    def subscribe_home_assistant_states_and_services(self, **_kw):
        pass

    async def execute_service(self, svc, data, return_response=None):
        self.executed.append(dict(data))
        if FakeClient.echo is not None and svc.name == "arbitration_key":
            FakeClient.echo.take_key(data["network"], data["key"])

    def button_command(self, key, device_id=0):
        self.buttons.append(key)

    async def disconnect(self, force=False):
        self.disconnected = True


def _models_dir(tmp_path, ids=("hey_jarvis", "okay_nabu")) -> str:
    """A stand-in for ESPHome's model repository: v2 manifests and a few bytes of model each."""
    d = tmp_path / "repo"
    d.mkdir(exist_ok=True)
    for i in ids:
        (d / f"{i}.json").write_text(json.dumps({
            "type": "micro", "wake_word": i.replace("_", " ").title(), "author": "test", "version": 2,
            "trained_languages": ["en"], "model": f"{i}.tflite",
            "micro": {"probability_cutoff": 0.97, "feature_step_size": 10, "sliding_window_size": 5}}))
        (d / f"{i}.tflite").write_bytes(bytes(4) + b"TFL3" + i.encode() * 40)  # the flatbuffer's file identifier
    return str(d)


@pytest.fixture
async def env(tmp_path, monkeypatch):
    echo = FakeEcho()
    await echo.start()
    repo = _models_dir(tmp_path)

    async def fetch(self, url):
        path = os.path.join(repo, url.rsplit("/", 1)[1])
        if not os.path.exists(path):
            raise hassmic.HassmicError(f"{url} answered 404")
        with open(path, "rb") as f:
            return f.read()

    monkeypatch.setattr(hassmic.WakeModelCache, "_fetch", fetch)
    monkeypatch.setattr(hassmic, "WEB_PORT", echo.port)
    monkeypatch.setattr(hassmic, "CONFIRM_S", 1.0)
    monkeypatch.setattr(hassmic, "CONFIRM_POLL_S", 0.01)
    monkeypatch.setattr("services.homehub.drivers.esphome.COMMAND_SETTLE", 0.05)
    FakeClient.echo, FakeClient.project, FakeClient.services = echo, "hassmic.echo-dot-assist", [ARB_SERVICE]
    clients: list[FakeClient] = []

    def build(options=None, entities=None):
        hub, entry = make_hub("esphome", dict(DATA), entities or [], options=options or {})
        hub.store = FakeStore()
        hub.data_dir = str(tmp_path / "data")
        hub._hassmic_scanner = FakeScanner(echo)
        drv = ESPHomeDriver(hub, entry)

        def make(host, port=None):
            clients.append(FakeClient())
            return clients[-1]

        drv._make_client = make  # type: ignore[method-assign]
        hub.drivers[entry.entry_id] = drv
        return hub, drv

    async def up(drv):
        """Connect with the background runner held back, then bring the Echo up in the test's own order."""
        monkeypatch.setattr(hassmic.HassmicManager, "_run", _idle)
        await drv.async_setup()
        mgr = drv.hassmic
        notices: list[dict] = []

        async def notifier(payload):
            notices.append(payload)

        mgr.notifier = notifier
        mgr.notices = notices
        return mgr

    yield type("Env", (), {"echo": echo, "build": staticmethod(build), "up": staticmethod(up), "clients": clients})
    FakeClient.echo = None
    await echo.stop()


async def _idle(self, client):
    return None


def _state(hub, uid_suffix):
    ent = next(e for e in hub.entities.values() if (e.unique_id or "").endswith(f"-{uid_suffix}"))
    return ent, hub.states.get(ent.entity_id)


# -- the whole bring-up ---------------------------------------------------------------------------------------

async def test_bring_up_pushes_the_key_logs_in_and_shows_the_settings(env):
    hub, drv = env.build()
    mgr = await env.up(drv)
    await mgr.bring_up()
    auth = hub._hassmic_authority
    assert env.echo.net_id == auth.net_id == hassmic.NET_ID_START and env.echo.net_key == auth.net_key
    assert env.clients[-1].executed[0]["network"] == "00000000ffffffff" and len(env.clients[-1].executed[0]["key"]) == 140
    assert env.echo.clients[auth.web_pk]["label"] == "HomeHub via homehub"
    _ent, st = _state(hub, "hassmic_wake_engine")
    assert st.state == "Amazon" and st.attributes["options"] == ["Amazon", "microWakeWord"]
    ent, st = _state(hub, "hassmic_online_updates")
    assert st.state == "Off" and ent.entity_id.endswith("_online_updates") and ent.entity_category == "config"
    _ent, st = _state(hub, "hassmic_management")
    assert st.state == "ready" and st.attributes["in_network"] and st.attributes["logged_in"]
    assert st.attributes["network"] == "00000000ffffffff" and "reason" not in st.attributes
    ent, _st = _state(hub, "hassmic_microphone")
    assert ent.entity_category == "diagnostic" and ent.trusted("original_device_class") == "problem"
    # K and HomeHub's keys are kept sealed in the store blob, never in kv, options or entry data
    sealed = hub.store.blobs[hassmic.AUTHORITY_BLOB]
    assert base64.b64decode(sealed["net_key"]) == auth.net_key
    assert sealed["net_key"] not in json.dumps(hub.store.kv) and "net_key" not in json.dumps(drv.entry.options)
    # once the Echo holds K, HomeHub beacons as a quiet member, so the Echo stops offering it K
    [member] = mgr.scanner.announced if mgr.scanner is not None else hassmic.scanner_for(hub).announced
    heard = hassmic.parse_beacon(member, "192.168.10.5")
    assert heard is not None and heard.net == auth.net_id and heard.node == "homehub"
    assert heard.flags == hassmic.F_QUIET and heard.verifies(auth.mac_key)
    await drv.async_unload()


async def test_the_background_runner_brings_the_echo_up(env):
    hub, drv = env.build()
    await drv.async_setup()
    drv.hassmic.mic_check_s = 0.05
    async def settles(key, want):
        for _ in range(200):
            st = hub.states.get(_state(hub, key)[0].entity_id)
            if st is not None and st.state == want:
                return True
            await asyncio.sleep(0.02)
        return False

    assert await settles("hassmic_management", "ready")
    assert await settles("hassmic_microphone", "off")
    await drv.async_unload()


async def test_an_echo_already_in_the_network_is_not_handed_the_key_again(env):
    _hub, drv = env.build()
    mgr = await env.up(drv)
    await mgr.bring_up()
    await mgr.bring_up()
    assert env.echo.keys_taken == 1 and len(env.clients[-1].executed) == 1
    # a reconnect does not log in again either: the approval is remembered
    logins = sum(1 for c in env.echo.calls if c[1] == "/api/vouch/login")
    await mgr.bring_up()
    assert sum(1 for c in env.echo.calls if c[1] == "/api/vouch/login") == logins == 1


async def test_entities_only_for_hassmic_nodes(env):
    FakeClient.project = "example.rgbww"
    hub, drv = env.build()
    await drv.async_setup()
    assert drv.hassmic is None
    assert not [e for e in hub.entities.values() if "hassmic_" in (e.unique_id or "")]
    assert env.echo.calls == [] and env.echo.keys_taken == 0
    await drv.async_unload()


async def test_arbitration_off_is_said_plainly_on_the_device(env):
    FakeClient.services = []  # no arbitration_key: wake_engine=homeassistant at start, or -a 0
    hub, drv = env.build()
    mgr = await env.up(drv)
    with pytest.raises(hassmic.HassmicError) as err:
        await mgr.bring_up()
    mgr._fail(str(err.value))
    _ent, st = _state(hub, "hassmic_management")
    assert st.state == "error" and "not running hassmic's arbitration" in st.attributes["reason"]
    _ent, st = _state(hub, "hassmic_wake_engine")
    assert st.state == "unavailable" and "arbitration" in st.attributes["reason"]
    assert hassmic.AUTHORITY_BLOB not in hub.store.blobs  # nothing made for an Echo that cannot take it
    with pytest.raises(HubError, match="arbitration"):
        await hub.call_service("select", "select_option", {"entity_id": _state(hub, "hassmic_wake_engine")[0].entity_id,
                                                           "option": "microWakeWord"})


async def test_an_approved_echo_with_arbitration_off_keeps_its_settings_reachable(env):
    hub, drv = env.build()
    mgr = await env.up(drv)
    await mgr.bring_up()  # approved while arbitration ran
    env.echo.settings["wake_engine"] = "homeassistant"
    env.echo.arbitrating = False
    FakeClient.services = []
    await drv.async_unload()
    hub2, drv2 = env.build()
    hub2.store = hub.store
    mgr2 = await env.up(drv2)
    drv2._last[(0, WEB_UI.key)] = TextSensorState(key=WEB_UI.key, state=f"http://127.0.0.1:{env.echo.port}")
    await mgr2.bring_up()
    _ent, st = _state(hub2, "hassmic_management")
    assert st.state == "error" and "not running hassmic's arbitration" in st.attributes["reason"]
    _ent, st = _state(hub2, "hassmic_wake_engine")
    assert st.state == "unknown" and "Home Assistant's wake word engine" in st.attributes["reason"]
    await hub2.call_service("select", "select_option", {"entity_id": _ent.entity_id, "option": "Amazon"})
    assert env.echo.settings["wake_engine"] == "amazon"
    await drv2.async_unload()


async def test_no_beacon_is_a_reason_not_a_silence(env):
    hub, drv = env.build()
    hub._hassmic_scanner = FakeScanner()
    mgr = await env.up(drv)
    with pytest.raises(hassmic.HassmicError, match="no arbitration beacon from echo-kitchen"):
        await mgr.bring_up()


# -- the beacon scan: two probes, unicast retry ----------------------------------------------------------------


class FlakyScanner:
    """Answers the first scan with nothing (a dropped broadcast), later scans with the Echo's beacon."""

    def __init__(self, echo: FakeEcho, ip: str = "127.0.0.1") -> None:
        self.echo, self.ip = echo, ip
        self.scans: list[dict[str, Any]] = []
        self.announced: list[bytes] = []

    async def announce(self, packet):
        self.announced.append(packet)

    async def scan(self, own_pub, *, fresh=False, timeout=0.0, extra_targets=()):
        self.scans.append({"fresh": fresh, "extra_targets": tuple(extra_targets)})
        if len(self.scans) == 1:
            return []
        return [b for b in [hassmic.parse_beacon(self.echo.beacon(), self.ip)] if b]


def test_a_scan_sends_two_probes_past_the_rate_limit():
    """The scan probes twice (>= 1 s apart) so one dropped broadcast or rate-limit race still hears the Echo."""
    sent: list[tuple[bytes, tuple[str, int]]] = []
    sleeps: list[float] = []
    scanner = hassmic.BeaconScanner(target=("255.255.255.255", hassmic.ARB_PORT))
    loop = asyncio.new_event_loop()

    async def run():
        orig_endpoint = loop.create_datagram_endpoint

        async def endpoint(protocol_factory, *, sock=None, **kw):
            transport, protocol = await orig_endpoint(protocol_factory, sock=sock, **kw)
            orig_sendto = transport.sendto

            def sendto(data, addr=None):
                sent.append((data, addr))
                return orig_sendto(data, addr)

            transport.sendto = sendto  # type: ignore[method-assign]
            return transport, protocol

        loop.create_datagram_endpoint = endpoint  # type: ignore[method-assign]
        real_sleep = asyncio.sleep

        async def short_sleep(delay, *a, **kw):
            sleeps.append(delay)
            return await real_sleep(min(delay, 0.01), *a, **kw)

        asyncio.sleep = short_sleep  # type: ignore[assignment]
        try:
            await scanner.scan(b"\x11" * 32, fresh=True, timeout=1.5)
        finally:
            asyncio.sleep = real_sleep  # type: ignore[assignment]
            loop.create_datagram_endpoint = orig_endpoint  # type: ignore[method-assign]

    try:
        loop.run_until_complete(run())
    finally:
        loop.close()
    assert len(sent) == 2, f"expected 2 probes, sent {len(sent)}"
    assert [round(s, 2) for s in sleeps] == [1.05, 0.45]  # first wait past the 1 s rate limit, then the rest
    # Every probe goes to the broadcast target with the same probe payload.
    assert all(addr == ("255.255.255.255", hassmic.ARB_PORT) for _data, addr in sent)
    assert sent[0][0] == sent[1][0]


def test_a_scan_accepts_extra_targets_and_probes_them():
    """extra_targets are probed alongside the broadcast target (unicast to a known Echo IP)."""
    sent: list[tuple[str, int]] = []
    scanner = hassmic.BeaconScanner(target=("255.255.255.255", hassmic.ARB_PORT))
    loop = asyncio.new_event_loop()

    async def run():
        created: list[Any] = []
        orig_endpoint = loop.create_datagram_endpoint

        async def endpoint(protocol_factory, *, sock=None, **kw):
            transport, protocol = await orig_endpoint(protocol_factory, sock=sock, **kw)
            orig_sendto = transport.sendto

            def sendto(data, addr=None):
                sent.append(addr)
                return orig_sendto(data, addr)

            transport.sendto = sendto  # type: ignore[method-assign]
            created.append(transport)
            return transport, protocol

        loop.create_datagram_endpoint = endpoint  # type: ignore[method-assign]
        try:
            await scanner.scan(b"\x22" * 32, fresh=True, timeout=0.05,
                               extra_targets=[("192.168.10.21", hassmic.ARB_PORT)])
        finally:
            loop.create_datagram_endpoint = orig_endpoint  # type: ignore[method-assign]
            for t in created:
                t.close()

    try:
        loop.run_until_complete(run())
    finally:
        loop.close()
    assert ("192.168.10.21", hassmic.ARB_PORT) in sent, f"unicast target not probed: {sent}"
    assert ("255.255.255.255", hassmic.ARB_PORT) in sent


async def test_find_beacon_retries_with_a_unicast_target_when_the_broadcast_misses(env):
    """A dropped broadcast is not fatal: _find_beacon re-scans with the Echo's own address as a target."""
    hub, drv = env.build()
    hub._hassmic_scanner = FlakyScanner(env.echo)
    mgr = await env.up(drv)
    await mgr.bring_up()
    scanner = hub._hassmic_scanner
    assert len(scanner.scans) >= 2, f"expected a unicast retry scan, got {len(scanner.scans)}"
    assert scanner.scans[0]["extra_targets"] == ()
    assert scanner.scans[1]["fresh"] is True
    assert scanner.scans[1]["extra_targets"] == (("127.0.0.1", hassmic.ARB_PORT),)
    assert mgr.in_network is True


async def test_find_beacon_raises_when_even_the_unicast_retry_misses(env):
    """No beacon from broadcast or unicast is still the clear HassmicError, after exactly one retry."""
    hub, drv = env.build()
    hub._hassmic_scanner = FlakyScanner(env.echo)

    class NeverAnswer(FlakyScanner):
        async def scan(self, own_pub, *, fresh=False, timeout=0.0, extra_targets=()):
            await super().scan(own_pub, fresh=fresh, timeout=timeout, extra_targets=extra_targets)
            return []

    hub._hassmic_scanner = NeverAnswer(env.echo)
    mgr = await env.up(drv)
    with pytest.raises(hassmic.HassmicError, match="no arbitration beacon from echo-kitchen"):
        await mgr.bring_up()
    scanner = hub._hassmic_scanner
    assert len(scanner.scans) == 2, "one broadcast scan plus one unicast retry, no more"


async def test_find_beacon_still_works_with_a_test_double_scan_signature(env):
    """A scanner whose scan() only accepts (own_pub, fresh=...) keeps working (TypeError fallback)."""
    hub, drv = env.build()

    class OldStyleScanner:
        def __init__(self, echo: FakeEcho) -> None:
            self.echo, self.ip, self.scans = echo, "127.0.0.1", []
            self.announced: list[bytes] = []

        async def announce(self, packet):
            self.announced.append(packet)

        async def scan(self, own_pub, *, fresh=False, timeout=0.0):
            self.scans.append(fresh)
            return [b for b in [hassmic.parse_beacon(self.echo.beacon(), self.ip)] if b]

    hub._hassmic_scanner = OldStyleScanner(env.echo)
    mgr = await env.up(drv)
    await mgr.bring_up()
    assert mgr.in_network is True
    assert hub._hassmic_scanner.scans == [False, True]


async def test_an_echo_in_an_older_network_is_reported(env):
    env.echo.net_id = 5
    env.echo.net_id = 5
    _hub, drv = env.build()
    mgr = await env.up(drv)
    with pytest.raises(hassmic.HassmicError, match="older network"):
        await mgr.bring_up()
    assert env.clients[-1].executed == []


async def test_without_a_sealing_store_nothing_is_made(env):
    hub, drv = env.build()
    hub.store = type("NoFernet", (FakeStore,), {"save_blob": lambda self, n, v: (_ for _ in ()).throw(
        RuntimeError("FERNET_KEY is not set"))})()
    mgr = await env.up(drv)
    with pytest.raises(hassmic.HassmicError, match="cannot keep the Echo network key sealed"):
        await mgr.bring_up()
    assert env.echo.keys_taken == 0


# -- background health notices --------------------------------------------------------------------------------

def _healthy_echo(env):
    """A built Echo with no wanted wake models, so its baseline health is ok once its microphone reads off."""
    return env.build(options={"echo_wake_models": []})


async def _up_healthy(env):
    hub, drv = _healthy_echo(env)
    mgr = await env.up(drv)
    await mgr.bring_up()
    mgr._publish_mic("off")
    now = [1_800_000_000.0]
    mgr.clock = lambda: now[0]
    return hub, drv, mgr, now


async def test_the_background_runner_evaluates_health_on_its_own_tick(env, monkeypatch):
    called: list[Any] = []

    async def fake_tick(self):
        called.append(self)
        self.client = None  # one tick is enough to prove the runner calls it
        return None

    async def fake_bring_up(self):
        return None

    monkeypatch.setattr(hassmic.HassmicManager, "health_tick", fake_tick)
    monkeypatch.setattr(hassmic.HassmicManager, "bring_up", fake_bring_up)
    _hub, drv = env.build()
    await drv.async_setup()
    for _ in range(100):
        if called:
            break
        await asyncio.sleep(0.01)
    assert called == [drv.hassmic]
    await drv.async_unload()


async def test_a_background_manager_tick_notifies_a_degraded_echo_once_without_an_http_get(env):
    hub, drv, mgr, now = await _up_healthy(env)
    calls_before = list(env.echo.calls)
    mgr.in_network = False

    # The first degraded sighting only opens the grace window: no notice yet.
    await mgr.health_tick()
    assert len(mgr.notices) == 0
    # Degraded continuously past the grace period: notify once.
    now[0] += hassmic_health.DEGRADED_NOTIFY_GRACE_S
    await mgr.health_tick()
    assert len(mgr.notices) == 1
    notice = mgr.notices[0]
    assert notice["user"] == "@admins" and notice["kind"] == "admin"
    assert notice["audience"] == "parents" and notice["priority"] == 3
    assert notice["tag"] == f"admin:hassmic-health:{drv.entry.entry_id}"
    assert "needs attention" not in notice["title"].lower()
    assert "arbitration network key missing" in notice["title"]
    assert env.echo.calls == calls_before  # the snapshot and notice made no HTTP GET
    record = hub.store.kv[hassmic_health.NOTICE_KV_KEY][drv.entry.entry_id]
    assert record["severity"] == "degraded"

    await mgr.health_tick()
    assert len(mgr.notices) == 1


async def test_a_background_manager_tick_notifies_an_offline_echo_once_without_an_http_get(env):
    _hub, drv, mgr, now = await _up_healthy(env)
    calls_before = list(env.echo.calls)
    drv._client = None  # disconnected; the manager's own connection is already gone

    # The first offline sighting only opens the grace window: a brief reconnect blip must not notify.
    await mgr.health_tick()
    assert len(mgr.notices) == 0
    # Offline continuously past the grace period: notify once.
    now[0] += hassmic_health.OFFLINE_NOTIFY_GRACE_S
    await mgr.health_tick()
    assert len(mgr.notices) == 1
    assert "not connected" in mgr.notices[0]["body"].lower()
    assert env.echo.calls == calls_before
    # Still offline, same episode: no repeat.
    await mgr.health_tick()
    assert len(mgr.notices) == 1


async def test_a_background_manager_tick_cooldown_suppresses_a_new_episode(env):
    _hub, drv, mgr, now = await _up_healthy(env)
    mgr.in_network = False
    # The first degraded sighting only opens the grace window.
    await mgr.health_tick()
    assert len(mgr.notices) == 0
    now[0] += hassmic_health.DEGRADED_NOTIFY_GRACE_S
    await mgr.health_tick()
    assert len(mgr.notices) == 1

    # A different episode (offline after a drop) within the six-hour cooldown stays silent.
    drv._client = None
    now[0] += 60
    await mgr.health_tick()
    assert len(mgr.notices) == 1

    now[0] += hassmic_health.NOTICE_COOLDOWN_S + 1
    await mgr.health_tick()
    assert len(mgr.notices) == 2
    await mgr.health_tick()
    assert len(mgr.notices) == 2


async def test_a_background_manager_tick_recovery_clears_episode_tracking_but_keeps_cooldown(env):
    hub, drv, mgr, now = await _up_healthy(env)
    mgr.in_network = False
    # The first degraded sighting only opens the grace window.
    await mgr.health_tick()
    assert len(mgr.notices) == 0
    now[0] += hassmic_health.DEGRADED_NOTIFY_GRACE_S
    await mgr.health_tick()
    assert len(mgr.notices) == 1
    assert drv.entry.entry_id in hub.store.kv[hassmic_health.NOTICE_KV_KEY]

    mgr.in_network = True
    await mgr.health_tick()
    # Recovery clears active episode tracking; a cooldown marker may remain while the cooldown is
    # active so a rapid flap-reconnect-flap cannot spam the admins.
    rec = (hub.store.kv.get(hassmic_health.NOTICE_KV_KEY) or {}).get(drv.entry.entry_id)
    assert rec is None or "episode" not in rec
    assert len(mgr.notices) == 1

    # The same episode again straight after recovery stays inside the cooldown: no spam.
    mgr.in_network = False
    await mgr.health_tick()
    assert len(mgr.notices) == 1

    # After the cooldown window a genuinely later episode notifies once more.
    now[0] += hassmic_health.NOTICE_COOLDOWN_S + 1
    await mgr.health_tick()
    assert len(mgr.notices) == 2
    await mgr.health_tick()
    assert len(mgr.notices) == 2


# -- the settings API -----------------------------------------------------------------------------------------

async def _logged_in(env):
    hub, drv = env.build()
    mgr = await env.up(drv)
    await mgr.bring_up()
    return hub, drv, mgr


async def test_vouch_is_refused_without_the_network_key(env):
    hub = make_hub("esphome")[0]
    hub.store = FakeStore()
    auth = hassmic.Authority.for_hub(hub)  # HomeHub's K, which this Echo never got
    client = hassmic.EchoWeb(f"http://127.0.0.1:{env.echo.port}", auth)
    with pytest.raises(hassmic.HassmicError, match="refused HomeHub's login voucher"):
        await client.vouch()
    assert sum(1 for c in env.echo.calls if c[1] == "/api/vouch/login") == 2  # one retry, then the reason


async def test_a_reused_counter_is_refused(env, monkeypatch):
    _hub, _drv, mgr = await _logged_in(env)
    monkeypatch.setattr(hassmic, "next_counter", lambda: "1764000000000001")
    status, _body = await mgr.web.call("GET", "/api/state")
    assert status == 200
    with pytest.raises(hassmic.HassmicError, match="does not accept HomeHub's login"):
        await mgr.web.call("GET", "/api/state")


async def test_a_wrong_answer_signature_is_rejected(env):
    _hub, _drv, mgr = await _logged_in(env)
    env.echo.forge = True
    with pytest.raises(hassmic.HassmicError, match="wrong signature"):
        await mgr.web.json("GET", "/api/state")


async def test_a_lost_approval_logs_in_again(env):
    _hub, _drv, mgr = await _logged_in(env)
    env.echo.clients.clear()  # pushed out of clients[], or revoked
    doc = await mgr.web.json("GET", "/api/mww")
    assert doc["models"] == [] and sum(1 for c in env.echo.calls if c[1] == "/api/vouch/login") == 2


async def test_switching_to_microwakeword_installs_the_models_first(env):
    hub, drv, _mgr = await _logged_in(env)
    drv.entry.options["echo_wake_models"] = ["hey_jarvis", "okay_nabu"]
    eid = _state(hub, "hassmic_wake_engine")[0].entity_id
    await hub.call_service("select", "select_option", {"entity_id": eid, "option": "microWakeWord"})
    assert env.echo.settings["wake_engine"] == "microwakeword"
    assert sorted(env.echo.models) == ["hey_jarvis", "okay_nabu"]
    assert hub.states.get(eid).state == "microWakeWord"
    _ent, st = _state(hub, "hassmic_wake_models")
    assert st.state == "hey_jarvis, okay_nabu" and st.attributes["missing"] == []
    # cached once in HomeHub's data dir
    assert sorted(os.listdir(os.path.join(hub.data_dir, "hassmic_wake_models"))) == [
        "hey_jarvis.json", "hey_jarvis.sha256", "hey_jarvis.tflite",
        "okay_nabu.json", "okay_nabu.sha256", "okay_nabu.tflite"]  # each with the digest of its whole download
    await hub.call_service("select", "select_option", {"entity_id": eid, "option": "Amazon"})
    assert env.echo.settings["wake_engine"] == "amazon" and hub.states.get(eid).state == "Amazon"


async def test_a_model_that_cannot_be_had_stops_the_switch_with_its_reason(env):
    hub, drv, _mgr = await _logged_in(env)
    drv.entry.options["echo_wake_models"] = ["hey_jarvis", "no_such_word"]
    eid = _state(hub, "hassmic_wake_engine")[0].entity_id
    with pytest.raises(HubError, match="no_such_word"):
        await hub.call_service("select", "select_option", {"entity_id": eid, "option": "microWakeWord"})
    assert env.echo.settings["wake_engine"] == "amazon"
    _ent, st = _state(hub, "hassmic_wake_models")
    assert "no_such_word" in st.attributes["reason"] and st.attributes["missing"] == ["no_such_word"]


async def test_online_updates_select_and_echo_ota(env):
    sat = {"entity_id": "assist_satellite.kitchen_echo", "unique_id": f"{MAC.upper()}-assist_satellite"}
    hub, drv = env.build(entities=[sat])
    mgr = await env.up(drv)
    hub.store.kv.pop("echo_ota", None)
    await mgr.bring_up()
    eid = _state(hub, "hassmic_online_updates")[0].entity_id
    assert echo_ota.echo_nodes(hub) == [drv.entry.entry_id]
    await echo_ota.ensure_channel(hub)  # what the hub's echo-ota loop (and the bring-up's nudge) runs
    assert env.echo.settings["online_updates"] == "release" and hub.states.get(eid).state == "Release"
    await hub.call_service("select", "select_option", {"entity_id": eid, "option": "Beta"})
    assert env.echo.settings["online_updates"] == "beta"


async def test_an_echo_with_a_screen_counts_its_timers_down_there(env):
    env.echo.settings["screen_timers"] = "off"  # the firmware's default
    hub, _drv, mgr = await _logged_in(env)
    ent, st = _state(hub, "hassmic_screen_timers")
    assert env.echo.settings["screen_timers"] == "on" and st.state == "On"
    # Turned off by the household: a reconnect does not turn it on again.
    await hub.call_service("select", "select_option", {"entity_id": ent.entity_id, "option": "Off"})
    await mgr.bring_up()
    assert env.echo.settings["screen_timers"] == "off" and hub.states.get(ent.entity_id).state == "Off"


async def test_an_echo_without_a_screen_has_no_such_setting(env):
    _hub, _drv, mgr = await _logged_in(env)
    assert mgr._entity("hassmic_screen_timers") is None


def _rings(echo, sound="default"):
    echo.settings.update(timer_sound=sound, timer_stop_any="off", timer_stop_from_others="off")


async def test_a_ring_leaves_room_to_be_told_to_stop(env):
    _rings(env.echo)
    _hub, _drv, mgr = await _logged_in(env)
    assert (env.echo.settings["timer_sound"], env.echo.settings["timer_stop_any"],
            env.echo.settings["timer_stop_from_others"]) == ("custom", "on", "on")
    with wave.open(io.BytesIO(env.echo.timer_wavs[0])) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 48000)
        pcm = w.readframes(w.getnframes())
    second = 2 * 48000
    assert len(pcm) == 4 * second and any(pcm[:second // 2]) and not any(pcm[second // 2:])
    # The household's own choice afterwards stands.
    env.echo.settings.update(timer_sound="bell", timer_stop_any="off")
    await mgr.bring_up()
    assert env.echo.settings["timer_sound"] == "bell" and env.echo.settings["timer_stop_any"] == "off"
    assert len(env.echo.timer_wavs) == 1


async def test_an_uploaded_timer_sound_is_kept(env):
    _rings(env.echo, "custom")
    await _logged_in(env)
    assert env.echo.timer_wavs == [] and env.echo.settings["timer_stop_any"] == "on"


class RingVoice:
    """The satellite as the ring sees it: two wake words of the household, and the "stop" model on offer."""

    ring_stop_word = "ring_stop"
    max_active_wake_words = 2

    def __init__(self) -> None:
        self.client = self
        self.active_wake_words = ["hey_jarvis", "alexa"]
        self.sent: list[list[str]] = []

    async def set_voice_assistant_configuration(self, ids):
        self.sent.append(list(ids))

    async def load_wake_words(self):
        pass


def _ringing(on):
    info = BinarySensorInfo(object_id="timer_ringing", key=70, name="Timer ringing")
    return info, BinarySensorState(key=70, state=on)


async def _settle(mgr):
    await asyncio.gather(*list(mgr._tasks))


async def test_a_bare_stop_is_heard_only_while_a_timer_rings(env, tmp_path):
    _models_dir(tmp_path, ("stop",))
    env.echo.models["hey_jarvis"] = own = {"wake_word": "Hey Jarvis", "size": 10, "cutoff": 0.97, "window": 5}
    env.echo.settings["wake_engine"] = "microwakeword"
    hub, drv, mgr = await _logged_in(env)
    assert env.echo.models["ring_stop"]["wake_word"] == "Stop ringing"
    assert "ring_stop" not in mgr.installed_models()
    drv.voice = voice = RingVoice()

    mgr.on_node_state(*_ringing(False))
    await _settle(mgr)
    assert voice.sent == []
    mgr.on_node_state(*_ringing(True))
    await _settle(mgr)
    assert voice.sent == [["hey_jarvis", "ring_stop"]]
    assert (own["cutoff"], own["window"]) == echo_timer_ring.RING_POINT  # a voice across the room gets through
    assert hub.store.kv[mgr._kv_key]["ring_before"] == {"words": ["hey_jarvis", "alexa"],
                                                        "models": {"hey_jarvis": [0.97, 5]}}
    await mgr.refresh()  # the regular check in the middle of a ring
    mgr.on_node_state(*_ringing(False))
    await _settle(mgr)
    assert voice.sent[-1] == ["hey_jarvis", "alexa"] and mgr.ring.before is None
    assert (own["cutoff"], own["window"]) == (0.97, 5)
    mgr.on_node_state(*_ringing(True))
    await _settle(mgr)
    assert mgr.ring.before["models"] == {"hey_jarvis": [0.97, 5]}  # not what the first ring used
    mgr.on_node_state(*_ringing(False))
    await _settle(mgr)
    assert hub.store.kv[mgr._kv_key]["ring_before"] is None


async def test_the_wake_words_come_back_after_a_restart_during_a_ring(env):
    _hub, drv, mgr = await _logged_in(env)
    drv.voice = voice = RingVoice()
    env.echo.models["hey_jarvis"] = own = {"wake_word": "Hey Jarvis", "size": 10, "cutoff": 0.7, "window": 4}
    mgr.ring.before = {"words": ["hey_jarvis", "alexa"], "models": {"hey_jarvis": [0.97, 5]}}
    mgr._save()
    mgr.ring.before = None
    mgr._restore()  # as a new HomeHub reads it
    await mgr.bring_up()
    assert voice.sent == [["hey_jarvis", "alexa"]] and (own["cutoff"], own["window"]) == (0.97, 5)


def test_the_light_ring_runs_out_with_the_timer():
    frames = echo_timer_light.countdown(120, 120, 12)
    assert sum(int(f.split(":")[0]) for f in frames) == pytest.approx(120_000, abs=50)
    lit = [sum(c != "000000" for c in f.split(":")[1].split(",")) for f in frames]
    assert lit[0] == 12 and lit[-1] == 1 and lit == sorted(lit, reverse=True)
    late = echo_timer_light.countdown(120, 25, 12)
    assert sum(int(f.split(":")[0]) for f in late) == pytest.approx(25_000, abs=50)
    assert sum(c != "000000" for c in late[0].split(":")[1].split(",")) == 3
    hours = echo_timer_light.countdown(7200, 7200, 12)
    assert max(int(f.split(":")[0]) for f in hours) <= 60_000 and len(hours) <= echo_timer_light.FRAMES_MAX


async def test_a_round_echo_counts_its_timers_down_on_its_ring(env):
    env.echo.settings["ring_live"] = "off"
    _rings(env.echo)
    _hub, drv, mgr = await _logged_in(env)
    assert env.echo.settings["ring_live"] == "on" and env.clients[0].disconnected  # it names the actions anew
    env.echo.settings["ring_live"] = "off"  # the household does not want it
    await mgr.bring_up()
    assert env.echo.settings["ring_live"] == "off"

    client, action = mgr.client, UserService(name="light_ring_animation", key=20, args=[])
    mgr.timer_light.attach([ARB_SERVICE, action])
    for i in range(12):
        drv._infos[(0, 80 + i)] = LightInfo(object_id=f"light_ring_led_{i + 1}", key=80 + i, name=f"LED {i + 1}")
    client.executed.clear()
    mgr.on_timer("started", "long", 600, 600, True)
    await _settle(mgr)
    mgr.on_timer("started", "short", 60, 60, True)
    await _settle(mgr)

    def length(sent):
        return sum(int(f.split(":")[0]) for f in sent["frames"]) / 1000

    assert [round(length(e)) for e in client.executed] == [600, 60]  # the one that ends first
    mgr.on_timer("cancelled", "short", 60, 50, False)
    await _settle(mgr)
    assert round(length(client.executed[-1])) == 600
    mgr.on_timer("cancelled", "long", 600, 500, False)
    await _settle(mgr)
    assert client.executed[-1]["frames"] == ["1:" + ",".join(["000000"] * 12)]
    sent = len(client.executed)
    mgr.on_timer("cancelled", "long", 600, 0, False)
    await _settle(mgr)
    assert len(client.executed) == sent


async def test_stop_presses_the_echos_own_button(env):
    _hub, drv, mgr = await _logged_in(env)
    drv._infos[(0, 71)] = ButtonInfo(object_id="stop_ringing", key=71, name="Stop ringing")
    mgr.ring.stop()
    assert env.clients[-1].buttons == [71]


async def test_online_updates_refused_by_the_echo_shows_why(env):
    hub, _drv, _mgr = await _logged_in(env)
    env.echo.github = False
    eid = _state(hub, "hassmic_online_updates")[0].entity_id
    with pytest.raises(HubError, match="GitHub cannot be reached"):
        await hub.call_service("select", "select_option", {"entity_id": eid, "option": "Release"})
    st = hub.states.get(eid)
    assert st.state == "Off" and "GitHub cannot be reached" in st.attributes["reason"]


# -- the microphone -------------------------------------------------------------------------------------------

async def test_a_dead_microphone_reboots_once_an_hour_and_tells_the_admins(env):
    hub, _drv, mgr = await _logged_in(env)
    now = [1_800_000_000.0]
    mgr.clock = lambda: now[0]
    mic = _state(hub, "hassmic_microphone")[0].entity_id

    assert await mgr.check_microphone() is False and hub.states.get(mic).state == "off"
    env.echo.log_lines += stamped(*[DEAD, REOPEN] * 6)
    assert await mgr.check_microphone() is True
    st = hub.states.get(mic)
    assert st.state == "on" and "micAsr delivers nothing" in st.attributes["reason"] and "rebooted" in st.attributes["reason"]
    assert env.echo.reboots == 1 and mgr.notices == []

    env.echo.log_lines += stamped("hassmic: started", *[DEAD, REOPEN] * 5)  # rebooted, and still deaf
    now[0] += 300
    assert await mgr.check_microphone() is True
    assert env.echo.reboots == 1 and len(mgr.notices) == 1
    notice = mgr.notices[0]
    assert notice["user"] == "@admins" and notice["audience"] == "parents" and "cannot hear" in notice["title"]
    env.echo.log_lines += stamped(DEAD, REOPEN)
    now[0] += 60
    await mgr.check_microphone()
    assert env.echo.reboots == 1 and len(mgr.notices) == 1  # one notice per episode

    env.echo.log_lines += stamped("voice: wake word heard")
    now[0] += 60
    assert await mgr.check_microphone() is False and hub.states.get(mic).state == "off"

    env.echo.log_lines += stamped(*[DEAD, REOPEN] * 4)
    now[0] += 3600
    assert await mgr.check_microphone() is True and env.echo.reboots == 2  # an hour later: the next reboot


async def test_a_hiccup_or_an_old_episode_is_not_a_dead_microphone(env):
    hub, _drv, mgr = await _logged_in(env)
    env.echo.log_lines += stamped(DEAD, REOPEN, "voice: listening")
    assert await mgr.check_microphone() is False
    env.echo.log_lines += stamped(*[DEAD, REOPEN] * 5)
    mgr.clock = lambda: 1_800_000_000.0
    assert await mgr.check_microphone() is True
    # nothing logged since the last look: a dead stream logs every few seconds, so this one recovered
    assert await mgr.check_microphone() is False
    assert hub.states.get(_state(hub, "hassmic_microphone")[0].entity_id).state == "off"


async def test_a_reboot_inside_the_hour_is_not_repeated_but_reported(env):
    _hub, _drv, mgr = await _logged_in(env)
    mgr.clock = lambda: 1_800_000_000.0
    mgr.last_reboot = 1_800_000_000.0 - 600  # rebooted for an earlier episode ten minutes ago
    env.echo.log_lines += stamped(*[DEAD, REOPEN] * 5)
    assert await mgr.check_microphone() is True
    assert env.echo.reboots == 0 and len(mgr.notices) == 1 and "within the last hour" in mgr.notices[0]["body"]


async def test_without_a_login_the_restart_button_reboots(env):
    _hub, _drv, mgr = await _logged_in(env)
    mgr.logged_in = False
    assert await mgr.reboot() == "Restart button"
    assert env.clients[-1].buttons == [RESTART.key]


def test_mic_dead_needs_repeats_at_the_end():
    m = hassmic.HassmicManager.mic_dead
    assert m(["a", DEAD, REOPEN, DEAD, REOPEN, DEAD]) == 3
    assert m([DEAD, REOPEN, DEAD]) == 0
    assert m([DEAD, REOPEN] * 3 + ["x"] * 10) == 0


# -- the authority and options --------------------------------------------------------------------------------

def test_authority_is_made_once_sealed_and_rotates_down():
    hub = make_hub("esphome")[0]
    hub.store = FakeStore()
    auth = hassmic.Authority.for_hub(hub)
    assert auth.net_id == hassmic.NET_ID_START and "net_key" not in repr(auth)
    del hub._hassmic_authority
    again = hassmic.Authority.for_hub(hub)
    assert again.net_key == auth.net_key and again.web_sk == auth.web_sk
    rotated = again.rotate(hub)
    assert rotated.net_id == hassmic.NET_ID_START - 1 and rotated.net_key != auth.net_key
    assert rotated.web_pk == auth.web_pk and hub._hassmic_authority is rotated


def test_no_store_means_no_network_key():
    hub = make_hub("esphome")[0]
    with pytest.raises(hassmic.HassmicError, match="no store"):
        hassmic.Authority.for_hub(hub)


def test_wake_models_option():
    assert hassmic.wake_models_option({}) == ["hey_jarvis", "okay_nabu", "hey_mycroft", "alexa"]
    assert hassmic.wake_models_option({"echo_wake_models": "okay_nabu, alexa,okay_nabu"}) == ["okay_nabu", "alexa"]
    with pytest.raises(hassmic.HassmicError):
        hassmic.wake_models_option({"echo_wake_models": ["../etc"]})


def test_manifest_validation():
    good = {"type": "micro", "wake_word": "Okay Nabu", "micro": {"probability_cutoff": 0.9, "feature_step_size": 10}}
    assert hassmic.validate_manifest("okay_nabu", json.dumps(good).encode())["wake_word"] == "Okay Nabu"
    for bad in ({**good, "type": "nano"}, {**good, "wake_word": ""}, {**good, "micro": {"probability_cutoff": 1.5}},
                {**good, "micro": {"probability_cutoff": 0.9, "feature_step_size": 20}}, {"wake_word": "x"}):
        with pytest.raises(hassmic.HassmicError):
            hassmic.validate_manifest("x", json.dumps(bad).encode())


def test_echo_wake_models_is_an_esphome_option():
    from services.homehub.entries import ENTRY_OPTIONS

    assert "echo_wake_models" in ENTRY_OPTIONS["esphome"]


# -- beacons over a real UDP socket ---------------------------------------------------------------------------

def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_the_scanner_probes_and_hears_answers():
    echo = FakeEcho("echo-den")
    probes: list[bytes] = []

    class Responder(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            probes.append(data)
            self.transport.sendto(echo.beacon(), addr)  # a real Echo broadcasts it to the arbitration port

    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(Responder, local_addr=("127.0.0.1", 0))
    try:
        port = transport.get_extra_info("sockname")[1]
        scanner = hassmic.BeaconScanner(bind_port=_free_udp_port(), target=("127.0.0.1", port))
        own = os.urandom(32)
        found = await scanner.scan(own, timeout=0.3)
    finally:
        transport.close()
    assert hassmic.parse_beacon(probes[0]).net == 0 and hassmic.parse_beacon(probes[0]).pub == own
    assert [(b.node, b.pub, b.ip) for b in found] == [("echo-den", echo.arb_pk, "127.0.0.1")]
    assert await scanner.scan(own) == found  # a fresh scan is shared for a few seconds


async def test_an_echo_adopted_unencrypted_is_given_a_key_saved_and_reconnected(monkeypatch):
    """Adoption used to give hassmic its key over plaintext, which it refuses: Echos ended up unencrypted."""
    import logging
    from types import SimpleNamespace

    from services.homehub import flows
    from services.homehub import hassmic as hm

    saved, dropped = [], []
    key = "a2V5LWZvci1hLXRlc3Qtb25seS1ub3QtcmVhbC0wMDA="

    async def provision(host, port, password=""):
        assert (host, port) == ("192.168.10.21", 6053)
        return key

    async def disconnect():
        dropped.append(True)

    monkeypatch.setattr(flows, "esphome_provision_noise_psk", provision)
    entry = SimpleNamespace(data={"host": "192.168.10.21", "port": 6053, "noise_psk": ""})
    driver = SimpleNamespace(noise_psk=None, host="192.168.10.21", port=6053, password="", entry=entry,
                             device_name="echo-test")
    mgr = hm.HassmicManager.__new__(hm.HassmicManager)
    mgr.driver = driver
    mgr.hub = SimpleNamespace(store=SimpleNamespace(save_config_entry=saved.append))
    mgr.client = SimpleNamespace(disconnect=disconnect)
    mgr.log = logging.getLogger("test")
    assert await mgr.ensure_encryption() is True
    assert driver.noise_psk == key and entry.data["noise_psk"] == key and saved == [entry] and dropped
    assert await mgr.ensure_encryption() is False  # encrypted now: nothing to do


async def test_an_echo_that_refuses_a_key_says_so(monkeypatch):
    import logging
    from types import SimpleNamespace

    from services.homehub import flows
    from services.homehub import hassmic as hm

    async def provision(host, port, password=""):
        return None

    monkeypatch.setattr(flows, "esphome_provision_noise_psk", provision)
    mgr = hm.HassmicManager.__new__(hm.HassmicManager)
    mgr.driver = SimpleNamespace(noise_psk=None, host="192.168.10.21", port=6053, password="",
                                 entry=SimpleNamespace(data={}), device_name="echo-test")
    mgr.hub, mgr.client, mgr.log = SimpleNamespace(store=None), None, logging.getLogger("test")
    with pytest.raises(hm.HassmicError, match="refused an encryption key"):
        await mgr.ensure_encryption()



async def test_a_model_sent_in_small_chunks_is_read_whole_and_a_short_one_refused(tmp_path):
    """The live download kept only the first chunk: 5512 of 57248 bytes, which the Echo then refused."""
    from aiohttp import web

    model = bytes(4) + b"TFL3" + bytes(range(256)) * 300
    manifest = json.dumps({"type": "micro", "wake_word": "Hey Test", "model": "hey_test.tflite", "version": 2,
                           "micro": {"probability_cutoff": 0.9, "sliding_window_size": 5,
                                     "feature_step_size": 10}}).encode()

    async def handler(request):
        name = request.match_info["name"]
        body = manifest if name.endswith(".json") else model
        resp = web.StreamResponse(headers={"Content-Length": str(len(body))})
        await resp.prepare(request)
        for i in range(0, len(body), 1000):  # many small chunks, as a CDN sends them
            await resp.write(body[i:i + 1000])
        return resp

    app = web.Application()
    app.router.add_get("/m/{name}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        cache = hassmic.WakeModelCache(str(tmp_path / "cache"), base_url=f"http://127.0.0.1:{port}/m")
        got_manifest, got_model = await cache.get("hey_test")
        assert got_model == model and got_manifest == manifest
    finally:
        await runner.cleanup()


async def test_a_truncated_cached_model_is_downloaded_again(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    manifest = json.dumps({"type": "micro", "wake_word": "Hey Test", "model": "hey_test.tflite", "version": 2,
                           "micro": {"probability_cutoff": 0.9, "sliding_window_size": 5,
                                     "feature_step_size": 10}}).encode()
    (cache_dir / "hey_test.json").write_bytes(manifest)
    (cache_dir / "hey_test.tflite").write_bytes(b"not a model")
    whole = bytes(4) + b"TFL3" + bytes(200)
    fetched = []

    async def fetch(self, url):
        fetched.append(url)
        return manifest if url.endswith(".json") else whole

    monkeypatch.setattr(hassmic.WakeModelCache, "_fetch", fetch)
    _, model = await hassmic.WakeModelCache(str(cache_dir)).get("hey_test")
    assert model == whole and len(fetched) == 2
    assert not hassmic.is_tflite(b"x" * 100) and hassmic.is_tflite(whole)


async def test_a_cut_off_model_with_a_good_header_is_not_trusted_from_the_cache(tmp_path, monkeypatch):
    """The live case: the first 5512 bytes of a 57248 byte model keep its TFL3 header."""
    whole = bytes(4) + b"TFL3" + bytes(range(256)) * 200
    manifest = json.dumps({"type": "micro", "wake_word": "Hey Test", "model": "hey_test.tflite", "version": 2,
                           "micro": {"probability_cutoff": 0.9, "sliding_window_size": 5,
                                     "feature_step_size": 10}}).encode()
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "hey_test.json").write_bytes(manifest)
    (cache_dir / "hey_test.tflite").write_bytes(whole[:5512])  # passes is_tflite, but is not whole
    assert hassmic.is_tflite(whole[:5512])
    fetched = []

    async def fetch(self, url):
        fetched.append(url)
        return manifest if url.endswith(".json") else whole

    monkeypatch.setattr(hassmic.WakeModelCache, "_fetch", fetch)
    cache = hassmic.WakeModelCache(str(cache_dir))
    _, model = await cache.get("hey_test")
    assert model == whole and len(fetched) == 2
    _, again = await cache.get("hey_test")  # now recorded whole: served from the cache
    assert again == whole and len(fetched) == 2
    cache.forget("hey_test")  # the Echo refused it: gone, downloaded next time
    assert not (cache_dir / "hey_test.tflite").exists() and not (cache_dir / "hey_test.sha256").exists()


async def test_a_gzipped_model_download_is_not_mistaken_for_a_short_one(tmp_path):
    """Live: GitHub sent hey_mycroft.json gzipped (264 bytes on the wire, 390 decoded)."""
    import gzip

    from aiohttp import web

    model = bytes(4) + b"TFL3" + bytes(range(256)) * 100
    manifest = json.dumps({"type": "micro", "wake_word": "Hey Test", "model": "hey_test.tflite", "version": 2,
                           "micro": {"probability_cutoff": 0.9, "sliding_window_size": 5,
                                     "feature_step_size": 10}}).encode()
    seen_encodings = []

    async def handler(request):
        seen_encodings.append(request.headers.get("Accept-Encoding"))
        body = manifest if request.match_info["name"].endswith(".json") else model
        packed = gzip.compress(body)
        return web.Response(body=packed, headers={"Content-Encoding": "gzip", "Content-Length": str(len(packed))})

    app = web.Application()
    app.router.add_get("/m/{name}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        got_manifest, got_model = await hassmic.WakeModelCache(
            str(tmp_path / "c"), base_url=f"http://127.0.0.1:{port}/m").get("hey_test")
        assert got_manifest == manifest and got_model == model
        assert set(seen_encodings) == {"identity"}
    finally:
        await runner.cleanup()


# -- wake word sensitivity ------------------------------------------------------------------------------------

def _published(cutoff: float = 0.97, window: int = 5, word: str = "Hey Jarvis") -> bytes:
    """A v2 manifest as ESPHome publishes it (hey_jarvis.json's fields)."""
    return json.dumps({"type": "micro", "wake_word": word, "author": "test", "website": "https://example.invalid/",
                       "model": "hey_jarvis.tflite", "trained_languages": ["en"], "version": 2,
                       "micro": {"probability_cutoff": cutoff, "feature_step_size": 10, "sliding_window_size": window,
                                 "tensor_arena_size": 22860, "minimum_esphome_version": "2024.7.0"}}).encode()


def test_sensitivity_levels_move_the_published_operating_point():
    assert hassmic.tuned(0.97, 5, "standard") == (0.97, 5)
    assert hassmic.tuned(0.97, 5, "more") == (0.94, 5)
    assert hassmic.tuned(0.97, 5, "most") == (0.91, 4)
    assert hassmic.tuned(0.9, 5, "more") == (0.87, 5)  # alexa
    assert hassmic.tuned(0.9, 5, "most") == (0.84, 4)
    assert hassmic.tuned(0.95, 5, "most") == (0.89, 4)  # hey_mycroft
    # never below the floor, and a model published below it is not lowered further
    assert hassmic.tuned(0.82, 5, "most") == (0.80, 4)
    assert hassmic.tuned(0.70, 3, "most") == (0.70, 3)
    assert hassmic.tuned(0.70, 2, "most") == (0.70, 2)
    # what hassmic takes: 0.50 to 0.99, two decimals
    assert hassmic.tuned(0.995, 5, "standard") == (0.99, 5)
    with pytest.raises(hassmic.HassmicError):
        hassmic.tuned(0.97, 5, "loudest")


def test_the_device_manifest_is_the_published_one_with_the_level_applied():
    published = _published()
    for level, (cutoff, window) in {"standard": (0.97, 5), "more": (0.94, 5), "most": (0.91, 4)}.items():
        raw = hassmic.device_manifest("hey_jarvis", published, level)
        doc = hassmic.validate_manifest("hey_jarvis", raw)  # hassmic's own rules still hold
        assert doc["micro"]["probability_cutoff"] == cutoff and doc["micro"]["sliding_window_size"] == window
        assert doc["micro"]["feature_step_size"] == 10 and doc["micro"]["tensor_arena_size"] == 22860
        assert doc["wake_word"] == "Hey Jarvis" and doc["model"] == "hey_jarvis.tflite" and doc["version"] == 2
        assert doc["homehub"] == {"sensitivity": level, "published_probability_cutoff": 0.97,
                                  "published_sliding_window_size": 5}
    # each level is a different manifest (its bytes, so any digest of it, change)
    assert len({hashlib.sha256(hassmic.device_manifest("hey_jarvis", published, lv)).hexdigest()
                for lv in hassmic.SENSITIVITY_OPTIONS}) == 3
    with pytest.raises(hassmic.HassmicError):
        hassmic.device_manifest("hey_jarvis", b"{}", "more")


def test_sensitivity_option_is_checked():
    assert hassmic.sensitivity_option({}) is None
    assert hassmic.sensitivity_option({"echo_wake_sensitivity": "most"}) == "most"
    assert hassmic.sensitivity_option({"echo_wake_sensitivity": "More sensitive"}) == "more"
    with pytest.raises(hassmic.HassmicError, match="loudest"):
        hassmic.sensitivity_option({"echo_wake_sensitivity": "loudest"})


def test_echo_wake_sensitivity_is_an_esphome_option():
    from services.homehub.entries import ENTRY_OPTIONS

    assert "echo_wake_sensitivity" in ENTRY_OPTIONS["esphome"]


def test_wake_detections_are_read_from_hassmic_log_lines():
    lines = [
        "2026-11-20 18:02:11.417Z (private) wake: Hey Jarvis (microwakeword, mean 241/255)",
        "boot+812.004 (private) wake: Alexa (microwakeword, mean 233/255, second wake word)",
        "2026-11-20 18:02:12.000Z voice: listening",
        "2026-11-20 18:02:13.000Z wake: Alexa (amazon)",  # Amazon's engine reports no probability
        "garbage wake: x (microwakeword, mean 9/255)",
    ]
    assert hassmic.parse_wake_detections(lines) == [
        {"at": "2026-11-20 18:02:11.417Z", "wake_word": "Hey Jarvis", "probability": 0.945, "second": False},
        {"at": "boot+812.004", "wake_word": "Alexa", "probability": 0.914, "second": True}]


async def _mww_echo(env, options=None):
    """An Echo on microWakeWord with hey_jarvis and okay_nabu installed at their published values."""
    hub, drv = env.build(options={"echo_wake_models": ["hey_jarvis", "okay_nabu"], **(options or {})})
    mgr = await env.up(drv)
    await mgr.bring_up()
    eid = _state(hub, "hassmic_wake_engine")[0].entity_id
    await hub.call_service("select", "select_option", {"entity_id": eid, "option": "microWakeWord"})
    return hub, drv, mgr


async def test_the_sensitivity_select_tunes_the_installed_models_without_an_upload(env, caplog):
    hub, drv, mgr = await _mww_echo(env)
    ent, st = _state(hub, "hassmic_wake_sensitivity")
    assert ent.entity_category == "config"
    assert st.state == "Standard" and st.attributes["options"] == ["Standard", "More sensitive", "Most sensitive"]
    assert st.attributes["managed"] is False and "accidental wake-ups" in st.attributes["warning"]
    assert env.echo.edits == []  # with no level chosen in HomeHub, nothing on the Echo is touched
    uploads = len(env.echo.manifests_added)

    caplog.set_level("INFO")
    await hub.call_service("select", "select_option", {"entity_id": ent.entity_id, "option": "More sensitive"})
    assert drv.entry.options["echo_wake_sensitivity"] == "more"
    assert {m: (v["cutoff"], v["window"]) for m, v in env.echo.models.items()} == {
        "hey_jarvis": (0.94, 5), "okay_nabu": (0.94, 5)}
    assert len(env.echo.manifests_added) == uploads  # the same .tflite stays: only the manifest's values change
    st = hub.states.get(ent.entity_id)
    assert st.state == "More sensitive" and st.attributes["managed"] is True and "reason" not in st.attributes
    assert st.attributes["models"]["hey_jarvis"] == {"cutoff": 0.94, "window": 5}
    assert "wake word sensitivity changed from not set to More sensitive" in caplog.text
    assert "hey_jarvis set to More sensitive: cutoff 0.97 -> 0.94" in caplog.text

    await hub.call_service("select", "select_option", {"entity_id": ent.entity_id, "option": "Most sensitive"})
    assert env.echo.models["hey_jarvis"]["cutoff"] == 0.91 and env.echo.models["hey_jarvis"]["window"] == 4
    assert "changed from More sensitive to Most sensitive" in caplog.text

    edits = len(env.echo.edits)
    await mgr.bring_up()  # reconciling an Echo already at its level sends nothing
    assert len(env.echo.edits) == edits

    await hub.call_service("select", "select_option", {"entity_id": ent.entity_id, "option": "Standard"})
    assert env.echo.models["hey_jarvis"]["cutoff"] == 0.97 and env.echo.models["hey_jarvis"]["window"] == 5
    # "Hey Jarvis" and the other wanted words are all still there
    assert sorted(env.echo.models) == ["hey_jarvis", "okay_nabu"]


async def test_a_model_installed_later_gets_this_echos_manifest(env):
    hub, drv = env.build(options={"echo_wake_models": ["hey_jarvis"], "echo_wake_sensitivity": "most"})
    mgr = await env.up(drv)
    await mgr.bring_up()
    eid = _state(hub, "hassmic_wake_engine")[0].entity_id
    await hub.call_service("select", "select_option", {"entity_id": eid, "option": "microWakeWord"})
    [manifest] = env.echo.manifests_added
    doc = json.loads(manifest)
    assert doc["micro"]["probability_cutoff"] == 0.91 and doc["micro"]["sliding_window_size"] == 4
    assert doc["homehub"]["sensitivity"] == "most"
    assert env.echo.models["hey_jarvis"]["cutoff"] == 0.91 and env.echo.edits == []  # right the first time
    assert _state(hub, "hassmic_wake_sensitivity")[1].state == "Most sensitive"


async def test_a_reconnect_puts_back_a_level_changed_on_the_echo(env):
    _hub, _drv, mgr = await _mww_echo(env, {"echo_wake_sensitivity": "more"})
    env.echo.models["hey_jarvis"]["cutoff"] = 0.97  # someone used the Echo's own settings page
    await mgr.bring_up()
    assert env.echo.models["hey_jarvis"]["cutoff"] == 0.94


async def test_an_unknown_sensitivity_is_refused_and_nothing_is_saved(env):
    hub, drv, _mgr = await _mww_echo(env)
    eid = _state(hub, "hassmic_wake_sensitivity")[0].entity_id
    with pytest.raises(HubError, match="not a wake word sensitivity"):
        await hub.call_service("select", "select_option", {"entity_id": eid, "option": "Loudest"})
    assert "echo_wake_sensitivity" not in drv.entry.options and env.echo.edits == []


async def test_a_refused_edit_is_shown_on_the_select(env):
    hub, _drv, _mgr = await _mww_echo(env)
    del env.echo.models["okay_nabu"]  # gone from the Echo after HomeHub listed it
    eid = _state(hub, "hassmic_wake_sensitivity")[0].entity_id
    with pytest.raises(HubError, match="okay_nabu"):
        await hub.call_service("select", "select_option", {"entity_id": eid, "option": "More sensitive"})
    assert "okay_nabu" in hub.states.get(eid).attributes["reason"]


async def test_recent_wake_detections_are_shown_with_their_probability(env):
    hub, _drv, mgr = await _mww_echo(env, {"echo_wake_sensitivity": "more"})
    env.echo.log_lines += stamped("(private) wake: Hey Jarvis (microwakeword, mean 243/255)", "voice: listening",
                                  "(private) wake: Okay Nabu (microwakeword, mean 251/255)")
    await mgr.check_microphone()
    await mgr.check_microphone()  # the same lines read again are not counted twice
    ent, st = _state(hub, "hassmic_wake_detections")
    assert ent.entity_category == "diagnostic" and st.state == "2"
    newest, oldest = st.attributes["detections"]
    assert oldest["wake_word"] == "Hey Jarvis" and oldest["probability"] == 0.953 and oldest["model"] == "hey_jarvis"
    assert oldest["cutoff"] == 0.94 and newest["wake_word"] == "Okay Nabu" and st.attributes["last"] == newest
    # kept with the Echo's state, so a HomeHub restart keeps them
    assert len(hub.store.kv[mgr._kv_key]["wake_detections"]) == 2


# -- wake word calibration ------------------------------------------------------------------------------------------

def test_the_level_previews_are_the_published_pair_moved_by_each_step():
    assert wake_calibration.level_previews(0.97, 5) == {
        "standard": {"cutoff": 0.97, "window": 5},
        "more": {"cutoff": 0.94, "window": 5},
        "most": {"cutoff": 0.91, "window": 4},
    }
    # A model published below a floor does not move further down; the preview still names the level.
    assert wake_calibration.level_previews(0.82, 3)["most"] == {"cutoff": 0.80, "window": 3}


def test_the_recommendation_follows_what_was_heard():
    rec = wake_calibration.recommend_sensitivity
    # A test that heard nothing: one step more sensitive, unless already at the top.
    assert rec([], "standard", tested=0)["level"] == "more" and rec([], "standard", tested=0)["changed"] is True
    assert rec([], "more", tested=0)["level"] == "most"
    assert rec([], "most", tested=0)["level"] == "most" and rec([], "most", tested=0)["changed"] is False
    # A test that heard the wake word: the level works, nothing changes.
    assert rec([{"wake_word": "Hey Jarvis"}], "more", tested=1)["changed"] is False
    assert rec([{"wake_word": "Hey Jarvis"}], "more", tested=3)["level"] == "more"
    # No test: only a long run of wake-ups in the recent history reads as "possibly too sensitive".
    assert rec([{}] * wake_calibration.FALSE_TRIGGER_COUNT, "more")["level"] == "standard"
    assert rec([{}] * wake_calibration.FALSE_TRIGGER_COUNT, "standard")["changed"] is False
    assert rec([{}] * (wake_calibration.FALSE_TRIGGER_COUNT - 1), "more")["level"] == "more"
    assert rec([], "standard")["changed"] is False


async def test_the_calibration_snapshot_previews_every_level_without_touching_the_echo(env):
    _hub, drv, mgr = await _mww_echo(env)
    edits, uploads = len(env.echo.edits), len(env.echo.manifests_added)
    snap = await wake_calibration.snapshot(mgr)
    assert snap["name"] == NODE and snap["title"] == "Kitchen Echo" and snap["engine"] == "microwakeword"
    assert snap["sensitivity"]["level"] is None and snap["sensitivity"]["managed"] is False
    assert [o["level"] for o in snap["sensitivity"]["options"]] == ["standard", "more", "most"]
    rows = {m["id"]: m for m in snap["models"]}
    assert sorted(rows) == ["hey_jarvis", "okay_nabu"]
    jarvis = rows["hey_jarvis"]
    assert jarvis["installed"] is True and jarvis["wanted"] is True and jarvis["name"] == "Hey Jarvis"
    assert jarvis["current"] == {"cutoff": 0.97, "window": 5}
    assert jarvis["published"] == {"cutoff": 0.97, "window": 5}
    assert jarvis["previews"] == {"standard": {"cutoff": 0.97, "window": 5},
                                  "more": {"cutoff": 0.94, "window": 5},
                                  "most": {"cutoff": 0.91, "window": 4}}
    assert snap["wanted"] == ["hey_jarvis", "okay_nabu"] and snap["installed"] == ["hey_jarvis", "okay_nabu"]
    assert snap["missing"] == [] and snap["detections"] == [] and snap["test"] is None
    assert snap["recommendation"]["level"] == "standard" and snap["recommendation"]["changed"] is False
    # Nothing moved on the Echo or in its entry: the preview only reads.
    assert len(env.echo.edits) == edits and len(env.echo.manifests_added) == uploads
    assert "echo_wake_sensitivity" not in drv.entry.options
    assert {m: (v["cutoff"], v["window"]) for m, v in env.echo.models.items()} == {
        "hey_jarvis": (0.97, 5), "okay_nabu": (0.97, 5)}


async def test_the_snapshot_shows_a_wanted_model_the_echo_lacks(env):
    _hub, _drv, mgr = await _mww_echo(env)
    del env.echo.models["okay_nabu"]  # gone from the Echo after HomeHub listed it
    await mgr.refresh()
    snap = await wake_calibration.snapshot(mgr)
    rows = {m["id"]: m for m in snap["models"]}
    assert sorted(rows) == ["hey_jarvis", "okay_nabu"]
    assert rows["okay_nabu"]["installed"] is False and rows["okay_nabu"]["wanted"] is True
    assert rows["okay_nabu"]["current"] is None and rows["okay_nabu"]["previews"] is not None
    assert snap["missing"] == ["okay_nabu"] and snap["installed"] == ["hey_jarvis"]


async def test_a_calibration_test_hears_the_wake_word_and_ends_at_its_deadline(env, monkeypatch):
    hub, _drv, mgr = await _mww_echo(env)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_POLL_S", 0.05)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_MIN_S", 0.1)
    session = await wake_calibration.start(mgr, 1.0)
    assert session.status == "running" and session.seconds == 1.0 and session.level is None
    env.echo.log_lines += stamped("(private) wake: Hey Jarvis (microwakeword, mean 243/255)")
    for _ in range(400):
        if mgr.calibration.status != "running":
            break
        await asyncio.sleep(0.02)
    session = mgr.calibration
    assert session.status == "done"  # ended at its deadline, on its own
    assert session.polls >= 1 and session.finished_at is not None
    [heard] = session.detections
    assert heard["wake_word"] == "Hey Jarvis" and heard["probability"] == 0.953
    assert heard["model"] == "hey_jarvis" and heard["cutoff"] == 0.97  # annotated as the detections sensor does
    pub = session.public()
    assert pub["status"] == "done" and pub["count"] == 1 and "remaining_s" not in pub
    assert pub["recommendation"]["level"] == "standard" and pub["recommendation"]["changed"] is False
    # What the test heard also joined the Echo's shared detection history and its sensor.
    assert len(mgr.detections) == 1
    assert _state(hub, "hassmic_wake_detections")[1].state == "1"
    # And the test changed no model values.
    assert env.echo.edits == []


async def test_a_calibration_test_that_hears_nothing_recommends_a_more_sensitive_level(env, monkeypatch):
    _hub, _drv, mgr = await _mww_echo(env, {"echo_wake_sensitivity": "standard"})
    monkeypatch.setattr(wake_calibration, "CALIBRATION_POLL_S", 0.05)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_MIN_S", 0.1)
    session = await wake_calibration.start(mgr, 0.5)
    for _ in range(400):
        if session.status != "running":
            break
        await asyncio.sleep(0.02)
    assert session.status == "done" and len(session.detections) == 0
    rec = session.public()["recommendation"]
    assert rec["level"] == "more" and rec["changed"] is True and "heard nothing" in rec["reason"]


async def test_a_calibration_test_is_stopped_once_and_cannot_run_twice(env, monkeypatch):
    _hub, _drv, mgr = await _mww_echo(env)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_POLL_S", 0.05)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_MIN_S", 0.1)
    session = await wake_calibration.start(mgr, 1.0)
    with pytest.raises(wake_calibration.CalibrationBusy, match="already running"):
        await wake_calibration.start(mgr)
    stopped = wake_calibration.stop(mgr)
    assert stopped is session and stopped.status == "stopped" and stopped.finished_at is not None
    await asyncio.sleep(0.1)  # let the cancelled runner finish
    assert session.task is not None and session.task.cancelled()
    assert wake_calibration.stop(mgr) is session  # stopping again changes nothing
    again = await wake_calibration.start(mgr, 0.5)  # a new test may start after the stop
    assert again is not session and again.status == "running"
    wake_calibration.stop(mgr)
    await asyncio.sleep(0.1)
    assert again.status == "stopped"


async def test_a_second_start_while_the_baseline_is_read_is_refused(env, monkeypatch):
    _hub, _drv, mgr = await _mww_echo(env)
    real = wake_calibration._log_lines
    racing = True

    async def slow(web):
        nonlocal racing
        lines = await real(web)
        if racing:  # another start claims the Echo while this one awaited its baseline read
            racing = False
            winner = await wake_calibration.start(mgr, 30)
            assert mgr.calibration is winner and winner.status == "running"
        return lines

    monkeypatch.setattr(wake_calibration, "_log_lines", slow)
    with pytest.raises(wake_calibration.CalibrationBusy, match="already running"):
        await wake_calibration.start(mgr, 30)
    assert mgr.calibration is not None and mgr.calibration.status == "running"  # the first winner kept its Echo
    wake_calibration.stop(mgr)
    await asyncio.sleep(0)


async def test_a_calibration_test_fails_when_the_echo_stops_answering(env, monkeypatch):
    _hub, _drv, mgr = await _mww_echo(env)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_POLL_S", 0.05)
    monkeypatch.setattr(wake_calibration, "CALIBRATION_MIN_S", 0.1)
    session = await wake_calibration.start(mgr, 1.0)

    async def refused(method, path, **kwargs):
        return 500, b""

    monkeypatch.setattr(mgr.web, "call", refused)
    for _ in range(400):
        if session.status != "running":
            break
        await asyncio.sleep(0.02)
    assert session.status == "failed"
    assert session.error is not None and "answered 500" in session.error
    assert session.finished_at is not None and session.polls >= 1


async def test_calibration_refuses_when_the_echo_is_not_reachable(env):
    _hub, drv = env.build()
    mgr = await env.up(drv)  # connected, but never brought up: no settings API login
    with pytest.raises(hassmic.HassmicError, match="not logged in"):
        await wake_calibration.start(mgr)
    with pytest.raises(hassmic.HassmicError):
        await wake_calibration.apply(mgr, sensitivity="more")
    assert mgr.calibration is None  # nothing was started or saved for an unreachable Echo


async def test_applying_goes_through_the_device_pages_own_paths_and_reads_back(env):
    hub, drv, mgr = await _mww_echo(env, {"echo_wake_models": ["hey_jarvis"]})
    result = await wake_calibration.apply(mgr, sensitivity="More sensitive",
                                          models=["hey_jarvis", "okay_nabu"])
    assert result["applied"] == {"sensitivity": "more", "models": ["hey_jarvis", "okay_nabu"],
                                 "added": ["okay_nabu"]}
    # The models went on through the entry option and /api/mww/add, the level through the select's own path.
    assert drv.entry.options["echo_wake_models"] == ["hey_jarvis", "okay_nabu"]
    assert drv.entry.options["echo_wake_sensitivity"] == "more"
    assert {m: (v["cutoff"], v["window"]) for m, v in env.echo.models.items()} == {
        "hey_jarvis": (0.94, 5), "okay_nabu": (0.94, 5)}
    assert _state(hub, "hassmic_wake_sensitivity")[1].state == "More sensitive"
    readback = result["readback"]
    assert readback["sensitivity"]["level"] == "more" and readback["sensitivity"]["managed"] is True
    assert readback["missing"] == [] and len(readback["models"]) == 2
    assert all(m["current"] == {"cutoff": 0.94, "window": 5} for m in readback["models"])
    # The level is also accepted as its key, and a second apply of the same values changes nothing on the Echo.
    edits = len(env.echo.edits)
    result = await wake_calibration.apply(mgr, sensitivity="most")
    assert result["applied"]["sensitivity"] == "most" and result["applied"]["added"] == []
    assert env.echo.models["hey_jarvis"]["cutoff"] == 0.91 and env.echo.models["hey_jarvis"]["window"] == 4
    assert len(env.echo.edits) > edits


async def test_applying_a_bad_choice_is_refused_and_nothing_is_saved(env):
    _hub, drv, mgr = await _mww_echo(env)
    before = dict(drv.entry.options)
    with pytest.raises(HubError, match="not a wake word sensitivity"):
        await wake_calibration.apply(mgr, sensitivity="Loudest")
    with pytest.raises(HubError, match="not a model id"):
        await wake_calibration.apply(mgr, models=["Bad Model!"])
    with pytest.raises(HubError, match="must be a list"):
        await wake_calibration.apply(mgr, models="hey_jarvis")
    with pytest.raises(HubError, match="nothing to apply"):
        await wake_calibration.apply(mgr)
    assert drv.entry.options == before and env.echo.edits == []


async def test_a_bad_calibration_window_is_refused(env):
    _hub, _drv, mgr = await _mww_echo(env)
    for bad in ("long", True, [30], float("nan")):
        with pytest.raises(HubError, match="number of seconds"):
            await wake_calibration.start(mgr, bad)
    assert mgr.calibration is None


async def test_the_calibration_api_is_admin_only_and_answers_what_the_echo_reports(env, tmp_path):
    from cryptography.fernet import Fernet
    from httpx import ASGITransport, AsyncClient

    from services.homehub.api import build_app
    from services.homehub.auth import Auth
    from services.homehub.runtime import Runtime
    from services.homehub.store import Store

    hub, drv, mgr = await _mww_echo(env)
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    app = build_app(Runtime(hub, store), Auth(store, "calibration-secret"))
    admin = {"Authorization": "Bearer calibration-secret"}
    base = f"/hub/echoes/{drv.entry.entry_id}/wake_calibration"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://hub.test") as c:
        assert (await c.get(base)).status_code == 401  # no credentials
        assert (await c.get(base, headers={"Authorization": "Bearer wrong"})).status_code == 401
        r = await c.get(base, headers=admin)
        assert r.status_code == 200
        cal = r.json()["calibration"]
        assert cal["name"] == NODE and cal["sensitivity"]["managed"] is False
        assert (await c.get("/hub/echoes/entry-nope/wake_calibration", headers=admin)).status_code == 404
        r = await c.post(f"{base}/test", headers=admin, json={"seconds": 6})
        assert r.status_code == 200 and r.json()["session"]["status"] == "running"
        # One test at a time; the status and the stop answer for it.
        assert (await c.post(f"{base}/test", headers=admin, json={"seconds": 6})).status_code == 409
        r = await c.get(f"{base}/test", headers=admin)
        assert r.status_code == 200 and r.json()["session"]["status"] == "running"
        r = await c.post(f"{base}/test/stop", headers=admin)
        assert r.status_code == 200 and r.json()["session"]["status"] == "stopped"
        r = await c.post(f"{base}/apply", headers=admin, json={"sensitivity": "Most sensitive"})
        assert r.status_code == 200
        assert r.json()["applied"]["sensitivity"] == "most"
        assert r.json()["readback"]["sensitivity"]["level"] == "most"
        assert env.echo.models["hey_jarvis"]["cutoff"] == 0.91
        # Bad choices are refused with HomeHub's own words, and nothing is saved.
        r = await c.post(f"{base}/apply", headers=admin, json={"sensitivity": "Loudest"})
        body = r.json()  # the app answers refusals as {"message": ...}
        assert r.status_code == 400 and "not a wake word sensitivity" in str(body.get("message", "")), body
        assert (await c.post(f"{base}/apply", headers=admin, json={})).status_code == 400
        assert (await c.post(f"{base}/apply", headers=admin, json={"models": "hey_jarvis"})).status_code == 400
        assert (await c.post(f"{base}/test", headers=admin, json={"seconds": "long"})).status_code == 400
        assert (await c.post(f"{base}/apply", headers=admin, json=[1, 2])).status_code == 400
    wake_calibration.stop(mgr)
    await asyncio.sleep(0)
