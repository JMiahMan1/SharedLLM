# services/execution/handlers/timer.py
import contextlib
import io
import json
import logging
import math
import re
import struct
import uuid
import wave
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import dateparser
import redis.asyncio as redis

from services.common import household_tz
from services.common.alarm import SNOOZE_DEFAULT_MINUTES, validate_snooze_minutes
from services.common.links import app_link  # shared with geo's place reminders
from services.config import REDIS_URL
from services.execution import alarm_loops, satellite_timers
from services.execution.handlers.alarm_content import content_labels, validate_alarm_content
from services.execution.schemas import ExecutionResult, TimerRequest

log = logging.getLogger("execution.timer")

HOUSEHOLD_BUCKET = "__household__"
RINGING_TTL_SECONDS = 600
#: How long a fired timer's voice satellite is remembered, so a Stop or Snooze tapped on a phone
#: (the timer itself is gone by then) still reaches the satellite that is ringing it.
FIRED_SATELLITE_TTL_SECONDS = 3600
#: How long a ring is remembered, so Stop and Snooze know who may end it and which devices ring.
#: An alarm rings until somebody answers it, so this is a day, not an hour.
RING_RECORD_TTL_SECONDS = 24 * 3600

_DURATION_PART = re.compile(
    r"(\d+(?:\.\d+)?)\s*(h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?|s(?:ec(?:ond)?s?)?)(?![a-z])",
    re.I,
)

# Special sounds for emojis: (freq_hz, duration_sec, gap_sec, wave_type)
EMOJI_SOUNDS: dict[str, dict] = {
    "🥚": {
        "label": "Egg Timer",
        "rtttl": "egg:d=16,o=6,b=200:e,p,e,p,e,p,a,4e",
        "notes": [
            (1318.5, 0.08, 0.04, "bell"),
            (1318.5, 0.08, 0.04, "bell"),
            (1318.5, 0.08, 0.04, "bell"),
            (1760.0, 0.35, 0.08, "bell"),
            (1318.5, 0.08, 0.04, "bell"),
            (1760.0, 0.45, 0.05, "bell"),
        ],
    },
    "🍳": {
        "label": "Cooking Timer",
        "rtttl": "cook:d=16,o=6,b=200:e,p,e,p,g,4c7",
        "notes": [
            (1318.5, 0.09, 0.04, "bell"),
            (1318.5, 0.09, 0.04, "bell"),
            (1568.0, 0.14, 0.04, "bell"),
            (2093.0, 0.40, 0.05, "bell"),
        ],
    },
    "⏰": {
        "label": "Alarm Clock",
        "rtttl": "alarm:d=8,o=5,b=180:c6,p,c6,p,c6,p,g,4c6",
        "notes": [
            (1046.5, 0.12, 0.06, "square"),
            (1046.5, 0.12, 0.06, "square"),
            (1046.5, 0.12, 0.06, "square"),
            (783.99, 0.18, 0.08, "square"),
            (1046.5, 0.35, 0.05, "square"),
        ],
    },
    "🔔": {
        "label": "Chime Bell",
        "rtttl": "bell:d=4,o=5,b=160:e,g#,b,2e6",
        "notes": [
            (659.25, 0.22, 0.05, "bell"),
            (830.61, 0.22, 0.05, "bell"),
            (987.77, 0.22, 0.05, "bell"),
            (1318.5, 0.50, 0.05, "bell"),
        ],
    },
    "🍕": {
        "label": "Oven / Pizza",
        "rtttl": "pizza:d=8,o=5,b=180:c,e,g,c6,g,4c6",
        "notes": [
            (523.25, 0.14, 0.03, "triangle"),
            (659.25, 0.14, 0.03, "triangle"),
            (783.99, 0.14, 0.03, "triangle"),
            (1046.5, 0.24, 0.05, "triangle"),
            (783.99, 0.14, 0.03, "triangle"),
            (1046.5, 0.42, 0.05, "bell"),
        ],
    },
    "🍝": {
        "label": "Pasta Timer",
        "rtttl": "pasta:d=8,o=5,b=180:d,f#,a,d6,a,4d6",
        "notes": [
            (587.33, 0.14, 0.03, "triangle"),
            (739.99, 0.14, 0.03, "triangle"),
            (880.00, 0.14, 0.03, "triangle"),
            (1174.7, 0.38, 0.05, "bell"),
        ],
    },
    "☕": {
        "label": "Coffee / Tea",
        "rtttl": "coffee:d=8,o=5,b=150:g,b,d6,4g6",
        "notes": [
            (392.00, 0.18, 0.04, "sine"),
            (493.88, 0.18, 0.04, "sine"),
            (587.33, 0.18, 0.04, "sine"),
            (783.99, 0.45, 0.05, "bell"),
        ],
    },
    "🍵": {
        "label": "Tea Steep",
        "rtttl": "tea:d=4,o=5,b=140:a,c#6,2e6",
        "notes": [
            (440.00, 0.25, 0.05, "bell"),
            (554.37, 0.25, 0.05, "bell"),
            (659.25, 0.50, 0.05, "bell"),
        ],
    },
    "💊": {
        "label": "Medicine Reminder",
        "rtttl": "meds:d=8,o=5,b=160:f,a,c6,p,f,a,4c6",
        "notes": [
            (698.46, 0.16, 0.04, "sine"),
            (880.00, 0.16, 0.04, "sine"),
            (1046.5, 0.28, 0.12, "bell"),
            (698.46, 0.16, 0.04, "sine"),
            (880.00, 0.16, 0.04, "sine"),
            (1046.5, 0.35, 0.05, "bell"),
        ],
    },
    "🏋️": {
        "label": "Workout / Interval",
        "rtttl": "workout:d=16,o=5,b=220:g,g,g,4d6",
        "notes": [
            (783.99, 0.10, 0.04, "square"),
            (783.99, 0.10, 0.04, "square"),
            (783.99, 0.10, 0.04, "square"),
            (1174.7, 0.42, 0.05, "square"),
        ],
    },
    "📚": {
        "label": "Study / Reading",
        "rtttl": "study:d=2,o=5,b=120:a4,e",
        "notes": [
            (432.00, 0.45, 0.06, "bell"),
            (648.00, 0.55, 0.05, "bell"),
        ],
    },
    "🛏️": {
        "label": "Bedtime / Lullaby",
        "rtttl": "bed:d=4,o=5,b=120:e6,c6,a,2g",
        "notes": [
            (1046.5, 0.25, 0.05, "sine"),
            (880.00, 0.25, 0.05, "sine"),
            (659.25, 0.28, 0.05, "sine"),
            (523.25, 0.50, 0.05, "sine"),
        ],
    },
    "🌅": {
        "label": "Sunrise / Wake Up",
        "rtttl": "sunrise:d=8,o=5,b=160:c,e,g,b,c6,e6,4g6",
        "notes": [
            (523.25, 0.14, 0.03, "bell"),
            (659.25, 0.14, 0.03, "bell"),
            (783.99, 0.14, 0.03, "bell"),
            (987.77, 0.14, 0.03, "bell"),
            (1046.5, 0.20, 0.03, "bell"),
            (1318.5, 0.45, 0.05, "bell"),
        ],
    },
    "🧹": {
        "label": "Chores / Laundry",
        "rtttl": "chores:d=8,o=5,b=180:c,d,e,g,a,4c6",
        "notes": [
            (523.25, 0.12, 0.03, "triangle"),
            (587.33, 0.12, 0.03, "triangle"),
            (659.25, 0.12, 0.03, "triangle"),
            (783.99, 0.12, 0.03, "triangle"),
            (880.00, 0.15, 0.03, "triangle"),
            (1046.5, 0.35, 0.05, "bell"),
        ],
    },
    "🚨": {
        "label": "Urgent Siren",
        "rtttl": "siren:d=8,o=5,b=200:a,e6,a,e6,a,e6",
        "notes": [
            (880.0, 0.16, 0.02, "square"),
            (660.0, 0.16, 0.02, "square"),
            (880.0, 0.16, 0.02, "square"),
            (660.0, 0.16, 0.02, "square"),
            (880.0, 0.16, 0.02, "square"),
            (660.0, 0.22, 0.04, "square"),
        ],
    },
    "🎉": {
        "label": "Celebration Fanfare",
        "rtttl": "party:d=8,o=5,b=190:c,c,c,4g,e,4c6",
        "notes": [
            (523.25, 0.10, 0.03, "triangle"),
            (523.25, 0.10, 0.03, "triangle"),
            (523.25, 0.10, 0.03, "triangle"),
            (783.99, 0.25, 0.04, "triangle"),
            (659.25, 0.15, 0.03, "triangle"),
            (1046.5, 0.45, 0.05, "bell"),
        ],
    },
}


def emoji_options() -> list[dict[str, str]]:
    """The emoji choices the timer UI can render.

    Older payloads used a mapping keyed by emoji and expected a ``name`` field;
    the entries only carry a ``label``. Building the list here keeps that shape
    in one place and makes a missing field harmless.
    """
    return [
        {"emoji": em, "label": str(meta.get("label") or meta.get("name") or em)}
        for em, meta in EMOJI_SOUNDS.items()
        if isinstance(meta, dict)
    ]


