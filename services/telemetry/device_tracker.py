"""Network device presence tracking and automation events.

Polls the control plane's network snapshot for device arrival/departure,
matches MAC addresses to the canonical device registry (control plane
``router.db``) plus the derived notification-preference store (HomeHub
``/hub/network_devices``), and emits ``device_arrival`` / ``device_departure``
events on the automation event bus (Redis stream ``automation:events``).

Ownership (docs/NETWORK.md): control plane owns device identity; HomeHub owns
notification preferences. This module reads both and keeps only operational
presence state in Redis (last-seen/presence/history) - never a device-registry
copy. No covert monitoring and no extra personal data beyond the MAC/label
already in those registries.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import aiohttp
import redis.asyncio as redis

from services.common import notice_links
from services.common.device_registry import (
    canonical_fields,
    merged_view,
    normalize_mac,
    preference_fields,
)
from services.config import (
    CONTROL_PLANE_URL,
    HOMEHUB_URL,
    INTERNAL_SECRET,
    REDIS_URL,
)

log = logging.getLogger("telemetry.device_tracker")

# Automation event bus (Redis stream). Any service may read it with XREAD.
AUTOMATION_EVENTS_STREAM = os.getenv("AUTOMATION_EVENTS_STREAM", "automation:events").strip() or "automation:events"
AUTOMATION_EVENTS_MAXLEN = int(os.getenv("AUTOMATION_EVENTS_MAXLEN", "2000"))

# Operational presence state (NOT a device registry copy).
DEVICE_HISTORY_PREFIX = "device:history:"
DEVICE_PRESENCE_PREFIX = "device:presence:"
DEVICE_LAST_SEEN_PREFIX = "device:last_seen:"
DEVICE_HISTORY_MAX = 1000  # max history entries per device
DEVICE_HISTORY_TTL = 90 * 86400  # 90 days

# Polling / debounce
POLL_INTERVAL = int(os.getenv("DEVICE_TRACKER_POLL_SECONDS", "30"))
# How long a device must be absent before considered "away" (debounce).
AWAY_THRESHOLD = int(os.getenv("DEVICE_AWAY_THRESHOLD_SECONDS", "300"))  # 5 minutes

NotifyFunc = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _event_payload(
    event: str,
    mac: str,
    device: dict[str, Any],
    *,
    previous: str,
    current: str,
) -> dict[str, Any]:
    """Documented device presence event schema (privacy-safe, minimal)."""
    ident = canonical_fields(device)
    mac_norm = ident.get("mac") or mac
    name = ident.get("alias") or device.get("name") or mac_norm
    ts = time.time()
    # dedupe_key buckets to the minute so a restart doesn't re-emit the same
    # transition that was just recorded, while still allowing a later real one.
    bucket = int(ts // 60)
    return {
        "event": event,
        "device_id": mac_norm,
        "name": name,
        "kind": ident.get("kind") or device.get("device_type"),
        "owner": ident.get("owner") or device.get("user_id"),
        "at": _now_iso(),
        "ts": ts,
        "source": "telemetry.device_tracker",
        "transition": {"from": previous, "to": current},
        "dedupe_key": f"{event}:{mac_norm}:{bucket}",
    }


class DeviceTracker:
    """Monitors network device presence and emits automation events."""

    def __init__(
        self,
        redis_client: redis.Redis,
        http_session: aiohttp.ClientSession,
        *,
        notify: NotifyFunc | None = None,
    ):
        self.r = redis_client
        self.session = http_session
        self._notify = notify
        self.prev_known_macs: set[str] = set()
        self._running = True

    async def _get_json(self, url: str) -> dict[str, Any] | list[Any] | None:
        if not url:
            return None
        try:
            async with self.session.get(
                url,
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 200:
                    return await resp.json()
                log.debug("GET %s -> %s", url, resp.status)
        except Exception as e:
            log.warning("GET %s failed: %s", url, e)
        return None

    async def _get_preference_registry(self) -> dict[str, dict[str, Any]]:
        """Derived notification preferences from HomeHub (not canonical identity)."""
        if not HOMEHUB_URL:
            return {}
        data = await self._get_json(f"{HOMEHUB_URL.rstrip('/')}/hub/network_devices")
        devices = {}
        items = []
        if isinstance(data, dict):
            items = data.get("devices") or []
        elif isinstance(data, list):
            items = data
        for item in items:
            if not isinstance(item, dict):
                continue
            mac_raw = item.get("mac") or item.get("device_id")
            try:
                mac = normalize_mac(mac_raw)
            except Exception:
                continue
            prefs = preference_fields(item)
            prefs.update({
                "mac": mac,
                "name": item.get("name") or mac,
                "user_id": item.get("user_id"),
                "device_type": item.get("device_type"),
            })
            devices[mac] = prefs
        return devices

    async def _get_canonical_registry(self) -> dict[str, dict[str, Any]]:
        """Canonical device identity from control plane router.db."""
        if not CONTROL_PLANE_URL:
            return {}
        data = await self._get_json(f"{CONTROL_PLANE_URL.rstrip('/')}/api/network/devices")
        devices: dict[str, dict[str, Any]] = {}
        items = data.get("devices") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return devices
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                mac = normalize_mac(item.get("mac"))
            except Exception:
                continue
            devices[mac] = canonical_fields(item)
        return devices

    async def _record_history(self, mac: str, event: dict[str, Any]) -> None:
        """Record a device event to history (operational state)."""
        key = f"{DEVICE_HISTORY_PREFIX}{mac}"
        payload = dict(event)
        payload.setdefault("timestamp", _now_iso())
        pipe = self.r.pipeline()
        pipe.lpush(key, json.dumps(payload, separators=(",", ":"), default=str))
        pipe.ltrim(key, 0, DEVICE_HISTORY_MAX - 1)
        pipe.expire(key, DEVICE_HISTORY_TTL)
        await pipe.execute()

    async def _update_presence(self, mac: str, present: bool, info: dict[str, Any] | None = None) -> None:
        """Update device presence state (operational state, not a registry)."""
        key = f"{DEVICE_PRESENCE_PREFIX}{mac}"
        state = {
            "present": present,
            "last_update": _now_iso(),
        }
        if info:
            # Keep only minimal, non-sensitive operational fields.
            for k in ("ssid", "connected_s"):
                if info.get(k) is not None:
                    state[k] = info[k]
        await self.r.set(key, json.dumps(state, separators=(",", ":")))

    async def _get_current_network_state(self) -> dict[str, Any] | None:
        """Fetch current network state from control plane."""
        data = await self._get_json(f"{CONTROL_PLANE_URL.rstrip('/')}/api/network/status")
        return data if isinstance(data, dict) else None

    async def _extract_devices_from_snap(self, snap: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Extract currently-seen devices from a network snapshot (MAC keyed)."""
        devices: dict[str, dict[str, Any]] = {}

        def _ensure(mac_raw: Any) -> str | None:
            try:
                return normalize_mac(mac_raw)
            except Exception:
                return None

        # From DHCP leases
        for lease in snap.get("leases", []) or []:
            if not isinstance(lease, dict):
                continue
            mac = _ensure(lease.get("mac"))
            if mac:
                devices[mac] = {
                    "mac": mac,
                    "hostname": lease.get("hostname") or "",
                    "source": "dhcp",
                }

        # From static hosts (DHCP reservations)
        for mac_raw, name in (snap.get("hosts") or {}).items():
            mac = _ensure(mac_raw)
            if not mac:
                continue
            if mac in devices:
                devices[mac]["hostname"] = name
            else:
                devices[mac] = {"mac": mac, "hostname": name, "source": "static"}

        # From Wi-Fi clients
        for radio in snap.get("radios", []) or []:
            if not isinstance(radio, dict):
                continue
            for client in radio.get("clients", []) or []:
                if not isinstance(client, dict):
                    continue
                mac = _ensure(client.get("mac"))
                if not mac:
                    continue
                info = {
                    "mac": mac,
                    "connected_s": client.get("connected_s"),
                    "ssid": radio.get("ssid"),
                    "source": "wifi",
                }
                if mac in devices:
                    devices[mac].update(info)
                else:
                    devices[mac] = info

        return devices

    async def _emit_event(self, event: str, mac: str, device: dict[str, Any], *, previous: str, current: str) -> dict[str, Any] | None:
        """Publish a device presence event to the automation event bus.

        Returns the payload when published, or None when deduped.
        """
        payload = _event_payload(event, mac, device, previous=previous, current=current)
        dedupe_key = f"device:event:dedupe:{payload['dedupe_key']}"
        # Dedupe: do not emit the same transition twice within the debounce window.
        # SET NX with expiry acts as the dedupe guard.
        was_set = await self.r.set(dedupe_key, "1", nx=True, ex=max(60, AWAY_THRESHOLD))
        if not was_set:
            log.debug("Deduped device event %s for %s", event, mac)
            return None

        # Redis stream is the automation event bus.
        fields = {k: json.dumps(v, separators=(",", ":"), default=str) if isinstance(v, (dict, list)) else str(v)
                  for k, v in payload.items()}
        try:
            await self.r.xadd(
                AUTOMATION_EVENTS_STREAM,
                fields,
                maxlen=AUTOMATION_EVENTS_MAXLEN,
                approximate=True,
            )
        except Exception as e:
            # Release dedupe so a transient Redis stream error can be retried.
            with contextlib.suppress(Exception):
                await self.r.delete(dedupe_key)
            log.warning("Failed to publish %s for %s: %s", event, mac, e)
            return None

        log.info("Emitted %s for %s (%s)", event, mac, payload.get("name") or mac)
        return payload

    async def _notify_user(self, device: dict[str, Any], event_type: str) -> None:
        """Send a notice through telemetry's notice system (best effort)."""
        if self._notify is None:
            return
        user_id = device.get("user_id") or device.get("owner")
        if not user_id:
            return
        prefs = preference_fields(device)
        is_arrival = event_type == "arrival"
        if is_arrival and not prefs.get("notify_on_arrival", True):
            return
        if (not is_arrival) and not prefs.get("notify_on_departure", True):
            return
        name = device.get("name") or device.get("alias") or device.get("mac") or "A device"
        title = f"{name} arrived home" if is_arrival else f"{name} left home"
        body = f"{name} connected to the network" if is_arrival else f"{name} disconnected from the network"
        notice = {
            "user": user_id,
            "category": "family_presence",
            "kind": "device_presence",
            "title": title,
            "body": body,
            "tag": f"device:{device.get('mac')}:{event_type}",
            "data": {
                "event": f"device_{event_type}",
                "device_id": device.get("mac"),
                "name": name,
                # A notice that does not say where a tap goes is refused (telemetry/notices.py).
                "link": notice_links.link("devices", hash="family"),
            },
        }
        try:
            await self._notify(notice)
        except Exception as e:
            log.warning("Failed to deliver device presence notice: %s", e)

    async def tick(self) -> None:
        """Check for device presence changes and emit events."""
        snap = await self._get_current_network_state()
        if not snap:
            return

        current_devices = await self._extract_devices_from_snap(snap)
        current_macs = set(current_devices.keys())

        # Derived prefs (HomeHub) + canonical identity (control plane).
        prefs = await self._get_preference_registry()
        canonical = await self._get_canonical_registry()

        def _merged(mac: str) -> dict[str, Any]:
            return merged_view(canonical.get(mac), prefs.get(mac) or {"mac": mac})

        # Arrivals: new MACs not seen before.
        for mac in sorted(current_macs - self.prev_known_macs):
            device_info = current_devices.get(mac, {})
            device = _merged(mac)
            device.setdefault("mac", mac)

            await self._update_presence(mac, True, device_info)
            await self._record_history(mac, {"event": "arrival", "source": "network_snapshot"})
            await self._emit_event("device_arrival", mac, device, previous="away", current="home")
            if mac in prefs or device.get("user_id") or device.get("owner"):
                await self._notify_user(device, "arrival")

        # Departures: MACs no longer present, after debounce threshold.
        # Devices still inside the debounce window stay tracked so the
        # departure is emitted on a later tick once the threshold passes.
        now = time.time()
        tracking = set(current_macs)
        for mac in sorted(self.prev_known_macs - current_macs):
            last_seen_raw = await self.r.get(f"{DEVICE_LAST_SEEN_PREFIX}{mac}")
            try:
                last_seen = float(last_seen_raw) if last_seen_raw is not None else None
            except (TypeError, ValueError):
                last_seen = None
            # If we've never recorded last_seen, treat previous tick as last seen
            # and require the full away threshold before emitting departure.
            if last_seen is None:
                await self.r.set(f"{DEVICE_LAST_SEEN_PREFIX}{mac}", str(now))
                tracking.add(mac)
                continue
            if now - last_seen < AWAY_THRESHOLD:
                tracking.add(mac)
                continue

            device = _merged(mac)
            device.setdefault("mac", mac)
            await self._update_presence(mac, False)
            await self._record_history(mac, {"event": "departure"})
            emitted = await self._emit_event("device_departure", mac, device, previous="home", current="away")
            if emitted and (mac in prefs or device.get("user_id") or device.get("owner")):
                await self._notify_user(device, "departure")
            # Departure confirmed (or attempted): stop tracking this MAC.

        # Update last seen for current devices.
        for mac in current_macs:
            await self.r.set(f"{DEVICE_LAST_SEEN_PREFIX}{mac}", str(now))

        self.prev_known_macs = tracking

    async def run(self) -> None:
        """Main loop."""
        log.info("Device tracker started (poll=%ss, away_threshold=%ss, stream=%s)",
                 POLL_INTERVAL, AWAY_THRESHOLD, AUTOMATION_EVENTS_STREAM)

        snap = await self._get_current_network_state()
        if snap:
            current_devices = await self._extract_devices_from_snap(snap)
            self.prev_known_macs = set(current_devices.keys())
            now = str(time.time())
            for mac in self.prev_known_macs:
                await self.r.set(f"{DEVICE_LAST_SEEN_PREFIX}{mac}", now)
                await self._update_presence(mac, True)
            log.info("Device tracker seeded %d known MAC(s)", len(self.prev_known_macs))

        while self._running:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.error("Device tracker error: %s", e)
            await asyncio.sleep(POLL_INTERVAL)

    def stop(self) -> None:
        self._running = False


async def run_device_tracker(*, notify: NotifyFunc | None = None) -> None:
    """Entry point for running the device tracker as a background task."""
    r = redis.from_url(REDIS_URL, decode_responses=True)
    timeout = aiohttp.ClientTimeout(total=30)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            tracker = DeviceTracker(r, session, notify=notify)
            try:
                await tracker.run()
            finally:
                tracker.stop()
    finally:
        await r.aclose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_device_tracker())
