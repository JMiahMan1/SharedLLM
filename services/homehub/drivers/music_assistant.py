"""Music Assistant: its players as HA media_players, plus HA's ``music_assistant.*`` services.

MA ran as an HA add-on and moves to a standalone container (see
``services/homehub/MUSIC_ASSISTANT.md``). The add-on's URL in the HA entry
(``http://d5369777-music-assistant:8094``) only resolved inside HA's network,
so the URL is taken from the config entry only: ``entry.data["url"]``. The
token (the long-lived token MA issued to HA, kept in MA's ``auth.db``) is
``data["token"]``. An imported entry's ``options`` copies are folded into
``data`` when the hub loads (``music_assistant_server.fold_entry``). No
environment variable or built-in address is consulted: the entry is the one
source of truth, changed under Integrations > Music Assistant > Configure, and
the rest of the stack reads the household server from it
(``GET /hub/music_assistant/server``, ``music_assistant_server.household_server``).

One persistent WebSocket (``/ws``, JSON-RPC: ``{"message_id", "command",
"args"}``) carries commands and MA's pushed events (``player_updated``,
``queue_updated``, ``queue_time_updated``...). A poll every 15 s refetches all
players and queues as well, so a missed event costs at most one poll.

Entities map by unique_id: a media_player's unique_id is the MA player_id
(``media_player.example_speaker``, ``up000000000001``, a cast UUID...), and the
"favorite current song" button is ``<player_id>_favorite_now_playing``.

What each player is and can do comes from MA: its ``device_info`` (maker,
model, software version, MAC) is confirmed onto its device, and the feature
flags from its ``supported_features`` and control types.

A player MA lists gets its media_player as soon as MA reports it (at setup, on
``player_added``, or on the next poll), except a ``protocol`` player, the hidden
Sendspin/AirPlay/Cast leg of a universal player. A player that is the same
hardware as another integration's device joins that device (by MAC, by IP
against an ESPHome node's host, else by a name only one ESPHome node carries),
so a voice satellite's ESPHome speaker and its MA player share one device.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
import urllib.parse
import uuid
from collections.abc import Callable
from typing import Any

import aiohttp

from services.homehub.core import (
    UNAVAILABLE,
    DeviceUnavailable,
    Driver,
    EntityEntry,
    HubError,
    ServiceCall,
    ServiceNotFound,
)
from services.homehub.drivers.media_common import F, as_list, clamp01, clean, normalize_mac, utc_iso
from services.homehub.drivers.music_assistant_hass_link import HassLinkWatch

COMMAND_TIMEOUT_S = 30.0
#: Resolving an artist/playlist/album's tracks and starting playback can take far
#: longer than a plain transport command, so ``player_queues/play_media`` gets its
#: own, longer timeout. HomeHub's combined-play wrapper allows 70 s and the
#: execution client 75 s, both above this.
PLAY_MEDIA_TIMEOUT_S = 60.0
FAVORITE_SUFFIX = "_favorite_now_playing"

#: HA's music_assistant base feature set (every MA player), then the optional bits.
BASE_FEATURES = (F.PAUSE | F.SEEK | F.PREVIOUS_TRACK | F.NEXT_TRACK | F.PLAY_MEDIA | F.STOP | F.CLEAR_PLAYLIST
                 | F.PLAY | F.SHUFFLE_SET | F.BROWSE_MEDIA | F.REPEAT_SET | F.MEDIA_ANNOUNCE | F.MEDIA_ENQUEUE
                 | F.SEARCH_MEDIA)

#: HA media_player.play_media ``enqueue`` -> MA QueueOption.
ENQUEUE = {"add": "add", "next": "next", "play": "play", "replace": "replace", "replace_next": "replace_next"}

#: get_library media_type -> MA library command.
LIBRARY = {"artist": "artists", "album": "albums", "track": "tracks", "playlist": "playlists",
           "radio": "radios", "audiobook": "audiobooks", "podcast": "podcasts"}
SEARCH_KEYS = ("artists", "albums", "tracks", "playlists", "radio", "audiobooks", "podcasts")


class MACommandError(HubError):
    """MA answered a command with an error_code."""


class MAConnection:
    """One authenticated WebSocket to MA, with a reader task routing results and events."""

    def __init__(self, url: str, token: str | None, on_event: Callable[[dict[str, Any]], None],
                 on_close: Callable[[], None]) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.on_event = on_event
        self.on_close = on_close
        self.server_info: dict[str, Any] = {}
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._futures: dict[str, asyncio.Future] = {}
        self._partial: dict[str, list[Any]] = {}

    @property
    def ws_url(self) -> str:
        base = self.url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        return base if base.endswith("/ws") else base + "/ws"

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def connect(self) -> None:
        self._session = aiohttp.ClientSession()
        try:
            self._ws = await self._session.ws_connect(self.ws_url, heartbeat=55, max_msg_size=0,
                                                      timeout=aiohttp.ClientWSTimeout(ws_close=10))
            first = await asyncio.wait_for(self._ws.receive(), 15)
        except (aiohttp.ClientError, OSError, TimeoutError) as exc:
            await self.close()
            raise DeviceUnavailable(f"Music Assistant at {self.url} did not answer: {exc}") from exc
        if first.type != aiohttp.WSMsgType.TEXT:
            await self.close()
            raise DeviceUnavailable(f"Music Assistant at {self.url} closed the socket")
        self.server_info = json.loads(first.data)
        self._reader = asyncio.create_task(self._read_loop())
        if self.token:
            try:
                ok = await self.command("auth", token=self.token)
            except MACommandError as exc:
                await self.close()
                raise HubError(f"Music Assistant refused the token: {exc}") from exc
            if not ok:
                await self.close()
                raise HubError("Music Assistant refused the token")

    async def _read_loop(self) -> None:
        assert self._ws is not None
        try:
            async for msg in self._ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                        break
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                self.dispatch(data)
        finally:
            for fut in self._futures.values():
                if not fut.done():
                    fut.set_exception(DeviceUnavailable("Music Assistant connection closed"))
            self._futures.clear()
            with contextlib.suppress(Exception):
                self.on_close()

    def dispatch(self, data: dict[str, Any]) -> None:
        """Route one decoded message: an event, a (partial) result or an error."""
        if "event" in data:
            self.on_event(data)
            return
        mid = str(data.get("message_id", ""))
        fut = self._futures.get(mid)
        if fut is None or fut.done():
            self._partial.pop(mid, None)
            return
        if "error_code" in data:
            self._partial.pop(mid, None)
            fut.set_exception(MACommandError(f"{data.get('error_code')}: {data.get('details')}"))
            return
        result = data.get("result")
        if data.get("partial"):
            self._partial.setdefault(mid, []).extend(result or [])
            return
        if mid in self._partial:
            result = self._partial.pop(mid) + list(result or [])
        fut.set_result(result)

    async def command(self, command: str, timeout: float | None = None,
                      **args: Any) -> Any:
        if not self.connected:
            raise DeviceUnavailable("Music Assistant is not connected")
        mid = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._futures[mid] = fut
        msg: dict[str, Any] = {"message_id": mid, "command": command}
        payload = {k: v for k, v in args.items() if v is not None}
        if payload:
            msg["args"] = payload
        try:
            await self._ws.send_str(json.dumps(msg))  # type: ignore[union-attr]
            return await asyncio.wait_for(fut, timeout if timeout is not None else COMMAND_TIMEOUT_S)
        except TimeoutError as exc:
            raise DeviceUnavailable(f"Music Assistant did not answer {command}") from exc
        finally:
            self._futures.pop(mid, None)

    async def close(self) -> None:
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._reader is not None and self._reader is not asyncio.current_task():
            self._reader.cancel()
            with contextlib.suppress(BaseException):
                await self._reader
        if self._session is not None:
            with contextlib.suppress(Exception):
                await self._session.close()
        self._ws = self._session = self._reader = None


def _slug(name: Any) -> str:
    """``"Echo Dot 3 abc123"`` and ``"echo-dot-3-abc123"`` alike: lower case, each non-alphanumeric run one dash."""
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")


def _image_url(image: Any, base_url: str) -> str | None:
    """MA's own rule (music_assistant_client.get_image_url, size 0)."""
    if isinstance(image, str):
        return image or None
    if not isinstance(image, dict) or not image.get("path"):
        return None
    if image.get("remotely_accessible"):
        return image["path"]
    if image.get("proxy_id"):
        return f"{base_url}/imageproxy/{image['proxy_id']}?size=0"
    encoded = urllib.parse.quote(urllib.parse.quote(str(image["path"])))
    return f"{base_url}/imageproxy?path={encoded}&provider={image.get('provider', '')}&size=0"