# Selectable alarm songs and noises
ALARM_SOUNDS: dict[str, dict] = {
    "classic_alarm": {
        "label": "Classic Alarm",
        "description": "Rhythmic digital dual-beep alarm",
        "rtttl": "classic:d=16,o=5,b=180:a,p,a,4p,a,p,a,4p,a,p,a",
        "notes": [
            (880.0, 0.11, 0.05, "square"),
            (880.0, 0.11, 0.14, "square"),
            (880.0, 0.11, 0.05, "square"),
            (880.0, 0.11, 0.14, "square"),
            (1046.5, 0.14, 0.05, "square"),
            (1046.5, 0.22, 0.05, "square"),
        ],
    },
    "egg_timer": {
        "label": "Egg Timer Ring",
        "description": "Crisp mechanical kitchen egg-timer bell",
        "rtttl": EMOJI_SOUNDS["🥚"]["rtttl"],
        "notes": EMOJI_SOUNDS["🥚"]["notes"],
    },
    "gentle_chime": {
        "label": "Gentle Chime",
        "description": "Soft harmonic bell tones",
        "rtttl": "chime:d=4,o=5,b=140:e,a,c#6,2e6",
        "notes": [
            (659.25, 0.26, 0.04, "bell"),
            (880.00, 0.26, 0.04, "bell"),
            (1108.7, 0.26, 0.04, "bell"),
            (1318.5, 0.55, 0.05, "bell"),
        ],
    },
    "morning_melody": {
        "label": "Morning Melody",
        "description": "Uplifting wake-up arpeggio song",
        "rtttl": "morning:d=8,o=5,b=160:c,d,e,g,e,g,c6,4e6",
        "notes": [
            (523.25, 0.15, 0.03, "bell"),
            (587.33, 0.15, 0.03, "bell"),
            (659.25, 0.15, 0.03, "bell"),
            (783.99, 0.18, 0.04, "bell"),
            (659.25, 0.15, 0.03, "bell"),
            (783.99, 0.18, 0.04, "bell"),
            (1046.5, 0.25, 0.04, "bell"),
            (1318.5, 0.48, 0.05, "bell"),
        ],
    },
    "retro_arcade": {
        "label": "Retro Arcade",
        "description": "8-bit chiptune victory song",
        "rtttl": "arcade:d=16,o=5,b=200:c,e,g,c6,e6,g6,4c7",
        "notes": [
            (523.25, 0.09, 0.02, "square"),
            (659.25, 0.09, 0.02, "square"),
            (783.99, 0.09, 0.02, "square"),
            (1046.5, 0.09, 0.02, "square"),
            (1318.5, 0.12, 0.03, "square"),
            (1568.0, 0.35, 0.05, "square"),
        ],
    },
    "zen_bowl": {
        "label": "Zen Singing Bowl",
        "description": "Warm resonant singing bowl",
        "rtttl": "zen:d=2,o=5,b=100:a4,e",
        "notes": [
            (432.0, 0.55, 0.06, "bell"),
            (648.0, 0.65, 0.05, "bell"),
        ],
    },
    "urgent_siren": {
        "label": "Urgent Siren",
        "description": "Alternating high-low klaxon alert",
        "rtttl": EMOJI_SOUNDS["🚨"]["rtttl"],
        "notes": EMOJI_SOUNDS["🚨"]["notes"],
    },
    "rooster": {
        "label": "Sunrise Fanfare",
        "description": "Bright morning bugle call",
        "rtttl": "bugle:d=8,o=5,b=180:g,c6,e6,g6,e6,4g6",
        "notes": [
            (392.00, 0.12, 0.03, "triangle"),
            (523.25, 0.12, 0.03, "triangle"),
            (659.25, 0.12, 0.03, "triangle"),
            (783.99, 0.25, 0.04, "triangle"),
            (659.25, 0.12, 0.03, "triangle"),
            (783.99, 0.45, 0.05, "triangle"),
        ],
    },
    "emoji_sound": {
        "label": "Emoji Special Sound",
        "description": "Matches the timer's emoji automatically",
        "rtttl": EMOJI_SOUNDS["🔔"]["rtttl"],
        "notes": EMOJI_SOUNDS["🔔"]["notes"],
    },
    "tts_only": {
        "label": "Spoken TTS Only",
        "description": "Spoken announcement without a preceding chime",
        "rtttl": "tts:d=4,o=5,b=160:e,a",
        "notes": [],
    },
}


def extract_emoji(text: str | None, explicit_emoji: str | None = None) -> str | None:
    """Return explicit_emoji if given, else the first known emoji in text."""
    if explicit_emoji and explicit_emoji.strip():
        return explicit_emoji.strip()
    if not text:
        return None
    for em in EMOJI_SOUNDS:
        if em in text:
            return em
    return None


def resolve_sound_spec(sound: str | None = None, emoji: str | None = None) -> dict:
    """Resolve the note pattern and RTTTL string for (sound, emoji)."""
    if emoji and emoji in EMOJI_SOUNDS and (not sound or sound == "emoji_sound"):
        return EMOJI_SOUNDS[emoji]
    if sound and sound in ALARM_SOUNDS:
        if sound == "emoji_sound" and emoji and emoji in EMOJI_SOUNDS:
            return EMOJI_SOUNDS[emoji]
        return ALARM_SOUNDS[sound]
    if emoji and emoji in EMOJI_SOUNDS:
        return EMOJI_SOUNDS[emoji]
    return ALARM_SOUNDS["classic_alarm"]


def get_rtttl_for_timer(sound: str | None = None, emoji: str | None = None) -> str:
    spec = resolve_sound_spec(sound, emoji)
    return str(spec.get("rtttl") or ALARM_SOUNDS["classic_alarm"]["rtttl"])


def synthesize_alarm_wav(
    sound: str | None = None,
    emoji: str | None = None,
    sample_rate: int = 24000,
) -> bytes:
    """Synthesize a 16-bit mono PCM WAV buffer for the given alarm sound or emoji."""
    spec = resolve_sound_spec(sound, emoji)
    notes = spec.get("notes") or ALARM_SOUNDS["classic_alarm"]["notes"]
    samples: list[int] = []

    for freq, dur, gap, wave_type in notes:
        n_samples = max(1, int(dur * sample_rate))
        attack = max(1, int(0.012 * sample_rate))
        for i in range(n_samples):
            t = i / sample_rate
            phase = 2.0 * math.pi * freq * t
            if wave_type == "square":
                raw = 0.65 * (1.0 if math.sin(phase) >= 0 else -1.0)
            elif wave_type == "triangle":
                raw = 0.85 * (2.0 / math.pi) * math.asin(math.sin(phase))
            elif wave_type == "bell":
                # Fundamental + 2nd and 3rd harmonics with exponential bell decay
                decay = math.exp(-3.5 * (i / n_samples))
                raw = (
                    0.65 * math.sin(phase)
                    + 0.25 * math.sin(2.0 * phase) * decay
                    + 0.10 * math.sin(3.0 * phase) * (decay * decay)
                )
            else:
                raw = math.sin(phase)

            env = i / attack if i < attack else math.exp(-2.8 * ((i - attack) / max(1, n_samples - attack)))
            val = max(-1.0, min(1.0, raw * env * 0.45))
            samples.append(int(val * 32767))

        gap_samples = max(0, int(gap * sample_rate))
        samples.extend([0] * gap_samples)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def _read_pcm16_mono(wav_bytes: bytes, target_rate: int = 24000) -> list[int]:
    """Read arbitrary WAV bytes into 16-bit mono PCM samples at target_rate."""
    try:
        import numpy as np
        import soundfile as sf

        data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        if sr != target_rate and len(mono) > 1:
            duration = len(mono) / sr
            new_len = max(1, int(duration * target_rate))
            mono = np.interp(
                np.linspace(0, len(mono) - 1, new_len),
                np.arange(len(mono)),
                mono,
            )
        clipped = np.clip(mono, -1.0, 1.0)
        return [int(x * 32767) for x in clipped]
    except Exception:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
            sw = wf.getsampwidth()
            ch = wf.getnchannels()
            if sw == 2:
                count = len(raw) // 2
                vals = list(struct.unpack(f"<{count}h", raw[: count * 2]))
                if ch > 1:
                    vals = vals[::ch]
                return vals
    return []


def combine_wav_bytes(first_wav: bytes, second_wav: bytes, pause_sec: float = 0.2, sample_rate: int = 24000) -> bytes:
    """Splice two WAV buffers together with a brief silence between them."""
    if not first_wav:
        return second_wav
    if not second_wav:
        return first_wav
    try:
        s1 = _read_pcm16_mono(first_wav, sample_rate)
        s2 = _read_pcm16_mono(second_wav, sample_rate)
        if not s1:
            return second_wav
        if not s2:
            return first_wav
        silence = [0] * int(pause_sec * sample_rate)
        combined = s1 + silence + s2
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<{len(combined)}h", *combined))
        return buf.getvalue()
    except Exception as e:
        log.warning(f"[timer] failed to splice WAV buffers, using second_wav: {e}")
        return second_wav


def normalize_target_devices(
    target_device: str | None = None,
    target_devices: list[str] | None = None,
) -> list[str]:
    """Normalize single and multi-device target fields into a deduplicated list."""
    out: list[str] = []
    seen: set[str] = set()
    raw_items: list[str] = []
    if target_devices:
        for item in target_devices:
            if isinstance(item, str):
                raw_items.extend(part.strip() for part in item.split(","))
    if target_device and isinstance(target_device, str):
        raw_items.extend(part.strip() for part in target_device.split(","))
    for item in raw_items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _parse_duration(text: str | None) -> timedelta | None:
    """"10m", "1h30m", "1 hour 20 minutes", "90 sec" -> a timedelta; else None.

    Every part counts: reading only the first turned "1h30m" into one hour.
    A bare number is minutes, which is what people mean by "timer 10".
    """
    if not text or not text.strip():
        return None
    stripped = text.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", stripped):
        return timedelta(minutes=float(stripped))
    parts = _DURATION_PART.findall(stripped)
    if not parts or re.search(r"\d\s*(am|pm)\b|:\d", stripped, re.I):
        return None
    total = timedelta()
    for value, unit in parts:
        n = float(value)
        u = unit[0].lower()
        total += timedelta(hours=n) if u == "h" else timedelta(minutes=n) if u == "m" else timedelta(seconds=n)
    return total if total > timedelta() else None


# --- Wall-clock times: the next occurrence on the person's own clock -----------
#
# "Set an alarm for 10:10" means the NEXT 10:10 on the speaker's wall clock,
# not the next one on the server's date. The old dateparser path anchored the
# date from the container's (UTC) clock, so at 22:06 local - 05:06 UTC already
# the next day - "10:10 PM" landed on the following night. The rules below
# (pinned by tests/test_timer.py) fix that:
#
# * A bare time ("10:10") is ambiguous between AM and PM: both of today's
#   occurrences and tomorrow's are considered and the EARLIEST strictly-future
#   one wins. 22:06 -> 22:10 the same night; 09:30 -> 10:10 AM the same
#   morning; 23:30 -> 10:10 AM the next day (11h40m away, not +24h).
# * A meridiem or period word pins that occurrence: "10:10 PM", "10:10 p.m.",
#   "10:10 this evening", "10:10 tonight" -> the PM occurrence, today if it is
#   still in the future, else tomorrow. "tonight"/"this evening" never mean
#   today's morning or noon. "10:10 AM", "10:10 in the morning", "10:10 this
#   morning" -> the AM occurrence, same rule.
# * "10:10 tomorrow night"/"tomorrow evening" -> tomorrow's PM occurrence, not
#   today's. A bare time with "tomorrow" and no period word ("10:10 tomorrow")
#   takes the earliest occurrence on tomorrow's date - the AM one.
# * A 24-hour time ("17:30") is unambiguous: that occurrence, today if still
#   in the future, else tomorrow.
# * Ambiguous local times (the repeated hour when DST ends) take the first
#   occurrence (fold=0); a wall time that does not exist (the skipped hour
#   when DST starts) resolves through zoneinfo's fold=0 mapping, so the
#   instant is one hour later on the clock. Either way the result is a real
#   instant, and "tomorrow" rolls keep the wall clock (22:10 stays 22:10).
# * Strings that name a calendar date ("December 25", "next friday", full ISO
#   dates) are left to dateparser, anchored to the person's local now
#   (RELATIVE_BASE) so the date comes from their today, not the server's.


#: Tokens that name a calendar date or day; their presence means the string is
#: dateparser's job, not the clock-time rules above.
_CALENDAR_TOKEN_RE = re.compile(
    r"\b("
    r"january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
    r"|mon|tues|wed|thur|thurs|fri|sat|sun"
    r"|next|last|yesterday|this\s+(?:week|month|year|weekend)"
    r"|\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}(?:st|nd|rd|th)\b"
    r"|\b\d{4}\b"
    r")\b",
    re.I,
)

