# Pending tasks: the backlog of open work

Verified against the code on 2026-12-18 (HEAD `b9c75fad0`). This is the single
backlog of open work; the shipped-state picture lives in
[FEATURE_MAP.md](FEATURE_MAP.md), ideas that combine services live in
[CROSS_SERVICE_SYNERGIES.md](CROSS_SERVICE_SYNERGIES.md), and the use-case,
milestone, and maturity sequencing lives in
[JARVIS_OS_ROADMAP.md](JARVIS_OS_ROADMAP.md).

Priorities:

- **P0 — safety & parity.** Things that protect the family, or where a shipped
  feature is broken/unfinished in a way users can hit today.
- **P1 — family, faith, marriage, kids.** Deepening the household rhythms this
  stack exists to support.
- **P2 — platform & fun.** Infrastructure polish and delight.

Every item says what can actually be done, who owns it, and what it depends
on. Point-in-time audit snapshots (`docs/_audit/`) fed this list; where they
disagree with the code, the code wins.

How requests get here: every request is written down in this file when it is
made, with what "done" means and where it stands (planned, being built, in
review). When it ships it moves to the [feature map](FEATURE_MAP.md) and to
"Recently closed" below.

## P0 — safety & parity

### Media overhaul, phase 8: real-device checks (ui / Android) - in progress

- Background playback on a real phone: the native hand-off
  (`NativeSendspinPlayer`, `MediaPlaybackService`) is built and the code is
  committed (commits `0a103f74d`, `9c79361b6`, `e4c77bf7f`). JVM/tests exist
  (`SendspinProtocolTest.java`, `MediaHandOffTest.java`, Robolectric) but the
  real-phone swipe-away check and the home-screen widget transport check per
  `docs/MEDIA_OVERHAUL.md` §9.4 device checklist are still pending; depends on:
  a real phone + live server. Owner: ui.
- Waits for: real phone with live server to perform the swipe-away check,
  home-screen widget transport check (§9.4 device checklist), and Phase 9
  release (full hermetic E2E + LIVE=1 run + UI version bump).
- Phase 9 release: full hermetic E2E run plus one `LIVE=1` run, then the UI
  version bump (`docs/MEDIA_OVERHAUL.md` phase 9;
  `docs/MEDIA_OVERHAUL_QA.md` is 53/53 PASS today). Depends on: the device
  checks above. Owner: ui + gateway.

### Mail platform: MailCow + Jarvis Email Client (gateway + identity + new mail service + ui + automation)

Decision made 2026-12-20: finish by building the platform, not removing the
stub. Full design: [`docs/MAIL_PLATFORM_PLAN.md`](MAIL_PLATFORM_PLAN.md).
Mail actions (mark read/unread, star/unstar, move, archive, delete) shipped
in `f31affa33`. History charts for admin overview — hourly number-only snapshots
kept 90 days in telemetry, admin-only day/week/90-day route thinned to 200 points,
with Day/Week/90-day picker, "no history yet" and "not connected" states — shipped
per FEATURE_MAP row 300. MailCow logs with filter and redacting — shipped per
FEATURE_MAP row 301. One default MailCow connection for the household, set up
once by an admin — shipped per MailCow integration point 1. Remaining:
Outlook Graph support, P4 automations, P5 opt-in insights/CalDAV/CardDAV.
Waits for: Outlook Graph OAuth2 credentials; P4 mail automations not yet built;
P5 private insights opt-in not yet implemented; admin mailbox lifecycle in progress
by sibling job (curator/plan-mail-platform-mailcow-jarvis-email-clien-3d2b6ee);
import/create permission gates need person/device for role/person domain+size
decisions.
Owner: new `mail` service + gateway + identity + ui + automation + control_plane;
cross-service with storage/rag/telemetry, calendar, mailbox/app passwords.
Identity now has MailCow configuration and linked users; remaining working
questions are in the plan (Nextcloud private calendar migration, Azure app registration,
shared/family mailboxes, provider defaults).

- A full mail client like K-9 Mail, inside Jarvis (requested 2026-12-23): push
  and offline mail, all folder and message actions, swipe, identities and
  signatures, OpenPGP, import from K-9, and AI help with composing, replying
  and summing up. The complete list and order is in the plan under "A full mail
  client, like K-9 Mail". Android first. Owner: mail + gateway + ui.
- MailCow overview for admins, third piece (requested 2026-12-23; the numbers
  card and logs with filter are done, see FEATURE_MAP.md): history charts —
  DONE: hourly number-only snapshots kept 90 days in telemetry, admin-only
  day/week/90-day route thinned to 200 points, charts on the overview with
  Day/Week/90-day picker, "no history yet" and "not connected" states.
  Owner: mail + gateway + identity + ui + telemetry.
- MailCow as one household integration, like the Audiobookshelf admin key
  (requested 2026-12-23; follows the mail setup work above):
  1. One default MailCow connection for the household, set up once by an admin.
     Everything below uses it; nobody else sees or needs its key.
  2. Each person imports their existing mailbox with its password, or creates
     their own when an admin allows it. The admin decides per role or person
     who may import and who may create, in which domain and with which size.
     A new mailbox is linked at once and works in the mail client right away.
  3. Everybody uses the mail client and settings for their own mailbox. An
     admin has the same page for their own mailbox, kept apart from the
     server management.
  4. Admins manage MailCow and all mail users: list, create, edit, turn on and
     off, reset a password, size, aliases and forwards, app passwords, delete
     with a clear confirmation; link a mailbox to a person of the household.
  5. Managing never opens somebody's mail. Every change is in the audit log.
- Audiobookshelf admin integration, improved (requested 2026-12-23): the same
  way of working as the MailCow integration, each with its own connection.
  Done (first pieces): admin answer shows server accounts beside household
  people (linked / not linked / linked but access refused / account without a
  person); plan-then-confirm set-up (plan changes nothing) creates/links
  accounts one person or all with a random password per new account and reports
  per person what worked or failed, with Try again (Music Assistant included);
  admin page at /admin/audiobookshelf; household connection (address + admin
  key, tested before save, server version and state, encrypted, admin-only,
  audited); turn accounts on/off (root/Jarvis-used account refused server-side)
  and reset password (random, shown once, never logged/stored, household token
  kept). Still open:
  1. Choose libraries (per person or all); richer link/create flows beyond the
     same-name link and set-up.
  2. Each person links their own account with its password, or creates one when
     an admin allows it, by role or person.
  3. Usage: listening per library and person as far as that person allows,
     sessions now, disk, server log with a filter; changes in the audit log.
  4. One shared base for admin integrations (connection, test, linking people,
     permissions, audit), used by both, so the next one is little work.
- Faults found in the logs on 2026-12-23, being fixed: the control plane's own
  backup and key-rotation checks can never work inside its container; chat
  notices time out when Talk is slow; Matter and WiZ devices drop out many times
  a day; the offline snapshot takes 8 to 26 seconds. `error_alerts.py` must tell
  admins about such faults by itself.

### Recently closed (kept for traceability)

- Social Workspace mode added (`services/ui/src/lib/workspaceModes.ts`,
  `services/workspace_runtime/main.py`, `services/ui/src/lib/workspaceModes.test.ts`)
  (2026-12-29): `social` added to `WORKSPACE_MODES` with label, hint, icon,
  part, and asks. Tests: `services/ui/src/lib/workspaceModes.test.ts`. Owner:
  workspace modes.

  - Mail actions (mark read/unread, star/unstar, move, archive, delete) shipped
    in `f31affa33` — proven by `services/mail/tests/test_actions.py` passing and
    `MailMessageList.tsx`/`MailReadingPane.tsx` rendering actions correctly.
    Owner: mail + gateway + ui.
  - History charts for admin overview — hourly number-only snapshots kept 90 days
    in telemetry, admin-only day/week/90-day route thinned to 200 points, with
    Day/Week/90-day picker, "no history yet" and "not connected" states — proven by
    `FEATURE_MAP.md` row 300 and telemetry hourly snapshot tests. Owner: mail +
    gateway + identity + ui + telemetry.
  - MailCow logs with filter and redacting — proven by `MAIL_PLATFORM_PLAN.md`
    and `FEATURE_MAP.md` row 301. Owner: mail + gateway + ui.
  - One default MailCow connection for the household, set up once by an admin —
    proven by `services/identity/mail_setup.py` `internal_connection` endpoint,
    `services/mail/setup_routes.py` `_household` and `_may_link`, and
    `MailcowConnectionCard.tsx`/`MailcowLink.tsx`. Owner: identity + mail + gateway.

- Workspace modes implemented: everything, music, writing, code, pictures,
  slides, games (`services/ui/src/lib/workspaceModes.ts`,
  `services/ui/src/lib/workspaceModes.test.ts`). Owner: workspace modes.

- Music studio: chords and sheet music, podcasts, steps behind every
  finished work (`services/ui/src/lib/sheets.ts`,
  `services/ui/src/lib/sheets.test.ts`,
  `services/ui/src/lib/musicAssistant.ts`,
  `services/ui/src/lib/musicAssistant.test.ts`,
  `services/ui/e2e/workspaces/music.spec.ts`). Owner: music studio.

### Readable labels (no text smaller than 12 px) (ui) - in progress

Done: Workspaces, the Family pages, the frame around every page, Devices,
Knowledge, Guardian and a child's own page, Health, Calendar, Notes, Garden,
Recipes and Bible, Wander, Admin, Identity, Settings, the dashboard's
widgets, the Curator page, Jarvis Lab, Automations, Weather and Cameras. Each
has a browser test at 100% and 130% text, which also looks for words broken
in the middle, text on text and overlapping buttons (`findCollisions` in
`e2e/fixtures/cutText.ts`) and fails when the page crashed.

