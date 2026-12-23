# Calendar

One agenda over every family calendar: Nextcloud (CalDAV), Skylight and iCal
subscriptions. Route `/calendar` (`services/ui/src/pages/Calendar.tsx` →
`components/calendar/CalendarApp.tsx`); the dashboard `UpcomingEventsWidget`
reads the same endpoint.

## Jarvis OS calendar model and access policy (Track A)

Jarvis OS treats calendars as a mix of shared family views and owner-only
private calendars, enforced server-side and mapped to Identity users. This is
the contract for Daily Brief and calendar work. It is implemented: capability
metadata and write enforcement live in
`services/execution/handlers/calendar.py`, private calendars in
`services/execution/calendar_connectors.py`, and the per-user configuration
(including encrypted private-connector credentials) in Identity's
`UserCalendarSetting`. Outlook/Graph remains an optional follow-up provider
next to the CalDAV presets.

### Sources and aggregation

- **Skylight is the primary aggregate family view.** It can contain multiple
  feeds: the household family calendar, member/profile calendars or categories,
  and external feeds such as Google or subscribed iCal calendars. Preserve
  source metadata (feed/calendar, profile/category, integration, read-only
  capability) on every entry.
- **Nextcloud calendars and iCal subscriptions** are additional sources. Some
  calendars are private (see below); configured source priority drives default
  selection and duplicate resolution (no hardcoded priority).
- **Private calendars are provider-neutral.** A user's private calendar can be
  backed by Nextcloud CalDAV, MailCow/SOGo CalDAV, or Outlook/Graph (for cloud
  Exchange/Outlook accounts), with per-user provider settings and encrypted
  credentials/tokens in Identity. Existing MailCow accounts should be reusable.
- **Daily Brief** aggregates all enabled household-visible sources, collapses
  duplicate/near-duplicate events using source labels and configured priority,
  shows today + upcoming events, and warns on stale/unavailable sources. It is
  read-only in the brief. Shared brief output must never include private
  calendars; a personal addendum may read the owner's private calendar only in
  the owner's private scope/device and must not be read aloud on shared
  speakers.

### Access matrix (target)

