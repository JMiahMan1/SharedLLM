# services/execution/handlers/calendar.py
import asyncio
import logging
import re
import time
import urllib.request
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import caldav
import dateparser
import icalendar
import pytz
from icalendar import Calendar

from services.common import household_tz
from services.execution.schemas import CalendarRequest, ExecutionResult

from ..personal_data import resolve_personal_data_provider

log = logging.getLogger("execution.calendar")

# Tests may pin a zone here; otherwise the household zone
# (services/common/household_tz.py), which raises with how to set it.
LOCAL_TZ_NAME: str | None = None


def _local_tz_name() -> str:
    return LOCAL_TZ_NAME or household_tz.zone_name()


# ---------------------------------------------------------------------------
# Calendar access model (docs/CALENDAR.md, Track A).
#
# calendar_type: "family" | "member" | "external_feed" | "private"
#   family      -- household family calendar: everyone views, parents/admins edit
#   member      -- profile/entry mapped to an Identity user: everyone views,
#                  the mapped user and parents/admins edit
#   external_feed -- iCal/Google/etc. subscription: read-only by default
#   private     -- owner-only calendar: only the owner views/edits, no admin access
#
# Parents/admins use the existing Identity role convention: is_admin, or the
# family_role "father"/"mother". No role values are hardcoded beyond those.
# ---------------------------------------------------------------------------
PARENT_ADMIN_ROLES = frozenset({"father", "mother"})


def _is_parent_admin(ctx: Any) -> bool:
    """True when the caller is a parent/administrator under the Identity role
    convention (admin flag, or family_role father/mother)."""
    if getattr(ctx, "is_admin", False):
        return True
    return str(getattr(ctx, "family_role", "") or "").strip().lower() in PARENT_ADMIN_ROLES


def _caller_username(ctx: Any) -> str:
    return str(getattr(ctx, "user", "") or "").strip()


def _match_name(caller: str, name: str | None) -> bool:
    if not caller or not name:
        return False
    return caller.strip().lower() == str(name).strip().lower()


def _member_owner(settings: dict | None, caller: str, label: str | None) -> str | None:
    """Dynamically map a Skylight profile/category label to the Identity user
    who owns that member/profile calendar, via ``calendar_settings.people``.

    Each people entry is ``{id, name, color, accounts}``; ``accounts`` holds the
    calendar ids/emails belonging to that person. The label matches a person's
    name case-insensitively; that person's username handle is the owner. No
    household names are hardcoded -- the mapping comes from settings at runtime.
    """
    if not label:
        return None
    people = (settings or {}).get("people") or []
    label_key = str(label).strip().lower()
    for person in people:
        if not isinstance(person, dict):
            continue
        name = str(person.get("name") or "").strip().lower()
        if name and name == label_key:
            return name
    return None


def calendar_entry_access(ctx: Any, entry: dict) -> dict:
    """Server-side capability metadata for one calendar entry.

    Returns ``{"can_edit", "can_delete", "read_only_reason}``. This is the
    single enforcement point: the UI may hide controls, but every write path
    consults this and refuses writes the caller is not allowed to make.
    """
    caller = _caller_username(ctx).lower()
    is_pa = _is_parent_admin(ctx)
    ctype = str(entry.get("calendar_type") or "").strip().lower()
    owner = str(entry.get("owner") or "").strip().lower()
    read_only = bool(entry.get("read_only"))

    if ctype == "private":
        # Strictly owner-only: no parent/admin content access, ever. A
        # read-only connector (e.g. a subscribed/imported private CalDAV
        # calendar) stays read-only even for its owner.
        if caller and owner == caller:
            if read_only:
                return {
                    "can_edit": False,
                    "can_delete": False,
                    "read_only_reason": "Private calendar is read-only.",
                }
            return {"can_edit": True, "can_delete": True, "read_only_reason": None}
        return {
            "can_edit": False,
            "can_delete": False,
            "read_only_reason": "Private calendar: owner only.",
        }
    if read_only or ctype == "external_feed":
        return {
            "can_edit": False,
            "can_delete": False,
            "read_only_reason": "External feed is read-only.",
        }
    if ctype == "member":
        if caller and owner == caller:
            return {"can_edit": True, "can_delete": True, "read_only_reason": None}
        if is_pa:
            return {"can_edit": True, "can_delete": True, "read_only_reason": None}
        return {
            "can_edit": False,
            "can_delete": False,
            "read_only_reason": "The mapped member and parents/admins only.",
        }
    # family (and unmapped profiles stay family policy: view-all, edit
    # parents/admins only).
    if is_pa:
        return {"can_edit": True, "can_delete": True, "read_only_reason": None}
    return {
        "can_edit": False,
        "can_delete": False,
        "read_only_reason": "Parents/admins only.",
    }


def _classify_calendar(cal: dict, settings: dict | None, caller: str) -> dict:
    """Augment a calendar dict with ``calendar_type``, ``owner`` and ``read_only``,
    derived at runtime from settings and the caller -- never hardcoded."""
    out = dict(cal)
    ctype = str(out.get("calendar_type") or "").strip().lower()
    itype = str(out.get("integration") or out.get("type") or "").strip().lower()

    if itype == "ical" or ctype == "external_feed":
        out["calendar_type"] = "external_feed"
        out["read_only"] = True
    elif itype == "nextcloud" or ctype == "nextcloud":
        # If calendar_type is explicitly set (private/family), respect it.
        # Otherwise, Nextcloud calendars accessed through the caller's
        # personal data provider are the caller's own (private by default).
        if ctype in ("private", "family"):
            out["calendar_type"] = ctype
            if ctype == "private" and caller:
                out["owner"] = caller
        elif caller:
            out["calendar_type"] = "private"
            out["owner"] = caller
        else:
            out["calendar_type"] = "family"
    elif itype == "skylight" or ctype == "skylight":
        out["calendar_type"] = "family"  # per-event person mapping applies at read time
    else:
        out.setdefault("calendar_type", ctype or "family")
    return out


def _event_access(ctx: Any, ev: dict, settings: dict | None, caller: str) -> dict:
    """Capability metadata for a single event, classified by its source."""
    itype = str(ev.get("integration") or "").strip().lower()
    if itype == "ical":
        entry = {"calendar_type": "external_feed", "read_only": True}
        return calendar_entry_access(ctx, entry)
    if itype == "skylight":
        owner = _member_owner(settings, caller, ev.get("person"))
        entry = {"calendar_type": "member" if owner else "family", "owner": owner or ""}
        return calendar_entry_access(ctx, entry)
    ctype = str(ev.get("calendar_type") or "").strip().lower()
    if ctype == "private":
        # Events from a private CalDAV connector already carry their owner and
        # read_only flag: preserve them instead of overwriting connector
        # metadata with a fresh classification.
        entry = {
            "calendar_type": "private",
            "owner": str(ev.get("owner") or caller),
            "read_only": bool(ev.get("read_only")),
        }
        return calendar_entry_access(ctx, entry)
    # nextcloud: classify by the calendar it lives on
    cal_name = str(ev.get("calendar") or "")
    entry = _classify_calendar(
        {"integration": "nextcloud", "name": cal_name, "calendar_type": ev.get("calendar_type")},
        settings,
        caller,
    )
    return calendar_entry_access(ctx, entry)


def _is_mapped_member(settings: dict | None, caller: str) -> bool:
    """True when the caller's username matches a person in ``calendar_settings.people``,
    i.e. the caller is a dynamically mapped Skylight profile member."""
    if not caller:
        return False
    people = (settings or {}).get("people") or []
    caller_key = caller.strip().lower()
    for person in people:
        if not isinstance(person, dict):
            continue
        name = str(person.get("name") or "").strip().lower()
        if name and name == caller_key:
            return True
    return False