Under way: media and the video-call overlay. Still open: smaller parts.

### Writing help in mail and Workspaces documents (gateway + ui + mail + workspace)

Still open: end-to-end owner browser proof (prose correction vs terminal/.py/.json
letter-for-letter; 3-sentence undo round) on hermetic-mobile/small-phone/desktop;
visual audit/fix pass for touched screenshots; full UI/gateway service test suites.

Rule (owner): writing help exists only where a person writes prose (mail, notes,
Markdown, Word/OpenDocument). Never in terminal, code/config editor, git
message, search field, address/name/user name/password/number/code field, chat
with commands, or code files (`.py`, `.json`, `.yaml`, `.sh`, `.env`). Terminal
and code editors carry `data-no-writing-help` and `autocorrect="off"
autocapitalize="off" spellcheck="false"` on the key-receiving element.

Waits for: hermetic mobile/small-phone/desktop browsers for the end-to-end owner
proof; a person for the visual audit of touched screenshots; a full UI+gateway
service test environment (UI node_modules/Playwright browsers and the remaining
gateway service dependencies) to run the full suites.

### Curator page chat + Workspaces progress artifacts + model-agnostic orchestrator (alpaca-curator + gateway + workspace + ui)

Approved design (`docs/CURATOR_UI_WORKSPACES_PLAN.md`, 2026-12-20).
Owner: alpaca-curator + gateway + workspace + ui.

Remaining (needs live deployment, not in-repo code): end-to-end validation
against a live `alpaca-curator` deployment, and operator-pilot evaluation from
real audit events plus expansion only after evaluation passes on those live
runs (slice 4 follow-up). No in-repo code gap identified; gateway/operator
backend and UI panel evidence are listed under "Recently closed".
Waits for: a live `alpaca-curator` deployment and an admin operator session to
run end-to-end validation and produce pilot audit events.

### Curator: runs on its own, shows its work, learns (alpaca-curator)

The goal: Curator takes work from request to live without a person, asks only
when a real decision is needed, and gets better from what it missed.

- **Rejected work says why and is used again** (being built, requested 2026-12-23):
  a rejection always has a reason, shown with the job. The next job in that place
  gets the reason and the open comments, goes on in the same session and starts
  from the code that is there. Rejected work is never the only copy that gets
  deleted.
- **More harnesses** (being built, requested 2026-12-23): Claude Code, Codex
  and Antigravity beside OpenCode and PI. First one shared list of harnesses and a
  reader for the earlier sessions of every one of them, so a job can move between
  them and keep its history. Then running jobs on each: Claude Code and Codex,
  after that Antigravity. Free models stay first; a harness that uses a
  subscription only works when it is switched on.
- **Which harness is good at what** (being built, requested 2026-12-23): the same
  small tasks for every harness, Raven included, with the same model, several
  runs each and hidden checks that decide. The results, together with real jobs,
  choose the harness for each kind of work. Runs only on free models while
  nothing else is waiting.
- **Work done tally** (being built, requested 2026-12-23): features finished and
  work done by hour, day and week. Done means: a finished feature counts once,
  however many rounds it took; sent-back work is shown as sent back; commits,
  lines, time and the models that did the work per period; a list of finished
  features with how long each took; a short notice when a feature is finished
  and a daily and weekly summary.
- **Maintenance mode** (being built): let running work finish or save it, stop
  cleanly, pick up again after a restart; then backup and recovery.
- **Knows its models** (being built): which free models are open right now, what
  each is good at from its model card and its own results, and which one should
  review which. The local model only works when every free one is used up.
- **Model ratings with winners** (planned, requested 2026-12-23): an overall rating
  for every model, measured only on real jobs, never on test runs.
  - Coding: average tokens a second, time to finish a task, finished tasks, and
    code accuracy (work accepted the first time, with fixes, sent back or
    rejected, and bugs found later in its work).
  - Code completeness, also part of the coding rating: how much of what was asked
    is really there, how often the work runs without errors, and the share of
    checks (tests, linting, types, build) that pass on the first hand-in, before
    any repair. Work that passes everything the first time is counted separately.
    Checks that already failed before the job do not count against the model, and
    skipped or removed tests do not count as passed.
  - Reviewing: real bugs found, bugs it missed that turned up later, false
    alarms, and time per review. A bug counts only when it is confirmed, so a
    reviewer cannot win by reporting more.
  - Three winners: best coder, best reviewer and best all round. Each for all
    time, this week and today, and per kind of work.
  - A model needs enough finished jobs before it can win; until then it is shown
    as "not enough jobs yet". A provider's outage or used-up limit is counted
    apart from the quality of the work.
  - Earlier jobs count where their records are complete. The ratings are kept
    when old job records are cleaned up, shown on a page and in the API, and used
    to choose who codes and who reviews.
- **Stealth models** (being built, requested 2026-12-23): unreleased models that
  providers offer free under a code name are found from the provider's own
  description, tried soon, used for development work only, and tracked: first and
  last seen, results, when they stop being free, and which model they turn out
  to be.
- **Never sends a prompt to a model it does not fit** (being built): also not as
  a fallback reviewer, and a refused warm-up is not repeated.
- **Working is not stuck** (in review): a worker that is quietly busy is not
  stopped, and waiting for a free model is not reported as a problem.
- **Pre-handover checks** (first piece done): `.curator/checks.json` and
  `scripts/check_changed.sh` run eslint (errors only) and `tsc -b` on changed
  `services/ui` ts/tsx, `ruff check` on changed Python files, and the text-char
  scan on every change. Still open: add more checks when new file kinds need them.
- **Learns from misses** (being built): lessons from reviews go into later
  briefs. Next: look back over merged work when idle and repair what was missed,
  each repair proven by a test that failed before; share the lessons with Raven.

### MDM gaps (control_plane + gateway)

Progress (2026-12-21, `fba3d33b6`/`9ce792d4c`): server-side pending-notice
delivery with expiry, per-device `build_channel` selection, and documented
owner-enrollment flow shipped (`docs/MDM.md`). Remaining: Windows Guard P4/P5
integration below. Owner: control_plane.

### Windows Guard phases (agent/jarvis-guard)

Web filter (P4) and app control (P5) are not built (`docs/APP_VETTING.md`,
`docs/WINDOWS_LOCK_SCREEN.md`). The P6 CI build now exists
(`.github/workflows/windows-build.yml`: dotnet test, self-contained publish
behind a PE/size gate, Inno Setup installer, artifact upload, publish-to-hub,
GitHub Release), but the exe is unsigned and there is no agent-side updater;
the agent has never run on a real PC. What can be done: code signing, an
update-push path, a real-PC verification pass, then P4/P5 in phase order.
Depends on: MDM build channels. Owner: agent.

### Wake-word model: training, evaluation, serving (gateway + training box)

Still pending (needs person/device, not doable here):
- A real training run on the quiet-window GPU (RTX 4060, 01:00–06:00 quiet
  window) on captured positives/negatives.
- An honest evaluation run on held-out real child clips (needs those clips and
  the trained model).
- Rolling the exported `.tflite` to physical satellites and to the phone
  (phone delivery path is outside this repo).

Waits for: a real quiet-window GPU training run, held-out real child clips, and
physical satellite/phone rollout (phone path outside this repo).
Owner: gateway + training box. See `docs/WAKE_WORD_TRAINING.md`.

### Video chat UI overhaul, camera switching, and call reliability (ui + gateway + coturn + Android)

Progress (2026-12-21, `eefe9a2f4`, `1e54dcdc2`, `90167841e`): Android 17
incoming-call `microphone_refused` foreground launch fix (`DropInCall.java`),
Camera2 track release before switching cameras, Beloved header audio/video call
buttons, and multi-camera `selectCamera` selector + mic/connection status
badges + 44px responsive overlay shipped. Remaining: full-screen draggable PiP,
auto-hiding control bar, `getStats()` connection quality badge, and multi-person
speaker pin/spotlight. Learn from best-in-class video calling apps (FaceTime,
Signal, Google Meet, WhatsApp) and fix remaining live production items from
2026-12-21 cellular-to-home video call logs:

- **Camera switching & device controls:** Add one-tap front/rear camera flip
  (`facingMode` + `enumerateDevices` + `sender.replaceTrack` with clean track
  stop/restart and mirrored front-cam / unmirrored rear-cam preview), multi-
  camera / microphone / speaker-output selector, and smooth audio-only/video
  toggle without dropping peers.
- **Modern full-screen video call interface:** Full-bleed responsive remote
  video stage, draggable/snap-to-corner Picture-in-Picture self-view (collapsible
  or swappable with remote stage on tap), auto-hiding frosted floating bottom
  control bar (tap video to show/hide), live call timer, connection quality
  indicator (RTT / packet loss / relay vs direct ICE badge via `getStats()`),
  pin/spotlight speaker for multi-person family calls, and graceful
  reconnecting banner.