# The trailing lookahead (not \b) lets a meridiem written with dots ("10:10
# p.m.") match: \b never fires after a final "." at the end of the string.
_CLOCK_RE = re.compile(
    r"\b(\d{1,2})(?::(\d{1,2})(?::(\d{1,2}))?)?\s*(a\.m\.|p\.m\.|am|pm|noon|midnight)?(?![a-z])",
    re.I,
)


def _resolve_timer_zone(req: TimerRequest) -> tuple[object, str]:
    """``(zone, source)`` the request's wall-clock times mean.

    Order (documented; tests/test_timer.py pins it):

    1. The request's ``user_context.timezone`` - an IANA zone the Gateway
       propagated for this person (agent_loop.py) - when it is valid.
    2. The household zone (services/common/household_tz.py: Identity global
       setting > ``TZ`` in .env > home location).
    3. Only then the server's own local zone, logged, so a box with no zone
       configured anywhere still sets timers on its own wall clock instead of
       failing (the household_tz module itself deliberately has no default).
    """
    wanted = str(getattr(req.user_context, "timezone", None) or "").strip()
    if wanted:
        if household_tz.valid_zone(wanted):
            return ZoneInfo(wanted), "request timezone"
        log.warning(
            "[timer] user_context.timezone %r is not a valid IANA time zone; using the household zone",
            wanted,
        )
    try:
        return household_tz.zoneinfo(), "household"
    except household_tz.HouseholdTimeZoneError as exc:
        log.warning("[timer] no household time zone (%s); using the server's local zone", exc)
        return datetime.now().astimezone().tzinfo, "server local"


def _parse_wall_time(time_str: str, now: datetime, zone) -> datetime | None:
    """The next occurrence of a wall-clock ``time_str`` in ``zone``, or None.

    ``now`` is an aware UTC instant; the result is aware (in ``zone``). None
    means "not a clock-time expression" (a full date, a day name, ...): the
    caller falls back to dateparser for those. The AM/PM, period-word and
    tomorrow rules are documented above :func:`_parse_wall_time`'s section.
    """
    text = (time_str or "").strip().lower()
    if not text:
        return None
    text = re.sub(r"\ba\.m\.?", "am", text)
    text = re.sub(r"\bp\.m\.?", "pm", text)
    text = re.sub(r"^at\s+", "", text).strip()
    if not text or _CALENDAR_TOKEN_RE.search(text):
        return None

    words = set(re.findall(r"[a-z]+", text))
    day_offset = 1 if "tomorrow" in words else 0

    period: str | None = None
    if words & {"tonight", "evening", "night", "afternoon"}:
        period = "pm"
    elif "morning" in words:
        period = "am"
    elif "noon" in words:
        period = "noon"
    elif "midnight" in words:
        period = "midnight"

    hour = minute = second = 0
    meridiem: str | None = None
    m = _CLOCK_RE.search(text)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        second = int(m.group(3) or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
            return None
        suffix = (m.group(4) or "").replace(".", "")
        if suffix in ("am", "pm"):
            meridiem = suffix
        elif suffix == "noon":
            meridiem, hour, minute = "noon", 12, 0
        elif suffix == "midnight":
            meridiem, hour, minute = "midnight", 0, 0
    elif period in ("noon", "midnight"):
        meridiem, hour, minute = period, (12 if period == "noon" else 0), 0
    else:
        return None  # no time in the string at all

    effective = meridiem or period
    local_now = now.astimezone(zone)
    base_date = (local_now + timedelta(days=day_offset)).date()

    def _at(day, h: int, mi: int, s: int) -> datetime:
        return datetime(day.year, day.month, day.day, h, mi, s, tzinfo=zone, fold=0)

    if effective is None and hour <= 12:
        # Ambiguous bare time: the earliest strictly-future of today's AM and
        # PM occurrences, then tomorrow's. (hour 12: 12 AM = 00:xx, 12 PM = 12.)
        for day in (0, 1):
            d = base_date + timedelta(days=day)
            for h in (hour % 12, hour % 12 + 12):
                candidate = _at(d, h, minute, second)
                if candidate > now:
                    return candidate
                # DST end: when the first pass of a repeated hour has gone,
                # the second pass (fold=1) is still ahead.
                second_pass = candidate.replace(fold=1)
                if second_pass > now:
                    return second_pass
        return _at(base_date + timedelta(days=1), hour % 12 + 12, minute, second)

    if effective == "am":
        h24 = hour % 12
    elif effective == "pm":
        h24 = hour % 12 + 12
    else:
        h24 = hour  # noon/midnight, or an unambiguous 24-hour time
    candidate = _at(base_date, h24, minute, second)
    if candidate <= now:
        # DST end: the wall time may occur twice today; when the first pass
        # (fold=0) has gone but the second (fold=1) has not, take it.
        second_pass = candidate.replace(fold=1)
        if second_pass > now:
            return second_pass
        # Pinned day or meridiem that has passed: the same wall-clock time on
        # the next day (wall clock preserved across the roll, DST included).
        candidate += timedelta(days=1)
    return candidate


def _parse_time_str(time_str: str, now: datetime, zone) -> datetime | None:
    """``time_str`` -> the chosen instant in UTC, or None when unparseable.

    Wall-clock expressions are resolved against the person's local clock by
    :func:`_parse_wall_time`; everything else (full dates, day names,
    "tomorrow at 9" when the clock rules did not claim it) goes to dateparser,
    anchored to the person's local now via RELATIVE_BASE so the date comes
    from their today rather than the server's UTC date.
    """
    parsed = _parse_wall_time(time_str, now, zone)
    if parsed is not None:
        return parsed.astimezone(UTC)
    settings: dict = {
        "PREFER_DATES_FROM": "future",
        # Anchor relative words ("tomorrow at 9", "next friday") to the
        # person's today, not the server's date (the 22:06-local bug).
        "RELATIVE_BASE": now.astimezone(zone).replace(tzinfo=None),
    }
    if isinstance(zone, ZoneInfo):
        settings["TIMEZONE"] = zone.key
        settings["RETURN_AS_TIMEZONE_AWARE"] = True
    dt = dateparser.parse(time_str, settings=settings)
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    expires_at = dt.astimezone(UTC)
    if expires_at <= now:
        # An explicit past date rolls to the next day (previous behaviour).
        expires_at += timedelta(days=1)
    return expires_at


def timer_link(stored: str) -> dict:
    """Where a finished timer's notice opens.

    A reminder made from a note (or a place) opens what it was made from; any
    other timer opens Family > Announce, where timers are. A stored address no page
    reads any more (an old ``/communication``) falls back to Announce rather
    than losing the notice.
    """
    from services.common import notify

    if stored != "/family?tab=announce":
        try:
            return notify.link_from_href(stored)
        except notify.LinkError:
            log.warning("[timer] stored link %r is not a page any more; opening Announce", stored)
    return notify.link("family", tab="announce")


async def alarm_settings_for(user: str) -> dict:
    """The person's alarm settings from Identity (default snooze, default music source).

    Best-effort: {} when Identity cannot be reached or the person has no settings
    yet; callers apply the shared defaults (services/common/alarm.py) and log the
    resolution path, per the no-silent-fallbacks rule.
    """
    import aiohttp

    from services.common.http import get_client
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    try:
        async with get_client().get(
            f"{IDENTITY_SVC_URL.rstrip('/')}/api/internal/alarm/settings",
            params={"username": user},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=3),
        ) as resp:
            if resp.status == 200:
                data = await resp.json(content_type=None) or {}
                settings = data.get("settings")
                if isinstance(settings, dict):
                    log.debug("[timer] alarm settings for %s resolved from Identity", user)
                    return settings
            else:
                log.info("[timer] Identity answered %s for alarm settings of %s", resp.status, user)
    except Exception as e:
        log.info("[timer] no alarm settings for %s: %s: %s", user, type(e).__name__, e)
    return {}


async def snooze_minutes_for(user: str, timer_data: dict) -> int:
    """The snooze duration an alarm's Snooze uses: the alarm's override, else the
    person's configured default (Identity), else the product default (9 min)."""
    override = timer_data.get("snooze_minutes")
    if override is not None:
        try:
            return validate_snooze_minutes(override)
        except ValueError:
            log.warning("[timer] alarm %s has an invalid snooze_minutes %r; using the default",
                        timer_data.get("id"), override)
    settings = await alarm_settings_for(user)
    configured = settings.get("default_snooze_minutes")
    if configured is not None:
        try:
            return validate_snooze_minutes(configured)
        except ValueError:
            log.warning("[timer] invalid default_snooze_minutes %r in alarm settings; using %s",
                        configured, SNOOZE_DEFAULT_MINUTES)
    return SNOOZE_DEFAULT_MINUTES


async def _resolve_timer_audience(timer_data: dict, caller: str) -> list[str]:
    """The people a timer notification/sync goes to.

    A service keeps its own bus timers under a bucket such as ``__health__``
    (services/health/coaching.py). That is nobody's phone: it gets no notice.
    """
    return [m for m in await _timer_members(timer_data, caller) if not m.startswith("__")]


async def _timer_members(timer_data: dict, caller: str) -> list[str]:
    from services.common import notify

    scope = timer_data.get("scope")
    target_user = timer_data.get("target_user")
    creator = timer_data.get("created_by")
    owner = timer_data.get("user_id")

    if scope == "household":
        # A household alarm/reminder is set up by an admin: every member gets it.
        recipients = await notify.family()
        for candidate in (owner, creator, caller):
            if candidate and candidate != HOUSEHOLD_BUCKET and candidate not in recipients:
                recipients.append(candidate)
        return [m for m in recipients if m and m != HOUSEHOLD_BUCKET]

    if target_user and target_user != caller:
        # An alarm/reminder set for another member: target_user + caller + creator
        recipients = [m for m in (target_user, caller, creator) if m and m != HOUSEHOLD_BUCKET]
        return recipients

    # Personal timer: caller only
    return [caller] if caller and caller != HOUSEHOLD_BUCKET else []


