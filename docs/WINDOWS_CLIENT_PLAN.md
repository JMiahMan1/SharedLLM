# Windows Jarvis for family PCs: desktop client + Jarvis Guard plan

Status: **decisions resolved (phase 0 done); phase 1 server contracts shipped
(suite update manifest, managed `windows-pc` suite record with profile binding,
`desktopBridge` UI adapter). The Windows shell itself is not started.**
Proposed 2026-12-19; revised 2026-12-20 to make Jarvis Guard part of the Windows
product, not a separate optional add-on; decisions recorded 2026-12-21.

## Goal

Build a first-class **managed Windows PC suite for parent-owned PCs used by
children**. It has two halves that install, enroll, and update together:

1. **Jarvis desktop client** - the signed-in user's Jarvis app (the existing
   web UI in a secure native Windows shell, with tray presence, notifications,
   global voice assistant, calls, media, files, and secure updates).
2. **Jarvis Guard** - the machine-wide SYSTEM enforcement service that applies
   the parents' Windows protections and limits: screen-time/bedtime/school
   locks, app control, install approvals, web filtering, tamper reporting, and
   parent approval workflows.

These are one product for a child's PC. The desktop client is not a way around
Guard, and Guard is not an optional extra on a managed child machine. Guard is
the enforcement authority; the desktop client is the normal Jarvis experience
under those rules. The parent's own Windows administrator account remains the
owner of the machine.

This document records what already exists, the required protections and limits,
the proposed product shape and architecture, phases, and the decisions that must
be made before coding starts.

## What exists today

- **Jarvis web UI (`services/ui`).** React + Vite, mobile-first, with the full
  Jarvis feature set and responsive desktop layouts. It uses Capacitor for the
  Android app. There is no packaged full Jarvis Windows desktop app today;
  Windows users use a browser. The `services/ui/src` plugin/bridge pattern
  (Capacitor plugins plus web fallbacks) can be extended without forking pages.
- **Jarvis Guard (`agent/jarvis-guard`).** A .NET 10 / Windows service for
  managed family PCs: lock/pause enforcement, session sign-out, tray shield,
  lock overlay, usage reporting, tamper reporting, and web-filter integration
  (`docs/WINDOWS_LOCK_SCREEN.md`). It is a SYSTEM enforcement agent, not the
  complete Jarvis desktop app.
  - CI: `.github/workflows/windows-build.yml` runs xunit tests, publishes a
    self-contained single-file `win-x64` exe behind a PE-header/size gate, wraps
    it in an Inno Setup installer, uploads artifacts, and publishes to the hub.
  - Server/gateway: `windows-pc` device kind, MDM/Devices row,
    `/api/app-updates/windows*` endpoints, `data/app_updates/windows/`
    installer publishing, and deploy-script wiring.
  - Status: the lock-screen plan (`docs/WINDOWS_LOCK_SCREEN.md`) has shipped the
    agent, server deltas, tests, and CI build, while code signing, the
    agent-side updater, web filter/app-control phases, real-PC verification,
    and several enforcement phases remain open (P0 in `docs/PENDING_TASKS.md`).
- **Gateway APIs and services.** Authentication (`/api/auth/login`, API keys,
  OAuth2/PKCE flow), strict identity resolution, roles/RBAC, MFA/account
  settings, device registration/MDM, ntfy push stream (`/api/push/stream` and
  existing notification preferences), voice listen/speak/transcribe endpoints,
  WebRTC calls (`/api/communication/calls/ws`), media player/transport APIs,
  chat/family APIs, and signed media tokens already exist and are the contract
  the desktop client should use. Screen-time rules, requests, bonus/earn,
  guard unlock requests, offline codes, and tamper events already have server
  support from the Guard work.
- **Existing native patterns.** The Android app has native hand-offs for
  playback, media session sync, push, wake word, and self-update. The desktop
  client should reuse server contracts and shared UI behaviors, not reimplement
  Jarvis features in C#/Rust.

## Required protections and limits on Windows