def _write_access_for(ctx: Any, settings: dict | None, caller: str, integration: str) -> dict:
    """Server-side write access for the default calendar of an integration.

    This is the up-front enforcement point for ``add``: the caller may only
    write to an integration's default calendar when the access model allows it.
    ``ical`` is always read-only; the caller's own nextcloud calendar is their
    private calendar (owner-only); Skylight member/profile entries are editable
    by the mapped Identity user plus parents/admins, while the family calendar
    is parents/admins only.
    """
    integration = str(integration or "").strip().lower()
    if integration == "ical":
        return {"can_edit": False, "can_delete": False, "read_only_reason": "External feed is read-only."}
    if integration == "skylight":
        # Skylight member/profile entries: the mapped member and parents/admins.
        # Family entries (no mapped owner): parents/admins only.
        if _is_parent_admin(ctx):
            return {"can_edit": True, "can_delete": True, "read_only_reason": None}
        if _is_mapped_member(settings, caller):
            return {"can_edit": True, "can_delete": True, "read_only_reason": None}
        return {
            "can_edit": False,
            "can_delete": False,
            "read_only_reason": "Parents/admins or the mapped member only.",
        }
    if integration == "nextcloud":
        # The caller's own nextcloud calendar is their private calendar: only
        # they may write to it (no parent/admin reach into a private calendar).
        return calendar_entry_access(ctx, {"calendar_type": "private", "owner": caller or ""})
    if _names_private_target(integration):
        # Explicit private-connector targets: owner-only by construction
        # (connectors are built from the caller's own settings and scoped to
        # the caller). Refuse when nothing is configured or everything is
        # read-only, instead of falling through to family policy.
        connectors = _private_connectors_for_kind(settings, caller, integration)
        if not connectors:
            return {
                "can_edit": False,
                "can_delete": False,
                "read_only_reason": "No private calendar is configured for that target.",
            }
        if all(c.read_only for c in connectors):
            return {
                "can_edit": False,
                "can_delete": False,
                "read_only_reason": "Private calendar is read-only.",
            }
        return {"can_edit": True, "can_delete": True, "read_only_reason": None}
    return calendar_entry_access(ctx, {"calendar_type": "family"})


def _event_dedupe_key(ev: dict) -> tuple[str, str]:
    """Key used to spot near-duplicate events across sources: same title and
    start day. Titles are normalized (case/whitespace) so the same event
    entered on Skylight and Nextcloud collapses to one agenda entry."""
    summary = re.sub(r"\s+", " ", str(ev.get("summary") or "")).strip().lower()
    start = str(ev.get("start_time") or "")
    return (summary, start[:10])


def _dedupe_events(
    events: list[dict], settings: dict | None, priority_wins: bool | None
) -> list[dict]:
    """Collapse cross-source near-duplicates using configured priority.

    ``calendar_settings.priority`` maps integration name -> rank (lower wins).
    When ``priority_wins`` is set, duplicate events keep the highest-priority
    source and note the others; otherwise every source's copy is shown. Never
    hardcodes a priority -- it always comes from the user's settings.
    """
    if not events:
        return events
    priority = (settings or {}).get("priority") or {}
    groups: dict[tuple[str, str], list[dict]] = {}
    for ev in events:
        groups.setdefault(_event_dedupe_key(ev), []).append(ev)
    out: list[dict] = []
    for group in groups.values():
        if len(group) == 1:
            out.append(group[0])
            continue
        if priority_wins:
            group.sort(key=lambda e: priority.get(str(e.get("integration") or ""), 100))
            winner = dict(group[0])
            winner["duplicate_sources"] = [str(e.get("integration") or "") for e in group[1:]]
            out.append(winner)
        else:
            out.extend(group)
    out.sort(key=lambda e: e.get("start_time") or "")
    return out


def _get_local_tz():
    return pytz.timezone(_local_tz_name())


def _localize(dt: datetime) -> datetime:
    """A naive wall-clock time in the household's zone, made aware.

    pytz zones must be attached with ``localize``: ``replace(tzinfo=...)``
    picks the zone's local mean time (e.g. -07:28), which put
    every event added from the app 28 minutes late and turned all-day events
    into 12:28 AM appointments.
    """
    return _get_local_tz().localize(dt.replace(tzinfo=None))


def _normalize_event_time(dt_value):
    """Converts ANY event time to AWARE local time."""
    local_tz = _get_local_tz()
    if isinstance(dt_value, datetime):
        if dt_value.tzinfo is None:
            return dt_value.replace(tzinfo=UTC).astimezone(local_tz)
        return dt_value.astimezone(local_tz)
    elif isinstance(dt_value, date):
        return _localize(datetime.combine(dt_value, datetime.min.time()))
    return None


#: Longest window one read may ask for (the agenda shows 60 days, a month grid 42).
MAX_READ_DAYS = 120
#: Most occurrences one repeating event may contribute to a read.
MAX_OCCURRENCES = 400

#: A simple recurrence is weekly on a weekday: ``"weekly:<weekday>"`` (a bare
#: weekday name also works). Maps onto an iCalendar ``FREQ=WEEKLY;BYDAY=..``.
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_RRULES_BY_WEEKDAY = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


def _rrule_value(recurrence: str | None) -> str | None:
    """``"weekly:monday"`` -> ``"FREQ=WEEKLY;BYDAY=MO"``; anything else -> None.

    The household asked for simple recurrences only, so anything but a weekly
    on a named weekday is refused rather than guessed at.
    """
    if not recurrence:
        return None
    freq, sep, day = str(recurrence).strip().lower().partition(":")
    if not sep or freq != "weekly":
        return None
    key = re.sub(r"[^a-z]", "", day)
    for index, name in enumerate(WEEKDAYS, start=1):
        if key.startswith(name[:3]):
            return f"FREQ=WEEKLY;BYDAY={_RRULES_BY_WEEKDAY[index - 1]}"
    return None


#: Family members are not e-mail addresses, but RFC 5545 demands a cal-address
#: on an ATTENDEE line, so the family copy of an event carries the household's
#: own address domain. The real invitation reaches them through notices (the
#: game-night invite with its Join / Can't make it buttons); the calendar line
#: is so everyone's calendar shows who is invited.
ATTENDEE_DOMAIN = "jarvisos.app"


def _attendees_value(attendees: list[str] | None) -> list[icalendar.vCalAddress]:
    """Family member ids as ATTENDEE values (``ATTENDEE;CN=Sam:mailto:...``)."""
    if not attendees:
        return []
    values: list[Any] = []
    for member in attendees:
        name = re.sub(r"\s+", "", str(member or ""))
        if not name:
            continue
        attendee = icalendar.vCalAddress(f"mailto:{name.lower()}@{ATTENDEE_DOMAIN}")
        attendee.params["CN"] = str(member)
        values.append(attendee)
    return values



