# services/execution/handlers/roku.py
"""
Roku media playback and transport commands via Home Assistant's roku integration.

Roku uses a two-part approach for music:
  1. ECP launch of Media Assistant (782875) for the rich music UI
  2. Music Assistant service call on the MA player sibling for actual audio

For transport:
  - remote.send_command on the remote.<object_id> entity (the roku integration
    only registers roku.search; there is no roku.press service)
  - roku.launch: Launch an app by app_id
"""
import asyncio
import logging
from typing import Any

try:
    import device_discovery
    import device_registry
    import ha_client
    from schemas import ExecutionResult
except ImportError:
    from .. import device_discovery, device_registry, ha_client
    from ..schemas import ExecutionResult

from services.shared.ma_player import is_music_assistant_player

try:
    from services.common import ma_identity
except ImportError:
    from services.common import ma_identity  # type: ignore

log = logging.getLogger("execution.roku")

ROKU_KEYS = {
    "home": "home", "back": "back", "backspace": "backspace",
    "enter": "select", "select": "select", "ok": "select",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "play": "play", "pause": "play", "resume": "play",
    "fast_forward": "forward", "rewind": "reverse",
    # Roku's "*" (options) key is the closest thing it has to a menu button.
    "replay": "replay", "info": "info", "menu": "info", "search": "search",
    "find_remote": "find_remote",
    "volume_up": "volume_up", "volume_down": "volume_down",
    "mute": "volume_mute", "volume_mute": "volume_mute",
    "power": "power", "power_on": "power", "power_off": "power",
    "turn_on": "power", "turn_off": "power", "sleep": "power",
    "input_av1": "input_av1", "input_hdmi1": "input_hdmi1",
    "input_hdmi2": "input_hdmi2", "input_hdmi3": "input_hdmi3",
    "input_hdmi4": "input_hdmi4", "input_tuner": "input_tuner",
}

ROKU_APPS = {
    "netflix": "12", "youtube": "837", "hulu": "2285",
    "disney_plus": "291097", "prime_video": "13",
    "plex": "13535", "tubi": "26079", "peacock": "427192",
    "paramount_plus": "428927", "hbo_max": "301921", "apple_tv": "472192",
    "media_assistant": "782875",
}

MEDIA_ASSISTANT_CHANNEL_ID = "782875"


async def is_roku_device(ha_url: str, ha_token: str, entity_id: str) -> bool:
    """Check if a media_player entity is a Roku device (the hub's index answers when it has one)."""
    try:
        from services.execution.announce_handlers import indexed_platform
    except ImportError:
        from ..announce_handlers import indexed_platform  # type: ignore[no-redef]
    platform = await indexed_platform(ha_url, ha_token, entity_id, "Roku detection")
    if platform is not None:
        return platform == "roku"
    entity_id_lower = entity_id.lower()
    if "roku" in entity_id_lower:
        return True

    state = await ha_client.get_state(ha_url, ha_token, entity_id)
    if not state:
        return False
    attrs = state.get("attributes", {})
    app_id = (attrs.get("app_id") or "").lower()
    roku_indicators = ("roku.", "com.roku.", "roku media player")
    if any(ind in app_id for ind in roku_indicators):
        return True
    try:
        from services.execution.announce_handlers import detect_tv_type
    except ImportError:
        from ..announce_handlers import detect_tv_type  # type: ignore[no-redef]
    if detect_tv_type(entity_id, state.get("state", "unknown"), attrs) == "roku":
        return True
    source_list = [s.lower() for s in (attrs.get("source_list") or [])]
    roku_sources = {"home", "roku media player", "the roku channel"}
    return bool(roku_sources & set(source_list))


async def get_roku_ip(ha_url: str, ha_token: str, entity_id: str) -> str | None:
    """Discover Roku IP via unified discovery pipeline."""
    result = await device_discovery.discover_device(
        entity_id, ha_url, ha_token, device_type="roku"
    )
    if result:
        return result.get("ip")
    return None