These are the point of the product for a child's PC. They use the existing
Guard/screen-time/MDM contracts and must be verified on real Windows 10/11
machines, including Windows Home as the baseline.

| Area | Required behavior |
| --- | --- |
| Parent ownership and accounts | Parent installs the suite with a Windows administrator account; the child uses a **standard user** account. Install refuses or loudly warns when the child account is an administrator. The PC is visibly managed ("managed by the family hub" notice, lock/overlay signage, persistent tray shield). Parents remain the local administrators and can remove the suite; removal is tamper-evident, not hidden. |
| Enrollment and identity | One parent-driven enrollment binds the Windows PC in identity/MDM (`windows-pc`) and links it to the child's Jarvis user and the household. Same pairing-code/device-key model as the phone; device has separate Guard and client capabilities/versions. No hardcoded household names, user IDs, roles, or settings. |
| Time limits | Bedtime and school windows (including overnight), daily/weekend/per-day limits, pause/resume, Lock now, Lift, and bonus/earned minutes. Warnings at T-10/T-5/T-1 minutes. Ask-for-more-time and parent-unlock flows use the existing request/approval endpoints and per-device keys; offline codes remain the no-network fallback. |
| Sleep-window enforcement | The Guard service enforces locally on the PC's clock and signs out the child's interactive session (`WTSLogoffSession`/logoff-style action), with a boot/rear-guard check before logon. Fail-closed for bedtime/school/limit reasons; fail-open for app-block failures so a wedged component cannot brick the machine. The overlay explains why and collects the parent/ask action; it is not the enforcement itself. |
| App control | App allowlist/blocklist, per-executable minute budgets, always-allowed apps, and install approvals for new apps (Start Menu/Program Files scan; unmatched exe prompts "Ask a parent first"). Guard may terminate a disallowed process when a rule engages. Jarvis desktop client is normally an always-allowed household app; its embedded WebView2/browser process still obeys web and time rules. |
| Web filtering and bypass resistance | On-machine AdGuard Home service with firewall/DNS pin (block non-AdGuard outbound DNS/DoH), browser policies disabling DoH and forcing safe search for Chrome/Edge and Firefox, report-only soak then enforce. No URL logging; domain filtering only. Bypass/VPN/DNS configuration is reported as tamper. The desktop client's embedded WebView2 traffic must traverse the same DNS/web-filter path and must not create an unfiltered content hole. |
| Integrity and tamper reporting | Report service stopped, uninstall attempts, admin revocation, safe-mode boot, clock rollback, and bypass configuration to the hub and family-safety notices. Safe mode is detected/reported as a residual risk, not falsely claimed closed. Guard ACLs protect its files/service from standard users. |
| Parent controls and audit | Parents manage the PC from Devices/MDM: lock/lift, ask log, tamper log, update, usage/time, guard capabilities. Parents approve time/unlock requests from their own session/app; device keys and child sessions cannot approve. Every parent action is audited. **No remote full-disk wipe** for this device class. |
| Privacy boundaries | Guard reports only presence, foreground-app minutes, and rule decisions enforced. No keystrokes, screenshots, messages, browsing history, or content capture; no covert camera/mic capture or keylogging. Permission gating (camera/mic) is out of v1 unless a later supported Windows control exists. |
| Updates | The client and Guard ship from one signed release/update pipeline with Authenticode signature and SHA-256 verification, atomic swap, service restart, and rollback to the previous working build on failure. Updates are signed, never silently installed unverified, and visible in MDM. One updater owns the suite; no conflicting updaters. |

## Product shape

### One managed-PC suite

- **One installer/enrollment experience.** A parent runs the signed Jarvis for
  Windows installer elevated. It installs Jarvis Guard (SYSTEM service + boot
  task) and provisions the Jarvis desktop client for the child's Windows
  profile (and optionally for parent profiles). Enrollment happens once with the
  family pairing code and links both halves to the same managed `windows-pc`
  device record.
- **Managed child mode is the default target.** Guard is required on a PC
  marked as a child's managed PC; disabling/removing it is a parent-admin action
  that reports tamper. A parent-only client install may be offered later for an
  adult's PC without enforcement, but that is not the primary product.
