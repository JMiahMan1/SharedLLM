# Family member page

One page per child that brings everything Jarvis knows and every control a
parent has into one place, the way the commercial family-safety apps do. It
replaces the old single-column `/guardian` page (its cards are reused, not
copied); the guarding side now has its own top-level `/guardian` page.

## What we modelled it on (researched 2026-10-24)

| App | Rating (Security.org 2026) | What its parent view does best |
|---|---|---|
| **Aura** | **9.6 / 10, ranked #1** | One dashboard with every family member at a glance; each child's profile has a **Pause** button at the top, **Bonus Time** as a reward, daily limit plus per-app and per-category limits, Bedtime / Focus Time / custom Schedules, screen time broken down by app and website, safe-zone location alerts |
| Bark | 9.5, #2 | Alerts with the triggering context, a severity and talking points; weekly summary of top apps, contacts and trends |
| Qustodio | 9.3, #3 | A minute-by-minute **activity timeline** (sites, apps, searches, YouTube), 7/15/30-day averages, weekday vs weekend rules |
| The phone's own controls (Android's screen-time tools) | free baseline | A child profile with a **Controls** tab: daily limit by weekly schedule, bedtime, app limits, app-install approvals, device location, remote lock |

We follow **Aura**, the highest rated, for the structure: members at a glance,
then one profile per child with the urgent actions on top and controls one
tap away. Two things Aura is weaker at are taken from the next in line:
Bark's concern cards (context + severity + what to say) and Qustodio's
timeline.

Sources: security.org/parental-controls/best, aura.com/parents,
support.google.com/families, techadvisor.com Qustodio review.

## Who sees what

The server decides; the page only hides what the server already refuses.

- **Which members:** identity's `may_view_raw_data` rule. A minor's page is
  open to an admin, the father and the linked mother (any mother when none is
  linked). The father and the mother also share their own collected data with
  each other, so each sees the other's page: read-only (`can_manage` is false,
  so no pause, bonus, lock or rules), with the technical side for the father
  only, as for a child. Any other adult's collected data stays their own.
- **Father / admin:** every section, including **Devices** (technical data).
- **Mother:** every personal section (time, apps, web, activity, location,
  health, faith, journal, all controls) but **no technical data**: no Devices
  section, and the server strips technical fields everywhere else (device
  ids, package names, app versions, IP/network, permission and service
  states, sync timestamps, tokens).
- **Calls, texts and message notifications** are the parents' only, by the
  same rule as the rest of the raw data: a child's are an admin's (every admin
  is a parent), their father's and (linked) mother's; the father's and the
  mother's are each other's; a grown member's are their own. Anyone else gets
  the feed, recap, concerns and guidance without them (`comms_hidden`), and
  the **Calls & messages** tab is not offered (`may_view_comms`; identity's
  status says `comms`).

## Layout

Desktop: the member strip on top, a left rail of sections, a two-column card
grid (Overview flows its cards in two columns so short ones leave no gaps).
Phone: the member strip scrolls sideways with the children first and the one
shown kept in view; a compact header (picture, name, where they are and
battery, with a clear state) and the four quick actions on one row, with lock
and bonus choices and a confirming message; sections are a sticky,
sideways-scrolling tab bar with short words ("Calls", "Apps", "Faith"; the
full name is the tab's label), the chosen tab kept in view and a fade where
more tabs hide, and the content starts below it so it is not covered while
scrolling. One column on a phone. Overview puts what needs a parent first:
today, requests, concerns, then the week. Every on/off setting (school days,
apps, install approvals, the web filter and its categories) is a switch; the
weekly schedule shows Unsaved, Save and Discard. Every chart has a text
summary and a loading, empty and error state; nothing is invented when data is
missing.

1. **Member strip (at a glance):** avatar, name, a status dot (in use,
   locked, paused, bedtime, offline) and today's screen time against the
   limit as a small ring.
2. **Profile header:** name, age and role; what they are doing now (device,
   app, for how long) and where (place name), last seen; quick actions:
   **Pause / Resume**, **Bonus time**, **Lock now**, **Talk**.
3. **Overview:** today's screen time ring vs the limit; a 7-day bar chart with
   the daily limit line and the 7-day average; top apps today; open requests
   (more time, app installs, websites) with approve/deny inline; concerns
   (severity, context, what to say); location mini-map; last night's sleep;
   the next routine ("Bedtime in 2 h 10 min").
4. **Time:** weekly daily-limit schedule (a row per day),
   Bedtime / Focus / School routines, per-app and per-category limits, bonus
   time, an hour × day usage heatmap for the last 14 days, request history.
5. **Apps & web:** apps with today's and the week's time, category and state
   (allowed, limited, blocked, awaiting approval); install approvals; web
   filter state, blocked categories, the family's own lists, recent web
   activity and "ask a parent" requests.
6. **Activity:** the timeline (media, Bible, games, calls and texts, web, app
   sessions), filterable by kind, one day at a time, with 7/15/30-day totals.
7. **Location:** map with the current position and family places, today's
   trips, place arrivals/departures.
8. **Health & wellbeing:** sleep (last 14 nights), steps, check-ins, digital
   wellbeing, under the health sharing rules.
9. **Faith & growth:** the weekly recap, prayer and guidance, the talk journal,
   suggestion lanes and recommendations.
10. **Devices (father/admin only):** every device of the child: model, OS, app
    version and build, last seen, battery, guard state (device admin,
    Accessibility guard, web filter VPN, usage access, notification access,
    Health Connect), permissions, last sync per feed, tamper events, offline
    unlock code set or not.

## As built (2026-10-24)

**Route:** `/family/member/{child}` (`pages/FamilyMember.tsx`), with
`?section=time|apps|activity|location|health|faith|devices`. `/family/member`
opens the first child the viewer may see; `/guardian?child=…` (older notices)
opens that child's page. Concern, recap, request, tamper and "I need to talk"
notices open the child's page. `/guardian` is now its own top-level page (a nav
entry after Family, offered to every role); Health → Family guardian links to
it, and it links on here.

