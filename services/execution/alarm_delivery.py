# services/execution/alarm_delivery.py
"""Playing one rich-alarm segment on every device the alarm targets.

``alarm_loops.run_alarm_loop`` builds a cycle of segments (speech from weather /
calendar / funny / a custom line, a chime, or a Music Assistant stream) and calls
``deliver(segment, cycle_index)`` for each. This module is that call in production:
it resolves the alarm's targets once, then plays each segment everywhere they are.

Targets, in the order the classic trigger rings them (main.py ``/execute/trigger``):

*   the **voice satellite** that set the alarm (Echo / HomeHub / ESPHome assist),
    spoken to with ``assist_satellite.announce``;
*   each **hardware target** (``esphome:<name>``, an ESPHome device key, or an HA
    ``media_player`` / TV, or an area name the capability index expands).

Every path degrades rather than failing: a speaker that is off, a board that is
unreachable or a hub that is down drops that target from that segment (the loop
keeps going and the next segment, or the default chime, still rings the rest).
Music playlists are started once per cycle and silenced by ``stop_music`` when
the loop ends, so a stopped alarm never leaves music playing in the house.

Hardware/firmware limits (a screen-less speaker cannot *show* a calendar, an
Echo's alarm tone is the firmware's own) are documented in ``docs/HA_OUTAGE.md``
and ``docs/MEDIA_PLAYER.md``.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import uuid4

log = logging.getLogger("execution.alarm_delivery")

#: Playback volume for alarm speech/music (louder than a routine announcement).
ALARM_VOLUME = 0.8
#: How long a music segment is left playing before the next segment speaks over it
#: (the loop's own segment gap then applies between segments).
MUSIC_HOLD_S = 20.0


class AlarmDelivery:
    """Plays the loop's segments on an alarm's devices, once resolved."""

    def __init__(
        self,
        *,
        timer_data: dict,
        creds: dict,
        user: str,
        satellite: str | None = None,
        text_to_speech: Any,
        esphome_client: Any,
        ha_client: Any,
        dispatch_announce: Any,
        media_file_url: Any,
        cache_temp_audio: Any,
        external_host: str,
    ) -> None:
        self.timer_data = timer_data or {}
        self.creds = creds or {}
        self.user = user
        self.satellite = satellite
        self._tts = text_to_speech
        self._esphome = esphome_client
        self._ha = ha_client
        self._dispatch_announce = dispatch_announce
        self._media_file_url = media_file_url
        self._cache_audio = cache_temp_audio
        self._external_host = external_host
        self._entities: list[str] | None = None
        self._esphome_names: list[str] | None = None
        self._music_entities: set[str] = set()
        self._started = False

    # -- targets ---------------------------------------------------------

    @property
    def ha_url(self) -> str:
        from services.execution.hardware_router import hub_pair

        return hub_pair(self.creds)[0] or ""

    @property
    def ha_token(self) -> str:
        from services.execution.hardware_router import hub_pair

        return hub_pair(self.creds)[1] or ""

    async def _resolve_targets(self) -> None:
        """Resolve the alarm's hardware targets into HA entities and ESPHome boards."""
        from services.execution import ha_health, timer

        self._entities = []
        self._esphome_names = []
        ha_url, ha_token = self.ha_url, self.ha_token
        all_targets = timer.normalize_target_devices(
            self.timer_data.get("target_device"), self.timer_data.get("target_devices")
        )
        hw_targets = [d for d in all_targets if d.lower() not in ("phone", "mobile", "apk", "ntfy")]
        try:
            configured_esphome = await self._esphome.get_devices()
        except Exception:
            configured_esphome = {}

        ring_idx = None
        ring_idx_error = None
        if ha_url and ha_token and not ha_health.is_down(ha_url):
            from services.execution.capability_index import CapabilityIndexError, routing_index

            try:
                ring_idx = await routing_index(ha_url, ha_token, "alarm content")
            except CapabilityIndexError as e:
                ring_idx_error = str(e)

        for target in hw_targets:
            t_clean, why = await timer.room_of_ring_target(target.strip(), ha_url, ha_token)
            if why:
                log.warning("alarm content target %r: %s", target, why)
                continue
            lower = t_clean.lower()
            esp_name = None
            if lower.startswith("esphome:"):
                esp_name = lower.split(":", 1)[1].strip()
            elif lower in configured_esphome and not lower.startswith("media_player."):
                esp_name = lower
            if esp_name:
                self._esphome_names.append(esp_name)
                continue
            if ha_url and ha_token and not ha_health.is_down(ha_url):
                ids, why_none = timer.ring_entities(ring_idx, t_clean, ring_idx_error)
                if why_none:
                    log.warning("alarm content target %r: %s", t_clean, why_none)
                for entity_id in ids:
                    if entity_id not in self._entities:
                        self._entities.append(entity_id)
            mapped = await self._esphome.find_device_for_ha_entity(t_clean, configured_esphome)
            if mapped and mapped not in self._esphome_names:
                self._esphome_names.append(mapped)

        if not self._entities and not self._esphome_names and not self.satellite:
            log.warning("alarm content: alarm %r has no reachable device target", self.timer_data.get("id"))
        log.info(
            "ALARM CONTENT targets for %r: %d speaker(s), %d board(s), satellite %s",
            self.timer_data.get("title"), len(self._entities), len(self._esphome_names), self.satellite or "none",
        )

    async def _ensure_started(self) -> None:
        if not self._started:
            await self._resolve_targets()
            # Record ringing so Stop/snooze from any device can silence ESPHome
            # boards and HA media players even while the rich loop is running.
            try:
                from services.execution.handlers import timer as _timer
                r = await _timer.get_redis()
                await _timer.record_ringing_timer(
                    r,
                    self.timer_data,
                    list(self._esphome_names or []),
                    list(self._entities or []),
                )
            except Exception as e:
                log.debug("alarm content: could not record ringing state: %s", e)
            self._started = True
            self._started = True

    # -- segment playback ------------------------------------------------

    async def __call__(self, segment: dict, cycle_index: int) -> None:
        await self._ensure_started()
        kind = str(segment.get("kind") or "")
        if kind == "music":
            await self._play_music(segment)
        elif kind == "chime":
            await self._play_chime(segment)
        elif kind == "speech":
            await self._speak(str(segment.get("text") or ""))

    async def _speak(self, text: str) -> None:
        """Speak one line on the satellite and every speaker.

        The line is synthesized once and played as a media file (the same route the
        classic alarm uses for its TTS), so a speaker that cannot speak by itself
        still sounds, and a home without a speaker is still spoken to by the
        satellite's ``announce``.
        """
        text = text.strip()
        if not text:
            return
        media_url = None
        if self._entities:
            try:
                audio = await self._tts(text) or b""
            except Exception as e:
                log.warning("alarm content TTS failed: %s: %s", type(e).__name__, e)
                audio = b""
            if audio:
                key = f"tts-alarm-{uuid4().hex[:8]}"
                try:
                    self._cache_audio(key, audio)
                    media_url = self._media_file_url(key, self.user, self._external_host)
                except Exception as e:
                    log.warning("alarm content audio cache failed: %s", e)
        if self.satellite:
            try:
                await self._ha.call_service(
                    self.ha_url, self.ha_token or "", "assist_satellite", "announce",
                    entity_id=self.satellite, service_data={"message": text},
                )
            except Exception as e:
                log.warning("alarm content announce on %s failed: %s", self.satellite, e)
        if not media_url:
            # No audio URL for HA speakers, but still try ESPHome/satellite text
            # paths where possible (satellite announce already happened above).
            return
        for entity_id in list(self._entities):
            await self._play_file(entity_id, media_url)
        await self._play_esphome(media_url)

    async def _play_chime(self, segment: dict) -> None:
        from services.execution.handlers import timer

        sound = segment.get("sound") or self.timer_data.get("sound")
        emoji = timer.extract_emoji(str(self.timer_data.get("title") or ""), self.timer_data.get("emoji"))
        try:
            wav = timer.synthesize_alarm_wav(sound, emoji)
            key = f"wav-alarm-{uuid4().hex[:8]}"
            self._cache_audio(key, wav)
            media_url = self._media_file_url(key, self.user, self._external_host)
        except Exception as e:
            log.warning("alarm content chime build failed: %s: %s", type(e).__name__, e)
            return
        rtttl = timer.get_rtttl_for_timer(sound, emoji)
        for entity_id in list(self._entities):
            await self._play_file(entity_id, media_url)
        await self._play_esphome(media_url, rtttl=rtttl)

    async def _play_file(self, entity_id: str, media_url: str) -> None:
        """Play a WAV on one speaker/TV: the announce layer first, then a plain play_media."""
        from services.execution import ha_health

        ha_url, ha_token = self.ha_url, self.ha_token
        if ha_url and ha_token and not ha_health.is_down(ha_url):
            try:
                state = (await self._ha.get_state(ha_url, ha_token, entity_id)) or {}
                result = await self._dispatch_announce(
                    ha_url, ha_token, entity_id, media_url, ALARM_VOLUME,
                    state.get("state", "unknown"), state.get("attributes") or {},
                    message=str(self.timer_data.get("title") or "Alarm"),
                )
                if isinstance(result, dict) and result.get("ok"):
                    return
                domain = entity_id.split(".", 1)[0]
                result = await self._ha.call_service(
                    ha_url, ha_token, domain, "play_media", entity_id,
                    {"media_content_id": media_url, "media_content_type": "audio/wav", "announce": True},
                )
                if isinstance(result, dict) and result.get("ok"):
                    return
                log.warning("alarm content playback on %s not confirmed: %s", entity_id, result)
            except Exception as e:
                log.warning("alarm content playback on %s failed: %s", entity_id, e)
        # HA down (or the hub route failed): reach the speaker itself.
        from types import SimpleNamespace

        from services.execution.direct_announce import announce_direct

        try:
            direct = await announce_direct(
                entity_id, media_url, ALARM_VOLUME,
                SimpleNamespace(mass_url=self.creds.get("mass_url"), mass_token=self.creds.get("mass_token")),
            )
        except Exception as e:
            log.warning("alarm content direct playback on %s failed: %s", entity_id, e)
            return
        if not direct.get("ok"):
            log.warning("alarm content could not reach %s: %s", entity_id, direct.get("error"))

    async def _play_esphome(self, media_url: str, *, rtttl: str | None = None) -> None:
        """Best-effort playback on ESPHome boards targeted by this alarm.

        ESPHome devices may not support rich TTS/music the same way as HA
        speakers; we send the same alarm WAV/chime and let the device play it.
        Failures are logged and never stop the loop.
        """
        if not self._esphome_names:
            return
        from services.execution.handlers import timer
        title = str(self.timer_data.get("title") or "Alarm")
        message = str(title)
        for name in list(self._esphome_names):
            try:
                await self._esphome.trigger_device_alert(
                    name,
                    title=title,
                    message=message,
                    media_url=media_url,
                    rtttl=rtttl,
                    script_name=self.timer_data.get("esphome_script"),
                    flash_screen=bool(self.timer_data.get("flash_screen", True)),
                    emoji=timer.extract_emoji(title, self.timer_data.get("emoji")),
                    until_button=True,
                )
            except Exception as e:
                log.warning("alarm content ESPHome playback on %s failed: %s", name, e)

    async def _play_music(self, segment: dict) -> None:
        """Start the item's Music Assistant stream on the speakers (once per loop)."""
        from services.execution.handlers import mass_ha_client

        uri = str(segment.get("uri") or "")
        if not uri:
            return
        ha_url, ha_token = self.ha_url, self.ha_token
        if not ha_url or not ha_token or not self._entities:
            return
        for entity_id in list(self._entities):
            try:
                result = await mass_ha_client.play_media(
                    ha_url, ha_token, entity_id, uri, media_type="music", enqueue="replace"
                )
            except Exception as e:
                log.warning("alarm content music on %s failed: %s", entity_id, e)
                continue
            if isinstance(result, dict) and result.get("ok"):
                self._music_entities.add(entity_id)
            else:
                log.warning("alarm content music on %s not confirmed: %s", entity_id, result)
        # Let the music be heard before the next segment speaks over it.
        # Sleep in small chunks so a stop/snooze can be noticed promptly.
        if self._music_entities:
            remaining = MUSIC_HOLD_S
            while remaining > 0:
                await asyncio.sleep(min(1.0, remaining))
                remaining -= 1.0

    async def stop_music(self) -> None:
        """Silence the music this loop started (the loop's ``finally``)."""
        if not self._music_entities:
            return
        ha_url, ha_token = self.ha_url, self.ha_token
        for entity_id in list(self._music_entities):
            try:
                await self._ha.call_service(
                    ha_url, ha_token or "", entity_id.split(".", 1)[0], "media_stop", entity_id
                )
            except Exception as e:
                log.debug("alarm content music stop on %s failed: %s", entity_id, e)
        self._music_entities.clear()


def build_delivery(
    *,
    timer_data: dict,
    creds: dict,
    user: str,
    satellite: str | None,
    text_to_speech: Any,
    esphome_client: Any,
    ha_client: Any,
    media_file_url: Any,
    cache_temp_audio: Any,
    external_host: str,
) -> AlarmDelivery:
    """The delivery callable ``alarm_loops.start_loop_task`` takes (``deliver``)."""
    from services.execution.announce_handlers import dispatch_announce

    return AlarmDelivery(
        timer_data=timer_data,
        creds=creds,
        user=user,
        satellite=satellite,
        text_to_speech=text_to_speech,
        esphome_client=esphome_client,
        ha_client=ha_client,
        dispatch_announce=dispatch_announce,
        media_file_url=media_file_url,
        cache_temp_audio=cache_temp_audio,
        external_host=external_host,
    )