- **Client under Guard rules.** The desktop client runs as the signed-in user
  (standard user for a child, no elevation). It:
  - runs through the same Guard time budget/app rules that apply to other
    allowed apps;
  - shows the child their remaining time, next lock, warnings, and an
    "Ask for more time" / "Message a parent" action where the lock UX allows;
  - respects Guard state and offline cached rules, and cannot disable, modify,
    or bypass the service, web filter, or blocked app lists;
  - ends when Windows signs the child's session out on a sleep/school/limit
    lock. It is not a separate lock surface and does not claim to enforce OS
    locks itself;
  - uses embedded WebView2 content behind the same DNS/web-filter and browser
    policy controls, with hardened origin/navigation rules so it cannot become
    an unfiltered browser.
- **Parent sessions.** A parent signing into their own Windows administrator
  profile sees the normal Jarvis client and administrative/MDM surfaces; child
  rules apply to the child's Windows account, not the parent's.

### Desktop client app

- A normal Windows desktop application with a standard window, tray icon, and
  optional background helper for notifications and voice. It must start at
  login by default on managed child PCs so notifications/voice work, while the
  main window stays closed/minimized to tray unless opened.
- **Main shell:** runs the existing Jarvis React UI in a hardened WebView2
  container, with native title bar/menu integration where useful and the same
  routes/pages as the web app. No forked Jarvis UI; desktop-only controls live
  behind a small platform bridge.
- **Single instance** by default; launching Jarvis again focuses the existing
  window. Optional "start at login" and "minimize to tray" settings.
- **Deep links and protocol handler:** `jarvis://` (or the household HTTPS
  origin) links open the right page/entity (chat thread, calendar event, timer,
  approval request, or call).
- **Tray menu:** Open Jarvis, quick Ask Jarvis, current Now Playing controls,
  unread badge/count, notification status, Guard status / time remaining / ask a
  parent, and Quit. On a managed child PC, Quit leaves Guard and notifications
  running; Guard's tray shield remains visible.

### Core feature set for v1

1. **Full Jarvis UI with native shell**
   - Same sign-in, role-aware navigation, and pages as the web app:
     Dashboard, Family (chat/calls/announce/games), Calendar, Notes, Recipes,
     Bible, Health/Fitness, Media, Guardian/parent surfaces, Settings, etc.
   - On a child's managed PC, parent-only surfaces remain hidden/denied by the
     existing role checks; the client shows the child's own time/ask/message
     actions.
   - Keyboard shortcuts, native context menus for copy/paste, file download
     dialogs, external-link handling, zoom/accessibility scaling, high-contrast
     support, and multi-monitor/DPI-correct window restoration.
   - Graceful treatment of Android-only features (for example BLE mesh or
     Android wake word) - hide or label them instead of showing broken controls.
2. **Secure authentication and session**
   - Sign in through the existing Jarvis login/OAuth flow or a device pairing
     code; tokens stored in Windows Credential Manager/DPAPI, not plain
     `localStorage` where avoidable.
   - Clear sign-out/switch-account behavior, session expiry handling, and
     support for household roles/kids without hardcoded usernames.
   - Bind the Windows child standard-user profile to the child's Jarvis account
     at enrollment (decision D4); multiple Windows profiles remain separate.
