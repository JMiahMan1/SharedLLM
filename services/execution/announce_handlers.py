"""Unified TV & Device Communication Layer for Announcements, Alarms, and 1-Way / 2-Way Intercoms.

Supports multi-generation Smart TVs and media players via their native integrations:
- Roku TVs / Streaming Players (Roku OS ECP port 8060, Media Assistant app 782875, Music Assistant sibling)
- LG webOS TVs (webOS toast notifications via notify.lg_webos_* / webostv.command + audio via play_media / AirPlay MA sibling)
- Samsung TVs (Tizen 2016+ via Music Assistant / DLNA / WebSocket, and Legacy Orsay 2011-2015 via DLNA / room Cast companion)
- Android TV / Google TV (Wake via androidtv_remote / ADB + audio routing via Cast sibling / Music Assistant sibling)
- Chromecast / Google Cast (Direct HTTP WAV/MP3 streaming via cast integration)
- Sony Bravia, DLNA DMR, Music Assistant, and ESPHome voice satellites.
"""
import asyncio
import contextlib
import logging
import re
from typing import Any

from services.common.entity_ids import usable_entity_id
from services.execution import announce_clips

log = logging.getLogger("execution.announce")

# Supported feature flags (from HA media_player)
SUPPORT_SELECT_SOURCE = 1
SUPPORT_PLAY_MEDIA = 16384
SUPPORT_TURN_ON = 128
SUPPORT_TURN_OFF = 256
SUPPORT_VOLUME_SET = 4
SUPPORT_BROWSE_MEDIA = 131072
SUPPORT_MEDIA_ANNOUNCE = 1 << 20

# Exact supported_features bitmask for HA androidtv_remote media_player entities
ANDROIDTV_REMOTE_FEATURES = 153529
# Exact supported_features bitmask for HA cast media_player entities
CAST_FEATURES = 152461
# Exact supported_features bitmask for HA samsungtv / webostv media_player entities
TV_STANDARD_FEATURES = 24381

# Cast receiver app IDs
CAST_APP_IDS = {"cc1ad845", "9ac10326", "4475d545", "e8c61a77", "53c9a77e"}

# Android TV package prefixes
ANDROID_PACKAGE_PREFIXES = ("com.google.android.", "com.google.tv.", "com.android.", "com.sonymobile.android.")

# Android TV app_id indicators
ANDROID_INDICATORS = ("mediashell", "backdrop", "tvlauncher", "android.tv", "atv", "chromecast")

# Roku-specific source names
ROKU_SOURCES = {"home", "roku media player", "the roku channel", "roku tv intro"}

# Samsung Tizen-specific source names
SAMSUNG_SOURCES = {"samsung gamebreaks", "samsung promotion", "smartthings", "samsung tv plus", "universal guide"}

# LG webOS-specific source names
WEBOS_SOURCES = {"lg content store", "lg gaming portal", "home dashboard", "tv scheduler", "multi-view"}

# Common streaming apps (present on many platforms, but Roku has them as sources)
STREAMING_APPS = {
    "netflix", "hulu", "disney plus", "prime video", "youtube",
    "youtube tv", "peacock tv", "paramount plus", "tubi", "fandango at home",
}

# Known manufacturer/model patterns in entity_id or attributes
MANUFACTURER_PATTERNS = {
    "lg": "webos",
    "webos": "webos",
    "samsung": "samsung",
    "tizen": "samsung",
    "sony": "bravia",
    "bravia": "bravia",
    "roku": "roku",
    "hisense": "android_tv",
    "philips": "android_tv",
    "sharp": "roku",
    "tcl": "roku",
    "vizio": "generic_tv",
    "panasonic": "generic_tv",
    "toshiba": "generic_tv",
}

TV_PLATFORMS = {"roku", "webos", "samsung", "android_tv", "cast", "bravia", "generic_tv"}


def _get_ha_client():
    try:
        from services.execution import ha_client
        return ha_client
    except ImportError:
        import ha_client  # type: ignore[no-redef]
        return ha_client


def _get_device_discovery():
    try:
        from services.execution import device_discovery
        return device_discovery
    except ImportError:
        import device_discovery  # type: ignore[no-redef]
        return device_discovery


def _get_device_registry():
    try:
        from services.execution import device_registry
        return device_registry
    except ImportError:
        try:
            import device_registry  # type: ignore[no-redef]
            return device_registry
        except ImportError:
            return None


def _is_ma_player(attrs: dict, entity_id: str = "") -> bool:
    """Detect Music Assistant player even when state is 'off' and app_id is None."""
    if not isinstance(attrs, dict):
        return False
    try:
        from services.shared.ma_player import is_music_assistant_player
        return is_music_assistant_player(attrs, entity_id)
    except ImportError:
        return bool(
            (attrs.get("app_id") or "").lower() == "music_assistant"
            or attrs.get("mass_player_type")
            or attrs.get("active_queue") is not None
        )


#: States in which a player is actually playing something right now.
ACTIVE_STATES = frozenset({"playing", "buffering"})


#: Parts of an app id that mean "nobody is watching anything": home screens, screen savers and the
#: Cast receiver shell (whatever is cast reports itself through its own Cast entity).
IDLE_APP_MARKERS = ("launcher", "backdrop", "mediashell", "screensaver", "dreams", "dreamx")


def _plays_music_assistant(attrs: dict, entity_id: str) -> bool:
    """A Music Assistant player, or a Cast entity that is showing Music Assistant's own receiver."""
    return _is_ma_player(attrs, entity_id) or str(attrs.get("app_name") or "").strip().lower() == "music assistant"


def _app_in_front(attrs: dict) -> str:
    """The app a switched-on TV has in front ("" for a home screen, a screen saver or no app at all).

    An Android TV remote entity never says ``playing``: it is ``on`` with the app in front, so a
    video on it can only be recognised by that app.
    """
    app_id = str(attrs.get("app_id") or "").strip()
    source = str(attrs.get("source") or "").strip().lower()
    if not app_id or app_id.lower() == "music_assistant" or source == "home":
        return ""
    return "" if any(m in app_id.lower() for m in IDLE_APP_MARKERS) else app_id


def _app_shown(attrs: dict) -> str:
    """The app an entity shows from its own state attributes that it is playing ("" when none).

    Only what the entity itself reports: an ``app_id`` (anything but Music
    Assistant's own marker) or a ``source`` that is a known streaming app. No
    entity or device name is read here.
    """
    app_id = str(attrs.get("app_id") or "").strip()
    if app_id and app_id.lower() != "music_assistant":
        return app_id
    source = str(attrs.get("source") or "").strip().lower()
    if source in STREAMING_APPS:
        return source
    return ""