| Entry/calendar type | View | Edit/delete |
|---|---|---|
| Household family calendar (e.g. "The Summers") | Everyone in the household | Parents/admins only |
| Member/profile entries (e.g. a child's name mapped from Skylight profile/category) | Everyone in the household | The mapped Identity user and parents/admins |
| External feeds inside Skylight (Google/iCal/etc.) | Household by default, or per-feed visibility setting | Read-only unless the upstream provider supports writes and a parent allows it |
| Personal private calendar (Nextcloud, MailCow/SOGo, Outlook Graph) | Owner only; never exposed to parents/admins or shared brief | Owner only |

- Map Skylight profile/category labels to Identity users dynamically through
  existing Skylight member/name mapping (`services/gateway/skylight_scope.py`,
  `skylight_name`) - never hardcode household names. The household/family
  label resolves to the shared family calendar policy; unmapped profiles stay
  view-all/edit-parent-admin until mapped.
- Parents/admins use the existing role convention. Gateway/execution responses
  attach `can_edit`/`can_delete`/`read_only_reason` capabilities and enforce
  them server-side on writes; UI hiding alone is not enforcement.
- Working policy (2026-12-20): private calendars are strictly owner-only with
  no parent/admin content access; parents/admins edit all household and mapped
  member-profile entries; mapped members edit their own profile entries;
  external feeds are read-only by default unless the upstream provider and a
  parent allow writes. MailCow/SOGo CalDAV and Nextcloud CalDAV are both
  supported provider-neutrally; MailCow/SOGo is the recommended default for new
  private calendars. Still to confirm: whether existing Nextcloud private
  calendars need migration/import and whether users choose their provider per
  user.

#### Server-side enforcement

Every event and calendar listing carries capability metadata
(`can_edit`, `can_delete`, `read_only_reason`) computed by
`services/execution/handlers.calendar.calendar_entry_access`. The same function
is the single enforcement point consulted by the add/update/delete paths, so a
client cannot write to a calendar it may not edit:

- private calendars: only the owner may view/edit; parents/admins are refused
  and the calendar is never returned to another user (so the shared Daily
  Brief/widget scope stays free of private calendars). A private calendar
  whose connector is read-only stays read-only even for its owner;
- member/profile entries: editable by the dynamically mapped Identity user and
  by parents/admins;
- external feeds (iCal/Google inside Skylight): read-only by default;
- family calendar: editable by parents/admins only.

Private-connector writes are routed explicitly: `add`/`update`/`delete`
targeting a private CalDAV integration (`private_calendars` or a
private-only connector kind) go through the caller's own connector and are
owner-only and write-capable-checked, failing fast with a clear error when
nothing matches or the connector is read-only -- they never fall through to
the Nextcloud personal-data provider path. Calendar listings from private
connectors carry the same `can_edit`/`can_delete`/`read_only_reason`
capability metadata as every other source.

#### Provider-neutral private calendars

Private calendars are backed by a CalDAV connector abstraction
(`services/execution/calendar_connectors.py`) with runtime-derived presets for
Nextcloud CalDAV and MailCow/SOGo CalDAV (Outlook/Graph optional follow-up). A
connector is scoped to one Identity owner -- credentials and host come from
per-user settings, never hardcoded here -- and every read/write is owner-only.
Supported operations: calendar list/sync/read and writes where the provider
supports them.

The configuration lives in Identity's per-user `UserCalendarSetting` under
`private_calendars`: a list of `{kind, base_url, username, password,
read_only?, label?}` entries (`kind` is `nextcloud`, `mailcow`, `sogo` or
generic `caldav`; unknown kinds are refused). Passwords are encrypted at rest
(`password_enc`, Fernet) and never leave Identity: `GET /api/calendar/settings`
returns `has_password` instead of the secret, an update that omits a password
keeps the stored one for the same kind/host/account, and only the runtime
settings handed to execution carry the decrypted password. The calendar page's
Sources panel manages these entries (add/remove, read-only flag), the
per-feed visibility of iCal subscriptions (`ical_feed_visibility`), and the
duplicate-collapsing switch (`priority_wins`).

#### Multi-source aggregation and dedupe

Reads merge Skylight (primary), Nextcloud, iCal and private CalDAV sources,
keeping source metadata/labels on every entry. Near-duplicate events across
sources are collapsed using the configured `calendar_settings.priority`
(integration -> rank) and `priority_wins`; when `priority_wins` is set the
highest-priority source's copy is kept and the others are noted under
`duplicate_sources`. Source health drives `available`/`soft` warnings so the UI
can surface temporarily unreachable sources.

Daily Brief shared scope aggregates household-visible sources only and never
includes private calendars; a personal addendum may read the owner's private
calendar only in the owner's private scope.

## Path

| Piece | Where |
|---|---|
| Events | `GET/POST/PUT/DELETE /api/communication/calendar/events` (gateway) → `POST /execute/calendar` |
| Handler | `services/execution/handlers/calendar.py` |
| Settings (default, disabled sources, iCal URLs + per-feed visibility, people, priority/priority_wins, private CalDAV connectors) | `GET/PUT /api/calendar/settings` → identity |

## Reading

- `GET …/events?start=YYYY-MM-DD&end=YYYY-MM-DD` loads that window (capped at
  120 days). The page asks for exactly what is on screen: agenda (60 days),
  day, week, or the 42-day month grid. Without `start`/`end` a read is
  yesterday to +7 days (widget, voice, leave-by reminders).
- Nextcloud: every VEVENT in the user's calendars (not birthday/contact/holiday
  calendars). Repeating events (RRULE/RDATE minus EXDATE) are expanded into the
  window, one entry per occurrence, keeping the event's length. Each entry
  carries the event's UID as `id`, plus `all_day` and `recurring`.
  Not handled: per-occurrence overrides (RECURRENCE-ID); the series is shown.