3. **Native notifications**
   - Connect to the existing push stream as the signed-in user (or via the
     desktop app's registered device channel) and display Windows toast
     notifications through the Action Center.
   - Respect existing notification categories/preferences and privacy
     settings: never show message text or other sensitive content in a toast
     unless the user allows it; lock-screen privacy behavior.
   - Actions where supported: timer Stop/Snooze/+1 minute, marking notifications
     read, opening chat/room/entity, answering parent approval requests. Clicking
     a toast opens the correct Jarvis route.
   - Unread badge on the tray icon; quiet-hours/DND behavior follows user
     settings, but a parent's guard/approval notices are not silently hidden.
4. **Global voice assistant and dictation**
   - Global push-to-talk hotkey (configurable; sensible default with conflict
     check) that opens a small Jarvis overlay or tray popup, captures the
     microphone, calls the existing voice listen/STT/chat pipeline, and plays
     the spoken answer through the selected output device.
   - Microphone/audio device selection, input-level check, mute state, and a
     visible recording indicator; no always-on background listening in v1.
   - Push-to-talk for chat dictation and voice notes where the UI supports it.
   - Always-listening "Hey Jarvis" wake word is a later option and must obey
     the same parent/Guard voice-availability controls as the phone/satellites.
5. **Calls, media, and files**
   - WebRTC calls with native screen/window sharing (`getDisplayMedia` through
     the shell), system-audio sharing where Windows/the engine allows it,
     camera/microphone selection, and call notifications. Under a child's Guard
     rules, calling/voice features remain subject to existing call/drop-in
     permissions and time locks.
   - Media keys and Windows System Media Transport Controls (SMTC) for the web
     player; tray Now Playing controls; background/tray playback where the
     engine supports it. Media playback counts against the child's PC time
     budget like other foreground use.
   - High-quality file upload/download (drag a file onto chat, paste images,
     save media, open downloads folder); never expose local file paths to the
     server beyond what an explicit upload sends.
   - Clipboard handling for text/images; careful permission prompts for
     microphone/camera/screen capture.
6. **Offline and connection handling**
   - Clear offline/reconnecting banner and native retry; preserve the current
     page/session and avoid blank white screens when the household server is
     unreachable.
   - Cache the app shell locally so the login/loading screen works offline;
     full offline data sync is out of scope for v1 (decision D10).
   - Guard keeps enforcing cached bedtime/school schedules locally and reports
     offline usage/asks on reconnect; the client must not mislead the child when
     the hub is unreachable.
7. **Updates and installation**
   - One signed installer suite: Inno Setup is the current Guard packaging path;
     decide whether the combined suite stays Inno or moves to MSI/MSIX
     (decision D3). Clean uninstaller, Start Menu shortcut, and required start
     at login on managed PCs.
   - In-app update check/download/install for both client and Guard with
     signature verification, staged rollout/channel support, service restart,
     and rollback to the previous working build on failure. Reuse the hub update
     hosting/publish pattern; never silently install an unverified binary.
   - Version/capability reporting to the gateway so the admin can see which
     suite versions are outdated and can request/push an update.

## Proposed architecture

### Shell technology options

| Option | Strengths | Costs / risks | Fit with Guard |
| --- | --- | --- | --- |
| **Tauri v2 + WebView2 + Rust** (evaluate first) | Small installer and low idle memory; uses Windows' built-in WebView2; strong secure-update/signing tooling; native tray/global shortcut/notification/file APIs via plugins; reuses the same Vite build | Adds Rust toolchain to CI; Windows webview differences need test coverage; complex media/call permissions need careful plugin work | Shell stays lightweight and separate; Guard remains .NET; one installer/update pipeline must ship both artifacts |
| **.NET 10 + WebView2 + WinUI/WPF** | Same toolchain/language as Jarvis Guard; direct Win32/WinRT access; easy CI reuse with `windows-latest`; strongest integration/packaging story with Guard; can share common code/installer/updater | More custom shell/bridge code; Tauri plugins/updater not available; WPF/WinUI UI around the webview needs polish to feel like the web app | Best if one .NET codebase and shared Guard/client plumbing outweigh installer-size advantages |
| **Electron** | Most mature desktop web runtime; broad APIs and libraries; easiest screen/media/capture integration | Large installer/memory footprint; bundled Chromium needs its own security/update cadence; duplicates what WebView2 already gives on Windows; more for Guard to govern/update | Only if a blocker hits Tauri/.NET; least attractive for a family-managed PC suite |

**Recommendation:** run a short spike comparing Tauri v2 and .NET 10/WebView2
against the actual UI build, Windows 10/11 WebView2 runtime availability,
WebRTC/screen sharing, voice capture, notifications, trusted signing, and
sharing an installer/enrollment/update pipeline with Guard. The .NET option now
deserves extra weight because Guard is part of the product; pick one shell
before phase 1 and do not build two.

### Component map

| Component | Responsibility |
| --- | --- |
| `jarvis-guard` (existing) | Required managed-PC enforcement service for child PCs: local rule evaluation, session sign-out/lock, app control/install approvals, web filter/bypass resistance, usage/tamper reporting, tray shield/lock overlay, offline cache. Shipped and updated with the client; owns enforcement authority |
| Desktop shell (new `desktop/` or `agent/jarvis-desktop/` project) | Window lifecycle, WebView2 runtime, tray, global hotkey, native notifications, secure credential store, deep links, single-instance lock, native dialogs, media keys/SMTC, screen-share bridge; displays Guard status and ask/parent actions; never enforces OS locks itself |
| `services/ui` (existing React app) | All Jarvis screens and business UI; add a `desktopBridge` platform adapter alongside existing Capacitor/web adapters; never fork pages for Windows; desktop-only/guard-only affordances are capability-gated; hide parent surfaces for children via existing role checks |
| `gateway` | Existing API/auth/voice/calls/push/media/chat routes; screen-time/guard/unlock/ask/tamper routes; desktop update manifest/download endpoints; combine client+Guard capabilities in device registration |
| `identity` / `gateway` MDM | Register the suite as one `windows-pc` device with Guard and client versions/capabilities; link the child's Jarvis user and Windows profile at enrollment; admin/inventory controls, sessions/revoke, lock/lift/ask/tamper/update views; no hardcoded household values |
| `telemetry` / push | Existing ntfy/push stream, notification preferences, and family-safety/guard notices; ensure desktop notifications use the same privacy filtering |
| CI / release | One Windows release pipeline building/test/publishing both the client installer and Guard exe with shared versioning, signing, artifact manifest, and hub publish |

### Native bridge contract (UI side)

Add a small typed bridge interface in the UI, for example:

- `desktop.window` (minimize to tray, focus, open external URL, open file/folder)
- `desktop.auth` (secure token store/read/clear, token refresh hooks)
- `desktop.notifications` (permission state, show toast, route action/click)
- `desktop.guard` (read-only Guard status: managed, locked/paused, remaining time, next lock, ask/unlock request state, tamper status; no policy mutation)
- `desktop.voice` (global hotkey events, push-to-talk state, overlay show/hide, audio device selection)
- `desktop.media` (SMTC metadata/play/pause state, media-key events)
- `desktop.calls` (screen-share source picker/permission, device enumeration helpers)
- `desktop.app` (version, platform, update check/install state, deep-link intake)

The web implementation falls back to browser APIs/no-ops; Android keeps its
Capacitor implementations. All native calls are typed, validated, and gated by
origin rules (only the configured Jarvis origin may use privileged bridges).
The child client can request ask/unlock through existing server APIs, never
change Guard policy or disable the service.

### Security and privacy model

- **Least privilege:** the desktop client runs as the signed-in user (child
  standard user, no admin required for normal use). Jarvis Guard is the only
  SYSTEM service and is installed by a parent administrator. Parent role and
  admin checks stay server-side; the UI only reflects them.
- **UI code origin:** only the locally bundled app shell or configured household
  origin; external links open in the system browser, never inside the trusted
  shell. Disable remote debugging in release builds; strict CSP for local
  assets. Embedded WebView2 must not bypass Guard's DNS/web filter.
- **Credentials:** use Windows Credential Manager/DPAPI via the native shell;
  minimize plaintext token exposure to the web layer; clear on sign-out and key
  rotation; support the existing key-rotation/re-enrollment path.
- **Device identity:** generate a per-install device key/ID (stored securely),
  register with identity/MDM as the managed `windows-pc` record; allow admin
  revocation and account-deletion cleanup.
- **Updates:** Authenticode-signed suite installer and update manifest; verify
  signature and SHA-256 before install; fail closed and keep the previous build
  if verification/update fails. Publish provenance/SBOM like the Guard build.
- **Privacy:** no third-party analytics; crash/error reports must be redacted of
  secrets/household values and be local/opt-in; mic/camera/screen capture always
  visibly indicated and only active after an explicit user action. Guard's
  collection boundaries are listed in "Required protections and limits".
- **Managed child restrictions:** the client cannot elevate, disable Guard, change
  child rules, unblock apps, or alter web-filter/browser policies. Anything that
  needs a parent goes through the existing approval/ask flows and is audited.

### Data/API additions

- Gateway: one signed suite update manifest (for example extend
  `/api/app-updates/windows/*` with artifact kinds or add
  `/api/desktop/updates/{channel}/manifest.json`) listing client and Guard
  versions/installers with signed download URLs, rollback metadata, and channel;
  the Guard exe and desktop installer must not overwrite each other.
- Device registration/identity: keep/extend `windows-pc` as the single managed
  suite record with `guard` + `desktop_client` capabilities/versions, Windows
  profile binding fields, and MDM display; or explicitly document two linked
  rows if the existing schema cannot represent both. Prefer one linkable record.
- Screen-time/guard: reuse existing `/api/screen-time/*`, `/api/guard/*`
  requests/unlock/tamper/usage endpoints; add only the fields needed for
  suite/profile binding and desktop update status.
- Push: if the desktop client consumes the existing user push stream directly,
  no new provider is needed; if it uses device-scoped delivery, reuse the
  existing per-device notice/ack path.
- Voice: reuse `/api/voice/listen`, `/api/voice/speak`, `/api/stt/transcribe`,
  and the chat/assistant routes; no new model path unless latency demands a
  streaming voice socket.

## Phases

0. **Spike and decisions (this plan).** Compare Tauri v2 vs .NET/WebView2 vs
   Electron against the actual UI build, WebRTC/screen-share, audio capture,
   notifications, signing, Windows 10/11 compatibility, and sharing an
   installer/enrollment/update pipeline with Guard. Record the decisions below;
   confirm the Guard enforcement gaps that must ship before a real child PC
   rollout. No production build until decisions are recorded.
1. **Unified managed-PC foundation.** One parent-admin installer/enrollment
   binding Guard + client to a managed `windows-pc` record and child Windows
   profile; client shell loading the existing Jarvis UI with secure login/token
   storage, single instance, window state, external-link safety, deep-link
   protocol, and device registration; Guard service/boot task installed and
   visible in MDM; basic start-at-login/tray behavior; CI test build artifact.
2. **Protections and limits bring-up (mandatory for child PCs).** Bring the
   Windows Guard phases to a launchable child-PC baseline: screen-time limits,
   bedtime/school windows, pause/lift/lock-now, ask-for-time and parent
   unlock/approval flows, offline codes and fail-closed sleep enforcement, lock
   overlay/tray signage, app allowlist/per-exe budgets/install approvals,
   tamper detection (service stop/uninstall/safe mode/clock), MDM Devices rows
   and audit, web filter report-to-enforce with browser DoH policies, and
   embedded WebView2 traffic covered by the same filter. Verify on Windows 10
   and 11 Home/Pro with a real standard child account.
3. **Native client usability.** Tray menu/badges, Windows toast notifications
   from push with click routing/actions, file upload/download dialogs,
   clipboard drag-and-drop, media keys/SMTC, and client Guard status/time/
   ask-parent surfaces. Keep the main UI usable if optional permissions are
   denied.
4. **Voice and calls.** Global push-to-talk overlay/hotkey, microphone/audio
   device selection and level check, voice pipeline integration, chat
   dictation, screen/window sharing and call device selection, call
   notifications, with existing call/guard permission rules respected.
5. **Hardening, signing, updates, release.** Hardened origin/CSP, offline app
   shell/reconnect, accessibility (keyboard/screen reader/high contrast),
   multi-monitor/DPI, performance profiling, redacted diagnostics, Guard status
   in the client and MDM. Authenticode signing pipeline, one signed suite
   installer/updater with channels/rollback, release notes, staged rollout, and
   real-PC test matrix. Later items: wake word, multi-window, kiosk/Jarvis Head
   display mode, native offline chat/media/video cache.

## Resolved decisions

All 16 open decisions from the original plan (2026-12-20) are resolved below.
R1-R3 were decided when the plan was written; R4-R19 were recorded 2026-12-21.
Each keeps the id of the "Decisions to make" item it answers in its text.

- **R1 - Jarvis Guard is part of the Windows product.** The primary target is
  parent-owned PCs used by children. The desktop client and Guard ship as one
  managed-PC suite: one parent-admin installer/enrollment, one managed
  `windows-pc` device record (or explicitly linked rows), one signed release and
  update pipeline. Guard is required on managed child PCs; parent-only installs
  without enforcement are a later optional mode, not the baseline.
- **R2 - Guard owns enforcement; the client is a user app.** Guard stays the
  SYSTEM service that enforces time locks, app control, web filtering, and
  tamper reporting. The user-session client shows status/asks and obeys role and
  Guard rules; it cannot elevate, disable Guard, or provide an unfiltered
  content path.
- **R3 - No covert monitoring or remote wipe.** Guard collects only presence,
  foreground-app minutes, and rule decisions; no keystrokes/screenshots/
  messages/browsing history/content capture; no remote full-disk wipe for this
  device class.
- **R4 - Shell stack: .NET 10 + WebView2 (answers "Decisions to make" 1).**
  Guard is part of the product, so one .NET codebase, one `windows-latest` CI
  toolchain, and shared installer/updater/plumbing beat Tauri's smaller
  footprint. The React UI runs unmodified inside WebView2; no Jarvis feature is
  reimplemented in C#. Electron is rejected (bundled Chromium duplicates
  WebView2, large installer/memory, its own update cadence). Tauri is only
  revisited if WebView2/WPF blocks a required capability.
