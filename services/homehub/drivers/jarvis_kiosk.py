"""Jarvis Android kiosk satellites: a HomeHub WebSocket hub for kiosk satellites.

Kiosk satellites (Jarvis Android kiosks) open one persistent WS to
``WS /hub/kiosk/ws``, send a ``hello`` announcing ``node``/``name``/``area``/
``sendspin_client_id``/``capabilities``, then stream ``state`` updates and
peer-to-peer relays (``timer_stop_all``, ``duck``). The hub registers each
kiosk as a device (``Jarvis`` / ``Jarvis Android Kiosk``) with satellite,
do-not-disturb, mute, drop-in and end-drop-in entities, and exposes entity
services (``assist_satellite.announce``, ``switch.turn_on`` ...,
``jarvis_kiosk.drop_in``) that drive the kiosk back over the WS.

Kiosk entity services (``assist_satellite.announce``, ``switch.turn_on`` ...)
are not registered on the hub: :meth:`Hub.call_service` dispatches them
per-entity through ``_dispatch_entities`` -> ``driver.async_call``, so ESPHome's
``assist_satellite``/``switch``/``button`` entities keep their own drivers and
only the kiosk's own entities reach this hub over the WS. The only hub-registered
action is ``jarvis_kiosk.drop_in``, addressed by source node, never by entity.
"""
from __future__ import annotations

import contextlib
import logging
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from services.homehub import flows
from services.homehub.bluetooth import Advertisement
from services.homehub.core import (
    UNAVAILABLE,
    ConfigEntry,
    Driver,
    EntityEntry,
    Hub,
    ServiceCall,
    ServiceNotFound,
)

log = logging.getLogger("homehub.jarvis_kiosk")

DOMAIN = "jarvis_kiosk"
PLATFORM = "jarvis_kiosk"
ENTRY_ID = "jarvis_kiosk_hub"
ENTRY_TITLE = "Jarvis Kiosk Hub"

MANUFACTURER = "Jarvis"
MODEL = "Jarvis Android Kiosk"

IDENTIFIER_DOMAIN = "jarvis_kiosk"

_ASSIST_DOMAIN = "assist_satellite"
_SWITCH_DOMAIN = "switch"
_BUTTON_DOMAIN = "button"

#: entity kind -> (domain, suffix)
_KIND_SUFFIX = {
    "satellite": (_ASSIST_DOMAIN, ""),
    "dnd": (_SWITCH_DOMAIN, "_do_not_disturb"),
    "mute": (_SWITCH_DOMAIN, "_mute"),
    "drop_in": ("sensor", "_drop_in"),
    "drop_in_with": ("sensor", "_drop_in_with"),
    "end_drop_in": (_BUTTON_DOMAIN, "_end_drop_in"),
}

#: Kiosk assist states the hub mirrors onto the satellite entity.
ASSIST_STATES = frozenset({"idle", "listening", "thinking", "speaking"})
#: Drop-in sensor states.
DROP_IN_STATES = frozenset({"idle", "calling", "ringing", "connected"})


def _slug(node: str) -> str:
    return flows.slugify(node or "kiosk")


def _entity_id(domain: str, slug: str, suffix: str) -> str:
    return f"{domain}.{slug}{suffix}"