- **Live issues found in 2026-12-21 call logs (`sharedllm_gateway` + `sharedllm_coturn`):**
  1. **Android 17 / `targetSDK=36` background microphone FGS crash:** On
     incoming call/drop-in, Android threw `SecurityException: Starting FGS with
     type microphone ... requires FOREGROUND_SERVICE_MICROPHONE and
     RECORD_AUDIO` (`microphone_refused`), causing a 15-second auto-connect
     timeout (`did not connect by itself within 15 s`) until the user manually
     opened the app. Fix by using `FOREGROUND_SERVICE_TYPE_PHONE_CALL` /
     full-screen incoming-call intent to bring the Activity to foreground before
     starting mic/camera capture, and verifying runtime permissions cleanly.
  2. **Coturn denying home LAN peer IPs on cellular-to-home calls:** Every
     cellular-to-Wi-Fi call logged repeated `coturn` errors (`peer IP ... denied
     in the range 192.168.0.0-192.168.255.255`), forcing slow ICE convergence /
     double-relay. Audit `coturn` peer-IP policy and WebRTC ICE candidate
     handling so cellular-to-LAN calls negotiate cleanly without exposing
     sensitive internal services.
  3. **Call teardown & WebView reload friction:** When one caller hung up, the
     other device lingered alone for 15s; joining an answered call triggered a
     WebView reload with heavy unrelated background API fetches (`/api/entities`,
     `/api/communication/talk/conversations`, `/api/app-updates/version`) during
     WebRTC negotiation; and caller/callee room labels mismatched (`Family call`
     vs `Private chat`).

Owner: ui + gateway + Android + coturn.

### Child/linked & Echo Dot device room inheritance (`via_device_id` / twins) (homehub)

### Echo child-device room inheritance (homehub)

Shipped (2026-12-21, `d1e5e768e`): unroomed child entities/devices (such as
`Echo Dot 3 6f8156`) resolve `entity_area_id()` through the `via_device_id`
parent chain when unassigned, with targeted tests for child Echo entities and
named web-player room inheritance (`test_entries.py`, `test_web_player_rooms.py`).

### Device sub-categories, breaker/circuit groups, and RV nomadic profiles (homehub + gateway + energy + OpenWrt)

Progress (2026-12-21, `a7ac4fe0e`, `2bfb3be75`): `Whole House`/`house`
category normalization, `sub_categories` and `breaker_groups` on areas/devices
and `CapabilityIndex` (`test_device_groups.py`), plus RV nomadic connectivity
profile & address-follow resilience tests (`test_rv_network_resilience.py`)
shipped. Remaining: UI editors for breaker/sub-category assignment and OpenWrt
router config integration.

## P1 — family, faith, marriage, kids

### Workspaces: Social Media Mode and Per-User Social Integrations (Instagram, Facebook, Threads) (workspace + gateway + identity + ui + bible + Alpaca) - planned

Asked for on 2026-12-27. Add a **Social Media** mode (`social`) to Workspaces
and a per-user social publishing integration starting with an **Instagram
client/wrapper**, built on a shared outlet adapter so **Facebook Pages** and
**Threads** plug into the same drafting, preview, and publishing flow.

- **Per-user social integrations (identity + gateway + ui)**:
  - Each user connects their own social accounts on `/identity` (Accounts &
    Integrations), stored Fernet-encrypted in `services/identity` with **Test**,
    disconnect, and full purge cleanup, never returned to the browser.
  - Per-user by default (not shared automatically across household accounts);
    strict role/parental gating so kids cannot publish externally.
  - Provider-neutral `SocialPublisher` adapter registry in gateway/workspace
    starting with the **Instagram client/wrapper** (Instagram Graph / Content
    Publishing API: single photo, carousel, Story, and Reel/video container
    creation, processing status polling, caption/hashtags/alt-text, and publish
    with rate-limit and token-expiry error handling), plus clean adapter hooks
    for **Facebook** (Pages photos, videos, text+media posts) and **Threads**
    (text, image, carousel, and video threads).
  - External publishing ALWAYS requires an explicit user preview and
    confirmation click (never auto-published silently by an AI agent), and
    supports local bundle export/download for manual posting when an outlet is
    not connected.
- **Social Media Workspace mode (`social`) (workspace_runtime + ui)**:
  - Add `"social"` to `WORKSPACE_MODES` (`services/workspace_runtime/main.py`
    and `services/ui/src/lib/workspaceModes.ts`) so the workspace loads social
    creation tools, platform presets (`1:1` square, `4:5` portrait feed,
    `9:16` Reels/Stories, character/hashtag limits), multi-outlet previews, and
    a draft/publish panel.
- **All-in-one postable media creation inside Workspaces (workspace + Alpaca + bible)**:
  - **Images**: generate and edit post-ready visuals via Alpaca (`sd-server`)
    sized to the chosen outlet's aspect ratio.
  - **Text-over-background cards**: compose crisp typographic quote, scripture,
    and announcement cards over AI-generated, gradient, or uploaded photo
    backgrounds (readable contrast overlay/scrim, safe margins, multi-slide
    carousel support).
  - **Short devotionals**: pull and mechanically verify scripture references via
    `services/bible` and draft short devotional captions, multi-slide
    carousels, or narrated reel scripts with verified citations.
  - **Music backgrounds and narration**: generate instrumental or vocal music
    backgrounds with Alpaca ACE-Step (`/v1/audio/music`) and optional voiceover
    narration with Breeze TTS 2 (`/v1/audio/talk`), trimmed and volume-ducked
    for short clips.
  - **Short videos / Reels / GIFs**: generate video+audio clips or animate
    reference images via Alpaca (`LTX-2.5` / `/v1/videos/generations`), or mux
    text-on-background cards + background music + optional voiceover via ffmpeg
    into ready-to-post MP4 Reels and Stories.
  - Every generated asset, caption, hashtag set, and composite post is saved as
    a Workspace artifact with version history and live preview before posting.
- **What "done" means**:
  - Per-user Fernet-encrypted Instagram (and adapter-ready Facebook/Threads)
    credentials in `identity` with `/identity` UI, test connection, and purge
    tests.
  - Instagram client/wrapper with hermetic unit and contract tests covering
    single image, carousel, Reel container creation/polling/publish, and error
    handling, plus adapter scaffolding for Facebook and Threads.
  - `social` Workspace mode with working tools for images, text-on-background
    cards, Bible-verified short devotionals, ACE-Step music backgrounds, Breeze
    TTS voiceovers, and video/Reel compositing.
  - Explicit preview + confirm publish gate (verified by backend + Vitest +
    Playwright E2E tests, including 100%/130% readable labels and zero live
    external network calls in CI).

### Workspaces & Guardian: Chamilo ("Chameleon") Learning Webtool, Curriculum Generator, and Kid Rewards (workspace + gateway + identity + guardian + ui + automation + bible + Alpaca) - planned

Asked for on 2026-12-27. Integrate the household **Chamilo LMS** ("Chameleon",
hosted at `https://learn.sumemail.com` on `192.168.2.10`, proxied through
`192.168.2.30`) as a Learning webtool inside SharedLLM and Workspaces so parents
can generate lessons and full curriculum in Workspaces, assign them to kids, and
automatically reward kids with bonus screen time or prizes when they pass.

- **Household Chamilo integration and account linking (identity + gateway + ui)**:
  - Admin-configured household connection (base URL `https://learn.sumemail.com`
    and API/service credentials, Fernet-encrypted in `services/identity`, tested
    before save, never returned to the browser, audited on change) following the
    same admin integration pattern as MailCow and Audiobookshelf.
  - Map household parents (teacher/author role) and kids (learner role) to their
    Chamilo accounts, with strict parental role gating so only parents/admins
    can publish courses, assign work, or edit reward rules.
- **Lesson and curriculum generation in Workspaces (workspace_runtime + gateway + ui + bible + Alpaca)**:
  - Add Learning / Curriculum creation tools in Workspaces to draft full
    age-appropriate curricula, multi-step lessons, study guides, practice
    worksheets, and auto-graded quizzes/exercises tailored to each child's grade
    level and subject (including optional Bible/faith studies verified via
    `services/bible`, illustrations via Alpaca `sd-server`, and narrated audio
    lessons via Breeze TTS 2).
  - Live preview and explicit parent-confirmed publish/sync of courses, learning
    paths, lesson pages, and quizzes into Chamilo (`learn.sumemail.com`), keeping
    source drafts and revision history in Workspaces.
- **Kid assignments, pass verification, and time/prize rewards (gateway + guardian + ui + automation)**:
  - Assign published Chamilo lessons, learning paths, or quizzes to one or more
    kids with an optional due date, minimum passing score (for example, `>= 80%`),
    and configured reward:
    - **Bonus screen/device time**: automatically credit bonus minutes to the
      child's Guardian time allowance when a passing grade is confirmed.
    - **Prizes and reward points**: award family points/tokens or unlock a
      parent-defined prize (tracked in a household reward ledger, with optional
      parent approval/fulfillment notice).
  - Background sync/polling of Chamilo completion status and quiz grades with
    strict idempotency so each passed assignment grants its bonus time or prize
    exactly once and writes an audit entry.
  - Dedicated parent view for managing assignments, scores, and reward payouts,
    plus a child-friendly view on the child's own page showing current
    assignments, direct link to open the lesson on `learn.sumemail.com`, passing
    target, and the bonus time or prize they will win.
- **What "done" means**:
  - Fernet-encrypted Chamilo household connection in `identity` with admin UI,
    connection test, household member linking, and purge tests.
  - Hermetic Chamilo API client/adapter with unit and contract tests for
    publishing lessons/quizzes, creating assignments, and syncing pass/fail
    grades.
  - Workspaces curriculum and lesson generator with explicit preview + confirm
    publish flow into Chamilo.
  - End-to-end kid assignment and idempotent Guardian bonus-time / prize payout
    flow with parent/child UIs, audit logging, and backend + Vitest + Playwright
    E2E tests (100%/130% readable labels, zero live external network calls in
    CI).

### Family chat: text from other apps (ui, android) - text, pictures, videos and files done

