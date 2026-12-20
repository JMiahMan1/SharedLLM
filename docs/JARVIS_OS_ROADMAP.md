# Jarvis OS roadmap: connected use cases, milestones, and feature maturity

Status: **active planning companion.** Reviewed 2026-12-20 against
[FEATURE_MAP.md](FEATURE_MAP.md), [PENDING_TASKS.md](PENDING_TASKS.md),
[CROSS_SERVICE_SYNERGIES.md](CROSS_SERVICE_SYNERGIES.md),
[JARVIS_OS.md](JARVIS_OS.md), and the category plans.

This document does not create a second backlog. `PENDING_TASKS.md` remains the
canonical list of individual open work; this roadmap does four things:

1. reviews what already exists and what is holding the platform back;
2. defines the shared service contracts that connect services safely;
3. spells out end-to-end family use cases with concrete "done when" checks;
4. sequences work into milestones and a repeatable feature-maturity process.

## 1. Review: what is already in place

### Strengths to build on

| Area | What already exists | Why it matters for the roadmap |
|---|---|---|
| Identity & policy | Users, roles, devices shared by several users, Guardian scopes, entity protection, encrypted credentials, linked accounts, voice signatures, audit stream | Every future service can share one permission model instead of re-deriving rules |
| Voice & ambient control | Gateway fast paths/intents/orchestrator, execution tools, HomeHub satellites, phone voice assistant, wake word, STT/TTS, voice recognition, whisper mode, weather/HomeHub events | The household already has natural entry points on phone, satellite, and UI |
| Home, presence & automation | HomeHub, execution control/announcements, automation timers/scheduler, geo presence/stars, telemetry, weather, garden, sound guard, media targets, calls/drop-in | The physical household and family data already meet in one stack |
| Knowledge & study | RAG on SQLite/sqlite-vec, SIM memory, Bible study service, Calibre/library indexing, Workspace Studio, Raven/harness/trainer, storage providers | The shared family brain has real sources and tools to stand on |
| Family life | Family hub/chat/Beloved, games, calendar, recipes/meal plan, health, chores/stars via Skylight, Guardian views, Family Member Page | Collaboration and care features exist in vertical slices ready to connect |
| Platform operations | Docker Compose stack, Caddy, CI images/deploys, backup/export scripts, OTA Android updates, MDM scaffolding, logging, control plane, structured docs/tests | We can grow safely if reliability, observability, and migration are explicit gates |

### What is limiting the next step

1. **Integration glue is uneven.** Many valuable loops still use point-to-point
   calls or duplicated state: device registries exist in more than one place,
   announcements/timers lack one quiet-hours/retry/ack path, and events are
   not consistently on one bus with one envelope and idempotency rules.
2. **The shared family brain is implicit, not a product.** RAG, notes, chat,
   Bible, media metadata, calendar, health, and workspaces each have their own
   storage and consent behavior. There is no single source registry,
   permission-scoped retrieval contract, citation/consent model, or user-facing
   "what Jarvis knows and why" view.
3. **Reliability gaps are visible to the family.** A missed announcement, a
   repeated announcement after acknowledgment, a call with no audio stream, or
   a failure with no trace erodes trust faster than a missing feature. These
   are milestone-zero concerns, not cleanup for later.
4. **Local-first primitives are partial.** Offline caches/outboxes exist for
   some chat/notes paths, but there is no shared encrypted device store,
   replication/conflict engine, Android document provider, or common
   import/export framework. Without them every new app becomes a silo and
   Nextcloud dependencies stay.
5. **Feature maturity is uneven and hard to see.** Many capabilities are
   implemented, some are partial, and several plans are ahead of the code.
   "Implemented" does not distinguish a sandbox prototype from a reliable
   default the family depends on every day.
6. **Governance and observability are incomplete.** Privacy boundaries for
   shared context and AI calls, structured tracing/redaction, admin
   diagnostics, and periodic backup/restore drills need to be designed into
   the integration contracts rather than added per feature.

## 2. The Jarvis OS integration spine

The most valuable next work is connecting services through a small set of
shared contracts. Build these once; let every use case consume them.

| Layer | Owning services | Shared contract to standardize | Why it unlocks the roadmap |
|---|---|---|---|
| Identity, roles & privacy | identity, gateway, homehub, control_plane/MDM | One resolved principal with roles/persona bundle, guardian/room/sharing scopes, and explicit data partitions; gateway resolves once and passes signed claims | Consistent kid/teen/parent/guest/partner boundaries across every service |
| Device & capability registry | control_plane, homehub, telemetry, execution | One canonical device record + capability schema (announce, play, mic, camera, display, print, control, Guard) + presence/health/last-seen | "Announce everywhere", media target resolution, calls, printing, and MDM stop guessing |
| Event bus & outbox | automation, execution, telemetry, homehub, gateway | Versioned event envelope (`event_id`, type, source, subject/user/room, privacy class, correlation ID, idempotency key, timestamp) and a retryable outbox with delivery status | Presence, weather, sensors, timers, alerts, approvals, and routines connect without silent drops |
| Shared context & memory | rag, gateway, identity, storage, domain services | Source registry + scoped retrieval/memory API with citations, consent, retention, export/delete, and privacy filters applied at retrieval time | Turns separate data stores into the shared family brain without leaking private data |
| Local-first data & sync | ui/Android, gateway, storage, domain services | Encrypted on-device store, outbox/replication, conflict rules, attachment handling, import/export framework, Android document provider/backup | One foundation for notes, chat, files, books, Bible, media metadata, and projects |
| AI runtime & tools | gateway, Raven/agent_loop, workspace_runtime, SIM | Tool registry, permission checks, citations/provenance, local-first inference policy, timeouts/cost/audit/approval gates | Family brain and creation workflows can act safely and explain themselves |
| Delivery, notifications & ack | telemetry/ntfy, execution, homehub, ui/Android | Typed notification/announcement priorities, categories, shared quiet hours, emergency bypass, delivery outbox, ack tracking, dedupe/no-repeat rules | One reliable delivery path for alarms, alerts, family nudges, and approvals |
| Observability & audit | logging, telemetry, control_plane, identity | End-to-end correlation IDs, centralized redaction, admin diagnostics ("why did this not fire?"), immutable audit for admin/guardian actions | Makes maturity measurable and failures supportable |

