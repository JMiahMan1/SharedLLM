"""Tier 1 timer/alarm/reminder commands: deterministic, no model round-trip.

"Set a timer for 10 minutes", "wake me at 7 am", "pause the timer" are answered
here, through the same execution ``/execute/timer`` call the UI makes, with the
acting person's own identity. Execution parses the duration/time strings and
enforces who may manage whose timers, so nothing is invented here: the reply is
whatever execution said really happened.

These commands never need the local AI, so they run ahead of the chat handler's
offline gate: when the GPU box is down, "set a timer" still works and only a
general question gets the offline answer.

Matching stays deliberately narrow: only a sentence that plainly asks to set,
read, pause, resume or stop a timer, alarm or reminder matches. An ordinary
sentence ("how do I set a timer on my phone?", "the timer in the recipe is
wrong") falls through untouched to the model.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

log = logging.getLogger("gateway.fast_timer")

#: Spoken whole numbers up to sixty, the way a person says a duration.
_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
}
_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(_NUMBER_WORDS) + r")"
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)"
#: One spoken duration component: "10", "ten minutes", "half an hour".
_COMPONENT_RE = re.compile(
    rf"(?:(?P<n>{_NUM})\s*(?:-|\s)?\s*(?P<u>{_UNIT})|(?P<half>half)\s+(?:an?\s+|the\s+)?(?P<hour>hours?)"
    rf"|(?P<one>an?\s+(?:hour|minute|second)))",
    re.IGNORECASE,
)
#: Words allowed between two components ("1 hour and 30 minutes", "1 hr, 5 mins").
_BETWEEN = re.compile(r"(?:\s*(?:,|and)?\s*)+", re.IGNORECASE)

#: A clock time an alarm may name: "7", "7:30", "7am", "6.30 p m", "noon", "midnight".
_CLOCK_RE = re.compile(
    r"^(?P<clock>\d{1,2}(?::\d{2})?(?:\s*(?:a\.?m\.?|p\.?m\.?))?"
    r"|(?:noon|midday|midnight))\b",
    re.IGNORECASE,
)

#: Courtesies and "now" words that may trail a command without changing it.
_TRAILING_NOISE = re.compile(
    r"(?:[,\s]+(?:now|please|thanks|thank\s+you|right\s+now|already))*\s*[.!?]*\s*$",
    re.IGNORECASE,
)

#: A sentence that is asking ABOUT timers, not asking FOR one: never a command.
_ASKING = re.compile(
    r"^(?:how|why|when|where|who|which|what|can|could|should|would|will|did|does|do|is|are|was|were"
    r"|has|have|had|may|might|why\s+not)\b|\?",
    re.IGNORECASE,
)

_LEAD = r"^(?:(?:hey|ok(?:ay)?|alright|jarvis)[,\s]+)*"

_ADD_TIMER_RE = re.compile(
    rf"{_LEAD}(?:set|start|create|add|put\s+on)?\s*(?:me\s+)?(?:a|an)?\s*timer\s+(?:for|in|of)\s+(?P<rest>.+)$",
    re.IGNORECASE,
)
_BARE_TIMER_RE = re.compile(rf"{_LEAD}timer\s+(?:for|in)\s+(?P<rest>.+)$", re.IGNORECASE)
_ALARM_RE = re.compile(
    rf"{_LEAD}(?:set|create|add)?\s*(?:me\s+)?(?:an?\s+)?alarm\s+(?:for|at|to\s+go\s+off\s+(?:at|in))\s+(?P<rest>.+)$",
    re.IGNORECASE,
)
_WAKE_RE = re.compile(rf"{_LEAD}wake\s+me\s+(?:up\s+)?(?P<prep>at|for|in)\s+(?P<rest>.+)$", re.IGNORECASE)
#: "remind me to take out the trash in 20 minutes" (task first) or "remind me in 20 minutes".
_REMIND_TASK_RE = re.compile(rf"{_LEAD}remind\s+me\s+to\s+(?P<task>.+?)\s+(?:in|after)\s+(?P<rest>.+)$", re.IGNORECASE)
_REMIND_RE = re.compile(rf"{_LEAD}remind\s+me\s+(?:in|after)\s+(?P<rest>.+)$", re.IGNORECASE)

_STOP_WORDS = {
    "cancel": "delete",
    "delete": "delete",
    "remove": "delete",
    "stop": "stop",
    "end": "stop",
    "kill": "stop",
    "dismiss": "stop",
    "turn": "stop",
}
#: An optional qualifier naming WHICH timer ("the kitchen timer"), one or two words.
_QUAL = r"(?P<qual>[\w'-]+(?:\s[\w'-]+)?\s+)?"
_CANCEL_RE = re.compile(
    rf"{_LEAD}(?P<verb>cancel|delete|remove|stop|end|kill|dismiss|turn\s+off)\s+"
    rf"(?:the|my|our|that|this|any)?\s*{_QUAL}(?P<which>timer|alarm)(?:\s+(?:for|named|called|titled)\s+(?P<title>.+))?$",
    re.IGNORECASE,
)
_PAUSE_RE = re.compile(
    rf"{_LEAD}pause\s+(?:the|my|our|that|this)?\s*{_QUAL}(?P<which>timer|alarm)(?:\s+(?:for|named|called|titled)\s+(?P<title>.+))?$",
    re.IGNORECASE,
)
_RESUME_RE = re.compile(
    rf"{_LEAD}(?:resume|unpause)\s+(?:the|my|our|that|this)\s*{_QUAL}(?P<which>timer|alarm)(?:\s+(?:for|named|called|titled)\s+(?P<title>.+))?$",
    re.IGNORECASE,
)
_LIST_RE = re.compile(
    rf"{_LEAD}(?:list|show)\s+(?:me\s+)?(?:the|my|our|all)?\s*(?P<which>timers|alarms|reminders)\s*$",
    re.IGNORECASE,
)

#: "How much time is left on the timer?", "how long is left on my pasta timer", "what's left on the timer".
_LEFT_RE = re.compile(
    rf"{_LEAD}(?:how\s+(?:much\s+(?:time|longer)|long|many\s+minutes)|what(?:'s|\s+is)(?:\s+the)?(?:\s+time)?)"
    rf"(?:\s+(?:is|are|do\s+(?:i|we)\s+have))?(?:\s+(?:still|there))?\s+(?:left|remaining)"
    rf"\s+(?:on|for|in|of)\s+(?:the|my|our|that|this)\s*{_QUAL}(?P<which>timer)$",
    re.IGNORECASE,
)

_TITLE_SPLIT = re.compile(r"(?:^|(?<=\s))(?:to|called|named|titled|for)\s+(?P<title>.+)$", re.IGNORECASE)
_WHICH_PLURAL = {"timers": "timer", "alarms": "alarm", "reminders": "reminder"}


@dataclass(frozen=True)
class TimerAsk:
    """One deterministic timer/alarm/reminder command, ready for execution."""

    kind: str  # "add" | "stop" | "pause" | "resume" | "delete" | "list" | "left"
    type: str  # "timer" | "alarm" | "reminder"
    duration_str: str | None = None
    time_str: str | None = None
    title: str | None = None


def _one_part(value: float, unit: str) -> str | None:
    if unit.startswith("h"):
        if value == 0.5:
            return "30 minutes"
        unit_name = "hour"
    elif unit.startswith("m"):
        unit_name = "minute"
    else:
        unit_name = "second"
    whole = f"{int(value)}" if float(value).is_integer() else f"{value}"
    return f"{whole} {unit_name}" if value == 1 else f"{whole} {unit_name}s"


def _duration_from(text: str) -> tuple[str | None, int]:
    """The spoken duration at the start of ``text``: (``duration_str``, chars read).

    "10 minutes", "ten minutes", "half an hour", "1 hour and 30 minutes" all
    parse; ``duration_str`` is None when the phrase does not start with a
    duration. At most two components are read, joined only by what a spoken
    list allows (", ", "and").
    """
    parts: list[str] = []
    pos = 0
    for _ in range(2):
        match = _COMPONENT_RE.match(text, pos)
        if match is None:
            break
        if match.group("half"):
            part = "30 minutes"
        elif match.group("one"):
            part = "1 " + match.group("one").strip().split()[-1]
        else:
            token = (match.group("n") or "").strip().lower()
            value = float(_NUMBER_WORDS[token]) if token in _NUMBER_WORDS else float(token)
            part = _one_part(value, (match.group("u") or "").lower())
        if part is None:
            return None, 0
        parts.append(part)
        pos = match.end()
        between = _BETWEEN.match(text, pos)
        if between is None:
            break
        nxt = _COMPONENT_RE.match(text, between.end())
        if nxt is None:
            break  # the separator was just the space before the title
        pos = between.end()
    if not parts:
        return None, 0
    return (" and ".join(parts) if len(parts) > 1 else parts[0]), pos


def _clean_title(rest: str) -> str | None:
    rest = _TRAILING_NOISE.sub("", rest.strip()).strip()
    split = _TITLE_SPLIT.search(rest)
    if split:
        title = _TRAILING_NOISE.sub("", split.group("title")).strip()
        return title or None
    return rest or None


def _spoken_length(title: str | None) -> str | None:
    """"two minutes" -> "2 minute", as execution names a timer that was given no name."""
    duration, read = _duration_from(title or "")
    if duration is None or (title or "")[read:].strip():
        return title
    return " ".join(word.rstrip("s") for word in duration.split() if word != "and")


def parse(query: str | None) -> TimerAsk | None:
    """One deterministic timer/alarm/reminder command, or None to let it pass on."""
    text = (query or "").strip()
    if not text or len(text) > 200:
        return None
    if match := _LEFT_RE.match(_TRAILING_NOISE.sub("", text).strip()):
        return TimerAsk(kind="left", type="timer", title=_spoken_length(_clean_title(match.group("qual") or "")))
    if _ASKING.search(text):
        return None
    text = _TRAILING_NOISE.sub("", text).strip()

    if match := _CANCEL_RE.match(text):
        title = _spoken_length(_clean_title(f"{match.group('qual') or ''} {match.group('title') or ''}"))
        return TimerAsk(kind=_STOP_WORDS[match.group("verb").lower().split()[0]], type=match.group("which").lower(), title=title)
    if match := _PAUSE_RE.match(text):
        title = _clean_title(f"{match.group('qual') or ''} {match.group('title') or ''}")
        return TimerAsk(kind="pause", type=match.group("which").lower(), title=title)
    if match := _RESUME_RE.match(text):
        title = _clean_title(f"{match.group('qual') or ''} {match.group('title') or ''}")
        return TimerAsk(kind="resume", type=match.group("which").lower(), title=title)
    if match := _LIST_RE.match(text):
        return TimerAsk(kind="list", type=_WHICH_PLURAL[match.group("which").lower()])

    if match := _REMIND_TASK_RE.match(text):
        duration, _read = _duration_from(match.group("rest").strip())
        if duration is None:
            return None
        title = _clean_title(match.group("task"))
        return TimerAsk(kind="add", type="reminder", duration_str=duration, title=title or "Reminder")

    if match := _REMIND_RE.match(text):
        duration, _read = _duration_from(match.group("rest").strip())
        return TimerAsk(kind="add", type="reminder", duration_str=duration, title="Reminder") if duration else None

    if match := _ALARM_RE.match(text):
        rest = match.group("rest").strip()
        clock = _CLOCK_RE.match(rest)
        if clock is None:
            return None
        title = _clean_title(rest[clock.end() :])
        return TimerAsk(kind="add", type="alarm", time_str=clock.group("clock").strip(), title=title)

    if match := _WAKE_RE.match(text):
        rest = match.group("rest").strip()
        if match.group("prep").lower() in ("at", "for"):
            clock = _CLOCK_RE.match(rest)
            if clock is None:
                return None
            title = _clean_title(rest[clock.end() :])
            return TimerAsk(kind="add", type="alarm", time_str=clock.group("clock").strip(), title=title)
        duration, read = _duration_from(rest)
        if duration is None:
            return None
        title = _clean_title(rest[read:])
        return TimerAsk(kind="add", type="timer", duration_str=duration, title=title or "Wake up")

    for pattern in (_ADD_TIMER_RE, _BARE_TIMER_RE):
        if match := pattern.match(text):
            rest = match.group("rest").strip()
            duration, read = _duration_from(rest)
            if duration is None:
                return None
            title = _clean_title(rest[read:])
            return TimerAsk(kind="add", type="timer", duration_str=duration, title=title)
    return None


async def handle(ask: TimerAsk, post, creds: dict) -> str | None:
    """Run one command through execution's ``/execute/timer``; its one-sentence answer.

    ``post(path, payload)`` returns execution's JSON answer. A FAILURE answer is
    said as it is (execution decided it, e.g. a permission rule); a service that
    does not answer at all comes back as None so the caller may fall through.
    """
    payload: dict = {"user_context": creds, "action": ask.kind, "type": ask.type}
    if ask.duration_str:
        payload["duration_str"] = ask.duration_str
    if ask.time_str:
        payload["time_str"] = ask.time_str
    if ask.title:
        payload["title"] = ask.title
    answer = await post("/execute/timer", payload)
    if not isinstance(answer, dict):
        return None
    status = str(answer.get("status") or "").upper()
    if status and status != "SUCCESS":
        message = str(answer.get("message") or "").strip()
        return message or "That timer command did not go through."
    message = str(answer.get("message") or "").strip()
    return message or "Done."
