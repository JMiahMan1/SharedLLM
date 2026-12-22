"""A gentle daily encouragement inside Beloved, the couple's page.

Beloved is the married couple's end to end encrypted page inside the parents'
private chat (services/gateway/beloved.py). The server cannot read a single
record: it knows only the kind of a record, who wrote it and when, and a
metadata-only activity log of visits and reads. This module works from that
much and nothing more, exactly like the private chat's reply reminders
(services/gateway/private_chat_reminders.py).

For each enrolled couple (the two members of a private chat who pass
``private_chat.is_couple``: one father and one mother), and for each spouse who
has encouragements on, it sends at most one warm line per local day, inside that
spouse's chosen ``encourage_hour`` and never in the quiet hours (22:00 to
07:00). A ``once`` key per user per day means a restart never sends twice.

The choice is made from metadata only, in this order:

a. no heart or note from this spouse in two days or more;
b. the other spouse sent something in the last day that this one has not answered;
c. no visit (``page``) in three days or more;
d. otherwise a rotating feature tip, one per day, cycling a list of at least ten.

The notice is a ``nudge`` to the spouse only, titled ``Beloved`` and linking to
the page, exactly like ``beloved._tell_spouse``. It never names any content and
never mentions how long since they wrote.

``decide`` is a pure function (metadata, now, preferences in; message or None
out) so every rule is unit tested without a network.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from services.common import notify
from services.gateway import beloved_catalog, beloved_studies

log = logging.getLogger("gateway.beloved_encouragements")

#: How often the background worker looks.
CHECK_S = 300
#: The quiet hours: no encouragement inside them.
QUIET_START, QUIET_END = 22, 7
#: No heart or note from this spouse in this many days prompts rule a.
LONELY_DAYS = 2
#: No visit in this many days prompts rule c.
NO_VISIT_DAYS = 3
#: The other spouse's something in this many seconds prompts rule b (a day).
RECENT_S = 86400

#: Feature reminders run at this local hour on alternating days (never in quiet hours).
FEATURE_REMINDER_HOUR = 13

#: Rule d's rotating feature tips, warm and content-free. Loaded from the data catalog.
TIPS = beloved_catalog.feature_tips()


def _encouragement(key: str) -> str:
    return beloved_catalog.encouragement_template(key)


def _feature_tips() -> list[str]:
    return beloved_catalog.feature_tips()


def _env_flag(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name}={raw!r} is not on or off (use 1 or 0).")


#: The whole feature, on by default.
ENABLED = _env_flag("BELOVED_ENCOURAGEMENTS", True)


@dataclass(frozen=True)
class CoupleFacts:
    """Everything the decision needs, in metadata only: no content, ever.

    ``records`` is a list of ``(kind, by, at)`` for every sealed record of the
    couple (hearts, notes, prayers, ideas, days, plans, together and profile).
    ``activity`` is the couple's metadata activity log (page visits and reads).
    ``prefs`` is ``{user: {share_activity, encouragements, encourage_hour}}``.
    ``sent_today`` is the set of users already encouraged today.
    """

    records: list[tuple[str, str, float]]
    activity: list[dict[str, Any]]
    prefs: dict[str, dict[str, Any]]
    sent_today: set[str]


def in_quiet_hours(now: float, tz: ZoneInfo) -> bool:
    """Quiet hours per the shared household rule (services/common/quiet_hours.py):
    the configured window, default 10 PM to 7 AM."""
    from services.common import quiet_hours

    return quiet_hours.is_quiet_hours(now=now, tz=tz)


def _in_encourage_hour(now: float, tz: ZoneInfo, hour: int) -> bool:
    """Whether ``now`` is inside the chosen hour (``hour``:00 to ``hour``:59), local time."""
    local = datetime.fromtimestamp(now, tz)
    if in_quiet_hours(now, tz):
        return False
    return local.hour == hour


def _last_at(facts: CoupleFacts, *, kind: str | None = None, user: str | None = None,
             what: str | None = None) -> float:
    """The newest matching timestamp, or 0 when there is none.

    Records and the activity log are searched separately so a record's time can
    never stand in for an activity entry (or the reverse).
    """
    best = 0.0
    if what is None:
        for k, by, at in facts.records:
            if (kind is None or k == kind) and (user is None or by == user) and isinstance(at, (int, float)):
                best = max(best, float(at))
    if kind is None:
        for entry in facts.activity:
            if what is not None and entry.get("what") != what:
                continue
            if user is not None and entry.get("who") != user:
                continue
            at = entry.get("at")
            if isinstance(at, (int, float)):
                best = max(best, float(at))
    return best


def _tip(facts: CoupleFacts, token: str, today) -> str:
    """A deterministic feature tip for this couple on this day (rule d)."""
    tips = _feature_tips()
    day = int(today.strftime("%Y%m%d"))
    return tips[(day + sum(token.encode())) % len(tips)]


def choose_message(*, facts: CoupleFacts, spouse: str, other: str, other_name: str, now: float,
                   tz: ZoneInfo, token: str, queued_text: str | None = None) -> str | None:
    """The pure decision: which warm line, if any, ``spouse`` is owed now.

    ``other_name`` is the other spouse's display name (the caller knows it; the
    pure function only reads metadata). Returns the message body, or None when
    nothing is due (quiet hours, outside the chosen hour, already encouraged
    today, encouragements off).

    ``queued_text`` is an optional couple-authored encouragement (from the
    love-language encouragement queue) selected by the caller. When present it
    is delivered first, so authored messages take priority over automatic rules.
    """
    pref = facts.prefs.get(spouse) or {}
    if not pref.get("encouragements", True):
        return None
    hour = int(pref.get("encourage_hour", 19))
    if not _in_encourage_hour(now, tz, hour):
        return None
    today = datetime.fromtimestamp(now, tz).date()
    if spouse in facts.sent_today:
        return None

    # queued couple-authored encouragement (love-language encouragement queue)
    if isinstance(queued_text, str) and queued_text.strip():
        return queued_text.strip()

    # a. no heart, note, or gratitude from this spouse in two days or more
    last_love = max(_last_at(facts, kind="heart", user=spouse),
                    _last_at(facts, kind="note", user=spouse),
                    _last_at(facts, kind="gratitude", user=spouse))
    if now - last_love >= LONELY_DAYS * 86400:
        return _encouragement("no_love_recent").format(other_name=other_name)

    # b. the other spouse sent something in the last day this one has not answered
    last_spouse = _last_at(facts, user=spouse)
    for _kind, by, at in facts.records:
        if by != other or not isinstance(at, (int, float)) or now - at > RECENT_S:
            continue
        if at > last_spouse:
            return _encouragement("unanswered_reachout").format(other_name=other_name)

    # c. no visit (activity "page") in three days or more
    last_visit = _last_at(facts, what="page")
    if now - last_visit >= NO_VISIT_DAYS * 86400:
        return _encouragement("no_visit_recent")

    # d. otherwise a rotating feature tip
    return _tip(facts, token, today)


def decide(*, facts: CoupleFacts, spouse: str, other: str, other_name: str, now: float, tz: ZoneInfo,
           token: str, queued_text: str | None = None) -> str | None:
    """Public alias of :func:`choose_message` (the tested, pure decision)."""
    return choose_message(facts=facts, spouse=spouse, other=other, other_name=other_name, now=now, tz=tz,
                          token=token, queued_text=queued_text)


def choose_devotion_message(*, prefs: dict[str, Any], other_name: str, now: float, tz: ZoneInfo,
                            sent_today: bool, study: dict[str, Any] | None = None) -> str | None:
    """Pure decision for the daily morning Beloved verse & Bible study reminder.

    ``study`` is today's cached Calibre book study when the couple has one;
    its reference and title replace the catalog devotion, so the reminder
    names the same study both spouses will find in Beloved.
    """
    if not prefs.get("devotion_reminders", True):
        return None
    if sent_today:
        return None
    local = datetime.fromtimestamp(now, tz)
    if in_quiet_hours(now, tz):
        return None
    hour = int(prefs.get("devotion_hour", 8))
    if local.hour != hour:
        return None
    if isinstance(study, dict):
        ref = str(study.get("scripture_ref") or "").strip()
        title = str(study.get("title") or "").strip()
        if ref and title:
            return _encouragement("devotion_morning").format(ref=ref, title=title, other_name=other_name)
    try:
        devotion = beloved_catalog.devotion_for_day(local.date())
        ref = str(devotion.get("ref") or "").strip()
        title = str(devotion.get("title") or "").strip()
        if ref and title:
            return _encouragement("devotion_morning").format(ref=ref, title=title, other_name=other_name)
    except Exception:
        pass
    return _encouragement("devotion_morning_fallback").format(other_name=other_name)


def choose_feature_message(*, facts: CoupleFacts, spouse: str, now: float, tz: ZoneInfo, token: str,
                           sent_today: bool) -> str | None:
    """Pure decision for rotating feature reminders."""
    pref = facts.prefs.get(spouse) or {}
    if not pref.get("feature_reminders", True):
        return None
    if sent_today:
        return None
    local = datetime.fromtimestamp(now, tz)
    if in_quiet_hours(now, tz):
        return None
    day_no = beloved_catalog.day_number(local.date())
    encourage_off = not pref.get("encouragements", True)
    encourage_hour = int(pref.get("encourage_hour", 19))
    due = (local.hour == FEATURE_REMINDER_HOUR and day_no % 2 == 0) or (encourage_off and local.hour == encourage_hour)
    if not due:
        return None
    return _tip(facts, token, local.date())


# --- The once-per-day claim ---------------------------------------------------


def _claim_key(kind: str, token: str, user: str, today: str) -> str:
    return f"beloved:{kind}:{token}:{user}:{today}"


def _claim_once(r, token: str, user: str, today: str, *, kind: str = "encourage") -> bool:
    """Record today's notice under a ``once`` key so a restart never sends twice."""
    return bool(r.set(_claim_key(kind, token, user, today), "1", nx=True, ex=2 * 86400))