Asked for on 2026-12-26. Built: the Jarvis app answers the Android share sheet
for `text/plain`, `image/*`, `video/*`, and arbitrary files via `ACTION_SEND`
and `ACTION_SEND_MULTIPLE`. It keeps text at most 8000 characters as plain text
and never opens it as a link; shared attachments are copied to app-private cache
with a 25 MB total size cap and 25 MB per-file limit. They arrive once, whether
the app was closed or already open, and a sheet "Share to" lists this person's
family conversations (newest first, with a search field, never Beloved or private
ones); picking one puts the shared text and attachments in the message field
below whatever was already written, and nothing is sent until Send
(`docs/FEATURE_MAP.md`).

Still open: a share target on iOS, and sharing into a conversation as the first
step of a longer flow (for example "send this to the family group and open it").

### Family chat: links and videos as in the private chat (gateway + ui) - in progress

Asked for on 2026-12-25. The family chat already shares its message bubbles,
quotes, effects, moving pictures and photo editor with the private chat, but a
link is only an address in it. It gets the same shared link card: a preview for
web pages, and YouTube, Vimeo and video or audio files that play in the chat.
The code is shared, the data never is.

### Family TV games: as good as the best board games (games + ui + new apps) - in progress

Asked for on 2026-12-24 and 2026-12-25. Checkers, Jubilee and Parable Party
first, on one shared base, then the other seven games. Built: the new Jubilee
board, lobby, auctions, 3D dice, coins, a walking sound for every piece, one
shared clock for the TV and the phones, seats that only an absent player loses
(90 seconds of silence), coming back after a lost connection.

Also built (2026-12-25): the TV and the phones show one thing after the other
(roll, walk, land, card, money) at the same moment; drawn dice; a new board
with Jerusalem at dawn; the remote chooses a game in the TV app. **All ten
games are whole on a phone alone:** one title, pause and result design over the
live game, one start page per game, a screen that stays awake, invitations
through the share sheet, and each game can go on the home screen and open full
screen like an app.

1. **Each game on its own, one by one:** play every one of the ten on a phone as
   a stranger would and bring its art, sounds, levels and rewards to the level of
   the best games of its kind.
2. **Invitations inside the Jarvis app:** send a game's invitation straight into
   the family chat, with a card that opens the game.
3. **Two people on one phone** for Checkers: done.
4. **The TV app uses what a local app can:** pages and sounds stored on the TV,
   sound without a key press, no screensaver during a game.
5. **An Android app of its own (APK)** for phones, tablets and Android TV, built
   by GitHub Actions.
6. **Scores of guests** who play with the family: done, on the Games page and at
   `/games/scores` on the phone they played with.
7. **TVs outside the house,** paired once with a code, later.

### Jarvis apps on TVs: webOS first, then Samsung and Roku (new TV apps + gateway + guardian) - do soon

Asked for on 2026-12-24. Sideloaded Jarvis apps for the TVs in the house, in
this order:

1. **Our TV games on webOS.** The TV view of the arcade games as a webOS app
   that joins a room by itself, with the phones as controllers.
   *Completed: webos_app added to `WEB_METHODS` in `tv_stage.py`, METHOD_LABELS
   updated, FEATURE_MAP row added, per-TV "Games app" / "Web browser" label in
   `FamilyGames.tsx` with a link to the how-to, and `docs/TV_GAMES_APP.md`
   covering build, Developer Mode install, LG removing the app when its time
   runs out, and renewal.*
2. **Watch time.** The app reports what is on and for how long, so TV time can
   count next to phone and computer time, under the parents' own rules.
3. **Locking the TV, if the platform allows it.** Find out per brand what an
   app may do and what has to go through the TV's network control instead.
4. **Samsung (Tizen), then Roku.** Roku runs no web pages, so it needs an app
   of its own.

### Jarvis OS: local-first apps, shared family brain, and collaboration suite (Android + gateway + ui + new services)

Umbrella goal (`docs/JARVIS_OS.md`, updated 2026-12-20; already in progress):
Jarvis OS is the household's local-first, Biblical-worldview platform. It
replaces the data-harvesting apps the family depends on with first-party
alternatives that are as good or better, acts as the household's shared family
brain (one private context across voice, HomeHub, RAG/memory, routines, media,
Bible, workspaces, health/family data, devices), and serves as the family's
collaboration suite (chat, shared notes/writing, projects/workspaces, study,
media, games, files, parent/admin workflows) under existing roles and privacy
boundaries. Much of the platform is already live (Android app/voice/wake/Guard/
offline primitives, HomeHub, Bible, media, workspace, RAG, family hub/games,
identity/roles); the remaining work closes category gaps, deepens shared brain/
collaboration contracts, and retires third-party data dependencies. Categories:
notes, mail, audio assistant, chat, games, cloud storage/files, music/media
storage and playback, books, podcasts, creation/playing, programming, graphic
editing, 3D modeling/printing, R&D, writing, Biblical research/study, and
adjacent household apps.

What can be done: build shared local-first primitives once (encrypted on-device
store, outbox/sync/conflict engine, open-format import/export, search/RAG,
Android share/widget/document-provider/background primitives, identity/roles/
Guardian hooks), then replace categories in phases: phase 0 decisions/rubric,
phase 1 Notes/Chat/Assistant/Storage/Bible offline, phase 2 Books/Podcasts/
Media/Writing/Study/Mail, phase 3 Graphic editing/Creation/Programming/3D/R&D,
phase 4 Games/adjacent apps/hardening. Each replacement must pass the parity/
import-export/offline/performance/Android-integration/security/Guardian/
worldview/test-doc gate before being called a replacement. Decisions open:
product shape/packaging, sync ownership/technology, retiring Nextcloud, mail
scope, external content legality, quality baseline/priorities, worldview
review governance, AI inference boundaries, Android native scope, games scope,
creation/3D/programming depth, R&D scope, metrics/rollout. Owner: Android + ui
+ gateway + identity + new domain services + existing services.

### Calendar access policy and provider-neutral private calendars (execution + gateway + identity + ui)

Implement the Jarvis OS calendar model in [`docs/CALENDAR.md`](CALENDAR.md)
(Track A): Skylight aggregate family view with multiple feeds including external
Google/iCal; family calendar visible to everyone/editable by parents/admins;
member/profile entries mapped dynamically to Identity users (view everyone,
edit matching user + parents/admins); external feeds read-only by default with
per-feed visibility setting; owner-only private calendars behind a
provider-neutral CalDAV/Graph connector (Nextcloud CalDAV, MailCow/SOGo
CalDAV, cloud Outlook Graph); no hardcoded names/roles/URLs/credentials.
Server-side capability flags (`can_edit`/`can_delete`/`read_only_reason`) and
enforcement on writes; cross-source duplicate collapsing with configured
priority; Daily Brief reads shared household sources only and never private
calendars. Depends on: Identity account mapping/encrypted credentials; Track A
Daily Brief. Owner: execution + gateway + identity + ui. Open confirmations:
private calendars strictly owner-only incl. no parent/admin access; whether
existing Nextcloud private calendars need migration.

### Faith & Biblical worldview (bible + execution + gateway)

- Bible workspace export (study sessions out of Jarvis). Owner: bible.
- Jarvis-authored quiz questions: **Shipped (2026-12-22):** added
  `services/bible/quiz_authoring.py`, `AuthoredQuestion` model, `"authored"`
  game mode in `services/bible/games.py`, and admin endpoints
  `GET /api/bible/admin/quiz/bank` + `POST /api/bible/admin/quiz/author` that
  draft questions via Jarvis and mechanically verify every reference, answer,
  and distractor against the installed Bible corpus before banking.
- Extra game modes: guess_the_verse, word_find, true_false; plus Talk
  leaderboard cards for game nights. Owner: bible + execution.
- Scripture-memory quiz nights: schedule via game nights, server-scored from
  the memorization sets, stars as the reward. Depends on: game nights (shipped),
  memorization (shipped). Owner: execution + geo. Cross-service: game nights →
  announcements → stars → Skylight.
- Family devotion thread: verse of the day (shipped, `votd.py`) posted to a
  family surface with responses. Today it needs the native chat
  (`docs/FAMILY_CHAT_PLAN.md` phase 4) or a Talk card as an interim. Owner:
  gateway + bible.
- Household prayer requests + answered-prayer history (consent-gated, kid-safe
  visibility). Proposed in `docs/FAMILY_CHAT_PLAN.md`; can start as a Bible
  service feature + family-hub card before chat exists. Owner: bible + gateway.
- Seasonal rhythms (Advent/Lent series, Lord's Day quiet-hours suggestion):
  deterministic calendar hooks in the bible service + optional announcement.
  Owner: bible.
- Catechism/doctrine Q&A and sermon notes: shipped in the bible service
  (2026-12-21, `docs/CATECHISM_DOCTRINE.md`): public-domain creeds and
  catechisms (bundled starter + admin JSON import), doctrine Q&A with the same
  AI guardrails as study-ask and citations verified against the store,
  sermon notes with an AI outline that never goes online. Remaining: UI pages
  for doctrine and sermon notes. Owner: bible.
- Church calendar/liturgy awareness and a counselor/pastor referral directory
  (privacy-respecting): proposed; design before build. Owner: bible + gateway.

### Family collaboration (gateway + execution + ui)

- **One library for chat, calls and drop-in** (being built, requested
  2026-12-22): what is made for Beloved can be used in family chat. Done means:
  the shared parts know nothing about either; Beloved and family keep separate
  storage, keys and permissions, with tests that prove it. Chat first, then
  voice, video and drop-in.
- **Phone pictures to one's own Nextcloud, chosen ones to the family** (asked for
  2026-12-25). Adding pictures in Memories, sharing them with the family and the
  backup in the Android app are done. Still open: a try on the family's own phones.
  Never automatic to the family, and nothing of Beloved.
- **Send pictures to a Frameo picture frame** (asked for 2026-12-25), from
  Memories. Adding a frame and sending one picture are done. Still open: a whole
  selection at once, a caption, and a try with the frame in the house.

