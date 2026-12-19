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

    ical_urls = settings.get("ical_urls") or []
    ical_enabled = bool(ical_urls) and "ical" not in disabled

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
    urls = settings.get("ical_urls") or []
    out: list[dict] = []
    for idx, url in enumerate(urls):
        if not url:
            continue
        label = _ical_url_label(str(url), idx)
        out.append({
            "id": f"ical:{idx}",
            "display_name": label,
            "name": label,
            "integration": "ical",
            "type": "ical",
            "capabilities": {"read": True, "write": False, "delete": False},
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
    urls = settings.get("ical_urls") or []
    if not urls:
        return []
    loop = asyncio.get_running_loop()
    out: list[dict] = []
    for idx, url in enumerate(urls):
        if not url:
            continue
        label = _ical_url_label(str(url), idx)
        try:
            text = await loop.run_in_executor(None, _fetch_ics, url)
            out.extend(_parse_ics(text, lo, hi, label))
        except Exception:
            continue
    return out


async def handle_calendar(req: CalendarRequest) -> ExecutionResult:
    action = req.action
    log.info(f"[calendar] Action: {action} for user: {req.user_context.user}")

    integrations = await _resolve_calendar_integrations(req)
    settings = (req.user_context.calendar_settings or {}) if getattr(req.user_context, "calendar_settings", None) else {}
    default, needs_choice = _default_integration(integrations, settings)

    try:
        if action == "list":
            calendars: list[dict] = []
            provider = resolve_personal_data_provider(req.user_context)
            if provider:
                try:
                    client = provider.calendar_client()
                    for c in _nextcloud_list_calendars(client):
                        name = str(c[1])
                        calendars.append({
                            "id": str(c[0]),
                            "display_name": name,
                            "name": name,
                            "integration": "nextcloud",
                            "type": "nextcloud",
                            "capabilities": {"read": True, "write": True, "delete": True},
                        })
                except Exception:
                    pass
            enabled = {i["type"] for i in integrations if i.get("enabled")}
            if "skylight" in enabled:
                with suppress(Exception):
                    calendars.extend(await asyncio.wait_for(_skylight_calendar_catalog(req), timeout=8))
            calendars.extend(_ical_calendar_catalog(settings))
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

            async def _gather_one(integration: dict):
                kind = integration.get("type")
                if kind == "nextcloud":
                    return await _read_nextcloud(req, now_lo, now_hi)
                if kind == "skylight":
                    return await _read_skylight(req, now_lo, now_hi)
                if kind == "ical":
                    return await _read_ical(req, now_lo, now_hi)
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
            if req.event_id and target == "skylight":
                try:
                    from services.execution.main import _get_skylight_session, _skylight_request
                except Exception:
                    return ExecutionResult(status="FAILURE", message="Skylight module unavailable.", service="calendar_delete")
                session = await _get_skylight_session(req.user_context.user)
                if not session:
                    return ExecutionResult(status="FAILURE", message="Skylight not configured.", service="calendar_delete")
                result = await _skylight_request(session, "DELETE", f"/calendar_events/{req.event_id}")
                if result is not None:
                    return ExecutionResult(status="SUCCESS", message="Deleted Skylight event.", service="calendar_delete")
                return ExecutionResult(status="FAILURE", message="Failed to delete Skylight event.", service="calendar_delete")

            if target == "ical":
                return ExecutionResult(status="FAILURE", message="iCal calendars are read-only.", service="calendar_delete")
            if not req.query and not req.event_id:
                return ExecutionResult(status="FAILURE", message="Query parameter is required for delete.", service="calendar_delete")

            provider = resolve_personal_data_provider(req.user_context)
            if not provider:
                return ExecutionResult(status="FAILURE", message="Nextcloud not configured.", service="calendar_delete")

            def _delete():
                client = provider.calendar_client()
                if req.event_id:
                    # One event, by UID (a repeating event goes as a series).
                    ev = _nextcloud_event_by_uid(client, req.event_id)
                    if ev is None:
                        raise LookupError("That event no longer exists.")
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
            if req.event_id and target == "skylight":
                try:
                    from services.execution.main import _get_skylight_session, _skylight_request
                except Exception:
                    return ExecutionResult(status="FAILURE", message="Skylight module unavailable.", service="calendar_update")
                session = await _get_skylight_session(req.user_context.user)
                if not session:
                    return ExecutionResult(status="FAILURE", message="Skylight not configured.", service="calendar_update")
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

            provider = resolve_personal_data_provider(req.user_context)
            if not provider:
                return ExecutionResult(status="FAILURE", message="Nextcloud not configured.", service="calendar_update")

            def _update():
                client = provider.calendar_client()
                if req.event_id:
                    ev = _nextcloud_event_by_uid(client, req.event_id)
                    if ev is None:
                        raise LookupError("That event no longer exists.")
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