### Who sees what, as enforced

| Viewer of a child | Page | Technical side | Devices endpoint |
|---|---|---|---|
| Father, admin | yes | yes | 200 |
| Linked mother (any mother when none is linked) | yes | stripped | 403 |
| Sibling, other adult | 403 on every data route | | 403 |

| Viewer of a parent | Page | Technical side | Devices endpoint |
|---|---|---|---|
| The father, viewing the mother | yes, read-only | yes | 200 |
| The mother, viewing the father | yes, read-only | stripped | 403 |
| The child themselves | 403 on raw data (`may_view_raw_data`) | | 403 |

- Identity: `may_view_technical_data(viewer, subject)` next to
  `may_view_raw_data` (raw-data access, and admin or father; a member's own is
  theirs). `GET /api/internal/may-view-raw` returns `{allowed, technical}`;
  `GET /api/screen-time/{u}/rules` returns `technical` for the caller.
- Gateway: one `_raw_data_access` check for `/api/usage/{u}` and
  `/api/guardian/recap|concerns|activity/{u}` (and guidance), then
  `member_page.strip_technical` for anyone without the technical side. The
  stripped keys (any depth) are device ids and keys, model, manufacturer,
  OS and app versions and builds, capabilities, IP and network, guard,
  permission and approval states (`protected`, `app_approvals`,
  `permission_approvals`), sync sources and timestamps, tokens, and the model
  that reviewed a concern. `/api/screen-time/{u}/status` strips the same and
  says `technical` so the page knows whether to offer Devices.
- `GET /api/family/member/{u}/devices` (identity `GET /api/family/devices/{u}`)
  serves the Devices section to the father and admins only, 403 otherwise.
- `GET /api/guardian/concerns/{u}/export?format=csv|json` is narrower than raw
  data: the caller must pass `_raw_access` and be an admin or one of the
  child's parents (`/api/internal/guard/parents/{u}`). In practice only
  monitored children carry concerns; a grown member's raw data is their own,
  so nobody else, admins included, can open that list. CSV cells are
  formula-neutralized and responses are `no-store`.
  The same two gates protect `POST /api/guardian/concerns/{u}/{id}/review`
  (a parent's or admin's confirmed/false-alarm verdict and note) and
  `GET /api/guardian/concerns/{u}/{id}/image`, which returns one concern's
  image as a file attachment. Jarvis never displays a concern image; the
  encoded payload is kept encrypted for 30 days solely for that export.
- **Package names stay** for the mother: every app control (block, minutes,
  approve an install) is keyed by one. The page shows app names only.

### Sections and their sources

