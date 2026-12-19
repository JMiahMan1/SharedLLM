# Media Overhaul: Remaining Backlog

> **Status 2026-12-18.** Phases 3-7 have shipped (frontend target architecture,
> backend target architecture, signed media tokens, the media UI overhaul, the
> hermetic E2E suite — see the phase checklists in Section 8 and
> `docs/MEDIA_OVERHAUL_QA.md`, 53/53 UX rows PASS). What remains open is the
> **Phase 8 device checklist** (real-phone checks: background-playback
> swipe-away, home-screen widget transport) and the **Phase 9 release** (full
> hermetic E2E run plus one `LIVE=1` run, UI version bump). Both are also
> tracked in `docs/PENDING_TASKS.md`. The 2026-10-15 status block below is
> kept for history.
>
> **Status 2026-10-15.** Phases 0-2 are done (P0-T3 ... P2-T34 in `git log`:
> test infrastructure, all security bugs BUG-01...09, backend bugs BUG-10...33,
> the unified `/api/media/*` endpoints, the event stream and the schema
> contract). Their detailed ledgers were removed from this doc; the shipped
> design is documented in `docs/MEDIA_PLAYER.md`. **BUG-40** (playback stops
> when leaving the page) is fixed by the app-wide `MediaPlayerContext` and,
> on Android, `MediaPlaybackService` + `JarvisMediaPlugin` (lock-screen
> controls) rather than the Section 6 design.
>
> **Audit 2026-10-15** (Media + Remote, without the Section 6 rewrite): the Media page
> was split into `components/media/*` with one play path (Audiobookshelf items
> always resolved to an MA URI; the web player used to guess an unplayable
> one), a deduped device picker, real error states, and a web player that
> reconnects by itself; the app-wide provider now reports web-player state
> (heartbeat) so the dashboard no longer shows a closed app as playing; the
> Remote page sends real d-pad/power/mute commands to the TV's actual
> companion `remote.*` entity. The dashboard `ActiveMediaWidget` drives the
> in-app web player directly (through `context/webPlayerContext.ts`) instead of
> sending transport commands that only changed the server's record. Remote
> Music Assistant speakers (`ma:<id>`) now send play, transport, volume, mute
> and seek through `POST /api/media/ma-command` (gateway `_ma_rpc`), so the
> browser's Sendspin player only starts for "This device". Ledger rows
> below are marked. Phase 4 shipped (2026-10-22, `538315bc`): the global
> MiniPlayer, now-playing sheet with sleep timer, output picker, queue,
> keyboard shortcuts and the hermetic end-to-end suite. (At the time, phases 3
> and 5-9 were still planned; all but the Phase 8 device checklist and the
> Phase 9 release have since shipped.)

---

## HOW TO USE THIS DOCUMENT (read fully before touching code)

This is the plan for the redesign of the **Media** feature of Jarvis OS (repo root `SharedLLM/`) and the single source of truth for it. Work through it in order, without skipping phases or adding scope.

### Hard rules
1. **Temp files:** use `<repo>/.tmp/` for scratch files, screenshots, downloads, and logs, never `/tmp` or `/var/folders` (see CONTRIBUTING.md).
2. **One task = one commit.** Each task below has an ID (for example `P1-T3`). Commit message format: `fix(media): P1-T3 <short summary>` or `feat(media): ...`. Do not batch tasks.
3. **Tests before fixes (TDD for bugs).** For every bug ID (`BUG-xx`), first write a test that FAILS on current code, run it, and confirm it fails. Then fix the bug and confirm the test passes. Paste both run outputs into the commit body (just the summary lines).
4. **Gate after every task.** All of these must pass before you commit (see Section 9.1 for the exact commands):
   - UI: `npm run lint`, `npx tsc -b`, `npm test`
   - Backend: `pytest` for any service you touched
   If anything fails, fix it before moving on. Never mark a task done while it is red.
5. **Never delete an existing test to make things pass.** If an existing test encodes a behavior that this doc marks as a bug (for example `test_proxy_media_status_falls_back_to_first_user`), rewrite the test to assert the new correct behavior, and say so in the commit.
6. **Verify upstream APIs before coding against them.** Items marked **(VERIFY)** involve Music Assistant (MA), Audiobookshelf (ABS), or Home Assistant (HA) API shapes that were not confirmed against a live server. Before implementing, confirm the command or endpoint with the procedure in Section 10 and record the real request and response in `docs/MEDIA_UPSTREAM_API_NOTES.md`. If reality differs from this doc, reality wins. Write the difference down.
7. **Do not touch unrelated features** (Family/Talk, Geo, Chat, and so on). Never `git add -A`; stage files explicitly.
8. **Small files.** New components go in `services/ui/src/features/media/...` (layout in Section 6.2). No file over ~400 lines. `Media.tsx` (currently 2,311 lines) must end up as a thin route shell.
9. **If you are stuck for more than 3 attempts on the same failure, stop.** Write what you tried in `docs/PENDING_TASKS.md` (Media player) and move to the next independent task.

### Glossary

| Term | Meaning |
|---|---|
| MA | Music Assistant server (v2.10+). Its JSON-RPC WebSocket is reached through the gateway at `WS /api/ma-jsonrpc?token=` |
| ABS | Audiobookshelf server |
| HA | Home Assistant |
| Sendspin | The `@sendspin/sendspin-js` library, which streams MA audio into a browser `<audio>` element. Gateway proxy: `WS /api/sendspin?token=` |
| Web Player | This browser or Android app acting as an MA player (via Sendspin) |
| Remote player | Any speaker or TV: an HA `media_player.*` entity or an MA player (`ma:<player_id>`) |
| Gateway | `services/gateway/main.py` (FastAPI, port 8080 behind Caddy) |
| Execution | `services/execution/main.py` (runs HA/MA/ABS calls) |

---

## 1. CONTEXT: why this work exists

Media is one of the most-used surfaces in Jarvis OS on both desktop and the Android (Capacitor) app. Today it is **functional but fragile and visually plain**:
- **Playback stops when you leave the Media page.** The web player is created inside the page and torn down on unmount.
- There is **no mini-player, no queue, no shuffle/repeat, no artist/album pages, no artwork in lists, no lock-screen scrubber, and no reliable Android background audio.**
- `Media.tsx` has one 2,311-line component. The play logic is copy-pasted 3× (web / MA / HA) × 4 (track / playlist / audiobook / local).
- The backend has **critical security holes**: a client-supplied identity is trusted, there is SSRF in the image proxy, and tokens show up in logs. Several ABS features are silently broken because of wrong API paths and wrong credential keys.
- Tests mostly run against a live LAN server with sleeps and conditional skips, so they don't really prove anything.

**Goal:** an award-caliber listening experience that works identically on phone, tablet, desktop, and the Android APK. Every change must be proven by automated tests plus the manual device checklist in Section 9.4.

---

## 2. ARCHITECTURE BEFORE THE OVERHAUL (Sept 2026 snapshot; the backend parts are superseded, see `docs/MEDIA_PLAYER.md`)

```
Browser / Capacitor WebView
 └─ pages/Media.tsx (2311 lines; all state in useState)
     ├─ useMAWebPlayer()  lib/maWebPlayer.ts (1127 lines)
     │    ├─ WS /api/sendspin?token=...      -> gateway -> MA sendspin (audio)
     │    └─ WS /api/ma-jsonrpc?token=...    -> gateway -> MA JSON-RPC (dumb pipe, any command)
     ├─ poll every 3s: POST /execute/media/status -> gateway -> execution -> HA /api/states (full read, no cache)
     ├─ every 5s while playing: POST /execute/media/state/sync (web player state -> SQLite)
     ├─ react-query: /api/media/music-assistant/{playlists,recent,search}, /api/media/audiobookshelf/{libraries,library/{id},search,last-played}
     ├─ GET /api/media/detail?uri=, POST /api/media/favorite
     └─ <img src="/api/media/imageproxy?path=...&token=...">
 └─ components/widgets/ActiveMediaWidget.tsx (dashboard; separate 5s poll, duplicate logic)
 └─ components/LocalAudioPlayer.tsx (dead code, only imported by a test; since deleted)
 └─ lib/webPlayer.ts (multi-tab coordination: effectively inert; since deleted)
Android: MainActivity.java (WebView autoplay allowed), widgets/MediaWidget.java (native widget; parses wrong fields)
         Manifest declares FOREGROUND_SERVICE_MEDIA_PLAYBACK but NO service exists.
```

Routing: `App.tsx:122` renders `<ProtectedRoute><Media/></ProtectedRoute>`. **Each route builds its own shell** (`App.tsx:35-69`), so the whole layout remounts on every navigation.

Design tokens: `src/index.css:17-55` (`--site-*`, `--color-surface-*`, `--radius-*`), theme engine `src/themes/siteTheme.ts`, and utility classes `.glass-panel`, `.glass-card`, `.glass-input`, `.glass-button`, `.skeleton`. Media currently hard-codes `cyan/purple/pink/amber` Tailwind colors, which **ignore the active theme**. `tailwind.config.js` is a v3 file that Tailwind v4 ignores (no `@config` in `index.css`).

---

## 3. AUDIT FINDINGS: the bug ledger

Every row must be fixed **and** get a regression test (Rule 3). Severity: **P0** = security / data integrity, **P1** = user-visible broken behavior, **P2** = quality / perf / a11y.

### 3.1-3.2 Backend (Phases 1-2): done

BUG-01 ... BUG-33 are fixed with regression tests (see `git log --grep BUG-`).
One part remains open:

- **BUG-31 (partial)**: `/execute/media/status` still reads all of HA's
  `/api/states` on every poll; it should consult the gateway's media event
  hub snapshot (`services/gateway/media_events.py`) instead.

### 3.3 Frontend: bugs (Phase 3)
Paths are relative to `services/ui/src/`.