def _item_image(item: dict[str, Any]) -> Any:
    if item.get("image"):
        return item["image"]
    images = ((item.get("metadata") or {}).get("images")) or []
    return next((i for i in images if i.get("type") == "thumb"), images[0] if images else None)


class MusicAssistantDriver(Driver):
    platform = "music_assistant"
    poll_interval = 15.0
    connection_factory = MAConnection

    def __init__(self, hub, entry) -> None:
        super().__init__(hub, entry)
        self.url = str(entry.data.get("url") or "")
        self.token = entry.data.get("token")
        self.conn: Any = None
        self.players: dict[str, dict[str, Any]] = {}
        self.queues: dict[str, dict[str, Any]] = {}
        self._pressed: dict[str, str] = {}
        #: True once ``players/all`` answered: only then does a missing player mean MA dropped it.
        self._listed = False
        #: player_id -> what its registry work was last done for (``_player_signature``).
        self._seen: dict[str, tuple[Any, ...]] = {}
        #: Reloads MA's ``hass`` provider (its link back to this hub) when it failed during a HomeHub restart.
        self.hass_link = HassLinkWatch(self.cmd, self.log)
        #: Re-checks players for links when another integration adopts their hardware after MA saw them.
        self._unsub_devices: Callable[[], None] | None = None
        #: Best-effort player-name pushes to Music Assistant: kept so they are not garbage-collected.
        self._name_tasks: dict[str, asyncio.Task] = {}

    # -- lifecycle ------------------------------------------------------------------
    async def async_setup(self) -> None:
        if not self.url:
            raise HubError("music_assistant has no URL: set the entry's url (Settings > Integrations > Music Assistant)")
        for service, schema in SERVICE_SCHEMAS.items():
            self.hub.register_service("music_assistant", service, _ma_service, schema)
        self._unsub_devices = self.hub.bus.subscribe(self._on_device_registry_updated,
                                                     "device_registry_updated")
        try:
            await self._connect()
        except Exception:
            if self._unsub_devices is not None:
                self._unsub_devices()
                self._unsub_devices = None
            raise

    async def _connect(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None
        conn = self.connection_factory(self.url, self.token, self._on_event, self._on_close)
        await conn.connect()
        self.conn = conn
        await self.refresh()
        self.hass_link.kick(reconnected=True)

    def _on_close(self) -> None:
        self.log.warning("Music Assistant connection to %s closed", self.url)
        self.mark_unavailable()

    async def async_poll(self) -> None:
        if self.conn is None or not self.conn.connected:
            try:
                await self._connect()
            except HubError as exc:
                self.mark_unavailable()
                raise DeviceUnavailable(f"Music Assistant reconnect failed: {exc}") from exc
            return
        await self.refresh()
        self.hass_link.kick()

    async def async_unload(self) -> None:
        if self._unsub_devices is not None:
            self._unsub_devices()
            self._unsub_devices = None
        await self.hass_link.stop()
        if self.conn is not None:
            await self.conn.close()

    @property
    def base_url(self) -> str:
        return str((self.conn.server_info if self.conn else {}).get("base_url") or self.url).rstrip("/")

    async def refresh(self) -> None:
        players = await self.cmd("players/all") or []
        queues = await self.cmd("player_queues/all") or []
        self.players = {p["player_id"]: p for p in players if isinstance(p, dict) and p.get("player_id")}
        self.queues = {q["queue_id"]: q for q in queues if isinstance(q, dict) and q.get("queue_id")}
        self._listed = True
        self._ensure_player_entities()
        self.publish_all()

    async def cmd(self, command: str, timeout: float | None = None,
                  **args: Any) -> Any:
        if self.conn is None or not self.conn.connected:
            raise DeviceUnavailable("Music Assistant is not connected")
        return await self.conn.command(command, timeout=timeout, **args)

    # -- registry ---------------------------------------------------------------------
    def _ensure_player_entities(self) -> None:
        for player_id, p in self.players.items():
            self._ensure_player_entity(player_id, p)

    @staticmethod
    def _player_signature(p: dict[str, Any]) -> tuple[Any, ...]:
        """What the registry work depends on: a player whose type, names and device_info are unchanged needs none."""
        info = p.get("device_info") if isinstance(p.get("device_info"), dict) else {}
        return (p.get("type"), p.get("name"), p.get("display_name"), json.dumps(info, sort_keys=True, default=str))

    def _ensure_player_entity(self, player_id: str, p: dict[str, Any], *, force: bool = False) -> EntityEntry | None:
        """Register the player's media_player, on the device that already owns the same hardware.

        Music Assistant may only learn about a player after the integration set up (a satellite that
        came online later and connected itself over Sendspin), so entities are made here as well as by
        the manual "Sync devices" flow. A ``protocol`` player is the hidden sub-player of a universal
        player (the Sendspin, AirPlay or Chromecast leg of one speaker) and gets no entity: the
        universal player is the one to play on. MA sends ``player_updated`` constantly (volume,
        progress), so the work runs only when the player has no entity yet or its names or device_info
        changed since they were last seen (``force`` for ``player_added``).
        """
        if p.get("type") == "protocol":
            return None
        sig = self._player_signature(p)
        ent = self.registry_entity("media_player", player_id)
        if ent is not None and not force and self._seen.get(player_id) == sig:
            return ent
        dev = self._player_device(player_id, p, ent)
        self._seen[player_id] = sig
        final = self.registry_entity("media_player", player_id)
        if final is not None:
            self._sync_player_name_with_ma(player_id, p, dev)
        return ent if ent is not None else self.ensure_entity("media_player", player_id, None, device=dev)

    def _player_device(self, player_id: str, p: dict[str, Any], ent: EntityEntry | None) -> Any:
        """The device a player's entity belongs on: the same hardware's device when one is found, else its own.

        An entity already on a device another integration shares (HA merged a TV's integrations) stays
        there; one on a device of Music Assistant's own moves to the hardware's device once it is found.
        """
        info = p.get("device_info") if isinstance(p.get("device_info"), dict) else {}
        mac = normalize_mac(info.get("mac_address"))
        connections = [["mac", mac]] if mac else []
        current = self.hub.devices.get(ent.device_id) if ent is not None and ent.device_id else None
        linked = self._linked_device(p, mac, str(info.get("ip_address") or "").strip())
        if current is not None and (linked is None or linked.id == current.id or self._shared(current)):
            return current
        if linked is None:
            name = str(p.get("display_name") or p.get("name") or player_id)
            return self.ensure_device(name, identifiers=[["music_assistant", player_id]],
                                      connections=connections, reuse_single=False,
                                      manufacturer=info.get("manufacturer") or None,
                                      model=info.get("model") or None,
                                      model_id=info.get("model_id") or None,
                                      sw_version=info.get("software_version") or None)
        if self.entry.entry_id not in linked.config_entries:
            linked.config_entries.append(self.entry.entry_id)
            self.hub._save("device", linked)
            self.hub.bus.fire("device_registry_updated", {"action": "update", "device_id": linked.id})
        if connections:
            # Only the MAC: the maker and model are the hardware's own integration's to report.
            self.confirm_device(linked.id, connections=connections)
        if ent is not None:
            self.log.info("%s: %s joins device %s", self.entry.title, ent.entity_id, linked.display_name)
            ent.device_id = linked.id
            self.hub._save("entity", ent)
            self.hub.bus.fire("entity_registry_updated", {"action": "update", "entity_id": ent.entity_id})
        return linked

    def _shared(self, dev: Any) -> bool:
        """True when another integration's entry also owns ``dev``."""
        return any(e != self.entry.entry_id for e in dev.config_entries)

    def _sync_player_name_with_ma(self, player_id: str, p: dict[str, Any], dev: Any) -> None:
        """A linked player's hardware device has a user name or alias: push it to Music Assistant
        (best-effort, never blocks) and refresh the media_player's friendly_name right away."""
        if dev is None or not (dev.name_by_user or dev.aliases):
            return
        name = str(p.get("display_name") or p.get("name") or player_id)
        display = dev.display_name
        if not display or display == name:
            return
        self.publish_player(player_id)
        with contextlib.suppress(RuntimeError):
            # Best-effort push; no running loop means it happens on the next poll instead.
            task = asyncio.create_task(self._save_player_name(player_id, display))
            self._name_tasks[player_id] = task
            task.add_done_callback(lambda _t: self._name_tasks.pop(player_id, None))

    async def _save_player_name(self, player_id: str, name: str) -> None:
        """Best-effort: tell Music Assistant a player's user-facing name via config/players/save."""
        try:
            timeout = aiohttp.ClientTimeout(total=5.0)
            async with aiohttp.ClientSession() as session, session.post(
                f"{self.base_url}/api/config/players/save",
                json={"player_id": player_id, "name": name},
                timeout=timeout,
            ) as resp:
                resp.raise_for_status()
        except Exception:
            self.log.debug("Music Assistant did not accept the renamed player %s (%s)",
                           player_id, name)

    def _linked_device(self, p: dict[str, Any], mac: str | None, ip: str) -> Any:
        """Another integration's device that is the same hardware as player ``p``, or None.

        By the player's MAC, then its IP against an ESPHome node's address, then its name: MA names a
        satellite that connects itself over Sendspin after the node ("Echo Dot 3 abc123" for the node
        "echo-dot-3-abc123") and reports neither its MAC nor its IP. A name links only when exactly one
        ESPHome device carries it; several (or none) link nothing.
        """
        others = [d for d in self.hub.devices.values() if self._shared(d) or self.entry.entry_id not in d.config_entries]
        if mac:
            dev = next((d for d in others if ("mac", mac) in {tuple(map(str, c)) for c in d.connections}), None)
            if dev is not None:
                return dev
        esphome = [(d, entry) for d in others for e in d.config_entries
                   if (entry := self.hub.config_entries.get(e)) is not None and entry.domain == "esphome"]
        if ip:
            dev = next((d for d, entry in esphome if str((entry.data or {}).get("host") or "").strip() == ip), None)
            if dev is not None:
                return dev
        if p.get("type") not in (None, "player"):
            return None
        names = {_slug(p.get("name")), _slug(p.get("display_name"))} - {""}
        if not names:
            return None
        hits = {}
        for d, entry in esphome:
            # Match the player's name against the device's name, name_by_user, every device alias and
            # every alias/name of an entity on that device (a satellite's media_player, for instance).
            dev_names = [_slug(d.name), _slug(d.name_by_user)] + [_slug(a) for a in d.aliases] \
                + [_slug((entry.data or {}).get("device_name"))]
            for ent in self.hub.entities.values():
                if ent.device_id == d.id:
                    dev_names += [str(ent.name or ""), str(ent.original_name or "")]
                    dev_names += [_slug(a) for a in ent.aliases]
            if names & {n for n in dev_names if n}:
                hits[d.id] = d
        return next(iter(hits.values())) if len(hits) == 1 else None

    def _on_device_registry_updated(self, _event_type: str, data: dict[str, Any]) -> None:
        """Re-check players whose hardware's device another integration just created or changed.

        Music Assistant can list a satellite that connected itself over Sendspin before ESPHome adopts
        its node, so the player's entity was registered on a device of Music Assistant's own. The node's
        device is created later (or gains the name or MAC the player links by) and fires
        ``device_registry_updated``; the player itself is unchanged, so no ``player_updated`` follows.
        Ignored for a device this entry already owns: joining one appends this entry before firing the
        event, which keeps the join from recursing, and Music Assistant's own devices have nothing to
        join. Music Assistant's emptied device is left in place -- the prune review lists empty devices
        rather than deleting them behind a person's back.
        """
        if data.get("action") not in ("create", "update"):
            return
        dev = self.hub.devices.get(str(data.get("device_id") or ""))
        if dev is None or self.entry.entry_id in dev.config_entries:
            return
        for player_id, p in list(self.players.items()):
            ent = self.registry_entity("media_player", player_id)
            current = self.hub.devices.get(ent.device_id) if ent is not None and ent.device_id else None
            if current is None or self.entry.entry_id not in current.config_entries or self._shared(current):
                continue
            self._ensure_player_entity(player_id, p, force=True)
            ent = self.registry_entity("media_player", player_id)
            linked = self.hub.devices.get(ent.device_id) if ent is not None and ent.device_id else None
            self._sync_player_name_with_ma(player_id, p, linked)

    # -- events -----------------------------------------------------------------------
    def _on_event(self, msg: dict[str, Any]) -> None:
        event, oid, data = msg.get("event"), msg.get("object_id"), msg.get("data")
        if event in ("player_added", "player_updated") and isinstance(data, dict) and data.get("player_id"):
            self.players[data["player_id"]] = data
            self._ensure_player_entity(data["player_id"], data, force=event == "player_added")
            self.publish_player(data["player_id"])
        elif event == "player_removed" and oid:
            self.players.pop(str(oid), None)
            self._seen.pop(str(oid), None)
            self.publish_player(str(oid))
        elif event in ("queue_added", "queue_updated") and isinstance(data, dict) and data.get("queue_id"):
            self.queues[data["queue_id"]] = data
            self._publish_queue(data["queue_id"])
        elif event == "queue_time_updated" and oid in self.queues:
            # MA sends this every second while playing. Readers extrapolate from
            # media_position_updated_at, as HA's do, so only a jump (a seek) is published:
            # a state write per second per speaker would flood the history store.
            q = self.queues[oid]
            try:
                new = float(data)
            except (TypeError, ValueError):
                return
            now = time.time()
            old, ts = q.get("elapsed_time"), q.get("elapsed_time_last_updated")
            expected = None
            if old is not None and ts:
                expected = float(old) + (now - float(ts) if q.get("state") == "playing" else 0.0)
            q["elapsed_time"], q["elapsed_time_last_updated"] = new, now
            if expected is None or abs(new - expected) > 5:
                self._publish_queue(str(oid))

    def _publish_queue(self, queue_id: str) -> None:
        for pid, p in self.players.items():
            if pid == queue_id or p.get("active_source") == queue_id:
                self.publish_player(pid)

    # -- state ------------------------------------------------------------------------
    def entity_for(self, player_id: str) -> EntityEntry | None:
        return next((e for e in self.entities if e.domain == "media_player" and e.unique_id == player_id), None)

    def player_for(self, entity: EntityEntry) -> dict[str, Any]:
        p = self.players.get(entity.unique_id)
        if p is None:
            raise DeviceUnavailable(f"Music Assistant has no player {entity.unique_id} for {entity.entity_id}")
        return p

    def gone_entities(self) -> dict[str, str]:
        """Players Music Assistant no longer lists at all (removed there), and their favourite buttons.

        A player MA still lists but cannot reach (a TV that is off, a laptop that is away) is only
        unavailable, never gone.
        """
        if not self._listed or self.conn is None or not self.conn.connected:
            return {}
        gone: dict[str, str] = {}
        for e in self.entities:
            pid = e.unique_id
            if e.domain == "button":
                pid = pid.removesuffix(FAVORITE_SUFFIX)
            elif e.domain != "media_player":
                continue
            if pid and pid not in self.players:
                gone[e.entity_id] = f"Music Assistant has no player {pid} any more"
        return gone

    def queue_for(self, player: dict[str, Any]) -> dict[str, Any] | None:
        src = player.get("active_source")
        if src and src in self.queues:
            return self.queues[src]
        return self.queues.get(player["player_id"])

    def publish_all(self) -> None:
        for e in self.entities:
            if e.domain == "media_player":
                self.publish_player(e.unique_id)
            elif e.domain == "button":
                self.publish(e, self._pressed.get(e.unique_id, "unknown"), {})

    @staticmethod
    def _features(p: dict[str, Any]) -> int:
        feats = set(p.get("supported_features") or [])
        sf = BASE_FEATURES
        if "volume_set" in feats or p.get("volume_control", "none") != "none":
            sf |= F.VOLUME_SET | F.VOLUME_STEP
        if "volume_mute" in feats or p.get("mute_control", "none") != "none":
            sf |= F.VOLUME_MUTE
        if "power" in feats or p.get("power_control", "none") != "none":
            sf |= F.TURN_ON | F.TURN_OFF
        if "set_members" in feats:
            sf |= F.GROUPING
        if "select_source" in feats:
            sf |= F.SELECT_SOURCE
        if "select_sound_mode" in feats:
            sf |= F.SELECT_SOUND_MODE
        return sf

    def player_state(self, p: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if not p.get("available", True) or not p.get("enabled", True):
            return UNAVAILABLE, {}
        q = self.queue_for(p)
        queue_active = q is not None and bool(q.get("active"))
        raw = (q.get("state") if queue_active and q else None) or p.get("playback_state") or p.get("state") or "idle"
        state = raw if raw in ("playing", "paused", "idle") else "idle"
        if p.get("powered") is False:
            state = "off"
        media = p.get("current_media") or {}
        item = ((q or {}).get("current_item") or {}) if queue_active else {}
        mitem = item.get("media_item") or {}
        artists = mitem.get("artists") or []
        album = mitem.get("album") or {}
        if queue_active and q:
            position, pos_ts = q.get("elapsed_time"), q.get("elapsed_time_last_updated")
        else:
            position = media.get("elapsed_time", p.get("elapsed_time"))
            pos_ts = media.get("elapsed_time_last_updated", p.get("elapsed_time_last_updated"))
        image = media.get("image_url") or _image_url(item.get("image") or _item_image(mitem), self.base_url)
        members = [m for m in (p.get("group_members") or p.get("group_childs") or []) if m != p["player_id"]]
        member_ids = [e.entity_id for m in [p["player_id"], *members] if (e := self.entity_for(m))] if members else None
        sources = [s.get("name") or s.get("id") for s in (p.get("source_list") or []) if isinstance(s, dict)]
        active_source = p.get("active_source")
        source_name = next((s.get("name") for s in (p.get("source_list") or [])
                            if isinstance(s, dict) and s.get("id") == active_source), None)
        if state == "off":
            # A powered-off player is on no source. A sleeping Google TV still names its last
            # app (Spotify) to Music Assistant, which made Jarvis show it on the TV.
            active_source = source_name = None
        attrs: dict[str, Any] = {
            "volume_level": p["volume_level"] / 100 if isinstance(p.get("volume_level"), (int, float)) else None,
            "is_volume_muted": p.get("volume_muted"),
            "group_members": member_ids,
            "source_list": sources or None,
            "source": source_name,
            "shuffle": q.get("shuffle_enabled") if q else None,
            "repeat": q.get("repeat_mode") if q else None,
            "app_id": "music_assistant" if queue_active else active_source,
            "mass_player_type": p.get("type"),
            "mass_player_id": p["player_id"],
            "active_queue": q.get("queue_id") if queue_active and q else None,
            "device_class": "speaker",
            "supported_features": self._features(p),
        }
        if state in ("playing", "paused", "idle") and (media or mitem):
            attrs.update({
                "media_content_id": media.get("uri") or mitem.get("uri"),
                "media_content_type": "music" if (media.get("media_type") or mitem.get("media_type"))
                in ("track", "radio", "podcast_episode", "audiobook", None) else media.get("media_type"),
                "media_title": media.get("title") or mitem.get("name") or item.get("name"),
                "media_artist": media.get("artist") or ", ".join(a.get("name", "") for a in artists) or None,
                "media_album_name": media.get("album") or album.get("name"),
                "media_album_artist": media.get("album_artist"),
                "media_duration": media.get("duration") or item.get("duration") or mitem.get("duration"),
                "media_position": position,
                "media_position_updated_at": utc_iso(pos_ts) if position is not None else None,
                "entity_picture": image,
            })
        out = clean(attrs)
        out.setdefault("active_queue", None)  # HA always carries the key; Jarvis tests it for None
        return state, out

    def publish_player(self, player_id: str) -> None:
        ent = self.entity_for(player_id)
        if ent is None:
            return
        p = self.players.get(player_id)
        if p is None:
            self.mark_unavailable([ent])
            return
        state, attrs = self.player_state(p)
        self._confirm_info(ent, p)
        if state == UNAVAILABLE:
            self.mark_unavailable([ent])
        else:
            self.publish(ent, state, attrs)

    def _confirm_info(self, ent: EntityEntry, p: dict[str, Any]) -> None:
        info = p.get("device_info") if isinstance(p.get("device_info"), dict) else {}
        if not ent.device_id or not info:
            return
        mac = normalize_mac(info.get("mac_address"))
        dev = self.hub.devices.get(ent.device_id)
        if dev is not None and self._shared(dev):
            # Another integration's device (an ESPHome satellite, a TV): its maker, model and firmware
            # are that integration's to report. MA's guess ("Echo Dot 3 (hassmic)") must not replace them.
            if mac:
                self.confirm_device(ent, connections=[["mac", mac]])
            return
        self.confirm_device(ent, manufacturer=info.get("manufacturer") or None, model=info.get("model") or None,
                            model_id=info.get("model_id") or None,
                            sw_version=info.get("software_version") or None,
                            connections=[["mac", mac]] if mac else [])

    # -- entity services ------------------------------------------------------------------
    async def async_call(self, entity: EntityEntry, domain: str, service: str, data: dict[str, Any]) -> Any:
        if domain == "button" and service == "press":
            pid = entity.unique_id.removesuffix(FAVORITE_SUFFIX)
            await self.cmd("players/add_currently_playing_to_favorites", player_id=pid)
            self._pressed[entity.unique_id] = utc_iso()
            self.publish(entity, self._pressed[entity.unique_id], {})
            return None
        if domain != "media_player":
            raise ServiceNotFound(f"music_assistant has no {domain}.{service}")
        p = self.player_for(entity)
        pid = p["player_id"]
        q = self.queue_for(p)
        qid = q["queue_id"] if q else pid
        simple = {"media_play": "players/cmd/play", "media_pause": "players/cmd/pause",
                  "media_play_pause": "players/cmd/play_pause", "media_stop": "players/cmd/stop",
                  "media_next_track": "players/cmd/next", "media_previous_track": "players/cmd/previous",
                  "volume_up": "players/cmd/volume_up", "volume_down": "players/cmd/volume_down"}
        if service in simple:
            await self.cmd(simple[service], player_id=pid)
        elif service in ("turn_on", "turn_off", "toggle"):
            powered = service == "turn_on" or (service == "toggle" and p.get("powered") is False)
            await self.cmd("players/cmd/power", player_id=pid, powered=powered)
        elif service == "volume_set":
            await self.cmd("players/cmd/volume_set", player_id=pid,
                           volume_level=round(clamp01(data.get("volume_level", 0)) * 100))
        elif service == "volume_mute":
            await self.cmd("players/cmd/volume_mute", player_id=pid, muted=bool(data.get("is_volume_muted", True)))
        elif service == "media_seek":
            await self.cmd("players/cmd/seek", player_id=pid, position=round(float(data.get("seek_position") or 0)))
        elif service == "shuffle_set":
            await self.cmd("player_queues/shuffle", queue_id=qid, shuffle_enabled=bool(data.get("shuffle")))
        elif service == "repeat_set":
            mode = str(data.get("repeat") or "off")
            if mode not in ("off", "one", "all"):
                raise HubError(f"repeat must be off, one or all, not {mode!r}")
            await self.cmd("player_queues/repeat", queue_id=qid, repeat_mode=mode)
        elif service == "clear_playlist":
            await self.cmd("player_queues/clear", queue_id=qid)
        elif service == "select_source":
            source = str(data.get("source") or "")
            sid = next((s.get("id") for s in (p.get("source_list") or [])
                        if isinstance(s, dict) and source in (s.get("id"), s.get("name"))), source)
            await self.cmd("players/cmd/select_source", player_id=pid, source=sid)
        elif service == "join":
            members = [m for m in self.member_player_ids(data.get("group_members")) if m != pid]
            if not members:
                raise HubError("media_player.join needs group_members other than the leader")
            await self.cmd("players/cmd/set_members", target_player=pid, player_ids_to_add=members)
        elif service == "unjoin":
            leader = p.get("synced_to")
            if leader and leader != pid:  # a member leaves its leader's group
                await self.cmd("players/cmd/set_members", target_player=leader, player_ids_to_remove=[pid])
            else:  # a leader dissolves its group
                await self.cmd("players/cmd/ungroup", player_id=pid)
        elif service == "play_media":
            extra = data.get("extra") or {}
            if data.get("announce"):
                await self.play_announcement(pid, str(data.get("media_content_id") or ""),
                                             extra.get("use_pre_announce"), extra.get("announce_volume"))
            else:
                await self.play_media(pid, data.get("media_content_id"), media_type=_ma_type(data.get(
                    "media_content_type")), enqueue=data.get("enqueue"), radio_mode=extra.get("radio_mode"))
        else:
            raise ServiceNotFound(f"music_assistant cannot run media_player.{service}")
        return None

    def member_player_ids(self, members: Any) -> list[str]:
        """``group_members`` entity ids -> MA player ids.

        An MA entity maps by its unique_id (the player id). Any other entity is
        accepted when MA knows it: MA's Home Assistant player provider uses the
        entity id itself as the player id, and an entity on the same device as
        an MA player (a Cast entity and its MA twin) means that player.
        """
        out: list[str] = []
        for eid in [str(m) for m in as_list(members) if str(m).strip()]:
            pid = self._player_id_for_entity(eid)
            if pid is None:
                raise HubError(f"{eid} is not a Music Assistant player, so it cannot join a Music Assistant group")
            if pid not in out:
                out.append(pid)
        return out

    def _player_id_for_entity(self, entity_id: str) -> str | None:
        ent = self.hub.entities.get(entity_id)
        if ent is not None and ent.config_entry_id == self.entry.entry_id and ent.domain == "media_player":
            return ent.unique_id
        if entity_id in self.players:
            return entity_id
        if ent is not None and ent.device_id:
            twin = next((e for e in self.entities if e.domain == "media_player" and e.device_id == ent.device_id), None)
            if twin is not None:
                return twin.unique_id
        return None

    # -- the operations both entity and music_assistant.* services use -------------------
    async def resolve_uris(self, media_ids: Any, media_type: str | None, artist: str | None = None,
                           album: str | None = None) -> list[str]:
        uris: list[str] = []
        for mid in [str(m) for m in as_list(media_ids) if str(m).strip()]:
            if "://" in mid:
                uris.append(mid)
                continue
            if media_type and mid.isnumeric():
                item = await self.cmd("music/item", media_type=media_type, item_id=mid,
                                      provider_instance_id_or_domain="library")
            else:
                item = await self.cmd("music/item_by_name", name=mid, artist=artist, album=album,
                                      media_type=media_type)
            if not isinstance(item, dict) or not item.get("uri"):
                raise HubError(f"Music Assistant found nothing for {mid!r}")
            uris.append(item["uri"])
        if not uris:
            raise HubError("play_media needs a media_id")
        return uris

    async def play_media(self, player_id: str, media_ids: Any, *, media_type: str | None = None,
                         artist: str | None = None, album: str | None = None, enqueue: str | None = None,
                         radio_mode: bool | None = None, user: str | None = None) -> None:
        """``user`` (an MA account id or username) makes MA start playback as that person, so their
        play history and resume points are the ones used and updated (MA's impersonation argument)."""
        uris = await self.resolve_uris(media_ids, media_type, artist, album)
        option = ENQUEUE.get(str(enqueue)) if enqueue else None
        await self.cmd("player_queues/play_media", queue_id=player_id, media=uris, option=option,
                       radio_mode=True if radio_mode else None, user=str(user) if user else None,
                       timeout=PLAY_MEDIA_TIMEOUT_S)

    async def play_announcement(self, player_id: str, url: str, use_pre_announce: Any = None,
                                announce_volume: Any = None, pre_announce_url: str | None = None) -> None:
        if not url:
            raise HubError("play_announcement needs a url")
        await self.cmd("players/cmd/play_announcement", player_id=player_id, url=url,
                       pre_announce=None if use_pre_announce is None else bool(use_pre_announce),
                       volume_level=None if announce_volume is None else int(announce_volume),
                       pre_announce_url=pre_announce_url)

    def media_item_dict(self, item: Any) -> dict[str, Any]:
        """HA's ``media_item_dict_from_mass_item`` shape."""
        if not isinstance(item, dict):
            return {}
        out: dict[str, Any] = {
            "media_type": item.get("media_type"), "uri": item.get("uri"), "name": item.get("name"),
            "version": item.get("version", ""), "image": _image_url(_item_image(item), self.base_url),
        }
        if item.get("artists"):
            out["artists"] = [self.media_item_dict(a) for a in item["artists"]]
        if isinstance(item.get("album"), dict):
            out["album"] = self.media_item_dict(item["album"])
        return out

    def queue_item_dict(self, qi: Any) -> dict[str, Any] | None:
        if not isinstance(qi, dict):
            return None
        out = {"queue_item_id": qi.get("queue_item_id"), "name": qi.get("name"), "duration": qi.get("duration"),
               "media_item": self.media_item_dict(qi.get("media_item"))}
        title = ((qi.get("streamdetails") or {}).get("stream_title"))
        if title:
            out["stream_title"] = title
        return out

    async def queue_response(self, player_id: str) -> dict[str, Any]:
        p = self.players.get(player_id) or {"player_id": player_id}
        q = None
        with contextlib.suppress(HubError):
            q = await self.cmd("player_queues/get_active_queue", player_id=player_id)
        q = q if isinstance(q, dict) else self.queue_for(p)
        if not q:
            raise HubError(f"Music Assistant has no queue for {player_id}")
        return {"queue_id": q.get("queue_id"), "active": q.get("active"), "name": q.get("display_name"),
                "items": q.get("items"), "shuffle_enabled": q.get("shuffle_enabled"),
                "repeat_mode": q.get("repeat_mode"), "current_index": q.get("current_index"),
                "elapsed_time": q.get("elapsed_time"), "current_item": self.queue_item_dict(q.get("current_item")),
                "next_item": self.queue_item_dict(q.get("next_item"))}

    async def search(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "")
        artist, album = data.get("artist"), data.get("album")
        if album and artist:
            name = f"{artist} - {album} - {name}"
        elif album:
            name = f"{album} - {name}"
        elif artist:
            name = f"{artist} - {name}"
        types = [str(t) for t in as_list(data.get("media_type"))] or None
        result = await self.cmd("music/search", search_query=name, media_types=types,
                                limit=int(data.get("limit") or 5), library_only=bool(data.get("library_only", False)),
                                user=str(data["user"]) if data.get("user") else None)
        result = result if isinstance(result, dict) else {}
        return {k: [self.media_item_dict(i) for i in (result.get(k) or [])] for k in SEARCH_KEYS}

    async def get_library(self, data: dict[str, Any]) -> dict[str, Any]:
        media_type = str(data.get("media_type") or "")
        if media_type not in LIBRARY:
            raise HubError(f"get_library media_type must be one of {sorted(LIBRARY)}")
        limit, offset = int(data.get("limit") or 25), int(data.get("offset") or 0)
        order_by = data.get("order_by")
        args: dict[str, Any] = {"favorite": data.get("favorite"), "search": data.get("search"), "limit": limit,
                                "offset": offset, "order_by": order_by}
        if media_type == "album" and data.get("album_type"):
            args["album_types"] = as_list(data.get("album_type"))
        if media_type == "artist" and data.get("album_artists_only") is not None:
            args["album_artists_only"] = bool(data.get("album_artists_only"))
        items = await self.cmd(f"music/{LIBRARY[media_type]}/library_items", **args) or []
        return {"items": [self.media_item_dict(i) for i in items], "limit": limit, "offset": offset,
                "order_by": order_by, "media_type": media_type}


def _ma_type(content_type: Any) -> str | None:
    ct = str(content_type or "").lower()
    return {"music": None, "url": None, "": None, "playlist": "playlist", "album": "album", "artist": "artist",
            "track": "track", "radio": "radio", "podcast": "podcast", "audiobook": "audiobook",
            "genre": "genre", "folder": "folder"}.get(ct)


SERVICE_SCHEMAS: dict[str, dict[str, Any]] = {
    # ``user``: the MA account to act as (play history, resume points); omitted, the hub's own login.
    "play_media": {"media_id": {"required": True}, "media_type": {}, "artist": {}, "album": {}, "enqueue": {},
                   "radio_mode": {}, "user": {}},
    "play_announcement": {"url": {"required": True}, "use_pre_announce": {}, "announce_volume": {}},
    "transfer_queue": {"source_player": {}, "auto_play": {}},
    "get_queue": {},
    "search": {"config_entry_id": {}, "name": {"required": True}, "media_type": {}, "artist": {}, "album": {},
               "limit": {}, "library_only": {}, "user": {}},
    "get_library": {"config_entry_id": {}, "media_type": {"required": True}, "favorite": {}, "search": {},
                    "limit": {}, "offset": {}, "order_by": {}, "album_type": {}, "album_artists_only": {}},
}


def _targets(hub, call: ServiceCall) -> list[tuple[MusicAssistantDriver, EntityEntry]]:
    out = []
    for eid in call.entity_ids:
        ent = hub.entities.get(eid)
        drv = hub.drivers.get(ent.config_entry_id or "") if ent else None
        if isinstance(drv, MusicAssistantDriver) and ent is not None and ent.domain == "media_player":
            out.append((drv, ent))
    if not out:
        raise HubError(f"music_assistant.{call.service} needs a Music Assistant media_player target")
    return out


def _driver_for_entry(hub, call: ServiceCall) -> MusicAssistantDriver:
    wanted = call.data.get("config_entry_id")
    drivers = [d for d in hub.drivers.values() if isinstance(d, MusicAssistantDriver)]
    for d in drivers:
        if not wanted or d.entry.entry_id == wanted:
            return d
    if drivers:  # an entry id from the HA era that the hub renamed still means "the" MA server
        return drivers[0]
    raise HubError("Music Assistant is not running")


async def _ma_service(hub, call: ServiceCall) -> Any:
    """HA's ``music_assistant.*`` services, with the data keys HA's integration takes."""
    d = call.data
    s = call.service
    if s == "search":
        return await _driver_for_entry(hub, call).search(d)
    if s == "get_library":
        return await _driver_for_entry(hub, call).get_library(d)
    targets = _targets(hub, call)
    if s == "get_queue":
        return {ent.entity_id: await drv.queue_response(ent.unique_id) for drv, ent in targets}
    for drv, ent in targets:
        pid = ent.unique_id
        if s == "play_media":
            await drv.play_media(pid, d.get("media_id"), media_type=d.get("media_type"), artist=d.get("artist"),
                                 album=d.get("album"), enqueue=d.get("enqueue"), radio_mode=d.get("radio_mode"),
                                 user=d.get("user"))
        elif s == "play_announcement":
            await drv.play_announcement(pid, str(d.get("url") or ""), d.get("use_pre_announce"),
                                        d.get("announce_volume"), d.get("pre_announce_url"))
        elif s == "transfer_queue":
            source_qid = None
            if d.get("source_player"):
                src = hub.entities.get(str(d["source_player"]))
                if src is None:
                    raise HubError(f"unknown source_player {d['source_player']}")
                sp = drv.players.get(src.unique_id) or {"player_id": src.unique_id}
                sq = drv.queue_for(sp)
                source_qid = sq["queue_id"] if sq else src.unique_id
            else:
                source_qid = next((qid for qid, q in drv.queues.items() if q.get("state") == "playing"), None)
                if source_qid is None:
                    raise HubError("Source queue not specified and no active queue found.")
            await drv.cmd("player_queues/transfer", source_queue_id=source_qid, target_queue_id=pid,
                          auto_play=d.get("auto_play"))
            # Whichever end of the transfer is a web player learns the other end's room as
            # its last-played room (services/homehub/web_player_rooms.py); never a pinned one.
            from services.homehub import web_player_rooms

            source_pid = str((drv.queues.get(source_qid) or {}).get("player_id") or source_qid)
            source_eid = str(d.get("source_player") or "") or next(
                (e.entity_id for e in hub.entities.values() if e.unique_id == source_pid), "")
            web_player_rooms.record_transfer(hub, source_eid, ent.entity_id)
        else:
            raise ServiceNotFound(f"music_assistant.{s} is not supported")
    return None