| Section | Shows | From |
|---|---|---|
| Member strip | avatar, state dot and word (on the phone, not on the phone, locked, paused, bedtime, no report today), today's ring | `/api/screen-time/{u}/status`, `/api/usage/{u}` |
| Header | name, role, now (lock reason or last app in use, last use), where (family place or "away", fix age), Pause/Resume, Bonus (+15/30/60), Lock now (30 min, 1 h, 2 h), Talk (family chat) | status, usage, `/api/users/location/all`, `/api/geo/zones`, `pause`/`bonus` |
| Overview | today ring vs limit with time left, bonus and the next routine; open requests (more time, apps, permissions, sites) answered inline; 7-day bars with limit line, average and over-limit days; concerns (severity word and icon, surrounding context and absolute time, what to say from the week's guidance; admins and the child's parents can confirm or mark a false alarm - the same picture or video is then never flagged again for that parent's children, also when it is re-sent smaller or at another quality, until it is confirmed -, download the whole retained list as CSV or JSON, and download a flagged image as a file - never shown in the page); top apps today; mini-map; last night's sleep | status, usage, `/api/screen-time/requests`, `/api/guard/requests`, `/api/guardian/concerns` and `/guidance`, `/api/health/family` |
| Time | weekly schedule (a row per day: own limit or the everyday/weekend one it falls back to, school day), bedtime and school routines; 14-day hour × day heatmap; answered time requests; the viewer's offline unlock code | rules (`day_limits` is new), `/api/guardian/activity`, requests, `/api/guard/offline-code` |
| Apps & web | open app/permission/site requests; each app with today's and the week's time and state (allowed, limited, blocked, awaiting approval), install approvals and permission gating; web filter, lists; recent websites (visited, blocked); answered requests | status rules, usage, guard requests, activity (`web`) |
| Calls & messages (parents only), right after Overview | totals for today / 7 / 30 days (calls, missed, talk time, texts sent and received, app messages), who they are most in touch with, every call and message by day with its whole text, filter by calls / texts / app messages, search; a "today" card with a link on Overview | `/api/guardian/comms/{u}?days=` (the whole log for the window, up to 3000) |
| Activity | timeline one day at a time, filter by media, Bible, games, calls & texts, web, app; totals over 7/15/30 days | `/api/guardian/activity` (last 200 events, said when the record is shorter than the window) |
| Location | map centred on the child, today's trips as departures and arrivals, family places | locations, `/api/geo/trips?user_id=`, zones |
| Health | sleep for 14 nights (bars, average), steps for 14 days (bars, goal, average), today's phone habits | `/api/health/family?day=` (sharing rules), `/api/geo/steps?user_id=` (activity sharing), usage |
| Faith & growth | weekly recap, praying for …, talk journal, suggestion lanes | existing cards |
| Devices (father, admin) | each device: model, Android and build, app version and build, last seen, address, first seen, battery; protection the phone reported (device admin, device owner, Accessibility guard, web filter allowed and running, usage access); tamper reports; which parents set an offline code | `/api/family/member/{u}/devices` |

### Shared voice devices and media accounts

Hub/voice satellites, speakers and TVs are assigned under **Admin > Users & Devices > Voice satellites, speakers & TVs**, not on a member's page. One device may be assigned to one person or to several people (for example both parents sharing a kitchen satellite); removing everyone marks it shared. HomeHub sync updates labels and rooms only and preserves the assignment rows (`HubDeviceAssignment`).

A confident voice match always selects that person. If the voice is missing or uncertain (below threshold, tied/ambiguous candidates, low margin), a device with exactly one assigned person uses that configured owner; shared and multi-person devices use the household/system default account, never an arbitrary assignee. The same identity decides media account attribution: Music Assistant and Audiobookshelf playback use the identified person's own server/credentials or their account on the household Music Assistant, and default to the household account when identity falls back. Details and API fields are in `VOICE_RECOGNITION.md` and `MEDIA_PLAYER.md`.

Charts are recharts (`components/member/charts.tsx`): one sky hue for the
measure, amber plus the words "over the limit" for a status, a dashed limit
or goal line, a dotted average, a tooltip on every bar, a text summary and a
screen-reader list. A day with no report is a gap, never a zero. Desktop: a
left rail and a two-column grid; phone: sticky sideways tabs, one column,
44 px controls (`e2e/family-member.spec.ts` checks both, for the father and
the mother).

### New data sources added

- The phone reports its protection (Guard plugin status plus usage access) as
  the device's `capabilities.guard` whenever it changes, from the five-minute
  usage sync (`PhoneUsageSync`); needs the next APK.
- Tamper reports are kept: the gateway's `/api/guard/tamper` records a
  `guard_tamper` device event on the child through identity's
  `POST /api/internal/guard/tamper/{u}` before telling the parents.
- Rules take `day_limits` (`{mon..sun: minutes}`), which wins over the daily
  and weekend limits in `common/screen_time.evaluate`.
- The child's own screen-time status poll can carry an `offline_schedule`
  snapshot (that child's bedtime/school windows, day limits, household
  timezone and the server's time) so the phone enforces scheduled locks while
  the server is unreachable - device-only, never sent to a parent's poll, no
  usage counters (`docs/MDM.md` "Offline schedule enforcement"). The Guardian
  page shows the snapshot's `synced_at` as "Offline schedule synced ..." on the
  member's own protection card (`PhoneProtectionCard`); this page (a parent
  looking at a child) does not show it.

### Persona & Reading Level (shipped 2026-12-22)

Two new quick actions in the profile header let a parent choose the child's assistant persona and reading level:

- **Persona:** picks a Biblical character that shapes how Jarvis talks to the child (e.g., "Balaam's Talking Donkey", "Noah's Ark"). The list matches the avatar presets. A parent opens the picker from the header; the child's current persona (or "Use household default") is shown as selected. Saving invalidates the family roster cache so the member strip and header update immediately.
- **Reading Level:** picks a vocabulary/sentence-complexity preset ("Child", "Teen", "Adult") that Jarvis uses when replying to the child. "No instruction (use default)" clears it. The parent-facing text says "Choose <child>'s reading level." Saving invalidates the same caches.

Both pickers use the shared `Modal` component (bottom sheet on phones, centred dialog from `sm` up) with focus trapping, Escape-to-close, and body scroll lock. They are visible exactly to the people the server allows (gated on `status?.can_manage` from screen time, which mirrors the parent-of-minor rule). The buttons are `member-persona` and `member-reading-level` in the profile header; the pickers are opened with `isParentView` and `targetUser={child}`, so the child's own values are used and the save call always targets the child's username. The server endpoints are `PUT /api/users/{username}/persona` and `PUT /api/users/{username}/reading-level` (the same endpoints the Identity page uses for self).

### Not built (no source yet)

- **Age**: birth year is in the child's private health profile only.
- **Per-category limits and app categories**: the phone reports packages, not
  categories.
- **Focus Time** and custom schedules: only bedtime and school routines exist.
- **Hourly screen time**: the phone reports a daily total; the heatmap shows
  recorded activity per hour instead, and says so.
- **"For how long"** in the header: no session start is reported.
- **Check-ins** for parents: they are not shared beyond burden signals.
- **Notification access, Health Connect, per-permission states and last sync
  per feed** in Devices: the phone does not report them yet.
- **Battery** stays in `/api/users/location/all` for every family member (the
  family map uses it); the page shows it only under Devices.

## When calls and texts go missing

A phone reads its calls and texts oldest first and moves its cursor past a row
only when the server says the row was kept. Execution answers a call or text it
could not hand to telemetry with a 503, so the phone keeps its place and sends
it again on its next run, and logs `activity not recorded for <user>` as a
warning (at most once a minute, with a count of the rest).

If texts were lost anyway (the phones were told "kept" during an outage), ask
the phones to read them again from the start of the outage:

```bash
docker exec sharedllm_telemetry python3 -c "
import json, os, urllib.request
body = json.dumps({'users': ['gracie', 'michele'], 'since': '2026-12-10T16:35:00+00:00'}).encode()
req = urllib.request.Request('http://127.0.0.1:11438/api/telemetry/comms_rewind', data=body, method='POST',
    headers={'Content-Type': 'application/json', 'X-Internal-Secret': os.environ['INTERNAL_SECRET']})
print(urllib.request.urlopen(req).read().decode())"
```

Each phone gets the request in the answer to its next health report (at most
ten minutes apart while it collects), moves its cursors back to `since` (never
forward), applies the request once and reads again. Telemetry drops what it
already has (`store.first_sighting`), so only the gap is filled. A request
lasts 14 days and `since` can be at most 14 days back. The re-read texts are
scanned for concerns like any other, so a parent can get a notice about an
older message.

Execution (host network) reaches telemetry through Caddy on
`127.0.0.1:11438`. It used to use telemetry's bridge IP, which stopped
working when `sharedllm_net` was recreated on 2026-12-10. Identity's stored
`host_telemetry_svc_url` setting overrides `.env`, so check both.

## Alarms for a member (shipped)

Every member has their own alarms: the Mobile App's Alarms page (`/alarms`)
lists the alarms, timers and reminders targeted at them — their own personal
ones, the household's shared alarms, and anything a parent set *for* them.

- A parent, guardian or admin creates an alarm **for** a member with the
  Alarms page's "For" selector (or `target_user` on
  `POST /api/communication/timers`). The alarm is stored with the member as
  its target and the parent as its `created_by`: it rings on the member's
  phone (`phone:<username>` target, ntfy push) and shows in the member's
  Alarms list as "For your device" to them and "For `<member>`" to the parent.
- The member can stop or snooze an alarm set for them (their notice's buttons
  and the Alarms page banner); only the creator or an admin can reschedule,
  reset or delete it. Children cannot set, route or delete alarms for anyone
  else — the execution service rejects a `target_user` they did not earn.
- The member page itself keeps showing the member's devices and notices; the
  Alarms page is where their alarms live. Household alarms remain admin-only
  and ring on every member's phone and the selected devices.

Docs: docs/FAMILY_HUB.md ("Alarms page and shared alarms"), docs/PUSH.md
(child-targeted alarm delivery). Tests:
`services/execution/tests/test_timer_target_user.py`,
`services/ui/src/test/Alarms.test.tsx`.