class KioskConnection:
    """One live WS connection from a kiosk satellite."""

    def __init__(
        self,
        hub: Hub,
        websocket: WebSocket,
        node: str,
        name: str,
        area: str,
        sendspin_client_id: str,
        capabilities: list[str],
    ) -> None:
        self.hub = hub
        self.ws = websocket
        self.node = node
        self.name = name or node
        self.area = area or ""
        self.sendspin_client_id = sendspin_client_id or ""
        self.capabilities = list(capabilities or [])
        self.slug = _slug(node)
        self.device_id: str | None = None
        #: entity_id -> EntityEntry for this kiosk.
        self.entities: dict[str, EntityEntry] = {}
        #: kind -> entity_id
        self.by_kind: dict[str, str] = {}
        #: live mirrored state values.
        self.assist_state = "idle"
        self.dnd = False
        self.muted = False
        self.drop_in_state = "idle"
        self.drop_in_with: str = ""
        self.connected = True

    # -- registration ---------------------------------------------------------

    async def register(self, driver: Driver) -> None:
        """Register (or re-register, idempotently) this kiosk's device + entities."""
        hub = self.hub
        identifiers = [[IDENTIFIER_DOMAIN, self.node]]
        dev = driver.ensure_device(
            self.name,
            identifiers=identifiers,
            reuse_single=False,  # each kiosk is its own device, never folded into another
            manufacturer=MANUFACTURER,
            model=MODEL,
        )
        self.device_id = dev.id
        # The area is a device-entry field, not a confirm_device info field.
        dev.area_id = self.area or None
        hub._save("device", dev)
        if dev.area_id:
            from services.homehub.core import propagate_inherited_area

            propagate_inherited_area(hub, dev.id)
        # Re-confirm the device info as the kiosk's own on every (re)connect.
        driver.confirm_device(
            dev.id,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )

        def add(kind: str) -> None:
            domain, suffix = _KIND_SUFFIX[kind]
            eid = _entity_id(domain, self.slug, suffix)
            ent = driver.ensure_entity(domain, eid.split(".", 1)[1], device=dev)
            # ensure_entity builds entity_id from name; force the canonical id.
            old_id = ent.entity_id
            ent.entity_id = eid
            hub.entities.pop(old_id, None)
            hub.entities[eid] = ent
            ent.device_id = dev.id
            self.entities[eid] = ent
            self.by_kind[kind] = eid

        add("satellite")
        add("dnd")
        add("mute")
        add("drop_in")
        add("drop_in_with")
        add("end_drop_in")

        self._publish_all()

        # Tell Music Assistant a Sendspin player matching this kiosk joins its device.
        await self._link_sendspin(driver)
        hub.bus.fire("device_registry_updated", {"action": "update", "device_id": dev.id})

    def _publish_all(self) -> None:
        hub = self.hub
        area = self.area
        for eid, state, extra in (
            (self.by_kind["satellite"], self.assist_state, {}),
            (self.by_kind["dnd"], "on" if self.dnd else "off", {}),
            (self.by_kind["mute"], "on" if self.muted else "off", {}),
            (self.by_kind["drop_in"], self.drop_in_state, {"drop_in_with": self.drop_in_with}),
            (self.by_kind["drop_in_with"], self.drop_in_with, {}),
            (self.by_kind["end_drop_in"], "unknown", {}),
        ):
            ent = hub.entities.get(eid)
            attrs = {"friendly_name": hub.friendly_name(ent)}
            if area:
                attrs["area"] = area
            hub.publish(eid, state, {**attrs, **extra})

    # -- sendspin / music assistant ------------------------------------------

    async def _link_sendspin(self, driver: Driver) -> None:
        """Move a Sendspin music_assistant media_player matching this kiosk onto its device.

        Matches by player id (unique_id == sendspin_client_id) or by name (the
        kiosk's name / node), then fires entity_registry_updated so Music
        Assistant's device_registry_updated listener re-links on its side too.
        Never blocks registration.
        """
        hub = self.hub
        want = {self.sendspin_client_id, self.node, self.name}
        want = {w for w in want if w}
        if not want:
            return
        slug_want = {flows.slugify(w) for w in want}
        changed = False
        for ent in list(hub.entities.values()):
            if ent.domain != "media_player" or ent.platform != "music_assistant":
                continue
            if ent.device_id == self.device_id:
                continue
            pid = ent.unique_id or ""
            friendly = (ent.name or "").lower()
            match = bool(pid and (pid in want or flows.slugify(pid) in slug_want))
            if not match and friendly:
                match = any(w.lower() == friendly or flows.slugify(w) == friendly for w in want)
            if not match:
                continue
            ent.device_id = self.device_id
            with contextlib.suppress(Exception):
                hub._save("entity", ent)
            hub.bus.fire("entity_registry_updated", {"action": "update", "entity_id": ent.entity_id})
            changed = True
        if changed:
            log.info("jarvis_kiosk: %s: Sendspin player(s) joined kiosk device %s", self.node, self.device_id)

    # -- WS I/O ---------------------------------------------------------------

    async def send_json(self, payload: dict[str, Any]) -> bool:
        if not self.connected or self.ws is None:
            return False
        try:
            await self.ws.send_json(payload)
            return True
        except (WebSocketDisconnect, Exception):
            self.connected = False
            return False

    async def send(self, message_type: str, **fields: Any) -> bool:
        payload = {"type": message_type, **fields}
        return await self.send_json(payload)

    # -- state mirrors --------------------------------------------------------

    def apply_state(self, data: dict[str, Any]) -> None:
        """Apply an inbound ``state`` message from the kiosk."""
        if "assist_state" in data and str(data["assist_state"]) in ASSIST_STATES:
            self.assist_state = str(data["assist_state"])
        if "dnd" in data:
            self.dnd = bool(data["dnd"])
        if "muted" in data:
            self.muted = bool(data["muted"])
        if "drop_in_state" in data and str(data["drop_in_state"]) in DROP_IN_STATES:
            self.drop_in_state = str(data["drop_in_state"])
        if "drop_in_with" in data:
            self.drop_in_with = str(data.get("drop_in_with") or "")
        self._publish_all()

    # -- service lookup -------------------------------------------------------

    def entity_ids(self) -> list[str]:
        return list(self.entities)