async def find_ma_player_sibling(ha_url: str, ha_token: str, roku_entity: str) -> str | None:
    """Find the Music Assistant player entity that is a sibling of the Roku entity.

    Only returns MA players that have an active_queue (i.e., are connected to a MA output).
    """
    try:
        from services.execution.announce_handlers import resolve_tv_companions, routing_index
    except ImportError:
        from ..announce_handlers import resolve_tv_companions, routing_index  # type: ignore[no-redef]
    idx = await routing_index(ha_url, ha_token, "Roku Music Assistant sibling")
    all_states = await ha_client.get_states(ha_url, ha_token)
    if not all_states:
        return None

    if idx is not None:
        # The MA player whose queue drives this Roku, or one on its device or in its area.
        ma = resolve_tv_companions(roku_entity, all_states, idx=idx).get("ma_sibling")
        queues = {s.get("entity_id"): (s.get("attributes") or {}).get("active_queue") for s in all_states}
        if ma and ma != roku_entity and queues.get(ma):
            log.info(f"[roku] Found MA player sibling via the capability index: {ma}")
            return ma
        log.warning(f"[roku] No MA player sibling with active queue found for {roku_entity} (capability index)")
        return None

    roku_friendly = ""
    for state in all_states:
        if state.get("entity_id") == roku_entity:
            roku_friendly = state.get("attributes", {}).get("friendly_name", "").lower()
            break

    if roku_friendly:
        for state in all_states:
            eid = state.get("entity_id", "")
            if not eid.startswith("media_player.") or eid == roku_entity:
                continue
            attrs = state.get("attributes", {})
            friendly = attrs.get("friendly_name", "").lower()
            active_queue = attrs.get("active_queue")

            # Must have an active MA queue to be a valid playback target
            if not active_queue:
                continue

            is_ma = is_music_assistant_player(attrs, eid, require_active_queue=True)

            if is_ma and (roku_friendly in friendly or friendly in roku_friendly):
                log.info(f"[roku] Found MA player sibling: {eid} (queue: {active_queue})")
                return eid

    ma_comp = resolve_tv_companions(roku_entity, all_states).get("ma_sibling")
    if ma_comp:
        for state in all_states:
            if state.get("entity_id") == ma_comp and state.get("attributes", {}).get("active_queue"):
                log.info(f"[roku] Found MA player sibling via companion resolver: {ma_comp}")
                return ma_comp

    log.warning(f"[roku] No MA player sibling with active queue found for {roku_entity}")
    return None


def _ma_uri_type(query: str) -> str | None:
    """The media type of a Music Assistant URI ("library://playlist/5" -> "playlist").

    None for a plain search phrase or a web address.
    """
    scheme, sep, rest = query.partition("://")
    if not sep or scheme.lower() in ("http", "https"):
        return None
    kind = rest.split("/", 1)[0]
    return kind or None


