"""A timer ring that can be told to stop.

hassmic's own ring leaves its microphone hardly a pause to hear "Hey Jarvis, stop" in, and its microWakeWord
engine has no "stop" of its own. So each Echo gets, once:

* a short, high chime with more than three seconds of silence in every four (``ring_wav``);
* "Any request stops a ringing timer" and "A stop another Echo heard ends the ring".

And while a timer rings, and only then (``RingStop``):

* its wake words need less certainty (``RING_POINT``), as Amazon's own do during an alarm, so that a voice from across
  the room gets through;
* it also listens for a bare "stop": the model takes the place of the second wake word.

The household's own words and sensitivity come back when the ring is over.

Measured with the Echo's own engine (its C, built on a PC) and spoken "Hey Jarvis" at the levels a real Echo logged
from across a room (-60 to -66 dBFS over a -72 dBFS room), the ring's leftovers at -40 dBFS in the microphone: a chime
of 1 s at voice pitch and the published sensitivity heard 77 and 41 of 100; this one with ``RING_POINT`` 100 and 81 or
more, as many as without a ring at the published sensitivity. No false wake-up in minutes of talk over the ring.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import struct
import wave
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from services.homehub.hassmic import HassmicManager

log = logging.getLogger("homehub.echo_timer_ring")

#: Where the "stop" model comes from (Apache-2.0, by the author of microWakeWord; ESPHome's own voice device uses it).
STOP_MODEL_URL = "https://github.com/kahrendt/microWakeWord/releases/download/stop"
STOP_MODEL_ID = "ring_stop"
#: What the Echo calls it. Not "Stop": hassmic keeps that word for "<wake word>, stop" and drops it when it comes alone.
STOP_PHRASE = "Stop ringing"
RATE = 48000
RING_S = 4.0
#: The two notes: above most of a voice, so what the canceller leaves of them does not cover the wake word.
NOTES = ((0.0, 2637.0), (0.12, 3520.0))
NOTE_S = 0.18
#: ``(probability_cutoff, sliding_window_size)`` of the wake words while a timer rings, never stricter than their own.
RING_POINT = (0.70, 4)
#: Set once per Echo, by the names of its settings.
RING_SETTINGS = {"timer_stop_any": "on", "timer_stop_from_others": "on"}


def ring_wav() -> bytes:
    """Two bell notes and a pause: 4 s, 16-bit mono at 48 kHz (what the Echo takes)."""
    total = int(RATE * RING_S)
    out = [0.0] * total
    for start, freq in NOTES:
        first, count = int(start * RATE), int(NOTE_S * RATE)
        for i in range(count):
            t = i / RATE
            loud = min(1.0, t / 0.004) * math.exp(-18.0 * t) * min(1.0, (count - i) / (0.02 * RATE))
            wave_ = math.sin(2 * math.pi * freq * t) + 0.35 * math.sin(4 * math.pi * freq * t)
            out[first + i] += loud * wave_
    top = max(abs(x) for x in out)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(struct.pack(f"<{total}h", *(int(x / top * 0.8 * 32767) for x in out)))
    return buf.getvalue()


def stop_manifest(published: bytes) -> bytes:
    """The published manifest under the phrase the Echo is to report."""
    return json.dumps({**json.loads(published), "wake_word": STOP_PHRASE}).encode()


class RingStop:
    """Lets one Echo hear a bare "stop" while a timer rings on it."""

    def __init__(self, manager: HassmicManager) -> None:
        self.manager = manager
        #: What to go back to, ``{"words": [...], "models": {id: [cutoff, window]}}``; also kept in the store, so a
        #: restart in the middle of a ring loses nothing.
        self.before: dict[str, Any] | None = None
        self.rings = False
        self._turn = asyncio.Lock()

    @property
    def _voice(self) -> Any:
        return getattr(self.manager.driver, "voice", None)

    async def ringing(self, on: bool) -> None:
        """The Echo's "Timer ringing" changed."""
        self.rings = on
        async with self._turn:
            if self.rings:
                await self._listen()
            else:
                await self.restore()

    async def _listen(self) -> None:
        voice, mgr = self._voice, self.manager
        if self.before is not None or mgr.engine != "microwakeword" or voice is None or voice.client is None:
            return
        word = voice.ring_stop_word
        words = [w for w in voice.active_wake_words if w != word]
        # Read now: a copy from an earlier ring may still hold that ring's values.
        doc = await mgr._require_web().json("GET", "/api/mww")
        installed = {str(m.get("id")): m for m in doc.get("models") or [] if isinstance(m, dict)}
        models = {w: [installed[w]["cutoff"], installed[w]["window"]] for w in words
                  if w in installed and "cutoff" in installed[w] and "window" in installed[w]}
        self.before = {"words": words, "models": models}
        mgr._save()
        heard = words
        if word is not None and voice.max_active_wake_words >= 2 and words:
            heard = [words[0], word]
            await voice.client.set_voice_assistant_configuration(heard)
        for model_id, (cutoff, window) in models.items():
            if model_id in heard:
                await self._tune(model_id, min(cutoff, RING_POINT[0]), min(window, RING_POINT[1]))
        mgr.log.info("hassmic %s: a timer rings; listening closely for the wake word and \"stop\"", mgr.name)

    async def _tune(self, model_id: str, cutoff: float, window: int) -> None:
        await self.manager._require_web().json("POST", f"/api/mww/edit/{model_id}",
                                               f"cutoff={cutoff:.2f}\nwindow={window}\n".encode())

    async def restore(self) -> None:
        voice, mgr = self._voice, self.manager
        if self.before is None or voice is None or voice.client is None:
            return
        for model_id, (cutoff, window) in self.before["models"].items():
            await self._tune(model_id, cutoff, window)
        if self.before["words"]:
            await voice.client.set_voice_assistant_configuration(self.before["words"])
        self.before = None
        mgr._save()
        mgr.log.info("hassmic %s: its own wake words and sensitivity are back", mgr.name)

    def stop(self) -> None:
        """Somebody said "stop"."""
        key = next((k for (_dev, k), info in self.manager.driver._infos.items()
                    if getattr(info, "object_id", "") == "stop_ringing"), None)
        client = self.manager.client
        if key is None or client is None:
            self.manager.log.warning("hassmic %s: no \"Stop ringing\" button to press", self.manager.name)
            return
        client.button_command(key)
        self.manager.log.info("hassmic %s: the ring was stopped by voice", self.manager.name)