### Connection rules

- **One canonical owner per fact.** Devices, users, roles, media progress, and
  preferences each have one authoritative service; other services cache or
  subscribe rather than duplicating writes.
- **Contract before connector.** Each connection has a typed payload/schema,
  versioning, permission expectations, unit + contract tests, and a failure
  behavior.
- **Idempotent and observable by default.** Cross-service writes carry an
  idempotency key; retries and drops are visible; no fire-and-forget action is
  called "done" without a status trail.
- **Permission enforcement at the source.** The shared brain filters/redacts
  using identity claims at retrieval, not only in the UI. Private journals,
  Beloved/couple data, private health details, and child-sensitive data are
  excluded by default with explicit opt-in where appropriate.
- **No hardcoded household values.** Names, entity IDs, rooms, roles, users,
  addresses, and credentials come from identity/configuration or synthetic
  test fixtures.
- **Offline is a designed state.** Each app/feature defines local reads,
  queued writes, conflict display, and recovery instead of assuming the hub.
- **Every feature has an exit trace.** When a slice ships, update
  `FEATURE_MAP.md`, `PENDING_TASKS.md`, `CROSS_SERVICE_SYNERGIES.md` (the
  wire), and this roadmap/milestone.

## 3. End-to-end use cases to connect

These are the family loops worth engineering around. Each one crosses several
services and gives the roadmap concrete integration targets.

### U1. Household daily rhythm: morning, bedtime, and routines

**Services:** homehub, gateway, execution, automation, telemetry, identity,
geo, health, calendar, media, garden.

**Flow:** a time, voice command, presence change, or routine card triggers the
household sequence; identity/presence/quiet hours decide what is allowed; the
routine pulls calendar/weather/health tasks, starts music/radio, sets alarms
or timers, sends push/announcements to the right people/rooms, and records
acknowledgment.

**Connections to build:** shared quiet-hours helper; routine orchestration over
automation + execution; presence/device events on the bus; announcement
outbox/ack/dedupe; kiosk/family-hub routine cards; progressive wake alarms.

**Privacy/roles:** kids get age-appropriate routines and quiet windows; health
nudges stay personal; emergency/safety alerts can bypass quiet hours.

**Done when:** a real household morning/bedtime routine runs across phone,
satellite, and kiosk for a week with no lost alerts, acknowledged
announcements do not repeat, emergency bypass works, and a failure can be
traced from one admin view.

### U2. Shared family brain: ask, understand, act, remember

**Services:** gateway, rag, identity, storage, workspace_runtime, domain
services (notes, chat, calendar, Bible, media metadata, health, recipes), local
and hub AI runtime.