async def roku_play_music(ha_url: str, ha_token: str, roku_entity: str, query: str,
                          mass_config_entry_id: str = "", enqueue: str = "replace",
                          user_context: Any = None) -> ExecutionResult:
    """
    Play music on Roku using the two-part approach:
    1. Launch Media Assistant (782875) via ECP for the UI
    2. Call music_assistant/play_media on the MA player sibling for audio

    ``user_context`` (optional, for backward compatibility) carries the
    identified person: on the household Music Assistant the MA service calls
    pass ``user`` so playback is filed under their account rather than the
    household login. Calls straight to a person's own MA server use its token.
    """
    act_as = ma_identity.act_as(user_context)
    log.info(f"[roku.music] Playing '{query}' on {roku_entity}")

    # Resolve MA config entry at runtime if not seeded
    if not mass_config_entry_id:
        mass_config_entry_id = await ha_client.find_mass_config_entry(ha_url, ha_token)
        if not mass_config_entry_id:
            log.warning("[roku.music] No MA config entry found, search will fallback to raw query")

    roku_ip = await get_roku_ip(ha_url, ha_token, roku_entity)
    if not roku_ip:
        log.warning("[roku.music] Could not find Roku IP, falling back to MA-only")
        ma_entity = await find_ma_player_sibling(ha_url, ha_token, roku_entity)
        if ma_entity:
            result = await ha_client.call_service(
                ha_url, ha_token, "music_assistant", "play_media", ma_entity,
                {"media_id": query, "media_type": _ma_uri_type(query) or "track", "enqueue": enqueue, **act_as},
            )
            if result.get("ok"):
                return ExecutionResult(status="SUCCESS", message=f"Playing '{query}' on {roku_entity} (MA only).", service="roku_music")

    ma_entity = await find_ma_player_sibling(ha_url, ha_token, roku_entity)
    if not ma_entity:
        return ExecutionResult(status="FAILURE", message=f"Could not find Music Assistant player for {roku_entity}.", service="roku_music")

    import aiohttp
    params = {"t": "a", "autoplay": "true"}

    song_name = query
    artist_name = ""
    ma_media_id = query
    ma_media_type = "track"
    full_library_uri = None

    # A Music Assistant item picked in the app (a playlist, album, track) is
    # played as given; searching its URI as a name would find something else.
    uri_type = _ma_uri_type(query)
    search_result: dict = {}
    if uri_type:
        full_library_uri = query
        ma_media_type = uri_type
    else:
        search_result = await ha_client.call_service(
            ha_url, ha_token, "music_assistant", "search", entity_id="",
            service_data={
                "config_entry_id": mass_config_entry_id,
                "name": query,
                "media_type": ["track", "artist", "album", "playlist"],
                "limit": 1,
                **act_as,
            },
            return_response=True,
        )

    if search_result.get("ok") and search_result.get("service_response"):
        raw = search_result["service_response"]
        resp = raw.get("service_response", raw)
        for category in ["tracks", "albums", "artists", "playlists"]:
            items = resp.get(category, [])
            if items:
                item = items[0]
                song_name = item.get("name", item.get("title", query))
                artists = item.get("artists") or []  # HA's music_assistant.search shape: a list of artists
                artist = item.get("artist") if isinstance(item.get("artist"), dict) else (
                    artists[0] if artists and isinstance(artists[0], dict) else {})
                artist_name = artist.get("name", "")
                uri = item.get("uri", query)
                # Keep full library:// URI for MA services
                if uri.startswith("library://"):
                    full_library_uri = uri
                    parts = uri.replace("library://", "").split("/")
                    if len(parts) >= 2:
                        ma_media_type = parts[0]
                        ma_media_id = parts[1]
                    else:
                        ma_media_id = uri
                else:
                    ma_media_id = uri
                    ma_media_type = category.rstrip("s")
                params["songName"] = song_name
                if artist_name:
                    params["artistName"] = artist_name
                image = item.get("image")
                if image:
                    if isinstance(image, dict):
                        params["albumArt"] = image.get("path", image.get("url", ""))
                    elif isinstance(image, str):
                        params["albumArt"] = image
                log.info(f"[roku.music] MA search match: {song_name} by {artist_name} (uri={full_library_uri or ma_media_id}, type={ma_media_type})")
                break
    elif not uri_type:
        params["songName"] = song_name

    ecp_url = f"http://{roku_ip}:8060/launch/{MEDIA_ASSISTANT_CHANNEL_ID}"
    # Only a new play brings the channel up; queueing behind what plays leaves it alone.
    if enqueue == "replace":
        try:
            log.info(f"[roku.music] Launching Media Assistant via ECP: {ecp_url}")
            connector = aiohttp.TCPConnector()
            async with (
                aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=10)) as client,
                client.post(ecp_url, params=params) as resp,
            ):
                log.info(f"[roku.music] ECP response: {resp.status}")
                if resp.status in (200, 204):
                    await asyncio.sleep(3)
                else:
                    log.warning(f"[roku.music] ECP launch returned {resp.status}")
        except Exception as e:
            log.warning(f"[roku.music] ECP launch failed: {e}")
            await device_registry.invalidate_device(roku_entity)

    log.info(f"[roku.music] Delegating audio to MA: {ma_entity} media_id={ma_media_id} type={ma_media_type}")

    # MA 2.7+ natively supports Roku Media Assistant as a player provider.
    # MA handles transcoding and streaming to the Roku automatically.
    # Use music_assistant.play_media with the full library:// URI (MA translates it internally)
    play_media_id = full_library_uri if full_library_uri else ma_media_id

    # Primary: use music_assistant.play_media service with library:// URI
    result = await ha_client.call_service(
        ha_url, ha_token, "music_assistant", "play_media", ma_entity,
        {"media_id": play_media_id, "media_type": ma_media_type, "enqueue": enqueue, **act_as},
    )
    if result.get("ok"):
        return ExecutionResult(status="SUCCESS", message=f"Playing '{song_name}' on {roku_entity}.", service="roku_music")

    # Fallback: try core media_player.play_media. A generic media_player call
    # cannot impersonate the person on Music Assistant, so do not silently fall
    # back to the household account when a person's MA identity is in play:
    # report the failure instead of attributing their play to someone else.
    if act_as:
        return ExecutionResult(
            status="FAILURE",
            message=(f"Music Assistant refused to play '{song_name}' as the identified person "
                     f"on {roku_entity}: {result.get('error') or 'no reason given'}"),
            service="roku_music", detail=result,
        )
    result = await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", ma_entity,
        {"media_content_id": play_media_id, "media_content_type": "music"},
    )
    if result.get("ok"):
        return ExecutionResult(status="SUCCESS", message=f"Playing '{song_name}' on {roku_entity}.", service="roku_music")

    return ExecutionResult(status="FAILURE", message=f"Failed to play music on {roku_entity}: {result.get('error')}", service="roku_music", detail=result)


