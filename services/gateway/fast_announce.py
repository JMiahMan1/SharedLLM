"""Tier 1 announcements: deterministic, no model round-trip.

"Announce that dinner is ready", "tell everyone the garage is closing" and
"announce to the kitchen that the car is here" are answered here, through the
same execution ``/execute/announce`` call the UI makes, with the acting
person's own identity. Execution resolves the target (room, device, family
member, whole house), enforces who may address the whole house, and says where
it really played, so nothing is invented here: the reply is execution's.

An announcement never needs the local AI, so it runs ahead of the chat
handler's offline gate: when the GPU box is down the announcement still goes
out, and only a general question gets the offline answer.

Matching stays deliberately narrow: only a sentence that plainly says
"announce" (or addresses "everyone"/"the whole house") with a message matches.
A sentence asking ABOUT announcements falls through to the model.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

log = logging.getLogger("gateway.fast_announce")

_LEAD = r"^(?:(?:hey|ok(?:ay)?|alright|jarvis)[,\s]+)*"

#: "announce [to|for <target>] [that] <message>" -- the target may be a room,
#: a device, a family member or "the whole house"; execution sorts it out. With
#: a target, the message is introduced by "that" (or a colon/dash): without the
#: separator the split between target and message is a guess, so the sentence
#: passes on to the model.
_ANNOUNCE_RE = re.compile(
    rf"{_LEAD}(?:make\s+an?\s+)?announce(?:ment)?\b\s*[:\u2013\u2014]?\s*(?P<rest>.+)$",
    re.IGNORECASE,
)
_TARGET_RE = re.compile(r"^(?:to|for)\s+(?P<target>.+)$", re.IGNORECASE)
#: The one separator between target and message: "that", an em/en dash, or a colon.
_SEP_RE = re.compile(r"\s+(?:that|\u2013|\u2014)\s+|\s*:\s+", re.IGNORECASE)
_THAT_RE = re.compile(r"^that\s+", re.IGNORECASE)
#: "tell everyone/the whole house/the whole family/all that <message>".
_TELL_EVERYONE_RE = re.compile(
    rf"{_LEAD}tell\s+(?:everyone|everybody|the\s+(?:whole|entire)\s+(?:house|family|home)|all)\s+"
    rf"(?:in\s+the\s+(?:house|home)\s+)?(?:that\s+)?(?P<message>.+)$",
    re.IGNORECASE,
)

#: A message that is a question is a question for the model, not an announcement.
_QUESTION = re.compile(r"\?\s*$", re.IGNORECASE)

#: Courtesies that may trail a command without changing it.
_TRAILING_NOISE = re.compile(
    r"(?:[,\s]+(?:now|please|thanks|thank\s+you|right\s+now|already))*\s*[.!?]*\s*$",
    re.IGNORECASE,
)

#: Words that make the sentence about announcements rather than one.
_ASKING = re.compile(
    r"^(?:how|why|when|where|who|which|what|can|could|should|would|will|did|does|do|is|are|was|were"
    r"|has|have|had|may|might)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AnnounceAsk:
    """One deterministic announcement, ready for execution."""

    message: str
    target: str | None = None  # a room/device/person phrase, or None for the default fan-out
    everywhere: bool = False  # "everyone"/"the whole house" wording


def parse(query: str | None) -> AnnounceAsk | None:
    """One deterministic announcement, or None to let it pass on."""
    text = (query or "").strip()
    if not text or len(text) > 300 or _ASKING.search(text) or _QUESTION.search(text):
        return None
    text = _TRAILING_NOISE.sub("", text).strip()

    if match := _TELL_EVERYONE_RE.match(text):
        message = (match.group("message") or "").strip()
        if len(message) < 2:
            return None
        return AnnounceAsk(message=message, everywhere=True)

    if match := _ANNOUNCE_RE.match(text):
        rest = (match.group("rest") or "").strip()
        target: str | None = None
        message: str | None = None
        if named := _TARGET_RE.match(rest):
            after = named.group("target").strip()
            split = _SEP_RE.search(after)
            if split is None:
                return None  # "announce to the kitchen" with no message separator: the model asks
            target = after[: split.start()].strip()
            message = after[split.end() :].strip()
        else:
            message = _THAT_RE.sub("", rest).strip()
        if len(message) < 2:
            return None
        # "announce to all devices"/"the whole house" is the whole house, any way it is said.
        everywhere = bool(target) and bool(
            re.fullmatch(
                r"(?:all|every|the\s+(?:whole|entire))\s+(?:\w+\s+)*(?:devices?|speakers?|rooms?|house|home|family)", target or "", re.IGNORECASE
            )
        )
        return AnnounceAsk(message=message, target=None if everywhere else target, everywhere=everywhere)
    return None


async def handle(ask: AnnounceAsk, post, creds: dict) -> str | None:
    """Send one announcement through execution's ``/execute/announce``.

    ``post(path, payload)`` returns execution's JSON answer. A FAILURE answer is
    said as it is (execution decided it -- e.g. the whole house is a parent's
    call); a service that does not answer at all comes back as None so the
    caller may fall through.
    """
    payload: dict = {"user_context": creds, "message": ask.message}
    if ask.everywhere:
        payload["everywhere"] = True
    elif ask.target:
        payload["device_name"] = ask.target
    answer = await post("/execute/announce", payload)
    if not isinstance(answer, dict):
        return None
    status = str(answer.get("status") or "").upper()
    if status and status != "SUCCESS":
        message = str(answer.get("message") or "").strip()
        return message or "The announcement did not go through."
    message = str(answer.get("message") or "").strip()
    return message or "Announced."