def real_playing(entity_id: str, states: list[dict] | None = None,
                 idx: Any = None) -> dict[str, Any]:
    """What a TV or speaker is REALLY playing, weighed from all entities of the same device.

    One TV can have several media_player entities (its Android TV, Cast and
    Music Assistant wrappers). A Music Assistant player can say ``playing``
    with a ``media_content_id`` from a queue it left long ago while the Cast or
    Android TV entity shows another app (YouTube, Netflix, ...) really
    playing: then the Music Assistant queue is NOT what is playing. This weighs
    every entity of the device against the others and answers which is real:

    - ``entity_id``: the entity really playing (``""`` when nothing is),
    - ``entities``: every entity of the device that is playing,
    - ``state`` / ``media_content_id`` / ``media_title`` / ``app_id``: what that entity reports,
    - ``is_ma``: the real playback is the Music Assistant queue,
    - ``is_streaming_app``: the real playback is an app (YouTube, ...), not Music Assistant music,
    - ``stale_ma``: a Music Assistant entity claims to play while another entity of the device shows another app,
    - ``is_screen``: the device drives a screen (a TV),
    - ``screen_entity``: the device's screen entity ("" when it has none),
    - ``device_id``: the device the entities belong to (None without the index).

    ``idx`` is the hub's capability index (``capability_index.routing_index``):
    it says which entities belong to the same device. Without it (a plain Home
    Assistant) only the entity's own state can be judged, and that is what is
    returned; nothing is guessed from names. When several non-Music Assistant
    entities play at once, the one that says most about what it plays wins (an
    app id over a bare media id) and the rest are logged, never silently mixed.
    """
    state_by_id = {s.get("entity_id"): s for s in (states or []) if isinstance(s, dict) and s.get("entity_id")}

    device_id: str | None = None
    siblings = [entity_id]
    if idx is not None and entity_id in idx:
        device_id = idx.device_of(entity_id)
        if device_id:
            siblings = sorted(e for e, cap in idx.by_entity.items()
                              if cap.get("device_id") == device_id
                              and (e.startswith("media_player.") or e.startswith("assist_satellite."))
                              and not idx.hidden(e))
            if entity_id not in siblings:
                siblings.append(entity_id)

    target_attrs = (state_by_id.get(entity_id) or {}).get("attributes") or {}
    # The device is a screen when any of its entities is one (the Music
    # Assistant wrapper of a TV is not itself a screen, but its TV is).
    known = idx is not None and entity_id in idx
    is_screen = any(idx.is_screen(e) for e in siblings) if known else target_attrs.get("device_class") == "tv"

    screen_entity = ""
    if idx is not None and entity_id in idx:
        for e in siblings:
            if idx.is_screen(e) and not _is_ma_player((state_by_id.get(e) or {}).get("attributes") or {}, e):
                screen_entity = e
                break
    if not screen_entity and is_screen and not _is_ma_player(target_attrs, entity_id):
        screen_entity = entity_id

    def verdict(state_val: str) -> dict[str, Any]:
        return {"entity_id": "", "entities": [], "state": state_val, "media_content_id": "",
                "media_title": "", "app_id": "", "is_ma": False, "is_streaming_app": False,
                "stale_ma": False, "is_screen": is_screen, "screen_entity": screen_entity,
                "device_id": device_id}

    playing: list[dict[str, Any]] = []
    for eid in siblings:
        state_obj = state_by_id.get(eid)
        if not isinstance(state_obj, dict):
            continue
        state_val = str(state_obj.get("state") or "")
        attrs = state_obj.get("attributes") or {}
        watching = state_val == "on" and idx is not None and eid in idx and idx.is_screen(eid) and _app_in_front(attrs)
        if state_val not in ACTIVE_STATES and not watching:
            continue
        playing.append({
            "entity_id": eid,
            "state": state_val,
            "is_ma": _plays_music_assistant(attrs, eid),
            "app": _app_shown(attrs),
            "media_content_id": str(attrs.get("media_content_id") or ""),
            "media_title": str(attrs.get("media_title") or ""),
        })

    if not playing:
        own = state_by_id.get(entity_id)
        return verdict(str((own or {}).get("state") or "unknown"))

    ma_playing = [p for p in playing if p["is_ma"]]
    other_playing = [p for p in playing if not p["is_ma"]]

    if other_playing:
        # Something that is not Music Assistant is playing: the Music Assistant
        # queue (if any entity claims one) is stale, not the playback.
        if len(other_playing) > 1:
            log.warning("[real_playing] %s: several entities of one device play at once: %s",
                        entity_id, ", ".join(p["entity_id"] for p in other_playing))
        best = sorted(other_playing,
                      key=lambda p: (bool(p["app"]), bool(p["media_content_id"] or p["media_title"])),
                      reverse=True)[0]
        return {"entity_id": best["entity_id"],
                "entities": [p["entity_id"] for p in playing],
                "state": best["state"],
                "media_content_id": best["media_content_id"],
                "media_title": best["media_title"],
                "app_id": best["app"],
                "is_ma": False,
                "is_streaming_app": bool(best["app"]),
                "stale_ma": bool(ma_playing),
                "is_screen": is_screen,
                "screen_entity": screen_entity,
                "device_id": device_id}

    # Only Music Assistant entities play: its queue is what is really playing.
    best = sorted(ma_playing, key=lambda p: bool(p["media_content_id"] or p["media_title"]), reverse=True)[0]
    return {"entity_id": best["entity_id"],
            "entities": [p["entity_id"] for p in playing],
            "state": best["state"],
            "media_content_id": best["media_content_id"],
            "media_title": best["media_title"],
            "app_id": "",
            "is_ma": True,
            "is_streaming_app": False,
            "stale_ma": False,
            "is_screen": is_screen,
            "screen_entity": screen_entity,
            "device_id": device_id}


def screen_in_use(entity_id: str, states: list[dict], idx: Any) -> tuple[dict[str, Any], bool]:
    """``(what is really playing, certain)`` for the TV an announcement on ``entity_id`` would come out of.

    First the device itself, then the player its Music Assistant queue drives. A TV's Cast side is
    often a separate device on the hub, so when that shows no video, any other screen in the same room
    showing an app counts too, but only as a likelihood (``certain`` False): the caller may choose
    another speaker because of it, never stay silent because of it.
    """
    def busy(r: dict[str, Any]) -> bool:
        return bool(r["is_screen"] and r["is_streaming_app"])

    own = real_playing(entity_id, states, idx)
    if busy(own) or idx is None:
        return own, True
    attrs = next((s.get("attributes") or {} for s in states if s.get("entity_id") == entity_id), {})
    queue = str(attrs.get("active_queue") or "")
    driven = real_playing(queue, states, idx) if queue in idx and queue != entity_id else None
    if driven and busy(driven):
        return driven, True
    area = idx.area_of(entity_id)
    if area and (own["is_screen"] or (driven and driven["is_screen"])):
        for eid in idx.media_targets(area):
            if idx.is_screen(eid):
                other = real_playing(eid, states, idx)
                if busy(other):
                    return other, False
    return own, True


def room_alternative(idx: Any, entity_id: str, by_state: dict[str, dict[str, Any]]) -> str | None:
    """A speaker or voice satellite of the same room that is not the TV, or None.

    Where a routine announcement goes when the TV is really playing a video:
    another device of the room that can be sent sound -- never another screen,
    never another entity of the TV's own device (it would speak from the TV),
    never a speaker group, never an unavailable entity. Without the hub's index
    there is no room knowledge, so nothing is chosen and the caller says so.
    """
    if idx is None:
        return None
    from services.execution import announce_targets as at

    area = idx.area_of(entity_id)
    if not area:
        return None
    device = idx.device_of(entity_id)

    screen_devices = {idx.device_of(e) for e in idx.by_entity if idx.is_screen(e)} - {None}

    def comes_out_of_a_screen(eid: str) -> bool:
        # The entity itself, its device (a TV's Music Assistant player), or the player its queue
        # drives (a Music Assistant player of a TV's Cast side).
        queue = str(((by_state.get(eid) or {}).get("attributes") or {}).get("active_queue") or "")
        return idx.is_screen(eid) or idx.device_of(eid) in screen_devices or (queue in idx and idx.is_screen(queue))

    cands = [e for e in idx.in_area(area, any_of=at.MEDIA_ABILITIES)
             if e != entity_id
             and not comes_out_of_a_screen(e)
             and not (device and idx.device_of(e) == device)
             and (idx.integration(e) or "") not in at.VIRTUAL_INTEGRATIONS
             and at.reachable(by_state.get(e))]
    return at.best_of(idx, cands, by_state)


def screen_notice_entity(idx: Any, entity_id: str) -> str | None:
    """The ``notify.*`` entity on the same device as the TV (an LG toast), or None.

    Chosen by the capability index's device grouping, never by a name.
    """
    if idx is None or entity_id not in idx:
        return None
    device = idx.device_of(entity_id)
    if not device:
        return None
    for eid in sorted(idx.by_entity):
        cap = idx.by_entity[eid]
        if cap.get("device_id") == device and eid.startswith("notify."):
            return eid
    return None


async def show_screen_notice(ha_url: str, ha_token: str, entity_id: str, message: str,
                             idx: Any = None) -> bool:
    """Put ``message`` on the TV's screen without touching what plays (an LG toast).

    True when the TV took it. False when the TV has no way to show a notice
    (most Android TVs cannot): the caller then says the announcement did not
    play there, instead of pretending.
    """
    ha_client = _get_ha_client()
    text = (message or "").strip() or "SharedLLM Alert"
    notify_entity = screen_notice_entity(idx, entity_id)
    if notify_entity:
        res = await ha_client.call_service(ha_url, ha_token, "notify", notify_entity.split(".", 1)[1], None,
                                           {"message": text})
        if res.get("ok"):
            return True
    platform = idx.tv_platform(entity_id) if idx is not None and entity_id in idx else None
    if platform == "webos":
        # The webOS integration's own command service makes a toast (as announce_webos does).
        res = await ha_client.call_service(ha_url, ha_token, "webostv", "command", entity_id,
                                           {"command": "system.notifications/createToast",
                                            "payload": {"message": text}})
        return bool(res.get("ok"))
    return False


async def reopen_app(ha_url: str, ha_token: str, entity_id: str, app_id: str,
                     idx: Any = None) -> bool:
    """Open ``app_id`` again on the TV after an emergency announcement interrupted it.

    Best effort per platform, each attempt logged: webOS through the TV's
    command service, Android TV through the ``androidtv`` integration's launch
    service and then ADB (the ``monkey`` launcher intent needs no activity
    name). True when the hub accepted one of them. A platform without a known
    way logs and answers False: the caller reports that the app could not be
    reopened instead of pretending.
    """
    if not app_id:
        return False
    ha_client = _get_ha_client()
    platform = idx.tv_platform(entity_id) if idx is not None and entity_id in idx else None
    attempts: list[tuple[str, str, dict[str, Any]]] = []
    if platform == "webos":
        attempts.append(("webostv", "command",
                         {"command": "system.launcher/launch", "payload": {"id": app_id}}))
    else:
        # android_tv (and anything else the index cannot name): the androidtv
        # integration launches by app id; ADB's monkey starts the app's main
        # activity without needing to know its name.
        attempts.append(("androidtv", "launch_app", {"app_id": app_id}))
        attempts.append(("androidtv", "adb_command",
                         {"command": f"monkey -p {app_id} -c android.intent.category.LAUNCHER 1"}))
    for domain, service, data in attempts:
        try:
            res = await ha_client.call_service(ha_url, ha_token, domain, service, entity_id, data)
        except Exception as e:
            log.warning("[real_playing] reopening %s on %s via %s.%s failed: %s",
                        app_id, entity_id, domain, service, e)
            continue
        if res.get("ok"):
            log.info("[real_playing] reopened %s on %s via %s.%s", app_id, entity_id, domain, service)
            return True
        log.info("[real_playing] %s.%s did not take the reopen of %s on %s",
                 domain, service, app_id, entity_id)
    return False