async def roku_wake_device(ha_url: str, ha_token: str, roku_entity: str):
    """Wake up Roku device from idle/off state. Call in parallel with download."""
    state = await ha_client.get_state(ha_url, ha_token, roku_entity)
    if state:
        state_value = state.get("state", "")
        if state_value in ("off", "idle", "unavailable", "unknown"):
            log.info(f"[roku.wake] Device is '{state_value}', waking up...")
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", roku_entity)
            await asyncio.sleep(2)
            remote_entity = await ha_client.find_companion_remote(ha_url, ha_token, roku_entity)
            await ha_client.call_service(ha_url, ha_token, "remote", "send_command", remote_entity, {"command": "Home"})
            await asyncio.sleep(2)


async def roku_play_video(ha_url: str, ha_token: str, roku_entity: str, video_url: str,
                          title: str = "Video") -> ExecutionResult:
    """
    Play video on Roku using Media Assistant ECP deeplink.
    Media Assistant supports video playback via t=v and u=[URL] parameters.
    """
    log.info(f"[roku.video] Playing '{title}' on {roku_entity}")

    roku_ip = await get_roku_ip(ha_url, ha_token, roku_entity)
    if not roku_ip:
        return ExecutionResult(status="FAILURE", message=f"Could not find Roku IP for {roku_entity}.", service="roku_video")

    # Smart Power Sync: Wake device from idle/screensaver
    state = await ha_client.get_state(ha_url, ha_token, roku_entity)
    if state:
        state_value = state.get("state", "")
        if state_value in ("off", "idle", "unavailable", "unknown"):
            log.info(f"[roku.video] Device is '{state_value}', waking up...")
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", roku_entity)
            await asyncio.sleep(2)
            # Send Home key to force display wake from screensaver
            remote_entity = await ha_client.find_companion_remote(ha_url, ha_token, roku_entity)
            await ha_client.call_service(ha_url, ha_token, "remote", "send_command", remote_entity, {"command": "Home"})
            await asyncio.sleep(2)

    import re

    import aiohttp
    clean_title = re.sub(r'[^\w\s\-\.\(\)\[\]]', '', title)[:100]
    params = {"t": "v", "u": video_url, "videoName": clean_title or "Video", "videoFormat": "mp4"}

    ecp_url = f"http://{roku_ip}:8060/launch/{MEDIA_ASSISTANT_CHANNEL_ID}"
    try:
        log.info(f"[roku.video] Launching Media Assistant via ECP: {ecp_url}")
        connector = aiohttp.TCPConnector()
        async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=30)) as client:
            async with client.post(ecp_url, params=params, data={}) as resp:
                log.info(f"[roku.video] ECP response: {resp.status}")
                if resp.status in (200, 204):
                    await asyncio.sleep(3)
                    state = await ha_client.get_state(ha_url, ha_token, roku_entity)
                    state_value = state.get("state", "unknown") if state else "unknown"
                    log.info(f"[roku.video] Post-launch state: {state_value}")
                    if state_value in ("off", "idle", "unavailable", "unknown"):
                        log.info(f"[roku.video] Device still '{state_value}', sending Home key to wake display...")
                        remote_entity = await ha_client.find_companion_remote(ha_url, ha_token, roku_entity)
                        await ha_client.call_service(ha_url, ha_token, "remote", "send_command", remote_entity, {"command": "Home"})
                        await asyncio.sleep(2)
                        state = await ha_client.get_state(ha_url, ha_token, roku_entity)
                        state_value = state.get("state", "unknown") if state else "unknown"
                        log.info(f"[roku.video] After Home key state: {state_value}")
                    return ExecutionResult(status="SUCCESS", message=f"Now playing: {title} on {roku_entity}.", service="roku_video")
            log.warning(f"[roku.video] ECP launch returned {resp.status}")
    except Exception as e:
        log.warning(f"[roku.video] ECP launch failed: {e}")
        await device_registry.invalidate_device(roku_entity)

    return ExecutionResult(status="FAILURE", message=f"Failed to play video on {roku_entity}.", service="roku_video")