def _release_claim(r, token: str, user: str, today: str, *, kind: str = "encourage") -> None:
    try:
        r.delete(_claim_key(kind, token, user, today))
    except Exception:
        log.warning("[beloved] %s: could not release %s claim for %s", token, kind, user)


def _sent_today(r, token: str, user: str, today: str, *, kind: str = "encourage") -> bool:
    try:
        return bool(r.get(_claim_key(kind, token, user, today)))
    except Exception:
        return False


# --- One pass (the background worker runs it every CHECK_S) -------------------


async def _people_directory(client, identity: str, secret: str) -> dict[str, dict[str, Any]] | None:
    import aiohttp

    try:
        async with client.get(f"{identity.rstrip('/')}/api/users", headers={"X-Internal-Secret": secret},
                              timeout=aiohttp.ClientTimeout(total=15)) as resp:
            users = await resp.json(content_type=None) if resp.status == 200 else None
    except (TimeoutError, aiohttp.ClientError) as exc:
        log.warning("[beloved] encouragements: identity unreachable (%s); skipping this pass", type(exc).__name__)
        return None
    if not isinstance(users, list):
        log.warning("[beloved] encouragements: identity gave no user list; skipping this pass")
        return None
    return {str(u["username"]): u for u in users if isinstance(u, dict) and u.get("username")}