- **Frame around every page: labels large enough to read** (asked 2026-12-26):
  still open: other frame surfaces (sidebar, banners/dialogs not in the first
  set) and a real-device pass on the full app.

- **Internal family chat to replace Nextcloud Talk** (`docs/FAMILY_CHAT_PLAN.md`):
  in use since 2026-12-25, with the old messages and files copied; the switch
  back to Talk (`family_chat_backend`) stays. Links have cards and play, as in
  the private chat, from the same code. Still open: sending files and voice
  notes checked from every app, guests shown in the chat page, the offline mesh
  hand-off, search in a conversation, and retiring the Talk routes once nobody
  has needed the switch back.
  Architectural invariant (2026-12-21): Family Chat and Beloved Couple Chat
  may share client/E2EE code libraries and UI components, but their backend
  stores and data paths must remain strictly separate (zero shared storage or
  list endpoints) so there can never be accidental data crossover.
  Decided 2026-12-24: family-chat files are stored in Nextcloud with the
  household account's login, as camera recordings are; private-chat files stay
  encrypted in the gateway's store and never go to Nextcloud.
  Owner: new `chat` service + gateway + execution + ui + Android.
- Guest flow: the guest page (`/guest`) and the parents' page (`/family/guests`)
  are shipped, with single-use links, the chat-only web app and guest↔child
  controls (`services/chat/guests.py`, `services/gateway/guest_routes.py`,
  `services/ui/src/pages/Guest.tsx`, `FamilyGuests.tsx`). Still open: sending
  and showing guests in the new internal chat page. Owner: chat + gateway + ui.
- **Video app (YouTube and other platforms)** (`docs/VIDEO_APP_PLAN.md`,
  updated 2026-12-19): build a dedicated Videos app that handles most public
  video platforms (YouTube first) with its own internal subscriptions (no
  external account required) and cached videos when requested. Reuse
  execution's yt-dlp/safety/cast pipeline, add a new `video` service for
  catalog/subscriptions/feed/progress/cache queue, gateway routes, and a
  mobile-first UI. Decide open questions first: platform scope, per-person vs
  shared subscriptions, cache policy/quality/storage/quota, legal/terms
  posture, kids/Guardian policy, notifications, and phone offline downloads.
  Owner: new `video` service + gateway + execution + ui.
- `@Jarvis steps` chat command: **Shipped (2026-12-22):** fast-path
  `@Jarvis steps` / `@Jarvis steps @user` command in `services/execution/handlers/talk.py`
  and `services/gateway/background_worker.py` answering from geo activity
  summaries and goals (consent-gated for other users).
- veg-servings challenge kind: **Shipped (2026-12-22):** added `veg_servings`
  to `services/health/challenges.py` (`KINDS`/`STORE_KINDS`), `FoodEntry.category`
  + `FoodSeed.search` category export, and USDA/WWEIA vegetable-category counting
  in `_challenge_member_days`.
- Household meeting mode: agenda card in family hub (game-night scheduler
  pattern reused), notes to the shared notes service, decisions posted as
  cards. Owner: gateway + ui.
- Allowance/chore/stars economy: stars ledger + Skylight write-through exist;
  add recurring allowance rules and a family dashboard widget. Depends on:
  Skylight path configured. Owner: geo + ui.
- Multi-user shared lists beyond the HA to-do (per-person assignments,
  completion push). Owner: gateway.

### Marriage & Beloved (gateway + ui)

- Standalone encrypted Beloved Chat inside `/beloved`: **Shipped (2026-12-22):**
  moved the couple's E2EE chat completely into `/beloved` with separate backend
  storage, redirecting legacy `/family?private=1` and `/family?beloved=...`
  links directly to `/beloved`.
- Beloved is readable and whole on every phone (asked 2026-12-23): it follows
  the Jarvis theme inside Jarvis OS, has its own readable day and night theme
  as a separate app, and no text is cut off on small phones or with enlarged
  text. Shipped for the Beloved page, the private chat and four tabs of the
  Family page (calls, announcements, games, create). Open: the same check for
  the private gallery, slideshow, calls, family chat, the rest of the Family
  pages and the Bible pages. Owner: ui.
- Voice-accessible private briefings: **Shipped (2026-12-22):** "our
  briefing"/"the beloved briefing" on the voice fast path reads a daily
  briefing aloud for one of the couple only (`services/gateway/beloved_briefing.py`):
  today's devotion or the couple's own study, the next queued encouragement
  for the listener and how many more are waiting (never a sealed record;
  anyone not one of the couple gets the ordinary chat path, naming nothing;
  `docs/BELOVED.md`, "Voice briefing").
- Couple prayer/devotion plans: **Shipped (2026-12-22):** added shared reading
  cadence plans (`GET/PUT /plan`), shared prayer pairs (`GET/POST /prayer-pairs`,
  `POST /prayer-pairs/{id}/answer`), and anniversary milestones
  (`GET/POST/PUT/DELETE /milestones`) with curated prompts/types in
  `services/gateway/beloved.py`, `beloved_studies.py`, and `beloved_catalog.py`.
- Date-night planning + reminders: **Shipped (2026-12-22):** added a
  pick-from-ideas planning form in Beloved Dates (`BelovedSections.tsx`) that
  saves directly to the Just us calendar with spouse push notification and
  device reminders, resolves date-idea titles in `JustUsSection.tsx`, and
  enables night-sky forecasts for stargazing (`i05`).
- Gratitude journal + love-language encouragement queue: **Shipped (2026-12-22):**
  added `gratitude` as a sealed, author-only Beloved record kind with
  content-free notices and a couple-only love-language encouragement queue
  (`GET/POST/DELETE /api/private-chat/chats/{token}/beloved/encouragement-queue`)
  delivered FIFO by the daily encouragement picker (`services/gateway/beloved.py`,
  `beloved_encouragements.py`).
- **Gallery collage** (requested 2026-12-23): **Stickers and text shipped
  (2026-12-29):** the collage editor now adds text (editable, colour, size,
  turn) and stickers (a built-in local set, size, turn), drag them on the
  picture, restack them, and the finished saved picture includes them. Still
  open: any richer layout editing (see [BELOVED.md](BELOVED.md)).
- **Chat, voice and video calls that are a joy to use** (planned; starts after
  the shared library below): playful touches in chat and calls that fit the
  couple. Done means: designed from real screenshots, and every part can be
  switched on in family chat too.
- Anniversary/milestone timelines: **Shipped (2026-12-22, verified 2026-12-30):**
  server-side CRUD and a server-side timeline view exist (`GET/POST/PUT/DELETE
  /api/private-chat/chats/{token}/beloved/milestones` in
  `services/gateway/beloved.py`, store in
  `services/gateway/beloved_studies.py`, UI timeline at
  `services/ui/src/components/chat/beloved/MilestonesSection.tsx` wired from
  `BelovedPage.tsx`/`BelovedSections.tsx`). Evidence:
  `services/gateway/tests/test_beloved_studies.py` (milestones cases) and
  `services/ui/src/components/chat/beloved/MilestonesSection.test.tsx`.

### Kids & guardianship (identity + gateway + agent)

- Parent-approved stories + homework helper: scope parent-chosen stories
  (source set, read-aloud via the TTS chain) and homework help (study-ask
  pattern with parent-selected reading depth + parent visibility; no
  unsolicited AI disclaimers or gatekeeping). Owner: gateway + bible.
- Positive routines: morning/evening routine cards (timers + announcements +
  checklist) reused from the timer/announce stack. Owner: execution + ui.
- Screen-time / voice-device controls for kids: offline guard exists; add
  per-child satellite quiet windows and voice-feature gates. Depends on:
  quiet-hours helper. Owner: gateway + homehub.
- Alerts to parents (parent-only visibility): kids' screen-time asks and
  SOS alerts surface in a parents-only surface/route so only parents can see
  SOS info (other users except parents must never see SOS info; do not add
  AI warnings or disclaimers). Owner: gateway + ui.
- Custom child-hearing wake model: training steps tracked under P0 above.

### Health & wellness (health + execution)

- Medication/visit notes: nothing exists; a notes-service template + reminder
  is the smallest version. Owner: execution.
- Nutrition/meal-plan loop: connect recipes → nutrition targets → challenges
  (cook_nights kind exists). Owner: execution + health.
- Real-device checks: Health Connect import + Android health widget were built
  and need verification on real devices. Owner: ui (Android).

### Garden Phase 9: Seed Planning, Retailer Imports, Reviews, Price Check, Flavor/Health/Meal Integration, Experiments & Learning Journal (garden + gateway + health + rag + ui)

Full design in [`docs/PLANT_CARE.md`](PLANT_CARE.md) (section 4.I & Phase 9 roadmap):

- Plant experiments & structured learning journal: year-over-year household
  learning summaries and the experiments/journal UI screens still need building
  (CRUD, gateway proxy, `garden_journal` RAG build/query, and best-effort
  Open-Meteo weather stamping on journal entries are done and tested in
  `services/garden/tests/test_plant_experiments_journal.py`). Owner: garden +
  gateway + rag + ui.
- Preserving tools, second part: log a finished batch into the Put-Up Pantry in
  one tap, and a root-cellar curing tracker. Owner: garden + ui.

## P2 — platform & fun

### Platform (gateway + identity + scripts)