| ID | Sev | Where | Problem | Fix / required test |
|---|---|---|---|---|
| BUG-40 | P1 | page lifecycle | **Fixed 2026-10-15** (`dd9e8df2`): the MA web player lives in `context/MediaPlayerContext.tsx` above the router; Media replays its state on return | Done (`538315bc`): the global mini player ships and `e2e/media/persistence.spec.ts` proves play -> navigate -> still playing with the mini player and a single Sendspin connection (18 passed / 2 skipped on desktop + Pixel; iPhone/WebKit not run locally) |
| BUG-41 | P1 | `Media.tsx:288-293` `formatTime` | No hours: a 10h audiobook shows `605:12` | Shared `formatDuration()` -> `H:MM:SS` when ≥1h. Unit test: 0, 59, 3600, 36012, NaN |
| BUG-42 | P1 | `Media.tsx:705-738,814,852,877,949` | **Fixed 2026-10-15**: explorer rows await the play and show their own spinner. Explorer spinner can never show: async calls are not awaited (the `finally` clears immediately) and the keys never match (`ma-${uri}` vs `uri`) | Await the promise; one `itemKey()` helper. Component test: click -> spinner visible until the promise resolves |
| BUG-43 | P1 | `Media.tsx:992-993` | **Fixed 2026-10-15** (play) **and 2026-10-24** (episodes): a podcast opens to its episode list in Browse media (search or a podcast library), newest first with date, length and played state; `GET /api/media/podcast-episodes` (`ma_library.list_podcast_episodes`, MA's `music/podcasts/podcast_episodes`) returns each episode's MA provider URI, which plays like any other. ABS **podcast** passed as `'playlist'` -> plays a raw podcast id via MA (broken) | Podcasts open the Podcast detail view (episode list); play an episode. Component test |
| BUG-44 | P1 | `Media.tsx:1428` | **Fixed 2026-10-15**: labels come from `friendly_name` via `formatDeviceLabel`. `availablePlayers.find(...)?.name`, but `MediaStatus` has `friendly_name`, not `name` | Use `friendly_name`. Unit test on the label selector |
| BUG-45 | P1 | `Media.tsx:1329-1334` | **Fixed 2026-10-15**: a new track (position jump ≥ 3 s, or a new `media_content_id`) resets the clock. Remote position ignores `pos===0` while playing, so a new track keeps counting from the old position | Reset when `media_content_id` or title changes. Extrapolate with `media_position_updated_at` (backend adds this field, Section 7.1). Unit test |
| BUG-46 | P1 | `maWebPlayer.ts:402,492,568-590` | **Fixed 2026-10-15**: one shared connection promise; `play()` awaits it. connect/play race -> "JSON-RPC WebSocket not connected" | `connect()` returns a single shared promise; `play()` awaits it. Unit test with fake sockets |
| BUG-47 | P1 | `maWebPlayer.ts:509-513,613` | **Fixed 2026-10-15**: volume read from a ref on (re)connect. Stale closure resets volume to 70 on reconnect | Read from a ref/store. Unit test |
| BUG-48 | P1 | `maWebPlayer.ts:372-374` | **Fixed 2026-10-24**: a timed-out call removes its listener (2026-10-15), and calls still waiting when the connection closes are rejected at once (`pendingRpcRef`, `maWebPlayer.rpc.test.ts`). JSON-RPC timeout leaks listeners; pending calls are never rejected on close | Pending map keyed by `message_id`; reject all on close. Unit test |
| BUG-49 | P1 | `maWebPlayer.ts:437-440,498-504,602-612,1019-1027` | **Fixed 2026-10-15**: one teardown closes both sockets and removes the `<audio>` element. `<audio>` element leaked on every retry/disconnect; Sendspin WS left open on failure | Exactly one audio element, owned by the engine. Unit test: 3 connect/disconnect cycles -> 1 `<audio>` in the DOM |
| BUG-50 | P1 | `maWebPlayer.ts:521-561` | **Fixed 2026-10-15**: backoff reconnect drives `CONNECTING/CONNECTED/RECONNECTING/FAILED` (`services/ui/src/test/maWebPlayer.test.ts`). No auto-reconnect; `connectionState` only ever becomes CONNECTED | Exponential backoff reconnect (1s, 2s, 4s ... max 30s, with jitter) that drives `CONNECTING/CONNECTED/RECONNECTING/FAILED`. Unit test with fake timers |
| BUG-51 | P1 | `maWebPlayer.ts:285-288,313-314,291` | Previous track's art/title sticks; favorite never applied (`null` vs `undefined`) | Replace metadata wholesale on a track change. Unit tests on the event reducer |
| BUG-52 | P1 | `maWebPlayer.ts:262,268` | Player-id filter uses `includes` both ways | Strict equality. Unit test |
| BUG-53 | P1 | `maWebPlayer.ts:726,744,762,787,804` | Transport sends with `expectResult=false` -> MA errors are swallowed | Await results; surface a toast. Unit test |
| BUG-54 | P1 | `ActiveMediaWidget.tsx:129-145,246-252,55-58` | **Partly fixed 2026-10-15**: seek and volume drags are debounced (200 ms, only the settled value is sent), a zero position from a new track is applied, and when the active player is this app's web player the widget drives it directly through `useOptionalWebPlayer()` (`context/webPlayerContext.ts`); the widget is not yet on a shared store or `<Scrubber>`. Seek fires a request on every pointermove; volume on every step; position never resets | Widget uses the shared store and `<Scrubber>`/`<VolumeSlider>` (commit on release, debounce 150ms) |
| BUG-55 | P1 | `android/.../widgets/MediaWidget.java:39-61` | **Fixed** (P8-T3, 2026-10-24): `MediaStatus.java` parses `detail.active`, and reads fields with `EntityNames.text` instead of `optString`, which on a phone turned the handler's JSON nulls into the word "null" (an idle chosen speaker showed "null"). `MediaStatusTest` (10 JVM tests) covers both with an Android-like `optString` stand-in. Parses `detail.player`, but the API returns `detail.active` | Parse `detail.active`. Manual device check + a JUnit test if the Android test harness exists (it probably doesn't, so use the manual checklist) |
| BUG-56 | P1 | `maWebPlayer.ts:116-127,1062-1098` | Lock-screen artwork uses the raw MA path (broken); no `setPositionState`/seek/stop handlers; stale session after unmount | Full MediaSession (Section 6.7). Unit test with a mocked `navigator.mediaSession` |
| BUG-57 | P2 | `Media.tsx:1151-1163` | **Fixed**: the web player connects on first play only. Web player auto-connects on every page visit (it registers an MA player speculatively) | Connect lazily: first time the Web Player is chosen as output, or when restoring a session that was playing |
| BUG-58 | P2 | `Media.tsx:1839` | **Fixed 2026-10-15**: the local mirror state was removed; the page reads the shared player. Side effect inside a state updater (`setLocalVolume(prev => { setLocalIsPlaying(true) ... })`) | Removed by the store rewrite |
| BUG-59 | P2 | `Media.tsx:2237-2239,2278` | **Fixed 2026-10-15**: per-row pending key. Every card shows a spinner whenever *anything* loads; `isDisabled` always false | Per-item pending state from the store's `pendingAction` |
| BUG-60 | P2 | `Media.tsx:2250-2255` | **Fixed 2026-10-15**: error state with Try again. Playlists "Refresh" shows a spinning icon when *not* loading | Proper error state with a Retry button |
| BUG-61 | P2 | `Media.tsx:749-751` modal; `components/ui/Modal.tsx` | **Partly fixed 2026-10-15**: `role=dialog`, Esc, `dvh`, safe-area; no focus trap or scroll lock yet. No `role=dialog`, no Esc, no focus trap, no scroll lock; `92vh` breaks under the mobile URL bar | New `<Sheet>` primitive (Section 6.4) using `dvh` |
| BUG-62 | P2 | `Media.tsx:681-687` | Search fires per keystroke with `retry: 2` | Use the existing `hooks/useDebounce.ts` (250ms), `retry: 1`, `placeholderData: keepPreviousData` |
| BUG-63 | P2 | `Media.tsx:689,1393` | The same query key `['ma-playlists']` with different options | Central query-key factory + options (Section 6.3) |
| BUG-64 | P2 | `Media.tsx:300`, `maWebPlayer.ts:99,111` | **`<img>` half fixed 2026-10-24**: cover art uses `?mt=&user=` and media routes refuse `?token=` (Section 7.4). The WS half (Sendspin, MA JSON-RPC) still sends the API key. API token in `<img>` and WS URLs | Signed short-lived media token (Section 7.4) for img/stream; WS auth via the first message or `Sec-WebSocket-Protocol` (Section 7.4) |
| BUG-65 | P2 | device list | **Fixed 2026-10-15**: MA players with an HA entity (`ma_player_id`) and our own web player are listed once. The same speaker appears twice (HA entity from the MA integration + `ma:` player) | Dedupe by the MA player id <-> HA entity mapping (`services/shared/ma_player.py`). Unit test |
| BUG-66 | P2 | `lib/webPlayer.ts` (deleted) | **Fixed 2026-10-15**: `lib/webPlayer.ts` deleted (multi-tab lock not reimplemented: last tab to connect wins). Multi-tab coordination is dead code; `destroy()` permanently nulls the BroadcastChannel handler | Rewrite as `features/media/engine/tabLock.ts` (Section 6.6) |
| BUG-67 | P2 | `main.tsx:43` | `CapacitorApp.removeAllListeners()` removes everyone's listeners | Keep handles; remove only its own |
| BUG-68 | P2 | `ActiveMediaWidget.tsx`, `LocalAudioPlayer.tsx`, `Modal.tsx` | **Partly fixed 2026-10-15**: `LocalAudioPlayer.tsx` (unused) deleted; Media and Remote meet 44 px; `ActiveMediaWidget` not reviewed here. Missing aria-labels, keyboard support, and touch targets under 44px | Covered by the new components + axe tests |
| BUG-69 | P2 | Hard-coded `cyan/purple/pink/amber` classes | Media ignores the active theme | Use `var(--site-*)` tokens + dynamic artwork accent (Section 6.5) |
| BUG-70 | P2 | `maWebPlayer.ts` (256, 471, ...) and `Media.tsx` | **Mostly fixed 2026-10-15**: hot-path `console.log`s removed from `maWebPlayer.ts` and `Media.tsx`. Dozens of `console.log` calls on hot paths | A `mediaLog` helper gated by `localStorage['jarvis_debug_media']==='1'` |
| BUG-71 | P2 | `vite.config.ts:40-46` | **Fixed**: `src/ma-stream-test.ts` and `e2e/ma-stream.spec.ts` are gone and `vite.config.ts` has no `ma-stream-test` entry. The `ma-stream-test` debug harness ships in the production build | Remove it from `rollupOptions.input`; delete `src/ma-stream-test.ts` and `e2e/ma-stream.spec.ts` once the new tests cover streaming |
| BUG-72 | P2 | `services/ui/debug-media*.mjs` (deleted) | **Fixed 2026-10-15**: `debug-media.mjs` and `debug-media-console.mjs` deleted. Hard-coded LAN IP + credentials; write to `/tmp` | Delete them |
| BUG-73 | P1 | `e2e/web-player-sendspin.spec.ts:15-36` | **Fixed**: missing `UI_URL`/`TEST_USER`/`TEST_PASS` now `test.skip` inside the suite. Throws at module load when env vars are missing, which breaks collection of the **whole** Playwright suite | Replace with `test.skip(!process.env.X, ...)` inside `describe`; move it to the `@live` project (Section 9.3) |
| BUG-74 | P1 | `maWebPlayer.ts` `openConnection` | **Fixed 2026-10-24**: playing on this phone right after the player connects failed with Music Assistant's "The player is not available": MA lists a new Sendspin player about 2 s after the handshake and the play went out 100 ms in. Since 5152f317 (remote speakers go through the gateway) nothing connects the phone's player early, so every first play hit it. A new connection now waits (up to 8 s) for `players/get` to report the player available | Done; `maWebPlayer.test.ts` "waits for MA to list the new player" |
| BUG-75 | P1 | `handlers/media.py` `handle_media_transport` | **Fixed 2026-10-24**: Next/Previous on a Cast TV playing Music Assistant (Master Bedroom TV) answered 400 Bad Request: the Cast entity cannot skip, its MA twin (`..._2`) holds the queue. Queue commands (play, pause, stop, next, previous, seek, shuffle, repeat) go to the MA twin while MA drives the device or when the device cannot do them; volume and remote buttons stay on the device | Done; `test_media_transport_routing.py` |
| BUG-76 | P1 | `handlers/media.py` `play_music`, `handlers/roku.py` | **Fixed 2026-10-24**: a playlist (any MA item) picked for a Samsung TV was handed to the TV as an audio URL instead of filling its MA queue, and Roku searched MA for the URI text as if it were a name. An MA item now always goes to the speaker's MA queue with the requested enqueue; queueing on a Roku no longer relaunches its channel | Done; `test_media_ma_item_queue.py` |
| BUG-77 | P1 | Media page, `MediaExplorer.tsx` | **Fixed 2026-10-24**: there was no way to queue anything. Browse rows have Play next and Add to queue, filling the selected device's queue: this phone's own queue, an MA speaker's, or a Home Assistant speaker's MA queue | Done; `MediaQueueTargets.test.tsx` |
| BUG-78 | P2 | `maWebPlayer.ts` `clientName` | **Fixed 2026-10-24**: a stored profile could become the player's name, so MA and HA listed a player named after a whole user record (URLs and emails). Only a short plain name is used now. The stale MA player `{"id":1,...}'s Web Player (Desktop)` and its HA entity still need removing by hand in Music Assistant | Code done; remove the stale player in MA -> Settings -> Players |
| BUG-79 | P1 | `OutputSheet.tsx` grouping | **Fixed 2026-10-24**: a group led by this device (the web player synced with Office TV) was invisible to the output picker, which never treated the web player as a leader, so the speaker could not be removed; and any MA speaker was offered for grouping, though MA only keeps players it lists in `can_group_with` in sync. The leader is now whichever player MA reports as synced with others (this device included), else this device when it has something loaded, else a playing speaker. Only `can_group_with` players get "Group with ..."; the leader shows its members, each with Remove, plus Ungroup all and one group volume. Add and remove use `players/cmd/set_members`, volume `players/cmd/group_volume` (both verified against MA 2.10.7's `/api-docs/commands.json` and allowlisted; the player scope checks `player_ids_to_add`/`player_ids_to_remove`, and MA's Home Assistant players are checked as their own entity) | Done; `OutputSheet.test.tsx`, `output.spec.ts`, `test_ma_player_scope.py` |

### 3.4 UI/UX issue ledger (every item must be resolved; none is optional)
These are the design and usability problems in the current UI: `pages/Media.tsx`, `ActiveMediaWidget.tsx`, and the explorer modal. "Resolved by" points to the section or task that fixes it. "Verify" is how you prove it. **P6-T5** (below) is a dedicated pass that walks this whole table.

| ID | Current problem (where) | Resolved by | Verify |
|---|---|---|---|
| UX-01 | The device selector is the first thing on the page and dominates it. It's a horizontal pill strip titled "Select Device" (Media.tsx:120-221) | Output chip in the header + Output sheet (Section 4.2) | Visual baseline; E2E output.spec |
| UX-02 | The Web Player tile always shows a **green "online" dot**, even when disconnected or failed (Media.tsx:141) | Output rows show the real `connection.web` state (connecting/connected/reconnecting/failed) | Component test for each state |
| UX-03 | Jargon for users: "Browser / Android App", "(HA/MA Device)", "Connected to MA", "Music Assistant" as a tab name, "Identity service" (Media.tsx:144,174,542,568,770,2206) | Copy rules (Section 3.5): plain language only ("This device", "Kitchen Speaker", "Music", "Audiobooks") | `grep -rn "HA/MA\|Identity service\|Music Assistant" src/features/media` finds only settings links |
| UX-04 | Broken copy: "Web Player Connection Failed" was followed by a dangling dash (Media.tsx:544) | StateViews error copy + Retry button | Component test |
| UX-05 | A "Select a device above to enable playback" warning shows even though the Web Player is a valid default (Media.tsx:557-563) | There is always an active output (defaults to this device), so the message is removed | Component test: no warning on first load |
| UX-06 | The empty state shows a big **Play icon that isn't a button** ("No Active Playback"). It looks clickable and does nothing (Media.tsx:399-403,431) | Nothing loaded -> no mini-player. Listen Now shelves are the call to action | Visual baseline |
| UX-07 | Cover art is tiny (64-80px) with no hero moment (Media.tsx:393) | Now Playing sheet with large art + blurred backdrop (Section 4.2) | Visual baseline |
| UX-08 | Mobile layout stacks art -> text -> transport -> volume with borders between them; controls are not thumb-reachable | Mini-player (bottom) + Now Playing with controls in the lower third (Section 4.2) | Mobile visual baseline |
| UX-09 | A red **Stop** square sits next to Next. It looks destructive, is rarely needed, and is easy to mis-tap (Media.tsx:453-458) | Stop moves to the Now Playing "..." menu; mini-player has only play/pause + next | Component test |
| UX-10 | The volume readout shows "M" when muted, in monospace (Media.tsx:473) | `VolumeSlider`: icon state + `aria-valuetext`; no cryptic letters | Component test |
| UX-11 | The desktop scrubber thumb is invisible until hover. Keyboard seek uses a stale `currentTime` and 5s steps with no Shift modifier (Media.tsx:492-516) | Radix `Scrubber`: visible thumb on focus/hover, time bubble while dragging, <-/-> 5s, Shift 30s | Component test + shortcuts.spec |
| UX-12 | A "LIVE" badge shows whenever duration ≤ 0, including while a normal track is still loading (Media.tsx:526-535) | `isLive` comes from the item kind (radio/stream), not from duration; loading shows a skeleton scrubber | Reducer test |
| UX-13 | No shuffle, repeat, queue view, play-next, or add-to-queue anywhere | Section 4.2 Now Playing, Queue sheet, ItemContextMenu | queue.spec, journeys 4/5 |
| UX-14 | "Jump Back In" shows **only 3** items, icon-only (no artwork). Its Refresh button shows only *while loading* (Media.tsx:2194-2201,1463) | "Continue listening" + "Recently played" shelves with artwork and See all | Component tests |
| UX-15 | Playlists and all lists are text rows with a generic icon and no artwork (Media.tsx:616-636) | `MediaCard` / `TrackRow` with `Artwork` | Visual baseline |
| UX-16 | Setup hints are jargon with **no link** to where to fix it (Media.tsx:2206,2260) | Empty state CTA button -> `/settings` identity section (confirm the route in `App.tsx`) | Component test clicks the CTA |
| UX-17 | "Browse All Media" hides the real library behind a modal that duplicates the home page | Real routes: Library, Search, and detail pages (Section 4.1); modal removed | E2E journeys 3/4 |
| UX-18 | You can't browse by artist or album; the ABS library is capped at 50 with no paging (Media.tsx:667) | Library tabs + infinite scroll + detail pages | LibraryPage tests |
| UX-19 | Search result count reads "(0)" while loading (Media.tsx:803,967) | Skeleton rows while loading; no count until results | Component test |
| UX-20 | Author results are **disabled** when no device is picked, although tapping one only runs a search (Media.tsx:1007) | Author opens a search/author view; it's never disabled | Component test |
| UX-21 | Errors show as a red text banner at the top with raw technical messages, mixed with toasts (Media.tsx:2124-2129) | One pattern: inline `ErrorRetry` for data, `toast.error` for failed actions, both with human copy naming the service | Component tests; grep that there's no top banner |
| UX-22 | Playing an item from the explorer gives **no feedback**: the modal stays open, no spinner (BUG-42), no confirmation | Tapping an item shows pending on that item, then the mini-player updates, with a polite live-region announcement | Journey 1 |
| UX-23 | Items are disabled with **no explanation** when there's no target (Media.tsx:812,852,875) | Never disabled; there's always an output | Component test |
| UX-24 | Play affordances are **hover-only** (`opacity-0 group-hover:opacity-100`), so they're invisible on touch (Media.tsx:612,634,824...) | The whole card is the play target; a visible play button overlay on the art for touch (`@media (hover: none)`) | Mobile visual baseline |
| UX-25 | Weak hierarchy: a plain `h1 Media`, uppercase 10-12px section labels everywhere | Typography scale (Section 6.5): page title, shelf titles 18-20px semibold, sentence case | Visual baseline |
| UX-26 | Emoji in the UI ("🎧 Browser Audio") (Media.tsx:125) | Removed; lucide icons only | grep for emoji in `features/media` |
| UX-27 | A constant `animate-pulse` on the Web Player tile and banners distracts and ignores reduced-motion (Media.tsx:138,540) | Motion only on state change; honor reduced motion (Section 4.4) | Reduced-motion E2E |
| UX-28 | The same Music icon is used for tracks, albums, artists, and playlists; type is only a tiny pill | Artwork + kind-specific fallback icons + round art for artists | Visual baseline |
| UX-29 | **Contrast failures:** `text-slate-500/600` at 10px on near-black (Media.tsx:125,144,520, etc.) | Minimum 12px text; muted text uses `--site-text-muted`, checked ≥4.5:1 | axe color-contrast rule (not disabled) |
| UX-30 | Choosing a device only changes which device the controls drive. It doesn't move the music, and nothing says so | Output sheet offers "Play here" (transfer) vs "Control" for a busy device, with clear labels | output.spec |
| UX-31 | The heart shows only while playing and is hard-coded red (off-theme) (Media.tsx:417-427) | Heart on the mini-player, Now Playing, rows, and context menu; uses `--media-accent` | Component tests |
| UX-32 | The dashboard `ActiveMediaWidget` looks and behaves differently from the page (pink gradients, no labels) | P5-T9 rebuild on shared components | Visual baseline for the widget |
| UX-33 | Spinners instead of skeletons cause layout shift; no pull-to-refresh on mobile | `.skeleton` tiles at the exact card size; pull-to-refresh on Listen Now (mobile only; invalidates `mediaKeys.all`) | E2E `slow` scenario: no CLS (via a `PerformanceObserver` 'layout-shift' total < 0.05) |
| UX-34 | The mobile modal can't be swiped to close; `92vh` gets hidden under the browser bars | vaul Sheet with drag-to-dismiss, `dvh` units | E2E mobile |
| UX-35 | Desktop wastes space: a single `max-w-4xl` column | Responsive grid: shelves widen to 6 columns, desktop dock player, and at ≥1440px an optional right-side queue panel that stays open | Desktop visual baseline |
| UX-36 | Unknown times render as "0:00" | Render "--:--" when unknown | format test |
| UX-37 | Device chips don't show **what each device is playing**, only an online dot | "Playing in your home" strip + Output rows show the current title | Journey 2 |
| UX-38 | The remote volume slider snaps back because of the poll, and fires a request per step | Optimistic volume, 150ms debounce, 1.5s grace (Section 6.3) | Store tests |
| UX-39 | `heavy` haptics on every play feel harsh | Haptics map (Section 4.4) | Unit test on the haptic calls |
| UX-40 | A first-run user with nothing configured sees three empty sections stacked | A single onboarding empty state for Listen Now: "Connect your music" with the CTA | Component test (`empty-library` + not-configured scenario) |
| UX-41 | Remote playback UI lags up to 3s behind real state after an action | Optimistic state + event stream (≤1s) | Journey 2/6 timing assertion (`expect.poll` within 1500ms) |
| UX-42 | The explorer resets its tab and search every time it closes, so context is lost | Routes preserve state; search query in the URL (`?q=`) | E2E back/forward keeps the query |
| UX-43 | The ABS header shows "Loading..." forever when `status` is missing (Media.tsx:936) | StateViews driven by query state, not payload fields | Component test |
| UX-44 | Audiobook lists have no cover, duration, or progress | `MediaCard` with `ProgressRing` + "2h 13m left" | Component test |
| UX-45 | **"Reconnecting..." toast spam**: status polling goes through the axios retry interceptor with toasts (api.ts:242-296) | Background requests (polling, the event-stream fallback, heartbeats) pass an axios config flag `silent: true` that skips the retry toast. Show the single offline banner (Section 4.5) instead | Vitest on the interceptor; E2E `offline` sees 0 toasts |
| UX-46 | Failures are labelled "Jarvis server" because `describeFailedTarget` doesn't know `/execute/media/*` (api.ts:230) | Add media prefixes -> "Media service" | Unit test |
| UX-47 | BottomNav already has 7-8 cramped items. The mini-player must not make the bottom of the screen claustrophobic | Mini-player floats with an 8px gap and rounded corners, auto-hides on scroll down in long lists and reappears on scroll up, and never overlaps the FAB/toasts (z-scale Section 6.4) | Mobile visual baseline + scroll E2E |
| UX-48 | Landscape phones and tablets are not considered | Now Playing switches to a two-column layout (art left, controls right) when `aspect-ratio > 1` and height < 500px | Visual baseline at 844×390 |
| UX-49 | No visible focus styles on custom buttons | Global `:focus-visible` ring using `--site-accent-focus` in `features/media` | Keyboard E2E + visual |
| UX-50 | Inconsistent naming ("Jump Back In", "Browse All Media", "Select Device", "Explorer") | Copy table (Section 3.5) | grep |
| UX-51 | No "resume where I left off" after an app restart; the page forgets the last output and item | Persisted slice (Section 6.3) -> mini-player restores in a paused state with the last item | E2E reload |
| UX-52 | The web player's album name is never shown (`displayAlbum` is undefined for web; Media.tsx:305) | Store `item.album` for every output | Reducer test |
| UX-53 | Favorite, seek, volume, and mute failures on remote players are silently ignored (`catch { /* ignore */ }`, Media.tsx:2076,2080,2094,2098) | Rollback + toast (Section 6.3 rules) | Store tests with a failing adapter |

### 3.5 Copy guide (UX-03/50)

| Old | New |
|---|---|
| Select Device / Web Player / Browser Audio | **Playing on** - **This device** |
| HA/MA Device, Music Assistant (tab) | *(room/device name)* - **Music** |
| Jump Back In | **Continue listening** / **Recently played** |
| Browse All Media | **Library** |
| No Active Playback | *(no mini-player; Listen Now is the call to action)* |
| Requires ... Identity service | **Connect your music services** -> [Open settings] |
| Web Player Connection Failed (with a trailing dash) | **Couldn't connect this device.** [Try again] |
| Failed to load playlists. Check your server connection. | **Couldn't load playlists from your music server.** [Retry] |

Sentence case everywhere. No emoji. No product or protocol names in primary UI (settings screens may use them).

---

## 4. PRODUCT VISION: what "award-winning" means here

### Principles

1. **Music never stops because of the UI.** Navigation, rotation, backgrounding, and reconnects are invisible.
2. **One tap to sound.** From opening the app to audio in ≤ 2 taps (Home -> a "Jump back in" card).
3. **The room is the interface.** You always know *where* audio is playing and can move it anywhere (like Spotify Connect / AirPlay).
4. **Artwork-first, calm chrome.** Big art, dynamic color, glass surfaces, generous spacing, no walls of pills.
5. **Instant feedback.** Every control reacts in <100ms (optimistic), reconciles with the server, and rolls back with a toast on failure.
6. **Accessible by default.** WCAG 2.2 AA, full keyboard, screen-reader labels, reduced-motion support, 44×44px targets.

### 4.1 Information architecture (routes)

| Route | Screen |
|---|---|
| `/media` | **Listen Now** (home) |
| `/media/search?q=` | Unified search |
| `/media/library/:tab` | Library; `tab` ∈ `playlists \| artists \| albums \| tracks \| audiobooks \| podcasts \| radio \| favorites` |
| `/media/album/:provider/:id` | Album detail |
| `/media/artist/:provider/:id` | Artist detail |
| `/media/playlist/:provider/:id` | Playlist detail |
| `/media/book/:id` | Audiobook detail (chapters, progress, resume) |
| `/media/podcast/:id` | Podcast detail (episodes, per-episode progress) |
| (overlay, any route) | **Now Playing** full-screen sheet: open with `?np=1` so the Android back button closes it |
| (overlay, any route) | **Queue** sheet, **Output (device) picker** sheet |

All detail routes are deep-linkable, and the browser/Android back button works.

### 4.2 Screens: exact content
**Listen Now (`/media`)**, top to bottom:
1. Header row: title "Listen Now", search field (desktop inline; mobile icon that routes to `/media/search`), output chip showing the current output ("Kitchen Speaker ▾") that opens the Output picker.
2. **"Playing in your home"** strip: one card per player currently `playing`/`paused` (any room). Each card shows art, title, room name, and a tiny play/pause. Tap = make it the controlled player. Hidden when none.
3. **Continue listening**: horizontal shelf of audiobooks + podcast episodes in progress, each with a **progress ring** on the artwork and "2h 13m left".
4. **Recently played**: artwork grid (2 columns mobile, 4-6 desktop). Tap = play.
5. **Your playlists**: horizontal shelf.
6. **Favorites**: shelf (tracks/albums).
7. **Radio**: shelf (if MA has radio items).
Each shelf has a "See all" -> the matching Library tab. Loading = `.skeleton` tiles with the exact card dimensions (no layout shift). Error = inline card with a message + Retry. Empty = friendly illustration-free message + CTA ("Connect Music Assistant in Settings -> Identity").

#### Mini-player (global, every route, when anything is loaded)
- Mobile: floats **above BottomNav** (bottom offset = BottomNav height + safe area + 8px), height 64px, rounded `--radius-card`, glass with an artwork-tinted background. Content: 44px art, title/artist (marquee on overflow is **not** allowed; use truncation), play/pause, next. A 2px progress line along the bottom edge.
- Desktop (≥1024px): a full-width **bottom dock** (72px) inside the main column. Left: art + title + artist + heart. Center: prev / play / next + scrubber with times. Right: queue button, output button, volume slider.
- Gestures (mobile): tap = open Now Playing; swipe up = open Now Playing; swipe left/right on the text = next/previous (with haptic `light`).
- Page content must get bottom padding so the mini-player never covers content.

#### Now Playing (full-screen sheet)
- Background: artwork blurred (`filter: blur(60px) saturate(1.4)`) + a dark scrim; the accent color is extracted from the art (Section 6.5).
- Large square art (max 420px desktop / `min(86vw, 52dvh)` mobile) with a shared-element transition from the mini-player art (framer-motion `layoutId="np-art"`).
- Title (large), artist (tap -> artist page), album (tap -> album page), heart.
- Scrubber (big hit area, a time bubble while dragging, commit on release). Elapsed / **remaining** (`-3:12`).
- Transport: shuffle, previous, **play/pause (72px)**, next, repeat (off/all/one). For audiobooks/podcasts, replace shuffle/repeat with **−15s / +30s** and show a **speed** button (0.75×, 1×, 1.25×, 1.5×, 1.75×, 2×) **(VERIFY MA supports playback speed for the target; if not, show speed only for the Web Player via `audio.playbackRate`)**.
- Bottom row: output chip (device name + icon), **sleep timer** (15/30/45/60 min, end of chapter/track), queue button, lyrics button (only if lyrics metadata exists **(VERIFY MA exposes lyrics)**).
- Volume slider (hidden on mobile native, where hardware keys control volume, but visible on mobile web).
- Audiobook: a chapter list button, and the current chapter name under the title.
- Swipe down / Esc / back button closes it.

**Queue sheet**: "Now playing" item, then "Up next" list with drag handles (reorder), swipe-left to remove (mobile) or ✕ (desktop), "Clear queue", "Play next" / "Add to queue" in item context menus everywhere. Virtualized if >100 items.

**Output picker sheet**: grouped sections: "This device" (Web Player), "Speakers", "TVs", "Groups". Each row: icon, name, room, state (playing title if busy), availability dot, per-row volume slider for the active/grouped ones, a **checkbox to add to group** (sync) for MA players **(VERIFY `players/cmd/group_many` / `players/cmd/ungroup`)**. A "Transfer" action moves the current queue to the chosen player **(VERIFY `player_queues/transfer`)**. Deduped (BUG-65). Unavailable players are shown dimmed with "Offline".

**Search (`/media/search`)**: autofocus input, debounced 250ms, results grouped **Top result** (big card), **Songs**, **Artists**, **Albums**, **Playlists**, **Audiobooks**, **Podcasts**, **Authors**, merging MA and ABS searches in parallel. A filter chip row limits to one type. Recent searches (last 10, localStorage with try/catch). Full keyboard: ^/v moves, Enter plays/opens. Desktop `⌘K`/`Ctrl+K` and `/` focus search from any media route.

**Album / Playlist / Artist**: hero with large art + dynamic gradient, "Play" and "Shuffle" buttons, track list (number, title, artists, duration, heart, "..." menu: Play next, Add to queue, Go to artist/album, Add to playlist **(VERIFY playlist add API)**). Artist: top tracks, albums grid, singles.

**Audiobook detail**: cover, title, author, narrator, series, duration, progress bar + "Resume at 3:12:44", chapters list (tap = play from chapter), "Mark finished" **(VERIFY ABS API)**, description.

**Podcast detail**: cover, episodes list (newest first) with per-episode progress and a played state, "Play latest".

### 4.3 Desktop keyboard shortcuts (when focus is not in a text input)
`Space` play/pause - `<-/->` seek −5/+5s (`Shift` = −30/+30) - `^/v` volume ±5 - `M` mute - `N` next - `P` previous - `S` shuffle - `R` repeat cycle - `Q` queue - `F` Now Playing - `/` search - `?` shortcut help dialog.

### 4.4 Motion and haptics
- framer-motion for sheets (spring `stiffness: 400, damping: 40`), the shared art transition, and list item enter (stagger 20ms, max 10 items).
- `prefers-reduced-motion: reduce` -> no spring or blur transitions (fade only), no marquee, no parallax.
- Haptics via the existing `hooks/useHaptics.ts`: `light` for transport/toggles, `medium` for output change, `heavy` never (it's too strong for frequent actions).

### 4.5 States that must exist for every data view
`loading` (skeleton), `empty` (message + CTA), `error` (message + Retry, with the service named: "Music Assistant is unreachable"), `offline` (a banner when `navigator.onLine === false` or the event stream is disconnected >5s), `partial` (MA works, ABS down: show MA shelves plus a small inline notice for ABS).

---

## 5. STACK CHANGES (dependencies)

Add, pinned to latest stable at implementation time (check with `npm view <pkg> version`):

| Package | Why |
|---|---|
| `@tanstack/react-virtual` | Virtualized queue, library, and track lists |
| `@dnd-kit/core`, `@dnd-kit/sortable` | Accessible drag-to-reorder for the queue (keyboard support built in) |
| `@radix-ui/react-dialog`, `@radix-ui/react-slider`, `@radix-ui/react-dropdown-menu` | Accessible sheet/dialog (focus trap, Esc, aria), sliders (keyboard, aria-valuetext), context menus. Style them with our tokens |
| `vaul` | Mobile bottom-sheet with drag-to-dismiss (built on Radix Dialog) |
| `colorthief` (or `fast-average-color`) | Artwork accent extraction (Section 6.5) |
| dev: `msw` | API mocking for vitest component tests |
| dev: `@axe-core/playwright` | Automated a11y checks in E2E |
| dev: `mock-socket` | Fake WebSocket for maWebPlayer/engine unit tests (or hand-roll a `FakeWebSocket` in `src/test/fakes/`) |

Backend (Python): no new framework. Use existing `aiohttp` and FastAPI `StreamingResponse` for SSE. If `aioresponses` is not already in `requirements-test.txt`, add it for HTTP mocking.

Android: a new native `MediaSessionPlugin` (Section 6.8). No third-party Capacitor media plugin, because compatibility with Capacitor 8 is unverified.

Do **not** add Redux, styled-components, or another router. Keep zustand + react-query + Tailwind v4.

---

## 6. FRONTEND TARGET ARCHITECTURE

### 6.1 Core idea
```
<App>
  <QueryClientProvider>
    <AuthProvider>
      <MediaEngineProvider>         <- NEW: mounted ONCE, above <Routes>, survives navigation
        <AppShell>                  <- NEW: single persistent shell (Sidebar/Header or MobileShell)
          <Routes/>                 <- pages render inside the shell
          <MiniPlayer/>             <- global
          <NowPlayingSheet/> <QueueSheet/> <OutputSheet/>   <- global overlays
        </AppShell>
      </MediaEngineProvider>
