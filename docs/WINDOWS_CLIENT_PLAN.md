# Windows Jarvis client: plan

Status: **planning, not started.** Proposed on 2026-12-19.

## Goal

Add a first-class **Jarvis desktop client for Windows 10/11** that makes Jarvis a
normal, always-available part of the family PC instead of a browser tab. It
should reuse the existing Jarvis web UI and gateway APIs, wrap them in a secure
native desktop shell, and add Windows-native capabilities that a browser cannot
provide:

- Persistent, secure sign-in and household device awareness.
- System tray presence, quick Jarvis access, native notifications, and deep
  links into the right Jarvis page.
- Global push-to-talk voice assistant and dictation using the existing voice
  APIs.
- Screen sharing, audio/video device selection, media keys, and native
  clipboard/file drag-and-drop for calls, chat, and media.
- Signed, reliable updates and a clear relationship with the existing
  `jarvis-guard` family-PC enforcement service.

This document records what already exists, the proposed product shape and
architecture, phases, and the decisions that must be made before coding starts.

## What exists today

- **Jarvis web UI (`services/ui`).** React + Vite, mobile-first, with the full
  Jarvis feature set and responsive desktop layouts. It uses Capacitor for the
  Android app. There is no separate desktop shell or Windows installer for the
  full Jarvis app today; Windows users use a browser. The `services/ui/src`
  code already uses a plugin/bridge pattern (Capacitor plugins plus web
  fallbacks) that a desktop shell can extend without forking the UI.
- **Jarvis Guard (`agent/jarvis-guard`).** A separate .NET 10 / Windows service
  for managed family PCs: lock/pause enforcement, session sign-out, tray shield,
  lock overlay, usage reporting, tamper reporting, and optional web-filter
  integration (`docs/WINDOWS_LOCK_SCREEN.md`). It is a SYSTEM enforcement
  agent, not the complete Jarvis desktop app.
  - CI: `.github/workflows/windows-build.yml` runs xunit tests, publishes a
    self-contained single-file `win-x64` exe behind a PE-header/size gate, wraps
    it in an Inno Setup installer, uploads artifacts, and publishes to the hub.
  - Server/gateway: `windows-pc` device kind, MDM/Devices row,
    `/api/app-updates/windows*` endpoints, `data/app_updates/windows/`
    installer publishing, and deploy-script wiring.
  - Status: code signing, agent-side updater, web filter/app control phases, and
    real-PC verification remain open (P0 in `docs/PENDING_TASKS.md`).
- **Gateway APIs and services.** Authentication (`/api/auth/login`, API keys,
  OAuth2/PKCE flow), strict identity resolution, roles/RBAC, MFA/account
  settings, device registration/MDM, ntfy push stream (`/api/push/stream` and
  existing notification preferences), voice listen/speak/transcribe endpoints,
  WebRTC calls (`/api/communication/calls/ws`), media player/transport APIs,
  chat/family APIs, and signed media tokens already exist and are the contract
  the desktop client should use.
- **Existing native patterns.** The Android app has native hand-offs for
  playback, media session sync, push, wake word, and self-update. The desktop
  client should reuse server contracts and shared UI behaviors, not reimplement
  Jarvis features in C#/Rust.

## Product shape

### The app

- A normal Windows desktop application installed under the user's profile or
  machine-wide (decision D3), with a standard window, optional tray icon, and
  an optional always-running background helper for notifications and voice.
- **Main shell:** runs the existing Jarvis React UI in a hardened WebView2
  container, with native title bar/menu integration where useful and the same
  routes/pages as the web app. No forked Jarvis UI; desktop-only controls live
  behind a small platform bridge.
- **Single instance** by default; launching Jarvis again focuses the existing
  window. Optional "start at login" and "minimize to tray" settings.
- **Deep links and protocol handler:** `jarvis://` (or the household HTTPS
  origin) links open the right page/entity, e.g. chat thread, calendar event,
  timer, approval request, or call.
- **Tray menu:** Open Jarvis, quick Ask Jarvis, current Now Playing controls,
  unread badge/count, notification status, lock/away state if Guard is present,
  and Quit. Tray presence must be optional so the app can behave like a normal
  windowed app.

### Core feature set for v1

1. **Full Jarvis UI with native shell**
   - Same sign-in, role-aware navigation, and pages as the web app:
     Dashboard, Family (chat/calls/announce/games), Calendar, Notes, Recipes,
     Bible, Health/Fitness, Media, Guardian/parent surfaces, Settings, etc.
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
   - Optional per-Windows-profile account association; multiple Windows user
     profiles remain separate (decision D4).