# -- playing an announcement ------------------------------------------------------------------
#
# Every announcement is a ``play_media`` with ``announce: true``, so a player that can speak over
# what it plays (Music Assistant, ESPHome, the hub's Cast driver) does so and then goes back to it,
# instead of the announcement replacing it. A Music Assistant player is given the level as
# ``extra.announce_volume`` and sets and restores it itself. Any other player is turned up here and
# put back once the clip has played: after the clip's real length (``announce_clips``), never a guess.


def announce_media_data(media_url: str, content_type: str = "url", announce_volume: float | None = None) -> dict:
    """``media_player.play_media`` data for an announcement."""
    data: dict[str, Any] = {"media_content_id": media_url, "media_content_type": content_type, "announce": True}
    if announce_volume is not None and announce_volume > 0:
        data["extra"] = {"announce_volume": round(min(1.0, float(announce_volume)) * 100)}
    return data


async def raise_volume_for_announce(ha_url: str, ha_token: str, entity_id: str, volume: float) -> float | None:
    """Turn ``entity_id`` to ``volume``; the volume to put back afterwards, or None when there is none."""
    if not volume or volume <= 0:
        return None
    ha_client = _get_ha_client()
    previous = announce_clips.pending_volume(entity_id)
    pending = previous is not None
    if previous is None:
        with contextlib.suppress(Exception):
            st = await ha_client.get_state(ha_url, ha_token, entity_id)
            level = ((st or {}).get("attributes") or {}).get("volume_level")
            previous = float(level) if isinstance(level, (int, float)) else None
    if previous is not None and not pending and abs(previous - volume) < 0.01:
        return None
    with contextlib.suppress(Exception):
        await ha_client.call_service(ha_url, ha_token, "media_player", "volume_set", entity_id,
                                     {"volume_level": volume})
    return previous


def restore_volume_after_announce(ha_url: str, ha_token: str, entity_id: str, previous: float | None,
                                  media_url: str, played: bool) -> None:
    """Put the volume back once the clip has played (at once when it did not play)."""
    if previous is None:
        return
    ha_client = _get_ha_client()

    async def set_volume(eid: str, level: float) -> None:
        await ha_client.call_service(ha_url, ha_token, "media_player", "volume_set", eid, {"volume_level": level})

    delay = announce_clips.restore_delay(media_url) if played else 0.0
    announce_clips.schedule_volume_restore(entity_id, previous, delay, set_volume)


async def announce_play(ha_url: str, ha_token: str, entity_id: str, media_url: str, volume: float,
                        content_type: str = "url") -> dict[str, Any]:
    """Announce on a player that does not set the announcement volume itself."""
    ha_client = _get_ha_client()
    previous = await raise_volume_for_announce(ha_url, ha_token, entity_id, volume)
    res = await ha_client.call_service(ha_url, ha_token, "media_player", "play_media", entity_id,
                                       announce_media_data(media_url, content_type))
    restore_volume_after_announce(ha_url, ha_token, entity_id, previous, media_url, bool(res.get("ok")))
    return _played_on(res, entity_id)


def _played_on(res: Any, entity_id: str) -> dict[str, Any]:
    """Name the player that took the clip, so playback is verified on it and not on the TV it stands for."""
    if isinstance(res, dict) and res.get("ok"):
        res = {**res, "target": res.get("target") or entity_id}
    return res


async def announce_play_ma(ha_url: str, ha_token: str, entity_id: str, media_url: str, volume: float,
                           content_type: str = "url") -> dict[str, Any]:
    """Announce on a Music Assistant player: it ducks, sets ``announce_volume`` and restores everything."""
    ha_client = _get_ha_client()
    res = await ha_client.call_service(ha_url, ha_token, "media_player", "play_media", entity_id,
                                       announce_media_data(media_url, content_type, volume))
    return _played_on(res, entity_id)


async def ma_play_announcement(ha_url: str, ha_token: str, entity_id: str, media_url: str,
                               volume: float) -> dict[str, Any]:
    """``music_assistant.play_announcement`` with the level as ``announce_volume``."""
    ha_client = _get_ha_client()
    data: dict[str, Any] = {"url": media_url, "use_pre_announce": False}
    if volume and volume > 0:
        data["announce_volume"] = round(min(1.0, float(volume)) * 100)
    res = await ha_client.call_service(ha_url, ha_token, "music_assistant", "play_announcement", entity_id, data)
    return _played_on(res, entity_id)


#: Words that say what kind of device an entity is (or whose it is by brand), never where it is.
_DEVICE_KIND_WORDS = frozenset({
    "player", "satellite", "smart", "speaker", "speakers", "tv", "television",
    "remote", "cast", "chromecast", "airplay", "dlna", "display", "screen", "soundbar", "esphome",
    "roku", "samsung", "tizen", "lg", "webos", "sony", "bravia", "android", "google", "nest", "sonos",
})


def _name_room_guess(entity_id: str) -> str:
    """What is left of an entity id once device-kind words and numbers are taken off (``den_tv_2`` -> ``den``).

    Only for a plain Home Assistant, which has no capability index (``routing_index``
    logs that fallback): its states carry no area, so companions there are paired by
    this. With the hub, rooms are its areas (``capability_index``: ``area_of``,
    ``nearby``, ``in_area``) and nothing reads a room out of an entity id.
    """
    raw = entity_id.split(".")[-1].lower()
    # Two-word kinds go first, so a room called "Media Room" keeps its "media".
    raw = re.sub(r"(^|_)(media_player|assist_satellite)(?=_|$)", r"\1", raw)
    parts = [p for p in re.split(r"[^0-9a-z]+", raw) if p and p not in _DEVICE_KIND_WORDS and not p.isdigit()]
    # Collapse a doubled word ('den_den' -> 'den').
    if len(parts) >= 2 and parts[0] == parts[1]:
        parts = parts[1:]
    return "_".join(parts)


def detect_tv_type(
    entity_id: str,
    state: str,
    attributes: dict,
    loaded_components: set[str] | None = None,
    platform: str | None = None,
) -> str:
    """Detect TV platform type using multiple context clues in priority order.

    ``platform`` is the answer from the hub's capability index (the integration
    that owns the entity, ``capability_index.tv_platform``); when given it wins
    over every guess below, which remain for a Home Assistant without the index.
    Handles entities even when `state == 'off'` and `app_id` is None.
    """
    if platform:
        return platform
    eid = entity_id.lower()
    attrs = attributes or {}
    app_id = (attrs.get("app_id") or "").lower()
    device_class = (attrs.get("device_class") or "").lower()
    supported_features = int(attrs.get("supported_features") or 0)
    source_list = [str(s).lower().strip() for s in (attrs.get("source_list") or [])]
    source_set = set(source_list)
    active_queue = (attrs.get("active_queue") or "").lower()
    friendly_lower = (attrs.get("friendly_name") or "").lower()

    # 1. Cast devices: entity says chromecast/cast, or app_id matches known Cast receivers
    if "chromecast" in eid or "_cast" in eid or app_id in CAST_APP_IDS:
        return "cast"

    # 2. Roku: entity contains 'roku', source_list has Roku entries, or MA player wrapping Roku queue
    has_roku_sources = bool(ROKU_SOURCES & source_set)
    has_many_streaming = len(ROKU_SOURCES & source_set) >= 1 or len(STREAMING_APPS & source_set) >= 5
    is_ma_roku = ("roku" in active_queue) or (
        _is_ma_player(attrs, eid) and ("roku" in active_queue or "roku" in eid or "roku" in friendly_lower)
    )
    if "roku" in eid or "roku" in friendly_lower or has_roku_sources or has_many_streaming or is_ma_roku:
        return "roku"

    # 3. webOS (LG Electronics): entity/friendly_name/app_id/attributes/sources indicate LG webOS
    #    Note: webOS is LG's TV OS (never Samsung). HA webostv exposes `sound_output` and `com.webos.*` / `com.lge.*` app_ids.
    has_webos_sources = bool(WEBOS_SOURCES & source_set)
    is_webos_app = any(
        ind in app_id for ind in ("com.webos.", "com.lge.", "com.palm.", "webos.tv", "lg.webos")
    )
    integration_lower = (attrs.get("integration") or "").lower()
    manufacturer_lower = (attrs.get("manufacturer") or "").lower()
    has_lg_word = bool(re.search(r"\blg\b", friendly_lower)) or bool(re.search(r"(^|[._])lg([._]|$)", eid))
    if (
        has_lg_word
        or "webos" in eid
        or "web_os" in eid
        or "webostv" in eid
        or "webos" in friendly_lower
        or "web os" in friendly_lower
        or is_webos_app
        or "sound_output" in attrs
        or integration_lower == "webostv"
        or manufacturer_lower in ("lg", "lg electronics", "lge")
        or has_webos_sources
    ):
        return "webos"

    # 4. Samsung (Tizen & Legacy Orsay): entity/friendly_name/app_id/attributes/sources indicate Samsung
    #    or HA samsungtv signature (source_list == ['tv', 'hdmi'] with TV class/features and no LG sound_output)
    has_samsung_sources = bool(SAMSUNG_SOURCES & source_set)
    is_samsung_app = any(
        ind in app_id for ind in ("org.tizen.", "samsung.tv", "tizen.tv", "com.samsung.")
    )
    is_samsung_tv_sources = (
        source_list == ["tv", "hdmi"]
        and "sound_output" not in attrs
        and (device_class == "tv" or supported_features == TV_STANDARD_FEATURES)
    )
    if (
        "samsung" in eid
        or "tizen" in eid
        or "orsay" in eid
        or "samsung" in friendly_lower
        or "tizen" in friendly_lower
        or is_samsung_app
        or integration_lower == "samsungtv"
        or "samsung" in manufacturer_lower
        or has_samsung_sources
        or is_samsung_tv_sources
    ):
        return "samsung"

    # 5. Android TV: app_id is Android package/indicator, entity has 'android',
    #    or supported_features == 153529 (HA androidtv_remote signature even when off)
    is_android_app = any(app_id.startswith(pkg) for pkg in ANDROID_PACKAGE_PREFIXES)
    is_android_indicator = any(ind in app_id for ind in ANDROID_INDICATORS)
    is_androidtv_remote = supported_features == ANDROIDTV_REMOTE_FEATURES and (
        device_class == "tv" or "tv" in eid or "remote" in friendly_lower
    )
    if is_android_app or is_android_indicator or "android" in eid or is_androidtv_remote:
        return "android_tv"

    # 6. Sony Bravia: entity contains 'bravia' or 'sony'
    if "bravia" in eid or "sony" in eid:
        return "bravia"

    # 7. ESPHome: entity says esphome (with the hub, its integration says so instead)
    if "esphome" in eid:
        return "esphome"

    # 8. DLNA: entity contains 'dlna'
    if "dlna" in eid:
        return "dlna"

    # 9. Cast by exact feature signature (when not an MA wrapper)
    if supported_features == CAST_FEATURES and not _is_ma_player(attrs, eid):
        return "cast"

    # 10. Music Assistant: app_id is 'music_assistant' or mass_player_type is set
    if _is_ma_player(attrs, eid):
        return "music_assistant"

    # 11. Generic TV: device_class=tv with TV inputs in source_list
    tv_inputs = {"live tv", "tv", "hdmi", "hdmi 1", "hdmi 2", "hdmi 3", "av", "component"}
    has_tv_inputs = bool(tv_inputs & source_set)
    if device_class == "tv" or has_tv_inputs:
        return "generic_tv"

    # 12. Speaker: device_class=speaker
    if device_class == "speaker":
        return "speaker"

    # 13. Use loaded components as additional signal (only when unambiguous)
    if loaded_components:
        if "cast.media_player" in loaded_components and supported_features & SUPPORT_PLAY_MEDIA:
            return "cast"
        has_samsung_comp = "samsungtv.media_player" in loaded_components
        has_webos_comp = "webostv.media_player" in loaded_components
        if has_samsung_comp and not has_webos_comp:
            return "samsung"
        if has_webos_comp and not has_samsung_comp:
            return "webos"
        if "androidtv_remote.media_player" in loaded_components:
            return "android_tv"
        if "roku" in loaded_components and supported_features & SUPPORT_BROWSE_MEDIA:
            return "roku"
        if "dlna_dmr.media_player" in loaded_components:
            return "dlna"

    return "unknown"