def _parse_bound(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else _localize(dt)


def _read_window(req: CalendarRequest) -> tuple[datetime, datetime]:
    """The window a read covers: the caller's range, else yesterday..+7 days."""
    lo, hi = _parse_bound(req.range_start), _parse_bound(req.range_end)
    if lo and hi and hi > lo:
        return lo, min(hi, lo + timedelta(days=MAX_READ_DAYS))
    now = datetime.now(_get_local_tz())
    return now - timedelta(days=1), now + timedelta(days=7)


def _occurrences(ve, lo: datetime, hi: datetime) -> list[tuple[datetime, datetime | None]]:
    """(start, end) of every occurrence of a VEVENT that starts inside [lo, hi].

    A repeating event (RRULE/RDATE, minus EXDATE) is expanded; reading only
    DTSTART showed a weekly practice once, on the week it was first created.
    """
    raw = ve.dtstart.value
    start = _normalize_event_time(raw)
    if start is None:
        return []
    end = _normalize_event_time(ve.dtend.value) if hasattr(ve, "dtend") else None
    if end is None and hasattr(ve, "duration"):
        with suppress(Exception):
            end = start + ve.duration.value
    length = (end - start) if end else None

    rset = None
    if hasattr(ve, "rrule") or hasattr(ve, "rdate"):
        with suppress(Exception):
            rset = ve.getrruleset(addRDate=True)
    if rset is None:
        return [(start, end)] if lo <= start <= hi else []

    all_day = isinstance(raw, date) and not isinstance(raw, datetime)
    aware = isinstance(raw, datetime) and raw.tzinfo is not None
    if aware:
        a, b = lo, hi
    elif all_day:
        # vobject expands a DATE start as naive local midnights.
        local_tz = _get_local_tz()
        a, b = lo.astimezone(local_tz).replace(tzinfo=None), hi.astimezone(local_tz).replace(tzinfo=None)
    else:
        # Floating times are read as UTC, the same as a single event's.
        a, b = lo.astimezone(UTC).replace(tzinfo=None), hi.astimezone(UTC).replace(tzinfo=None)
    out: list[tuple[datetime, datetime | None]] = []
    for occ in rset.xafter(a, count=MAX_OCCURRENCES, inc=True):
        if occ > b:
            break
        s = _localize(occ) if all_day else _normalize_event_time(occ)
        out.append((s, s + length if length else None))
    return out


# Integration resolution (runtime-derived, never hardcoded)
# Cache last-known Skylight configuration so a transient identity/host blip
# (which makes resolve_first_user() throw) doesn't silently disable Skylight.
_SKYLIGHT_CONFIG_CACHE: dict = {"enabled": None, "ts": 0.0}
_SKYLIGHT_CONFIG_TTL = 300  # seconds

# Per-source health to detect "soft" outages: a source that usually returns
# events but now returns an empty payload (without raising) is soft-unavailable.
_SOURCE_HEALTH: dict[str, dict] = {}  # type -> {"last_non_empty": float, "last_count": int}


async def _resolve_calendar_integrations(req: CalendarRequest, availability: dict | None = None) -> list[dict]:
    """Build the live list of calendar integrations for this user.

    `enabled` = configured (credentials/URLs present, not disabled) and is
    intentionally STABLE across transient backend blips. `available` = reachable
    right now (set from a live read; defaults to enabled when unknown). A source
    that is enabled but temporarily unavailable stays VISIBLE (greyed) so the UI
    can show a notice and keep retrying, instead of silently disappearing.
    """
    settings = (req.user_context.calendar_settings or {}) if getattr(req.user_context, "calendar_settings", None) else {}
    disabled = set(settings.get("disabled") or [])

    provider = resolve_personal_data_provider(req.user_context)
    nc_enabled = provider is not None and "nextcloud" not in disabled

    sk_enabled = False
    sk_error = None
    if "skylight" not in disabled:
        try:
            from services.execution.main import _skylight_configured

            configured = await _skylight_configured(req.user_context.user)
            _SKYLIGHT_CONFIG_CACHE["enabled"] = configured
            _SKYLIGHT_CONFIG_CACHE["ts"] = time.time()
            sk_enabled = configured
        except Exception as e:
            # Transient failure (identity/host blip). Fall back to last-known
            # config if recent so Skylight isn't dropped mid-outage.
            cached = _SKYLIGHT_CONFIG_CACHE
            if cached["enabled"] is not None and (time.time() - cached["ts"]) < _SKYLIGHT_CONFIG_TTL:
                sk_enabled = cached["enabled"]
                sk_error = "configuration temporarily unreachable"
            else:
                sk_enabled = False
                sk_error = str(e)[:120]

    ical_urls = [u for u in (settings.get("ical_urls") or []) if u]
    ical_visibility = (settings or {}).get("ical_feed_visibility") or {}
    if not isinstance(ical_visibility, dict):
        ical_visibility = {}

    def _ical_feed_visible(url: str, idx: int) -> bool:
        """An iCal feed is visible unless explicitly hidden in settings."""
        val = ical_visibility.get(url, ical_visibility.get(str(idx), True))
        return bool(val)

    ical_enabled = bool(ical_urls) and "ical" not in disabled and any(
        _ical_feed_visible(url, idx) for idx, url in enumerate(ical_urls)
    )

    caller = _caller_username(req.user_context)
    private_connectors = _private_calendar_connectors(settings, caller)
    private_enabled = bool(private_connectors) and "private_calendars" not in disabled

    def _mk(t: str, en: bool, writable: bool, **extra: object) -> dict:
        av = (availability or {}).get(t)
        info: dict = {"type": t, "enabled": en, "writable": writable, "provides_calendar": True, **extra}
        if av is not None:
            info["available"] = av.get("available", en)
            if av.get("error"):
                info["error"] = av["error"]
            if av.get("soft"):
                info["soft"] = True
        else:
            info["available"] = en  # optimistic when not yet probed
        return info

    return [
        _mk("nextcloud", nc_enabled, True),
        _mk("skylight", sk_enabled, True, **({"error": sk_error} if sk_error else {})),
        _mk("ical", ical_enabled, False, urls=ical_urls),
        _mk("private_calendars", private_enabled, any(c.read_only is False for c in private_connectors)),
    ]


def _default_integration(integrations: list[dict], settings: dict) -> tuple[str | None, bool]:
    """Pick the default integration: runtime-derived, never hardcoded.

    - explicit stored default (if still enabled)
    - else auto-default to the ONLY enabled calendar integration
    - else first by priority, and signal the UI to prompt (needs_default_choice)
    """
    enabled = [i for i in integrations if i["enabled"] and i["provides_calendar"]]
    if not enabled:
        return None, False

    default = settings.get("default")
    if default and any(i["type"] == default and i["enabled"] for i in integrations):
        return default, False

    if len(enabled) == 1:
        return enabled[0]["type"], False

    priority = settings.get("priority") or {}
    enabled.sort(key=lambda i: priority.get(i["type"], 100))
    return enabled[0]["type"], True


# Per-integration readers (each returns normalized event dicts)
# Normalized event shape consumed by UpcomingEventsWidget.parseEvent plus an
# `integration` tag for the merged-agenda UI:
#   { integration, summary, start_time(ISO-8601), end_time?, location?, calendar? }


def _is_noise_calendar(cal) -> bool:
    """Generated calendars (birthdays, contacts, holidays) are not the family's."""
    return any(x in (cal.name or "").lower() for x in ("birthday", "contact", "holiday"))


def _nextcloud_list_calendars(client):
    try:
        calendars = client.principal().calendars()
    except Exception:
        return []
    return [(cal.url, cal.name) for cal in calendars if not _is_noise_calendar(cal)]


def _nextcloud_event_by_uid(client, uid: str):
    """The calendar object holding the event with this UID, or None."""
    for cal in client.principal().calendars():
        if _is_noise_calendar(cal):
            continue
        try:
            return cal.event_by_uid(uid)
        except Exception:
            continue
    return None


def _nextcloud_event_by_uid_with_cal(client, uid: str):
    """The (event, calendar_name) for the event with this UID, or (None, None)."""
    for cal in client.principal().calendars():
        if _is_noise_calendar(cal):
            continue
        try:
            ev = cal.event_by_uid(uid)
            if ev is not None:
                return ev, str(cal.name or "")
        except Exception:
            continue
    return None, None


def _apply_update(ve, summary: str | None, start_time: str | None) -> None:
    """Retitle and/or move one VEVENT; a moved event keeps its length."""
    if summary:
        if hasattr(ve, "summary"):
            ve.summary.value = summary
        else:
            ve.add("summary").value = summary
    if start_time:
        dt = dateparser.parse(start_time)
        if dt is None:
            raise ValueError(f"Could not parse date: {start_time}")
        if dt.tzinfo is None:
            dt = _localize(dt)
        old_start = _normalize_event_time(ve.dtstart.value)
        old_end = _normalize_event_time(ve.dtend.value) if hasattr(ve, "dtend") else None
        if old_start and old_end:
            ve.dtend.value = dt + (old_end - old_start)
        ve.dtstart.value = dt


def _nextcloud_search_one(client, cal_url, cal_name, lo, hi):
    try:
        c = caldav.Calendar(client=client, url=cal_url)
        # NOTE: caldav's server-side time-range filter (start=/end=) is
        # unreliable here -- it silently returns 0 results for valid windows.
        # Fetch all VEVENTs for the calendar and filter in Python instead.
        events = c.search(event=True)
        out = []
        for ev in events:
            try:
                ve = ev.vobject_instance.vevent
            except Exception:
                continue
            if not hasattr(ve, "dtstart"):
                continue
            # Only occurrences inside the requested window (calendars hold
            # years of history; a repeating event is expanded into it).
            occurrences = _occurrences(ve, lo, hi)
            if not occurrences:
                continue
            raw = ve.dtstart.value
            attendees: list[str] = []
            try:
                for attendee in getattr(ve, "attendee_list", []) or []:
                    value = getattr(attendee, "value", attendee)
                    if value:
                        attendees.append(str(value))
            except Exception:
                attendees = []
            rrule = None
            if hasattr(ve, "rrule"):
                rule = ve.rrule
                rrule = str(getattr(rule, "value", rule))
            base = {
                "integration": "nextcloud",
                # The UID is what edit and delete act on: matching on the title
                # changed or removed every event that shared a word with it.
                "id": str(ve.uid.value) if hasattr(ve, "uid") else None,
                "summary": (ve.summary.value if hasattr(ve, "summary") else "No Summary"),
                "description": (
                    str(ve.description.value) if hasattr(ve, "description") else None
                ),
                "location": ve.location.value if hasattr(ve, "location") else None,
                "calendar": cal_name,
                "attendees": attendees,
                "organizer": (
                    str(ve.organizer.value) if hasattr(ve, "organizer") else None
                ),
                "status": str(ve.status.value) if hasattr(ve, "status") else None,
                "url": str(ve.url.value) if hasattr(ve, "url") else None,
                "uid": str(ve.uid.value) if hasattr(ve, "uid") else None,
                "rrule": rrule,
                "all_day": isinstance(raw, date) and not isinstance(raw, datetime),
                "recurring": hasattr(ve, "rrule"),
            }
            for start_dt, end_dt in occurrences:
                out.append({
                    **base,
                    "start_time": start_dt.isoformat(),
                    "end_time": end_dt.isoformat() if end_dt else None,
                })
        return out
    except Exception:
        return []


async def _read_nextcloud(req: CalendarRequest, lo, hi) -> list[dict]:
    provider = resolve_personal_data_provider(req.user_context)
    if not provider:
        return []
    try:
        client = provider.calendar_client()
    except Exception:
        return []

    loop = asyncio.get_running_loop()
    try:
        targets = await asyncio.wait_for(loop.run_in_executor(None, _nextcloud_list_calendars, client), timeout=8)
    except Exception:
        return []

    async def _search(cal_url, cal_name):
        try:
            return await asyncio.wait_for(
                loop.run_in_executor(None, _nextcloud_search_one, client, cal_url, cal_name, lo, hi),
                timeout=6,
            )
        except Exception:
            return []

    results = await asyncio.gather(*(_search(u, n) for u, n in targets), return_exceptions=True)
    events: list[dict] = []
    for r in results:
        if isinstance(r, list):
            events.extend(r)
    return events


def _ical_url_label(url: str, idx: int) -> str:
    """A safe display label for an iCal URL (never expose credentials/query)."""
    try:
        host = (urlparse(str(url)).hostname or "iCal").strip()
    except Exception:
        host = "iCal"
    return f"{host} iCal {idx + 1}"


def _ical_calendar_catalog(settings: dict) -> list[dict]:
    urls = [u for u in (settings.get("ical_urls") or []) if u]
    visibility = (settings or {}).get("ical_feed_visibility") or {}
    if not isinstance(visibility, dict):
        visibility = {}
    out: list[dict] = []
    for idx, url in enumerate(urls):
        val = visibility.get(url, visibility.get(str(idx), True))
        if not bool(val):
            continue
        label = _ical_url_label(str(url), idx)
        out.append({
            "id": f"ical:{idx}",
            "display_name": label,
            "name": label,
            "integration": "ical",
            "type": "ical",
            "capabilities": {"read": True, "write": False, "delete": False},
            "visible": True,
        })
    return out


def _skylight_calendar_names(result: dict) -> tuple[dict[str, str], dict[str, list[str]]]:
    calendars: dict[str, str] = {}
    by_account: dict[str, list[str]] = {}
    if not isinstance(result, dict):
        return calendars, by_account
    for inc in result.get("included") or []:
        if inc.get("type") != "calendar_account":
            continue
        account_id = str(inc.get("id") or "")
        attrs = inc.get("attributes") or {}
        for cal in attrs.get("active_calendars") or []:
            if not isinstance(cal, dict):
                continue
            cid = cal.get("id")
            name = cal.get("name") or cal.get("display_name") or cal.get("summary")
            if cid is not None and name:
                calendars[str(cid)] = str(name)
                if account_id:
                    by_account.setdefault(account_id, []).append(str(name))
    return calendars, by_account


async def _skylight_event_person_label(session, event_id: str) -> str | None:
    """Fetch a Skylight event and return its person/category label, or None.

    Used to resolve the mapped owner of a Skylight event for per-event
    authorization on update/delete.
    """
    from services.execution.main import _skylight_request
    try:
        result = await _skylight_request(session, "GET", f"/calendar_events/{event_id}")
    except Exception:
        return None
    if not isinstance(result, dict):
        return None
    data = result.get("data")
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict):
        return None
    rels = data.get("relationships") or {}
    cat_data = (rels.get("categories") or {}).get("data")
    if isinstance(cat_data, dict):
        cat_data = [cat_data]
    if not isinstance(cat_data, list):
        cat_data = []
    included = result.get("included") or []
    categories: dict[str, str] = {}
    for inc in included:
        if inc.get("type") == "category" and inc.get("id") is not None:
            categories[str(inc.get("id"))] = str((inc.get("attributes") or {}).get("label") or "")
    labels = []
    for c in cat_data:
        if isinstance(c, dict) and c.get("id") is not None:
            label = categories.get(str(c.get("id")))
            if label:
                labels.append(label)
    return ", ".join(labels) if labels else None