async def notify_timer_done(user: str, timer_data: dict) -> bool:
    """Put "<title> is done" on the person's phone (category ``timers``).

    When ``scope == 'household'`` (set up by an admin as a family reminder or
    household alarm), notifies every member of the household. Its buttons are
    gateway push callbacks (services/gateway/push_callbacks.py) that act as the
    person: Stop, Snooze (the person's configured default snooze duration) and
    +1 min. A rich alarm (``alarm_content``) carries its sequence and content
    labels through the buttons and the phone ring payload.
    """
    from services.common import notify

    title = str(timer_data.get("title") or "Timer").strip() or "Timer"
    raw_type = timer_data.get("type")
    kind = "alarm" if raw_type == "alarm" else ("reminder" if raw_type == "reminder" else "timer")
    timer_id = timer_data.get("id")
    emoji = timer_data.get("emoji")
    sound = timer_data.get("sound")
    scope = timer_data.get("scope")
    target_devices = timer_data.get("target_devices")
    target_user = timer_data.get("target_user")
    alarm_content = timer_data.get("alarm_content") or None

    # occurrence: the ISO-8601 UTC expires_at that this ring was scheduled for
    occurrence = timer_data.get("expires_at")

    again: dict = {
        "title": title,
        "type": "alarm" if kind == "alarm" else "timer",
        "target_device": timer_data.get("target_device"),
    }
    if target_user:
        again["target_user"] = target_user
    if target_devices:
        again["target_devices"] = target_devices
    if emoji:
        again["emoji"] = emoji
    if sound:
        again["sound"] = sound
    if timer_data.get("esphome_script"):
        again["esphome_script"] = timer_data.get("esphome_script")
    if scope == "household":
        again["scope"] = "household"
    if alarm_content:
        # A snooze resumes the full alarm experience, not just a beep.
        again["alarm_content"] = alarm_content
    if timer_data.get("snooze_minutes") is not None:
        again["snooze_minutes"] = timer_data.get("snooze_minutes")
    if timer_id:
        # The snooze ends this ring on every device (handle_timer: again_of), and on
        # the voice satellite that rang it, before the new timer counts down.
        again["again_of"] = timer_id
        if occurrence:
            again["occurrence"] = occurrence
    # A reminder made from a note opens that note; a snooze keeps the link.
    # Otherwise a tap opens the Family page's Announcements tab, where timers
    # and alarms are listed. It used to default to `/communication`, which
    # redirects to the Chat tab - so tapping a finished timer opened a
    # conversation about nothing.
    default_link = "/family?tab=announce"
    link = app_link(timer_data.get("url")) or default_link
    if link != default_link:
        again["url"] = link
    target = timer_link(link)

    extra_data: dict = {}
    if emoji:
        extra_data["emoji"] = emoji
    if sound:
        extra_data["sound"] = sound
    if scope == "household":
        extra_data["scope"] = "household"
    if target_user:
        extra_data["target_user"] = target_user
    if kind == "alarm" or (
        target_devices
        and any(d in ("phone", "mobile", "apk") or str(d).startswith("phone:") for d in target_devices)
    ):
        extra_data["ring_phone"] = True
    if alarm_content:
        # The phone rings with the configured experience: content sequence + labels
        # (PushNotice -> ChatNotify.ringAlarm -> KioskAlarmPlayer speaks/plays them).
        extra_data["alarm_content"] = alarm_content
        extra_data["alarm_labels"] = content_labels(alarm_content)

    # Contract fields: occurrence and snooze_minutes (resolved)
    extra_data["timer_id"] = timer_id
    extra_data["occurrence"] = occurrence
    snooze_min = await snooze_minutes_for(user, timer_data)
    extra_data["snooze_minutes"] = snooze_min
    # recurrence: whether this alarm repeats (Stop with recurring=true must
    # keep it scheduled; phone uses this to decide delete vs stop-ring).
    extra_data["recurrence"] = timer_data.get("recurrence") or None

    display_prefix = f"{emoji} " if emoji and not title.startswith(str(emoji)) else ""
    notice_title = f"{display_prefix}{kind.title()}: {title}"
    notice_body = f"{title} is done" if kind == "timer" else title
    priority = 5 if kind == "alarm" else 4
    # The Snooze button names the duration it will actually use: the alarm's
    # override, else the person's configured default (Identity alarm settings).
    snooze_label = f"Snooze {snooze_min} min"

    expires_at = timer_data.get("expires_at")

    def notice_for(member: str, once: str):
        """The same notice for every recipient, so the branches cannot drift."""
        return notify.notice(
            member, "timers", notice_title, notice_body,
            link=target, kind="alarm" if kind == "alarm" else "timer",
            priority=priority, tag=f"timer:{timer_id}",
            data=extra_data or None,
            actions=[
                # A recurring alarm stays scheduled: Stop only clears this ring.
                # Include occurrence so the Stop knows which ring to silence.
                notify.callback_action("Stop", "timer_stop", {"id": timer_id, "occurrence": occurrence} if timer_id else {}),
                notify.callback_action(snooze_label, "timer_snooze", again),
                notify.callback_action("+1 min", "timer_add_minute", again),
            ],
            # One notice per firing, however often the scheduler retries it.
            once=once,
        )

    recipients = await _resolve_timer_audience(timer_data, user)

    seen: set[str] = set()
    sent_any = False
    for member in recipients:
        if member in seen:
            continue
        seen.add(member)
        ok = await notify.send(notice_for(member, f"timer:{timer_id}:{expires_at}:{member}"))
        sent_any = sent_any or ok
    return sent_any


#: The data-only signal kind that keeps a device's local timer schedule in
#: step with the server (docs/PUSH.md). An app too old to know the kind shows
#: the signal as a quiet "Timer updated" notice and ignores it.
TIMER_SYNC_KIND = "timer_sync"


def _timer_sync_record(t: dict, *, status: str, version: int, snooze_minutes: int | None) -> dict:
    """One timer change as a compact record a device can act on offline.

    Only what a device needs to ring, reschedule or cancel locally - no user
    ids, no hub credentials, nothing beyond a satellite's entity name.
    ``status`` is ``active``, ``paused`` or ``cancelled``; ``version`` is a
    per-owner monotonic number, so a device can ignore a signal that arrives
    out of order after a reconnect. ``expires_at`` is always UTC: a clock-time
    timer ("3pm") was resolved to an instant when it was created, so a device
    in any timezone arms the same moment.
    """
    # rings_phone: true for type alarm, or when a target device is a phone
    timer_type = str(t.get("type") or "timer").lower()
    target_devices = t.get("target_devices") or []
    rings_phone = (timer_type == "alarm") or any(
        str(d).lower() in ("phone", "mobile", "apk") or str(d).lower().startswith("phone:")
        for d in target_devices
    )

    return {
        "timer_id": str(t.get("id") or ""),
        "type": timer_type,
        "title": str(t.get("title") or ""),
        "expires_at": str(t.get("expires_at") or ""),
        "duration_sec": int(t.get("duration_sec") or 0),
        "recurrence": t.get("recurrence") or None,
        "sound": t.get("sound") or None,
        "emoji": t.get("emoji") or None,
        "target_device": t.get("target_device") or None,
        "target_devices": [str(d) for d in target_devices],
        "satellite": t.get("satellite") or None,
        "scope": str(t.get("scope") or "user"),
        "status": status,
        "version": version,
        "snooze_minutes": snooze_minutes,
        "rings_phone": rings_phone,
    }


def _timer_sync_body(record: dict) -> str:
    """The signal's body: an app too old to know the kind shows this notice,
    so it has to read well on its own."""
    title = record.get("title") or "Timer"
    status = record.get("status")
    if status == "cancelled":
        return f"'{title}' was cancelled or stopped."
    if status == "paused":
        return f"'{title}' is paused."
    return f"'{title}' is set and saved on your devices."


async def _timer_sync_version(r, owner: str) -> int:
    """A monotonic version for one owner's timer changes.

    Redis keeps the counter; when it cannot, a wall-clock millisecond stamp
    still orders changes made milliseconds apart, and a device that already
    knows a ``timer_id`` ignores anything older.
    """
    try:
        return int(await r.incr(f"timer_sync:ver:{owner}"))
    except Exception:
        return int(datetime.now(UTC).timestamp() * 1000)


async def _sync_timer(r, t: dict, *, status: str) -> None:
    """Tell the timer's devices about a change, so they can keep a local
    schedule: a data-only ``timer_sync`` signal carrying one compact record.

    A phone or kiosk that receives it persists the record and arms, moves or
    cancels its local alarm, so an alarm set by voice still rings when the hub
    or the network is down. A household timer goes to every member - the same
    audience its firing notice uses - and a personal timer to its owner.
    Never raises: a missed signal is logged, and a device re-reads its timer
    list on wake and on reconnect, so one lost signal self-heals.
    """
    from services.common import notify

    try:
        owner = str(t.get("user_id") or "").strip()
        version = await _timer_sync_version(r, owner or HOUSEHOLD_BUCKET)
        # Resolve snooze_minutes: alarm's override or person's default from Identity
        snooze_minutes = t.get("snooze_minutes")
        if snooze_minutes is None:
            snooze_minutes = await snooze_minutes_for(owner, t)
        record = _timer_sync_record(t, status=status, version=version, snooze_minutes=snooze_minutes)
        link = timer_link(app_link(t.get("url")) or "/family?tab=announce")

        # Use shared audience logic (same as notify_timer_done)
        recipients = await _resolve_timer_audience(t, owner)

        for member in recipients:
            await notify.send(notify.notice(
                member, "timers", "Timer updated", _timer_sync_body(record),
                link=link, kind=TIMER_SYNC_KIND, priority=2,
                tag=f"timer-sync:{record['timer_id']}", replace=True,
                data={"timer": record}, signal=True,
            ))
    except Exception as exc:
        log.warning("[timer] device sync for %r failed: %s", t.get("id"), exc)


async def get_redis():
    return redis.from_url(REDIS_URL, decode_responses=True)


# Timer ring ended signal (data-only, kind=timer_ring_ended)
TIMER_RING_ENDED_KIND = "timer_ring_ended"


async def _send_timer_ring_ended(timer_data: dict, occurrence: str) -> None:
    """Send timer_ring_ended signal to the timer's audience so all devices go quiet.

    This is a data-only signal (kind=timer_ring_ended) that tells devices to stop
    ringing for this specific occurrence. It never appears as a notification and
    does not loop back.
    """
    from services.common import notify

    timer_id = timer_data.get("id")
    if not timer_id:
        return

    try:
        owner = timer_data.get("user_id")
        recipients = await _resolve_timer_audience(timer_data, owner or "")
        for member in recipients:
            await notify.send(notify.notice(
                # The title is never shown (signal), but telemetry refuses a notice without one.
                member, "timers", "Timer ended", "",
                link=timer_link("/family?tab=announce"),
                kind=TIMER_RING_ENDED_KIND, priority=1,
                tag=f"timer-ring-ended:{timer_id}:{occurrence}",
                data={"timer_id": timer_id, "occurrence": occurrence},
                signal=True,
            ))
    except Exception as exc:
        log.warning("[timer] timer_ring_ended signal failed for %s/%s: %s", timer_id, occurrence, exc)


def _can_stop_or_snooze(timer_data: dict, caller: str, is_admin: bool) -> bool:
    """Check if the caller can stop or snooze this timer's ring.

    Owner, target person, creator, and admins can stop/snooze.
    For household alarms, all members can stop/snooze.
    """
    if is_admin:
        return True
    if timer_data.get("scope") == "household":
        return True  # Household members checked by audience resolution
    owner = timer_data.get("user_id")
    target_user = timer_data.get("target_user")
    creator = timer_data.get("created_by")
    return caller in (owner, target_user, creator)