def resolve_tv_companions(
    entity_id: str,
    all_states: list[dict] | None = None,
    services: Any = None,
    idx: Any = None,
) -> dict[str, Any]:
    """Resolve sibling/companion entities for a TV or room media device.

    Returns dict with:
    - primary_entity: underlying hardware TV entity
    - ma_sibling: Music Assistant player entity for this TV
    - cast_sibling: Chromecast / Google Cast sibling entity for this TV or room
    - dlna_sibling: DLNA DMR sibling entity for this TV
    - remote_sibling: HA remote.* entity for waking / key commands
    - webos_notify_service: notify.<service_name> for LG webOS toast banners
    - room_assist_satellite: assist_satellite.* in the same room (for 2-way intercom)
    - room_esphome_speaker: ESPHome speaker media_player.* in the same room

    With the hub's capability index (``idx``) every companion is chosen by the
    integration that owns it and by being on the same device or in the same
    area; without it (a plain Home Assistant, which ``routing_index`` logs) what is
    left of each entity id after device-kind words (``_name_room_guess``) decides.
    An entity the index does not know gets no room companions: the hub is never
    second-guessed from names.
    """
    if idx is not None:
        return _companions_from_index(entity_id, all_states or [], services, idx)
    states = all_states or []
    state_by_id = {s.get("entity_id", ""): s for s in states if s.get("entity_id")}
    target_state = state_by_id.get(entity_id, {})
    target_attrs = target_state.get("attributes", {}) if isinstance(target_state, dict) else {}
    room_slug = _name_room_guess(entity_id)

    primary_entity = entity_id
    active_q = target_attrs.get("active_queue") or ""
    if active_q.startswith("media_player.") and active_q in state_by_id:
        primary_entity = active_q

    ma_sibling: str | None = None
    cast_sibling: str | None = None
    dlna_sibling: str | None = None
    remote_sibling: str | None = None
    room_assist_satellite: str | None = None
    room_esphome_speaker: str | None = None

    if _is_ma_player(target_attrs, entity_id):
        ma_sibling = entity_id

    for s in states:
        eid = s.get("entity_id", "")
        if not eid:
            continue
        s_attrs = s.get("attributes", {}) or {}
        s_q = s_attrs.get("active_queue") or ""
        s_room = _name_room_guess(eid)
        s_features = int(s_attrs.get("supported_features") or 0)

        if eid.startswith("assist_satellite.") and room_slug and (room_slug in eid or s_room == room_slug):
            room_assist_satellite = eid
            continue

        if eid.startswith("remote.") and room_slug and (room_slug in eid or s_room == room_slug):
            if not remote_sibling or eid == f"remote.{entity_id.split('.')[-1]}":
                remote_sibling = eid
            continue

        if not eid.startswith("media_player."):
            continue

        # ESPHome speaker in same room
        if "esphome" in eid and room_slug and s_room == room_slug:
            room_esphome_speaker = eid

        if eid == entity_id:
            continue

        # Music Assistant sibling matching
        if _is_ma_player(s_attrs, eid) and (
            s_q in (entity_id, primary_entity)
            or (not ma_sibling and room_slug and s_room == room_slug and "speaker" not in eid)
            or (not ma_sibling and "webos" in eid and "webos" in entity_id)
        ):
            ma_sibling = eid

        # Cast sibling matching (e.g., media_player.den_tv_cast or media_player.den_chromecast)
        if not _is_ma_player(s_attrs, eid) and ("chromecast" in eid or "_cast" in eid or s_features == CAST_FEATURES) and room_slug and s_room == room_slug:
            cast_sibling = eid
            # Also check if there is an MA wrapper for this cast sibling
            if not ma_sibling:
                for s2 in states:
                    eid2 = s2.get("entity_id", "")
                    a2 = s2.get("attributes", {}) or {}
                    if _is_ma_player(a2, eid2) and a2.get("active_queue") == eid:
                        ma_sibling = eid2
                        break

        # DLNA sibling matching (e.g., media_player.den_tv_dlna, or the renderer an MA player queues to)
        if ("dlna" in eid or (s_q == primary_entity and not _is_ma_player(s_attrs, eid))) and room_slug and (room_slug in eid or s_q == primary_entity):
            dlna_sibling = eid

    webos_notify_service = _webos_notify_service(services)

    return {
        "primary_entity": primary_entity,
        "ma_sibling": ma_sibling,
        "cast_sibling": cast_sibling,
        "dlna_sibling": dlna_sibling,
        "remote_sibling": remote_sibling,
        "webos_notify_service": webos_notify_service,
        "room_assist_satellite": room_assist_satellite,
        "room_esphome_speaker": room_esphome_speaker,
        "room_slug": room_slug,
    }


def _webos_notify_service(services: Any) -> str | None:
    """The legacy ``notify.<service>`` an LG webOS TV registers (HA names it after the TV), if any."""
    webos_notify_service = None
    if isinstance(services, list):
        for dom_entry in services:
            if isinstance(dom_entry, dict) and dom_entry.get("domain") == "notify":
                svcs = dom_entry.get("services") or {}
                for svc_name in svcs:
                    if "webos" in svc_name.lower() or "lg_" in svc_name.lower():
                        webos_notify_service = svc_name
                        break
    elif isinstance(services, dict):
        notify_svcs = services.get("notify") or {}
        for svc_name in notify_svcs:
            if "webos" in svc_name.lower() or "lg_" in svc_name.lower():
                webos_notify_service = svc_name
                break
    return webos_notify_service