class JarvisKioskHub:
    """Manager for all connected Jarvis kiosk satellites."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.kiosks: dict[str, KioskConnection] = {}  # node -> KioskConnection
        self.entity_to_kiosk: dict[str, KioskConnection] = {}
        self._driver: Driver | None = None
        self._started = False

    # -- lifecycle ------------------------------------------------------------

    def ensure_driver(self) -> Driver:
        """Register the single jarvis_kiosk entry/driver once, idempotently."""
        if self._started:
            return self._driver  # type: ignore[return-value]
        hub = self.hub
        entry = ConfigEntry(
            entry_id=ENTRY_ID,
            domain=DOMAIN,
            title=ENTRY_TITLE,
            source="system",
            unique_id=ENTRY_ID,
        )
        hub.config_entries[ENTRY_ID] = entry
        driver = JarvisKioskDriver(hub, entry, manager=self)
        hub.drivers[ENTRY_ID] = driver
        self._driver = driver
        self._started = True
        self._register_services()
        # Subscribe once: Sendspin players that only appear in the registry after
        # a kiosk said hello still join that kiosk's device.
        self._entity_updated_unsub = self.hub.bus.subscribe(
            self._on_entity_registry_updated, "entity_registry_updated")
        log.info("jarvis_kiosk: hub manager registered (%s)", ENTRY_ID)
        return driver

    def _register_services(self) -> None:
        hub = self.hub
        # Only the kiosk's own action is registered straight on the hub: it is
        # addressed by source node, never by entity, so it cannot shadow
        # another integration's entities. assist_satellite/switch/button run
        # per-entity through Hub._dispatch_entities -> driver.async_call, so
        # ESPHome's assist_satellite/switch/button entities keep their own drivers.
        hub.register_service(DOMAIN, "drop_in", self._svc_drop_in)

    def _kiosk_for_entity(self, entity_id: str) -> KioskConnection | None:
        return self.entity_to_kiosk.get(entity_id)

    def _kiosk_for_node(self, node: str) -> KioskConnection | None:
        return self.kiosks.get(node)

    def _kind_of(self, entity_id: str) -> str | None:
        conn = self._kiosk_for_entity(entity_id)
        if conn is None:
            return None
        for kind, eid in conn.by_kind.items():
            if eid == entity_id:
                return kind
        return None

    def _rebuild_entity_index(self) -> None:
        self.entity_to_kiosk = {}
        for conn in self.kiosks.values():
            for eid in conn.entities:
                self.entity_to_kiosk[eid] = conn

    # -- registry updates -----------------------------------------------------

    async def _on_entity_registry_updated(self, event_type: str, event: dict[str, Any]) -> None:
        """Re-link Sendspin players discovered after a kiosk said hello.

        A ``music_assistant`` ``media_player`` matching a connected kiosk (by
        Sendspin client id, node or name) joins that kiosk's device even when it
        was created or updated in the registry after the kiosk's ``hello``.
        """
        driver = self._driver
        if driver is None:
            return
        entity_id = str((event or {}).get("entity_id") or "")
        ent = self.hub.entities.get(entity_id) if entity_id else None
        if ent is None or (ent.domain, ent.platform) != ("media_player", "music_assistant"):
            return
        for conn in list(self.kiosks.values()):
            await conn._link_sendspin(driver)

    # -- service handlers -----------------------------------------------------

    async def _svc_drop_in(self, hub: Hub, call: ServiceCall) -> Any:
        data = call.data or {}
        source = str(data.get("source") or "")
        target = str(data.get("target") or "")
        target_kind = str(data.get("target_kind") or "echo")
        room = str(data.get("room") or "")
        if not source or not target:
            raise ServiceNotFound("jarvis_kiosk.drop_in needs source and target")
        conn = self._kiosk_for_node(source)
        if conn is None:
            raise ServiceNotFound(f"jarvis_kiosk.drop_in: source kiosk {source!r} not connected")
        await conn.send("start_drop_in", target=target, target_kind=target_kind, room=room)
        return None

    # -- device list ----------------------------------------------------------

    def devices_list(self) -> list[dict[str, Any]]:
        out = []
        for conn in self.kiosks.values():
            out.append(
                {
                    "node": conn.node,
                    "name": conn.name,
                    "area": conn.area,
                    "connected": conn.connected,
                    "assist_state": conn.assist_state,
                    "dnd": conn.dnd,
                    "muted": conn.muted,
                    "drop_in_state": conn.drop_in_state,
                    "drop_in_with": conn.drop_in_with or None,
                    "sendspin_client_id": conn.sendspin_client_id or None,
                    "capabilities": list(conn.capabilities),
                    "entity_ids": conn.entity_ids(),
                    "device_id": conn.device_id,
                }
            )
        return out

    # -- WS connection --------------------------------------------------------

    async def handle_connection(self, websocket: WebSocket) -> None:
        """Run one authenticated kiosk WS connection (caller already accepted)."""
        driver = self.ensure_driver()
        conn: KioskConnection | None = None
        try:
            while True:
                try:
                    message = await websocket.receive_json()
                except WebSocketDisconnect:
                    return
                except Exception:
                    continue
                if not isinstance(message, dict):
                    continue
                mtype = str(message.get("type") or "")
                if mtype == "hello":
                    conn = await self._on_hello(websocket, message, driver)
                elif conn is None:
                    continue
                elif mtype == "state":
                    conn.apply_state(message)
                elif mtype == "timer_stop_all":
                    await self._relay("timer_stop_all", conn.node, {"from": conn.node}, exclude=conn)
                elif mtype == "duck":
                    active = bool(message.get("active"))
                    await self._relay("duck", conn.node, {"active": active, "from": conn.node}, exclude=conn)
                elif mtype == "ping":
                    await conn.send("pong")
                elif mtype == "ble_adv":
                    self._ingest_ble_adv(conn, message)
        except WebSocketDisconnect:
            return
        finally:
            if conn is not None:
                await self._disconnect(conn, websocket)

    async def _on_hello(
        self, websocket: WebSocket, message: dict[str, Any], driver: Driver
    ) -> KioskConnection:
        node = str(message.get("node") or "").strip()
        name = str(message.get("name") or node)
        area = str(message.get("area") or "")
        sendspin_client_id = str(message.get("sendspin_client_id") or "")
        capabilities = message.get("capabilities") or []
        if not isinstance(capabilities, list):
            capabilities = []
        if not node:
            raise ValueError("hello requires a node")

        # Idempotent reconnect: reuse an existing connection's device/entities.
        old = self.kiosks.get(node)
        if old is not None:
            old_ws = old.ws
            old.connected = True
            old.ws = websocket
            old.name = name
            old.area = area or old.area
            old.sendspin_client_id = sendspin_client_id or old.sendspin_client_id
            old.capabilities = list(capabilities)
            old.assist_state = old.assist_state or "idle"
            if "ble_scan" in old.capabilities:
                self._register_ble_scanner(old)
            else:
                self._drop_ble_scanner(old)
            old._publish_all()
            await old._link_sendspin(driver)
            self.hub.bus.fire("device_registry_updated", {"action": "update", "device_id": old.device_id})
            self._rebuild_entity_index()
            # Supersede the previous socket cleanly, before it can tear the new
            # live connection down or mark the entities unavailable.
            if old_ws is not None and old_ws is not websocket:
                try:
                    await old_ws.close(code=1000, reason="superseded")
                except Exception:
                    log.exception("jarvis_kiosk: %s: closing superseded WS failed", node)
            await old.send("hello_ack", node=node)
            return old

        conn = KioskConnection(self.hub, websocket, node, name, area, sendspin_client_id, capabilities)
        await conn.register(driver)
        self.kiosks[node] = conn
        self._rebuild_entity_index()
        if "ble_scan" in conn.capabilities:
            self._register_ble_scanner(conn)
        await conn.send("hello_ack", node=node)
        log.info("jarvis_kiosk: %s connected (device %s)", node, conn.device_id)
        return conn

    async def _disconnect(self, conn: KioskConnection, websocket: WebSocket | None = None) -> None:
        # A superseded socket never tears down the newer live connection it was
        # replaced by, and never marks its entities unavailable.
        if websocket is not None and conn.ws is not websocket:
            return
        conn.connected = False
        self._drop_ble_scanner(conn)
        if conn.node in self.kiosks:
            del self.kiosks[conn.node]
        self._rebuild_entity_index()
        # Mark entities unavailable but keep device + registry entries for reconnect.
        for eid, ent in list(conn.entities.items()):
            try:
                cur = self.hub.states.get(eid)
                attrs = dict(cur.attributes) if cur else {}
                attrs["friendly_name"] = ent.name or conn.name
                self.hub.publish(ent, UNAVAILABLE, attrs)
            except Exception:
                log.exception("jarvis_kiosk: %s: marking %s unavailable failed", conn.node, eid)
        log.info("jarvis_kiosk: %s disconnected (entities left unavailable)", conn.node)

    # -- bluetooth scanner --------------------------------------------------------

    def _ble_scanner_id(self, node: str) -> str:
        return f"kiosk_{_slug(node)}"

    def _ensure_bluetooth(self) -> Any:
        return getattr(self.hub, "bluetooth", None)

    def _register_ble_scanner(self, conn: KioskConnection) -> None:
        """Register (or refresh) this kiosk as a passive BLE scanner on the hub bus."""
        mgr = self._ensure_bluetooth()
        if mgr is None:
            return
        sid = self._ble_scanner_id(conn.node)
        sc = mgr.add_scanner(sid, "jarvis_kiosk", conn.name, source=conn.node,
                             device_id=conn.device_id)
        sc.mode = "passive"
        sc.connected = True

    def _drop_ble_scanner(self, conn: KioskConnection) -> None:
        """Mark this kiosk's BLE scanner disconnected on the hub bus."""
        mgr = self._ensure_bluetooth()
        if mgr is None:
            return
        mgr.scanner_gone(self._ble_scanner_id(conn.node), "disconnected")

    @staticmethod
    def _hex_map_int_keys(value: Any) -> dict:
        """Convert {company_id: hex_str} -> {int: bytes} (manufacturer data)."""
        out: dict = {}
        if not isinstance(value, dict):
            return out
        for key, hex_str in value.items():
            try:
                company_id = int(key)
            except (TypeError, ValueError):
                try:
                    company_id = int(str(key), 16)
                except (TypeError, ValueError):
                    continue
            if not isinstance(hex_str, str):
                continue
            try:
                out[company_id] = bytes.fromhex(hex_str)
            except ValueError:
                continue
        return out

    @staticmethod
    def _hex_map_str_keys(value: Any) -> dict:
        """Convert {uuid: hex_str} -> {str: bytes} (service data)."""
        out: dict = {}
        if not isinstance(value, dict):
            return out
        for key, hex_str in value.items():
            if not isinstance(key, str):
                continue
            if not isinstance(hex_str, str):
                continue
            try:
                out[key] = bytes.fromhex(hex_str)
            except ValueError:
                continue
        return out

    def _parse_ble_item(self, conn: KioskConnection, item: Any, sid: str, t: float) -> Advertisement | None:
        """Parse one ``ble_adv`` batch entry into an Advertisement, or None if malformed."""
        if not isinstance(item, dict):
            return None
        address = item.get("address")
        if not isinstance(address, str) or not address:
            return None
        rssi = item.get("rssi")
        if not isinstance(rssi, int) or isinstance(rssi, bool):
            return None
        rssi = max(-127, min(20, rssi))
        name = item.get("name")
        if name is not None and not isinstance(name, str):
            name = None
        manufacturer_data = self._hex_map_int_keys(item.get("manufacturer_data"))
        service_data = self._hex_map_str_keys(item.get("service_data"))
        service_uuids = item.get("service_uuids")
        if not isinstance(service_uuids, list):
            service_uuids = []
        else:
            service_uuids = [str(u) for u in service_uuids if isinstance(u, str)]
        tx_power = item.get("tx_power")
        if tx_power is not None and (not isinstance(tx_power, int) or isinstance(tx_power, bool)):
            tx_power = None
        return Advertisement(
            address=address, rssi=rssi, scanner_id=sid, time=t,
            name=name, manufacturer_data=manufacturer_data, service_data=service_data,
            service_uuids=service_uuids, tx_power=tx_power)

    def _ingest_ble_adv(self, conn: KioskConnection, message: dict[str, Any]) -> None:
        """Ingest one ``ble_adv`` batch from a kiosk into the hub Bluetooth bus."""
        mgr = self._ensure_bluetooth()
        if mgr is None:
            return
        # A ble_adv arriving means the kiosk is scanning even if hello did not
        # advertise ble_scan: register the scanner now (idempotent).
        self._register_ble_scanner(conn)
        sid = self._ble_scanner_id(conn.node)
        items = message.get("items")
        if not isinstance(items, list):
            items = []
        # Cap the batch to 64 items per message.
        if len(items) > 64:
            items = items[:64]
        t = mgr.clock()
        for item in items:
            try:
                adv = self._parse_ble_item(conn, item, sid, t)
            except Exception:
                # Skip malformed entries safely.
                continue
            if adv is not None:
                mgr.ingest(adv)

    async def _relay(
        self, message_type: str, from_node: str, fields: dict[str, Any], exclude: KioskConnection | None
    ) -> None:
        payload = {"type": message_type, **fields}
        for conn in self.kiosks.values():
            if conn is exclude:
                continue
            await conn.send_json(payload)

    # -- auth helper ----------------------------------------------------------