- **R5 - v1 scope: full UI parity via the web app (answers 2).** The desktop
  shell loads the same routes/pages the web app ships; nothing is cut from the
  UI and nothing is forked for Windows. Android-only features (BLE mesh, Android
  wake word, Nearby sync) are hidden or labelled desktop-unsupported through
  capability checks, not platform forks. Parent surfaces stay hidden for child
  accounts via the existing role checks.
- **R6 - Installer and packaging: Inno Setup, one elevated suite install
  (answers 3).** The parent-admin installer installs the Guard service plus a
  boot task machine-wide and provisions the client per user profile (Start Menu
  shortcut, start at login on managed child PCs). Launch targets are Windows 10
  22H2 and Windows 11, x64 only (arm64 later). WebView2 is bootstrapped with the
  Evergreen bootstrapper when the runtime is missing. A parent-only,
  non-enforcing client install is a later mode of the same installer.
- **R7 - Windows profile binding (answers 4).** Enrollment binds the child's
  Windows **standard-user** profile to the child's Jarvis user on the managed
  `windows-pc` record by Windows account name and SID
  (`windows_profile_user`/`windows_profile_sid`); one active Jarvis account per
  Windows profile, and the child is signed in automatically at Windows logon
  with DPAPI-protected tokens. Password changes, account deletion,
  re-enrollment, and re-binding follow the existing key-rotation path. A second
  child's profile on the same PC is a later extension, not v1.