- Skylight: its own API, already expanded; `id` is the Skylight event id.
- iCal: fetched and parsed per read; read-only.
- Times are made aware with pytz `localize` in `TIMEZONE` (never
  `replace(tzinfo=…)`, which used local mean time and put events added from
  the app 28 minutes late in a zone such as America/Denver).

Each source reports `available`/`soft` so the page can say "temporarily
unreachable" and poll every 30 s instead of every 5 minutes.

Each day shows its weather (an icon and the high/low) for about a week ahead,
from the person's own forecast place or the household's; days without a
forecast look as before. See docs/WEATHER.md, Calendar.

## Changing events

- **Add**: title + free-text time ("tomorrow at 2pm"), into the chosen or
  default writable source; one hour long.
- **Edit / delete** act on the event's `id` (Nextcloud UID or Skylight id).
  The old title-substring match is kept only for callers without an id
  (voice/LLM tools), and it changes every event whose title contains the words.
  An edit that moves the time keeps the event's length; an untouched time is
  not sent (re-saving it turned all-day events into midnight appointments).
  A repeating Nextcloud event is edited or deleted as a whole series, and the
  dialog says so. iCal events open read-only.
- Sources: enable/disable, add or remove iCal feeds (each feed can be hidden
  from the household agenda individually), map calendar accounts to people
  (colours and names), choose whether the highest-priority source wins
  duplicate events, manage owner-only private CalDAV connectors (host,
  username, encrypted password, read-only), and phone reminders (off or 10 to
  120 minutes before; saving also records this device's time zone).

## Background

`services/execution/leave_by.py` (every 5 minutes) reads each person's next
few hours and sends a "leave by" notice for events with a location (see
`docs/BACKGROUND_JOBS.md`).

`services/execution/calendar_reminders.py` (every 2 minutes) sends a
`calendar` phone notice before each of a person's own events, using the same
reading and the same "whose event is this" rule as leave-by
(`leave_by.events_for`, `belongs_to`): a household event with nobody's name
on it reminds nobody. Per-person calendar settings
(`PUT /api/calendar/settings`):

| Key | Meaning |
|---|---|
| `reminder_minutes` | Minutes before an event the notice goes out. Unset = 30, 0 = off, at most 1440. |
| `timezone` | IANA zone the reminder's clock times and the 8:00 morning use. Unset = the household zone (`timezone` setting). |

A timed event reminds once, when its start is within `reminder_minutes`
(title "Dentist at 1:25 pm", body "In 25 min at 12 Oak St."). An all-day
event (flagged, or starting at local midnight) reminds at 8:00 on each day it
covers, until 10:00; later than that the day's notice is skipped. Telemetry's
`once` key (`calendar:<event id>:<start>`, or `:<date>` for all-day) keeps a
reminder from repeating across rounds and restarts.

## Tests

- `services/execution/tests/test_calendar_handlers.py`,
  `test_calendar_window_and_uid.py`: merge, failures, noise calendars,
  window, recurrence, EXDATE, local time, edit/delete by UID, read-only iCal
- `services/execution/tests/test_calendar_access.py`: the access model
  (family/member/external/private), capability metadata, write enforcement,
  dynamic member mapping, connector behavior, dedupe/priority, shared-scope
  exclusion of private calendars (Daily Brief/widget)
- `services/execution/tests/test_calendar_reminders.py`: lead, off, all-day
  mornings, per-person zone
- `services/identity/tests/test_calendar_reminder_settings.py`: the reminder
  keys are stored and validated
- `services/identity/tests/test_calendar_private_settings.py`: private
  connectors are stored encrypted and never returned, round-trip keeps the
  secret, runtime load decrypts, nonsense is refused
- `services/gateway/tests/test_calendar_proxy.py`: window and scope
  forwarding
- `services/ui/src/components/calendar/CalendarApp.test.tsx`: range per
  view, edit by id, read-only events, reminder setting, private-calendar
  management, feed visibility, duplicate collapsing
