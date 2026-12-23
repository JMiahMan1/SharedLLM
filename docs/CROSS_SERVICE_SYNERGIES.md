# Cross-service synergies: flows that combine Jarvis services

Companion to [FEATURE_MAP.md](FEATURE_MAP.md), [PENDING_TASKS.md](PENDING_TASKS.md), and [JARVIS_OS_ROADMAP.md](JARVIS_OS_ROADMAP.md).
Jarvis is a service-oriented stack; the most valuable next features are rarely
one service's work — they are wires between services that already exist. Each
synergy below names the services, what is already wired, what is missing, and
the concrete next step (with the PENDING_TASKS item it belongs to).

Statuses reference the feature map; nothing here is built until the owning
task says so.

## 1. Alarm / timer → announcement → push → quiet hours

**Services:** automation, execution, telemetry, identity, homehub.

**Already wired:** a fired timer rings the owner's phone (push priority 5)
with Stop/Snooze/+1min callbacks, syncs an LED countdown to Echo satellites,
and can trigger an ESPHome speaker alert. Weather notices already respect
quiet hours (10 PM–7 AM).

**Missing:** one quiet-hours rule shared by timers, announcements, intercom,
and push; a retry/digest path when a speaker was offline; progressive
wake-ups (volume ramp, favorite music/radio) for morning alarms.

**Next step:** the shared quiet-hours helper + announcement outbox (P0 items
"Quiet hours beyond weather notices" and "Announcement failure handling"),
then a `wake_style` field on alarms (gradual/standard/emergency) consumed by
`_announce_one`. Emergency style bypasses quiet hours and repeats until
acknowledged — the safety-critical case first.

**Why it matters for the family:** a woken child hears a gentler alarm; a
safety alert never waits for a quiet-hours window; nobody wonders whether the
announcement actually reached the room.

## 2. Sound events → priority announcements → parent push

**Services:** homehub, execution, telemetry.

**Already wired:** `sound_guard.py` corroborates sounds over a 15 s window;
the announcement stack can target any speaker and push to phones; HA-outage
direct routes keep announcements working when HA is down.

**Missing:** the mapping from detected sound (smoke, CO, glass break, baby,
water leak) to an announcement + push, with emergency quiet-hours bypass.

**Next step:** P0 "Sound-event recognition → announcements": a small event
catalog (sensor entity → sound class → announcement template → push category),
scoped to entities the household actually has, tested through the same
HA-outage paths as ordinary announcements.

## 3. Family devotion verse → chat thread → calendar → spoken rhythm

**Services:** bible, gateway, execution (chat/announce), ui.

**Already wired:** verse of the day (deterministic, `votd.py`), devotionals
with cadence, reading plans with reminders, verse-share to chat, the TTS
chain, and the family hub.

**Missing:** a devotion *thread* — the verse posted once daily to a family
surface with a place to respond, optionally read aloud at a set time.

**Next step:** interim: a daily verse card posted to the family chat via the
existing Talk card path (`post_card`) by the background worker, plus an
optional spoken announce at family-worship time; switch the card path to the
internal family chat as soon as it replaces Talk. Full version: the devotion
thread in the native chat plan (P1 "Family devotion thread"; `docs/
FAMILY_CHAT_PLAN.md` phase 4). Keep it voluntary and gentle — a rhythm, not
a chore. Beloved content stays entirely inside its own parents-only app and
never posts into family chat.

## 4. Meal plan → shopping list → calendar → health & nutrition

**Services:** execution (recipes/meal plan), gateway (cookbook), health,
geo (steps/challenges), ui.

**Already wired:** meal plan + shopping list + imports (RECIPES.md phases
0–11), family cookbook, Skylight write-through for chores/stars, health
challenges (cook_nights kind), recipe nutrition data in the UI.

**Missing:** the loop closing — plan suggestions informed by nutrition
targets, cook_nights challenge credit when a planned meal is cooked, and the
week's meals visible on the family calendar/kiosk.