- **R8 - Mandatory v1 protections (answers 5).** Release gates for a child PC:
  screen-time limits and bedtime/school windows with fail-closed session
  sign-out, pause/lift/lock-now, ask-for-time and parent unlock/approval flows,
  offline codes, app allowlist with per-exe budgets and install approvals, web
  filtering enforced after its soak, tamper reporting (service stop,
  uninstall/ACL, admin revocation, safe-mode boot, clock rollback), tray
  shield/signage, and the MDM devices row with audit. From
  `WINDOWS_LOCK_SCREEN.md`, P4 (web filter), P5 (app control), safe-mode
  detection, and signing/the updater must ship in the suite's first rollout.
  Windows Home compatibility is a hard gate.
- **R9 - Lock UX and client behavior under lock (answers 6).** Guard's lock
  overlay is the only lock surface. While unlocked, the client shows remaining
  time, next lock, and warnings, with "Ask for more time" and "Message a
  parent" opening the existing request/family-chat flows. A sleep/school/limit
  lock signs the child's session out; the client helper stops with the session
  and Guard's shield remains. The client never claims to enforce OS locks.
- **R10 - Client and Guard rules (answers 7).** The Jarvis client is an
  always-allowed household app, still subject to the child's time budget and
  the web filter; embedded WebView2 shares the browser policy and DNS/web
  filter (verified, not assumed). Screen capture and calls are blocked during a
  time lock except a parent-initiated call. Parents may tighten (never loosen)
  the client's own allowance on the app list.