def _is_this_ring(timer_data: dict, occurrence: str | None) -> bool:
    """Whether a stored one-off timer is the ring being stopped, not a later one it was moved to."""
    if not occurrence:
        return True
    try:
        return datetime.fromisoformat(str(timer_data.get("expires_at"))) <= datetime.fromisoformat(str(occurrence))
    except (TypeError, ValueError):
        return True


async def _find_ring(r, timer_id: str, occurrence: str | None, user_id: str, is_admin: bool) -> dict | None:
    """The timer or ring with this id: still stored, or fired within the last hour.

    A one-off timer leaves Redis when it fires, so its ring record answers for it.
    """
    for _key, stored in await _load_timers(r, user_id, is_admin):
        if stored.get("id") == timer_id:
            return stored
    return await get_ring_record(r, timer_id, occurrence) or await get_fired_satellite(r, timer_id, user_id)


async def _end_ring_everywhere(r, timer_data: dict, occurrence: str | None) -> None:
    """Tell every device of the timer's audience that this ring is over."""
    if not occurrence:
        # A notice from before rings had an occurrence: the ring that sounded last.
        ring = await get_ring_record(r, str(timer_data.get("id") or ""), None)
        occurrence = (ring or {}).get("occurrence")
    if occurrence:
        await _send_timer_ring_ended(timer_data, occurrence)


async def record_ringing_timer(
    r,
    timer_data: dict,
    esphome_devices: list[str],
    media_entities: list[str] | None = None,
) -> None:
    """Record an actively ringing/flashing timer so Stop can silence its ESPHome and TV/media devices."""
    tid = timer_data.get("id")
    if not tid:
        return
    record = {
        "id": tid,
        "title": timer_data.get("title"),
        "user_id": timer_data.get("user_id"),
        "scope": timer_data.get("scope", "user"),
        "esphome_devices": esphome_devices,
        "media_entities": list(media_entities or []),
        "started_at": datetime.now(UTC).isoformat(),
    }
    with contextlib.suppress(Exception):
        await r.set(f"timer_ringing:{tid}", json.dumps(record), ex=RINGING_TTL_SECONDS)


async def room_of_ring_target(target: str, ha_url: str, ha_token: str) -> tuple[str, str | None]:
    """``(target, None)`` with a ``room_of:<person>`` target replaced by that person's area now,
    or ``(target, why)`` when the hub cannot say which room they are in (nothing is guessed)."""
    from services.execution.room_presence import RoomTargetError, resolve_room_target, room_of_target

    person = room_of_target(target)
    if person is None:
        return target, None
    try:
        p = await resolve_room_target(person, ha_url, ha_token)
    except RoomTargetError as e:
        return target, str(e)
    return p.area_id or p.room or "", None


def ring_entities(idx, target: str, index_error: str | None = None) -> tuple[list[str], str | None]:
    """The entities a timer target rings, and why there are none when there are none.

    With the hub's capability index a target is an entity that can play sound,
    an area (by name or alias: every device there that can play sound) or a
    bare object id ("den_speaker") of such an entity. A plain Home Assistant
    (``idx`` None) keeps the old rule, a media_player of that name. When the
    index failed (``index_error``) nothing is guessed.
    """
    from services.execution import ha_client

    if index_error:
        return [], f"the hub's capability index failed ({index_error}); not guessing which device {target!r} is"
    if idx is None:
        return [ha_client.sanitize_entity_id("media_player", target)], None
    if target in idx:
        if idx.is_media_target(target):
            return [target], None
        return [], f"{target} cannot play sound (the hub's capability index)"
    area_id = idx.area_id_for(target)
    if area_id is not None:
        found = idx.media_targets(area_id)
        return found, None if found else f"nothing in {idx.area_name(area_id)} can play sound"
    slug = target.strip().lower().replace(" ", "_")
    by_object_id = [e for e in idx.media_targets() if e.split(".", 1)[-1] == slug]
    if by_object_id:
        return by_object_id[:1], None
    return [], f"{target!r} is neither a device that can play sound nor an area on the hub"


async def stop_ringing_devices(
    r,
    *,
    timer_id: str | None = None,
    user_id: str | None = None,
    device_name: str | None = None,
    ha_url: str | None = None,
    ha_token: str | None = None,
) -> list[str]:
    """Stop any active ESPHome screen flash / alarm AND any ringing TV / HA media_player."""
    # The caller's hub login, else the hub's (never the raw HA_URL env: the retired HA host).
    from services.execution import esphome_client, hardware_router
    from services.execution.announce_handlers import stop_tv_or_media_alert

    eff_ha_url, eff_ha_token = hardware_router.hub_pair({"ha_url": ha_url, "ha_token": ha_token})

    # Whether the named device is a speaker/TV (or a room of them) is the hub's index's answer;
    # a plain HA (no index, logged) goes by the media_player domain. An index failure raises.
    named_media: list[str] = []
    if device_name:
        idx = None
        if eff_ha_url and eff_ha_token:
            from services.execution.capability_index import routing_index

            idx = await routing_index(eff_ha_url, eff_ha_token, "stopping a ringing timer")
        if idx is not None:
            area_id = idx.area_id_for(device_name) if device_name not in idx else None
            named_media = (idx.media_targets(area_id) if area_id is not None
                           else [device_name] if idx.is_media_target(device_name) else [])
        elif device_name.startswith("media_player."):
            named_media = [device_name]

    stopped_devices: list[str] = []
    try:
        keys = await r.keys("timer_ringing:*")
    except Exception:
        keys = []

    for raw_k in keys:
        key = raw_k.decode() if isinstance(raw_k, bytes) else raw_k
        raw = await r.get(key)
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if timer_id and rec.get("id") != timer_id:
            continue
        if (
            user_id
            and not timer_id
            and rec.get("scope") != "household"
            and rec.get("user_id") != user_id
        ):
            continue
        devs = list(rec.get("esphome_devices") or [])
        media_ents = list(rec.get("media_entities") or [])
        if device_name:
            if named_media:
                media_ents.extend(e for e in named_media if e not in media_ents)
            elif device_name not in devs:
                devs.append(device_name)
        for dev in devs:
            with contextlib.suppress(Exception):
                await esphome_client.stop_device_alert(dev)
                stopped_devices.append(dev)
        for ment in media_ents:
            if eff_ha_url and eff_ha_token:
                with contextlib.suppress(Exception):
                    await stop_tv_or_media_alert(eff_ha_url, eff_ha_token, ment)
                    if ment not in stopped_devices:
                        stopped_devices.append(ment)
        with contextlib.suppress(Exception):
            await r.delete(key)

    if device_name and device_name not in stopped_devices:
        if named_media and eff_ha_url and eff_ha_token:
            for ment in named_media:
                if ment in stopped_devices:
                    continue
                with contextlib.suppress(Exception):
                    await stop_tv_or_media_alert(eff_ha_url, eff_ha_token, ment)
                    stopped_devices.append(ment)
        else:
            with contextlib.suppress(Exception):
                await esphome_client.stop_device_alert(device_name)
                stopped_devices.append(device_name)

    return stopped_devices