async def roku_press(ha_url: str, ha_token: str, entity_id: str, key: str) -> ExecutionResult:
    """Send a key press to a Roku device via remote.send_command."""
    roku_key = ROKU_KEYS.get(key.lower())
    if not roku_key:
        return ExecutionResult(
            status="FAILURE",
            message=f"Unsupported Roku command '{key}'.",
            service="roku_transport",
        )
    remote_entity = await ha_client.find_companion_remote(ha_url, ha_token, entity_id)
    log.info(f"[roku] Pressing '{roku_key}' on {remote_entity}")
    result = await ha_client.call_service(
        ha_url, ha_token, "remote", "send_command", remote_entity,
        {"command": [roku_key]}
    )
    if result.get("ok"):
        return ExecutionResult(status="SUCCESS", message=f"Sent '{key}' to {entity_id} (Roku).", service="roku_transport")
    return ExecutionResult(status="FAILURE", message=f"Failed to send '{key}' to Roku: {result.get('error')}", service="roku_transport", detail=result)


async def roku_launch(ha_url: str, ha_token: str, entity_id: str, app: str) -> ExecutionResult:
    """Launch an app on a Roku device."""
    app_id = ROKU_APPS.get(app.lower(), app)
    log.info(f"[roku] Launching app '{app_id}' on {entity_id}")
    # HA's Roku integration (and homehub) launch an app as play_media with media_content_type "app";
    # there is no roku.launch service.
    result = await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id,
        {"media_content_id": app_id, "media_content_type": "app"}
    )
    if result.get("ok"):
        return ExecutionResult(status="SUCCESS", message=f"Launched '{app}' on {entity_id} (Roku).", service="roku_transport")
    return ExecutionResult(status="FAILURE", message=f"Failed to launch '{app}' on Roku: {result.get('error')}", service="roku_transport", detail=result)


async def roku_home(ha_url: str, ha_token: str, entity_id: str) -> ExecutionResult:
    """Return Roku to home screen."""
    return await roku_press(ha_url, ha_token, entity_id, "home")


async def roku_back(ha_url: str, ha_token: str, entity_id: str) -> ExecutionResult:
    """Send back command on Roku."""
    return await roku_press(ha_url, ha_token, entity_id, "back")


async def roku_power_off(ha_url: str, ha_token: str, entity_id: str) -> ExecutionResult:
    """Power off Roku device."""
    return await roku_press(ha_url, ha_token, entity_id, "power_off")


async def roku_play_pause(ha_url: str, ha_token: str, entity_id: str, command: str) -> ExecutionResult:
    """Play or pause on Roku (same key toggles)."""
    return await roku_press(ha_url, ha_token, entity_id, "play")


async def roku_stop(ha_url: str, ha_token: str, entity_id: str) -> ExecutionResult:
    """Stop playback on Roku."""
    return await roku_press(ha_url, ha_token, entity_id, "stop")