```
- **`useMediaStore` (zustand)** is the ONLY source of truth for playback state. Components read with selectors. No component keeps its own copy of position, volume, and so on.
- **PlayerAdapter interface.** One implementation per backend kind. The UI calls `store.actions.play(item)`, and the store routes to the adapter for the current output. This removes the 3× duplication in `Media.tsx`.
- **Events, not polling.** The store is fed by (a) Web Player events from Sendspin/JSON-RPC and (b) the new server **media event stream** (Section 7.2) for all remote players. Polling remains only as a fallback (every 10s, and only while the event stream is disconnected).

### 6.2 File layout (create exactly this)
```
services/ui/src/features/media/
  index.ts                         # public exports
  types.ts                         # MediaItem, Player, QueueItem, PlaybackState, RepeatMode, OutputKind...
  format.ts                        # formatDuration, formatRemaining, formatTimeAgo, normalizePlayedAt (moved from Media.tsx)
  log.ts                           # mediaLog (BUG-70)
  api/
    keys.ts                        # react-query key factory
    queries.ts                     # useRecent, usePlaylists, useSearch, useAlbum, useArtist, useBook, usePodcast, useFavorites, useContinueListening...
    client.ts                      # thin typed wrappers around services/api.ts media methods (move media methods here; api.ts re-exports for back-compat)
  store/
    mediaStore.ts                  # zustand store (6.3)
    selectors.ts
  engine/
    MediaEngineProvider.tsx        # mounts adapters, event stream, MediaSession, keyboard shortcuts, tab lock
    adapters/
      PlayerAdapter.ts             # interface
      webPlayerAdapter.ts          # wraps SendspinEngine
      maPlayerAdapter.ts           # MA JSON-RPC commands for ma:<id>
      haPlayerAdapter.ts           # POST /execute/media/* for media_player.* entities
    sendspinEngine.ts              # extracted, fixed core of lib/maWebPlayer.ts (non-React class)
    maRpc.ts                       # JSON-RPC client: pending map, timeouts, reconnect (BUG-46/48/50)
    eventStream.ts                 # SSE client for /api/media/events (7.2)
    mediaSession.ts                # navigator.mediaSession + native plugin bridge (6.7/6.8)
    tabLock.ts                     # BroadcastChannel single-tab audio ownership (BUG-66)
    shortcuts.ts                   # keyboard shortcuts (4.3)
    artworkColor.ts                # accent extraction + cache (6.5)
  components/
    Artwork.tsx                    # image with proxy URL, lazy, fallback gradient, sizes
    Scrubber.tsx                   # Radix slider; drag preview; commit on release; aria-valuetext "1 minute 12 seconds of 3 minutes"
    VolumeSlider.tsx
    TransportControls.tsx
    MiniPlayer.tsx
    NowPlayingSheet.tsx
    QueueSheet.tsx
    OutputSheet.tsx
    MediaCard.tsx                  # artwork tile (grid/shelf)
    TrackRow.tsx                   # list row with context menu
    Shelf.tsx                      # horizontal scroller with snap + "See all"
    ProgressRing.tsx
    SleepTimerMenu.tsx
    ItemContextMenu.tsx
    StateViews.tsx                 # Skeleton / Empty / ErrorRetry / Partial
  pages/
    ListenNowPage.tsx
    SearchPage.tsx
    LibraryPage.tsx
    AlbumPage.tsx  ArtistPage.tsx  PlaylistPage.tsx  BookPage.tsx  PodcastPage.tsx
  __tests__/                       # vitest unit + component tests (mirrors the structure)