def _household_tz() -> ZoneInfo | None:
    from services.common import household_tz

    try:
        return household_tz.zoneinfo()
    except household_tz.HouseholdTimeZoneError as exc:
        log.error("[beloved] encouragements: %s (none until it is set)", exc)
        return None


async def check_once(client, *, identity: str, secret: str, now: float | None = None) -> int:
    """Look at every enrolled couple once and send the Beloved reminders due. Returns how many went."""
    from services.gateway import beloved, private_chat
    from services.gateway.cache import get_redis

    if not ENABLED:
        return 0
    tz = _household_tz()
    if tz is None:
        return 0
    people = await _people_directory(client, identity, secret)
    if people is None:
        return 0
    try:
        r = get_redis()
    except Exception as exc:
        log.warning("[beloved] encouragements: no redis (%s); skipping this pass", type(exc).__name__)
        return 0
    at = time.time() if now is None else now
    sent = 0
    for chat in await asyncio.to_thread(private_chat.get_store().all):
        token = str(chat.get("token") or "")
        members = [str(m) for m in chat.get("members", [])]
        # Same couple rule as beloved itself: one father and one mother, both still parents.
        if not private_chat.is_couple(chat, people):
            continue
        today = datetime.fromtimestamp(at, tz).strftime("%Y-%m-%d")
        try:
            records = await asyncio.to_thread(beloved.get_store().all, token)
            activity = await asyncio.to_thread(beloved.load_activity, token)
            prefs_state = await asyncio.to_thread(beloved.load_prefs, token)
            sources = await asyncio.to_thread(beloved_studies.load_sources, token)
            study = (await asyncio.to_thread(beloved_studies.load_for_day, token, today)
                     if sources.get("enabled") and sources.get("books") else None)
        except Exception as exc:
            log.warning("[beloved] encouragements: %s unreadable (%s); skipping", token, type(exc).__name__)
            continue
        # Only couples already enrolled in Beloved: they have kept something there or opened it.
        # A father and mother who never used it are never nudged into it.
        if not records and not activity:
            continue
        facts_records = [(str(rec.get("kind") or ""), str(rec.get("by") or ""), rec.get("at", 0)) for rec in records]
        prefs = {m: beloved.prefs_for(prefs_state, m) for m in members}
        sent_today = {m for m in members if _sent_today(r, token, m, today, kind="encourage")}
        for spouse in members:
            other = next((m for m in members if m != spouse), "")
            if not other:
                continue
            other_name = private_chat._display(people.get(other) or {"username": other})
            pref = prefs.get(spouse) or {}

            devotion_sent = await asyncio.to_thread(_sent_today, r, token, spouse, today, kind="devotion")
            devotion_body = await asyncio.to_thread(
                choose_devotion_message, prefs=pref, other_name=other_name, now=at, tz=tz,
                sent_today=devotion_sent, study=study)
            if (devotion_body and study is None and sources.get("enabled") and sources.get("books")
                    and await asyncio.to_thread(
                        _claim_once, r, token, "couple", today, kind="study-generation")):
                from services.gateway import beloved_study_queue, local_ai

                if local_ai.LLM.is_down():
                    try:
                        await beloved_study_queue.request(token, today)
                    except Exception:
                        await asyncio.to_thread(_release_claim, r, token, "couple", today, kind="study-generation")
                else:
                    try:
                        study = await asyncio.wait_for(beloved_studies.generate(token, today), timeout=120)
                    except (beloved_studies.StudyModelUnavailable, TimeoutError):
                        try:
                            await beloved_study_queue.request(token, today)
                        except Exception:
                            await asyncio.to_thread(
                                _release_claim, r, token, "couple", today, kind="study-generation"
                            )
                    except (beloved_studies.StudyUnavailable, HTTPException):
                        pass
                    else:
                        devotion_body = await asyncio.to_thread(
                            choose_devotion_message, prefs=pref, other_name=other_name, now=at, tz=tz,
                            sent_today=devotion_sent, study=study)
            if devotion_body and await asyncio.to_thread(_claim_once, r, token, spouse, today, kind="devotion"):
                if await _send(token, spouse, devotion_body, client=client, secret=secret,
                               tag=f"beloved-devotion:{token}", beloved="today"):
                    sent += 1
                    log.info("[beloved] %s: devotion reminder sent to %s", token, spouse)
                else:
                    await asyncio.to_thread(_release_claim, r, token, spouse, today, kind="devotion")

            facts = CoupleFacts(records=facts_records, activity=activity, prefs=prefs, sent_today=set(sent_today))
            feature_sent = await asyncio.to_thread(_sent_today, r, token, spouse, today, kind="feature")
            feature_body = await asyncio.to_thread(
                choose_feature_message, facts=facts, spouse=spouse, now=at, tz=tz, token=token, sent_today=feature_sent)
            if feature_body and await asyncio.to_thread(_claim_once, r, token, spouse, today, kind="feature"):
                feature_section = beloved_catalog.feature_tip_section(feature_body)
                if await _send(token, spouse, feature_body, client=client, secret=secret,
                               tag=f"beloved-feature:{token}", beloved=feature_section):
                    sent += 1
                    log.info("[beloved] %s: feature reminder sent to %s", token, spouse)
                else:
                    await asyncio.to_thread(_release_claim, r, token, spouse, today, kind="feature")

            queued_entry = await asyncio.to_thread(beloved.next_queued_encouragement, token, spouse)
            queued_text = (queued_entry or {}).get("text") if isinstance(queued_entry, dict) else None
            body = await asyncio.to_thread(decide, facts=facts, spouse=spouse, other=other,
                                           other_name=other_name, now=at, tz=tz, token=token,
                                           queued_text=queued_text)
            if not body:
                continue
            if not await asyncio.to_thread(_claim_once, r, token, spouse, today, kind="encourage"):
                continue
            encourage_section = (
                "today"
                if body == _encouragement("no_visit_recent")
                else beloved_catalog.feature_tip_section(body)
            )
            if await _send(token, spouse, body, client=client, secret=secret, beloved=encourage_section):
                if isinstance(queued_entry, dict) and queued_text and body == str(queued_text).strip():
                    await asyncio.to_thread(
                        beloved.mark_encouragement_sent,
                        token,
                        str(queued_entry.get("id") or ""),
                        spouse,
                        int(at),
                    )
                    log.info("[beloved] %s: delivered queued encouragement to %s", token, spouse)
                else:
                    log.info("[beloved] %s: encouraged %s", token, spouse)
                sent += 1
                sent_today.add(spouse)
            else:
                await asyncio.to_thread(_release_claim, r, token, spouse, today, kind="encourage")
    return sent


async def _send(token: str, user: str, body: str, *, client, secret: str,
                tag: str | None = None, beloved: str | int = 1) -> bool:
    """One content-free Beloved notification to one spouse."""
    target = notify.link("beloved", section=beloved)
    payload = notify.notice(
        user, "nudge", "Beloved", body,
        sender="gateway.beloved_encouragements",
        link=target, priority=4, tag=tag or f"beloved-encourage:{token}", kind="nudge",
        actions=[notify.view_action(target)],
        data={"beloved": True, "private": True, "encouragement": True},
    )
    try:
        return await notify.send(payload, client=client, secret=secret)
    except Exception as exc:
        log.warning("[beloved] encouragements: %s notice not delivered (%s)", token, type(exc).__name__)
        return False


def remove(token: str) -> None:
    """A deleted chat's preferences and activity go with it (the folder is removed by the store)."""
    # The whole beloved/<token> folder is removed by private_chat.Store.remove; nothing extra to do.
    return None