**Next step:** P1 "Collaborative meal planning": a weekly suggestion endpoint
(cookbook + nutrition targets + family preferences), cook confirmation from
the Skylight chore completion or a chat card crediting cook_nights stars, and
a calendar feed of planned dinners. Depends on: the open Phase 11 nutrition
targets item in RECIPES.md.

## 5. Health reminder → push controls → challenge → celebration

**Services:** health, automation, telemetry, geo.

**Already wired:** health profiles/metrics/steps, challenge kinds
(water/sleep/cook/step days), the automation scheduler, the push stack with
category preferences, and the stars/achievements ledger.

**Missing:** coaching nudges on the event bus and challenge completion
celebrating where it is seen (family hub, satellite announce option).

**Shipped (2026-12-21):** the health→automation rule type —
`services/health/coaching.py`: per-person `CoachingRule` rows (hydration /
sleep / movement; daily wall-clock or interval inside a waking window), a
recurring `timer:__health__:health-coaching-tick` the health service keeps
alive and dispatches to `POST /coaching/tick`, quiet-hours aware via the
shared helper (held nudges write no state and are never sent late), honoring
the `coach` preference switch, gateway proxies at `/api/health/coaching/rules`.
Nudges go to the individual only.

**Next step:** on challenge completion, grant stars and post a family-hub
celebration card. Privacy rule: only challenge *results* are family-visible,
and only with the member's consent setting.

## 6. Beloved / couple reminder → private chat → push

**Services:** gateway (beloved, private_chat), telemetry, ui (Android).

**Already wired:** the sealed private chat, daily encouragements (quiet
22–07), daily study, cycle support (opt-in), special-day reminders (Android),
reply reminders, and the push stack.

**Missing:** a couple-planned event (date night, anniversary, prayer time)
that flows Beloved → Just us calendar → private-chat card → gentle push, all
inside the sealed boundary.

**Next step:** P1 "Date-night planning + reminders": pick from the date ideas,
save to Just us, post a card in the private chat, remind both partners
(device-side where possible). Hard boundary, unchanged: admins excluded,
server sees metadata only, nothing leaves the sealed space. Beloved is
removed from family chat and surfaces as its own parents-only app; its E2EE
private chat stays inside that app.

## 7. Prayer request → family hub → notification → answered history

**Services:** bible (proposed home), gateway, execution (chat/cards),
telemetry.

**Already wired:** the family hub, chat cards, push categories, and the
bible service's consent-gated sharing patterns (Bible activity feed).

**Missing:** household prayer requests with a "praying" tap, an answered
mark, and a kept history — the household's testimony log.

**Next step:** P1 "Household prayer requests": smallest version first — a
bible-service table + family-hub card + push to opted-in family members;
answered prayers move to a visible history (kids can see and celebrate
answers). Visibility follows the consent pattern already used for the Bible
activity feed.

## 8. Achievements / chores → Skylight + calendar → family celebration

**Services:** geo (stars), execution (Skylight), gateway, ui.

**Already wired:** the stars ledger with Skylight write-through, 19 geo +
22 bible achievement badges, Skylight chore management, game nights, and the
announcement stack.