services/ui/src/components/ui/Sheet.tsx     # generic vaul/Radix sheet, reused by Media and later other features
services/ui/src/components/layout/AppShell.tsx
```
`pages/Media.tsx` becomes: `export { default } from '../features/media/pages/MediaRoutes'`, which holds the nested `<Routes>` for Section 4.1.
Delete when replaced: `lib/maWebPlayer.ts` (after the engine takes over). Already gone: `components/LocalAudioPlayer.tsx`, `lib/webPlayer.ts`, `src/test/MediaPlayback.test.tsx`, `src/ma-stream-test.ts`.

### 6.3 Store contract (implement exactly; extend only if needed)
```ts
// features/media/types.ts
export type OutputKind = 'web' | 'ma' | 'ha';
export interface Output { id: string; kind: OutputKind; name: string; room?: string; icon: 'speaker'|'tv'|'web'|'group';
  available: boolean; state: PlaybackStatus; volume: number /*0-100*/; muted: boolean; groupMembers?: string[]; maPlayerId?: string; haEntityId?: string }
export type PlaybackStatus = 'idle' | 'loading' | 'playing' | 'paused' | 'buffering' | 'error';
export type RepeatMode = 'off' | 'all' | 'one';
export type MediaKind = 'track' | 'album' | 'artist' | 'playlist' | 'radio' | 'audiobook' | 'podcast' | 'episode';
export interface MediaItem { uri: string; kind: MediaKind; title: string; subtitle?: string; artists?: {name:string; uri?:string}[];
  album?: {name:string; uri?:string}; imageUrl?: string /*raw upstream path; Artwork builds proxy url*/; durationSec?: number;
  source: 'ma' | 'abs'; favorite?: boolean; progress?: number /*0-1*/; chapters?: {title:string; startSec:number}[] }
export interface QueueItem { queueItemId: string; item: MediaItem }
export interface NowPlaying { item: MediaItem | null; positionSec: number; positionUpdatedAt: number /*ms epoch*/; durationSec: number;
  status: PlaybackStatus; shuffle: boolean; repeat: RepeatMode; speed: number; isLive: boolean }

// features/media/store/mediaStore.ts
interface MediaState {
  outputs: Record<string, Output>;           // keyed by Output.id (web = 'web', ma = 'ma:<id>', ha = entity_id)
  activeOutputId: string | null;             // what the controls drive
  userPickedOutput: boolean;
  nowPlaying: Record<string, NowPlaying>;    // per output id
  queue: Record<string, QueueItem[]>;        // per output id (MA/web only)
  connection: { web: 'idle'|'connecting'|'connected'|'reconnecting'|'failed'; events: 'connecting'|'open'|'closed' };
  pending: Record<string, true>;             // per action key e.g. 'play:<uri>', 'transport:next'
  sleepTimer: { endsAt: number | null; mode: 'time'|'endOfItem'|null };
  ui: { nowPlayingOpen: boolean; queueOpen: boolean; outputOpen: boolean };
  actions: {
    selectOutput(id: string): Promise<void>;
    play(item: MediaItem, opts?: { option?: 'replace'|'next'|'add'; startSec?: number }): Promise<void>;
    togglePlay(): Promise<void>; next(): Promise<void>; previous(): Promise<void>;
    seek(sec: number): Promise<void>; skip(deltaSec: number): Promise<void>;
    setVolume(v: number): void /*debounced 150ms internally, optimistic*/; toggleMute(): Promise<void>;
    setShuffle(on: boolean): Promise<void>; cycleRepeat(): Promise<void>; setSpeed(x: number): Promise<void>;
    queueMove(queueItemId: string, toIndex: number): Promise<void>; queueRemove(queueItemId: string): Promise<void>; queueClear(): Promise<void>;
    transferTo(outputId: string): Promise<void>; setGroup(leaderId: string, memberIds: string[]): Promise<void>;
    toggleFavorite(item: MediaItem): Promise<void>; setSleepTimer(mins: number | 'endOfItem' | null): void;
    ingest(event: MediaEvent): void;          // reducer for server/web events (pure; unit-tested heavily)
  };
}
```
Rules:
- **Optimistic, then reconcile.** Every action sets the optimistic state + `pending[key]`, calls the adapter, then clears pending. On error it **rolls back** to a snapshot and shows `toast.error('<Service>: <message>')`.
- **Position** is never stored as a ticking number. Store `positionSec` + `positionUpdatedAt`. Components compute the live position with `useLivePosition(outputId)`, a hook using `requestAnimationFrame` throttled to 4Hz that re-renders **only** the scrubber/time, never the page (this fixes the whole-page 1s re-render).
- **Volume grace:** ignore incoming volume events for 1.5s after a local volume change (replaces the ad-hoc 4s refs).
- Persist (zustand `persist`, localStorage, wrapped in try/catch) **only**: `activeOutputId`, `userPickedOutput`, last web `nowPlaying.item` + position (for "resume where you left off" after an app restart), recent searches.

`PlayerAdapter`:
```ts
export interface PlayerAdapter {
  kind: OutputKind;
  play(outputId: string, item: MediaItem, opts): Promise<void>;
  pause(outputId: string): Promise<void>; resume(outputId: string): Promise<void>;
  next(outputId: string): Promise<void>; previous(outputId: string): Promise<void>;
  seek(outputId: string, sec: number): Promise<void>;
  setVolume(outputId: string, v: number): Promise<void>; setMute(outputId: string, m: boolean): Promise<void>;
  setShuffle?(outputId: string, on: boolean): Promise<void>; setRepeat?(outputId: string, m: RepeatMode): Promise<void>;
  setSpeed?(outputId: string, x: number): Promise<void>;
  getQueue?(outputId: string): Promise<QueueItem[]>; queueMove?(...): Promise<void>; queueRemove?(...): Promise<void>; queueClear?(...): Promise<void>;
  transfer?(fromId: string, toId: string): Promise<void>; group?(leaderId: string, memberIds: string[]): Promise<void>;
  capabilities(outputId: string): Capabilities;  // UI hides controls the output can't do
}
```
- `webPlayerAdapter`: wraps `SendspinEngine` + `maRpc` with `queue_id = webPlayerId`.
- `maPlayerAdapter`: `maRpc` commands (Section 7.3).
- `haPlayerAdapter`: `POST /execute/media/transport|play` and the new queue/shuffle/repeat commands (Section 7.1); `capabilities` come from HA `supported_features`.
- ABS items: on MA-backed outputs, play the MA ABS URI **(VERIFY the format: the current code uses both `audiobookshelf://<id>` in Media.tsx and `library://audiobookshelf/book/<id>` in maWebPlayer.ts:672-685; test both against MA, keep the one that works, and delete the other)**. Progress write-back is Section 7.5.

Query-key factory (`api/keys.ts`):
```ts
export const mediaKeys = {
  all: ['media'] as const,
  recent: () => [...mediaKeys.all, 'recent'] as const,
  playlists: () => [...mediaKeys.all, 'playlists'] as const,
  search: (q: string, type?: string) => [...mediaKeys.all, 'search', q, type ?? 'all'] as const,
  album: (p: string, id: string) => [...mediaKeys.all, 'album', p, id] as const,
  // artist, playlist, book, podcast, favorites, continue, library(tab, page)...
};
```
Defaults: `staleTime: 60_000`, `retry: 1`, `refetchOnWindowFocus: false`, `placeholderData: keepPreviousData` for search and paging.

### 6.4 Shell and overlays
- **P4-T1: `AppShell`.** Refactor `App.tsx` so a single `<AppShell>` wraps all protected routes via a layout route (`<Route element={<ProtectedLayout/>}>` + `<Outlet/>`). This stops the shell remounting per navigation (required for the mini-player to persist). Keep the `isMobile` logic from `MobileShell`/`ProtectedRoute` unchanged.
- Fix the double bottom padding: `MobileShell.tsx` pads `main` by 5.5rem, **and** `.safe-area-bottom` pads again. Define CSS vars `--bottom-nav-h: 64px` and `--mini-player-h: 64px` (0 when hidden). `main` gets `padding-bottom: calc(var(--bottom-nav-h) + var(--mini-player-h) + env(safe-area-inset-bottom) + 16px)`.
- z-index scale (add to `index.css`): `--z-nav: 40; --z-mini: 45; --z-sheet: 60; --z-toast: 70`. Today BottomNav and Modal are both `z-50`.
- `components/ui/Sheet.tsx`: vaul `Drawer` on <768px, Radix `Dialog` side/center panel on ≥768px. Required: `role=dialog`, `aria-modal`, labelled title, Esc closes, focus trap + restore, body scroll lock, heights in `dvh`. The Android back button closes the top sheet: listen to `@capacitor/app` `backButton` and keep a sheet stack in the store.