class JarvisKioskDriver(Driver):
    """The single ``jarvis_kiosk`` driver backing kiosk device/entity registration.

    Only serves this hub's own kiosk entities (assist_satellite, the DND/mute
    switches, the end-drop-in button), driving them over the live WS. Anything
    else is refused so :meth:`Hub._dispatch_entities` falls through to the
    entity's real driver: ESPHome's ``assist_satellite``/``switch``/``button``
    entities keep working through their own driver.
    """

    platform = PLATFORM
    poll_interval = None  # push-only: kiosks push their own state over WS

    def __init__(self, hub: Hub, entry: ConfigEntry,
                 manager: JarvisKioskHub | None = None) -> None:
        super().__init__(hub, entry)
        self.manager = manager

    async def async_setup(self) -> None:
        return None

    async def async_call(self, entity: EntityEntry, domain: str, service: str,
                         data: dict[str, Any]) -> Any:
        """Run an entity service on a connected kiosk's own entities."""
        manager = self.manager
        if manager is None:
            raise ServiceNotFound(f"{self.platform} is not started")
        conn = manager._kiosk_for_entity(entity.entity_id)
        if conn is None:
            raise ServiceNotFound(
                f"{self.platform}: {entity.entity_id} is not a connected kiosk entity")
        if domain == "assist_satellite" and service in ("announce", "start_conversation", "timer_event"):
            payload: dict[str, Any] = {"type": service}
            if service == "announce":
                payload["message"] = str(data.get("message") or "")
                payload["media_id"] = str(data.get("media_id") or "")
                payload["preannounce"] = bool(data.get("preannounce", False))
            elif service == "start_conversation":
                payload["start_message"] = str(data.get("start_message") or "")
                payload["preannounce"] = bool(data.get("preannounce", False))
            else:  # timer_event
                payload["event"] = str(data.get("event") or "")
                payload["timer_id"] = str(data.get("timer_id") or "")
                payload["name"] = str(data.get("name") or "")
                payload["total_seconds"] = data.get("total_seconds", 0)
                payload["seconds_left"] = data.get("seconds_left", 0)
                payload["is_active"] = bool(data.get("is_active", False))
                if "all" in data:
                    payload["all"] = bool(data["all"])
            await conn.send_json(payload)
            return None
        if domain == "switch" and service in ("turn_on", "turn_off", "toggle"):
            kind = manager._kind_of(entity.entity_id)
            if kind not in ("dnd", "mute"):
                raise ServiceNotFound(
                    f"switch.{service} on {entity.entity_id} is not a kiosk DND/mute switch")
            current = conn.dnd if kind == "dnd" else conn.muted
            enabled = not current if service == "toggle" else service == "turn_on"
            # Only send set_dnd/set_mute over the WS when the value actually
            # changed, unless the caller forced it.
            if current == enabled and not data.get("force"):
                return None
            if kind == "dnd":
                conn.dnd = enabled
                conn._publish_all()
                await conn.send("set_dnd", enabled=enabled)
            else:
                conn.muted = enabled
                conn._publish_all()
                await conn.send("set_mute", muted=enabled)
            return None
        if domain == "button" and service == "press":
            if manager._kind_of(entity.entity_id) != "end_drop_in":
                raise ServiceNotFound(
                    f"button.press on {entity.entity_id} is not a kiosk end-drop-in button")
            await conn.send("end_drop_in")
            return None
        raise ServiceNotFound(f"{self.platform} cannot run {domain}.{service} on {entity.entity_id}")
