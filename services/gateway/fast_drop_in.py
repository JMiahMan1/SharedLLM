"""Tier-1 Drop In commands, matched without the model.

A Drop In is a short, unambiguous command ("drop in on the kitchen", "hang up"),
so it does not need a model turn. The matcher is deliberately conservative: a
phrase that could be an announcement ("drop in the laundry", "intercom the
kitchen dinner is ready") returns ``None`` and goes to the normal pipeline.
"""
from __future__ import annotations

import re
from typing import Any

_END_PHRASES = frozenset({
    "hang up",
    "hang up now",
    "hang up the call",
    "hang up the phone",
    "end call",
    "end drop in",
    "end drop-in",
    "end the call",
    "end the drop in",
    "end the drop-in",
    "end the drop in call",
    "end this call",
    "stop drop in",
    "stop drop-in",
    "stop the drop in",
    "stop the drop-in",
    "disconnect drop in",
    "disconnect the drop in",
})

_START_ON = re.compile(r"^drop\s+in\s+(?:on|to)\s+(.+)$")
_START_INTO = re.compile(r"^drop\s+into\s+(.+)$")
_START_BARE = re.compile(r"^drop\s+in\s+(.+)$")
_INTERCOM = re.compile(r"^intercom\s+(.+)$")
_START_CALL = re.compile(r"^call\s+(.+)$")
_START_RING = re.compile(r"^ring\s+(.+)$")
_START_PREPOSITION = re.compile(r"^(?:on|to|into)\b")

#: A bare preposition or article is never a room: "drop in on" must fall through
#: to the model instead of becoming a Drop In on a room called "on".
_STOP_TARGETS = frozenset({
    "on", "to", "into", "in", "at", "the", "a", "an", "for", "with", "my", "our",
})

#: Words that can follow "call"/"ring" but are not a person or room to call.
_CALL_FALSE_STARTS = frozenset({
    "me", "it", "for", "off", "out", "a", "an", "the",
})

#: Service-style requests ("call a taxi", "call the plumber") are not a person
#: or room to call.
_CALL_SERVICE_WORDS = frozenset({
    "taxi", "uber", "lyft", "doctor", "plumber", "pizza", "store", "shop",
    "restaurant", "pharmacy", "dentist", "vet", "mechanic", "electrician",
})

#: A message body after the target means this is not a plain Drop In command.
_MESSAGE_BODY = re.compile(
    r"\b(?:tell|say|saying|announce|ask|remind|message|that|dinner|lunch|breakfast|ready|news)\b"
)


#: Markdown-ish apostrophes a client may send, in place of the ASCII one.
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "`": "'"})

#: Words that make a person target a phone/device rather than an Echo in a room:
#: "drop in on <person>'s phone", "call <person>'s mobile", "ring <person>'s cell phone".
_PHONE_SUFFIX = re.compile(
    r"(?:'s|s'|s)?\s+(?:mobile|cell|smart)\s+phone$"
    r"|(?:'s|s'|s)?\s+(?:phone|mobile|cell|cellphone|smartphone)$"
    r"|^(?:phone|mobile|cell|cellphone|smartphone)$"
)

#: A device word is never a room name on its own ("drop in on the phone" has no
#: person to resolve), so the parser leaves it to the model.
_DEVICE_ONLY_TARGETS = frozenset({"phone", "mobile", "cell", "cellphone", "smartphone"})


def _normalise(query: str) -> str:
    text = re.sub(r"\s+", " ", str(query or "").strip().lower().translate(_APOSTROPHES))
    return text.strip(" .,!?;:")


def _split_phone_target(target: str) -> tuple[str, bool]:
    """``(person, is_phone)`` for a target that names a person's phone.

    "<person>'s phone" -> ("<person>", True); "<person>" -> ("<person>", False).
    Possessive and the device word are stripped so the person can be matched
    against the household by name.
    """
    stripped = _PHONE_SUFFIX.sub("", target).strip(" .,!?;:'")
    if stripped != target:
        return stripped, True
    # A leftover possessive with nothing after it ("<person>'s") is a person.
    return re.sub(r"'s$", "", target).strip(" .,!?;:"), False


def _target(text: str) -> str | None:
    target = re.sub(r"\s+", " ", text).strip(" .,!?;:")
    target = re.sub(r"\bplease$", "", target).strip(" .,!?;:")
    target = re.sub(r"^the\s+", "", target)
    return target or None


def _call_guard(target: str) -> bool:
    """False when ``target`` is clearly not a person or room to call.

    Guards against "call me <name>", "call it ...", "call 911", phone numbers,
    "call a taxi/doctor/...", "call for ...", "call off ...", "call out ...".
    """
    parts = target.split()
    if not parts:
        return False
    first = parts[0]
    if first in _CALL_FALSE_STARTS or first in _CALL_SERVICE_WORDS or first == "911":
        return False
    return not re.match(r"^\d{3}", target)


def _start(match: re.Match[str], *, bare: bool = False, intercom: bool = False,
           is_call: bool = False) -> dict[str, Any] | None:
    raw = match.group(1).strip()
    # "drop in the laundry" is an announcement, not a room target. The
    # unambiguous "drop in on the laundry" still works.
    if bare and re.match(r"^the\b", raw):
        return None
    # "drop in on" (and "drop in to") has no target after the preposition, so it
    # falls through to the bare pattern. Never capture the preposition itself.
    if bare and _START_PREPOSITION.match(raw):
        return None
    target = _target(raw)
    if not target or target.lower() in _STOP_TARGETS:
        return None
    person, is_phone = _split_phone_target(target)
    # A bare device ("drop in on the phone") names no person: let the model ask.
    if is_phone and (not person or person in _DEVICE_ONLY_TARGETS):
        return None
    if person and person != target:
        # The device word and/or the possessive are not part of the person's name.
        target = person
    if is_call and not _call_guard(target):
        return None
    if _MESSAGE_BODY.search(target) or " and " in target:
        return None
    words = len(target.split())
    if intercom and words > 3:
        return None
    if bare and words > 4:
        return None
    result = {"tool": "DropInRequest", "payload": {"action": "start", "target_room": target}}
    if is_call:
        result["is_call"] = True
    if is_phone:
        result["is_phone"] = True
    return result


def parse_drop_in_command(query: str) -> dict[str, Any] | None:
    """A ``DropInRequest`` call for a plain Drop In command, or ``None``.

    Returns ``{"tool": "DropInRequest", "payload": {...}}`` for a start or end,
    and ``None`` for anything that could carry a message or name no target.
    """
    text = _normalise(query)
    if not text:
        return None
    if text in _END_PHRASES:
        return {"tool": "DropInRequest", "payload": {"action": "end"}}
    if match := _START_ON.match(text):
        return _start(match)
    if match := _START_INTO.match(text):
        return _start(match)
    if match := _START_BARE.match(text):
        return _start(match, bare=True)
    if match := _INTERCOM.match(text):
        return _start(match, intercom=True)
    if match := _START_CALL.match(text):
        return _start(match, is_call=True)
    if match := _START_RING.match(text):
        return _start(match, is_call=True)
    return None