- **Windows Jarvis for family PCs: desktop client + Jarvis Guard suite**
  (`docs/WINDOWS_CLIENT_PLAN.md`, updated 2026-12-20): build the managed
  Windows PC product for parent-owned PCs used by children as one suite. The
  desktop client wraps the existing Jarvis UI/gateway APIs with secure
  sign-in/token storage, tray presence, native notifications, global
  push-to-talk voice overlay, calls/screen sharing/media keys, and signed
  updates. **Jarvis Guard is part of the same product**, not an optional
  add-on: one parent-admin installer/enrollment, one managed `windows-pc`
  record, and one signed update pipeline, with Guard enforcing screen-time/
  bedtime/school locks, pause/lift, ask-for-time and parent unlock, app
  allowlist/per-exe budgets/install approvals, web filtering/bypass
  resistance, safe-mode/clock/tamper reporting, and MDM/audit controls. The
  client runs as a standard user, obeys Guard and role rules, and cannot
  disable or bypass enforcement. Decide the shell stack (Tauri v2 vs .NET
  10/WebView2 vs Electron), packaging/Windows profile binding, mandatory v1
  protections and Guard phases, lock/client interaction, web-filter rollout,
  signing/update channel, notification privacy, device/MDM model, and offline
  behavior. Owner: desktop shell + ui + gateway + identity + `jarvis-guard` +
  CI.
  Waits for: a family Windows PC to develop and test on, a code-signing
  certificate for the installer/updates, and a real-PC verification pass
  (enrollment, Guard enforcement, signed update, tamper behavior).

### Platform & build (Android + ui + CI)

- **Easy Split-APK packaging across apps (`Android + ui + CI`):** Add a
  standardized Gradle product-flavor / manifest-template mechanism so any
  Jarvis app (e.g. Beloved, Family Chat, Mail, Media/Books, Kids) can be
  built, signed, updated (per-app OTA / update endpoint), and installed either
  as its own standalone Android APK or bundled inside the unified Jarvis APK,
  sharing core UI/auth/E2EE libraries with isolated `applicationId`, launcher
  icons, deep links, and notification channels.

### Fun & delight (gateway + execution + ui)

- Collaborative trivia/quiz nights: **Shipped (2026-12-21):**
  a scheduled quiz-night mode with teams and a leaderboard card. A game night
  created with `mode: "quiz"` (or naming teams) plays in teams -- names or a
  name -> members map, normalized and capped server-side (`handlers/game_nights.py`);
  any player (organiser or invitee) scores a team (`POST
  /api/family/game-nights/{id}/score`, negatives correct a slip, zero refused),
  `POST .../{id}/leaderboard` answers with the Talk standings card (team points
  best first for a quiz night, RSVP status otherwise), the invite notice and
  calendar body name the teams, and the UI's game-time sheet schedules them
  (`FamilyGames.tsx`) with standings and a +1 per team on the card.
- Choose-your-own-adventure family stories: **Shipped (2026-12-30):** the backend
  pipeline (`STORY_ADVENTURES`, `start_story`, `apply_story_choice` in
  `services/execution/handlers/family_games.py`, `story` in `talk.py`
  `GAME_KINDS`) is proven by `services/execution/tests/test_story_adventures.py`
  (3 tests pass), and the chat-composer entry point is wired: `'story'` added to
  `startTalkGame`'s kind in `services/ui/src/services/api.ts`, a `Story` quick
  action (pink `Book` icon) added to `Composer` quickActions in
  `services/ui/src/components/chat/ChatPanel.tsx`, proven by
  `services/ui/src/test/ChatFeatures.test.tsx` ("starts a story from the chat
  composer", POSTs `game_command: "start"`, `game_kind: "story"`). All 17
  ChatFeatures tests pass. Owner: ui + gateway.
- Karaoke / dance party: MA + multi-room audio exist; add a lyrics display +
  queue mode on the TV stage. Owner: gateway + ui.
- Joke/riddle library: **Shipped (2026-12-22):** deterministic offline
  joke/riddle library (`services/gateway/fast_jokes.py`) served by the gateway
  fast path ("tell me a joke", "tell me a riddle", "make me laugh") ahead of
  the offline gate, with no model or network dependency.
- Family awards + shared memories: awards from the stars ledger; a memories
  page (photos from the gallery share flow) is the bigger piece. Owner: geo +
  ui.
- Avatar/character modes: avatars exist; assistant persona modes tracked under
  kids above. Owner: ui + gateway.
- Draw & Guess: **Shipped (2026-12-22):** it does not live in the external
  arcade repo, so it is ported into this repository's Family Games collection
  as a Talk chat game (`handlers/family_games.py`): one player draws the
  secret word on paper (or the Family draw canvas) while the room types
  guesses in chat. The artist rotates through the room's participants, a
  correct guess scores the guesser and the artist, every three wrong guesses
  unlock a letter of the word, and each round runs 90 seconds over six
  rounds. Started from the chat composer's **Draw & guess** action
  (`game_kind: "draw"`).

## Deep-dive coverage map

Where each 2026-12-18 cleanup brief deep-dive landed:

- Alarm/announcement parity → P0 (quiet hours, failure handling, sound
  events), P1 (routines), plus shipped: recurring rules, satellite alarms,
  push callbacks, preemption. Open: progressive-volume alarms, custom sounds,
  DST correctness, accessibility (vibration/captions/visual ring).
- Natural conversation & accessibility → P1 (multilingual under P2 platform,
  voice-ID shipped, whisper mode shipped); open: barge-in/interruption,
  noise robustness, latency transparency.
- Smart home & devices → P0 (device tracker, sound events), P2 (matter
  onboarding); open: energy/solar dashboards shipped via homehub `energy.py`
  (HA-sensor dependent), cameras PTZ, vacuum/scenes.
- Communications/productivity → shipped: calls (WebRTC), calendar, notes,
  lists; open: SMS/voicemail/contacts, email triage, package tracking,
  external calendars (P2, not yet scheduled — smallest first step: email
  triage via the email service).
- Family collaboration → P1 section above.
- Marriage/Beloved → P1 section above.
- Faith/Biblical worldview → P1 section above.
- Kids/safety → P1 section above + P0 Windows Guard/MDM.
- Health/wellness → P1 section above.
- Fun → P2 section above.
- Platform → P2 section above.

## Recently closed (kept for traceability)

- Raven capability gaps shipped (2026-12-21): waypoint checkpoints with
  rollback (`services/gateway/mission_waypoints.py` record/select/checkpoint
  round-trip; `POST /git/waypoint/create` and `POST /git/waypoint/rollback` in
  `services/workspace_runtime/git_ops.py`; agent-loop
  `_rollback_mission_waypoint()` with waypoints persisted in the Redis
  checkpoint in `services/gateway/agent_loop.py`), hung-inference cancel/retry
  (`execute_inference_with_kill()` wrapped with
  `asyncio.wait_for(..., timeout=RAVEN_HUNG_INFERENCE_TIMEOUT_S)` in
  `services/gateway/agent_loop.py`, default from `RAVEN_HUNG_THRESHOLD` in
  `services/gateway/config.py`), and a harness benchmark
  (`scripts/benchmark_raven_harness.py`, Raven missions vs opencode/kat-coder on
  the same tasks, summary JSON). Tests:
  `services/gateway/tests/test_mission_waypoints.py`,
  `services/gateway/tests/test_raven_hung_inference.py` and
  `tests/unit/test_benchmark_raven_harness.py` -- all pass. Owner: gateway +
  workspace_runtime.
- Marriage & Beloved anniversary/milestone timeline (gateway + ui): server-side
  CRUD plus a server-side timeline view for the couple's milestones (sorted,
  with past/today/upcoming state) confirmed present and tested. Evidence:
  `services/gateway/beloved.py` (`/milestones` routes),
  `services/gateway/beloved_studies.py` (milestone store),
  `services/ui/src/components/chat/beloved/MilestonesSection.tsx` (timeline view),
  `services/ui/src/components/chat/beloved/BelovedPage.tsx` (wired). Tests:
  `services/gateway/tests/test_beloved_studies.py`,
  `services/ui/src/components/chat/beloved/MilestonesSection.test.tsx`.
- Platform (gateway + identity + scripts) — done points closed (2026-12-30,
  verified by running the suites on this branch): unified login/SSO delegated
  per-service permissions (guest chat-only, guardian-limited) live in
  `services/identity/roles.py` + `services/gateway/service_access_guard.py`
  (per-route allowlist enforcement), documented in `docs/ROLES.md`; sealed
  offline caches now cover calendar + recipes
  (`services/gateway/offline_cache.py`); the Audit & Health admin dashboard
  (`GET /api/admin/health-overview`, `services/gateway/health_overview.py`,
  `HealthOverviewPanel.tsx` tab in `Admin.tsx`, Caddyfile route) and the
  fire-trace diagnostics view (`GET /api/diagnostics/fire-trace`,
  `services/gateway/diagnostics_routes.py`) shipped 2026-12-22; backup
  automation + `INTERNAL_SECRET` rotation are scheduled and watched
  (`scripts/backup_databases.sh`, `scripts/rotate_internal_secret.sh`,
  `scripts/internal_secret_env.py`, control_plane backup/secret watch loops);
  per-person/per-household language + chat translation shipped
  (`User.language`, `household_language` setting, translate route,
  voice-pipeline language); ADR 004 structured tracing + central sanitization
  is adopted — `services/common/logging_config.py`,
  `services/common/sanitizer.py`, `X-Request-ID` middleware in
  `services/gateway/main.py`, and the ADR status header is now updated to
  match. Tests all pass: `services/identity/tests/test_service_permissions.py`
  (13), `services/gateway/tests/test_offline_cache.py` (13),
  `services/gateway/tests/test_service_access_guard.py` (9),
  `services/gateway/tests/test_health_overview.py` (11) +
  `services/gateway/tests/test_diagnostics_routes.py` (31),
  `tests/unit/test_backup_script.py`, `tests/unit/test_private_chat_backup.py`
  (17), `tests/unit/test_internal_secret_env.py` (12),
  `tests/unit/test_key_rotation_scripts.py`,
  `tests/unit/test_notify_admins_script.py`,
  `tests/unit/test_multilingual_support.py` (6),
  `services/common/tests/` (5 + 16 + 5 for central log / redaction / utils,
  suite total 592 with
  `services/tests/test_credential_sanitization.py` (10)). Still open in the
  item: Windows Jarvis for family PCs (waits for a Windows PC, code-signing
  certificate and a real-PC verification pass).