async def _skylight_calendar_catalog(req) -> list[dict]:
    from services.execution.main import _get_skylight_session, _skylight_request
    session = await _get_skylight_session(req.user_context.user)
    if not session:
        return []
    today = datetime.now(_get_local_tz()).date()
    params = {
        "date_min": (today - timedelta(days=1)).isoformat(),
        "date_max": (today + timedelta(days=1)).isoformat(),
        "timezone": _local_tz_name(),
    }
    result = await _skylight_request(session, "GET", "/calendar_events", params=params)
    if not isinstance(result, dict):
        return []
    calendars, _ = _skylight_calendar_names(result)
    out: list[dict] = []
    for cid, name in sorted(calendars.items(), key=lambda kv: kv[1].lower()):
        out.append({
            "id": cid,
            "display_name": name,
            "name": name,
            "integration": "skylight",
            "type": "skylight",
            "capabilities": {"read": True, "write": True, "delete": True},
        })
    return out


async def _read_skylight(req, lo, hi):
    from services.execution.main import _get_skylight_session, _skylight_request
    """Events from Skylight's calendar, filtered to the requested window."""
    session = await _get_skylight_session(req.user_context.user)
    if not session:
        return []
    params = {
        "date_min": (lo.date() - timedelta(days=1)).isoformat(),
        "date_max": (hi.date() + timedelta(days=1)).isoformat(),
        "timezone": _local_tz_name(),
    }
    result = await _skylight_request(session, "GET", "/calendar_events", params=params)
    if not isinstance(result, dict) or "data" not in result:
        session = await _get_skylight_session(req.user_context.user)
        if session:
            result = await _skylight_request(session, "GET", "/calendar_events", params=params)
    if not isinstance(result, dict):
        return []
    data = result.get("data", [])
    categories = {
        str(inc.get("id")): (inc.get("attributes") or {}).get("label")
        for inc in (result.get("included") or [])
        if inc.get("type") == "category" and inc.get("id") is not None
    }
    calendar_names, by_account = _skylight_calendar_names(result)
    local_tz = _get_local_tz()

    def _parse_ts(value: Any) -> datetime | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        try:
            if len(text) == 10 and text[4] == "-" and text[7] == "-":
                return _localize(datetime.combine(date.fromisoformat(text), datetime.min.time()))
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            return _localize(dt)
        return dt.astimezone(local_tz)

    out: list[dict] = []
    for ev in data:
        attrs = ev.get("attributes", {}) or {}
        start = attrs.get("starts_at")
        if not start:
            continue
        all_day = bool(attrs.get("all_day"))
        start_dt = _parse_ts(start)
        end_dt = _parse_ts(attrs.get("ends_at"))
        if start_dt is not None:
            if end_dt is None or (all_day and end_dt <= start_dt):
                end_dt = start_dt + timedelta(days=1) if all_day else start_dt
            if end_dt < lo or start_dt > hi:
                continue
        rels = ev.get("relationships") or {}
        cat_data = (rels.get("categories") or {}).get("data")
        if isinstance(cat_data, dict):
            cat_data = [cat_data]
        if not isinstance(cat_data, list):
            cat_data = []
        if not cat_data:
            single = ((rels.get("category") or {}).get("data") or {})
            if isinstance(single, dict) and single.get("id") is not None:
                cat_data = [single]
        person_labels = [
            categories.get(str(c.get("id")))
            for c in cat_data
            if isinstance(c, dict) and categories.get(str(c.get("id")))
        ]
        person = ", ".join(person_labels) if person_labels else None
        account_data = (rels.get("calendar_account") or {}).get("data") or {}
        account_id = str(account_data.get("id")) if isinstance(account_data, dict) and account_data.get("id") is not None else ""
        calendar_id = attrs.get("calendar_id")
        cal_name = calendar_names.get(str(calendar_id)) if calendar_id is not None else None
        if not cal_name and account_id and len(by_account.get(account_id, [])) == 1:
            cal_name = by_account[account_id][0]
        if not cal_name and len(calendar_names) == 1:
            cal_name = next(iter(calendar_names.values()))
        calendar_label = cal_name or (str(calendar_id) if calendar_id is not None else "Skylight")
        item = {
            "id": ev.get("id"),
            "integration": "skylight",
            "summary": attrs.get("summary") or "Event",
            "description": attrs.get("description") or None,
            "start_time": start,
            "end_time": attrs.get("ends_at"),
            "location": attrs.get("location") or None,
            "calendar": calendar_label,
            "calendar_id": str(calendar_id) if calendar_id is not None else None,
            "person": person,
            "attendees": attrs.get("invited_emails") or None,
            "organizer": attrs.get("owner_email") or None,
            "status": attrs.get("status") or None,
            "url": attrs.get("url") or None,
            "uid": attrs.get("uid") or None,
            "recurring": bool(attrs.get("recurring")),
            "rrule": attrs.get("rrule") or None,
            "recurrence": attrs.get("recurring_config") or attrs.get("rrule") or None,
            "timezone": attrs.get("timezone") or None,
            "all_day": all_day,
        }
        if attrs.get("lat") is not None and attrs.get("lng") is not None:
            item["lat"] = attrs.get("lat")
            item["lon"] = attrs.get("lng")
        out.append(item)
    return out