3. **Native notifications**
   - Connect to the existing push stream as the signed-in user (or via the
     desktop app's registered device channel) and display Windows toast
     notifications through the Action Center.
   - Respect existing notification categories/preferences and privacy
     settings: never show message text or other sensitive content in a toast
     unless the user allows it; lock-screen privacy behavior.
   - Actions where supported: timer Stop/Snooze/+1 minute, marking notifications
     read, opening chat/room/entity, answering approval requests. Clicking a
     toast opens the correct Jarvis route.
   - Unread badge on the tray icon; quiet-hours/DND behavior and a "do not
     disturb" override that follows the household/user settings.
4. **Global voice assistant and dictation**
   - Global push-to-talk hotkey (configurable; a sensible default with a
     conflict check) that opens a small Jarvis overlay or tray popup, captures
     the microphone, calls the existing voice listen/STT/chat pipeline, and
     plays the spoken answer through the selected output device.
   - Microphone/audio device selection, input-level check, mute state, and a
     visible recording indicator; no always-on background listening in v1.
   - Push-to-talk for chat dictation and voice notes where the UI already
     supports it.
   - Always-listening "Hey Jarvis" wake word is a later option (requires a
     desktop audio bridge and wake-model/serving decision; not required for
     v1).
5. **Calls, media, and files**
   - WebRTC calls with native screen/window sharing (`getDisplayMedia` through
     the shell), system-audio sharing where Windows/browser engine allows it,
     camera/microphone selection, and call notifications.
   - Media keys and Windows System Media Transport Controls (SMTC) for the web
     player; tray Now Playing controls; background/tray playback behavior where
     the web engine supports it.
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
     full offline data sync is out of scope for v1 (decision D9).
   - Safe handling of expired certificates/Hub-unavailable DNS with clear
     errors and a way to open connection diagnostics.
7. **Updates and installation**
   - Signed installer (Inno Setup, MSI, or MSIX - decision D1/D8), clean
     uninstaller, optional per-user install, Start Menu shortcut, and optional
     auto-start.
   - In-app update check/download/install with signature verification, staged
     rollout/channel support, and rollback to the previous working build on
     failure. Reuse the hub update hosting/publish pattern where practical;
     never silently install an unverified binary.
   - Version/capability reporting to the gateway so the admin can see which
     desktop clients are outdated and can request/push an update (decision D3).
8. **Relationship with Jarvis Guard**
   - The desktop client and Jarvis Guard are **separate concerns**:
     - Guard is the optional machine-wide SYSTEM service that enforces family
       screen-time/lock rules and reports tamper/usage for a managed PC.
     - The desktop client is the signed-in user's Jarvis app (tray, calls,
       chat, voice, notifications).
   - The client may show Guard's status and offer "Ask a parent to unlock" or
     "Open Devices/MDM" links, but must not claim to enforce locks itself.
   - Decide whether both ship in one installer/bundle (with Guard as an
     optional admin-installed component) or as independent installers (D3);
     either way they must not run two conflicting updaters.

## Proposed architecture

### Shell technology options

The key decision is how to wrap the existing React UI with Windows-native
features.

| Option | Strengths | Costs / risks | Fit |
| --- | --- | --- | --- |
| **Tauri v2 + WebView2 + Rust** (recommended to evaluate first) | Small installer and low idle memory; uses Windows' built-in WebView2; strong secure-update/signing tooling; native tray/global shortcut/notification/file APIs via plugins; reuses the same Vite build | Adds Rust toolchain to CI; Windows webview differences need test coverage; complex media/call permissions need careful plugin work | Best long-term footprint and clean separation from the .NET Guard agent |
| **.NET 10 + WebView2 + WinUI/WPF** | Same toolchain/language as Jarvis Guard; direct Win32/WinRT access; easy CI reuse with `windows-latest`; strong enterprise/packaging story | More custom shell/bridge code; Tauri's plugin ecosystem/update flow not available; WPF/WinUI UI around the webview may feel less like the existing web app | Best if one .NET codebase for Guard + client is more important than footprint |
| **Electron** | Most mature desktop web runtime; broad APIs and libraries; easiest screen/media/capture integration | Large installer/memory footprint; bundled Chromium needs its own security/update cadence; duplicates what WebView2 already gives on Windows | Fastest prototype, heavier product; only if a blocker hits Tauri/.NET |

**Recommendation:** run a short spike comparing Tauri v2 and .NET 10/WebView2
against the real UI build, Windows 10/11 WebView2 runtime availability,
WebRTC/screen sharing, voice capture, native notifications, and trusted signing.
Pick one before phase 1; do not build two shells.

### Component map