- Garden Phase 9 preserving planning tools (second part, three points): jars
  needed for a harvest weight (USDA/NCHFP yield estimates, refuses unknown
  foods), shelf-life dates (catalog method window with optional packed-date
  use-by calculation, alias-aware), and a blanching guide plus looked-up
  blanching timer for freezing vegetables (NCHFP times, refuses unknown
  vegetables; 0-minute/no-blanch cases handled). Evidence:
  `services/garden/preservation_tools.py` (shelf_life, jars_needed,
  blanching_guide + catalog data), `services/garden/preservation_combos.json`
  (yield_lb_per_jar, blanching_times), `services/garden/main.py` and
  `services/gateway/garden_routes.py` (endpoints/proxy). Tests:
  `services/garden/tests/test_preservation_planning_tools.py`. Still open:
  log a finished batch into the Put-Up Pantry in one tap, and a root-cellar
  curing tracker.
- Garden Phase 9 seed vault, seed reviews & price checks, and flavor/health
  backends are implemented and tested (garden + gateway + ui): `seed_packets`,
  `seed_reviews`, `seed_price_checks` tables/schemas and the SSRF-safe
  `services/garden/seed_retailer.py` retailer extractor (Baker Creek /
  `rareseeds.com`, generic JSON-LD/HTML + LLM parser, paste fallback), the
  Total Landed Cost cart optimizer and pre-season Telemetry alerts, and the
  flavor/health summary + nutrient mapping tied to harvest taste ratings.
  Evidence: `services/garden/models.py`, `services/garden/seed_retailer.py`,
  `services/garden/seed_price_checks.py`, `services/garden/seed_reviews.py`,
  `services/garden/flavor_health.py`, `services/garden/main.py` (seed/review/
  price/flavor routes), `services/gateway/garden_routes.py`. Tests:
  `services/garden/tests/test_seed_starts.py`,
  `services/garden/tests/test_seed_starts_review_fixes.py`,
  `services/garden/tests/test_garden_flavor_health.py`,
  `services/garden/tests/test_seed_alert_notice.py` (all pass).
- Garden Phase 9 plant experiments & learning journal are implemented and
  tested (garden + gateway + rag): `plant_experiments` and
  `plant_journal_entries` CRUD with access checks, the gateway proxy, the
  `garden_journal` keyword-index build/query (RAG recall), and best-effort
  Open-Meteo weather stamping on journal entries (never blocks entry creation).
  Evidence: `services/garden/models.py` (PlantExperiment/PlantJournalEntry),
  `services/garden/main.py`, `services/gateway/garden_routes.py`. Tests:
  `services/garden/tests/test_plant_experiments_journal.py` (9 pass). Still
  open: year-over-year household learning summaries and the experiments/journal
  UI screens.
- Wake-word evaluation made runnable over held-out test WAVs (no silent mock):
  `services/wake_word/evaluate.py` now scores real clips via an injectable
  frame scorer (or TFLite runtime when available), computes FA/hour with
  hold-off, per-style/child recall, and gating from actual test-split audio;
  `--dry-run` remains for wiring-only checks. Hermetic tests:
  `services/wake_word/tests/test_evaluate.py`. Real quiet-window training and
  evaluation on held-out real child clips still wait for the device/clips.
- Garden preserving that fits what the household has (garden + ui) shipped
  (2026-12-29): the household ticks equipment it already owns on the garden
  profile (`equipment_owned` on `/profile`, data-driven equipment catalog in
  `services/garden/preservation_combos.json`); the prep checklist leaves out
  supplies already owned and adds consumable parts that go with owned equipment;
  preservation advice lists ways that fit what the household has first while
  every way stays available; a vacuum sealer is never required. Tests:
  `services/garden/tests/test_preservation_equipment.py`. Owner: garden + ui.
- Readable labels (Weather, Cameras): raised sub-12px labels to 12px in `services/ui/src/pages/Weather.tsx`, `services/ui/src/pages/Cameras.tsx` and `services/ui/src/components/weather/` (hero, tiles, planner, forecast, sun arc, detail sheet, energy line), removed truncation that hid camera and place names, and added 100%/130% readable-label browser tests in `services/ui/e2e/layout/weather-labels.spec.ts` and `services/ui/e2e/layout/cameras-labels.spec.ts` (hermetic-mobile/desktop/tablet projects). Curator page, Jarvis Lab and Automations were already covered by `services/ui/e2e/layout/curator-lab-automations-labels.spec.ts`; the Family calls tab is covered by `services/ui/e2e/layout/family-labels.spec.ts`.

- Wake-word pipeline ships end-to-end (gateway + training box): `services/wake_word/` implements the full pipeline: dataset preparation (`dataset.py`) with deterministic speaker/take/style splits, training orchestration (`train.py`) with checkpoint/resume and GPU caps, evaluation gating (`evaluate.py`) with FA/hour and child recall thresholds, HomeHub export (`export.py`) with hassmic validation, and publish (`publish.py`) path. Capture is shipped in `services/gateway/wake_voice.py` (clips, opt-in turns, export). All 121 hermetic tests in `services/wake_word/tests/` pass, covering dataset loading, training, evaluation, export, and publish paths. Owner: gateway + training box. See `docs/WAKE_WORD_TRAINING.md`.

- Music Assistant password exchange in the token flow (identity) shipped
  (2026-12-22): `POST /api/users/{username}/service-token` now accepts
  `service: "music_assistant"` alongside home_assistant, nextcloud and
  audiobookshelf (`_TOKEN_EXCHANGES`). Music Assistant keeps only a password
  hash, so the exchange needs no password: the hub's admin connection makes the
  person's own account on the household server and mints its long-lived token
  (`_exchange_music_assistant_token`), stored encrypted with the account id. It
  never lands on the household-default fallback -- with no household Music
  Assistant it fails loudly (502) -- and refuses the household account, test
  accounts, and people with their own MA server. The account's Audiobookshelf
  provider is scoped right after, as in onboarding. Tests:
  `services/identity/tests/test_service_token_exchange.py`. Owner: identity.

- Health coaching/reminders shipped: hydration, sleep and movement nudges on
  the automation bus (`services/health/coaching.py`, `CoachingRule` table,
  `GET/PUT /coaching/rules` + `POST /coaching/tick`, gateway proxies
  `/api/health/coaching/rules`, automation `DISPATCH_TARGETS["health"]` and a
  recurring `timer:__health__:health-coaching-tick` the health service
  keeps alive). Daily or interval cadences per person, honoring the shared
  quiet-hours helper (household or per-person window; held nudges write no
  state and are never sent late) and the `coach` preference switch. Nudges go
  to the individual only; tests `services/health/tests/test_coaching.py`
  (+ a dispatch test in `services/automation/tests/test_scheduler.py`).

- Media overhaul phase 8: native handoff completed (2026-10-24, `0a103f74d`):
  `Android: music carries on natively when the app is swiped away` —
  `NativeSendspinPlayer` connects to the same gateway Sendspin socket under the
  same player id and name, asks for raw 16-bit PCM only (no decoder), keeps MA's
  clock with `client/time` bursts (shortest round trip wins,
  `SendspinProtocol.ClockSync`), writes each chunk to an `AudioTrack` when its
  server timestamp is due, and resumes the queue with a controller `play`.
  Notification, lock-screen and headset buttons go to it as controller commands
  while it runs; a partial wake lock and a Wi-Fi lock are held only then.
  Opening the app calls `JarvisMedia.reclaim()`: the native player says
  `client/goodbye` (`restart`) and the web player carries on. Verified on an
  Android 15 emulator against a mock Sendspin server (handshake, time sync,
  PCM playback through an active `AudioTrack`, play/next/pause from the
  notification, hand-back); `SendspinProtocolTest` covers the frames, chunk
  parsing and clock maths. Also hardened in commits `9c79361b6`
  (`fix(ui): harden native media handoff for real-device swipe-away`) and
  `e4c77bf7f` (`fix(ui): commit native media hand-off hardening and hand-off
  test`) which dispatch the native handoff directly when the foreground service
  instance is already running, with `MediaHandOffTest` (Robolectric) covering
  idle/running-instance/fresh-process hand-off paths.

- Media overhaul phase 8: widget BUG-55 fix (2026-10-24, `6ffc645de`):
  The Android media widget now sends transport commands with the shown player's
  `entity_id` so every press is an HTTP 200 instead of 422; the widget no longer
  prints JSON nulls as "null" (`detail.active` parsing); MA error frames on read
  endpoints are now surfaced as errors instead of silently empty lists; an
  MAudiobook's cover and duration now survive both the last-played and the
  library-list paths; the store remembers the Sendspin id and drops player events
  for it so a later update cannot re-add it. Tests: `services/ui/src/features/media/__tests__/mediaStore.test.ts`.

- Media overhaul phase 8: background-task manager listener cleanup (2026-10-25, `fe46f739f`, `21e7f6595`):
  The background-task manager now removes only its own listener handles, fixing
  BUG-67. Files: `services/ui/src/main.tsx`, `services/ui/src/test/mainAppListeners.test.ts`. Owner: ui.

