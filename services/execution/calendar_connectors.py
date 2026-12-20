"""Provider-neutral calendar connectors (CalDAV first).

A connector is scoped to exactly one owner (an Identity username) -- private
calendars are strictly owner-only, so a connector never reaches into another
user's calendar. Credentials and server URLs come from runtime settings passed
in by the caller (ultimately Identity's encrypted credential fields or secret
store); nothing here is hardcoded: no host, no username, no password, no
household name.

Supported providers are selected by ``kind`` via runtime-derived presets
(Nextcloud CalDAV, MailCow/SOGo CalDAV). Each preset only documents the CalDAV
URL path pattern the provider uses; the actual host and credentials are
configured per user.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import caldav

from .handlers.calendar import _localize, _normalize_event_time, _occurrences

__all__ = [
    "CALDAV_PRESETS",
    "CalendarConnector",
    "MailCowCalDAVConnector",
    "NextcloudCalDAVConnector",
    "SOGoCalDAVConnector",
    "connector_for",
]


class CalendarConnectorError(Exception):
    """Raised when a calendar provider cannot be reached or a write is refused."""


#: CalDAV provider presets. Each entry documents the CalDAV URL *path pattern*
#: the provider uses; the host, username and password are configured per user
#: at runtime and are never hardcoded here.
CALDAV_PRESETS: dict[str, dict[str, str]] = {
    "nextcloud": {
        "label": "Nextcloud CalDAV",
        "path": "/remote.php/dav",
    },
    "mailcow": {
        "label": "MailCow / SOGo CalDAV",
        "path": "/caldav.php/{username}/",
    },
    "sogo": {
        "label": "MailCow / SOGo CalDAV",
        "path": "/CalDAV/",
    },
}


def _preset(kind: str) -> dict[str, str]:
    return dict(CALDAV_PRESETS.get(kind, CALDAV_PRESETS["nextcloud"]))


def _caldav_url(base_url: str, kind: str, username: str) -> str:
    """Build the CalDAV endpoint from a user-configured host and a preset path.

    ``{username}`` in the path is replaced with the configured username; the
    host itself always comes from settings, never from this module.
    """
    base = str(base_url or "").rstrip("/")
    path = _preset(kind).get("path", "/remote.php/dav")
    if "{username}" in path:
        path = path.replace("{username}", str(username or ""))
    return base + path


@dataclass
class CalendarConnector:
    """One owner's connection to one calendar provider.

    ``owner`` is the Identity username this connector acts as. Every read/write
    is performed as that owner, so private calendars stay owner-only.
    """

    kind: str = "caldav"
    owner: str = ""
    base_url: str = ""
    username: str = ""
    password: str = ""
    read_only: bool = False
    #: Noise calendar name fragments that are never the family's (birthdays,
    #: contacts, holidays). Kept here so subclasses/presets can override without
    #: hardcoding household specifics.
    noise_hints: tuple[str, ...] = ("birthday", "contact", "holiday")

    def calendar_client(self) -> caldav.DAVClient:
        """Open a CalDAV client for this owner's configured account."""
        if not (self.base_url and self.username and self.password):
            raise CalendarConnectorError("Calendar connector is not configured (host, username and password required).")
        return caldav.DAVClient(
            url=_caldav_url(self.base_url, self.kind, self.username),
            username=self.username,
            password=self.password,
            timeout=60,
        )

    def _is_noise(self, name: str) -> bool:
        lowered = (name or "").lower()
        return any(hint in lowered for hint in self.noise_hints)

    def list_calendars(self) -> list[dict[str, Any]]:
        """List this owner's non-noise calendars, classified as private."""
        try:
            client = self.calendar_client()
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        try:
            for cal in client.principal().calendars():
                if self._is_noise(cal.name or ""):
                    continue
                out.append({
                    "id": cal.url,
                    "display_name": cal.name,
                    "name": cal.name,
                    "integration": self.kind,
                    "type": self.kind,
                    "calendar_type": "private",
                    "owner": self.owner,
                    "read_only": self.read_only,
                    "capabilities": {
                        "read": True,
                        "write": not self.read_only,
                        "delete": not self.read_only,
                    },
                })
        except Exception:
            return out
        return out

    def _calendar_object(self, client, cal_url: str):
        return caldav.Calendar(client=client, url=cal_url)

    def read_events(self, lo: datetime, hi: datetime) -> list[dict[str, Any]]:
        """Read VEVENTs in ``[lo, hi]`` from all of this owner's calendars."""
        try:
            client = self.calendar_client()
        except Exception:
            return []
        targets: list[tuple[str, str]] = []
        try:
            targets = [(c.url, c.name) for c in client.principal().calendars() if not self._is_noise(c.name or "")]
        except Exception:
            targets = []
        out: list[dict[str, Any]] = []
        for cal_url, cal_name in targets:
            try:
                c = self._calendar_object(client, cal_url)
                events = c.search(event=True)
            except Exception:
                continue
            for ev in events:
                try:
                    ve = ev.vobject_instance.vevent
                except Exception:
                    continue
                if not hasattr(ve, "dtstart"):
                    continue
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
                base = {
                    "integration": self.kind,
                    "calendar": cal_name,
                    "calendar_type": "private",
                    "owner": self.owner,
                    "read_only": self.read_only,
                    "id": str(ve.uid.value) if hasattr(ve, "uid") else None,
                    "uid": str(ve.uid.value) if hasattr(ve, "uid") else None,
                    "summary": (ve.summary.value if hasattr(ve, "summary") else "Event"),
                    "description": (str(ve.description.value) if hasattr(ve, "description") else None),
                    "location": ve.location.value if hasattr(ve, "location") else None,
                    "attendees": attendees,
                    "organizer": (str(ve.organizer.value) if hasattr(ve, "organizer") else None),
                    "status": str(ve.status.value) if hasattr(ve, "status") else None,
                    "url": str(ve.url.value) if hasattr(ve, "url") else None,
                    "rrule": str(getattr(ve.rrule, "value", ve.rrule)) if hasattr(ve, "rrule") else None,
                    "all_day": isinstance(raw, date) and not isinstance(raw, datetime),
                    "recurring": hasattr(ve, "rrule"),
                    "can_edit": not self.read_only,
                    "can_delete": not self.read_only,
                    "read_only_reason": "Private calendar is read-only." if self.read_only else None,
                }
                for start_dt, end_dt in occurrences:
                    out.append({
                        **base,
                        "start_time": start_dt.isoformat(),
                        "end_time": end_dt.isoformat() if end_dt else None,
                    })
        return out

    def add_event(self, calendar_name: str | None = None, **fields: Any) -> str | None:
        """Add an event; returns the new UID.

        Writes to the calendar named by ``calendar_name`` when given, else the
        first non-noise calendar.
        """
        if self.read_only:
            raise CalendarConnectorError("This calendar provider is read-only.")
        try:
            client = self.calendar_client()
        except Exception:
            return None
        want = str(calendar_name or "").strip().lower()
        selected = None
        fallback = None
        try:
            for c in client.principal().calendars():
                if self._is_noise(c.name or ""):
                    continue
                if fallback is None:
                    fallback = c
                if want and str(c.name or "").strip().lower() == want:
                    selected = c
                    break
        except Exception:
            pass
        if selected is None:
            selected = fallback
        if selected is None:
            return None
        save: dict[str, Any] = {
            "dtstart": fields.get("dtstart"),
            "dtend": fields.get("dtend"),
            "summary": fields.get("summary", "Event"),
        }
        for key in ("description", "location", "attendee", "rrule"):
            if fields.get(key) is not None:
                save[key] = fields[key]
        try:
            event = selected.save_event(**save)
        except Exception:
            return None
        component = getattr(event, "icalendar_component", None)
        if component is not None and component.get("uid"):
            uid_raw = component.decoded("uid")
            return uid_raw.decode() if isinstance(uid_raw, (bytes, bytearray)) else str(uid_raw)
        return None

    def update_event(self, event_id: str, **fields: Any) -> bool:
        """Update (or move) the event with ``event_id`` across this owner's calendars."""
        if self.read_only:
            raise CalendarConnectorError("This calendar provider is read-only.")
        try:
            client = self.calendar_client()
        except Exception:
            return False
        for cal in client.principal().calendars():
            if self._is_noise(cal.name or ""):
                continue
            try:
                ev = cal.event_by_uid(event_id)
            except Exception:
                continue
            if ev is None:
                continue
            try:
                ve = ev.vobject_instance.vevent
            except Exception:
                continue
            if fields.get("summary") and hasattr(ve, "summary"):
                ve.summary.value = fields["summary"]
            if fields.get("start_time"):
                dt = datetime.fromisoformat(str(fields["start_time"]).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = _localize(dt)
                old_start = _normalize_event_time(ve.dtstart.value)
                old_end = _normalize_event_time(ve.dtend.value) if hasattr(ve, "dtend") else None
                if old_start and old_end:
                    ve.dtend.value = dt + (old_end - old_start)
                ve.dtstart.value = dt
            try:
                ev.save()
            except Exception:
                continue
            return True
        return False

    def delete_event(self, event_id: str) -> bool:
        """Delete the event with ``event_id`` (a repeating event goes as a series)."""
        if self.read_only:
            raise CalendarConnectorError("This calendar provider is read-only.")
        try:
            client = self.calendar_client()
        except Exception:
            return False
        for cal in client.principal().calendars():
            if self._is_noise(cal.name or ""):
                continue
            try:
                ev = cal.event_by_uid(event_id)
            except Exception:
                continue
            if ev is None:
                continue
            try:
                ev.delete()
            except Exception:
                continue
            return True
        return False


class NextcloudCalDAVConnector(CalendarConnector):
    """Nextcloud CalDAV connector (default private-calendar provider)."""

    kind = "nextcloud"


class MailCowCalDAVConnector(CalendarConnector):
    """MailCow CalDAV connector preset."""

    kind = "mailcow"


class SOGoCalDAVConnector(CalendarConnector):
    """SOGo CalDAV connector preset."""

    kind = "sogo"


_CONNECTOR_BY_KIND: dict[str, type[CalendarConnector]] = {
    "nextcloud": NextcloudCalDAVConnector,
    "mailcow": MailCowCalDAVConnector,
    "sogo": SOGoCalDAVConnector,
    "caldav": CalendarConnector,
}


def connector_for(kind: str, owner: str, base_url: str, username: str, password: str, read_only: bool = False) -> CalendarConnector:
    """Build a connector for ``kind`` scoped to ``owner``.

    Raises ``ValueError`` for an unknown kind so callers fail fast instead of
    silently falling back to a different provider.
    """
    kind = (kind or "caldav").strip().lower()
    cls = _CONNECTOR_BY_KIND.get(kind)
    if cls is None:
        raise ValueError(f"Unknown calendar connector kind: {kind!r}")
    return cls(
        kind=kind,
        owner=owner,
        base_url=base_url,
        username=username,
        password=password,
        read_only=read_only,
    )