def _companions_from_index(entity_id: str, states: list[dict], services: Any, idx: Any) -> dict[str, Any]:
    """``resolve_tv_companions`` from the hub's capability index: same device first, then same area."""
    state_by_id = {s.get("entity_id", ""): s for s in states if s.get("entity_id")}
    attrs = (state_by_id.get(entity_id) or {}).get("attributes") or {}

    def queue_of(eid: str) -> str:
        return str(((state_by_id.get(eid) or {}).get("attributes") or {}).get("active_queue") or "")

    # A Music Assistant player names the player it drives in active_queue (a state attribute, not a name).
    primary_entity = entity_id
    active_q = str(attrs.get("active_queue") or "")
    if active_q in idx and idx.is_media_target(active_q):
        primary_entity = active_q

    def first(cands: list[str]) -> str | None:
        return cands[0] if cands else None

    ma_sibling: str | None = entity_id if idx.integration(entity_id) == "music_assistant" else None
    if ma_sibling is None:
        ma_all = [e for e in idx.media_targets() if idx.integration(e) == "music_assistant"]
        ma_sibling = (first([e for e in ma_all if queue_of(e) in (entity_id, primary_entity)])
                      or first(idx.nearby(entity_id, any_of=("play_media",), integration="music_assistant")))
    cast_sibling = first([e for e in idx.nearby(entity_id, any_of=("play_media",), integration="cast")])
    dlna_sibling = first([e for e in idx.nearby(entity_id, any_of=("play_media",), integration="dlna_dmr")]
                         or [e for e in idx.media_targets() if e != entity_id and primary_entity != entity_id
                             and queue_of(e) == primary_entity and idx.integration(e) != "music_assistant"])
    remote_sibling = first(idx.nearby(entity_id, any_of=("remote_command",)))
    # A voice satellite has no ability of its own in the index yet; its domain names it.
    room_assist_satellite = first(idx.nearby(entity_id, domain="assist_satellite"))
    room_esphome_speaker = first([e for e in idx.nearby(entity_id, any_of=("play_media", "tts"), integration="esphome")]
                                 or ([entity_id] if idx.integration(entity_id) == "esphome" else []))
    area_id = idx.area_of(entity_id)
    return {
        "primary_entity": primary_entity,
        "ma_sibling": ma_sibling,
        "cast_sibling": cast_sibling,
        "dlna_sibling": dlna_sibling,
        "remote_sibling": remote_sibling,
        "webos_notify_service": _webos_notify_service(services) if idx.integration(entity_id) == "webostv" else None,
        "room_assist_satellite": room_assist_satellite,
        "room_esphome_speaker": room_esphome_speaker,
        "room_slug": area_id or "",
        "area_id": area_id,
    }


async def routing_index(ha_url: str, ha_token: str, purpose: str = "announce routing") -> Any:
    """The hub's capability index for routing (None for a plain HA, logged; raises when the hub fails)."""
    if not (ha_url and ha_token):
        return None
    from services.execution import capability_index

    return await capability_index.routing_index(ha_url, ha_token, purpose)


async def companions_for(ha_url: str, ha_token: str, entity_id: str, all_states: list[dict] | None = None,
                         services: Any = None) -> dict[str, Any]:
    """``resolve_tv_companions`` with the hub's index when it has one."""
    idx = await routing_index(ha_url, ha_token, "companion devices")
    return resolve_tv_companions(entity_id, all_states, services=services, idx=idx)


async def indexed_platform(ha_url: str, ha_token: str, entity_id: str, purpose: str) -> str | None:
    """The handler platform the hub's index names for an entity: "" when the index has no TV platform
    for it (or does not know it), None only when there is no index (a plain HA, logged)."""
    idx = await routing_index(ha_url, ha_token, purpose)
    if idx is None:
        return None
    return idx.tv_platform(entity_id) or ""


async def tv_type_for(ha_url: str, ha_token: str, entity_id: str, state: str, attributes: dict,
                      loaded_components: set[str] | None = None) -> str:
    """``detect_tv_type`` with the platform the hub's index names for the entity, when it has one."""
    idx = await routing_index(ha_url, ha_token, "TV platform detection")
    platform = idx.tv_platform(entity_id) if idx is not None else None
    return detect_tv_type(entity_id, state, attributes, loaded_components, platform=platform)


async def search_device_type(
    entity_id: str,
    attributes: dict,
    loaded_components: set[str] | None = None,
) -> str | None:
    """Search the web to identify an unknown device type using available clues."""
    clues = []
    eid_parts = entity_id.lower().replace("media_player.", "").replace("_", " ").split()
    clues.extend(eid_parts)

    app_id = attributes.get("app_id", "")
    if app_id:
        clues.append(app_id)

    features = attributes.get("supported_features", 0)
    if features & SUPPORT_BROWSE_MEDIA:
        clues.append("browse media")
    if features & SUPPORT_SELECT_SOURCE:
        clues.append("source select")

    if loaded_components:
        related = [c for c in loaded_components if "media_player" in c or "tv" in c or "cast" in c or "roku" in c]
        clues.extend(related)

    if not clues:
        return None

    query = f"home assistant media_player {' '.join(clues[:5])} integration type"

    try:
        from websearch import web_search
        results = await web_search(query, num_results=3)
        combined = " ".join([r.get("snippet", "") + " " + r.get("title", "") for r in results]).lower()

        platform_keywords = {
            "cast": ["google cast", "chromecast", "cast integration"],
            "roku": ["roku integration", "roku media player"],
            "android_tv": ["android tv", "androidtv_remote", "adb"],
            "webos": ["lg webos", "webostv"],
            "samsung": ["samsung tv", "tizen", "smartthings"],
            "bravia": ["sony bravia"],
            "dlna": ["dlna", "dlna_dmr"],
        }

        for platform, keywords in platform_keywords.items():
            if any(kw in combined for kw in keywords):
                log.info(f"[announce.search] Web search suggests {platform} for {entity_id}")
                return platform
    except Exception as e:
        log.warning(f"[announce.search] Web search failed: {e}")

    return None


async def announce_cast(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Cast devices support direct URL playback."""
    log.info(f"[announce.cast] Playing URL on {entity_id}: {media_url[:60]}")
    return await announce_play(ha_url, ha_token, entity_id, media_url, volume)


async def announce_roku(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Roku TV / player: wake display via ECP PowerOn + Home, launch Media Assistant (782875) with audio URL,
    and fall back to Music Assistant sibling or media_player.play_media.
    """
    device_discovery = _get_device_discovery()
    ha_client = _get_ha_client()

    log.info(f"[announce.roku] Waking display and preparing Media Assistant for {entity_id}...")

    roku_result = await device_discovery.discover_device(entity_id, ha_url, ha_token, device_type="roku")
    roku_ip = roku_result.get("ip") if roku_result else None

    if roku_ip:
        import aiohttp
        try:
            log.info(f"[announce.roku] Sending PowerOn + Home key via ECP to {roku_ip}")
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=5),
                connector=aiohttp.TCPConnector(ssl=False),
            ) as client:
                with contextlib.suppress(Exception):
                    await client.post(f"http://{roku_ip}:8060/keypress/PowerOn")
                resp = await client.post(f"http://{roku_ip}:8060/keypress/Home")
                log.info(f"[announce.roku] ECP Home key response: {resp.status}")
        except Exception as e:
            log.warning(f"[announce.roku] ECP Home key failed: {e}")

    await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", entity_id, {})
    await asyncio.sleep(2.5)

    # 2. Launch Media Assistant (app 782875) with audio URL via ECP
    if roku_ip:
        import aiohttp
        try:
            ecp_url = f"http://{roku_ip}:8060/launch/782875"
            params = {
                "t": "a",
                "u": media_url,
                "songName": message or "SharedLLM Announcement",
                "songFormat": "wav",
                "autoplay": "true",
            }
            log.info(f"[announce.roku] ECP launch Media Assistant: {ecp_url} params={params}")
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15),
                connector=aiohttp.TCPConnector(ssl=False),
            ) as client:
                resp = await client.post(ecp_url, params=params)
                log.info(f"[announce.roku] ECP response: {resp.status}")
                if resp.status in (200, 204):
                    return {"ok": True, "method": "ecp_media_assistant_782875", "ip": roku_ip}
        except Exception as e:
            log.warning(f"[announce.roku] ECP launch failed: {e}")

    # 3. Fallback: check Music Assistant sibling (e.g., media_player.playroom_tv)
    idx = await routing_index(ha_url, ha_token)
    with contextlib.suppress(Exception):
        all_states = await ha_client.get_all_states(ha_url, ha_token)
        companions = resolve_tv_companions(entity_id, all_states, idx=idx)
        ma_target = companions.get("ma_sibling")
        if ma_target and not avoid_music_assistant:
            log.info(f"[announce.roku] Trying Music Assistant sibling {ma_target}")
            ma_res = await announce_play_ma(ha_url, ha_token, ma_target, media_url, volume)
            if ma_res.get("ok"):
                return ma_res

    # 4. Final fallback: direct media_player.play_media
    log.info("[announce.roku] Fallback: play_media with URL")
    return await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
    )