| Component | Responsibility |
| --- | --- |
| Desktop shell (new `desktop/` or `agent/jarvis-desktop/` project) | Window lifecycle, WebView2 runtime, tray, global hotkey, native notifications, secure credential store, deep links, single-instance lock, native dialogs, media keys/SMTC, screen-share bridge, installer/updater |
| `services/ui` (existing React app) | All Jarvis screens and business UI; add a `desktopBridge` platform adapter alongside existing Capacitor/web adapters; never fork pages for Windows; desktop-only affordances are capability-gated |
| `gateway` | Existing API/auth/voice/calls/push/media/chat routes; add desktop-specific auth/pairing support only if needed, desktop update manifest/download endpoints, and capabilities in device registration |
| `identity` / `gateway` MDM | Register the desktop install as a device/app with capabilities/version; admin can see sessions/devices and revoke/sign out or request update; no hardcoded household values |
| `telemetry` / push | Existing ntfy/push stream and notification preferences; ensure desktop notifications use the same categories and privacy filtering |
| `jarvis-guard` | Optional separate managed-PC service; shares device identity/status and release pipeline; no duplicated provider/enforcement logic in the desktop app |
| CI / release | Windows build workflow (extend or add a desktop build job), tests, PE/signing, installer artifact, release/update manifest publication |

### Native bridge contract (UI side)

Add a small typed bridge interface in the UI, for example:

- `desktop.window` (minimize to tray, focus, open external URL, open file/folder)
- `desktop.auth` (secure token store/read/clear, token refresh hooks)
- `desktop.notifications` (permission state, show toast, route action/click)
- `desktop.voice` (global hotkey events, push-to-talk state, overlay show/hide, audio device selection)
- `desktop.media` (SMTC metadata/play/pause state, media-key events)
- `desktop.calls` (screen-share source picker/permission, device enumeration helpers)
- `desktop.app` (version, platform, update check/install state, deep-link intake)

The web implementation falls back to browser APIs/no-ops; Android keeps its
Capacitor implementations. All native calls are typed, validated, and gated by
workspace/origin rules (only the configured Jarvis origin may use privileged
bridges).

### Security model

- **UI code origin:** only the locally bundled app shell or configured household
  origin; external links open in the system browser, never inside the trusted
  shell. Disable remote debugging in release builds; strict CSP for local
  assets.
- **Credentials:** use Windows Credential Manager/DPAPI via the native shell;
  minimize plaintext token exposure to the web layer; clear on sign-out and
  key rotation; support the existing key-rotation/re-enrollment path.
- **Device identity:** generate a per-install device key/ID (stored securely),
  register with identity/MDM as a desktop device; allow admin revocation and
  account-deletion cleanup.
- **Updates:** Authenticode-signed installer and update manifest; verify
  signature and SHA-256 before install; fail closed and keep the previous build
  if verification/update fails. Publish provenance/SBOM like the Guard build.
- **Privacy:** no third-party analytics; crash/error reports must be redacted
  of secrets/household values and be local/opt-in; mic/camera/screen capture
  always visibly indicated and only active after an explicit user action.
- **Least privilege:** the desktop client runs as the signed-in user (no admin
  required for normal use). Jarvis Guard remains a separate optional
  machine-wide admin install.

### Data/API additions

- Gateway: `GET /api/desktop/updates/{channel}/manifest.json` (or reuse/extend
  `/api/app-updates/windows/*` with separate artifact kinds so the Guard exe
  and Jarvis desktop installer never overwrite each other), signed download
  URLs, optional update history/rollback metadata.
- Device registration/identity: accept `device_kind: "desktop"` (or a documented
  `windows-desktop` value) with platform/version/capabilities and MDM display;
  decide whether the existing `windows-pc` kind covers both or they are
  separate rows.
- Push: if the desktop client consumes the existing user push stream directly,
  no new provider is needed; if it uses device-scoped delivery, reuse the
  existing per-device notice/ack path.
- Voice: reuse `/api/voice/listen`, `/api/voice/speak`, `/api/stt/transcribe`,
  and the chat/assistant routes; no new model path unless latency demands a
  streaming voice socket.

## Phases

0. **Spike and decisions (this plan).** Compare Tauri v2 vs .NET/WebView2 vs
   Electron against the actual UI build, WebRTC/screen-share, audio capture,
   notifications, signing, and Windows 10/11 compatibility. Confirm installer
   type, signing provider, Guard relationship, and update host layout. No
   production build until decisions are recorded.
1. **Core desktop shell.** New native wrapper loading the existing Jarvis UI;
   login/logout with secure credential storage; single instance, window state,
   basic menu/keyboard shortcuts, external-link safety; device registration as a
   desktop client; test build artifact in CI. No OS-specific bells yet beyond
   what is needed to load/sign in safely.
