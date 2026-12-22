"""A private briefing for the couple, read aloud on the voice path.

"Beloved content via the voice path, couple-only" (docs/PENDING_TASKS.md,
Marriage & Beloved). When one of the two spouses says "our briefing" or "the
beloved briefing" to a voice satellite (or asks it in chat), the gateway reads
a short daily briefing aloud instead of paying for a model round trip. The
speaker is resolved by the voice signatures that already ship
(docs/VOICE_RECOGNITION.md): a confident voice match names the person, a
satellite's assigned person answers as them, and anyone else answers as the
non-admin household account. On top of that, this module checks the resolved
person is one of the couple (``private_chat.is_couple``: one father and one
mother, both still parents, in one private chat) before a word is spoken.

What the briefing may say is bounded by the same privacy rule as everything
else in Beloved (services/gateway/beloved.py): **the server never reads a
sealed record**, so the briefing is built only from what the server may
already know:

* today's devotion - the reference and title from the bundled catalog
  (``beloved_catalog.devotion_for_day``), the same daily verse and devotion
  both spouses find in Beloved's Today tab;
* the couple's own daily study for today (``beloved_studies.load_for_day``),
  which the gateway generates and caches itself when they turned the daily
  study on;
* the next queued encouragement written for this spouse by the other one
  (``beloved.next_queued_encouragement``) - the love-language queue is stored
  in clear precisely so the daily picker can deliver it, and reading it to
  its addressee on their own ask is the same delivery;
* how many more kind words are waiting in that queue (a count, never content).

Never here: a sealed record of any kind (a love note, a prayer, an answer, a
marked day, a gratitude), a wedding date, a birthday, a special day's name,
the activity log's reads, or anything a model might invent. Reading a queued
encouragement aloud does not consume it: the daily picker
(``beloved_encouragements``) still delivers the queue at its own pace.

Anyone who is not one of the couple gets ``None`` from :func:`gather`, so the
ask falls through to the ordinary chat path exactly as before and nothing
says the feature exists - the same silence as a Beloved route's 404.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

log = logging.getLogger("gateway.beloved_briefing")

#: A spoken ask is one short sentence; longer is a chat prompt, never a command.
MAX_QUERY_CHARS = 200

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?|alright|jarvis)[,\s]+)*", re.IGNORECASE)
_TRAILING_NOISE = re.compile(
    r"(?:[,\s]+(?:now|please|thanks|thank\s+you|right\s+now|already))*\s*[.!?]*\s*$",
    re.IGNORECASE,
)
#: The word the whole ask turns on.
_BRIEFING = re.compile(r"\bbriefings?\b", re.IGNORECASE)
#: What makes it *their* briefing: "our", "us" or the feature's own name. A bare
#: "briefing" (a mission briefing, a news briefing) is someone else's word and
#: falls through to the model, as does any ask that does not claim it as theirs.
_OURS = re.compile(r"\b(?:our|us|beloved)\b", re.IGNORECASE)


@dataclass(frozen=True)
class BriefingAsk:
    """One spoken request for the couple's private briefing. Nothing in it: the
    ask carries no content and names nobody - who is answered is decided by the
    resolved identity and the couple check, never by the sentence."""


def parse(query: str | None) -> BriefingAsk | None:
    """One deterministic briefing ask, or None to let it pass on.

    Matches "beloved briefing", "our briefing", "read me our daily briefing",
    "what's our briefing" and the same with the Jarvis lead-in and trailing
    politeness. Deliberately narrow: a sentence without "our"/"us"/"beloved"
    next to "briefing" is about some other briefing and is not claimed here.
    """
    text = (query or "").strip()
    if not text or len(text) > MAX_QUERY_CHARS or not _BRIEFING.search(text):
        return None
    text = _TRAILING_NOISE.sub("", _LEAD.sub("", text)).strip()
    if not _OURS.search(text):
        return None
    return BriefingAsk()


def compose(*, name: str, other_name: str, local: datetime, devotion: dict[str, Any] | None,
            study: dict[str, Any] | None, queued: dict[str, Any] | None,
            queued_waiting: int) -> str:
    """The pure composition: every input in, the spoken briefing out.

    ``devotion`` is the catalog's ``{ref, title}`` for the local day, ``study``
    the couple's cached study for that day when they have one (its reference
    and title stand in for the catalog devotion, exactly as the morning
    reminder does), ``queued`` the next encouragement written for the listener
    and ``queued_waiting`` how many more are behind it. No network, no clock,
    no store: every line is unit tested here.
    """
    hour = local.hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    lines = [f"{greeting}, {name}.",
             f"Here is your private Beloved briefing for {local:%A, %B} {local.day}."]

    ref = str((study or {}).get("scripture_ref") or "").strip() if isinstance(study, dict) else ""
    title = str((study or {}).get("title") or "").strip() if isinstance(study, dict) else ""
    is_study = bool(ref and title)
    if not is_study:
        ref = str((devotion or {}).get("ref") or "").strip() if isinstance(devotion, dict) else ""
        title = str((devotion or {}).get("title") or "").strip() if isinstance(devotion, dict) else ""
    if ref and title:
        lines.append(f"Today's couple study is {title}, from {ref}. Read it together in Beloved."
                     if is_study else
                     f"Today's devotion is {title}, from {ref}. Read it together in Beloved.")
    else:
        lines.append("Today's verse and devotion are waiting in Beloved.")

    text = str((queued or {}).get("text") or "").strip() if isinstance(queued, dict) else ""
    if text:
        lines.append(f"And a kind word from {other_name}: {text}")
        if queued_waiting > 0:
            lines.append(f"{other_name} has {queued_waiting} more "
                         f"{'word' if queued_waiting == 1 else 'words'} waiting for you.")

    lines.append("Everything else is waiting in Beloved, in your private chat.")
    return "\n".join(lines)


async def gather(token: str, chat: dict[str, Any], people: dict[str, dict[str, Any]], user: str,
                 *, now: float | None = None) -> str | None:
    """The briefing for one resolved member of a couple chat, or None.

    ``token``/``chat``/``people`` come from the caller's couple resolution
    (``main._beloved_couple_for_user``); the couple rule is checked again here
    so this module never depends on its caller having checked. None means
    "nothing to say": not a member, not a couple, no household time zone, or
    nothing readable - the ask then falls through to the ordinary chat path.
    """
    from services.common import household_tz
    from services.gateway import beloved, beloved_catalog, beloved_studies, private_chat

    members = [str(m) for m in chat.get("members", [])]
    if user not in members or not private_chat.is_couple(chat, people):
        return None
    try:
        tz = household_tz.zoneinfo()
    except household_tz.HouseholdTimeZoneError as exc:
        log.debug("[beloved-briefing] no household time zone (%s); falling through", exc)
        return None

    at = time.time() if now is None else now
    local = datetime.fromtimestamp(at, tz)

    # Today's devotion from the bundled catalog (never a sealed record: the
    # catalog is the same content both spouses see in the Today tab).
    devotion: dict[str, Any] | None = None
    try:
        devotion = beloved_catalog.devotion_for_day(local.date())
    except Exception as exc:
        log.warning("[beloved-briefing] %s: devotion catalog unreadable (%s)", token, type(exc).__name__)

    # The couple's own study for today, when they turned the daily study on and
    # the picker (or an earlier ask) has already generated it. Never generated
    # here: a voice ask must not wait on a model.
    study: dict[str, Any] | None = None
    try:
        sources = await asyncio.to_thread(beloved_studies.load_sources, token)
        if sources.get("enabled") and sources.get("books"):
            study = await asyncio.to_thread(beloved_studies.load_for_day, token,
                                             local.strftime("%Y-%m-%d"))
    except Exception as exc:
        log.warning("[beloved-briefing] %s: study unreadable (%s)", token, type(exc).__name__)

    # The next kind word written for this spouse by the other one, and how many
    # more from the other spouse are queued behind it. Reading it aloud does not
    # consume it.
    queued: dict[str, Any] | None = None
    queued_waiting = 0
    try:
        entries = await asyncio.to_thread(beloved.list_encouragement_queue, token)
        for_me = [e for e in entries if e.get("status") == "queued" and e.get("by") != user]
        queued = for_me[0] if for_me else None
        queued_waiting = max(0, len(for_me) - 1)
    except Exception as exc:
        log.warning("[beloved-briefing] %s: encouragement queue unreadable (%s)", token, type(exc).__name__)
        queued, queued_waiting = None, 0

    other = next((m for m in members if m != user), "")
    name = private_chat._display(people.get(user) or {"username": user})
    other_name = private_chat._display(people.get(other) or {"username": other}) if other else "your spouse"
    try:
        return compose(name=name, other_name=other_name, local=local, devotion=devotion,
                       study=study, queued=queued, queued_waiting=queued_waiting)
    except Exception as exc:
        log.warning("[beloved-briefing] %s: composition failed (%s)", token, type(exc).__name__)
        return None