async def handle_timer(req: TimerRequest) -> ExecutionResult:
    action = req.action
    log.info(f"[timer] Action: {action}")

    r = await get_redis()
    spoken_to = satellite_timers.valid_satellite(req.user_context.voice_satellite)

    try:
        if action == "add":
            raw_scope = (req.scope or "").strip().lower()
            is_household = raw_scope in ("household", "family")
            if is_household and not req.user_context.is_admin:
                return ExecutionResult(
                    status="FAILURE",
                    message="Only an admin can set household timers or reminders.",
                    service="timer_add",
                )

            # A timer "for" another member (a parent's alarm on a child's phone): only
            # parents/guardians/admins may target someone else's device. The target person
            # receives the fired notice on their own phone/topic; the creator keeps managing
            # it through their own list (created_by).
            target_user = (req.target_user or "").strip() or None
            user_id = req.user_context.user
            if target_user and target_user == HOUSEHOLD_BUCKET:
                return ExecutionResult(
                    status="FAILURE",
                    message="A timer cannot target the household bucket; use household scope instead.",
                    service="timer_add",
                )
            if target_user and target_user != user_id and not _is_parent_like(req.user_context):
                return ExecutionResult(
                    status="FAILURE",
                    message="Only a parent, guardian, or admin can set an alarm or reminder for another family member.",
                    service="timer_add",
                )
            if is_household and target_user:
                return ExecutionResult(
                    status="FAILURE",
                    message="A household timer is shared by every member; it cannot target one member.",
                    service="timer_add",
                )

            # 1. Resolve Time
            # Single timestamp convention: UTC-aware everywhere. Legacy Redis
            # entries written as naive-local are handled by the scheduler.
            now = datetime.now(UTC)
            expires_at = now

            # Wall-clock times mean the NEXT occurrence on the person's own
            # clock (see the section above _resolve_timer_zone): their zone,
            # resolved here for both the parse and the reply message.
            zone, zone_source = _resolve_timer_zone(req)
            duration = _parse_duration(req.duration_str)
            # The Communication page has one box for "10m" *or* "3pm": a value
            # that is not a duration is a clock time.
            time_str = req.time_str or (req.duration_str if req.duration_str and duration is None else None)
            if duration is not None:
                expires_at += duration
            elif time_str:
                log.info("[timer] %r resolved against the %s zone %s", time_str, zone_source, getattr(zone, "key", zone))
                parsed = _parse_time_str(time_str, now, zone)
                if parsed is not None:
                    expires_at = parsed

            if expires_at == now:
                return ExecutionResult(status="FAILURE", message="Could not determine timer duration/time.", service="timer_add")

            # 2. Calculate duration in seconds for progress display
            duration_sec = max(1, int((expires_at - now).total_seconds()))

            # 3. Normalize multi-device targets, emoji, sound, and scope
            timer_id = str(uuid.uuid4())
            devices = normalize_target_devices(req.target_device, req.target_devices)
            primary_device = req.target_device if req.target_device is not None else (devices[0] if len(devices) == 1 else (", ".join(devices) if devices else None))
            if req.title:
                title = req.title
            elif req.type == "timer" and duration is not None:
                title = _duration_name(duration_sec)
            else:
                title = req.type.title()
            emoji = extract_emoji(title, req.emoji)

            # Rich alarm content: an ordered sequence (weather/calendar/funny/chime/
            # music/tts) that loops until snoozed or stopped. Invalid content fails
            # the add loudly rather than silently dropping the person's alarm.
            alarm_content, content_err = validate_alarm_content(req.alarm_content)
            if content_err:
                return ExecutionResult(status="FAILURE", message=content_err, service="timer_add")
            snooze_minutes = None
            if req.snooze_minutes is not None:
                try:
                    snooze_minutes = validate_snooze_minutes(req.snooze_minutes)
                except ValueError as e:
                    return ExecutionResult(status="FAILURE", message=str(e), service="timer_add")

            timer_obj: dict = {
                "id": timer_id,
                "user_id": user_id,
                "type": req.type,
                "title": title,
                "expires_at": expires_at.isoformat(),
                "active": True,
                "recurrence": req.recurrence,
                "target_device": primary_device,
                "duration_sec": duration_sec,
            }
            if devices:
                timer_obj["target_devices"] = devices
            if is_household:
                timer_obj["scope"] = "household"
                timer_obj["created_by"] = user_id
            else:
                timer_obj["scope"] = "user"
            if target_user:
                # Whose device/phone this alarm is for; also marks the creator as the manager.
                timer_obj["target_user"] = target_user
                timer_obj["created_by"] = user_id
            if emoji:
                timer_obj["emoji"] = emoji
            if req.sound:
                timer_obj["sound"] = req.sound
            if req.tts_enabled is not None:
                timer_obj["tts_enabled"] = req.tts_enabled
            if req.esphome_script:
                timer_obj["esphome_script"] = req.esphome_script
            if req.flash_screen is not None:
                timer_obj["flash_screen"] = req.flash_screen
            if alarm_content:
                timer_obj["alarm_content"] = alarm_content
            if snooze_minutes is not None:
                timer_obj["snooze_minutes"] = snooze_minutes
            zone_key = getattr(zone, "key", None)
            if zone_key:
                # The person's zone at add time: the alarm loop reads today's
                # calendar and speaks wall-clock times in it, hours later.
                timer_obj["zone"] = zone_key

            link = app_link(req.url)
            if link:
                timer_obj["url"] = link

            # Snooze/+1 min: end the fired ring on every device, then add ONE new timer.
            snooze_key = None
            if req.again_of:
                source = await _find_ring(r, req.again_of, req.occurrence, user_id, req.user_context.is_admin)
                if source is not None and not _can_stop_or_snooze(source, user_id, req.user_context.is_admin):
                    return ExecutionResult(
                        status="FAILURE", message="You are not allowed to snooze this alarm.", service="timer_add",
                    )
                if req.occurrence:
                    # A queued retry of the same press must not make a second timer. Claimed
                    # atomically: two presses at once give one timer.
                    snooze_key = f"timer_snoozed:{req.again_of}:{_moment(req.occurrence)}"
                    if not await r.set(snooze_key, timer_id, nx=True, ex=RING_RECORD_TTL_SECONDS):
                        return ExecutionResult(
                            status="SUCCESS", message="Already snoozed.", service="timer_add",
                            detail={"timer_id": await r.get(snooze_key), "already_snoozed": True},
                        )
                if source is not None:
                    await _end_ring_everywhere(r, source, req.occurrence)
                # The Redis stop flag reaches the loop within a cycle; its devices go quiet with it.
                await alarm_loops.mark_stopped(r, req.again_of, req.occurrence)
                try:
                    await stop_ringing_devices(
                        r, timer_id=req.again_of, user_id=user_id,
                        ha_url=req.user_context.ha_url, ha_token=req.user_context.ha_token,
                    )
                except Exception as _stop_err:
                    log.debug("[timer] could not stop ringing devices for %s: %s", req.again_of, _stop_err)

            satellite = await _resolve_timer_satellite(req, primary_device)
            fired = await _take_fired_satellite(r, req.again_of, user_id) if req.again_of else None
            if fired is not None:
                # A snooze or +1 min from a phone: the old timer stops ringing on its satellite
                # and the new one counts down there, as if it had been set by voice.
                await _tell_satellite(fired, "cancelled", req)
                satellite = satellite or satellite_timers.valid_satellite(fired.get("satellite"))
            if satellite:
                timer_obj["satellite"] = satellite  # set by voice: the satellite shows and rings it

            bucket = HOUSEHOLD_BUCKET if is_household else user_id
            await r.set(f"timer:{bucket}:{timer_id}", json.dumps(timer_obj))
            await _sync_timer(r, timer_obj, status="active")

            # The reply is the person's wall clock, not the container's.
            local_expires = expires_at.astimezone(zone)
            scope_note = " (household)" if is_household else ""
            for_note = f" for {target_user}" if target_user and target_user != user_id else ""
            msg = f"Set {req.type}{scope_note} '{timer_obj['title']}'{for_note} for {local_expires.strftime('%I:%M %p')}."
            if req.type == "timer" and duration is not None and not (is_household or for_note):
                named = _duration_name(duration_sec)
                msg = f"{title[:1].upper()}{title[1:]} set." if title == named else f"Set timer '{title}' for {req.duration_str.strip()}."
            detail = {
                "timer_id": timer_id,
                "scope": timer_obj["scope"],
                "target_devices": devices,
                "expires_at": timer_obj["expires_at"],
            }
            if target_user:
                detail["target_user"] = target_user
            told = await _tell_satellite(timer_obj, "started", req)
            if told is not None:
                detail["satellite"] = told
            return ExecutionResult(status="SUCCESS", message=msg, service="timer_add", detail=detail)

        elif action == "list":
            user_id = req.user_context.user
            timers = [t for _, t in await _load_timers(r, user_id, req.user_context.is_admin, spoken_to)]

            if not timers:
                return ExecutionResult(status="SUCCESS", message="No active timers.", service="timer_list")

            def _line(t: dict) -> str:
                notes = []
                if t.get("scope") == "household":
                    notes.append("Household")
                if t.get("target_user") and t.get("target_user") != user_id:
                    notes.append(f"For {t['target_user']}")
                elif t.get("target_user"):
                    notes.append("For your device")
                suffix = (" [" + "; ".join(notes) + "]") if notes else ""
                return f"- {t.get('emoji') + ' ' if t.get('emoji') else ''}{t['title']}: {t['expires_at']}{suffix}"

            lines = [_line(t) for t in timers]
            return ExecutionResult(status="SUCCESS", message="Active Timers:\n" + "\n".join(lines), service="timer_list")

        elif action == "left":
            running = await _running_timers(r, req.user_context.user, spoken_to)
            if req.title:
                running = [(k, t) for k, t in running if req.title.lower() in str(t.get("title")).lower()]
            return ExecutionResult(status="SUCCESS", message=_time_left([t for _, t in running]), service="timer_left")

        elif action == "delete":
            # Prefer exact id match; fall back to title substring match.
            user_id = req.user_context.user
            ha_url = req.user_context.ha_url
            ha_token = req.user_context.ha_token
            deleted_count = 0
            deleted_title = ""
            if not req.id and not req.title and req.type == "timer":
                # "Cancel the timer": the one on this device, else the person's own.
                running = await _running_timers(r, user_id, spoken_to)
                if len(running) > 1:
                    names = ", ".join(str(t.get("title")) for _, t in running)
                    return ExecutionResult(
                        status="FAILURE", message=f"There are {len(running)} timers: {names}. Which one?",
                        service="timer_delete",
                    )
                if running:
                    req = req.model_copy(update={"id": running[0][1].get("id")})
            for k, t in await _load_timers(r, user_id, req.user_context.is_admin, spoken_to):
                if t.get("scope") == "household" and not req.user_context.is_admin and t.get("user_id") != user_id:
                    continue
                if not _can_manage(t, user_id, req.user_context.is_admin):
                    # An alarm someone set for you rings and can be stopped/snoozed by you,
                    # but only its creator (or an admin) may delete it.
                    continue
                if req.id:
                    if t.get("id") == req.id:
                        await r.delete(k)
                        await alarm_loops.mark_stopped(r, req.id)
                        await stop_ringing_devices(r, timer_id=req.id, user_id=user_id, ha_url=ha_url, ha_token=ha_token)
                        await _tell_satellite(t, "cancelled", req)
                        await _sync_timer(r, t, status="cancelled")
                        deleted_count += 1
                        deleted_title = str(t.get("title") or "")
                elif req.title and req.title.lower() in t["title"].lower():
                    await r.delete(k)
                    await alarm_loops.mark_stopped(r, str(t.get("id")))
                    await stop_ringing_devices(r, timer_id=t.get("id"), user_id=user_id, ha_url=ha_url, ha_token=ha_token)
                    await _tell_satellite(t, "cancelled", req)
                    await _sync_timer(r, t, status="cancelled")
                    deleted_count += 1
                    deleted_title = str(t.get("title") or "")

            if deleted_count > 0:
                await _forget_fired_satellite(r, req.id)
                said = f"{deleted_title or 'Timer'} cancelled." if deleted_count == 1 else f"{deleted_count} {req.type}s cancelled."
                return ExecutionResult(status="SUCCESS", message=said, service="timer_delete")
            if req.id:
                await alarm_loops.mark_stopped(r, req.id)
                await stop_ringing_devices(r, timer_id=req.id, user_id=user_id, ha_url=ha_url, ha_token=ha_token)
                # Already fired (Stop on the phone's notice): its satellite may still be ringing it.
                fired = await _take_fired_satellite(r, req.id, user_id)
                if fired is not None:
                    await _tell_satellite(fired, "cancelled", req)
                # The scheduler deletes a fired one-off from Redis, so there is no
                # record left to match - but a phone that rang it locally must still
                # be told to stop, or it rings on. Use the fired record when there
                # is one (it knows the real scope); otherwise tell only the caller.
                await _sync_timer(r, fired or {"id": req.id, "user_id": user_id, "scope": "user"}, status="cancelled")
            return ExecutionResult(status="FAILURE", message="No matching timer found.", service="timer_delete")

        elif action == "stop":
            user_id = req.user_context.user
            is_admin = req.user_context.is_admin
            occurrence = req.occurrence  # occurrence from the notice (expires_at of this ring)

            target_timer = await _find_ring(r, req.id, occurrence, user_id, is_admin) if req.id else None
            if target_timer is not None and not _can_stop_or_snooze(target_timer, user_id, is_admin):
                return ExecutionResult(
                    status="FAILURE", message="You are not allowed to stop this alarm.", service="timer_stop",
                )
            if req.id and target_timer is None and not req.target_device:
                # Nothing this person may see has that id: change nothing.
                return ExecutionResult(
                    status="FAILURE", message="No matching timer is ringing.", service="timer_stop",
                )

            satellite = satellite_timers.valid_satellite(req.target_device)
            fired_records = await fired_satellites_for(r, req.target_device) if satellite else []
            ringing = bool(fired_records) or (req.target_device is not None and not satellite)
            # For a voice satellite, only act when a timer actually fired on it.
            if satellite and not fired_records:
                ringing = False
            stopped_devs: list[str] = []
            if ringing:
                stopped_devs = await stop_ringing_devices(
                    r,
                    timer_id=req.id,
                    user_id=user_id,
                    device_name=req.target_device,
                    ha_url=req.user_context.ha_url,
                    ha_token=req.user_context.ha_token,
                )
                # Clear the remembered fired timers for this satellite.
                for rec in fired_records:
                    await r.delete(_fired_key(rec.get("id")))
                    with contextlib.suppress(Exception):
                        await _tell_satellite(rec, "cancelled", req)
                    # Its continuous rich-alarm loop (if any) silences with it.
                    await alarm_loops.mark_stopped(r, str(rec.get("id")))

            # Stop always reaches a rich alarm's continuous loop, whichever device
            # asked: a named target, an id (or the title matched below), or nothing
            # at all (a recurring alarm's phone button sends no id). The Redis stop
            # flag reaches the loop in any process, the local cancel silences it
            # here and now, and the ringing record is stopped directly in case the
            # loop already ended between cycles.
            loop_ids: list[str] = [req.id] if req.id else []
            if not req.id and not req.target_device:
                loop_ids = await alarm_loops.user_active_timer_ids(r, user_id)
            stop_requested = bool(req.id or req.target_device or req.title) or bool(loop_ids)

            # Mark stopped by occurrence (so the next occurrence of a recurring alarm still rings)
            for tid in loop_ids:
                await alarm_loops.mark_stopped(r, tid, occurrence)
            # A target-only stop (a satellite or a kiosk) names no id: the loops
            # this person has running must still end, so nothing keeps ringing.
            if req.target_device and not req.id:
                for tid in await alarm_loops.user_active_timer_ids(r, user_id):
                    await alarm_loops.mark_stopped(r, tid, occurrence)

            # If a one-off timer is still in Redis, delete it; leave recurring alarms scheduled.
            told = False
            stopped_timer_data = None
            if req.id or req.title:
                for k, t in await _load_timers(r, user_id, is_admin, spoken_to):
                    if _targets(t, req):
                        # Ownership check for title-based stop
                        if not _can_stop_or_snooze(t, user_id, is_admin) and not _on_this_satellite(t, spoken_to):
                            return ExecutionResult(
                                status="FAILURE",
                                message="You are not allowed to stop this alarm.",
                                service="timer_stop",
                            )
                        stopped_timer_data = t
                        # A named timer's rich loop silences too (stop by title).
                        await alarm_loops.mark_stopped(r, str(t.get("id")), occurrence)
                        for dev in await stop_ringing_devices(
                            r, timer_id=t.get("id"), user_id=user_id,
                            ha_url=req.user_context.ha_url, ha_token=req.user_context.ha_token,
                        ):
                            if dev not in stopped_devs:
                                stopped_devs.append(dev)
                        if not t.get("recurrence") and _is_this_ring(t, occurrence):
                            await r.delete(k)
                            await _tell_satellite(t, "cancelled", req)
                            await _sync_timer(r, t, status="cancelled")
                            told = True
                        # A recurring alarm stays scheduled: Stop only clears
                        # this ring, so the device keeps its local schedule.
                        break
            if req.id:
                fired = await _take_fired_satellite(r, req.id, user_id)
                if fired is not None and not told:
                    stopped_timer_data = fired
                    await _tell_satellite(fired, "cancelled", req)

            # Send timer_ring_ended signal so all devices go quiet for this occurrence
            ended = target_timer or stopped_timer_data
            if ended is not None:
                await _end_ring_everywhere(r, ended, occurrence)
            elif not (req.id or req.title or req.target_device):
                # "Stop" with no name ends everything that rings for this person.
                for key in await r.keys("timer_ring:*:latest"):
                    ring = json.loads(await r.get(key) or "{}")
                    if ring and _can_stop_or_snooze(ring, user_id, False):
                        await alarm_loops.mark_stopped(r, str(ring.get("id")), ring.get("occurrence"))
                        await _end_ring_everywhere(r, ring, ring.get("occurrence"))
                        await r.delete(key)

            if spoken_to and not (stop_requested or ringing or stopped_devs) and req.type == "timer":
                # "Stop the timer" said to a device where nothing rings: the one still counting down there.
                running = [(k, t) for k, t in await _running_timers(r, user_id, spoken_to)
                           if _on_this_satellite(t, spoken_to)]
                if len(running) == 1:
                    key, only = running[0]
                    await r.delete(key)
                    await _tell_satellite(only, "cancelled", req)
                    await _sync_timer(r, only, status="cancelled")
                    return ExecutionResult(status="SUCCESS", message=f"Stopped the {only.get('title')}.",
                                           service="timer_stop", detail={"stopped_devices": [], "ringing": False})

            if satellite and not ringing and not stop_requested:
                return ExecutionResult(
                    status="SUCCESS",
                    message="No timer ringing.",
                    service="timer_stop",
                    detail={"stopped_devices": [], "ringing": False},
                )
            return ExecutionResult(
                status="SUCCESS",
                message="Stopped.",
                service="timer_stop",
                detail={"stopped_devices": stopped_devs, "ringing": ringing or bool(stopped_devs)},
            )

        elif action == "pause":
            user_id = req.user_context.user
            for k, t in await _load_timers(r, user_id, req.user_context.is_admin, spoken_to):
                if not _can_manage(t, user_id, req.user_context.is_admin):
                    continue
                if t.get("active") and _targets(t, req):
                    t["active"] = False
                    t["paused_at"] = datetime.now(UTC).isoformat()
                    await r.set(k, json.dumps(t))
                    await _tell_satellite(t, "updated", req)
                    await _sync_timer(r, t, status="paused")
                    return ExecutionResult(status="SUCCESS", message=f"Paused timer '{t['title']}'.", service="timer_pause", detail={"timer_id": t["id"]})
            return ExecutionResult(status="FAILURE", message="No active matching timer found to pause.", service="timer_pause")

        elif action == "resume":
            user_id = req.user_context.user
            for k, t in await _load_timers(r, user_id, req.user_context.is_admin, spoken_to):
                if not _can_manage(t, user_id, req.user_context.is_admin):
                    continue
                if not t.get("active") and t.get("paused_at") and _targets(t, req):
                    try:
                        paused_at = datetime.fromisoformat(t["paused_at"])
                        expires_at = datetime.fromisoformat(t["expires_at"])
                        now = datetime.now(UTC)
                        if not paused_at.tzinfo:
                            paused_at = paused_at.replace(tzinfo=UTC)
                        if not expires_at.tzinfo:
                            expires_at = expires_at.replace(tzinfo=UTC)
                        if not now.tzinfo:
                            now = now.replace(tzinfo=UTC)

                        elapsed_paused = now - paused_at
                        new_expires = expires_at + elapsed_paused
                        t["expires_at"] = new_expires.isoformat()
                    except Exception as err:
                        log.error(f"Error recalculating timer expiry on resume: {err}")

                    t["active"] = True
                    t.pop("paused_at", None)
                    await r.set(k, json.dumps(t))
                    await _tell_satellite(t, "updated", req)
                    await _sync_timer(r, t, status="active")
                    return ExecutionResult(status="SUCCESS", message=f"Resumed timer '{t['title']}'.", service="timer_resume", detail={"timer_id": t["id"]})
            return ExecutionResult(status="FAILURE", message="No paused matching timer found to resume.", service="timer_resume")

        elif action == "reset":
            user_id = req.user_context.user
            for k, t in await _load_timers(r, user_id, req.user_context.is_admin, spoken_to):
                if not _can_manage(t, user_id, req.user_context.is_admin):
                    continue
                if _targets(t, req):
                    dur = max(1, int(t.get("duration_sec") or 60))
                    now = datetime.now(UTC)
                    t["expires_at"] = (now + timedelta(seconds=dur)).isoformat()
                    t["active"] = True
                    t.pop("paused_at", None)
                    await r.set(k, json.dumps(t))
                    await _tell_satellite(t, "updated", req)
                    await _sync_timer(r, t, status="active")
                    return ExecutionResult(
                        status="SUCCESS",
                        message=f"Reset timer '{t['title']}'.",
                        service="timer_reset",
                        detail={"timer_id": t["id"], "expires_at": t["expires_at"]},
                    )
            return ExecutionResult(status="FAILURE", message="No matching timer found to reset.", service="timer_reset")

        return ExecutionResult(status="FAILURE", message=f"Unknown timer action: {action}", service="timer")

    except Exception as e:
        log.error(f"Timer error: {e}")
        return ExecutionResult(status="FAILURE", message=f"Timer error: {e!s}", service="timer")