2. **Native usability.** Tray icon + menu, start-at-login option, Windows toast
   notifications from push with click routing/actions, unread badge, deep-link
   protocol handler, file upload/download dialogs, clipboard drag-and-drop, and
   media keys/SMTC.
3. **Voice and calls.** Global push-to-talk overlay/hotkey, microphone/audio
   device selection and level check, voice pipeline integration, chat
   dictation, screen/window sharing and call device selection, call
   notifications. Keep the main UI usable if mic/screen permissions are denied.
4. **Security, offline, and polish.** Hardened origin/CSP, offline app shell and
   reconnect handling, accessibility (keyboard/screen reader/high contrast),
   multi-monitor/DPI, performance profiling, local redacted diagnostics,
   Guard-status integration and MDM device page.
5. **Signing, updates, release.** Authenticode signing pipeline, installer,
   in-app updater with signature check/channels/rollback, release notes,
   admin/MDM update visibility, Windows 10/11 real-PC test matrix, docs updates,
   staged rollout. Later items: wake word, multi-window, kiosk/Jarvis Head
   display mode, native offline chat/media/video cache.

## Decisions to make

1. **Shell stack:** Tauri v2 (recommended to evaluate first), .NET 10 +
   WebView2/WinUI, or Electron? What CI toolchain/developer skills are
   available, and is installer size or a single .NET codebase with Jarvis Guard
   more important?
2. **Product scope:** full Jarvis UI parity in the desktop shell, or a focused
   v1 (Dashboard, Chat/Family, Voice, Calls/Media, Calendar/Notes, Bible,
   Recipes) with the rest opening in the browser? Which Android-only features
   should be hidden on Windows?
3. **Relationship to Jarvis Guard:** separate installers/apps, or one installer
   with an optional admin-installed Guard component? Should a normal desktop
   install register as a managed device for MDM/update visibility, and can it
   be subject to screen-time/lock rules only when Guard is installed? How do we
   avoid two updaters?
4. **Authentication:** OAuth2/PKCE in the system browser, API key entry, or
   family pairing code? One active account per Windows profile (recommended) or
   quick account switching? What session timeout/remember-me rules apply to a
   shared family PC?
5. **Installer/package format:** per-user NSIS/Inno installer, machine-wide
   MSI, MSIX (Store/sideload), or direct exe? Do we need Windows 10 22H2 and 11
   x64 only at launch, with arm64 later? How is WebView2 bootstrapped if
   missing (Windows 10/11 usually ship it)?
6. **Updates and signing:** which Authenticode provider (Azure Artifact
   Signing, SignPath Foundation, or certificate purchase; see
   `docs/WINDOWS_LOCK_SCREEN.md`), which update mechanism (Tauri updater/custom
   signed manifest/Guard-style push), automatic vs notify-first, stable/beta
   channels, and rollback policy? Reuse `/api/app-updates/windows*` or add a
   distinct desktop artifact kind?
7. **Voice:** global push-to-talk hotkey only for v1 (recommended) or always-on
   wake word? What default hotkey/overlay behavior, audio output device, barge-in
   expectations, and microphone permission flow? Should wake word come later
   through the shared wake-model pipeline?
8. **Notifications:** use the existing user push stream with native toasts, or
   a separate desktop channel registration? Which actions must be inline
   (timer stop/snooze, chat reply, unlock approval)? What privacy default
   (room/sender only, no message text) and DND/quiet-hours override?
9. **Calls/media:** is native screen sharing with system audio required in v1?
   Which media keys/SMTC behaviors and background playback/tray controls are
   required? Should the future Videos app be desktop-native from day one?
10. **Offline behavior:** online-first shell with offline reconnect screen, or
    cached app shell plus limited read-only cached data? Is local caching of
    chat/media/video planned for desktop later (and if so, what storage/encryption
    limits)?
11. **Device model and admin controls:** new `desktop` device kind vs extending
    `windows-pc`; should parents see child desktop sessions/apps in MDM and be
    able to sign out/revoke or push updates? Is a child allowed to install the
    desktop client without a parent?
12. **Diagnostics/privacy:** local-only logs, opt-in redacted crash reports
    sent to the household logging service, or no remote diagnostics at all? No
    third-party analytics by default.
13. **Naming/identity:** product name (Jarvis), publisher identity, app ID,
    protocol scheme, icon/tray branding, and whether the client and Guard share
    a brand/installer entry.
14. **Windows-only extras:** should v1 include Jarvis Head/DisplayKiosk mode,
    kiosk/Assigned Access integration, local offline media cache, or multi-window
    dashboard? Which of these wait for a later phase?