**Flow:** voice/chat asks a household question ("What did we decide about the
trip?", "Summarize our notes on that book", "What is on the meal plan and what
do we need to buy?"); identity resolves the person/role; retrieval consults
only permitted sources; answers cite their sources; the person can open the
source, turn an answer into an action/card, save a note, or correct/delete a
memory.

**Connections to build:** source registry; permission-scoped retrieval API;
citations and provenance metadata; memory save/forget/export; indexing hooks
for notes/chat/calendar/Bible/workspaces/media/projects; local fallback when
the hub is unreachable; audit of which source was used.

**Privacy/roles:** private journals, Beloved/couple space, private health
details, and child-sensitive data are excluded by default; sharing is explicit
per source/person; family-brain answers never mix private spaces into shared
cards.

**Done when:** a set of real family questions returns cited answers from at
least three sources; automated boundary tests prove no cross-space leaks;
users can inspect, correct, export, and delete stored memories; voice and chat
both use the same retrieval contract.

### U3. Family collaboration session: chat -> notes -> decisions -> tasks

**Services:** chat (planned native service / Talk interim), notes (planned),
gateway, execution, ui, family hub, workspace_runtime, automation, telemetry,
geo/stars, Guardian.

**Flow:** a family member starts a thread or "household meeting" card; the
family discusses in chat, captures shared notes/agenda in one object, records
decisions, assigns tasks/chores or calendar events, and receives reminders;
completion feeds stars/hub celebration; decisions remain searchable in the
shared brain.

**Connections to build:** shared collaboration object model and permissions;
realtime/offline-safe edits with conflict handling; card/action protocol across
chat, family hub, kiosk, and TV; chat actions that create calendar/automation
items; notes/docs linked to workspaces and the shared brain; Beloved removed to
its own parents-only app.

**Done when:** a family can run a meeting from agenda to decisions, notes, and
assigned follow-ups on phone and web, the thread is searchable by the shared
brain for authorized members, offline edits merge cleanly, and children/guests
cannot see Beloved or private spaces.

### U4. Media everywhere: play, continue, and go offline

**Services:** execution media, music-assistant, audiobookshelf, homehub
playback targets, video (planned), gateway, ui/Android, storage, identity,
telemetry.

**Flow:** a request from voice, phone, UI, or a routine resolves the best
permitted playback target/group; playback starts with kid/parent safety rules;
progress and queue sync across devices; the person can hand off between phone,
house speakers, TV/cast, and car; requested items can be cached offline with
quota/pin/eviction rules.

**Connections to build:** unified library/progress/subscription abstraction
across MA, Audiobookshelf, local files, and video; one capability/RBAC target
resolver for play/announce/cast; signed offline cache and storage quotas;
screening/safety before play/cache; subscription refresh jobs; cross-device
resume.

**Done when:** start a book or album on phone, continue on the kitchen
speaker/TV without losing position, use a downloaded item offline on a real
phone, kids' filters apply consistently, and all progress/export is visible to
the owner.

### U5. Bible study, devotion, and family worship rhythm

**Services:** bible, gateway, execution, ui, homehub/announce, family hub/chat,
calendar/automation, rag/storage.

**Flow:** a daily verse/devotion/plan surfaces on the family hub or chat;
someone can respond, add a prayer request, open study notes, or optionally
announce/read it at family-worship time; study help answers with citations and
age-appropriate depth; memorization/games/plans feed achievements/stars.

**Connections to build:** Bible gateway proxy parity; offline library and
commentary/translation downloads; devotion thread/card on the family surface;
consent-gated prayer requests and answered history; study-note indexing into
the shared brain; seasonal/calendar hooks; quiet-hours-aware optional
announcement.

**Done when:** the family can complete a daily devotion/study loop on phone,
TV/kiosk, and satellite; Scripture/study answers cite sources with depth
controls; a study note can be found later by authorized family members; the
service still works with the hub offline for downloaded content.

### U6. Home safety, awareness, and presence

**Services:** homehub, telemetry, automation, execution, geo, control_plane,
gateway, ui.

**Flow:** sound/sensor/weather/presence events enter the event bus; rules
evaluate who is home and what role/quiet-hours policy applies; priority
announcements, push notifications, and device actions fire; emergency alerts
bypass quiet hours and require/record acknowledgment; entity protection blocks
unapproved lock changes; failed deliveries retry and appear in diagnostics.

**Connections to build:** canonical device registry and capability schema;
presence arrival/departure events; sound-event catalog wired to announcements;
one rule/outbox path with ack/dedupe; entity-protection audit; HA-outage direct
fallback.

**Done when:** scripted smoke/CO/leak/arrival scenarios deliver and record
acknowledgment on the right devices, failures retry and surface to parents,
no protected entity changes without permission, and a support view explains
each step of the flow.

### U7. Managed family devices and digital stewardship

**Services:** identity, control_plane/MDM, jarvis-guard agent, gateway, ui,
homehub, telemetry, Windows/Android clients.

**Flow:** a parent-admin enrolls a child's device (Android or Windows) into one
managed record; binds it to the child profile and Guard policy (bedtime/school
windows, time budgets, app allowlist/budgets/install approvals, web filter);
Guard reports tamper/ask-for-time/limit events; the parent approves via push,
chat, or hub card; the child sees status and next steps; audit/history stays
parent-visible without covert surveillance.

**Connections to build:** one device/policy record shared by MDM and clients;
role/profile binding; Guard event envelope on the bus; unified parent
approval/notification card across push/hub; Windows client+Guard unified
installer/updater; Android Guard parity and web-filter/app-control baseline;
signed updates and real-device verification.

**Done when:** one parent-admin enrolls both an Android phone and a Windows PC,
the same policy semantics apply, ask-for-time/tamper events reach the parent
and are auditable, real-device checks pass, and children cannot bypass Guard.

### U8. Creation, programming, R&D, and learning together

**Services:** gateway/Raven, workspace_runtime, storage, ui, execution, family
hub/chat, telemetry, geo/stars.

**Flow:** a family member creates a project/workspace, optionally shares it
with chosen people; family or AI collaborators help write/code/generate
art/narration/build slides/games; Raven/Studio runs and tests in a sandbox
with permission/cost/timeout gates; artifacts can be reviewed, exported, and
shown on TV/family game night; kids get age-appropriate learning/tutor
guardrails and parent visibility.

**Connections to build:** workspace sharing/permissions with local-first file
cache; Raven tool cost/timeout/citation policy surfaced in UI; publish/demo
flow to family hub/TV/game nights; artifact export/versioning; tutor/learner
role boundaries; family-brain indexing of approved project artifacts.

**Done when:** a family project can be created, reviewed, run/tested, and
published to the household from phone and desktop with audit/export and no
cross-role leaks.

### U9. Household stewardship: health, meals, garden, chores, and stars

**Services:** health, execution (recipes/meal plan/cookbook), garden, geo
(stars), automation, telemetry, ui.

**Flow:** health targets and family preferences inform weekly meal suggestions;
a planned meal feeds the shopping list and calendar; cooking completes a
`cook_nights` challenge and credits stars; garden harvests feed recipes and
weather automation pauses watering; achievements celebrate on the family hub;
nudges stay personal and quiet-hours aware.

**Connections to build:** meal-planning suggestion endpoint; cook confirmation
from Skylight/chat card -> stars; calendar feed of dinners; health coaching
rules on automation bus (quiet-hours aware, private by default); garden/weather
rule integration; allowance/chore recurring rules and family digest.

**Done when:** a week's meal plan -> shopping -> cook -> challenge/stars and a
garden/weather automation loop run without manual re-entry, individual health
data stays private, and only consented challenge results are family-visible.

### U10. Data ownership, migration, and local-first replacements

**Services:** storage, notes/chat/mail domain services, gateway, identity,
ui/Android, account export, control_plane/backups.

**Flow:** inventory incumbent data (Talk/Notes/files/Calibre/contacts/mail),
import it into Jarvis stores, verify parity, switch integrations, and retire
old provider routes only after rollback checks; local encrypted copies sync
through outbox/conflict rules, and export/delete/backup/restore are always
available.

**Connections to build:** shared local-first encrypted store + replication;
open-format import/export framework; provider compatibility adapters for
migration; backup/restore/key-rotation drills; parity test scripts per
category.

**Done when:** real household data round-trips through import/export/backup and
restore; offline edits sync with conflicts resolved; migrated apps no longer
require Nextcloud or another third-party provider; account export/delete
covers every new data type.

## 4. Milestones

Milestones are outcome-based and sequential, with parallel tracks inside each.
Calendar dates are deliberately omitted; a milestone exits when its evidence
and checks are met, not when a date passes.

### Feature maturity ladder

| Level | Name | Evidence required | Allowed use |
|---|---|---|---|
| L0 | Framed | Use case, owner, decisions, privacy/role sketch documented | Design only |
| L1 | Walking slice | One happy path works end to end behind a flag/sandbox; unit + synthetic tests; no production claim | Developer/demo only |
| L2 | Integrated beta | Real service contracts, roles/privacy checks, offline/error/retry paths, contract + integration + E2E tests, docs/feature map updated, CI green; opt-in household pilot | Pilot household |
| L3 | Stable | Real-device/browser verification, observability + diagnostics + rollback, backup/export/delete, accessibility/performance budgets, no known P0/P1 regressions | Household default |
| L4 | Mature | Parity + migration complete, failure-injection/recovery proven, support runbook + user docs, measurable reliability/satisfaction, legacy path retired | Depended on daily; benchmark for other features |

### Milestone overview

| Milestone | Theme | Primary outcome |
|---|---|---|
| M0 | Integration foundation & trust | Reliable, observable, permission-safe connections and P0 fixes |
| M1 | Daily household loop | Voice, routines, media, faith, health, and alerts work reliably across devices |
| M2 | Shared family brain & collaboration v1 | Scoped context/memory + native chat/notes/meeting collaboration |
| M3 | Local-first data & core Jarvis OS apps | Shared encrypted local-first foundation; migrate core data off third parties |
| M4 | Creation, study, R&D, and enrichment | Video, writing, study, creation, coding, R&D, games, and stewardship loops mature |
| M5 | Managed family platform & full maturity | Windows/Android managed suite, guest/persona breadth, L3/L4 hardening across the platform |

### M0. Integration foundation and trust

**Outcome:** the existing stack is reliable enough to build a family brain on
top of, and every failure is explainable.

**Key deliverables:**

- Close P0 safety/parity blockers from `PENDING_TASKS.md` (media real-device
  checks + phase 9, Bible gateway routes, shared quiet hours, announcement
  outbox/ack/dedupe, device registry/tracker, entity-protection audit, MA
  credential exchange, sound events, MDM notice delivery, Guard baseline).
- Land the integration-spine contracts: event envelope/outbox, identity
  claims/personas baseline, canonical device capability registry, shared
  context/source registry skeleton, notification/ack contract, structured
  tracing/redaction, local-first sync ADR.
- Add admin diagnostics for failed announcements/timers/outbox/breakers and
  automate backup/key-rotation/restore verification.
- Make real-device checks and end-to-end contract tests a release gate for
  affected surfaces.

**Exit criteria (evidence):**

- Every P0 open user-facing bug is fixed or explicitly retired with a decision.
- One announcement and one timer can be traced end to end across services with
  delivery, retry, ack, and no repeat after ack.
- Quiet hours and emergency bypass are shared by timer/announcement/push paths.
- One canonical device registry is documented and wired; presence events are
  published to automation.
- Role/privacy contract tests pass for parent, kid, guest, and couple spaces.
- Backup/restore and key-rotation drill passes; CI and docs are green/current.

### M1. Daily household loop (stable)

**Outcome:** the family can depend on Jarvis every day for voice, routines,
alerts, media, and faith rhythms.

**Key deliverables:**

- Routine orchestration (morning/bedtime, progressive wake, kiosk/family-hub
  cards, weather/health/calendar hooks).
- Media phase 9 release and real cross-device playback/handoff with capability
  targets and offline cache groundwork.
- Bible gateway parity, offline library/study hardening, and the daily
  verse/devotion rhythm card.
- Family hub/kiosk widgets (chores, stars, next event, verse, routines) and
  reliable calls/drop-in/announcement delivery on satellites and phones.
- Health nudges/coaching on the automation bus with quiet hours and privacy.

**Exit criteria:**

- Two or three chosen real household routines run across phone, satellite, and
  kiosk for seven consecutive days with no lost reminders/alerts and
  acknowledged announcements not repeating.
- Media starts on one device and resumes on another with real-device checks
  passing; kids' policies apply consistently.
- Bible/devotion loop works offline for downloaded content and from voice/TV.
- Health/meal/garden connector for one real weekly loop is live (for example
  meal plan -> shopping -> cook challenge/stars).

### M2. Shared family brain and collaboration v1

**Outcome:** Jarvis stops feeling like separate tools and starts knowing the
household's permitted context and helping the family work together.

**Key deliverables:**

- Family brain v1: source registry, permission-scoped retrieval with citations,
  memory save/forget/export, voice/chat entry points, "what Jarvis knows"
  controls, privacy exclusions automated.
- Native family chat/notes decision and walking slice; Talk migration plan per
  decisions; Beloved moved completely to its own parents-only app surface.
- Collaboration object/action protocol: meeting mode, shared agenda/notes,
  decisions, tasks/calendar/chore handoff, cards across chat/hub/kiosk/TV.
- Identity role bundles/personas (guest/kid/parent/partner) enforced through
  one gateway resolution path.
- Devotion/prayer/study collaboration loop connected to the shared brain.

**Exit criteria:**

- Family-brain questions return cited answers from at least three real sources;
  automated and manual red-team checks show zero cross-space leaks.
- Users can view, correct, export, and delete saved memory; provider use is
  disclosed and policy-compliant.
- A family meeting runs from chat/agenda to shared notes, decisions, and
  assigned tasks; offline edits merge cleanly.
- Beloved is invisible to children/guests and lives in its own app entry.
- Role-bundle contract tests pass across chat, notes, media, bible, and health.

### M3. Local-first data and core Jarvis OS apps

**Outcome:** the shared local-first foundation exists and the highest-pain
data apps no longer depend on third-party clouds.

**Key deliverables:**

- Encrypted local store, outbox/sync/conflict engine, attachment/cache rules,
  Android document provider/backup, open import/export framework.
- Native notes + storage/files + family chat local cache; migrate Notes/Talk/
  files off Nextcloud according to the migration decision; Jarvis Mail
  platform built per [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md) (MailCow
  account linking/admin, first-class Email Client, IMAP/SMTP, Outlook Graph,
  automations, opt-in insights) replacing the dead email stub.
- Calendar access policy + provider-neutral private calendars implemented per
  [CALENDAR.md](CALENDAR.md): Skylight family/profile permissions, Nextcloud/
  MailCow SOGo/Outlook Graph private connectors, cross-source dedupe, Daily
  Brief shared-scope filtering.
- Curator UI chat + Workspaces TODO/progress artifacts + model-agnostic
  orchestrator per [CURATOR_UI_WORKSPACES_PLAN.md](CURATOR_UI_WORKSPACES_PLAN.md):
  per-job/operator chat backed by Curator reminders/job subscriptions,
  Workspaces artifact sync, dynamic model selection, confirmation gates.
- Books/podcasts/media offline downloads and Bible full offline library on
  mobile; subscription/progress sync.
- Local search/index with permission filtering on device, syncing with the
  family brain when permitted.
- Export/delete/restore coverage for every new data type.

**Exit criteria:**

- Import -> offline edit -> sync conflict -> merge -> export -> restore round
  trip passes for at least notes and chat/files.
- Core offline reads/writes work without the hub; reconnect sync is idempotent
  and conflicts are visible to the user.
- Migrated categories no longer require Nextcloud; any compatibility provider
  is optional and documented.
- Shared family brain can retrieve from migrated local-first sources under the
  same permission rules.

### M4. Creation, study, R&D, and enrichment

**Outcome:** Jarvis OS is not only a replacement for utilities but a creative,
learning, and family-growth platform.

**Key deliverables:**

- Video app (platform adapter scope, internal subscriptions, on-request cache,
  safety, cast/voice; decisions settled in `VIDEO_APP_PLAN.md`).
- Writing studio, full Biblical study library/original-language/commentary
  workflows, Books/Podcasts maturity, and shared family study/worship content.
- Workspace/Raven/R&D collaboration: shared projects, notebook/corpus/citations,
  programming learning, graphics creation, 3D viewer/modeler/print queue with
  kid-safe approvals, family showcase/game nights.
- Games/learning/party modes; health/meal/garden stewardship loops maturing
  into weekly household rhythms.
- Family-brain tools for writing/research/planning with citations, consent, and
  export.

**Exit criteria:**

- Each launched replacement category passes the `JARVIS_OS.md` replacement
  quality gate (parity, import/export, offline core, performance, Android/
  desktop integration, security/privacy, Guardian, worldview review, tests).
- One family project from each of writing, creation, study, and coding can be
  collaborated on, reviewed, exported, and showcased across devices.
- Video subscriptions/cache work with safety and storage quotas; no external
  account required.
- Study/R&D responses cite sources and respect age/depth and content rules.

### M5. Managed family platform and full maturity

**Outcome:** every device in the household is managed coherently, the platform
is mature across L3/L4 gates, and legacy paths are retired.

**Key deliverables:**

- Windows client + Jarvis Guard unified suite phases 1-5 (one installer/
  enrollment and `windows-pc` record, mandatory Guard protections including web
  filter/app control/install approvals/tamper reporting, tray/notifications/
  voice/calls, signed updates, real-PC validation).
- Android managed-device maturity and MDM per-device channels/owner enrollment;
  shared policy semantics across Windows/Android/satellites/hub.
- Guest/kid/partner personas and delegated permissions complete; multilingual
  support; accessibility; performance/battery audits.
- Structured tracing/redaction everywhere, diagnostics/runbooks, backup/restore/
  rotation drills, failure-injection recovery, monitoring of reliability and
  privacy invariants.
- Maturity review of every feature area: core areas at L3, selected leaders at
  L4, legacy dependencies (Talk/Nextcloud provider paths, dead stubs, old
  registries) retired.

**Exit criteria:**

- One parent-admin can enroll and manage an Android phone, Windows PC, and
  household satellite with consistent policies; tamper/ask-for-time/approval
  flows work and are auditable; children cannot bypass Guard.
- A full household backup -> restore -> key-rotation drill succeeds with data
  portability verified.
- Every core category has an owner, current docs, tests in CI, real-device/
  browser verification, and an L3 maturity rating; at least two categories reach
  L4 with legacy path retired.
- Zero known P0/P1 issues; CI and documentation checks green.

### Parallel tracks across milestones

| Track | M0 | M1 | M2 | M3 | M4 | M5 |
|---|---|---|---|---|---|---|
| Reliability, security & observability | Contracts, P0 fixes, diagnostics | Real-device gates, drills | Role/privacy red-team tests | Backup/export/delete coverage | Failure injection per category | Continuous audits, L4 runbooks |
| Shared family brain | Context/source registry ADR + RAG permission hooks | Context ingestion from daily sources | Brain v1 with citations/memory controls | Local-first source sync + offline search | Research/writing/creation tools | Mature, governed memory lifecycle |
| Collaboration | Identity claims/roles baseline | Shared routine/hub cards | Chat/meeting/notes/tasks walking slice; Beloved split | Offline chat/notes/local sync | Projects/showcase/games | Guests/personas, full family suite |
| Local-first & data migration | Sync/outbox ADR; import/export skeleton | Media/Bible offline groundwork | Notes/chat migration decision & spike | Core local store + migrate Notes/Talk/files | Offline libraries/projects across apps | Legacy providers retired |
| Home, media, faith, health | Fix announcements/Bible/quiet hours/registries | Media release, Bible/devotion loop, health loop | Shared study/collaboration | Offline libraries/health caches | Writing/study/video maturity | All core categories L3+ |
| Creation, R&D, learning | Tool/permission policy for Raven | Workspace project sharing groundwork | Collaboration object model | Local-first projects | Graphics/3D/programming/R&D/video/games | Showcase + household learning rhythms |
| Managed devices & Guard | MDM notices, Guard baseline, real-PC pass | Android Guard checks | Parent approval flows | Device policy events on bus | Kid-safe creation/study policies | Unified Windows+Android suite |

## 5. Developing and maturing features: the operating playbook

### How a slice moves from idea to mature

1. **Frame (L0):** write the use case, owning service, contract, permissions/
   privacy boundary, acceptance tests, migration/rollback plan, and update the
   relevant docs/decisions.
2. **Build a walking slice (L1):** one end-to-end path behind a flag or in a
   sandbox; unit + synthetic fixtures; no production default.
3. **Integrate as beta (L2):** wire the shared contracts; add role/privacy
   enforcement, offline/error/retry/idempotency paths, contract/integration/E2E
   tests, telemetry/audit, docs updates; pilot with the household.
4. **Stabilize (L3):** verify on real devices/browsers, add diagnostics and a
   rollback path, prove backup/export/delete, meet accessibility/performance
   budgets, clear P0/P1 bugs.
5. **Mature (L4):** complete parity + migration, run failure-injection/recovery
   drills, publish user/support runbooks, measure reliability and household
   usefulness, retire the legacy path.

### Definition of done for any cross-service feature

- **Contract:** typed/versioned request/event, owner documented, idempotency
  key where writes happen.
- **Permissions & privacy:** roles/Guardian/room/private-space rules enforced
  in the service; explicit opt-in for shared context; audit events for admin/
  guardian/security actions; no hardcoded household values.
- **Failure design:** offline behavior, timeout, retry/outbox, conflict or
  duplicate handling, user-visible error state, rollback.
- **Observability:** correlation ID across calls, structured logs with
  redaction, a way to answer "why did this not fire?" for support/admin.
- **Tests:** unit + contract/integration + E2E + real-device/browser check where
  relevant; synthetic fixtures only for private/household data.
- **Data ownership:** export/delete/backup covered; no new lock-in.
- **Docs & backlog:** `FEATURE_MAP.md`, `PENDING_TASKS.md`,
  `CROSS_SERVICE_SYNERGIES.md`, `docs/JARVIS_OS_ROADMAP.md`, and TOC updated;
  CI green.
- **Worldview & UX quality:** worldview rubric completed; accessible, calm,
  honest UI; no dark patterns.

### Indicative maturity snapshot

`FEATURE_MAP.md` remains authoritative for feature-level status; this is the
roadmap view of how areas need to mature.

| Area | Indicative level now | Next move | Target milestone |
|---|---|---|---|
| Voice, HomeHub, smart-home control | L2-L3 (strong happy path; some reliability/device gaps) | Shared contracts, real-device/routine verification | L3 M1, L4 M5 |
| Identity, roles, Guardian, entity protection | L2 (strong base; personas/audit gaps) | Role bundles, canonical device registry, audit hardening | L3 M0-M2 |
| Announcements, calls, push, quiet hours | L1-L2 (known bugs/outbox/dedupe/ack gaps) | Outbox/ack/dedupe + quiet-hours shared helper | L3 M0-M1 |
| Media (music/books/podcasts/radio) | L2 (functional; phase 8/9 release + offline gaps) | Real-device checks, phase 9, cross-device handoff/offline | L3 M1, L4 M4 |
| Bible study & devotion | L2 (rich service; gateway/offline gaps) | Proxy parity, offline library, devotion rhythm | L3 M1-M2 |
| Family hub, chat, notes, calendar, collaboration | L1-L2 (Talk/Nextcloud dependencies; meeting/chat gaps) | Native chat/notes decision & walking slice, Beloved split | L3 M2-M3 |
| Mail platform (MailCow / Email Client / IMAP/SMTP / Outlook Graph) | L0 (dead stub; Identity MailCow fields/discovery only) | MailCow/Identity audit + link existing accounts, read-only Mail app, full client/admin/automation/opt-in insights per [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md) | L3 M2-M3, L4 M4 |
| Shared family brain / RAG / memory | L1 (indexes exist; no scoped context product) | Source registry + permission-scoped retrieval + citations | L3 M2 |
| Local-first store/sync/app suite | L0-L1 (partial caches/outbox; no shared core) | Shared encrypted store, outbox/sync, import/export | L3 M3 |
| Workspace / Raven / programming / R&D | L2 (strong studio/agent; sharing/mobile/export gaps) | Sharing model, local-first projects, cost/citation UI | L3 M4 |
| Health, recipes, garden, chores/stars | L2 (loops exist; connectors incomplete) | Meal-plan loop + cooperation nudges + celebration digest | L3 M1-M4 |
| Windows client + Jarvis Guard | L1 (Guard pieces exist; web filter/app control/real-PC gaps) | Unified installer/enrollment, mandatory Guard protections | L3 M5 |
| Observability, backup, diagnostics | L1-L2 (partial tracing/outbox; manual diagnostics) | Tracing/redaction, admin diagnostics, automated drills | L3 M0, L4 M5 |

### Proposed maturity metrics

Set exact targets with the household; track them in milestone reviews without
turning them into surveillance or engagement pressure.

| Dimension | Example measures |
|---|---|
| Reliability | Announcement/timer delivery + acknowledgment rate; failed actions retried/escalated; incidents traced without log spelunking |
| Latency & performance | Voice round-trip and fast-path latency; app cold start; search/media start; battery impact |
| Privacy & boundaries | Zero unauthorized cross-space reads in contract/red-team tests; every shared-memory item inspectable/exportable/deletable; audit coverage for admin/guard actions |
| Offline & data ownership | Core offline read/write success; sync conflict resolution; backup/restore/export round-trip passes |
| Family usefulness | Real routines/meetings/study/media loops used repeatedly without help; time-to-complete key tasks vs incumbent; voluntary feedback |
| Worldview & trust | Rubric review complete for each release; no dark patterns; AI citations/disclosure present; children/guardian boundaries verified |

## 6. Recommended first slices

Ordered so each slice unlocks the next. Detailed implementation work still
goes through `PENDING_TASKS.md` and Curator briefs; each slice should name
tests and doc updates before starting.

1. **M0.1 Shared delivery path:** quiet hours + announcement/notification
   outbox + ack + dedupe/no-repeat across execution, telemetry, identity, and
   homehub. Fixes the most visible trust bugs and creates the delivery spine.
2. **M0.2 Canonical devices + presence events:** one device/capability registry
   and device arrival/departure events on the automation bus, retiring the
   duplicate registry copies; wire entity-protection audit alongside.
3. **M0.3 Trust diagnostics & data safety:** structured tracing/redaction,
   admin "why did this not fire?" view, automated backup/restore/key-rotation
   checks.
4. **M1.1 Media release & real-device pass:** finish phase 8/9, verify phone
   playback/widget/handoff, then build the offline cache foundation.
5. **M1.2 Bible/offline/devotion loop:** add missing gateway proxies, expand
   offline library/study, ship the daily devotion card/optional announcement.
6. **M2.1 Family brain v0:** source registry + permission-scoped retrieval with
   citations + memory controls, wired into voice/chat; run privacy red-team
   tests before adding new sources.
7. **M2.2 Collaboration walking slice:** settle native chat/notes decisions,
   build meeting/agenda/decision/task flow, move Beloved to its own parents-only
   app, and connect calendar/automation/stars.
8. **M3.1 Local-first core:** encrypted local store + outbox/sync/conflict +
   import/export framework, with Notes and Talk/files migration spikes proving
   the round trip.
9. **M2.3 Mail platform + calendar contract:** build OIDC compatibility in
   Identity/gateway/UI and configure MailCow `generic-oidc` SSO with staged
   rollout, audit MailCow API/auth + link existing accounts, ship read-only
   Mail app shell/API, and implement the Track A calendar permission/provider
   contract per [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md) and
   [CALENDAR.md](CALENDAR.md).
10. **Parallel M0/M5 track:** run the Windows client+Guard and Android Guard
    slices continuously so the managed-device platform matures alongside the
    software platform; no child PC depends on an unsigned or unverified build.

## 7. Decisions that unblock the roadmap

These are the open decisions most likely to stall sequencing. Record each in
the relevant plan or an ADR before the dependent milestone starts.

| Decision | Why it blocks | Recommended starting default |
|---|---|---|
| Shared family brain scope, source inclusion, retention, and AI provider policy | Determines what is indexed, cited, remembered, deleted, and sent to external models | Deny-by-default for private spaces (journals, Beloved, private health/child data); explicit opt-in per source; citations and local-model-first policy |
| Local-first storage/sync technology and product shape | Shapes every new app, offline behavior, and migration path | Start with shared core + modular app surfaces on stock Android; encrypted local store + outbox/replication over adopting a heavy sync platform; write an ADR with a spike |
| Native chat/notes build and Nextcloud retirement order | Blocks family collaboration migration and shared notes/data | Decide import scope + compatibility-provider window; migrate Notes/Chat/Files first; retire Talk routes only after parity checks |
| Mail platform scope + SSO (resolved 2026-12-20) | Was dead email stub and ambiguous effort; now blocks client/calendar/automation work | Build MailCow-first Jarvis Mail platform: full Jarvis Identity OIDC SSO via MailCow `generic-oidc` (staged rollout with local fallback), Identity linking/auth, existing-account adoption, parent/admin management/logs/spam, first-class Jarvis Email Client frontend, generic IMAP/SMTP, cloud Outlook/Exchange Online Graph OAuth2 (no on-prem/EWS), automations, opt-in private insights; see [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md) |
| Windows suite shell and Guard v1 mandatory protections | Blocks Windows client+Guard architecture and phase ordering | Run a short Tauri vs .NET/WebView2 spike with the existing Guard/installer in mind; keep Guard mandatory in v1; sign and verify on a real PC before rollout |
| Video/platform sources, caching quotas, and legal posture | Blocks Video app build and storage planning | Public-platform adapter allowlist, user-requested cache only, safe-search/age screening, quota/LRU/pin policy, no DRM/paid bypass |
| Worldview review governance and per-household configurability | Needed to ship content/creation/study surfaces without hardcoding one household's values | Parent/admin review rubric per `JARVIS_OS.md`, configurable household settings, automated content checks + manual sign-off |
| Maturity metrics and release gates | Prevents "done" from meaning different things per service | Adopt the L0-L4 ladder and Definition of Done above; pick 2-3 household baseline metrics for M0 |

## 8. Governance and review cadence

- **One backlog, one roadmap.** New ideas go into `PENDING_TASKS.md` (with a
  clear task) and are placed into a milestone/use case here; do not create a
  parallel task list.
- **Milestone kickoff:** confirm the use cases in scope, owners, decisions,
  acceptance tests, and doc updates; slice into Curator-sized briefs.
- **Demo-based exit reviews:** walk real household scenarios across devices,
  inspect traces/audit/diagnostics, and verify the exit criteria; don't accept
  "service returns 200" as proof.
- **Every shipped slice:** updates `FEATURE_MAP.md`, `PENDING_TASKS.md`,
  `CROSS_SERVICE_SYNERGIES.md` when it creates a new wire, this roadmap's
  milestone/maturity status if it changes, and TOC if docs change.
- **Periodic maturity audit:** re-check the maturity snapshot, retire stale
  docs/stubs/providers, test backup/restore and privacy boundaries, and confirm
  CI/real-device checks stay green.

## Related docs

- [JARVIS_OS.md](JARVIS_OS.md): umbrella goal, three roles, portfolio map,
  quality bar, and open decisions.
- [FEATURE_MAP.md](FEATURE_MAP.md): authoritative feature status by category.
- [PENDING_TASKS.md](PENDING_TASKS.md): canonical open work and priorities.
- [CROSS_SERVICE_SYNERGIES.md](CROSS_SERVICE_SYNERGIES.md): concrete cross-
  service flows and next steps.
- [FAMILY_CHAT_PLAN.md](FAMILY_CHAT_PLAN.md),
  [VIDEO_APP_PLAN.md](VIDEO_APP_PLAN.md),
  [WINDOWS_CLIENT_PLAN.md](WINDOWS_CLIENT_PLAN.md),
  [MEDIA_OVERHAUL.md](MEDIA_OVERHAUL.md),
  [BIBLE_STUDY.md](BIBLE_STUDY.md): category plans referenced by the
  milestones.