def _is_phone_target(target: str) -> bool:
    """An explicit phone-only request: never route a voice-set alarm to a satellite."""
    return target.strip().lower() in {"phone", "my phone", "mobile", "cell", "cell phone", "smartphone"}


async def _resolve_timer_satellite(req: TimerRequest, primary_device: str | None) -> str | None:
    """Resolve the voice satellite for a timer: a named room's satellite, else the caller's.

    When a timer targets a room ("set a 10 minute pasta timer in the kitchen"), route its
    satellite countdown/ring to that room's ``assist_satellite.*`` via ``resolve_room_satellite``.
    An explicitly named room with no satellite returns ``None`` so the timer never rings in a
    different room. A spoken device / friendly name ("Jarvis Show", "Echo Show", "Kitchen")
    resolves to its ``assist_satellite.*`` entity by entity id or friendly name. An explicit
    phone-only target returns ``None`` (the alarm rings on the phone only). Offline/unconfigured
    hubs fall back cleanly so setting a timer never fails.
    """
    fallback = satellite_timers.valid_satellite(req.user_context.voice_satellite)
    target = str(primary_device or "").strip()
    if not target or target.lower().startswith("room_of:"):
        return fallback
    direct = satellite_timers.valid_satellite(target)
    if direct:
        return direct
    if _is_phone_target(target):
        return None

    from services.execution import ha_client, hardware_router

    hub_url, hub_token = hardware_router.hub_pair(req.user_context)
    if not (hub_url and hub_token):
        return fallback

    # Every assist_satellite.* the hub exposes: spoken device / friendly names resolve here,
    # and a room resolves here when the hub has no capability index.
    all_states: list[dict] = []
    try:
        states = await ha_client.get_states(hub_url, hub_token)
        if isinstance(states, list):
            all_states = states
    except Exception as exc:
        log.warning("Could not read hub states for timer satellite %r: %s", target, exc)

    named = satellite_timers.resolve_room_satellite(all_states, target, fallback_satellite=None, idx=None)
    if named:
        return named

    idx = None
    try:
        from services.execution.capability_index import routing_index

        idx = await routing_index(hub_url, hub_token, "resolving room timer satellite")
    except Exception as exc:
        log.warning("Could not load capability index for room timer %r: %s", target, exc)

    if idx is not None:
        if idx.area_id_for(target) is not None:
            return satellite_timers.resolve_room_satellite(
                all_states, target, fallback_satellite=fallback, idx=idx
            )
        return fallback

    resolved = satellite_timers.resolve_room_satellite(
        all_states, target, fallback_satellite=fallback, idx=None
    )
    if resolved:
        return resolved
    # Without a capability index we cannot distinguish a room without a satellite from a non-room
    # device name (e.g. "phone" or "Living Room TV"): only suppress fallback when target explicitly
    # looks like a room or when there is no caller satellite anyway.
    return None if any(
        str((s or {}).get("entity_id") or "").startswith("assist_satellite.") for s in all_states
    ) else fallback