- Shared goals + conflict-repair prompts (Beloved, gateway): added sealed
  `goal` record kind (E2EE envelope, couple-only, admin excluded, shared by
  either spouse) and a couple-only conflict-repair prompts catalog/endpoint
  (`GET /beloved/conflict-repair`) with deterministic daily prompt rotation.
  Sealed-boundary rules kept absolute. (2026-12-21)
- Standalone parents-only Beloved app (`/beloved`) shipped and deployed
  (2026-12-21, `d93922058`..`770ed3153`, deployed in `ef4524e78`): moved Beloved
  out of `PrivateChatPanel` into its own `/beloved` parents-only route with
  role/couple gating, standalone home-screen shortcut offering, and full UI E2E
  coverage.
- Curator Operator UI & Workspaces runs panel (`/curator` +
  `WorkspaceCuratorPanel`) shipped and deployed (2026-12-21, `29d0c2c18`..
  `06db9c8a0`, deployed in `ef4524e78`): admin-gated operator chat, confirmation
  cards, linked Workspace runs/artifacts/TODO sync, and full accessibility
  label/theme compliance.
- Curator gateway backend for the same item (slices 1/3/4 server side) is in
  this repo: `/api/curator-workspace/*` artifact routes/sync worker and the
  model-agnostic operator chat/tools/confirmation/eval backend. Evidence:
  `services/gateway/curator_workspace_routes.py`,
  `services/gateway/curator_workspace_artifacts.py`,
  `services/gateway/curator_workspace_sync.py`,
  `services/gateway/curator_operator.py`,
  `services/gateway/curator_operator_routes.py`,
  `services/gateway/curator_operator_eval.py`; tests
  `services/gateway/tests/test_curator_workspace_*.py`,
  `services/gateway/tests/test_curator_operator_*.py`.
- Dynamic subnet prefix support in HomeHub discovery and Caddy `@lan`
  shipped and deployed (2026-12-21, `cd3bfa946`..`795ec684b`, deployed in
  `ef4524e78`): `services/homehub/discovery.py` reads the active interface's
  real CIDR prefix (clamped at `MIN_AUTO_PREFIX = 21` and `MAX_SWEEP_HOSTS`)
  with real Linux `127.0.0.1/8` ioctl test coverage.
- Mail platform Phase 1 (MailCow IMAP/SMTP + `mail` service + `/api/mail/*` +
  Mail UI shell) shipped and deployed (2026-12-21, `598b6cae0`..`bb6aa80c0`,
  deployed in `2a19f9aa7`): new `sharedllm_mail` container healthy on port 8013,
  encrypted per-user MailCow account linkage in Identity with purge cleanup,
  IMAP/SMTP client with STARTTLS/SSL + folder quoting/CR-LF guards, HTML body
  sanitizer, gateway `/api/mail/*` proxy, and `/mail` UI shell. Remaining: P2+
  (full client, generic IMAP/SMTP, Outlook Graph, admin console, automations,
  insights).
- HomeHub auto-follow for discovery-verified IP moves and dual-MAC devices
  shipped and deployed (2026-12-21, `82dbdce31`): discovery-verified moves
  (`how == "id"`, matching domain) now auto-update and reload entries instead
  of asking admins to update them manually, dual-MAC devices (such as Android
  TV Remote) learn their active LAN ARP MAC while answering, and cross-domain
  duplicate `moved` notices are suppressed.
- Shared quiet-hours helper and announcement retry outbox shipped and deployed
  (2026-12-21, `61e424deb`..`a4976ff34`, deployed in `82dbdce31`):
  `services/common/quiet_hours.py` centralizes household/per-person/per-room
  quiet windows with emergency bypass across weather, announcements, intercom,
  push (`notify.send_result`), Beloved, and games; `services/execution/announce_outbox.py`
  retries missed targets once with bounded TTL and sends a missed-rooms digest
  to parents.
- Entity protection hardening and per-user credential-share audit shipped and
  deployed (2026-12-21, `4c010e57c`, deployed in `82dbdce31`): additive
  `EntityProtection.area_id` column and audit tracking for rename rebind,
  `LockAssignmentsCard` on the Guardian Safety & Devices view, and structured
  `created`/`updated`/`revoked` `credential.share` audit events with no-op
  suppression.
- Admin Fix Plan Mode and weather alert deduplication shipped and deployed
  (2026-12-21, `4e1c2e31b`, `5b1f40d8f`, `d00acc0d4`, `3249ad11d`, deployed in
  `82dbdce31`): `/api/admin/fix-plans*` routes + Caddy routing + `RavenOpsPanel`
  review/confirm workflow, and NWS multi-segment/update alert coalescing +
  onset-anchored `temperature_drop` deduplication.
- Device registries picked one owner and device telemetry wired up
  (2026-12-19, `028fd70b7`, `326684077`): control_plane `router.db` declared
  canonical, homehub `/hub/network_devices` kept as the derived
  notification/preference store, the Redis `device:registry:` copy retired,
  and `telemetry/device_tracker.py` rewritten and started by telemetry's
  lifecycle — it emits `device_arrival`/`device_departure` on the
  `automation:events` Redis stream (schema in `docs/NETWORK.md`). Remaining:
  the automation service does not consume the stream for device triggers yet.
- Phases 3–7 of the media overhaul shipped (2026-10-22 … 2026-10-25,
  `538315bc`, `0316f940`); signed media tokens replaced legacy `?token=`
  (2026-10-24). Remaining: phase 8 device checks + phase 9 release (P0 above).
- Continuous on-phone wake word shipped 2026-12-13 (`62b9afb43`); wake-voice
  capture shipped 2026-12-02 (`4b898b3b6`).
- Reading-along plan groups shipped (bible `PlanGroup` tables + routes +
  gateway proxies).
- Bible encouragement/streak-freeze: service + UI shipped (`a0095f238`);
  gateway proxy routes shipped too (`/api/bible/streak/freeze` and
  `/api/bible/encouragement/*`, pinned in `test_bible_proxy.py`).

- Writing help in mail and Workspaces documents shipped (gateway + ui + mail +
  workspace): spelling and grammar while typing in the Workspaces editors and
  the mail composer, "Improve my text", "My way of writing" style profile,
  "Learn from my documents" (.md/.txt/.docx/.odt/.html via workspace runtime
  `/files/raw`, stdlib `zipfile` + `ElementTree` extraction, corrupt archives
  return HTTP 422, size-limited against zip bombs), "Correct while I type" off
  by default per person with per-mistake undo, and protected-parts handling
  (names/numbers/dates/links/quoted/Bible quotes/code never altered). Shared
  library `lib/writingHelp/`; gateway routes `POST /api/documents/improve` and
  `POST /api/mail/improve`; used by MarkdownEditor, OfficeEditor, RichNoteEditor
  and the mail composer; CodeEditor and TerminalPane carry `data-no-writing-help`
  with autocorrect/autocapitalize/spellcheck off. Proven by:
  `services/gateway/tests/test_writing_help_routes.py` and
  `services/gateway/tests/test_writing_voice_routes.py` (42 passed),
  `services/ui/src/lib/writingHelp/` + `services/ui/src/components/writing/`,
  `services/ui/e2e/workspaces/note-improve.spec.ts`,
  `services/ui/e2e/settings/mail-improve.spec.ts`, and FEATURE_MAP.md lines
  331-335 (all five writing-help rows 'Implemented').

- Choose-your-own-adventure family stories shipped (2026-12-30): the backend
  pipeline (`STORY_ADVENTURES`, `start_story`, `apply_story_choice` in
  `services/execution/handlers/family_games.py`, `story` in `talk.py`
  `GAME_KINDS`) is proven by `services/execution/tests/test_story_adventures.py`
  (3 tests pass), and the chat-composer entry point is wired: `'story'` added to
  `startTalkGame`'s kind in `services/ui/src/services/api.ts`, a `Story` quick
  action (pink `Book` icon) added to `Composer` quickActions in
  `services/ui/src/components/chat/ChatPanel.tsx`, proven by
  `services/ui/src/test/ChatFeatures.test.tsx` ("starts a story from the chat
  composer", POSTs `game_command: "start"`, `game_kind: "story"`). All 17
  ChatFeatures tests pass. Owner: ui + gateway.
- **Platform & build (Android + ui + CI): Easy Split-APK packaging across apps**
  (2026-12-30): the standardized Gradle product-flavor / manifest-template
  mechanism is implemented and tested. `services/ui/android/flavors.json` is the
  single-source registry that `app/build.gradle` reads to register product
  flavors (dimension `app`); each non-full flavor gets isolated
  `applicationId` (`.beloved`, `.family`, `.bible`, `.kiosk`), its own name,
  start route and launcher icon via `src/<slug>/res/values/strings.xml` and
  `ic_launcher_background.xml`, and a shared deep-link contract
  (`custom_url_scheme`, `DeepLink.java`); notification channels are
  package-scoped per `applicationId`. The shared `src/main/AndroidManifest.xml`
  is the template, with `src/bible/AndroidManifest.xml` as the minimal flavor
  overlay. Release signing is configured in `app/build.gradle` and CI signs and
  publishes per flavor (`.github/workflows/android-build.yml`,
  `scripts/build_android_apk.sh`). Per-app OTA is served by the gateway update
  endpoint (`/api/app-updates/version?flavor=<slug>`, `POST
  /api/app-updates/publish` with `flavor`, `services/gateway/apk_manifest.py`),
  and the full flavor stays the unified Jarvis APK at the legacy URL. Proven by
  `tests/unit/test_apk_flavor_registry.py` (7 passed),
  `services/gateway/tests/test_apk_flavor_metadata.py` and
  `services/gateway/tests/test_apk_version_manifest.py` (22 passed). Owner: ui +
  Android + CI.