async def announce_webos(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """LG webOS TV: display on-screen toast notification AND play audio via play_media / AirPlay MA sibling."""
    ha_client = _get_ha_client()
    toast_text = (message or "SharedLLM Alert").strip()
    log.info(f"[announce.webos] Announcing on {entity_id}: toast='{toast_text[:50]}', media={media_url[:60]}")

    if state in ("off", "standby"):
        with contextlib.suppress(Exception):
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", entity_id, {})
            await asyncio.sleep(2)

    toast_ok = False
    companions: dict[str, Any] = {}
    idx = await routing_index(ha_url, ha_token)
    with contextlib.suppress(Exception):
        all_states = await ha_client.get_all_states(ha_url, ha_token)
        services = await ha_client.get_services(ha_url, ha_token)
        companions = resolve_tv_companions(entity_id, all_states, services=services, idx=idx)

    # 1a. Send onscreen toast via notify.<lg_webos_tv_*> service if registered
    notify_svc = companions.get("webos_notify_service")
    if notify_svc:
        with contextlib.suppress(Exception):
            res_toast = await ha_client.call_service(
                ha_url, ha_token, "notify", notify_svc, None, {"message": toast_text}
            )
            if res_toast.get("ok"):
                toast_ok = True

    # 1b. Also send toast via webostv.command (system.notifications/createToast)
    if not toast_ok:
        with contextlib.suppress(Exception):
            res_cmd = await ha_client.call_service(
                ha_url,
                ha_token,
                "webostv",
                "command",
                entity_id,
                {
                    "command": "system.notifications/createToast",
                    "payload": {"message": toast_text},
                },
            )
            if res_cmd.get("ok"):
                toast_ok = True

    # 2. The TV's AirPlay / Music Assistant player first: it plays audio itself and puts back what was
    #    playing. The TV's own play_media opens a URL in its web browser, which is no way to play a clip
    #    (the hub's LG driver refuses audio for that reason).
    ma_sibling = companions.get("ma_sibling")
    if ma_sibling and ma_sibling != entity_id and not avoid_music_assistant:
        log.info(f"[announce.webos] Announcing on AirPlay/MA sibling {ma_sibling}")
        ma_res = await ma_play_announcement(ha_url, ha_token, ma_sibling, media_url, volume)
        if not ma_res.get("ok"):
            ma_res = await announce_play_ma(ha_url, ha_token, ma_sibling, media_url, volume)
        if ma_res.get("ok"):
            return ma_res

    # 3. Last: the TV's own play_media (a Home Assistant webOS integration may still take it)
    play_res = await announce_play(ha_url, ha_token, entity_id, media_url, volume)
    if play_res.get("ok"):
        return play_res

    if toast_ok:
        return {"ok": True, "method": "webos_toast"}
    return play_res


async def announce_android_tv(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Android TV: wake TV via androidtv_remote / media_player, then route audio via Cast sibling,
    Music Assistant sibling, direct play_media, or ADB intent.
    """
    ha_client = _get_ha_client()
    attrs = attributes or {}
    supported_features = int(attrs.get("supported_features") or 0)
    log.info(f"[announce.android_tv] Dispatching to Android TV {entity_id} (state={state}, features={supported_features})")

    companions: dict[str, Any] = {}
    idx = await routing_index(ha_url, ha_token)
    with contextlib.suppress(Exception):
        all_states = await ha_client.get_all_states(ha_url, ha_token)
        companions = resolve_tv_companions(entity_id, all_states, idx=idx)

    # 1. Wake the TV if off
    if state in ("off", "standby", "unavailable"):
        with contextlib.suppress(Exception):
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", entity_id, {})
        remote_sibling = companions.get("remote_sibling")
        if remote_sibling:
            with contextlib.suppress(Exception):
                await ha_client.call_service(ha_url, ha_token, "remote", "turn_on", remote_sibling, {})
        await asyncio.sleep(1.5)

    # 2. If entity is androidtv_remote (features == 153529, which does not support play_media URLs),
    #    prefer its Cast sibling (e.g. media_player.den_tv_cast) or MA sibling first!
    cast_sibling = companions.get("cast_sibling")
    ma_sibling = companions.get("ma_sibling")

    if cast_sibling:
        log.info(f"[announce.android_tv] Routing audio to Cast sibling {cast_sibling}")
        cast_res = await announce_play(ha_url, ha_token, cast_sibling, media_url, volume)
        if cast_res.get("ok"):
            return cast_res

    if ma_sibling and ma_sibling != entity_id and not avoid_music_assistant:
        log.info(f"[announce.android_tv] Routing audio to Music Assistant sibling {ma_sibling}")
        ma_res = await announce_play_ma(ha_url, ha_token, ma_sibling, media_url, volume)
        if ma_res.get("ok"):
            return ma_res

    # 3. Try direct media_player.play_media on entity_id
    log.info(f"[announce.android_tv] Trying direct play_media on {entity_id}")
    result = await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
    )
    if result.get("ok"):
        return result

    # 4. Fallback: ADB intent to launch media URL
    log.info("[announce.android_tv] Trying ADB command to launch media")
    await ha_client.call_service(ha_url, ha_token, "androidtv", "adb_command", entity_id, {"command": "HOME"})
    await asyncio.sleep(1)

    return await ha_client.call_service(ha_url, ha_token, "androidtv", "adb_command", entity_id, {
        "command": f"am start -d '{media_url}' -a android.intent.action.VIEW"
    })


async def announce_samsung(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Samsung TV (Tizen & Legacy Orsay): wake, set volume, play audio via MA player, DLNA renderer,
    direct play_media, or room Cast companion (for legacy Orsay TVs with attached Chromecast/Android TV).
    """
    ha_client = _get_ha_client()
    log.info(f"[announce.samsung] Preparing Samsung TV {entity_id} (state={state}) for announcement")

    initial_state = state
    was_off = initial_state in ("off", "unavailable", "standby")

    # Resolve companions (MA player, DLNA renderer, or room Cast companion)
    companions: dict[str, Any] = {}
    idx = await routing_index(ha_url, ha_token)
    try:
        all_states = await ha_client.get_all_states(ha_url, ha_token)
        companions = resolve_tv_companions(entity_id, all_states, idx=idx)
    except Exception as e:
        log.warning(f"[announce.samsung] Failed to resolve Samsung companions: {e}")

    ma_entity = companions.get("ma_sibling")
    dlna_entity = companions.get("dlna_sibling")
    cast_sibling = companions.get("cast_sibling")

    # Power on if needed
    if was_off:
        log.info(f"[announce.samsung] TV is {initial_state}, turning on...")
        await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", entity_id, {})
        # If a room Cast companion is available on a legacy Samsung TV, we don't need a full 15s wait
        await asyncio.sleep(4 if cast_sibling else 10)

    # Set volume for announcement (put back once the clip has played, below)
    previous_volume = None
    if volume > 0:
        log.info(f"[announce.samsung] Setting volume to {volume}")
        previous_volume = await raise_volume_for_announce(ha_url, ha_token, entity_id, volume)
        await asyncio.sleep(0.5)

    # Unmute if needed
    attrs = attributes or {}
    if attrs.get("is_volume_muted"):
        log.info("[announce.samsung] Unmuting TV")
        await ha_client.call_service(
            ha_url, ha_token, "media_player", "volume_mute", entity_id, {"is_volume_muted": False}
        )
        await asyncio.sleep(0.5)

    playback_ok = False
    result: dict[str, Any] = {"ok": False}

    # Strategy 1: Music Assistant sibling (works even when MA entity was 'off' and app_id was None)
    if ma_entity and not avoid_music_assistant:
        log.info(f"[announce.samsung] Using MA player for playback: {ma_entity}")
        result = await ma_play_announcement(ha_url, ha_token, ma_entity, media_url, volume)
        if not result.get("ok"):
            # Still as an announcement: music_assistant.play_media would replace the player's queue.
            result = await announce_play_ma(ha_url, ha_token, ma_entity, media_url, volume)
        if result.get("ok"):
            playback_ok = True

    # Strategy 2: DLNA DMR sibling (e.g. media_player.den_tv_dlna)
    if not playback_ok and dlna_entity:
        log.info(f"[announce.samsung] Trying DLNA renderer {dlna_entity}")
        result = await ha_client.call_service(
            ha_url, ha_token, "media_player", "play_media", dlna_entity, announce_media_data(media_url, "music")
        )
        if result.get("ok"):
            playback_ok = True

    # Strategy 3: Room Cast companion (e.g. a legacy Orsay Samsung with a Cast dongle in the same room)
    if not playback_ok and cast_sibling:
        log.info(f"[announce.samsung] Routing legacy Samsung audio to room Cast companion {cast_sibling}")
        result = await ha_client.call_service(
            ha_url, ha_token, "media_player", "play_media", cast_sibling, announce_media_data(media_url, "url")
        )
        if result.get("ok"):
            playback_ok = True

    # Strategy 4: Direct play_media on Samsung entity
    if not playback_ok:
        log.info(f"[announce.samsung] Trying direct media_player.play_media on {entity_id}")
        result = await ha_client.call_service(
            ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
        )
        if result.get("ok"):
            playback_ok = True

    if was_off and playback_ok and not cast_sibling:
        log.info("[announce.samsung] Waiting for announcement to complete before restoring TV to off...")
        await asyncio.sleep(announce_clips.restore_delay(media_url))
        log.info(f"[announce.samsung] Restoring TV to off state (was {initial_state})")
        await ha_client.call_service(ha_url, ha_token, "media_player", "turn_off", entity_id, {})
    restore_volume_after_announce(ha_url, ha_token, entity_id, previous_volume, media_url, playback_ok)

    return result


async def announce_bravia(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Sony Bravia TV."""
    ha_client = _get_ha_client()
    log.info(f"[announce.bravia] Trying play_media on {entity_id}")
    return await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
    )


async def announce_music_assistant(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Music Assistant: it ducks what plays, sets ``announce_volume`` and restores both itself."""
    if avoid_music_assistant:
        # Interrupting a video: the clip must not take over a Music Assistant player.
        log.info(f"[announce.mass] Not using Music Assistant player {entity_id} for an interrupted video")
        return await announce_play(ha_url, ha_token, entity_id, media_url, volume)
    log.info(f"[announce.mass] Using media_player.play_media (announce) on {entity_id}")
    return await announce_play_ma(ha_url, ha_token, entity_id, media_url, volume)


async def announce_esphome(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """ESPHome media player."""
    log.info(f"[announce.esphome] Trying play_media on {entity_id}")
    return await announce_play(ha_url, ha_token, entity_id, media_url, volume)


async def announce_dlna(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """DLNA renderer."""
    ha_client = _get_ha_client()
    log.info(f"[announce.dlna] Trying play_media on {entity_id}")
    return await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
    )


async def announce_generic_tv(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Generic TV fallback: check room companions first, then direct play_media."""
    ha_client = _get_ha_client()
    log.info(f"[announce.generic_tv] Trying play_media on {entity_id}")
    res = await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
    )
    if res.get("ok"):
        return res
    idx = await routing_index(ha_url, ha_token)
    with contextlib.suppress(Exception):
        all_states = await ha_client.get_all_states(ha_url, ha_token)
        companions = resolve_tv_companions(entity_id, all_states, idx=idx)
        keys = ["cast_sibling", "dlna_sibling"] + (["ma_sibling"] if not avoid_music_assistant else [])
        for key in keys:
            sib = companions.get(key)
            if sib and sib != entity_id:
                sib_res = await ha_client.call_service(
                    ha_url, ha_token, "media_player", "play_media", sib,
                    announce_media_data(media_url),
                )
                if sib_res.get("ok"):
                    return sib_res
    return res


async def announce_speaker(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Generic speaker."""
    log.info(f"[announce.speaker] Trying play_media on {entity_id}")
    return await announce_play(ha_url, ha_token, entity_id, media_url, volume)


async def announce_satellite(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """A voice satellite (an Echo-like node): its own ``assist_satellite.announce`` service.

    The node plays the clip on its announcement channel, so a satellite never needs
    ``media_player.play_media`` - that service is what a satellite does not have, and
    asking for it made every satellite but the source one look unable to announce.
    The clip is the one already made for the request (one TTS for the whole house),
    and the node answers when it has finished it.
    """
    ha_client = _get_ha_client()
    log.info(f"[announce.satellite] assist_satellite.announce on {entity_id}")
    data: dict[str, Any] = {"media_id": media_url}
    if message:
        data["message"] = message
    res = await ha_client.call_service(ha_url, ha_token, "assist_satellite", "announce", entity_id, data)
    return _played_on(res, entity_id)


async def announce_unknown(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str = "unknown",
    attributes: dict | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Unknown device: try generic play_media, log all attributes for later identification."""
    ha_client = _get_ha_client()
    log.info(f"[announce.unknown] Unknown device type for {entity_id}, trying generic play_media")
    log.info(
        f"[announce.unknown] Playing media on {entity_id}: {media_url[:60]} "
        f"(app_id={(attributes or {}).get('app_id', '?')})"
    )
    return await ha_client.call_service(
        ha_url, ha_token, "media_player", "play_media", entity_id, announce_media_data(media_url, "url")
    )


TV_HANDLER_MAP = {
    "cast": announce_cast,
    "roku": announce_roku,
    "webos": announce_webos,
    "android_tv": announce_android_tv,
    "samsung": announce_samsung,
    "bravia": announce_bravia,
    "music_assistant": announce_music_assistant,
    "esphome": announce_esphome,
    "dlna": announce_dlna,
    "generic_tv": announce_generic_tv,
    "speaker": announce_speaker,
    "unknown": announce_unknown,
}


async def dispatch_announce(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    media_url: str,
    volume: float,
    state: str,
    attributes: dict,
    loaded_components: set[str] | None = None,
    message: str = "",
    avoid_music_assistant: bool = False,
) -> dict[str, Any]:
    """Dispatch announcement/alarm/intercom audio to the appropriate TV or speaker handler.

    ``avoid_music_assistant`` is set when the announcement interrupts a video that is really
    playing on the TV: the clip must not go through a Music Assistant player (it would take
    over the TV), and the previous app is reopened afterwards by the caller.
    """
    if entity_id.startswith("assist_satellite."):
        # A voice satellite is announced to through its own service; it has no media_player.
        log.info(f"[announce] {entity_id} is a voice satellite")
        return await announce_satellite(ha_url, ha_token, entity_id, media_url, volume, state, attributes,
                                        message=message)
    idx = await routing_index(ha_url, ha_token, "announce routing")
    tv_type = detect_tv_type(entity_id, state, attributes, loaded_components,
                             platform=idx.tv_platform(entity_id) if idx is not None else None)

    # If unknown, try web search fallback
    if tv_type == "unknown":
        log.info(f"[announce] Unknown device type for {entity_id}, attempting web search...")
        search_result = await search_device_type(entity_id, attributes, loaded_components)
        if search_result:
            tv_type = search_result
            log.info(f"[announce] Web search identified type as: {tv_type}")
        else:
            log.warning(f"[announce] Could not identify device type for {entity_id}, using unknown handler")

    handler = TV_HANDLER_MAP.get(tv_type, announce_unknown)

    log.info(
        f"[announce] Detected type: {tv_type} for {entity_id} "
        f"(app_id={attributes.get('app_id', '?')}, device_class={attributes.get('device_class', '?')}, "
        f"features={attributes.get('supported_features', '?')})"
    )
    return await handler(ha_url, ha_token, entity_id, media_url, volume, state, attributes,
                         message=message, avoid_music_assistant=avoid_music_assistant)


async def stop_tv_or_media_alert(
    ha_url: str,
    ha_token: str,
    entity_id: str,
    all_states: list[dict] | None = None,
) -> dict[str, Any]:
    """Stop an active alarm, timer, or intercom stream on a TV or HA media_player.

    Handles stopping across the primary entity AND any active companion entities
    (Roku ECP Home key to exit Media Assistant 782875, Cast sibling, Music Assistant sibling, DLNA sibling).
    """
    ha_client = _get_ha_client()
    device_discovery = _get_device_discovery()
    states = all_states
    if states is None:
        with contextlib.suppress(Exception):
            states = await ha_client.get_all_states(ha_url, ha_token)
    states = states or []

    state_obj = next((s for s in states if s.get("entity_id") == entity_id), {})
    attrs = state_obj.get("attributes", {}) if isinstance(state_obj, dict) else {}
    st_val = state_obj.get("state", "unknown") if isinstance(state_obj, dict) else "unknown"
    idx = await routing_index(ha_url, ha_token, "stopping an alert")
    tv_type = detect_tv_type(entity_id, st_val, attrs,
                             platform=idx.tv_platform(entity_id) if idx is not None else None)
    companions = resolve_tv_companions(entity_id, states, idx=idx)

    stopped_targets: list[str] = []

    # 1. Roku: send ECP Home keypress to exit Media Assistant 782875 immediately
    if tv_type == "roku":
        with contextlib.suppress(Exception):
            roku_info = await device_discovery.discover_device(entity_id, ha_url, ha_token, device_type="roku")
            roku_ip = roku_info.get("ip") if roku_info else None
            if roku_ip:
                import aiohttp
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=3),
                    connector=aiohttp.TCPConnector(ssl=False),
                ) as client:
                    await client.post(f"http://{roku_ip}:8060/keypress/Home")
                    stopped_targets.append(f"roku_ecp:{roku_ip}")

    # 2. Stop playback on primary entity and all relevant companions
    candidate_entities = [
        entity_id,
        companions.get("primary_entity"),
        companions.get("cast_sibling"),
        companions.get("ma_sibling"),
        companions.get("dlna_sibling"),
    ]
    seen: set[str] = set()
    for target in candidate_entities:
        if not target or target in seen:
            continue
        seen.add(target)
        if idx is not None:
            # The index lists the services each entity takes: stop whatever accepts a media stop.
            call = idx.service_for(target, "media_stop")
            if call is None:
                continue
        elif str(target).startswith("media_player."):
            call = ("media_player", "media_stop")
        else:
            continue
        with contextlib.suppress(Exception):
            res = await ha_client.call_service(ha_url, ha_token, call[0], call[1], target, {})
            if res.get("ok"):
                stopped_targets.append(target)

    return {"ok": bool(stopped_targets), "entity_id": entity_id, "platform": tv_type, "stopped": stopped_targets}


_CORRUPT_ENTITY_RE = re.compile(r"^media_player\.[0-9_]+$")
_TARGET_NAME_NOISE_RE = re.compile(r"\b(remote|cast|airplay|web player)\b.*$", re.IGNORECASE)
_TARGET_STATE_PRIORITY = {
    "playing": 0,
    "idle": 1,
    "on": 2,
    "paused": 3,
    "buffering": 4,
    "off": 5,
    "standby": 6,
}


def _target_group_key(name: str) -> str:
    """Group the many HA wrappers for one physical room/device.

    ``Den TV``, ``Den TV Remote`` and ``Den TV Cast`` are three
    entities for the same television. One row is enough in a picker.
    """
    cleaned = _TARGET_NAME_NOISE_RE.sub("", name or "")
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()
    return cleaned or (name or "").lower().strip()


def _target_priority(device: dict[str, Any]) -> tuple:
    """Lower is better when choosing one entity for a physical target."""
    state = str(device.get("state") or "").lower()
    features = device.get("supported_features") or 0
    try:
        features = int(features)
    except (TypeError, ValueError):
        features = 0
    return (
        0 if state not in ("unavailable", "unknown") else 1,
        0 if device.get("announce_capable") else 1,
        0 if (device.get("device_class") or "").lower() == "speaker" else 1,
        0 if device.get("kind") == "speaker" else 1,
        -features,
        len(device.get("id") or ""),
        str(device.get("id") or ""),
    )


def _dedupe_media_player_targets(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the best entity for each physical target, preserving first-seen order."""
    best: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for device in devices:
        key = _target_group_key(str(device.get("name") or ""))
        if key not in best:
            best[key] = device
            order.append(key)
        elif _target_priority(device) < _target_priority(best[key]):
            best[key] = device
    return [best[key] for key in order]


async def classify_communication_devices(
    ha_url: str,
    ha_token: str,
    all_states: list[dict] | None = None,
    esp_devices: list[dict] | None = None,
) -> list[dict[str, Any]]:
    """Classify all household TVs, ESPHome devices, and HA speakers with OS version & communication capabilities.

    Reusable across Timers/Alarms (`/execute/timers/devices`), Announcements, and Intercoms (`/execute/intercom/devices`).
    """
    ha_client = _get_ha_client()
    device_registry = _get_device_registry()
    # The hub's capability index says which integration owns each player, what it can do
    # (play sound, announce, show a page) and which area it is in; without it (a plain HA,
    # logged) the attribute heuristics below decide. Any other index failure raises.
    idx = await routing_index(ha_url, ha_token, "communication device classification")

    states = all_states
    if states is None and ha_url and ha_token:
        with contextlib.suppress(Exception):
            states = await ha_client.get_all_states(ha_url, ha_token)
    states = states or []

    devices: list[dict[str, Any]] = []
    ha_devices: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. Include ESPHome devices (speakers + screen-only visual flash devices)
    for esp in esp_devices or []:
        eid = esp.get("entity_id") or esp.get("id") or ""
        if not eid or eid in seen_ids:
            continue
        seen_ids.add(eid)
        has_mic = bool(esp.get("has_microphone"))
        companions = resolve_tv_companions(eid, states, idx=idx)
        if companions.get("room_assist_satellite"):
            has_mic = True
        devices.append({
            **esp,
            "id": eid,
            "entity_id": eid,
            "kind": "esphome",
            "platform": "esphome",
            "os_version": esp.get("os_version") or "ESPHome",
            "has_microphone": has_mic,
            "intercom_mode": "twoway" if has_mic else "oneway",
            "assist_satellite_entity": companions.get("room_assist_satellite"),
            "communication_methods": esp.get("communication_methods") or ["esphome_api", "ha_play_media"],
        })

    # 2. Classify HA media_player entities (TVs & Speakers)
    for st in states:
        eid = st.get("entity_id", "")
        if eid in seen_ids:
            continue
        # A target is whatever the index says can be sent sound; a plain HA has only the domain to go on.
        if (not idx.is_media_target(eid)) if idx is not None else (not eid.startswith("media_player.")):
            continue
        if not usable_entity_id(eid):
            continue
        # Skip corrupt numeric/browser entities like media_player.85_73
        if _CORRUPT_ENTITY_RE.match(eid):
            continue

        attrs = st.get("attributes") or {}
        state_val = st.get("state") or "unknown"
        friendly = (attrs.get("friendly_name") or eid).strip()
        # A serialized user record is not a device name, even when HA managed
        # to slugify enough of it into an otherwise valid entity id.
        if re.match(r"^[0-9.:_ -]+$", friendly) or friendly.startswith("{"):
            continue

        tv_type = detect_tv_type(eid, state_val, attrs, platform=idx.tv_platform(eid) if idx is not None else None)
        companions = resolve_tv_companions(eid, states, idx=idx)

        # Avoid duplicate Music Assistant / DLNA wrapper entries when the primary TV entity is already in HA
        primary_ent = companions.get("primary_entity")
        if primary_ent and primary_ent != eid and primary_ent in {s.get("entity_id") for s in states}:
            # Keep the wrapper when the primary is unavailable (for example
            # a Roku TV that is switched off at the wall) or cannot announce. A TV entity often exposes
            # only power/volume, while its Cast or MA sibling is the one that
            # can speak a timer alert.
            primary_state = next((s for s in states if s.get("entity_id") == primary_ent), {})
            prim_state = primary_state.get("state", "unknown")
            prim_attrs = primary_state.get("attributes") or {}
            prim_features = int(prim_attrs.get("supported_features") or 0)
            prim_announces = (idx.has(primary_ent, "announce") if idx is not None and primary_ent in idx
                              else bool(prim_features & SUPPORT_MEDIA_ANNOUNCE))
            if prim_state != "unavailable" and prim_announces:
                continue

        # Look up cached network metadata (IP, OS version, model) if available
        cached_dev = None
        if device_registry is not None:
            with contextlib.suppress(Exception):
                cached_dev = await device_registry.get_device(eid)

        meta = (cached_dev or {}).get("metadata") or {}
        if isinstance(meta, str):
            import json
            with contextlib.suppress(Exception):
                meta = json.loads(meta)
        if not isinstance(meta, dict):
            meta = {}

        device_class = str(attrs.get("device_class") or "").lower()
        try:
            supported_features = int(attrs.get("supported_features") or 0)
        except (TypeError, ValueError):
            supported_features = 0
        # MEDIA_ANNOUNCE is the feature an alarm/TTS target actually needs.
        # TV remotes and cast wrappers often carry the low-bit feature
        # sets but not this bit, so they stop appearing as speakers.
        announce_capable = bool(supported_features & SUPPORT_MEDIA_ANNOUNCE)
        cap = idx.get(eid) if idx is not None else None
        if cap is not None:
            announce_capable = "announce" in (cap.get("abilities") or [])

        if cap is not None:
            # The hub says whether it drives a screen (a TV, or it opens pages / launches apps).
            is_tv = idx.is_screen(eid) or tv_type in TV_PLATFORMS
        else:
            is_tv = (
                tv_type in TV_PLATFORMS
                or device_class == "tv"
                or (attrs.get("icon") or "") == "mdi:television"
                or "tv" in eid.lower()
                or "tv" in friendly.lower()
            )
        is_esphome = tv_type == "esphome"
        kind = "esphome" if is_esphome else ("tv" if is_tv else "speaker")

        os_version = meta.get("os_version") or ""
        if not os_version:
            if tv_type == "roku":
                os_version = "Roku OS (ECP + Media Assistant)"
            elif tv_type == "webos":
                os_version = "LG webOS"
            elif tv_type == "samsung":
                # Pre-2016 (Orsay) Samsungs have no remote browser; only a name or model tells.
                os_version = ("Samsung Orsay (Legacy)" if "orsay" in f"{eid} {friendly} {meta.get('model', '')}".lower()
                              else "Samsung Tizen")
            elif tv_type == "android_tv":
                os_version = "Android TV"
            elif tv_type == "cast":
                os_version = "Google Cast"
            elif tv_type == "esphome":
                os_version = "ESPHome"
            else:
                os_version = tv_type.replace("_", " ").title()

        comm_methods = meta.get("communication_methods") or []
        if not comm_methods:
            if tv_type == "roku":
                comm_methods = ["ecp_media_assistant_782875", "ecp_keypress", "music_assistant", "ha_play_media"]
            elif tv_type == "webos":
                comm_methods = ["ha_notify_toast", "webostv_command_toast", "ha_play_media", "music_assistant"]
            elif tv_type == "android_tv":
                comm_methods = ["androidtv_remote", "cast_sibling", "music_assistant", "ha_play_media", "adb"]
            elif tv_type == "samsung":
                comm_methods = ["music_assistant", "dlna_dmr", "ha_play_media", "room_cast_companion"]
            elif tv_type == "cast":
                comm_methods = ["cast_direct", "music_assistant", "ha_play_media"]
            else:
                comm_methods = ["ha_play_media"]

        assist_sat = companions.get("room_assist_satellite")
        has_mic = bool(assist_sat) or is_esphome or bool(meta.get("supports_ecs_microphone"))

        seen_ids.add(eid)
        ha_devices.append({
            "id": eid,
            "entity_id": eid,
            "name": friendly,
            "kind": kind,
            "platform": tv_type,
            "os_version": os_version,
            "model": meta.get("model") or "",
            "ip": (cached_dev or {}).get("ip") or "",
            "state": state_val,
            "device_class": device_class,
            "supported_features": supported_features,
            "announce_capable": announce_capable,
            "has_speaker": True,
            "has_screen": is_tv,
            "has_microphone": has_mic,
            "intercom_mode": "twoway" if assist_sat or is_esphome else "oneway",
            "assist_satellite_entity": assist_sat,
            "area_id": idx.area_of(eid) if idx is not None else None,
            "area": idx.area_name(idx.area_of(eid)) if idx is not None else None,
            "companions": {
                k: v for k, v in companions.items()
                if v and k in ("ma_sibling", "cast_sibling", "dlna_sibling", "remote_sibling", "webos_notify_service")
            },
            "communication_methods": comm_methods,
        })

    devices.extend(_dedupe_media_player_targets(ha_devices))
    return devices
