"""A running timer counts down on an Echo's light ring.

The full ring is the timer's whole length; one LED after the other goes dark, the last ones in orange. The Echo plays
the countdown itself ("Light ring live", the action ``light_ring_animation``), so one message per timer is enough and a
HomeHub restart does not stop it. The Echo's own lights (listening, volume, muted microphones) come first and the
countdown is back after them; its brightness is the ring's own, automatic one included, so a bedroom stays dim.

An Echo Show has no ring: it counts down on its screen ("Timers on screen").
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from services.homehub.hassmic import HassmicManager

SETTING = "ring_live"
ACTION = "light_ring_animation"
COLOR = (0, 160, 200)
LAST_COLOR = (255, 90, 0)
BRIGHTNESS = 160
#: The Echo takes pictures of at most a minute, and about 600 of them in one message.
FRAME_MAX_MS = 60_000
FRAMES_MAX = 500
#: How finely an LED fades before it goes dark, at most.
STEPS = 6
_LED = re.compile(r"^light_ring_led_\d+$")


def countdown(total: float, left: float, leds: int) -> list[str]:
    """The pictures ``"<ms>:RRGGBB,..."`` from ``left`` seconds of ``total`` down to none."""
    total = max(total, left, 1.0)
    per_led = total / leds
    steps = max(1, min(STEPS, int(per_led)))
    step = per_led / steps
    frames: list[str] = []
    n = min(leds * steps, max(1, int(-(-left // step))))  # steps still to show, the one under way included
    first = left - (n - 1) * step
    for i in range(n, 0, -1):
        ms = round(1000 * (first if i == n else step))
        color = LAST_COLOR if i <= 2 * steps else COLOR
        lit = [max(0.0, min(1.0, i / steps - led)) for led in range(leds)]
        picture = ",".join("".join(f"{round(c * x):02X}" for c in color) for x in lit)
        while ms > 0:
            frames.append(f"{min(ms, FRAME_MAX_MS)}:{picture}")
            ms -= FRAME_MAX_MS
    return frames


class TimerLight:
    """The countdown of one Echo's timers; with several, the one that ends first."""

    def __init__(self, manager: HassmicManager) -> None:
        self.manager = manager
        self.action: Any = None
        self.clock = time.monotonic
        #: timer id -> (when it ends, its length)
        self.timers: dict[str, tuple[float, float]] = {}
        self._shown = False
        self._again: asyncio.Task | None = None

    def attach(self, services: list[Any]) -> None:
        self.action = next((s for s in services or [] if getattr(s, "name", "") == ACTION), None)

    def _leds(self) -> int:
        return sum(1 for (dev, _key), info in self.manager.driver._infos.items()
                   if not dev and _LED.match(str(getattr(info, "object_id", ""))))

    async def timer(self, event: str, timer_id: str, total: int, left: int, active: bool) -> None:
        """A timer of this Echo started, changed or ended."""
        if event in ("started", "updated") and active and left > 0:
            self.timers[timer_id] = (self.clock() + left, float(total))
        else:
            self.timers.pop(timer_id, None)
        await self.show()

    async def show(self) -> None:
        if self._again is not None and self._again is not asyncio.current_task():
            self._again.cancel()
        self._again = None
        now, leds = self.clock(), self._leds()
        self.timers = {i: t for i, t in self.timers.items() if t[0] > now}
        if self.action is None or self.manager.client is None or not leds:
            return
        if self.timers:
            end, total = min(self.timers.values())
            frames = countdown(total, end - now, leds)
            if len(frames) > FRAMES_MAX:
                frames = frames[:FRAMES_MAX]
                playing = sum(int(f.split(":", 1)[0]) for f in frames) / 1000
                self._again = self.manager._spawn(self._show_after(playing - 1), "timer light")
            self._shown = True
        elif self._shown:
            frames, self._shown = ["1:" + ",".join(["000000"] * leds)], False  # one dark picture ends the countdown
        else:
            return
        await self.manager.client.execute_service(
            self.action, {"frames": frames, "repeat": 1, "brightness": BRIGHTNESS})

    async def _show_after(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        await self.show()