**Missing:** chore completion automatically crediting stars and a periodic
family celebration digest (week's stars, new badges, upcoming birthdays).

**Next step:** P1 "Allowance/chore/stars economy": recurring allowance rules
on the stars ledger + a Sunday-evening family digest card (hub + optional
announce). Keep the tone celebratory, never comparative — every member's
effort named, mistakes not.

## 9. School / family calendar → kiosk → screen-time requests

**Services:** execution (calendar), gateway (Guardian), ui (DisplayKiosk),
homehub.

**Already wired:** the shared calendar (Nextcloud/Skylight/iCal), leave-by
calculations, the Jarvis Head / DisplayKiosk face, Guardian's read-only
parent view, and the offline screen-time guard.

**Missing:** today's schedule + chores on the kiosk screen, and a kid's
screen-time request appearing as a Guardian card (today it has no surface
until the native chat exists).

**Next step:** P1 "Household meeting mode" + kids section: kiosk widget
reading the same calendar feed the phone uses; screen-time requests routed to
the parents' existing guardian notice path (push + hub card) in the interim.

## 10. Presence / location → security mode → announcements → automations

**Services:** geo, telemetry, automation, homehub, execution.

**Already wired:** family presence with 90 s batching, On-my-way/SOS/battery
alerts, the automation event bus, device tracking (code exists, unwired), and
the announcement stack.

**Missing:** device arrival/departure events on the bus; presence-driven
scenes (welcome-home announce, away-mode security) that respect who is
actually home.

**Next step:** P0 "Device telemetry: wire up what exists" first (the tracker
is written but not mounted); then a presence rule type in the automation
service (arrival/departure + person filter) dispatching to the allowlisted
services. Safety note: presence-driven locks stay under entity protection —
a locked entity never moves on a presence rule without an explicit grant.

## 11. Media target resolver + satellite announcements + multi-room

**Services:** execution (playback_target, announce), homehub, gateway.

**Already wired:** capability-aware playback-target resolution (RBAC-safe),
the MA group commands, satellite alarms, and the Echo ring/sound guard.

**Missing:** announcements that automatically pick the *best* speaker per
room (capability + volume + who's home), and multi-room "announce everywhere
someone is" that joins groups correctly.

**Next step:** extend `announce_targets.py` to consult the capability index
already used by `playback_target.py`, so "announce to the kitchen" resolves
to a real playable target instead of a hardcoded entity; log the resolution
path for the diagnostics dashboard (P2).

## 12. Unified login / RBAC across all services

**Services:** identity, gateway, every service.

**Already wired:** strict identity resolution (no anonymous fallback),
per-user credentials with shared grants, linked accounts (HomeHub sync,
Spotify), capability policies, guardian read-only mode, entity protection.

**Missing:** delegated permissions per persona (guest = chat-only, kid =
Guardian-limited, partner = Beloved-only) resolved in one place, so every
service enforces the same rules without re-deriving them.

**Next step:** P2 "Unified login/SSO": model personas as role bundles in
identity; gateway resolves the bundle once per request and passes claims
down; services keep their existing internal-secret checks as defense in
depth. Depends on: the guest-role work (P1 family collaboration).

## 13. Weather events → household rhythm

**Services:** gateway (weather), execution (weather_bus), automation,
homehub.

**Already wired:** weather alerts API, the Redis weather event stream,
quiet-hours notices, and the announcement stack.

**Missing:** weather as an automation trigger (storm warning → close covers /
announce; cold snap → watering pause reminder for the garden service) and
garden-aware suggestions.

**Next step:** a weather rule type on the automation bus consuming
`weather:events`, dispatching to execution/homehub/garden within the existing
allowlist. Small, safe, and it makes the garden + weather + announce services
work as one household rhythm.

## 14. Video subscriptions → on-request cache → cast/voice/family

**Services:** video (new), execution, gateway, homehub, telemetry, identity, ui.

**Already wired:** yt-dlp search/audio/video extraction and temporary MP4
streaming in execution (`handlers/video.py`), `video_safety.py` safe
search/blocklist/age screening, signed media URLs (`shared/media_token.py`),
cast/TV/Roku handlers, push categories, and family-hub/chat cards.

**Missing:** a dedicated Videos app/service (internal subscriptions, feed
refresh, watch/progress, playlists), persistent on-request cache with
quota/eviction, a cross-platform adapter/allowlist, the app UI, and Jarvis
subscription/cache tools.

**Next step:** settle the decisions in [VIDEO_APP_PLAN.md](VIDEO_APP_PLAN.md)
(P1 "Video app (YouTube and other platforms)"), then phase 1 core browse/watch
plus phase 2 internal subscriptions and phase 3 on-request cache/casting. Keep
screening before every play and cache; no Google login or tracking; no
hardcoded household or platform values.

## 15. Windows managed-PC suite: Jarvis client + Guard → tray/push/voice/calls/limits

**Services:** Windows desktop shell (new), ui, gateway, identity, telemetry,
homehub, `jarvis-guard`.

**Already wired:** the responsive React UI and gateway APIs (auth, chat/family,
calls WebRTC, voice listen/speak/STT, media player, calendar/notes/bible),
ntfy push stream and notification preferences, screen-time/guard/request/
unlock/tamper routes, MDM device registration and `/api/app-updates/windows*`,
and the .NET 10 `jarvis-guard` service with its CI-built installer, lock
screen, tray shield, and Devices page row.

**Missing:** one combined managed-PC suite for parent-owned child PCs: a
packaged desktop shell around the existing UI, secure token storage, tray/
global hotkey/toast notification/media-key/screen-share bridges, Guard
enforcement phases brought to a child-PC launch baseline (web filter,
app allowlist/budgets/install approvals, safe-mode/clock tamper, real-PC
verification), Windows child-profile-to-Jarvis-user binding, one signed
client+Guard installer/update channel, and unified suite capabilities/MDM in
one `windows-pc` record. Guard remains the SYSTEM enforcement authority; the
client runs as a standard user and cannot bypass it.

**Next step:** settle the decisions in
[WINDOWS_CLIENT_PLAN.md](WINDOWS_CLIENT_PLAN.md) (P2 "Windows Jarvis desktop
client"), then phase 1 unified installer/enrollment + shell/login, phase 2
mandatory Guard protections/limits bring-up, phase 3 tray/toasts/deep links,
phase 4 global voice and calls, and phase 5 signing/updates/release.
Keep one shared UI and server contract; no forked desktop pages, no hardcoded
household values, and no duplicate updater between client and Guard.

## 16. Jarvis OS → shared family brain + collaboration suite → local-first store/sync → hub services → Guard/voice/family

**Services:** Android (Capacitor + native modules), ui, gateway, identity,
storage, execution, rag, telemetry, new domain services (notes/chat/mail/books/
video etc.), existing media/Bible/workspace services.

**Already wired:** the React/Capacitor Android app with native voice assistant/
wake word, push, background media hand-off, widgets, Health Connect, screen-time/
Guard/Device Owner, offline drafts/outbox/cache/relay primitives, existing
self-hosted services (HomeHub, Bible, family hub/games, Workspace Studio, RAG,
telemetry, media integrations), roles/Guardian/export/key rotation.

**Missing:** a shared local-first encrypted store + outbox/sync/conflict engine
and Android DocumentsProvider/backups; native replacements for Nextcloud Notes/
Talk/files and the MailCow-based Jarvis Mail platform (see
[MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md)); full offline libraries for
books/media/podcasts/Bible; creation/graphics/3D/programming/R&D/writing apps;
and the parity/import-export/quality/worldview gate for each category. See
[JARVIS_OS.md](JARVIS_OS.md) for the three Jarvis OS roles (replacement suite,
shared family brain, collaboration suite), portfolio map, existing foundation,
and phases.

**Next step:** decide product shape, sync ownership/technology, the first three
replacements and the worldview rubric (phase 0), then phase 1 daily essentials
(Notes, Family Chat, Assistant hardening, Storage/files, Bible offline). Keep
data local-first and exportable, household-hosted by default, no third-party
tracking, no hardcoded household values, and integrate with screen-time/Guard/
quiet-hours/roles rather than building a separate silo.

## 17. Jarvis Mail platform → Identity/SSO → MailCow admin → Email Client → calendar/contacts → automation/notifications → opt-in insights

**Services:** identity, new mail service, gateway, ui, automation, execution,
telemetry, control_plane, rag/family brain (opt-in facts only), storage;
external MailCow/SOGo/Rspamd, generic IMAP/SMTP servers, Microsoft Graph for
Outlook/Exchange Online.

**Already wired:** Identity users/roles, encrypted per-user credentials and
MailCow discovery fields (`mailcow_url`, `mailcow_api_key_enc`, `mail_user`,
`mail_pass_enc`, `mailcow_address`); `seed.py` maps `MAIL_URL`,
`MAIL_ADMIN_URL`, `MAIL_ADMIN`, `MAIL_PASS`, and per-user `MAIL_USER`/
`MAIL_USER_PASS`; Identity OAuth2 authorization code/PKCE + token/userinfo
flows (`docs/UNIFIED_LOGIN.md`); gateway proxy patterns; notification SMTP
templates/routes; existing calendar reader (Nextcloud/Skylight/iCal).

**Missing:** new `mail` service/provider adapters and frontend; MailCow
management API audit (headers/endpoints) and account lifecycle/linking;
verified MailCow/SOGo SSO or sealed-session path; first-class Jarvis Email
Client UI; IMAP/SMTP + Graph OAuth2 connections; admin logs/spam/quarantine
console; automation rules engine/UI; opt-in insight extraction with provenance/
review/forget and privacy boundaries; provider-neutral private calendar
connectors (MailCow/SOGo CalDAV, Nextcloud CalDAV, Outlook Graph) and calendar
access permissions. See [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md) and
[CALENDAR.md](CALENDAR.md).

**Next step:** run P0 audit against the live MailCow instance, link/adopt
existing accounts through Identity, then build the Mail app shell and read-only
MailCow inbox/API; keep every mutation audited and private mail out of shared
family brain/external AI by default.

---

## 18. Curator operator chat → session reminders/subscriptions → Workspaces TODO/progress artifacts → model-agnostic orchestrator

**Services:** alpaca-curator, gateway, workspace, ui, identity.

**Already wired:** Curator reminders and durable job subscriptions/outbox
(`curator/store.py`, `curator/notifier.py`), live OpenCode synthetic message
injection (`OpenCodeClient.send_synthetic_message`), Curator job events/status,
Workspaces artifact storage and permissions, and the gateway-side slice 3
backend: synchronized `curator/run-<job_id>/` run/TODO/progress artifacts with
an idempotent, event-cursor-driven sync worker, the `curator/links.json` link
registry, and the `/api/curator-workspace/*` routes
(`services/gateway/curator_workspace_artifacts.py`,
`curator_workspace_sync.py`, `curator_workspace_routes.py`).

**Missing:** server-side authenticated Curator chat backend proxy (no browser
`CURATOR_TOKEN`), per-job and persistent operator chat UI, the Workspaces UI
panel for the synced artifacts and TODO/comment flow-back into the operator
session, and a model-agnostic orchestrator with dynamic model selection and
human confirmation gates for high-impact actions.

**Next step:** implement the four slices in
[CURATOR_UI_WORKSPACES_PLAN.md](CURATOR_UI_WORKSPACES_PLAN.md): chat backend,
Curator UI, Workspaces artifacts/sync/panel (backend done; panel + flow-back
remain), then orchestrator pilot.

## How to pick from this list

1. Safety and parity first (P0 items in
   [PENDING_TASKS.md](PENDING_TASKS.md)) — broken wires before new ones.
2. Then the family/faith/marriage/kids deepenings (P1) that match the
   household's current season.
3. Platform and fun (P2) when there is slack — including the ones that are
   just joy: quiz nights, karaoke on the TV stage, a joke library the kids
   will quote all week.

Every synergy above reuses shipped services; none asks for a new platform.
When one ships, update its row in [FEATURE_MAP.md](FEATURE_MAP.md), move the
task out of [PENDING_TASKS.md](PENDING_TASKS.md), place it in
[JARVIS_OS_ROADMAP.md](JARVIS_OS_ROADMAP.md) if it changes milestone sequencing
or maturity, and note the wire here so the next idea starts from it.