- **R11 - Signing and updates (answers 8).** Authenticode signing starts with
  SignPath Foundation (open-source track), falling back to a purchased
  certificate if unavailable. One updater owns both artifacts; stable and beta
  channels; client updates are notify-first, Guard updates restart the service;
  every download is signature- and SHA-256-verified and rolls back to the
  previous build on failure. The hub hosts one suite manifest through the
  existing `/api/app-updates/windows*` endpoints (extended with suite artifacts,
  shipped in this repository), and neither component may overwrite the other's
  file.
- **R12 - Web filter rollout (answers 9).** On-machine AdGuard Home with
  defaults for ads/trackers/adult content, outbound DNS/DoH pinned and
  non-AdGuard DNS blocked, and browser policies disabling DoH and forcing safe
  search on Chrome/Edge/Firefox. A two-week report-only soak precedes
  enforcement; parents whitelist false positives from MDM. Coverage of the
  embedded WebView2 (and CLI/Node traffic) is verified by the DNS-pin test on
  Windows Home and Pro before enforcement flips on.
- **R13 - Offline behavior (answers 10).** Online-first shell with a cached app
  shell and a clear reconnect screen; Guard keeps enforcing cached
  bedtime/school schedules locally and queues usage/asks for reconnect; offline
  codes remain the no-network unlock path. Chat/media/video caching is out of
  scope for v1.