async def _tell_satellite(timer: dict, event: str, req: TimerRequest) -> dict | None:
    """Send ``event`` to the voice satellite that set this timer (satellite_timers.py); None when none did."""
    # The caller's own hub login, else the hub's: the satellite that heard the timer is the household's.
    from services.execution import hardware_router

    hub_url, hub_token = hardware_router.hub_pair(req.user_context)
    return await satellite_timers.send(timer, event, hub_url, hub_token)


def _fired_key(timer_id: str) -> str:
    return f"timer_fired_satellite:{timer_id}"


def _ring_key(timer_id: str, occurrence: str | None) -> str:
    """Key for one ring of a timer; without an occurrence, the timer's latest ring."""
    return f"timer_ring:{timer_id}:{_moment(occurrence) or 'latest'}"


def _moment(occurrence: str | None) -> str:
    """An occurrence as epoch seconds: devices write the same moment as ``Z`` or ``+00:00``."""
    try:
        return str(int(datetime.fromisoformat(str(occurrence)).timestamp())) if occurrence else ""
    except ValueError:
        return str(occurrence)


async def remember_fired_satellite(timer_data: dict) -> None:
    """Keep a fired timer that rang on a voice satellite for an hour (FIRED_SATELLITE_TTL_SECONDS).

    The timer leaves Redis when it fires, so without this a Stop or Snooze tapped on a phone could
    not tell the satellite that is still ringing it. A failure is logged, never raised: the ring
    itself has already happened.
    """
    satellite = satellite_timers.valid_satellite(timer_data.get("satellite"))
    timer_id = str(timer_data.get("id") or "")
    if not satellite or not timer_id:
        return
    record = {k: timer_data.get(k) for k in ("id", "title", "duration_sec", "user_id", "created_by", "scope", "target_user")}
    record.update(satellite=satellite, expires_at=timer_data.get("expires_at"), active=False)
    try:
        r = await get_redis()
        await r.set(_fired_key(timer_id), json.dumps(record), ex=FIRED_SATELLITE_TTL_SECONDS)
    except Exception as exc:
        log.warning("[satellite timer] could not remember that %s rang on %s: %s", timer_id, satellite, exc)


async def store_ring_record(timer_data: dict, occurrence: str) -> None:
    """Store a ring record per timer_id + occurrence with TTL for permission/audience after firing.

    This ensures that when a one-off alarm fires and is removed from Redis, a subsequent Stop
    or Snooze can still find the timer's metadata (owner, target_user, created_by, scope,
    recurrence, title) to check permissions and determine the audience for timer_ring_ended.
    """
    timer_id = str(timer_data.get("id") or "")
    if not timer_id or not occurrence:
        return
    record = {
        "id": timer_id,
        "title": timer_data.get("title"),
        "user_id": timer_data.get("user_id"),
        "created_by": timer_data.get("created_by"),
        "target_user": timer_data.get("target_user"),
        "scope": timer_data.get("scope", "user"),
        "recurrence": timer_data.get("recurrence"),
        "satellite": timer_data.get("satellite"),
        "occurrence": occurrence,
    }
    try:
        r = await get_redis()
        for key in (_ring_key(timer_id, occurrence), _ring_key(timer_id, None)):
            await r.set(key, json.dumps(record), ex=RING_RECORD_TTL_SECONDS)
    except Exception as exc:
        log.warning("[timer] could not store ring record for %s/%s: %s", timer_id, occurrence, exc)


async def get_ring_record(r, timer_id: str, occurrence: str | None) -> dict | None:
    """Get a ring record without deleting it (for permission checks)."""
    if not timer_id:
        return None
    raw = await r.get(_ring_key(timer_id, occurrence))
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


async def _take_fired_satellite(r, timer_id: str | None, user_id: str | None) -> dict | None:
    """The fired timer ``timer_id`` if it rang on a satellite and belongs to ``user_id``; it is forgotten.

    A household timer belongs to everyone who got its notice. Anyone else's id finds nothing.
    """
    if not timer_id:
        return None
    raw = await r.get(_fired_key(timer_id))
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    if (
        record.get("scope") != "household"
        and record.get("user_id") != user_id
        and record.get("target_user") != user_id
    ):
        return None
    await r.delete(_fired_key(timer_id))
    return record


async def get_fired_satellite(r, timer_id: str | None, user_id: str | None) -> dict | None:
    """Read a fired satellite record WITHOUT deleting it (for permission checks)."""
    if not timer_id:
        return None
    raw = await r.get(_fired_key(timer_id))
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    if (
        record.get("scope") != "household"
        and record.get("user_id") != user_id
        and record.get("target_user") != user_id
    ):
        return None
    return record


async def _forget_fired_satellite(r, timer_id: str | None) -> None:
    if timer_id:
        await r.delete(_fired_key(timer_id))


async def fired_satellites_for(r, satellite: str) -> list[dict]:
    """Fired timer records remembered for ``satellite`` (still ringing on it)."""
    out = []
    try:
        keys = await r.keys("timer_fired_satellite:*")
    except Exception:
        keys = []
    for raw_k in keys:
        key = raw_k.decode() if isinstance(raw_k, bytes) else raw_k
        raw = await r.get(key)
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if rec.get("satellite") == satellite:
            out.append(rec)
    return out


#: Family roles that manage another member's devices (mirrors the gateway's
#: CHORE_MANAGER_ROLES); admins always qualify too.
PARENT_FAMILY_ROLES = frozenset({"father", "mother"})


def _is_parent_like(user_context) -> bool:
    """Whether this caller may target another member's devices with a timer."""
    if getattr(user_context, "is_admin", False):
        return True
    role = (getattr(user_context, "family_role", None) or "").strip().lower()
    return role in PARENT_FAMILY_ROLES


def _can_manage(timer: dict, user_id: str | None, is_admin: bool) -> bool:
    """Whether the caller may change or delete this timer (pause/resume/reset/delete).

    A timer someone else set "for" a member belongs to its creator (and admins):
    the target member can see it and stop or snooze its ring, but not reschedule
    or delete it. Timers with no ``target_user`` keep their existing rules.
    """
    if timer.get("user_id") == user_id or is_admin:
        return True
    return not (timer.get("target_user") and timer.get("target_user") == user_id)


def _targets(timer: dict, req) -> bool:
    """Whether a pause/resume/reset/stop request names this timer.

    An id is exact (the dashboard always sends one); otherwise the title is a
    case-insensitive substring, and no title at all means "any". Pause used to
    ignore the id, so pausing "Timer 1" could pause "Timer 10", and resume
    ignored the title too and woke whichever paused timer came first.
    """
    if req.id:
        return timer.get("id") == req.id
    return not req.title or req.title.lower() in str(timer.get("title", "")).lower()


def _on_this_satellite(timer: dict, satellite: str | None) -> bool:
    """Whether this is a plain timer counting down on the satellite that is being spoken to.

    Jarvis does not recognise every sentence of the same person: a timer set as the household
    is still theirs to stop a minute later. Whoever stands at the device may handle its timers.
    """
    return bool(satellite) and timer.get("satellite") == satellite and timer.get("type") == "timer"


async def _running_timers(r, user_id: str | None, satellite: str | None) -> list[tuple[str, dict]]:
    """The one-off timers "the timer" can mean: those on this satellite, else the person's own."""
    found = [(k, t) for k, t in await _load_timers(r, user_id, False, satellite)
             if t.get("type") == "timer" and not t.get("recurrence") and not t.get("target") and not t.get("failed")]
    here = [(k, t) for k, t in found if _on_this_satellite(t, satellite)]
    return here or [(k, t) for k, t in found if t.get("user_id") == user_id]


def _spoken_seconds(seconds: int) -> str:
    """"3 minutes and 20 seconds"; seconds are left out from an hour on."""
    hours, rest = divmod(max(1, int(seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in
             ((hours, "hour"), (minutes, "minute"), (0 if hours else secs, "second")) if n]
    return " and ".join(parts)


def _time_left(timers: list[dict]) -> str:
    """How long each timer still runs, the next to end first."""
    now = datetime.now(UTC)
    found = []
    for t in timers:
        ends, paused = _as_utc(t.get("expires_at")), None if t.get("active") else _as_utc(t.get("paused_at"))
        if ends is not None:
            found.append(((ends - (paused or now)).total_seconds(), str(t.get("title") or "timer"), paused is not None))
    if not found:
        return "No timer is running."
    found.sort()
    if len(found) == 1:
        left, _title, paused = found[0]
        return f"{_spoken_seconds(round(left))} left" + (", paused." if paused else ".")
    return " ".join(f"{title}: {_spoken_seconds(round(left))} left{', paused' if paused else ''}."
                    for left, title, paused in found)


def _as_utc(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _duration_name(seconds: int) -> str:
    """"2 minute timer", "1 hour 30 minute timer": what an unnamed timer is called."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{n} {unit}" for n, unit in ((hours, "hour"), (minutes, "minute"), (secs, "second")) if n]
    return " ".join(parts or ["1 second"]) + " timer"


async def _load_timers(r, user_id: str | None, is_admin: bool = False,
                       satellite: str | None = None) -> list[tuple[str, dict]]:
    """Every stored timer as (key, timer), for one user (plus household) or everyone.

    Timers live at ``timer:<user>:<id>`` (and ``timer:__household__:<id>`` for
    admin-created household reminders/alarms). The automation service keeps each
    timer's run history beside it as a Redis list at ``timer:<user>:<id>:history``,
    which the same ``timer:<user>:*`` pattern also matches; reading that as a
    string raised WRONGTYPE and failed every list, pause and delete once a timer
    had fired. Only three-part keys are timers. An admin sees every timer; a
    member also sees the ones set "for" them (``target_user``), and the plain timers
    on the ``satellite`` they speak to.
    """
    patterns = ["timer:*:*"] if not user_id or is_admin else [f"timer:{user_id}:*", f"timer:{HOUSEHOLD_BUCKET}:*"]
    out: list[tuple[str, dict]] = []
    seen_keys: set[str] = set()
    for pattern in patterns:
        for k in await r.keys(pattern):
            key = k.decode() if isinstance(k, bytes) else k
            if key in seen_keys or key.count(":") != 2:
                continue
            seen_keys.add(key)
            data = await r.get(key)
            if not data:
                continue
            try:
                out.append((key, json.loads(data)))
            except ValueError:
                log.warning(f"[timer] skipping unreadable timer {key}")
    if user_id:
        # Timers another member set "for" this one (a parent's alarm on a child's
        # phone) live under the creator's bucket; the target member sees them too.
        for k in await r.keys("timer:*:*"):
            key = k.decode() if isinstance(k, bytes) else k
            if key in seen_keys or key.count(":") != 2:
                continue
            data = await r.get(key)
            if not data:
                continue
            try:
                timer = json.loads(data)
            except ValueError:
                continue
            if timer.get("target_user") == user_id or _on_this_satellite(timer, satellite):
                seen_keys.add(key)
                out.append((key, timer))
    return out


async def get_active_timers(user_id: str | None = None, is_admin: bool = False):
    r = await get_redis()
    return [t for _, t in await _load_timers(r, user_id, is_admin)]
