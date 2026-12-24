"""Calendar access policy (docs/CALENDAR.md Track A): capability metadata,
server-side write enforcement, dynamic member mapping, provider connectors.

Pure logic is tested directly against ``services.execution.handlers.calendar``
and ``services.execution.calendar_connectors`` with synthetic fixtures only --
no household names, emails, IDs, roles beyond the Identity model, URLs,
credentials or server-specific details are hardcoded here.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from services.execution.calendar_connectors import (
    CalendarConnectorError,
    MailCowCalDAVConnector,
    NextcloudCalDAVConnector,
    SOGoCalDAVConnector,
    connector_for,
)
from services.execution.handlers.calendar import (
    PARENT_ADMIN_ROLES,
    _dedupe_events,
    _is_parent_admin,
    _member_owner,
    _write_access_for,
    calendar_entry_access,
    handle_calendar,
)
from services.execution.schemas import CalendarRequest, UserContext

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

def _ctx(user="alice", is_admin=False, family_role="other", calendar_settings=None):
    return UserContext(user=user, is_admin=is_admin, family_role=family_role, calendar_settings=calendar_settings)


def _entry(calendar_type="family", owner="", read_only=False, integration="nextcloud"):
    return {
        "calendar_type": calendar_type,
        "owner": owner,
        "read_only": read_only,
        "integration": integration,
    }


def _async_integrations(types):
    async def _integ(_req, _av=None):
        return [{"type": t, "enabled": True, "provides_calendar": True} for t in types]
    return _integ


# ---------------------------------------------------------------------------
# Role convention
# ---------------------------------------------------------------------------

def test_parent_admin_roles_use_identity_convention():
    assert "father" in PARENT_ADMIN_ROLES
    assert "mother" in PARENT_ADMIN_ROLES
    assert "child" not in PARENT_ADMIN_ROLES
    assert "teen" not in PARENT_ADMIN_ROLES


def test_is_parent_admin_admin_flag():
    assert _is_parent_admin(_ctx("alice", is_admin=True, family_role="child")) is True


def test_is_parent_admin_father_mother():
    assert _is_parent_admin(_ctx("alice", is_admin=False, family_role="father")) is True
    assert _is_parent_admin(_ctx("alice", is_admin=False, family_role="mother")) is True


def test_is_parent_admin_not_parent():
    assert _is_parent_admin(_ctx("alice", is_admin=False, family_role="child")) is False
    assert _is_parent_admin(_ctx("alice", is_admin=False, family_role="teen")) is False
    assert _is_parent_admin(_ctx("alice", is_admin=False, family_role="other")) is False


# ---------------------------------------------------------------------------
# calendar_entry_access
# ---------------------------------------------------------------------------

def test_family_calendar_everyone_views_parents_edit():
    entry = _entry("family")
    a = calendar_entry_access(_ctx("bob", family_role="child"), entry)
    assert a["can_edit"] is False
    assert a["can_delete"] is False
    assert a["read_only_reason"] == "Parents/admins only."
    p = calendar_entry_access(_ctx("alice", family_role="father"), entry)
    assert p["can_edit"] is True
    assert p["can_delete"] is True
    assert p["read_only_reason"] is None


def test_private_calendar_owner_only_even_for_admin():
    entry = _entry("private", owner="sam")
    # owner can edit
    o = calendar_entry_access(_ctx("sam"), entry)
    assert o["can_edit"] is True
    assert o["can_delete"] is True
    assert o["read_only_reason"] is None
    # another member cannot
    m = calendar_entry_access(_ctx("kim"), entry)
    assert m["can_edit"] is False
    assert m["can_delete"] is False
    assert m["read_only_reason"] == "Private calendar: owner only."
    # an admin cannot either (private = no parent/admin content access)
    adm = calendar_entry_access(_ctx("alice", is_admin=True), entry)
    assert adm["can_edit"] is False
    assert adm["can_delete"] is False
    assert adm["read_only_reason"] == "Private calendar: owner only."


def test_member_calendar_mapped_owner_and_parents_edit():
    entry = _entry("member", owner="rileys_handle")
    # mapped owner edits
    assert calendar_entry_access(_ctx("rileys_handle"), entry)["can_edit"] is True
    # parent edits
    assert calendar_entry_access(_ctx("alice", family_role="mother"), entry)["can_edit"] is True
    # another member cannot
    o = calendar_entry_access(_ctx("bob", family_role="child"), entry)
    assert o["can_edit"] is False
    assert o["can_delete"] is False
    assert o["read_only_reason"] == "The mapped member and parents/admins only."


def test_external_feed_read_only():
    entry = _entry("external_feed", read_only=True)
    a = calendar_entry_access(_ctx("alice", is_admin=True), entry)
    assert a["can_edit"] is False
    assert a["can_delete"] is False
    assert a["read_only_reason"] == "External feed is read-only."


def test_unmapped_profile_stays_family_policy():
    entry = _entry("family")
    assert calendar_entry_access(_ctx("bob", family_role="child"), entry)["can_edit"] is False
    assert calendar_entry_access(_ctx("alice", family_role="father"), entry)["can_edit"] is True


# ---------------------------------------------------------------------------
# _member_owner: dynamic Skylight label -> Identity user mapping
# ---------------------------------------------------------------------------

def test_member_owner_maps_label_to_person_name():
    settings = {"people": [{"id": "p1", "name": "Riley", "color": "#E5484D", "accounts": ["riley@example.com"]}]}
    assert _member_owner(settings, "bob", "Riley") == "riley"


def test_member_owner_case_insensitive():
    settings = {"people": [{"id": "p1", "name": "Riley", "color": "#E5484D", "accounts": []}]}
    assert _member_owner(settings, "alice", "riley") == "riley"
    assert _member_owner(settings, "alice", "RILEY") == "riley"


def test_member_owner_no_match_returns_none():
    settings = {"people": [{"id": "p1", "name": "Riley", "color": "#E5484D", "accounts": []}]}
    assert _member_owner(settings, "bob", "Sam") is None
    assert _member_owner({}, "bob", "Riley") is None
    assert _member_owner(None, "bob", "Riley") is None


# ---------------------------------------------------------------------------
# _write_access_for: up-front write enforcement for add/delete/update
# ---------------------------------------------------------------------------

def test_write_access_ical_refused():
    assert _write_access_for(_ctx("alice"), {}, "alice", "ical")["can_edit"] is False
    assert _write_access_for(_ctx("alice", is_admin=True), {}, "alice", "ical")["read_only_reason"] == "External feed is read-only."


def test_write_access_skylight_parents_only():
    assert _write_access_for(_ctx("bob", family_role="child"), {}, "bob", "skylight")["can_edit"] is False
    assert _write_access_for(_ctx("alice", family_role="father"), {}, "alice", "skylight")["can_edit"] is True
    assert _write_access_for(_ctx("alice", is_admin=True), {}, "alice", "skylight")["can_edit"] is True


def test_write_access_nextcloud_owner_only():
    # nextcloud default calendar is the caller's private calendar
    assert _write_access_for(_ctx("sam"), {}, "sam", "nextcloud")["can_edit"] is True
    assert _write_access_for(_ctx("kim"), {}, "sam", "nextcloud")["can_edit"] is False


# ---------------------------------------------------------------------------
# Connector presets / behavior
# ---------------------------------------------------------------------------

def test_connector_for_builds_owner_scoped_connector():
    c = connector_for("nextcloud", "sam", "https://nc.example", "sam", "pw")
    assert isinstance(c, NextcloudCalDAVConnector)
    assert c.kind == "nextcloud"
    assert c.owner == "sam"
    assert c.username == "sam"
    assert c.password == "pw"
    assert c.read_only is False


def test_connector_for_mailcow_and_sogo_presets():
    mc = connector_for("mailcow", "bob", "https://mc.example", "bob", "pw")
    assert isinstance(mc, MailCowCalDAVConnector)
    assert mc.kind == "mailcow"
    sg = connector_for("sogo", "bob", "https://sogo.example", "bob", "pw")
    assert isinstance(sg, SOGoCalDAVConnector)
    assert sg.kind == "sogo"


def test_connector_for_unknown_kind_raises():
    with pytest.raises(ValueError):
        connector_for("not-a-real-provider", "bob", "https://x.example", "bob", "pw")


def test_read_only_connector_refuses_writes():
    c = connector_for("nextcloud", "sam", "https://nc.example", "sam", "pw", read_only=True)
    assert c.read_only is True
    with pytest.raises(CalendarConnectorError):
        c.add_event(dtstart=datetime.now(UTC), summary="x")


# ---------------------------------------------------------------------------
# Integration: handle_calendar enforces access server-side
# ---------------------------------------------------------------------------

async def test_add_to_skylight_refused_for_non_parent(monkeypatch):
    from services.execution.handlers import calendar as cal
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["skylight"]))
    req = CalendarRequest(
        user_context=_ctx("bob", family_role="child"),
        action="add", summary="Game night", start_time="tomorrow 7pm",
        integration="skylight",
    )
    res = await handle_calendar(req)
    assert res.status == "FAILURE"


async def test_add_to_skylight_allowed_for_parent(monkeypatch):
    import services.execution.main as exec_main
    from services.execution.handlers import calendar as cal
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["skylight"]))

    async def fake_session(user):
        return SimpleNamespace()

    async def fake_request(session, method, path, body=None):
        return {"data": {"id": "ev-1"}}

    monkeypatch.setattr(exec_main, "_get_skylight_session", fake_session)
    monkeypatch.setattr(exec_main, "_skylight_request", fake_request)
    req = CalendarRequest(
        user_context=_ctx("alice", family_role="father"),
        action="add", summary="Game night", start_time="tomorrow 7pm",
        integration="skylight",
    )
    res = await handle_calendar(req)
    assert res.status == "SUCCESS", res.message


async def test_add_to_ical_refused(monkeypatch):
    from services.execution.handlers import calendar as cal
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["ical"]))
    req = CalendarRequest(
        user_context=_ctx("alice", family_role="father"),
        action="add", summary="x", start_time="tomorrow 7pm",
        integration="ical",
    )
    res = await handle_calendar(req)
    assert res.status == "FAILURE"
    assert "read-only" in res.message.lower()


async def test_read_excludes_other_users_private_calendar(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)
    # bob's own read returns sam's private calendar event: it must be filtered
    # out (private calendars are strictly owner-only, no admin reach-in).

    async def fake_nextcloud(_req, _lo, _hi):
        return [
            {
                "integration": "nextcloud",
                "calendar_type": "private",
                "owner": "sam",
                "id": "uid-sam-1",
                "summary": "Sam private",
                "start_time": now.isoformat(),
                "end_time": None,
                "calendar": "Sam",
            }
        ]

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["nextcloud"]))
    monkeypatch.setattr(cal, "_read_nextcloud", fake_nextcloud)
    monkeypatch.setattr(cal, "_read_skylight", lambda *a, **k: [])
    monkeypatch.setattr(cal, "_read_ical", lambda *a, **k: [])
    req = CalendarRequest(user_context=_ctx("bob", family_role="child"), action="read")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    summaries = [e.get("summary") for e in (res.events or [])]
    assert "Sam private" not in summaries


async def test_read_attaches_capability_metadata(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)

    async def fake_nextcloud(_req, _lo, _hi):
        return [
            {
                "integration": "nextcloud",
                "calendar_type": "family",
                "calendar": "Family",
                "id": "uid-1",
                "summary": "Family dinner",
                "start_time": now.isoformat(),
                "end_time": None,
            },
            {
                "integration": "ical",
                "calendar": "Holiday feed",
                "id": "ical-1",
                "summary": "Public holiday",
                "start_time": now.isoformat(),
                "end_time": None,
            },
        ]

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["nextcloud", "ical"]))
    monkeypatch.setattr(cal, "_read_nextcloud", fake_nextcloud)
    monkeypatch.setattr(cal, "_read_skylight", lambda *a, **k: [])
    monkeypatch.setattr(cal, "_read_ical", lambda *a, **k: [])
    # bob is a child: family calendar is parents/admins-only to edit; ical is read-only.
    req = CalendarRequest(user_context=_ctx("bob", family_role="child"), action="read")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    by_summary = {e.get("summary"): e for e in res.events or []}
    fam = by_summary["Family dinner"]
    assert fam["can_edit"] is False
    assert fam["can_delete"] is False
    assert fam["read_only_reason"] == "Parents/admins only."
    feed = by_summary["Public holiday"]
    assert feed["can_edit"] is False
    assert feed["can_delete"] is False
    assert feed["read_only_reason"] == "External feed is read-only."


# ---------------------------------------------------------------------------
# Dedupe / priority aggregation
# ---------------------------------------------------------------------------

def test_dedupe_collapses_near_duplicates_keeping_highest_priority():
    now = datetime.now(UTC)
    events = [
        {"integration": "ical", "summary": "Dentist", "start_time": now.isoformat(), "end_time": None},
        {"integration": "nextcloud", "summary": "Dentist", "start_time": now.isoformat(), "end_time": None},
        {"integration": "skylight", "summary": "Dentist ", "start_time": now.isoformat(), "end_time": None},
        {"integration": "nextcloud", "summary": "Dinner", "start_time": now.isoformat(), "end_time": None},
    ]
    settings = {"priority": {"nextcloud": 1, "skylight": 2, "ical": 3}}
    out = _dedupe_events(events, settings, True)
    summaries = {e["summary"] for e in out}
    assert summaries == {"Dentist", "Dinner"}
    dentist = next(e for e in out if e["summary"] == "Dentist")
    assert dentist["integration"] == "nextcloud"  # highest priority (rank 1)
    assert "ical" in dentist.get("duplicate_sources", [])
    assert "skylight" in dentist.get("duplicate_sources", [])


def test_dedupe_without_priority_wins_keeps_all_copies():
    now = datetime.now(UTC)
    events = [
        {"integration": "ical", "summary": "Dentist", "start_time": now.isoformat(), "end_time": None},
        {"integration": "nextcloud", "summary": "Dentist", "start_time": now.isoformat(), "end_time": None},
    ]
    out = _dedupe_events(events, {}, False)
    assert len(out) == 2


def test_dedupe_is_noop_without_duplicates():
    now = datetime.now(UTC)
    events = [
        {"integration": "nextcloud", "summary": "Alpha", "start_time": now.isoformat(), "end_time": None},
        {"integration": "skylight", "summary": "Beta", "start_time": now.isoformat(), "end_time": None},
    ]
    assert _dedupe_events(events, {}, True) == events


async def test_read_with_priority_wins_collapses_duplicates(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)

    async def fake_nextcloud(_req, _lo, _hi):
        return [
            {
                "integration": "nextcloud", "calendar": "Family",
                "id": "nc-1", "summary": "Dentist",
                "start_time": now.isoformat(), "end_time": None,
            }
        ]

    async def fake_skylight(_req, _lo, _hi):
        return [
            {
                "integration": "skylight", "calendar": "Family",
                "id": "sky-1", "summary": "Dentist",
                "start_time": now.isoformat(), "end_time": None,
            }
        ]

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["nextcloud", "skylight"]))
    monkeypatch.setattr(cal, "_read_nextcloud", fake_nextcloud)
    monkeypatch.setattr(cal, "_read_skylight", fake_skylight)
    monkeypatch.setattr(cal, "_read_ical", lambda *a, **k: [])
    req = CalendarRequest(
        user_context=_ctx("alice", family_role="father", calendar_settings={"priority": {"nextcloud": 1, "skylight": 2}}),
        action="read", priority_wins=True,
    )
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    assert len(res.events or []) == 1
    assert res.events[0]["integration"] == "nextcloud"
    assert "skylight" in res.events[0].get("duplicate_sources", [])


# ---------------------------------------------------------------------------
# Read-only private CalDAV connectors (review finding 1)
# ---------------------------------------------------------------------------

def test_read_only_private_calendar_stays_read_only_for_owner():
    # A private calendar whose connector is read-only must NOT be editable
    # even by its owner.
    entry = _entry("private", owner="sam", read_only=True)
    a = calendar_entry_access(_ctx("sam"), entry)
    assert a["can_edit"] is False
    assert a["can_delete"] is False
    assert a["read_only_reason"] == "Private calendar is read-only."
    # Non-owners still get the owner-only refusal.
    m = calendar_entry_access(_ctx("kim"), entry)
    assert m["read_only_reason"] == "Private calendar: owner only."


def test_writable_private_calendar_owner_still_edits():
    entry = _entry("private", owner="sam", read_only=False)
    a = calendar_entry_access(_ctx("sam"), entry)
    assert a["can_edit"] is True
    assert a["can_delete"] is True
    assert a["read_only_reason"] is None


async def test_read_preserves_connector_read_only_metadata(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)

    async def fake_private(_req, _connectors, _lo, _hi):
        return [
            {
                "integration": "caldav",
                "calendar_type": "private",
                "owner": "sam",
                "read_only": True,
                "calendar": "Readonly feed",
                "id": "uid-ro-1",
                "summary": "Imported appointment",
                "start_time": now.isoformat(),
                "end_time": None,
            }
        ]

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["private_calendars"]))
    monkeypatch.setattr(cal, "_read_private_calendars", fake_private)
    req = CalendarRequest(user_context=_ctx("sam"), action="read", integration="private_calendars")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    ev = (res.events or [])[0]
    # The connector-supplied read-only flag must survive, not be overwritten.
    assert ev["can_edit"] is False
    assert ev["can_delete"] is False
    assert ev["read_only_reason"] == "Private calendar is read-only."


# ---------------------------------------------------------------------------
# List action: private connector capability metadata (review finding 2)
# ---------------------------------------------------------------------------

class _FakeConnector:
    """Synthetic private connector for list/write routing tests."""

    def __init__(self, kind="caldav", owner="sam", read_only=False, calendars=None):
        self.kind = kind
        self.owner = owner
        self.read_only = read_only
        self._calendars = calendars if calendars is not None else [
            {"id": "cal-1", "display_name": "Personal", "name": "Personal"},
        ]
        self.added: list[dict] = []
        self.updated: list[tuple] = []
        self.deleted: list[str] = []

    def list_calendars(self):
        # Same shape the real CalendarConnector.list_calendars produces.
        return [
            {
                **c,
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
            }
            for c in self._calendars
        ]

    def add_event(self, calendar_name=None, **fields):
        if self.read_only:
            raise CalendarConnectorError("This calendar provider is read-only.")
        self.added.append({"calendar_name": calendar_name, **fields})
        return "uid-new-1"

    def update_event(self, event_id, **fields):
        if self.read_only:
            raise CalendarConnectorError("This calendar provider is read-only.")
        self.updated.append((event_id, fields))
        return True

    def delete_event(self, event_id):
        if self.read_only:
            raise CalendarConnectorError("This calendar provider is read-only.")
        self.deleted.append(event_id)
        return True


async def test_list_private_calendars_get_capability_metadata(monkeypatch):
    from services.execution.handlers import calendar as cal
    writable = _FakeConnector(kind="caldav", owner="sam", read_only=False)
    readonly = _FakeConnector(kind="caldav", owner="sam", read_only=True)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations([]))
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_private_calendar_connectors", lambda _settings, _caller: [writable, readonly])
    req = CalendarRequest(user_context=_ctx("sam"), action="list")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    entries = res.detail["calendars"]
    assert len(entries) == 2
    by_readonly = {e.get("read_only"): e for e in entries}
    w = by_readonly[False]
    r = by_readonly[True]
    # Writable: owner gets edit/delete plus consistent capabilities.
    assert w["can_edit"] is True
    assert w["can_delete"] is True
    assert w["read_only_reason"] is None
    assert w["capabilities"] == {"read": True, "write": True, "delete": True}
    # Read-only: owner is still refused, with a reason and matching capabilities.
    assert r["can_edit"] is False
    assert r["can_delete"] is False
    assert r["read_only_reason"] == "Private calendar is read-only."
    assert r["capabilities"] == {"read": True, "write": False, "delete": False}


# ---------------------------------------------------------------------------
# Private connector write routing / authorization (review finding 3)
# ---------------------------------------------------------------------------

def test_write_access_private_target_never_falls_to_family():
    # With no private connectors configured, a private target must be refused
    # (not silently authorized as a family calendar).
    refused = _write_access_for(_ctx("alice", is_admin=True), {}, "alice", "private_calendars")
    assert refused["can_edit"] is False
    assert "No private calendar" in refused["read_only_reason"]
    # With a writable connector, the owner (the caller the connector is built
    # for) may write.
    settings = {"private_calendars": [
        {"kind": "caldav", "base_url": "https://caldav.example", "username": "sam", "password": "pw"},
    ]}
    allowed = _write_access_for(_ctx("sam"), settings, "sam", "private_calendars")
    assert allowed["can_edit"] is True
    # A read-only-only configuration is refused.
    ro_settings = {"private_calendars": [
        {"kind": "caldav", "base_url": "https://caldav.example", "username": "sam", "password": "pw", "read_only": True},
    ]}
    ro = _write_access_for(_ctx("sam"), ro_settings, "sam", "private_calendars")
    assert ro["can_edit"] is False
    assert ro["read_only_reason"] == "Private calendar is read-only."


async def test_add_routes_to_private_connector(monkeypatch):
    from services.execution.handlers import calendar as cal
    conn = _FakeConnector(kind="caldav", owner="sam", read_only=False)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["private_calendars"]))
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_private_calendar_connectors", lambda _settings, _caller: [conn])
    req = CalendarRequest(
        user_context=_ctx("sam"),
        action="add", summary="Dentist", start_time="tomorrow 7pm",
        integration="private_calendars",
    )
    res = await handle_calendar(req)
    assert res.status == "SUCCESS", res.message
    assert len(conn.added) == 1
    assert conn.added[0]["summary"] == "Dentist"
    assert res.detail.get("event_id") == "uid-new-1"


async def test_add_to_read_only_private_connector_refused(monkeypatch):
    from services.execution.handlers import calendar as cal
    conn = _FakeConnector(kind="caldav", owner="sam", read_only=True)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["private_calendars"]))
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_private_calendar_connectors", lambda _settings, _caller: [conn])
    req = CalendarRequest(
        user_context=_ctx("sam"),
        action="add", summary="Dentist", start_time="tomorrow 7pm",
        integration="private_calendars",
    )
    res = await handle_calendar(req)
    assert res.status == "FAILURE"
    assert "read-only" in res.message.lower()
    assert conn.added == []


async def test_delete_and_update_route_to_private_connector(monkeypatch):
    from services.execution.handlers import calendar as cal
    conn = _FakeConnector(kind="caldav", owner="sam", read_only=False)
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["private_calendars"]))
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_private_calendar_connectors", lambda _settings, _caller: [conn])
    del_res = await handle_calendar(CalendarRequest(
        user_context=_ctx("sam"), action="delete",
        integration="private_calendars", event_id="uid-1",
    ))
    assert del_res.status == "SUCCESS", del_res.message
    assert conn.deleted == ["uid-1"]
    upd_res = await handle_calendar(CalendarRequest(
        user_context=_ctx("sam"), action="update",
        integration="private_calendars", event_id="uid-1", summary="Renamed",
    ))
    assert upd_res.status == "SUCCESS", upd_res.message
    assert conn.updated and conn.updated[0][0] == "uid-1"
    assert conn.updated[0][1]["summary"] == "Renamed"


async def test_private_write_without_connector_fails_fast(monkeypatch):
    from services.execution.handlers import calendar as cal
    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["private_calendars"]))
    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(cal, "_private_calendar_connectors", lambda _settings, _caller: [])
    req = CalendarRequest(
        user_context=_ctx("sam"),
        action="add", summary="Dentist", start_time="tomorrow 7pm",
        integration="private_calendars",
    )
    res = await handle_calendar(req)
    assert res.status == "FAILURE"
    assert "No private calendar" in res.message


# ---------------------------------------------------------------------------
# Shared scope (Daily Brief / widget): private calendars never leak in
# ---------------------------------------------------------------------------

def _mixed_private_events(now):
    return [
        {
            "integration": "nextcloud",
            "calendar_type": "private",
            "owner": "sam",
            "id": "uid-sam-1",
            "summary": "Sam private",
            "start_time": now.isoformat(),
            "end_time": None,
            "calendar": "Sam",
        },
        {
            "integration": "nextcloud",
            "calendar_type": "family",
            "calendar": "Family",
            "id": "uid-fam-1",
            "summary": "Family dinner",
            "start_time": now.isoformat(),
            "end_time": None,
        },
    ]


async def test_shared_scope_excludes_even_the_callers_own_private_calendar(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)

    async def fake_nextcloud(_req, _lo, _hi):
        return _mixed_private_events(now)

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["nextcloud"]))
    monkeypatch.setattr(cal, "_read_nextcloud", fake_nextcloud)
    monkeypatch.setattr(cal, "_read_skylight", lambda *a, **k: [])
    monkeypatch.setattr(cal, "_read_ical", lambda *a, **k: [])
    # The owner reads with scope=shared (Daily Brief / widget): the shared
    # output must be free of private calendars -- even the caller's own.
    req = CalendarRequest(user_context=_ctx("sam", family_role="father"), action="read", scope="shared")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    summaries = [e.get("summary") for e in (res.events or [])]
    assert "Sam private" not in summaries
    assert "Family dinner" in summaries


async def test_personal_scope_keeps_the_callers_own_private_calendar(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)

    async def fake_nextcloud(_req, _lo, _hi):
        return _mixed_private_events(now)

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["nextcloud"]))
    monkeypatch.setattr(cal, "_read_nextcloud", fake_nextcloud)
    monkeypatch.setattr(cal, "_read_skylight", lambda *a, **k: [])
    monkeypatch.setattr(cal, "_read_ical", lambda *a, **k: [])
    req = CalendarRequest(user_context=_ctx("sam"), action="read", scope="personal")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    summaries = [e.get("summary") for e in (res.events or [])]
    assert "Sam private" in summaries  # the owner sees their own private events
    assert "Family dinner" in summaries


async def test_shared_scope_excludes_another_users_private_calendar_too(monkeypatch):
    from services.execution.handlers import calendar as cal
    now = datetime.now(UTC)

    async def fake_nextcloud(_req, _lo, _hi):
        return _mixed_private_events(now)

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", _async_integrations(["nextcloud"]))
    monkeypatch.setattr(cal, "_read_nextcloud", fake_nextcloud)
    monkeypatch.setattr(cal, "_read_skylight", lambda *a, **k: [])
    monkeypatch.setattr(cal, "_read_ical", lambda *a, **k: [])
    # Even a parent/admin gets no private content in shared scope.
    req = CalendarRequest(user_context=_ctx("bob", is_admin=True), action="read", scope="shared")
    res = await handle_calendar(req)
    assert res.status == "SUCCESS"
    summaries = [e.get("summary") for e in (res.events or [])]
    assert "Sam private" not in summaries
    assert "Family dinner" in summaries


async def test_a_slow_calendar_server_does_not_hold_up_everything_else(monkeypatch):
    """Listing waits for Nextcloud off the main thread: other requests go on meanwhile."""
    import threading

    from services.execution.handlers import calendar as cal

    main, seen = threading.get_ident(), []

    def listing(*_args):
        seen.append(threading.get_ident())
        return []

    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: SimpleNamespace(calendar_client=lambda: listing()))
    monkeypatch.setattr(cal, "_nextcloud_list_calendars", listing)
    monkeypatch.setattr(cal, "_private_calendar_connectors", lambda _settings, _caller: [SimpleNamespace(list_calendars=listing, read_only=False)])
    res = await handle_calendar(CalendarRequest(user_context=_ctx("sam"), action="list"))
    assert res.status == "SUCCESS" and len(seen) == 3 and main not in seen