def _fetch_ics(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "SharedLLM/1.0"})
    with urllib.request.urlopen(request, timeout=10) as r:
        return r.read().decode("utf-8", "replace")


def _parse_ics(text: str, lo: datetime, hi: datetime, calendar_name: str = "ical") -> list[dict]:
    """Events from one iCal payload inside ``[lo, hi]``, with safe, useful fields."""
    try:
        cal = Calendar.from_ical(text)
    except Exception:
        return []
    local_tz = _get_local_tz()
    out: list[dict] = []
    for comp in cal.walk("VEVENT"):
        dt = comp.get("dtstart")
        if dt is None:
            continue
        val = dt.dt
        all_day = isinstance(val, date) and not isinstance(val, datetime)
        if isinstance(val, datetime):
            start = val if val.tzinfo else val.replace(tzinfo=UTC).astimezone(local_tz)
        elif isinstance(val, date):
            start = _localize(datetime.combine(val, datetime.min.time()))
        else:
            continue
        if not (lo <= start <= hi):
            continue
        end = comp.get("dtend")
        end_dt = None
        if end and isinstance(end.dt, datetime):
            end_dt = end.dt if end.dt.tzinfo else end.dt.replace(tzinfo=UTC).astimezone(local_tz)
        elif end and isinstance(end.dt, date):
            end_dt = _localize(datetime.combine(end.dt, datetime.min.time()))
        def _text(key: str, _comp: Any = comp) -> str | None:
            value = _comp.get(key)
            if value is None:
                return None
            text = str(value).strip()
            return text or None
        raw_attendees = comp.get("ATTENDEE")
        if raw_attendees is None:
            attendees: list[str] | None = None
        elif isinstance(raw_attendees, (list, tuple)):
            attendees = [str(a).strip() for a in raw_attendees if str(a).strip()] or None
        else:
            attendees = [str(raw_attendees).strip()] if str(raw_attendees).strip() else None
        rrule_prop = comp.get("RRULE")
        rrule = None
        if rrule_prop is not None:
            try:
                rrule = rrule_prop.to_ical().decode("utf-8", "replace")
            except Exception:
                rrule = str(rrule_prop)
        out.append({
            "integration": "ical",
            "id": _text("UID"),
            "summary": _text("SUMMARY") or "Event",
            "description": _text("DESCRIPTION"),
            "attendees": attendees,
            "organizer": _text("ORGANIZER"),
            "status": _text("STATUS"),
            "url": _text("URL"),
            "start_time": start.isoformat(),
            "end_time": end_dt.isoformat() if end_dt else None,
            "location": _text("LOCATION"),
            "calendar": calendar_name,
            "calendar_id": calendar_name,
            "all_day": all_day,
            "recurring": rrule is not None,
            "rrule": rrule,
        })
    return out


async def _read_ical(req, lo, hi) -> list[dict]:
    settings = (req.user_context.calendar_settings or {}) if getattr(req.user_context, "calendar_settings", None) else {}
    urls = [u for u in (settings.get("ical_urls") or []) if u]
    if not urls:
        return []
    visibility = (settings or {}).get("ical_feed_visibility") or {}
    if not isinstance(visibility, dict):
        visibility = {}
    loop = asyncio.get_running_loop()
    out: list[dict] = []
    for idx, url in enumerate(urls):
        val = visibility.get(url, visibility.get(str(idx), True))
        if not bool(val):
            continue
        label = _ical_url_label(str(url), idx)
        try:
            text = await loop.run_in_executor(None, _fetch_ics, url)
            out.extend(_parse_ics(text, lo, hi, label))
        except Exception:
            continue
    return out


def _private_calendar_connectors(settings: dict | None, caller: str) -> list:
    """Build per-user private CalDAV connectors from ``calendar_settings.private_calendars``.

    Each entry is ``{kind, base_url, username, password, read_only?}``. Credentials
    come from runtime settings (Identity encrypted fields / secret store) -- never
    hardcoded here. Connectors are scoped to the caller (owner-only).
    """
    from ..calendar_connectors import CalendarConnector, connector_for

    if not caller:
        return []
    entries = (settings or {}).get("private_calendars") or []
    if not isinstance(entries, list):
        return []
    connectors: list[CalendarConnector] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "caldav").strip().lower()
        base_url = str(entry.get("base_url") or "").strip()
        username = str(entry.get("username") or "").strip()
        password = str(entry.get("password") or "").strip()
        read_only = bool(entry.get("read_only", False))
        if not (base_url and username and password):
            continue
        try:
            connectors.append(connector_for(kind, caller, base_url, username, password, read_only=read_only))
        except ValueError:
            continue
    return connectors


#: The integration name that groups all of a caller's private CalDAV
#: connectors (also used as the integrations-list entry type).
PRIVATE_GROUP = "private_calendars"

#: Connector kinds that exist ONLY as private CalDAV connectors -- they never
#: belong to the personal-data provider path, so naming one is an explicit
#: private write target.
_PRIVATE_ONLY_KINDS = frozenset({"mailcow", "sogo", "caldav"})


def _names_private_target(integration: str) -> bool:
    """True when an integration name explicitly targets private CalDAV
    connectors (the private group, or a private-only connector kind)."""
    itype = str(integration or "").strip().lower()
    return itype == PRIVATE_GROUP or itype in _PRIVATE_ONLY_KINDS


def _private_connectors_for_kind(settings: dict | None, caller: str, integration: str) -> list:
    """The caller's private connectors matching an explicit private target:
    all of them for the private group, or just the ones of that kind."""
    connectors = _private_calendar_connectors(settings, caller)
    itype = str(integration or "").strip().lower()
    if itype == PRIVATE_GROUP:
        return connectors
    return [c for c in connectors if c.kind == itype]


def _private_connector_unavailable(connector) -> str | None:
    """Why a private-connector write must be refused, or None when allowed.

    Private connectors are built from the CALLER's own settings and are scoped
    to the caller (owner-only by construction); a read-only connector is never
    writable, for anyone.
    """
    if connector is None:
        return "No private calendar matches that write target."
    if connector.read_only:
        return "Private calendar is read-only."
    return None


def _select_private_connector_for_write(
    settings: dict | None, caller: str, integration: str, calendar_name: str | None = None
):
    """Pick the single private CalDAV connector that should serve a write.

    Selection order:
    1. An explicit ``calendar_name`` that one of the caller's private
       calendars lists wins (exact, case-insensitive match).
    2. Otherwise the connector whose kind matches ``integration``: the private
       group (``private_calendars``) picks a writable connector, and a
       private-only kind (``mailcow``/``sogo``/``caldav``) picks that kind.
       ``nextcloud`` is NOT matched here -- it belongs to the personal-data
       provider path unless a calendar name says otherwise.

    Returns None when no private connector applies.
    """
    connectors = _private_calendar_connectors(settings, caller)
    if not connectors:
        return None
    want = str(calendar_name or "").strip().lower()
    if want:
        for conn in connectors:
            try:
                names = {str(c.get("name") or "").strip().lower() for c in conn.list_calendars()}
            except Exception:
                continue
            if want in names:
                return conn
        return None  # an explicit calendar name was given but nothing matches
    itype = str(integration or "").strip().lower()
    if itype == PRIVATE_GROUP:
        writable = [c for c in connectors if not c.read_only]
        return writable[0] if writable else connectors[0]
    if itype in _PRIVATE_ONLY_KINDS:
        matched = [c for c in connectors if c.kind == itype]
        return matched[0] if matched else None
    return None


async def _read_private_calendars(
    req: CalendarRequest, connectors: list, lo: datetime, hi: datetime
) -> list[dict]:
    """Read VEVENTs from all of the caller's private CalDAV connectors.

    Events are tagged ``calendar_type: private`` with the owner set to the
    caller, so they are kept owner-only in the shared read path.
    """
    out: list[dict] = []
    for conn in connectors:
        try:
            events = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(None, conn.read_events, lo, hi),
                timeout=8,
            )
        except Exception:
            continue
        out.extend(events or [])
    return out