### 6.5 Visual design system for Media
- Use theme tokens only: `var(--site-accent)`, `--site-text`, `--site-text-muted`, `--site-card-bg`, `--color-surface-0/1/2`, `--radius-card`, `--radius-panel`, and the `.glass-*` classes. **No raw `cyan-*/purple-*/pink-*/amber-*` classes in `features/media`.** Enforce it with an ESLint `no-restricted-syntax` rule scoped to `src/features/media/**` that flags className strings matching `/\b(cyan|purple|pink|amber|fuchsia|violet)-\d{2,3}/`.
- **Dynamic accent:** `artworkColor.ts` loads the proxied artwork into an offscreen canvas (the image must be same-origin via the proxy, so there's no CORS taint), picks a vibrant color, and adjusts it to ≥4.5:1 contrast against the dark surface (tweak the HSL lightness until the contrast passes; write a `contrastRatio()` util and unit-test it). It sets `--media-accent` and `--media-accent-soft` on the Now Playing sheet and mini-player root. Cache by image URL (a Map, max 100). Fall back to `--site-accent`.
- Typography: keep Outfit. Title in Now Playing `clamp(1.5rem, 4vw, 2.25rem)` weight 700. Numbers/times use `font-variant-numeric: tabular-nums` (no monospace font for times).
- Artwork: square, `border-radius: var(--radius-card)`, `box-shadow: 0 30px 80px -20px color-mix(in oklab, var(--media-accent) 45%, transparent)`. Fallback = gradient from `--media-accent` to the surface, with a lucide icon for the kind.
- Touch targets: min 44×44px everywhere (the transport buttons in the mini-player too).
- Layout grid: shelves use CSS scroll-snap, `gap: 12px` on mobile and `16px` on desktop; card width `clamp(132px, 38vw, 184px)`.

### 6.6 Web Player engine (rewrite of `lib/maWebPlayer.ts`)
Plain TS classes, no React:
- `maRpc.ts`: `connect(): Promise<void>` returns one shared promise (BUG-46). `call(command, args, {timeoutMs=10000})` uses a pending `Map<message_id, {resolve, reject, timer}>` (BUG-48). On close, reject all pending calls. Auto-reconnect with backoff + jitter (BUG-50). `onEvent(cb)` delivers MA server events (`player_updated`, `queue_updated`, `queue_items_updated`, `queue_time_updated`) to the store's `ingest`. Filtering uses strict equality on `player_id`/`queue_id` (BUG-52).
- `sendspinEngine.ts`: owns **exactly one** `<audio>` element (BUG-49), created lazily and removed on `dispose()`. `unlockAudio()` is a single function (it replaces the 4 copies at maWebPlayer.ts:165-188, 657-670, 714-723, 818-827), called from the first user gesture handler installed by the provider. Keep the access to Sendspin private fields (`core.wsManager.ws`, `scheduler`) behind **one** adapter file `sendspinInternals.ts` with a comment and a unit test that fails if the shape changes after a library upgrade.
- `tabLock.ts`: the BroadcastChannel `jarvis-media`. When tab B starts web playback, it broadcasts `claim`; tab A pauses its web audio and shows "Playing in another tab" with a "Take over" button. Heartbeat every 2s; the lock expires after 6s. Unit-test it with a fake BroadcastChannel.
- The engine lives for the app lifetime. The page never calls `destroy` (BUG-40). The provider disposes only on logout.

### 6.7 MediaSession (web and Android WebView)
In `mediaSession.ts`, subscribed to the store:
- `metadata`: title, artist, album, `` `artwork: [96,192,256,512].map(s => ({src: proxiedArtworkUrl(img, s), sizes:`${s}x${s}`, type: 'image/jpeg'}))` ``. It must go through the proxy (BUG-56).
- `playbackState` mirrors the status.
- `setPositionState({duration, position, playbackRate})` on every position anchor change. Skip it for live streams.
- Handlers: `play`, `pause`, `stop`, `previoustrack`, `nexttrack`, `seekto`, `seekbackward` (15s), `seekforward` (30s). Wrap each `setActionHandler` in try/catch (not every browser supports every action).
- On logout or when nothing is loaded: `metadata = null`, `playbackState = 'none'`.

### 6.8 Android native: real background playback + lock-screen controls
Why: Android System WebView does not turn `navigator.mediaSession` into a system notification, and the manifest declares `FOREGROUND_SERVICE_MEDIA_PLAYBACK` without a service. This part carries risk, so do it last (Phase 8).
1. `android/app/src/main/java/com/jarvisos/app/media/MediaPlaybackService.java`: a foreground `Service` using `androidx.media:media` (`MediaSessionCompat` + `NotificationCompat.MediaStyle`), `foregroundServiceType="mediaPlayback"`. It holds a partial `WakeLock` and a `WifiLock` while playing.
2. `MediaSessionPlugin.java` (Capacitor `@CapacitorPlugin(name="MediaSession")`) with methods `update({title, artist, album, artworkUrl, durationMs, positionMs, playing, speed})` and `stop()`. Media button presses are sent to JS as `notifyListeners("action", {action})`. Register it in `MainActivity.java` next to the existing StepCounter/TokenBridge/ApkInstall plugins.
3. Manifest: `<service android:name=".media.MediaPlaybackService" android:exported="false" android:foregroundServiceType="mediaPlayback"/>` + `POST_NOTIFICATIONS` permission (Android 13+; request it at first playback).
4. `src/plugins/mediaSession.ts`: `registerPlugin('MediaSession')` with a web no-op fallback. `mediaSession.ts` (6.7) calls it when `Capacitor.isNativePlatform()`.
5. Artwork is loaded natively from the proxied URL with an `Authorization` header or signed token (Section 7.4).
6. Fix BUG-55 (`MediaWidget.java` parses `detail.active`) and BUG-67 in the same phase.

---

## 7. BACKEND TARGET ARCHITECTURE

### 7.1 Enrich player status (execution)
`handlers/media_status.py`: add to each player dict: `media_position_updated_at` (ISO, from the HA attribute), `media_content_id`, `shuffle`, `repeat`, `group_members`, `app_name`, `icon_kind` ('tv' if the device class is tv or the entity is a TV brand, else 'speaker'), and `ma_player_id` when it's an MA player (via `services/shared/ma_player.py`). Add schema fields in `execution/schemas.py`. Extend `MediaTransportRequest.command` Literal with `shuffle_set`, `repeat_set`, `join`, `unjoin` -> HA services `media_player.shuffle_set` / `repeat_set` / `join` / `unjoin`.

### 7.2 Real-time media event stream (NEW)
- **Endpoint:** `GET /api/media/events` (gateway), Server-Sent Events, auth via signed media token `?mt=` (Section 7.4) because EventSource can't set headers. Also accept an `Authorization` header for native clients.
- **Server:** one `MediaEventHub` per user (gateway module `services/gateway/media_events.py`):
  - Subscribes to **HA WebSocket** `subscribe_entities` filtered to `media_player.*` **(VERIFY the HA version supports `subscribe_entities`; if not, use `subscribe_events` with `event_type: state_changed` and filter)**.
  - Subscribes to **MA** events on a persistent `ma_ws_client` connection (fix the reconnect first, BUG-23): `player_updated`, `queue_updated`, `queue_items_updated`, `queue_time_updated`.
  - Normalizes both into one event shape and fans out to all SSE subscribers of that user. The hub starts on the first subscriber and stops 60s after the last one leaves.
  - It keeps a **snapshot cache** of all players. The first SSE message is `event: snapshot` with the full player list. `/execute/media/status` reads from this cache when it's warm (BUG-31).
- **Event shape** (TS in `features/media/types.ts`, Pydantic in `gateway/media_events.py`):
  ```json
  {"type":"player","output_id":"media_player.kitchen","state":"playing","item":{"uri":"...","title":"...","artists":["..."],"album":"...","image":"...","duration":213},"position":42.1,"position_updated_at":"2026-09-26T12:00:00Z","volume":35,"muted":false,"shuffle":false,"repeat":"off","available":true,"group_members":[]}
  {"type":"queue","output_id":"ma:abcd","items_changed":true}
  {"type":"heartbeat"}   // every 15s
  ```
- Send `retry: 3000` in the stream. The client's `eventStream.ts` reconnects and re-requests the snapshot. While disconnected, the store falls back to polling `/execute/media/status` every 10s.
- Caddy/nginx: make sure SSE is not buffered. Check `Caddyfile` and `services/ui/nginx.conf`, and add `flush_interval -1` / `proxy_buffering off` for `/api/media/events` **(VERIFY the current config)**.

### 7.3 MA JSON-RPC allowlist (BUG-04) and the commands the UI uses
Allowlist (verify each name against MA's `/api-docs` or the `docs/MEDIA_UPSTREAM_API_NOTES.md` you create; **all are (VERIFY)**):
```
players/all, players/get, players/cmd/play, players/cmd/pause, players/cmd/play_pause, players/cmd/stop,
players/cmd/seek, players/cmd/volume_set, players/cmd/volume_mute, players/cmd/group, players/cmd/group_many, players/cmd/ungroup, players/cmd/set_members, players/cmd/group_volume,
player_queues/all, player_queues/get, player_queues/items, player_queues/play_media, player_queues/next, player_queues/previous,
player_queues/play_index, player_queues/move_item, player_queues/delete_item, player_queues/clear, player_queues/shuffle,
player_queues/repeat, player_queues/transfer, player_queues/seek, player_queues/skip,
music/search, music/item_by_uri, music/recently_played_items, music/in_progress_items, music/recommendations,
music/favorites/add_item, music/favorites/remove_item,
music/albums/library_items, music/albums/album_tracks, music/artists/library_items, music/artists/artist_albums, music/artists/artist_tracks,
music/playlists/library_items, music/playlists/playlist_tracks, music/playlists/add_playlist_tracks, music/playlists/remove_playlist_tracks,
music/tracks/library_items, music/radios/library_items, music/podcasts/library_items, music/podcasts/podcast_episodes
```
Put it in `services/gateway/ma_allowlist.py` as a `frozenset`, and unit-test that a non-listed command is rejected with `{"error_code": "forbidden", "message_id": <same id>}`. Also enforce a server-side **per-user player scope**: commands whose args contain `player_id`/`queue_id` must reference a player the user may access (same rules as `verify_entity_access`, mapped via `ma_player.py`), except the user's own web player id.

### 7.4 Signed media tokens (replace `?token=<api key>`)
- `POST /api/media/token` (authenticated with the normal API key header) returns `{token, expires_at}`. The token is HMAC-SHA256 over `{user, scope:"media", exp}`, signed with the existing `INTERNAL_SECRET` (or a new `MEDIA_TOKEN_SECRET` env), TTL 1h. Put it in `services/shared/media_token.py` with `sign()` and `verify()`. Unit-test expiry, tampering, and the wrong scope.
- Accepted as `?mt=` by: `/api/media/imageproxy`, `/api/media/stream/*`, `/api/media/events`, the execution 8888 file server, `WS /api/sendspin`, and `WS /api/ma-jsonrpc`.
- The UI keeps a `mediaToken` in memory (not storage), refreshes it 5 min before expiry, and `Artwork`/engine build URLs with it. On a 401/403 from the proxy, refresh once and retry.
- Keep accepting `?token=` for **one release** behind env `MEDIA_ALLOW_LEGACY_TOKEN=true`, logged as a deprecation warning (redacted). The Android widget (`WidgetApi.java`) must be updated in Phase 8 before legacy support is removed.
- As built: `?mt=&user=` is accepted by `/api/media/imageproxy`, `/api/media/stream/*` (ABS session and MA), `/api/media/events` and the execution 8888 file server. `POST /api/media/token` also returns `user`, which goes next to `mt` in the URL. The UI holds the token in memory (`src/lib/mediaToken.ts`), refreshes it 5 min before expiry, drops it when the stored API key changes, and `proxiedImage` signs cover URLs with it (no URL until a token is held; components re-render through `useMediaToken`). Not built: the refresh-and-retry on a 401/403 from an `<img>`. `WS /api/sendspin` and `WS /api/ma-jsonrpc` still authenticate with `?token=<api key>` (a separate mechanism, unchanged).
- Legacy `?token=` on media routes: **removed 2026-10-24 (Phase 9)**. The `MEDIA_ALLOW_LEGACY_TOKEN` switch was never built; the gateway read `?token=` on every route. It now ignores `?token=` on every `/api/media/*` path (`MEDIA_ROUTE_PREFIX`, `_query_api_key` in `services/gateway/main.py`), so a media URL carrying the API key is a 401. Other routes that cannot send headers (log stream, artifact downloads, terminal, calls, drawing) keep `?token=`. Tests: `services/gateway/tests/test_media_route_auth.py`, `src/lib/mediaToken.test.ts`.

### 7.5 New/changed REST endpoints for the new UI (gateway, all authenticated)

| Method + path | Purpose | Implementation |
|---|---|---|
| `GET /api/media/home` | One call for Listen Now: `{recent, continue, playlists, favorites, radio, errors:{ma?:str, abs?:str}}` | Parallel `asyncio.gather` of the existing MA/ABS fetches with a timeout of 4s each; partial results + `errors` (Section 4.5 partial state) |
| `GET /api/media/search?q=&types=&limit=` | Unified search `{top, tracks, artists, albums, playlists, audiobooks, podcasts, authors}` | Parallel MA `music/search` + ABS server search (BUG-14); top result = best exact-title match, else the first MA track |
| `GET /api/media/item?uri=` | Album/artist/playlist/book/podcast detail with children (tracks, albums, chapters, episodes) | MA: `item_by_uri` + `album_tracks`/`artist_albums`/`playlist_tracks`. ABS: `GET /api/items/{id}?expanded=1` |
| `GET /api/media/library/{tab}?offset=&limit=&order_by=` | Paginated library | MA `*/library_items`; ABS libraries. Replaces the broken HA browse path (BUG-18) for MA |
| `GET /api/media/favorites` | List favorites | MA `library_items` with `favorite=true` **(VERIFY the param)** |
| `POST /api/media/abs/progress` | `{item_id, episode_id?, current_time, duration, is_finished?}` | ABS `PATCH /api/me/progress/{id}[/{episode}]`. The UI calls it every 15s while an ABS item plays on **any** output, and on pause/stop |
| `GET /api/media/events` | SSE (Section 7.2) | new |
| `POST /api/media/token` | Section 7.4 | new |

Response models are Pydantic in `services/gateway/media_models.py`. Mirror them as TS types in `features/media/types.ts`. **Contract test:** a pytest that dumps each model's JSON schema to `services/ui/src/features/media/__generated__/schemas.json`, and a vitest test that validates fixture responses against those schemas (use `ajv` as a dev dependency). CI then fails if they drift.

### 7.6 Docs
Done: `docs/MEDIA_PLAYER.md` describes the shipped architecture. Keep it and `docs/api_reference.md` (Section 7.5 endpoints) current as the remaining phases land.

---

## 8. PHASED DELIVERY PLAN (execute in order; each task = one commit)

Each task lists **Do**, then **Done when**. "Gate" = Section 9.1 commands green.

### Phases 0-2: done

Test infrastructure (hermetic Playwright projects, media mocks, msw, axe,
gateway media fixtures), security (BUG-01...09, signed media tokens
`services/shared/media_token.py`), backend correctness (BUG-10...33), status
enrichment, `MediaEventHub` + `GET /api/media/events`, the MA allowlist and
player scope, the unified endpoints and the schema contract test. Details:
`docs/MEDIA_PLAYER.md` and `git log --grep "P[0-2]-T"`.

### Phase 3: Frontend foundations (no visual change yet)
- P3-T1 `features/media/format.ts` + tests (BUG-41). Replace the `formatTime` copies in `Media.tsx` and `ActiveMediaWidget.tsx`. **Done 2026-10-24:** `format.ts` (`formatDuration` `H:MM:SS`/`--:--`, `formatRemaining`, `formatTimeLeft`, `spokenDuration`, `normalizePlayedAt`, `formatTimeAgo`) and `log.ts` (`mediaLog`, BUG-70) with `__tests__/format.test.ts`; the page, sheets, queue and dashboard widget use it.
- P3-T2 `types.ts`, `api/keys.ts`, `api/client.ts`, `api/queries.ts` + tests with msw (BUG-62/63). **Done 2026-10-24:** `api/keys.ts` (one `mediaKeys` factory), `api/client.ts` (typed `home`/`search`/`item`/`library`/`favorites`/`abs/progress` wrappers on the shared axios client; the older per-service calls stay on `services/ui/src/services/api.ts`), `api/queries.ts` (shared defaults, 250 ms debounced search with `keepPreviousData`, infinite library paging). The page and the explorer use them, so `['ma-playlists']` is one cache entry. The e2e/msw fixtures for the unified endpoints now carry the gateway's real shapes and are schema-checked in `__tests__/queries.test.tsx`. `types.ts` keeps the wire types; the Section 6.3 domain types arrive with the store (P3-T5).
- P3-T3 `engine/maRpc.ts` + tests (BUG-46/48/50/52/53). **Done 2026-10-24:** `MaRpc` (shared connect promise, pending map with per-call timeouts, every waiting call failed on close, `onEvent` with MA's `object_id`, `onUnexpectedClose`) and `eventIsForPlayer` (strict ids, BUG-52) with `__tests__/maRpc.test.ts`. It is now the web player's only JSON-RPC code (the hook's own socket handling and `sameId` are gone), and transport commands wait for MA's answer and toast a refusal (BUG-53). Superseded detail: reconnect/backoff (BUG-50) stays in `useMAWebPlayer`, which must bring the control and audio sockets back together. Remote speakers keep `sendMaRemoteCommand`, which is REST through the gateway (`POST /api/media/ma-command`), not a second JSON-RPC client. Hermetic mocks now match server paths by pathname, because the `**/api/**` glob also caught Vite's `src/features/media/api/*.ts` modules.
- P3-T4 `engine/sendspinEngine.ts` + `sendspinInternals.ts` + tests (BUG-47/49). **Done 2026-10-24:** `sendspinInternals.ts` is the only code touching sendspin-js private fields (`core.wsManager.ws`, `scheduler`), with a shape test against the real library (vitest now inlines it); `sendspinEngine.ts`'s `SendspinAudioOutput` owns the single `<audio>` element and the one `unlock()` (BUG-49: three connect/disconnect cycles leave one element). `@sendspin/sendspin-js` is pinned to exactly 3.2.0. Superseded detail: the connection lifecycle stays in `useMAWebPlayer` rather than moving into a non-React class; BUG-47 (volume from a ref on reconnect) was already fixed there.
- P3-T5 `store/mediaStore.ts` + `ingest` reducer + tests. Include a table-driven test with ≥15 event sequences covering track change, position anchors (BUG-45), volume grace, metadata replacement (BUG-51), favorite, player going unavailable, and queue updates. **Done 2026-10-24:** `store/ingest.ts` (pure reducer for the status poll, MA player list, event-stream snapshot/player/queue events; position anchors with `livePosition`, 1.5 s volume grace, wholesale metadata on a track change, identical updates keep the same object), `store/mediaStore.ts` (zustand: active output, follow-a-playing-speaker until picked, pending keys, sheet flags, event-stream state, recent searches; persists only output choice and searches) and `store/selectors.ts` (`deviceOptions` dedupe, `playingElsewhere`). `__tests__/mediaStore.test.ts` has 18 table-driven sequences. The Media page's own device state, polling, 4 s volume grace and 1 s position tick are gone: it reads the store, `engine/statusFeed.ts` feeds it, and `engine/useLivePosition.ts` runs the clock. Superseded detail: this device's playback is not mirrored into `nowPlaying`; `useMAWebPlayer` stays its single source, and favorites live on Music Assistant (`/api/media/favorite`), not in the store.
- P3-T6 Adapters (web/ma/ha) + tests with fakes. For every capability, assert the exact command and args sent. **Done 2026-10-24:** `engine/adapters/PlayerAdapter.ts` (interface, `nextRepeat`, `parseQueueModes`) and `adapters.ts` (`webPlayerAdapter`, `maPlayerAdapter`, `haPlayerAdapter`, `adapterFor`, `maUriFor`), with `engine/usePlayback.ts` (play/enqueue/transport/seek, 150 ms debounced optimistic volume, mute/shuffle/repeat with rollback and a toast). `__tests__/adapters.test.ts` asserts the exact MA command or HA transport for every capability; `usePlayback.test.ts` covers optimism and rollback. Removed copies: the Media page's play/queue/transport/volume/mute/seek routing, `nextRepeat` and the queue-mode parsing in `NowPlayingSheet` and `MediaShortcuts`, and `OutputSheet`'s per-row volume routing. Shuffle/repeat for Home Assistant use the `shuffle_set`/`repeat_set` transport commands the execution schema already accepts.
- P3-T7 `engine/eventStream.ts` + tests (reconnect, snapshot, polling fallback when closed >5s). **Done 2026-10-24:** `MediaEventStream` opens `/api/media/events?user=&mt=` (signed media token), folds snapshot/player/queue events into the store, reopens with a fresh URL when the server refuses it, and polls `/execute/media/status` every 10 s only after the stream has been down 5 s. `engine/statusFeed.ts` is now one ref-counted feed (one full status read for names/kinds, then the stream); the page's 3 s status poll is gone, and the selected MA speaker's list is re-read only while the stream is down. Background status reads pass `silent` so they never raise reconnect toasts (UX-45), and `/execute/media/*` failures are labelled "Media service" (`serviceForPath`, UX-46). Tests: `__tests__/eventStream.test.ts`. The hermetic mocks serve the stream by default.
- P3-T8 `engine/tabLock.ts` + tests (BUG-66). **Done 2026-10-24:** `TabLock` over the `jarvis-media` BroadcastChannel (claim on play, 2 s heartbeat, 6 s expiry, release on pause). `MediaPlayerProvider` claims while playing; a tab that loses the lock disconnects its web player (pausing would pause the shared MA player in both tabs) and the mini player and Media page show "Playing in another tab" with **Take over**, which plays here again. Tests: `__tests__/tabLock.test.ts`, `MediaPlayerContext.test.tsx`, `MiniPlayer.test.tsx`.
- P3-T9 `engine/mediaSession.ts` + tests (BUG-56). **Done 2026-10-24:** `applySessionMetadata`/`applySessionPosition`/`bindSessionHandlers`: proxied, token-signed artwork at 96/192/256/512 (`proxiedImage` gained a `w` width), `setPositionState` (skipped for live streams), play/pause/stop/next/previous/seekto and 15 s back / 30 s forward, cleared to `none` when nothing is loaded. `MediaPlayerProvider` drives it; the two MediaSession effects and `buildMediaArtwork` in `lib/maWebPlayer.ts` are gone. Tests: `__tests__/mediaSession.test.ts`. The Android notification keeps going through `JarvisMedia` (P8).
- P3-T10 `MediaEngineProvider` + `useLivePosition` + tests. **Done 2026-10-24:** `engine/useLivePosition.ts` runs a position anchor at 4 Hz with `requestAnimationFrame`, re-rendering only its caller and nothing while paused; `components/MediaOverlays.tsx` mounts the mini player, Now Playing, queue and shortcuts once inside the router, with the open sheet held in the store (App's local sheet state is gone). Superseded detail: no separate `MediaEngineProvider` component; `MediaPlayerProvider` (context/MediaPlayerContext.tsx) is the engine provider: it hosts the web player, the tab lock, the OS media session, the Android service and the state reports, while the store is a module and the remote feed starts with the first screen that needs it. Tests: `__tests__/liveAndOverlays.test.tsx`. **Phase 3 coverage** (`npx vitest run src/features/media --coverage`, `@vitest/coverage-v8` added): lines api 100%, engine 94.3%, store 97.1%, format/log 98.1%.
**Phase done when:** coverage for `src/features/media/{engine,store,api,format}` is ≥ 90% lines (`npx vitest run --coverage src/features/media`; add `@vitest/coverage-v8` if it's missing).

### Phase 4: Persistent shell and global player (fixes BUG-40)
- P4-T1 `AppShell` layout route (Section 6.4). E2E: navigate across 5 routes, and assert via a `data-testid="app-shell"` element identity check (`page.evaluate` storing a marker on it) that the shell did not remount.
- P4-T2 ~~Mount the player above the routes; remove the `destroyWebPlayer()` unmount~~: done via `MediaPlayerContext` (`dd9e8df2`); fold it into `MediaEngineProvider` when that exists.
- P4-T3 `components/ui/Sheet.tsx` + a11y tests (BUG-61).
- P4-T4 `MiniPlayer` (mobile floating + desktop dock) with the bottom padding vars and z-index scale. **Done 2026-10-21:** `components/media/MiniPlayer.tsx` (global, above routes, hidden on `/media`, title/artist, previous/play/pause/next, progress line, touches `/media`); live at `d22d1c75`.
- P4-T5 `NowPlayingSheet` (shared art transition, dynamic accent, all controls in Section 4.2, reduced motion). **Done 2026-10-21:** `components/media/NowPlayingSheet.tsx`, global above the routes and opened by tapping the mini-player. Art is the shared `layoutId="np-art"` element; the background is the blurred cover plus an accent extracted in `hooks/useAccentColor.ts` (saturated-pixel average, lifted for contrast, house cyan when the cover is grey/cross-origin). 72px transport, shuffle/repeat through `player_queues/shuffle|repeat` seeded from `player_queues/get`, seek bubble + elapsed/remaining, volume/mute, audiobook −15/+30 with a speed cycle (`useMAWebPlayer` now exposes `playbackRate`/`setPlaybackRate`), and a sleep timer (15/30/45/60/end of track) that survives closing the sheet. Esc, swipe-down and the close button dismiss; reduced motion drops the spring. The output picker (P4-T6), queue (P4-T7) and lyrics (MA exposes no lyrics metadata yet) are still separate tasks.
- P4-T6 `OutputSheet` (dedupe BUG-65, group, transfer, per-row volume). **Done 2026-10-21:** `components/media/OutputSheet.tsx`, opened from the cast chip in the now-playing sheet's bottom row. Reads `api.mediaStatus().all_players` (plus `/players/all` for MA-only outputs) and dedupes HA/MA rows by `ma_player_id`, so a speaker exposed by both integrations appears once. Sections for this device, speakers, TVs and groups; offline rows are dimmed. "Play here" transfers the queue with `player_queues/transfer` and pauses the local web player; a busy device offers "Control", which deep-links to `/media?output=<id>`. Group checkboxes use `players/cmd/group_many`/`ungroup`, per-row volume uses `players/cmd/volume_set` (MA) or the HA `volume_set` transport command, debounced 200ms. Refreshes every 5s while open. Component coverage in `OutputSheet.test.tsx` and hermetic `output.spec.ts` (dedupe, transfer, group, volume).
- P4-T7 `QueueSheet` (dnd-kit reorder, remove, clear, virtualized). **Done 2026-10-21:** `components/media/QueueSheet.tsx`, opened from the queue chip in the now-playing sheet. Shows the current item and everything after it from `player_queues/items` (`current_index` comes from `player_queues/get`, refreshed every 5s). Rows carry artwork, title, artist and duration; drag handles use dnd-kit's pointer and keyboard sensors and send `player_queues/move_item` with the relative `pos_shift`. Remove sends `player_queues/delete_item`, clear is a two-step confirmation and sends `player_queues/clear`. Lists over 100 items are windowed with `@tanstack/react-virtual`. Component coverage in `QueueSheet.test.tsx` and hermetic `queue.spec.ts` (pointer and keyboard reorder).
- P4-T8 Keyboard shortcuts + the `?` help dialog. **Done 2026-10-21:** `components/media/MediaShortcuts.tsx`, mounted once above the routes. Space, <-/-> (Shift ±30s), ^/v volume, M, N, P, S, R, Q, F, `/` and `?` follow Section 4.3; shuffle/repeat seed from `player_queues/get` before sending `player_queues/shuffle|repeat`. Shortcuts are ignored in inputs, textareas, selects and contenteditable, and Space leaves a focused button or link to that control; transport keys also do nothing until a title is loaded, so Space on an unrelated page cannot wake the player's old queue. `/` focuses the header's `[data-global-search]` field. `?` opens a help dialog that captures Escape so it closes the help rather than a sheet underneath. The queue moved out of `NowPlayingSheet` into a global `QueueSheet` in `App.tsx`, so Q works with or without Now Playing open. Component coverage in `MediaShortcuts.test.tsx` and hermetic `shortcuts.spec.ts` (every key plus the typing guard).
- P4-T9 Sleep timer. **Done 2026-10-21 as part of P4-T5:** the now-playing sheet's sleep menu offers 15/30/45/60 minutes or end of track. The deadline lives in `NowPlayingSheet` above the open/closed branches, so closing the sheet keeps the timer; on expiry it pauses the shared web player and resets. The bottom row keeps the armed label (`15 min` / `End of track`) visible while the timer runs.
**Phase done when these E2E pass on all hermetic projects:**
- `persistence.spec.ts`: play on the web player -> go to `/`, `/calendar`, and back -> the store status is still `playing`, the mocked Sendspin WS is still open (not closed/reopened), and the mini-player shows the same title.
- `now-playing.spec.ts`: open via tap and via swipe-up (mobile); scrub by drag -> exactly **one** seek command sent with the release position; Esc/back closes it.
- `output.spec.ts`: switching output sends the correct adapter commands; the duplicate speaker appears once.
- `queue.spec.ts`: drag item 3 to position 1 -> `player_queues/move_item` sent with the correct args; keyboard reorder works too.
- `shortcuts.spec.ts`: each shortcut in Section 4.3 triggers the right action; shortcuts don't fire while typing in search.

**Phase 4 E2E delivered 2026-10-21.** Specs live in `services/ui/e2e/media/` (the directory has grown beyond the original five) and pass on `hermetic-desktop` and `hermetic-mobile` (18 passed, 2 skipped at delivery: the swipe-up case is mobile-only and the search-typing case is desktop-only). The odd testid/state details are deliberate: the now-playing testid *is* the dialog, the player is addressed by a pinned `sendspin_webplayer_id`, and mock MA events use the real `{event, data}` envelope. `e2e/fixtures/mediaMocks.ts` now supports queue/player fixtures, REST `players/all`, pinned player ids, and Sendspin connection counting. The iPhone/WebKit project was not run locally because its browser binary is absent; run it in CI or after `npx playwright install webkit` before calling mobile coverage complete.

### Phase 5: Screens
- P5-T1 `ListenNowPage` using `/api/media/home` (all Section 4.5 states). **Done 2026-10-24:** `/media` is now `features/media/pages/MediaRoutes.tsx` (`pages/Media.tsx` re-exports it, App routes `/media/*`) inside `MediaScreen` (shared playback, device list, `?output=`, one error line). `ListenNowPage`: title + "Playing on ..." chip (`OutputPicker`, replacing the `DeviceSelector` strip, which is deleted), the active output's card (`ActiveOutputCard`, moved out of the page), "Playing in your home", then Continue listening (books with progress ring and time left), Recently played, Your playlists, Favorites and Radio as artwork shelves (`MediaCard`, `Shelf`, `Artwork`, `StateViews`). Skeletons while loading, Retry when the media service fails, a notice per down service with the other's shelves kept, "Connect your music" for a first run. Tests: `__tests__/listenNow.test.tsx`, the rewritten `src/test/Media*.test.tsx`, `e2e/media/listen-now.spec.ts` (journeys 1, 2 and 11 on both projects). The hermetic mocks now answer the unified endpoints the gateway's way in `ma-down`/`abs-down` (200 with `errors`). "Browse all media" (the old explorer) stays until Search and Library replace it.
- P5-T2 `SearchPage` (unified, grouped, keyboard, recent searches, ⌘K). **Done 2026-10-24:** `/media/search?q=&type=` over `/api/media/search`: top result, Songs (`TrackRow` with the item menu), Artists, Albums, Playlists, Audiobooks, Podcasts and Authors (an author re-searches their books), filter chips (client-side; the gateway's `types` takes MA's singular names, so filtering there would need a gateway change), five per group in All with See more. Query and filter live in the URL (back/forward keep them, UX-42); 250 ms debounce with the old results kept; the last ten searches (store, persisted) when the box is empty; v from the box, ^/v between results, Enter in the box plays or opens the top one. `/` focuses a media page's search field and ⌘K/Ctrl+K opens search from any media page (`MediaShortcuts`); Listen Now's header has the field (an icon on phones, `SearchEntry`). Skeletons while searching (no "(0)", UX-19), empty, partial and error states. Tests: `__tests__/searchPage.test.tsx`, `MediaShortcuts.test.tsx`, `e2e/media/search.spec.ts` (journey 3).
- P5-T3 `LibraryPage` (tabs, infinite scroll with react-virtual). **Done 2026-10-24:** `/media/library/:tab` with Playlists, Artists, Albums, Songs, Audiobooks, Podcasts, Radio and Favorites as linkable tabs (unknown tab -> playlists). Music Assistant tabs page 50 at a time from `/api/media/library/{tab}` as the list scrolls (IntersectionObserver, plus a Load more button), with no cap (UX-18); past 100 rows `ItemList` virtualizes against the shell's scroll area with `@tanstack/react-virtual`. Audiobooks lists the Audiobookshelf libraries, each opening (`?library=`) to its books, or podcasts for a podcast library. Favorites from `/api/media/favorites`. Every row has the item menu; loading, empty, partial, error and "connect your server" states. Listen Now's shelves link here with See all. Tests: `__tests__/libraryPage.test.tsx`, `e2e/media/library.spec.ts`.
- P5-T4 `AlbumPage`, `ArtistPage`, `PlaylistPage`. **Done 2026-10-24:** one `CollectionPage` serves `/media/album|artist|playlist/:provider/:id` (the route is the MA URI) from `/api/media/item`: artwork hero, title, artist and length, Play and Shuffle on the selected output (Shuffle turns shuffle on once the queue is filled), the item menu, then numbered tracks (album) or tracks with art (playlist), or the artist's albums as cards. Not found, failed, partial and loading states. Listen Now's collection cards now open these pages. Gateway fix: a child's `index` is its track number (it was `disc_number or track_number`, so every track on disc 1 read "1"; `test_album_tracks_are_numbered_by_track_not_disc`). Superseded detail: an artist shows albums only; the item endpoint returns `artist_albums`, and top tracks or singles would need another gateway call. Tests: `__tests__/collectionPage.test.tsx`, `e2e/media/collection.spec.ts` (journey 4, Go to artist).
- P5-T5 `BookPage` (chapters, resume, progress write-back every 15s via `/api/media/abs/progress`, speed, −15/+30). **Done 2026-10-24:** `/media/book/:id` from `/api/media/item?uri=abs://id`: cover, author, series, length, a progress bar with time left (Audiobookshelf's last-played progress), Resume/Play on the selected output, chapters (each starts where the ones before end; a tap plays the book and seeks there), the description, and Mark finished (`abs/progress` with `is_finished`). While the book is what the selected output plays: −15 s / +30 s, and on this device the speed (0.75-2×). Progress write-back: starting a book records an `absSession` in the store; `engine/absProgress.ts` (mounted with the overlays, so on every page) saves the position every 15 s while it plays on any output, and at once on pause, and ends the session when that output moves on to something else. Superseded detail: "Resume at 3:12:44" is shown as percent and time left, because the gateway's last-played gives a progress fraction, not a position. Tests: `__tests__/bookPage.test.tsx`, `e2e/media/book.spec.ts` (journey 8).
- P5-T6 `PodcastPage` (episodes, per-episode progress; fixes BUG-43). **Done 2026-10-24:** `/media/podcast/:id` (Audiobookshelf) takes the cover and description from `/api/media/item` and the episodes, newest first, from `/api/media/podcast-episodes` (Music Assistant's playable episode URIs) with date, played state or time left from MA's resume position, and Play latest; `/media/podcast/:provider/:id` (a Music Assistant podcast) lists its own episodes from the item endpoint. Episodes play on the selected output and carry the item menu. Search, Library and podcast libraries link here. Tests: `__tests__/podcastPage.test.tsx`, `e2e/media/podcast.spec.ts` (journey 9).
- P5-T7 `ItemContextMenu` everywhere (Play next, Add to queue, Go to artist/album, Favorite). **Done 2026-10-24 (built before T2, since every list needs it):** `components/ItemContextMenu.tsx`, a keyboard-operable menu (arrows, Home/End, Escape returns focus, click outside closes) on every card and row: Play next and Add to queue go through `usePlayback().enqueue`, the same per-output routing as Play (this device's web player, `player_queues/play_media` for an MA speaker, `/execute/media/play` with `enqueue` for a Home Assistant speaker); Go to artist/album open their pages; Favorite toggles optimistically and rolls back with a toast. The gateway's `MediaItem` and `MediaItemChild` now carry `artist_uri`/`album_uri` (and children keep `artist`/`album`), from MA's own artist and album objects, so the menu links to real pages (`test_items_carry_artist_and_album_uris`, schemas regenerated). Tests: `__tests__/itemContextMenu.test.tsx`.
- P5-T8 Replace `pages/Media.tsx` with the nested routes. Delete dead code (Section 6.2 list). (`debug-media*.mjs`, the `ma-stream-test` entry and `MediaPlayback.test.tsx` are already gone.) **Done 2026-10-24:** `pages/Media.tsx` is one line re-exporting `features/media/pages/MediaRoutes` (since P5-T1). Deleted: `components/media/MediaExplorer.tsx` and its test (the browse modal, UX-17; its search, ABS libraries and podcast flows are now the Search, Library and Podcast pages, whose tests cover them), `components/media/types.ts` (merged into `features/media/types.ts`), `DeviceSelector` (P5-T1), and the per-service browse calls nothing uses any more (`api.getMusicAssistantPlaylists/Recent`, `searchMusicAssistant`, `getAudiobookshelfLibraries/Library`, `searchAudiobookshelf`, their query hooks, keys, msw handlers and fixtures; the gateway routes stay for other callers). The remaining `components/media/*` (mini player, Now Playing, card, queue and output sheets, shortcuts, with their tests) moved to `features/media/components/`, so `components/media/` is gone. Listen Now links to the Library instead of the modal. Tests that went through the modal now go through the item menu (`MediaQueueTargets.test.tsx`) and search -> podcast (`MediaWebPlayerPage.test.tsx`, BUG-43). `lib/maWebPlayer.ts` stays: it is the web player hook the engine wraps (Section 6.2's "delete when the engine takes over" is superseded, P3-T4). `docs/MEDIA_PLAYER.md` Section 3/Section 7 describe the new layout. `playwright.config.ts` takes `HERMETIC_PORT`, so parallel checkouts stop sharing one dev server.
- P5-T9 Rebuild `ActiveMediaWidget` on the store + shared components (BUG-54, BUG-68). Keep its direct control of the in-app web player (today via `useOptionalWebPlayer()` in `context/webPlayerContext.ts`). **Done 2026-10-24:** the dashboard card reads the shared store and feed (`useMediaStatusFeed(web, { maPlayers: false })`: one status read, then the event stream; its own 5 s poll is gone) and acts through the output adapters: this device's player when it has something loaded (driven directly, as before), else the busiest speaker in the house, including a TV that only reports its app ("Playing on YouTube"). New shared `components/Scrubber.tsx` (`Scrubber`: native range, time bubble, seek once on release, 5 s / Shift 30 s keys, spoken `aria-valuetext`; `VolumeSlider`: state icon, "40 percent"/"muted", UX-10) replaced the three separate scrubbers and volume rows in the widget, `NowPlayingCard` and `NowPlayingSheet`; remote volume settles for 150 ms before it is sent. Superseded detail: another device's web player (the server's `web_player` record) is no longer shown on this dashboard: its buttons could only change the record, never that browser's audio. Two hermetic-suite fixes found here: `lib/mediaToken.ts` scheduled its refresh with a `setTimeout` past the 2³¹−1 ms limit for a far-off expiry, which fires at once and re-minted the token in a loop (clamped, `mediaToken.test.ts`), and the media mocks' catch-all let `/api/users/me/theme` fall through to the dev server's proxy, which sends it to the real gateway (now answered locally). Tests: `ActiveMediaWidgetWebPlayer.test.tsx`, `ActiveMediaWidgetClock.test.tsx`, `NowPlayingSheet.test.tsx`, the e2e now-playing/persistence/shortcuts specs.
**Phase done when:** each page has a component test (msw) for loading/empty/error/partial/happy, and an E2E spec per page on all hermetic projects. **Status 2026-10-24:** every page has its component tests (`features/media/__tests__/{listenNow,searchPage,libraryPage,collectionPage,bookPage,podcastPage}.test.tsx`) and an e2e spec (`e2e/media/{listen-now,search,library,collection,book,podcast}.spec.ts`), all passing on `hermetic-desktop` and `hermetic-mobile`; the `hermetic-iphone` project was not run (no WebKit browser installed locally).

### Phase 6: Visual polish and theming
- P6-T1 The ESLint color rule (Section 6.5) passes for `features/media/**`. **Done 2026-10-24:** `eslint.config.js` has a `no-restricted-syntax` rule for `src/features/media/**` that fails any string or template literal containing `cyan|purple|pink|amber|fuchsia|violet-<n>`; the 48 such classes in the moved player components (mini player, Now Playing, card, queue, output sheet, shortcuts) now use `var(--site-accent*)`, `var(--media-accent)` and surface tokens, and the favourite heart follows the artwork accent instead of fixed red (UX-31). `npm run lint` reports 0 errors.
- P6-T2 Dynamic accent + the `contrastRatio` util and tests. **Done 2026-10-24:** `engine/artworkColor.ts` (moved from `hooks/useAccentColor.ts`, which is gone): `relativeLuminance`/`contrastRatio` (WCAG), `ensureContrast` (moves HSL lightness until 4.5:1 against the surface, keeping the hue), `pickAccentColor` (saturated pixels only), `useArtworkAccent` (samples a 96 px proxied copy, cache of 100 by URL) and `accentStyle`, which sets `--media-accent`/`--media-accent-soft` on the Now Playing sheet and the mini player; the fallback is the theme accent, not a fixed cyan. Tests: `__tests__/artworkColor.test.ts`.
- P6-T3 Visual regression: `e2e/media/visual.spec.ts` uses `toHaveScreenshot()` for Listen Now, Now Playing, Queue, Output, Album, Book, Search, on desktop + mobile, with deterministic fixtures, `animations: 'disabled'`, and fonts loaded (`await page.evaluate(() => document.fonts.ready)`). Commit the baselines. Run it under at least 2 theme packs (default + one other from `src/themes/packs`). **Done 2026-10-24:** `e2e/media/visual.spec.ts`: the seven screens under `aurora` (default, dark) and `clean-athletic` (light), on `hermetic-desktop` and `hermetic-mobile`, 28 baselines in `visual.spec.ts-snapshots/` (`*-darwin.png`: a Linux CI run needs its own set from `--update-snapshots`). Determinism: fixed clock, paused player at a fixed position, `animations: 'disabled'`, `document.fonts.ready`, Google Fonts blocked (the platform fallback is stable), no skeletons left, and the sheets opened from the fully mocked media page (another page's unmocked calls raise timing-dependent retry toasts). Two consecutive comparing runs pass.
- P6-T5 **UX ledger pass.** Walk every row of Section 3.4 in order. For each UX-xx, confirm that its "Verify" item exists and passes, and add a line to `docs/MEDIA_OVERHAUL_QA.md` (`UX-xx | PASS | test name or screenshot path`). **Done 2026-10-26:** `docs/MEDIA_OVERHAUL_QA.md` walks every row of Section 3.4 with the result and the artifact that proves it (a vitest test name, a committed Playwright baseline, a hermetic spec or a source grep). All 53 rows PASS (`UX-12` fixed in `ingest.ts` + `NowPlayingCard.tsx`; `UX-32`, `UX-33`, `UX-41`, `UX-47`, `UX-48`, and `UX-51` verified across unit and hermetic Playwright suites).
- P6-T4 Reduced motion: an E2E with `page.emulateMedia({ reducedMotion: 'reduce' })` asserts no transform animations on sheet open (check that the computed `transition-duration` is 0s or the framer `data-reduced` flag you add). **Done 2026-10-24:** the Now Playing, queue and output sheets carry `data-reduced-motion`, and `MediaOverlays` wraps them in framer's `MotionConfig reducedMotion="user"`, which also drops the shared-cover layout animation. `e2e/media/reduced-motion.spec.ts`: with `reduce`, the Now Playing panel and the queue sheet have no transform the moment they open; without it the panel is still mid-spring (both projects).

### Phase 7: Accessibility and performance
- P7-T1 axe on every media route and every sheet open state -> 0 serious/critical. **Done 2026-10-24:** `e2e/media/a11y.spec.ts` runs axe (all rules, colour contrast included) on Listen Now, Search (empty and with results), Library (songs, audiobook libraries, favorites), album, playlist, artist, book and podcast, and with the item menu, the Playing on picker, Now Playing, the queue, the output sheet and the shortcut help open: 0 serious/critical on both projects. Fix found: the shortcut list scrolls on a phone with nothing focusable in it (`scrollable-region-focusable`), so the list itself takes focus.
- P7-T2 Keyboard-only E2E: from `/media`, reach and play a track, open Now Playing, seek, change output, and reorder the queue, using only the keyboard. **Done 2026-10-24:** `e2e/media/keyboard.spec.ts` does all of it with Tab, Enter, Space, the arrows and the `F` shortcut (no mouse), on both projects, stable over ten runs. It found three real problems, now fixed: a card or row disabled itself while starting, which dropped keyboard focus to the page (they now stay enabled with `aria-busy` and ignore a repeat); `MediaShortcuts` copied the player into its ref after paint, so a key pressed just as a track appeared acted on the old state (`useLayoutEffect`); and the Now Playing sheet's history entry could be popped by the stale `back()` of React's dev double-run, closing the sheet as it opened (a popstate that lands on another sheet entry is ignored).
- P7-T3 Screen-reader labels: every icon button has an `aria-label`; the scrubber has `aria-valuetext`; live region announces "Now playing `<title>` on `<output>`" (polite). **Done 2026-10-25:** `features/media/components/NowPlayingAnnouncer.tsx`, rendered once by `MediaOverlays`, is the polite `role="status"` live region: it announces "Now playing `<title>` on `<output>`" on a new track or output and "Playing/Paused `<title>` on `<output>`" on a state change, keyed on the track identity and status only (never the ticking position, so a running clock does not spam it). The scrubber's `aria-valuetext` and the volume slider's are in `Scrubber.tsx` (UX-10). Test: `features/media/components/NowPlayingAnnouncer.test.tsx`.
- P7-T4 Performance budget:
  - React Profiler test: while playing, the page component does not re-render per second (only the `Scrubber`/time do). Use a render-count test in vitest with fake timers. **Done 2026-10-25:** `features/media/__tests__/performance.test.tsx` proves with fake timers that the running playhead re-renders only the time readout, never the page around it.
  - The idle Media page performs **no** periodic network calls while the event stream is open: covered by unit tests (`features/media/__tests__/eventStream.test.ts` "a stream that opens within 5 s never polls"); the E2E request count over 15 s was not added.
  - The media route chunk is lazy-loaded (`React.lazy` in `App.tsx`): **Done 2026-10-26** (`App.tsx` lazy-loads `pages/Media` via `React.lazy(() => import('./pages/Media'))` inside `<Suspense>`).
  - Initial JS for `/media` must not grow by more than 60KB gzip versus baseline: not measured (`npx vite build` is out of scope for this workstream and there is no committed baseline; no number is recorded rather than inventing one).
- P7-T5 Images: `loading="lazy"`, `decoding="async"`, and a `w=` param sized to the rendered size ×DPR (BUG-11). **Done 2026-10-25:** `features/media/components/image.ts` (`imageDpr()`, capped at 2×, and `imageWidth(cssPx)`); `Artwork.tsx` builds a 1x/2x `srcSet`/`sizes` pair from it, and the mini player, queue rows, the now-playing hero and the active-output card size their covers the same way; every media `<img>` carries `loading="lazy"` and `decoding="async"`. Tests: `features/media/__tests__/imageSizing.test.tsx`.

### Phase 8: Android native
- P8-T1 ~~`MediaPlaybackService` + session plugin + manifest~~: done as `MediaPlaybackService` + `JarvisMediaPlugin` (`dd9e8df2`).
- P8-T2 ~~JS bridge~~: done as `src/plugins/jarvisMedia.ts`, driven by `MediaPlayerContext`. **Native hand-off done 2026-10-24:** when the app is swiped away mid-song (`JarvisMediaPlugin.handleOnDestroy`, with `MediaPlaybackService.onTaskRemoved` as the backstop) the service becomes the phone's Music Assistant player itself: `NativeSendspinPlayer` connects to the same `/api/sendspin` gateway socket under the same Sendspin player id and name (reported with each `JarvisMedia.update`), asks for raw 16-bit PCM only (no decoder), keeps MA's clock with `client/time` bursts (shortest round trip wins, `SendspinProtocol.ClockSync`), writes each chunk to an `AudioTrack` when its server timestamp is due, and resumes the queue with a controller `play`. Notification, lock-screen and headset buttons go to it as controller commands while it runs; a partial wake lock and a Wi-Fi lock are held only then. Opening the app calls `JarvisMedia.reclaim()`: the native player says `client/goodbye` (`restart`) and the web player carries on. Verified on an Android 15 emulator against a mock Sendspin server (handshake, time sync, PCM playback through an active `AudioTrack`, play/next/pause from the notification, hand-back); `SendspinProtocolTest` covers the frames, chunk parsing and clock maths. **Still needs a real phone with the live server:** swipe the app away while music plays and confirm it carries on, then reopen it.
- P8-T3 ~~BUG-55 (widget parsing) + move the widget to signed media tokens~~: done 2026-10-24. The widget parses `detail.active` and no longer prints JSON nulls as "null" (see BUG-55). It never carried a media URL: it reads `/execute/media/status` and sends transport commands over REST with the `Authorization` header (`WidgetApi.request`), and shows no artwork, so there is no `?token=` to move to `mt`. Still needs the Section 9.4 device check.
- P8-T4 BUG-67: done (the background-task manager now removes only its own listener handles).
- P8-T5 Build: `cd services/ui && npm run build && npx cap sync android && cd android && ./gradlew assembleDebug`. **Done when** the build succeeds and the Section 9.4 device checklist passes.

### Phase 9: Cleanup and release
- ~~Remove `MEDIA_ALLOW_LEGACY_TOKEN` support **only after** the Android widget and every caller use `mt`. Confirm with `grep -rn "token=" services/ui/src services/ui/android`.~~ Done 2026-10-24 (see Section 7.4). The only media caller was the UI's cover art (`proxiedImage`), now on `mt`; the widget never used a media URL. The remaining `token=` hits are other mechanisms: the Sendspin and MA JSON-RPC sockets (`maWebPlayer.ts`, `MediaPlaybackService.sendspinUrl`), the log, terminal, Raven, calls and drawing sockets, and Talk room tokens.
- Bump the UI version in `services/ui/package.json` (minor).
- Final full gate + full hermetic E2E on all projects + the `live` project once against the dev server (`LIVE=1 UI_URL=... TEST_USER=... TEST_PASS=... npx playwright test --project=live`).

---

## 9. TESTING STRATEGY AND DEFINITION OF DONE

### 9.1 Gate commands (run from repo root unless noted)
```bash
# UI
cd services/ui && npm run lint && npx tsc -b && npx vitest run
cd services/ui && npx playwright test --project=hermetic-desktop --project=hermetic-mobile --project=hermetic-iphone
# Backend (only services you touched; run all three before phase completion)
pytest services/gateway -q
pytest services/execution -q
pytest services/tests -q
```
Outputs from failing runs go to `.tmp/` (for example `npx vitest run > .tmp/vitest.log 2>&1`).

### 9.2 Test pyramid required

| Layer | Tool | What |
|---|---|---|
| Unit | vitest | format, reducer/`ingest`, adapters, maRpc, sendspinEngine, tabLock, mediaSession, artworkColor/contrast, eventStream |
| Component | vitest + RTL + msw | every component in `features/media/components` and every page: all states, interactions, aria |
| Contract | pytest + vitest/ajv | backend Pydantic schemas <-> UI fixtures |
| Backend unit/integration | pytest + aioresponses | every bug in Section 3.1/3.2 and every endpoint in Section 7.5; auth + user isolation |
| E2E hermetic | Playwright + route/routeWebSocket mocks | user journeys on desktop, Pixel, iPhone; axe; visual; reduced motion; keyboard |
| E2E live | Playwright `@live` | smoke against the real dev server: login -> play a playlist on the Web Player -> navigate -> still playing -> pause; play on one real speaker only if `LIVE_SPEAKER` env names it (never hardcode "Office TV") |
| Device | manual checklist (Section 9.4) | Android APK, iOS Safari, desktop Chrome/Firefox/Safari |

Rules for tests:
- **No `waitForTimeout`** in new specs. Use `expect.poll`, `expect(locator).toHaveText`, or `page.waitForRequest`.
- **No conditional `test.skip` based on data** in hermetic specs. Fixtures make the data deterministic.
- Select elements by role/label (`getByRole('button', { name: 'Next track' })`), never by Tailwind class.
- Each bug ID and UX ID appears in its test's name, for example `it('BUG-41 formats hours for long audiobooks', ...)` or `it('UX-24 play button visible on touch devices', ...)`, so `grep BUG-41` finds it.

### 9.3 Required user-journey E2E list (hermetic, all projects)
1. First visit, nothing playing -> Listen Now shelves render -> tap a Recently played card -> web player plays -> the mini-player appears.
2. Something already playing in the Kitchen (event snapshot) -> the "Playing in your home" card shows it -> tap -> controls drive the Kitchen.
3. Search "beatles" -> grouped results -> Enter on the top result plays it.
4. Open an album -> Shuffle -> the queue has the album's tracks, shuffled flag on.
5. Queue: reorder, remove, clear.
6. Output: move playback from the Web Player to a speaker (transfer) -> the web audio pauses, the speaker plays.
7. Group two MA speakers -> both show as grouped in the Output sheet.
8. Audiobook: resume at the saved position -> skip +30 -> speed 1.5× -> progress POST sent within 15s -> a chapter tap seeks.
9. Podcast: open -> play latest episode.
10. Favorite toggle optimistic + rollback on a 500.
11. `abs-down` scenario -> MA shelves render + an ABS notice; `ma-down` -> the reverse.
12. `offline` -> offline banner; reconnect -> snapshot resyncs the UI.
13. Two tabs (two pages in one context) -> the second tab playing pauses the first -> "Take over" works.
14. Persistence across navigation (Phase 4).
15. Sleep timer 15 min with a fake clock (`page.clock.install()` / `page.clock.fastForward('15:00')`) -> pauses.
16. Android back button closes sheets (simulate via `window.dispatchEvent` on the Capacitor `backButton` listener hook you expose for tests).

### 9.4 Manual device checklist (record results in `docs/MEDIA_OVERHAUL_QA.md`: device, OS, build SHA, pass/fail, notes)
**Android APK (a real phone):**
- [ ] Play -> lock the screen -> the notification shows art, title, and controls; play/pause/next/seek work from the lock screen
- [ ] 15 minutes of screen-off playback without dropouts
- [ ] Bluetooth headset buttons work
- [ ] Incoming call / other app audio pauses us; resume works
- [ ] Rotate while Now Playing is open: no restart
- [ ] Switch app away and back: still playing; UI in sync
- [ ] Home-screen widget shows the correct now-playing (BUG-55)
- [ ] Back button closes sheets before leaving the page

**iPhone Safari:** plays after the first tap; lock-screen controls via MediaSession; the mini-player is not hidden behind the home indicator.

**Desktop Chrome, Firefox, Safari:** keyboard shortcuts; media keys on the keyboard; hardware media overlay shows art.

**Multi-room:** play on a speaker from the phone, then control the same speaker from desktop; both UIs update within 1s (event stream).

### 9.5 Definition of Done (whole project)
- [x] Every UX-xx row in Section 3.4 is marked PASS in `docs/MEDIA_OVERHAUL_QA.md` with its evidence (test name or screenshot)
- [ ] Every BUG-xx row has a passing test whose name contains its ID (`grep -rn "BUG-" services/ui/src services/ui/e2e services/*/tests | wc -l` ≥ number of bug rows)
- [ ] All gates in Section 9.1 are green; no new lint warnings
- [ ] All 16 journeys in Section 9.3 pass on 3 hermetic projects
- [ ] axe: 0 serious/critical on all media routes and sheets
- [ ] Visual baselines committed for 2 themes × 2 viewports
- [ ] The Section 9.4 checklist is fully passed and recorded
- [ ] `pages/Media.tsx` < 30 lines; no file in `features/media` > 400 lines
- [ ] No `console.log` in `features/media` except via `mediaLog`
- [ ] No API key in any URL (search `services/ui/src` for the legacy `token=` template-literal builder; only the `mt=` media-token builder may appear)
- [ ] `docs/MEDIA_PLAYER.md`, `docs/api_reference.md`, and `docs/MEDIA_UPSTREAM_API_NOTES.md` are up to date

---

## 10. HOW TO VERIFY AN UPSTREAM API (the procedure for every "(VERIFY)")
1. **MA:** open `http://<mass_url>/api-docs` (MA 2.x serves its command reference there), or use the admin-only debug routes (`/api/ma-jsonrpc/debug/players`, `/debug/queues`, `/debug/player/{player_id}`):
   ```bash
   # run in repo root; outputs go to .tmp/
   curl -s -H "Authorization: Bearer $JARVIS_ADMIN_KEY" "$UI_URL/api/ma-jsonrpc/debug/players" > .tmp/ma-players.json
   ```
   For arbitrary commands, write a tiny script `.tmp/ma_cmd.py` that opens `ws(s)://<gateway>/api/ma-jsonrpc?token=<api key>` and sends `{"message_id":"1","command":"<cmd>","args":{...}}`. Record the request and response in `docs/MEDIA_UPSTREAM_API_NOTES.md`.
2. **ABS:** `curl -s -H "Authorization: Bearer $ABS_KEY" "$ABS_URL/api/<path>" > .tmp/abs-<name>.json`. Official reference: https://api.audiobookshelf.org.
3. **HA:** REST `GET $HA_URL/api/states/<entity>`, and WebSocket via `.tmp/ha_ws.py` (auth message, then `subscribe_entities`).
4. Turn every recorded response into a fixture under `e2e/fixtures/media/` or `services/*/tests/fixtures/`, so tests use **real** shapes.
If you have no access to live servers, stop at the first (VERIFY) that blocks you, write it in `docs/PENDING_TASKS.md`, and continue with tasks that don't depend on it.

---

## 11. OUT OF SCOPE / RISKS
- Out of scope: video (YouTube/TV casting) UI redesign (only fix BUG-28), iOS native app, lyrics if MA lacks them, playlist creation UI (add-to-existing only, if the API is verified).
- Risk: **Sendspin private fields** can break on upgrade. They're isolated in `sendspinInternals.ts` with a shape test; pin the `@sendspin/sendspin-js` version exactly.
- Risk: **Android foreground service** policies (Android 14+ requires the `mediaPlayback` type + an active MediaSession). Test on Android 14 and 15.
- Risk: **SSE through Caddy/nginx buffering.** Verify with `curl -N` through the real proxy before building UI on top of it.
- Risk: **Removing the first-user fallback** may break flows that relied on it (Android widget, voice). Search `resolve_first_user` callers and cover each with a test before removing it.

---

## Critical files (quick index)
- UI: `services/ui/src/pages/Media.tsx`, `src/pages/Remote.tsx`, `src/components/media/*`, `src/lib/maWebPlayer.ts`, `src/context/MediaPlayerContext.tsx`, `src/context/webPlayerContext.ts`, `src/plugins/jarvisMedia.ts`, `src/components/widgets/ActiveMediaWidget.tsx`, `src/services/api.ts` (media methods), `src/App.tsx`, `src/components/layout/{MobileShell,BottomNav,Sidebar,Header}.tsx`, `src/index.css`, `src/themes/siteTheme.ts`, `src/hooks/{useHaptics,useDebounce}.ts`, `src/main.tsx`, `vite.config.ts`, `playwright.config.ts`
- Android: `services/ui/android/app/src/main/java/com/jarvisos/app/MainActivity.java`, `.../MediaPlaybackService.java`, `.../JarvisMediaPlugin.java`, `.../widgets/MediaWidget.java`, `.../widgets/WidgetApi.java`, `android/app/src/main/AndroidManifest.xml`
- Gateway: `services/gateway/main.py` (the `/api/media/*` routes, `WS /api/sendspin`, `WS /api/ma-jsonrpc`), `services/gateway/ma_allowlist.py`, `services/gateway/ma_scope.py`, `services/gateway/media_events.py`, `services/gateway/media_models.py`, `services/gateway/ma_ws_client.py`, `services/gateway/media_device_cache.py`, `services/gateway/tool_registry.py`
- Execution: `services/execution/main.py`, `handlers/{media,media_status,mass_client,mass_ha_client,audiobookshelf,android_tv,roku,video}.py`, `abs_client.py`, `ha_client.py`, `media_playback_service.py`, `media_playback_registry.py`, `schemas.py`
- Shared: `services/shared/ma_player.py`, `services/shared/media_token.py`; identity keys in `services/identity/schemas.py:40-43`