- **R14 - Voice (answers 11).** v1 is global push-to-talk only (configurable
  hotkey with a conflict check at setup; overlay with mic level and recording
  indicator; selected output device). No always-on wake word in v1; when it
  arrives it obeys the same parent/Guard voice gates as phones/satellites.
- **R15 - Notifications and privacy (answers 12).** Toasts come from the
  existing user push stream; inline actions cover timer Stop/Snooze/+1, mark
  read, open chat/room, and answering parent approval requests. Default toast
  privacy is room/sender only (never message text) unless the user opts in;
  parent guard/approval notices are never silently hidden by quiet hours.
- **R16 - Calls and media (answers 13).** v1 requires window/screen sharing
  through the WebView2 `getDisplayMedia` bridge and camera/mic device picking;
  system-audio capture is best effort. Media keys/SMTC and tray Now Playing are
  required; background playback where the engine allows. Calls and media obey
  the child's call permissions and time locks.
- **R17 - Device model and admin controls (answers 14).** One managed
  `windows-pc` record per PC carries Guard and desktop-client versions plus the
  bound child Windows profile (implemented in identity: the self-register route
  accepts suite versions and the profile binding for `kind="windows-pc"`, and
  refuses a profile SID another PC already claims). Parents see sessions,
  usage/app minutes, tamper and ask logs, and can lock/lift, sign out/revoke,
  and push updates; a child cannot install or enroll alone - the installer
  requires the parent's Windows administrator account.
- **R18 - Diagnostics (answers 15).** Local-only logs by default; crash/error
  reports to the household logging service are opt-in and redacted of secrets
  and household values; no third-party analytics.
- **R19 - Naming and extras (answers 16).** Product name "Jarvis for Windows"
  with the "Jarvis Guard" service, app id `app.jarvis.windows`, `jarvis://`
  protocol scheme. No Jarvis Head/kiosk mode, Assigned Access, or local offline
  media cache in v1.