async def handle_calendar(req: CalendarRequest) -> ExecutionResult:
    action = req.action
    log.info(f"[calendar] Action: {action} for user: {req.user_context.user}")

    integrations = await _resolve_calendar_integrations(req)
    settings = (req.user_context.calendar_settings or {}) if getattr(req.user_context, "calendar_settings", None) else {}
    default, needs_choice = _default_integration(integrations, settings)

    try:
        if action == "list":
            caller = _caller_username(req.user_context)
            calendars: list[dict] = []
            provider = resolve_personal_data_provider(req.user_context)
            if provider:
                try:
                    # Off the main thread: a slow Nextcloud must not hold up every other request.
                    for c in await asyncio.to_thread(lambda: _nextcloud_list_calendars(provider.calendar_client())):
                        name = str(c[1])
                        entry = _classify_calendar(
                            {"id": str(c[0]), "display_name": name, "name": name,
                             "integration": "nextcloud", "type": "nextcloud"},
                            settings, caller,
                        )
                        entry["capabilities"] = {"read": True, "write": True, "delete": True}
                        entry.update(calendar_entry_access(req.user_context, entry))
                        calendars.append(entry)
                except Exception:
                    pass
            enabled = {i["type"] for i in integrations if i.get("enabled")}
            if "skylight" in enabled:
                with suppress(Exception):
                    for cal in await asyncio.wait_for(_skylight_calendar_catalog(req), timeout=8):
                        entry = _classify_calendar(cal, settings, caller)
                        entry["capabilities"] = {"read": True, "write": True, "delete": True}
                        entry.update(calendar_entry_access(req.user_context, entry))
                        calendars.append(entry)
            for cal in _ical_calendar_catalog(settings):
                entry = _classify_calendar(cal, settings, caller)
                entry["capabilities"] = {"read": True, "write": False, "delete": False}
                entry.update(calendar_entry_access(req.user_context, entry))
                calendars.append(entry)
            # Private CalDAV connectors: list each caller-owned private calendar,
            # normalized through the same access/metadata path as every other
            # source (can_edit/can_delete/read_only_reason, honoring read_only).
            for conn in _private_calendar_connectors(settings, caller):
                try:
                    listed = await asyncio.to_thread(conn.list_calendars)
                except Exception:
                    continue
                for cal in listed:
                    entry = _classify_calendar(dict(cal), settings, caller)
                    access = calendar_entry_access(req.user_context, entry)
                    entry.update(access)
                    entry["capabilities"] = {
                        "read": True,
                        "write": bool(access["can_edit"]),
                        "delete": bool(access["can_delete"]),
                    }
                    calendars.append(entry)
            return ExecutionResult(
                status="SUCCESS",
                message=f"Loaded {len(calendars)} calendar(s).",
                service="calendar_list",
                detail={
                    "calendars": calendars,
                    "integrations": integrations,
                    "default": default,
                    "needs_default_choice": needs_choice,
                    "available_defaults": [i["type"] for i in integrations if i["enabled"] and i["provides_calendar"]],
                },
            )
        elif action == "read":
            disabled = set(settings.get("disabled") or [])
            want = (req.integration or "").strip().lower()
            if want and want != "all":
                targets = [i for i in integrations if i["type"] == want and i["enabled"]]
            else:
                targets = [
                    i for i in integrations
                    if i["enabled"] and i["provides_calendar"] and i["type"] not in disabled
                ]
            now_lo, now_hi = _read_window(req)
            caller = _caller_username(req.user_context)

            async def _gather_one(integration: dict):
                kind = integration.get("type")
                if kind == "nextcloud":
                    return await _read_nextcloud(req, now_lo, now_hi)
                if kind == "skylight":
                    return await _read_skylight(req, now_lo, now_hi)
                if kind == "ical":
                    return await _read_ical(req, now_lo, now_hi)
                if kind == "private_calendars":
                    connectors = _private_calendar_connectors(settings, caller)
                    return await _read_private_calendars(req, connectors, now_lo, now_hi)
                return []

            coros = [_gather_one(i) for i in targets]
            try:
                results = await asyncio.wait_for(asyncio.gather(*coros, return_exceptions=True), timeout=12)
            except TimeoutError:
                results = None

            availability: dict[str, dict] = {}
            for idx, target in enumerate(targets):
                kind = target["type"]
                res = results[idx] if results is not None else None
                if isinstance(res, BaseException) or res is None:
                    availability[kind] = {"available": False, "error": "timeout" if res is None else str(res), "soft": False}
                    continue
                count = len(res)
                if count > 0:
                    _SOURCE_HEALTH[kind] = {"last_non_empty": time.time(), "last_count": count}
                    availability[kind] = {"available": True, "error": None, "soft": False}
                else:
                    health = _SOURCE_HEALTH.get(kind)
                    soft = bool(health and time.time() - health.get("last_non_empty", 0) < 86400)
                    availability[kind] = {"available": not soft, "error": "empty", "soft": soft}

            integrations = await _resolve_calendar_integrations(req, availability)
            events: list[dict] = []
            if results is not None:
                for res in results:
                    if isinstance(res, list):
                        events.extend(res)
            # Private calendars are strictly owner-only: never expose another
            # user's private calendar (including to parents/admins). When the
            # request scope is "shared" (Daily Brief/widget), exclude ALL
            # private calendars including the caller's own so private content
            # never leaks into shared output.
            shared_scope = str(getattr(req, "scope", None) or "").strip().lower() == "shared"
            allowed_events: list[dict] = []
            for ev in events:
                access = _event_access(req.user_context, ev, settings, caller)
                reason = access.get("read_only_reason") or ""
                if ev.get("calendar_type") == "private" or reason.startswith("Private calendar"):
                    if shared_scope:
                        continue  # shared scope excludes all private calendars
                    owner = str(ev.get("owner") or access.get("owner") or "")
                    if not caller or owner.lower() != caller:
                        continue  # personal scope: only the owner may see their private events
                ev["can_edit"] = access["can_edit"]
                ev["can_delete"] = access["can_delete"]
                if reason:
                    ev["read_only_reason"] = reason
                allowed_events.append(ev)
            events = allowed_events
            priority_wins = (
                req.priority_wins
                if req.priority_wins is not None
                else bool((settings or {}).get("priority_wins"))
            )
            events = _dedupe_events(events, settings, priority_wins)
            requested_calendar = (req.calendar_name or "").strip().lower()
            if requested_calendar:
                def _matches(ev: dict) -> bool:
                    for key in ("calendar", "calendar_name", "calendar_id", "integration", "person"):
                        value = ev.get(key)
                        if value and requested_calendar in str(value).lower():
                            return True
                    return False
                events = [ev for ev in events if _matches(ev)]
            events.sort(key=lambda e: e.get("start_time") or "")
            seen_calendars = sorted({
                str(ev.get("calendar")) for ev in events if ev.get("calendar")
            })
            return ExecutionResult(
                status="SUCCESS",
                message=f"Loaded {len(events)} event(s).",
                service="calendar_read",
                detail={
                    "integrations": integrations,
                    "default": default,
                    "needs_default_choice": needs_choice,
                    "available_defaults": [i["type"] for i in integrations if i["enabled"] and i["provides_calendar"]],
                    "calendar_filter": req.calendar_name or None,
                    "calendars": [{"display_name": name, "name": name} for name in seen_calendars],
                },
                events=events,
            )
        elif action == "add":
            if not req.summary or not req.start_time:
                return ExecutionResult(status="FAILURE", message="Summary and start_time are required.", service="calendar_add")

            target = (req.integration or "").strip().lower() or default or "nextcloud"
            caller = _caller_username(req.user_context)
            write_access = _write_access_for(req.user_context, settings, caller, target)
            if not write_access["can_edit"]:
                return ExecutionResult(
                    status="FAILURE",
                    message=write_access["read_only_reason"] or "You are not allowed to add events to that calendar.",
                    service="calendar_add",
                )
            if target == "skylight":
                try:
                    from services.execution.main import _get_skylight_session, _skylight_request
                except Exception:
                    return ExecutionResult(status="FAILURE", message="Skylight module unavailable.", service="calendar_add")
                session = await _get_skylight_session(req.user_context.user)
                if not session:
                    return ExecutionResult(status="FAILURE", message="Skylight not configured.", service="calendar_add")
                dt = dateparser.parse(req.start_time, settings={"PREFER_DATES_FROM": "future"})
                if dt is None:
                    return ExecutionResult(status="FAILURE", message=f"Could not parse date: {req.start_time}", service="calendar_add")
                if dt.tzinfo is None:
                    dt = _localize(dt)
                dt_end = dt + timedelta(hours=1)
                if req.end_time:
                    parsed_end = dateparser.parse(req.end_time, settings={"PREFER_DATES_FROM": "future"})
                    if parsed_end is None:
                        return ExecutionResult(status="FAILURE", message=f"Could not parse date: {req.end_time}", service="calendar_add")
                    if parsed_end.tzinfo is None:
                        parsed_end = _localize(parsed_end)
                    dt_end = parsed_end
                # Skylight gets what its calendar_events endpoint supports:
                # summary, starts_at/ends_at, description and an rrule. It has
                # no attendee field: who is invited shows in the game-night
                # notices, not on the Skylight screen, and it ignores fields
                # it does not know.
                body: dict = {
                    "summary": req.summary,
                    "starts_at": dt.isoformat(),
                    "ends_at": dt_end.isoformat(),
                }
                if req.description:
                    body["description"] = req.description
                rrule = _rrule_value(req.recurrence)
                if rrule:
                    body["rrule"] = rrule
                result = await _skylight_request(session, "POST", "/calendar_events", body)
                if result is not None:
                    event_id = None
                    if isinstance(result, dict):
                        data = result.get("data")
                        if isinstance(data, dict):
                            event_id = data.get("id")
                        elif isinstance(data, list) and data and isinstance(data[0], dict):
                            event_id = data[0].get("id")
                    return ExecutionResult(
                        status="SUCCESS", message=f"Added '{req.summary}' to Skylight.", service="calendar_add",
                        detail={"event_id": str(event_id)} if event_id else None,
                    )
                return ExecutionResult(status="FAILURE", message="Failed to add Skylight event.", service="calendar_add")

            if target == "ical":
                return ExecutionResult(status="FAILURE", message="iCal calendars are read-only.", service="calendar_add")

            # Private CalDAV connectors: route explicitly instead of falling
            # through to the nextcloud personal-data provider.
            if _names_private_target(target):
                connector = await asyncio.to_thread(_select_private_connector_for_write, settings, caller, target, req.calendar_name)
                refusal = _private_connector_unavailable(connector)
                if refusal:
                    return ExecutionResult(status="FAILURE", message=refusal, service="calendar_add")
                dt = dateparser.parse(req.start_time, settings={"PREFER_DATES_FROM": "future"})
                if dt is None:
                    return ExecutionResult(status="FAILURE", message=f"Could not parse date: {req.start_time}", service="calendar_add")
                if dt.tzinfo is None:
                    dt = _localize(dt)
                dt_end = dt + timedelta(hours=1)
                if req.end_time:
                    parsed_end = dateparser.parse(req.end_time, settings={"PREFER_DATES_FROM": "future"})
                    if parsed_end is None:
                        return ExecutionResult(status="FAILURE", message=f"Could not parse end_time: {req.end_time}", service="calendar_add")
                    if parsed_end.tzinfo is None:
                        parsed_end = _localize(parsed_end)
                    dt_end = parsed_end
                save: dict[str, Any] = {
                    "dtstart": dt.astimezone(UTC),
                    "dtend": dt_end.astimezone(UTC),
                    "summary": req.summary,
                }
                if req.description:
                    save["description"] = req.description
                attendees = _attendees_value(req.attendees)
                if attendees:
                    save["attendee"] = attendees
                rrule = _rrule_value(req.recurrence)
                if rrule:
                    save["rrule"] = rrule
                cal_name = (req.calendar_name or "").strip() or None
                try:
                    loop = asyncio.get_running_loop()
                    uid = await loop.run_in_executor(None, lambda: connector.add_event(calendar_name=cal_name, **save))
                except Exception as e:
                    return ExecutionResult(status="FAILURE", message=f"Calendar add error: {e!s}", service="calendar_add")
                if uid is None:
                    return ExecutionResult(status="FAILURE", message="Failed to add event to the private calendar.", service="calendar_add")
                return ExecutionResult(
                    status="SUCCESS",
                    message=f"Added '{req.summary}' to the private calendar.",
                    service="calendar_add",
                    detail={"event_id": uid},
                )

            # nextcloud
            provider = resolve_personal_data_provider(req.user_context)
            if not provider:
                return ExecutionResult(status="FAILURE", message="Nextcloud not configured.", service="calendar_add")

            dt = dateparser.parse(req.start_time, settings={"PREFER_DATES_FROM": "future"})
            if dt is None:
                return ExecutionResult(status="FAILURE", message=f"Could not parse date: {req.start_time}", service="calendar_add")
            if dt.tzinfo is None:
                dt = _localize(dt)
            dt_end = dt + timedelta(hours=1)
            if req.end_time:
                parsed_end = dateparser.parse(req.end_time, settings={"PREFER_DATES_FROM": "future"})
                if parsed_end is None:
                    return ExecutionResult(status="FAILURE", message=f"Could not parse end_time: {req.end_time}", service="calendar_add")
                if parsed_end.tzinfo is None:
                    parsed_end = _localize(parsed_end)
                dt_end = parsed_end
            duration = dt_end - dt
            dt_utc = dt.astimezone(UTC)

            def _add():
                client = provider.calendar_client()
                calendars = client.principal().calendars()
                selected = None
                if req.calendar_name:
                    target_name = req.calendar_name.strip().lower()
                    for c in calendars:
                        if (c.name or "").strip().lower() == target_name:
                            selected = c
                            break
                if not selected:
                    for c in calendars:
                        if "personal" in (c.name or "").lower() or "default" in (c.name or "").lower():
                            selected = c
                            break
                if not selected and calendars:
                    selected = calendars[0]
                if not selected:
                    return "No writable calendar found.", None
                save: dict = {"dtstart": dt_utc, "dtend": dt_utc + duration, "summary": req.summary}
                if req.description:
                    save["description"] = req.description
                attendees = _attendees_value(req.attendees)
                if attendees:
                    save["attendee"] = attendees
                rrule = _rrule_value(req.recurrence)
                if rrule:
                    save["rrule"] = rrule
                event = selected.save_event(**save)
                uid = None
                component = getattr(event, "icalendar_component", None)
                if component is not None and component.get("uid"):
                    uid_raw = component.decoded("uid")
                    uid = uid_raw.decode() if isinstance(uid_raw, (bytes, bytearray)) else str(uid_raw)
                return f"Added '{req.summary}' to {selected.name} for {dt.strftime('%Y-%m-%d %I:%M %p %Z')}.", uid

            try:
                loop = asyncio.get_running_loop()
                res_msg, event_id = await loop.run_in_executor(None, _add)
                return ExecutionResult(
                    status="SUCCESS",
                    message=res_msg,
                    service="calendar_add",
                    detail={"event_id": event_id} if event_id else None,
                )
            except Exception as e:
                return ExecutionResult(status="FAILURE", message=f"Calendar add error: {e!s}", service="calendar_add")

        elif action == "delete":
            target = (req.integration or "").strip().lower()
            caller = _caller_username(req.user_context)
            write_access = _write_access_for(req.user_context, settings, caller, target)
            if not write_access["can_edit"]:
                return ExecutionResult(
                    status="FAILURE",
                    message=write_access["read_only_reason"] or "You are not allowed to delete events from that calendar.",
                    service="calendar_delete",
                )
            if req.event_id and target == "skylight":
                try:
                    from services.execution.main import _get_skylight_session, _skylight_request
                except Exception:
                    return ExecutionResult(status="FAILURE", message="Skylight module unavailable.", service="calendar_delete")
                session = await _get_skylight_session(req.user_context.user)
                if not session:
                    return ExecutionResult(status="FAILURE", message="Skylight not configured.", service="calendar_delete")
                # Per-event authorization: resolve the event's mapped owner and
                # allow only that member or parents/admins.
                person = await _skylight_event_person_label(session, req.event_id)
                owner = _member_owner(settings, caller, person) if person else None
                if not _is_parent_admin(req.user_context) and not (owner and owner.lower() == caller.lower()):
                    return ExecutionResult(
                        status="FAILURE",
                        message="You can only delete your own profile events.",
                        service="calendar_delete",
                    )
                result = await _skylight_request(session, "DELETE", f"/calendar_events/{req.event_id}")
                if result is not None:
                    return ExecutionResult(status="SUCCESS", message="Deleted Skylight event.", service="calendar_delete")
                return ExecutionResult(status="FAILURE", message="Failed to delete Skylight event.", service="calendar_delete")

            if target == "ical":
                return ExecutionResult(status="FAILURE", message="iCal calendars are read-only.", service="calendar_delete")
            if not req.query and not req.event_id:
                return ExecutionResult(status="FAILURE", message="Query parameter is required for delete.", service="calendar_delete")

            # Private CalDAV connectors: route explicitly. Deletion acts on one
            # event by id; a query-based sweep is not supported there.
            if _names_private_target(target):
                connector = await asyncio.to_thread(_select_private_connector_for_write, settings, caller, target, req.calendar_name)
                refusal = _private_connector_unavailable(connector)
                if refusal:
                    return ExecutionResult(status="FAILURE", message=refusal, service="calendar_delete")
                if not req.event_id:
                    return ExecutionResult(
                        status="FAILURE",
                        message="event_id is required to delete from a private calendar.",
                        service="calendar_delete",
                    )
                try:
                    loop = asyncio.get_running_loop()
                    deleted = await loop.run_in_executor(None, lambda: connector.delete_event(req.event_id))
                except Exception as e:
                    return ExecutionResult(status="FAILURE", message=f"Calendar delete error: {e!s}", service="calendar_delete")
                if not deleted:
                    return ExecutionResult(status="FAILURE", message="That event no longer exists.", service="calendar_delete")
                return ExecutionResult(status="SUCCESS", message="Deleted the event from the private calendar.", service="calendar_delete")

            provider = resolve_personal_data_provider(req.user_context)
            if not provider:
                return ExecutionResult(status="FAILURE", message="Nextcloud not configured.", service="calendar_delete")

            def _delete():
                client = provider.calendar_client()
                if req.event_id:
                    # One event, by UID (a repeating event goes as a series).
                    ev, cal_name = _nextcloud_event_by_uid_with_cal(client, req.event_id)
                    if ev is None:
                        raise LookupError("That event no longer exists.")
                    entry = _classify_calendar(
                        {"integration": "nextcloud", "name": cal_name}, settings, caller
                    )
                    access = calendar_entry_access(req.user_context, entry)
                    if not access["can_delete"]:
                        return f"Refused: {access['read_only_reason']}"
                    ev.delete()
                    return "Deleted the event."
                calendars = client.principal().calendars()
                deleted_count = 0
                query_lower = req.query.lower()
                for cal in calendars:
                    if _is_noise_calendar(cal):
                        continue
                    try:
                        events = cal.search(event=True, expand=True)
                        for ev in events:
                            ve = ev.vobject_instance.vevent
                            summary = ve.summary.value if hasattr(ve, "summary") else ""
                            if query_lower in summary.lower():
                                entry = _classify_calendar(
                                    {"integration": "nextcloud", "name": cal.name}, settings, caller
                                )
                                access = calendar_entry_access(req.user_context, entry)
                                if not access["can_delete"]:
                                    continue
                                ev.delete()
                                deleted_count += 1
                    except Exception:
                        continue
                return f"Deleted {deleted_count} matching event(s)."

            try:
                loop = asyncio.get_running_loop()
                res_msg = await loop.run_in_executor(None, _delete)
                return ExecutionResult(status="SUCCESS", message=res_msg, service="calendar_delete")
            except Exception as e:
                return ExecutionResult(status="FAILURE", message=f"Calendar delete error: {e!s}", service="calendar_delete")

        elif action == "update":
            target = (req.integration or "").strip().lower()
            caller = _caller_username(req.user_context)
            write_access = _write_access_for(req.user_context, settings, caller, target)
            if not write_access["can_edit"]:
                return ExecutionResult(
                    status="FAILURE",
                    message=write_access["read_only_reason"] or "You are not allowed to update events on that calendar.",
                    service="calendar_update",
                )
            if req.event_id and target == "skylight":
                try:
                    from services.execution.main import _get_skylight_session, _skylight_request
                except Exception:
                    return ExecutionResult(status="FAILURE", message="Skylight module unavailable.", service="calendar_update")
                session = await _get_skylight_session(req.user_context.user)
                if not session:
                    return ExecutionResult(status="FAILURE", message="Skylight not configured.", service="calendar_update")
                # Per-event authorization: resolve the event's mapped owner and
                # allow only that member or parents/admins.
                person = await _skylight_event_person_label(session, req.event_id)
                owner = _member_owner(settings, caller, person) if person else None
                if not _is_parent_admin(req.user_context) and not (owner and owner.lower() == caller.lower()):
                    return ExecutionResult(
                        status="FAILURE",
                        message="You can only update your own profile events.",
                        service="calendar_update",
                    )
                attributes: dict = {}
                if req.summary:
                    attributes["summary"] = req.summary
                if req.start_time:
                    dt = dateparser.parse(req.start_time, settings={"PREFER_DATES_FROM": "future"})
                    if dt is None:
                        return ExecutionResult(status="FAILURE", message=f"Could not parse date: {req.start_time}", service="calendar_update")
                    if dt.tzinfo is None:
                        dt = _localize(dt)
                    attributes["starts_at"] = dt.isoformat()
                    attributes["ends_at"] = (dt + timedelta(hours=1)).isoformat()
                if not attributes:
                    return ExecutionResult(status="FAILURE", message="Nothing to update.", service="calendar_update")
                body = {"data": {"type": "calendar_event", "id": req.event_id, "attributes": attributes}}
                result = await _skylight_request(session, "PATCH", f"/calendar_events/{req.event_id}", body)
                if result is not None:
                    return ExecutionResult(status="SUCCESS", message="Updated Skylight event.", service="calendar_update")
                return ExecutionResult(status="FAILURE", message="Failed to update Skylight event.", service="calendar_update")

            if target == "ical":
                return ExecutionResult(status="FAILURE", message="iCal calendars are read-only.", service="calendar_update")
            if req.event_id:
                if not req.summary and not req.start_time:
                    return ExecutionResult(status="FAILURE", message="Nothing to update.", service="calendar_update")
            elif not req.query or not req.summary:
                return ExecutionResult(status="FAILURE", message="Query and summary are required for update.", service="calendar_update")

            # Private CalDAV connectors: route explicitly. Updates act on one
            # event by id; a query-based sweep is not supported there.
            if _names_private_target(target):
                if not req.event_id:
                    return ExecutionResult(
                        status="FAILURE",
                        message="event_id is required to update a private calendar event.",
                        service="calendar_update",
                    )
                connector = await asyncio.to_thread(_select_private_connector_for_write, settings, caller, target, req.calendar_name)
                refusal = _private_connector_unavailable(connector)
                if refusal:
                    return ExecutionResult(status="FAILURE", message=refusal, service="calendar_update")
                fields: dict[str, Any] = {}
                if req.summary:
                    fields["summary"] = req.summary
                if req.start_time:
                    dt = dateparser.parse(req.start_time, settings={"PREFER_DATES_FROM": "future"})
                    if dt is None:
                        return ExecutionResult(status="FAILURE", message=f"Could not parse date: {req.start_time}", service="calendar_update")
                    if dt.tzinfo is None:
                        dt = _localize(dt)
                    fields["start_time"] = dt.isoformat()
                try:
                    loop = asyncio.get_running_loop()
                    updated = await loop.run_in_executor(None, lambda: connector.update_event(req.event_id, **fields))
                except Exception as e:
                    return ExecutionResult(status="FAILURE", message=f"Calendar update error: {e!s}", service="calendar_update")
                if not updated:
                    return ExecutionResult(status="FAILURE", message="That event no longer exists.", service="calendar_update")
                return ExecutionResult(status="SUCCESS", message="Updated the private calendar event.", service="calendar_update")

            provider = resolve_personal_data_provider(req.user_context)
            if not provider:
                return ExecutionResult(status="FAILURE", message="Nextcloud not configured.", service="calendar_update")

            def _update():
                client = provider.calendar_client()
                if req.event_id:
                    ev, cal_name = _nextcloud_event_by_uid_with_cal(client, req.event_id)
                    if ev is None:
                        raise LookupError("That event no longer exists.")
                    entry = _classify_calendar(
                        {"integration": "nextcloud", "name": cal_name}, settings, caller
                    )
                    access = calendar_entry_access(req.user_context, entry)
                    if not access["can_edit"]:
                        return f"Refused: {access['read_only_reason']}"
                    _apply_update(ev.vobject_instance.vevent, req.summary, req.start_time)
                    ev.save()
                    return "Updated the event."
                calendars = client.principal().calendars()
                updated_count = 0
                query_lower = req.query.lower()
                for cal in calendars:
                    if _is_noise_calendar(cal):
                        continue
                    try:
                        events = cal.search(event=True, expand=True)
                        for ev in events:
                            ve = ev.vobject_instance.vevent
                            summary = ve.summary.value if hasattr(ve, "summary") else ""
                            if query_lower in summary.lower():
                                entry = _classify_calendar(
                                    {"integration": "nextcloud", "name": cal.name}, settings, caller
                                )
                                access = calendar_entry_access(req.user_context, entry)
                                if not access["can_edit"]:
                                    continue
                                _apply_update(ve, req.summary, req.start_time)
                                ev.save()
                                updated_count += 1
                    except Exception:
                        continue
                return f"Updated {updated_count} matching event(s) to '{req.summary}'."

            try:
                loop = asyncio.get_running_loop()
                res_msg = await loop.run_in_executor(None, _update)
                return ExecutionResult(status="SUCCESS", message=res_msg, service="calendar_update")
            except Exception as e:
                return ExecutionResult(status="FAILURE", message=f"Calendar update error: {e!s}", service="calendar_update")

        return ExecutionResult(status="FAILURE", message=f"Unknown calendar action: {action}", service="calendar")
    except Exception as e:
        log.error(f"Calendar error: {e!r}")
        return ExecutionResult(status="FAILURE", message=f"Calendar error: {e!s}", service="calendar")
