# Feature map: what Jarvis OS does today

Audited against the code on `microservices` on 2026-12-18 (HEAD `b9c75fad0`).
Every item is marked **Implemented**, **Partial**, or **Proposed** with the
owning service, the main code and doc paths, and the important limitations.
Cross-checks were done against service code, routes, migrations, UI, and tests;
stale doc claims were corrected during this audit (see `docs/PENDING_TASKS.md`
for what is still open, `docs/CROSS_SERVICE_SYNERGIES.md` for ideas that
combine services, and `docs/JARVIS_OS_ROADMAP.md` for use cases, milestones,
and feature maturity).

Legend: **Implemented** = shipped and reachable in the running stack.
**Partial** = core exists but key parts are missing, gated, or unverified on
real hardware. **Proposed** = design exists, no code.

Point-in-time audit snapshots live in `docs/_audit/` (2026-12-02); where they
disagree with this map, this map wins.

## 1. Voice, conversation, presence

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Wake word on Echo satellites | Implemented | homehub | `services/homehub/hassmic.py` (sensitivity steps, model push `/api/wake_models/{token}/{filename}`); `docs/WAKE_WORD.md` | single voice language (`HOMEHUB_VOICE_LANGUAGE`, default `en`); per-model sensitivity floors |
| Household wake-model store + LAN serving | Implemented | homehub, gateway | `HUB_WAKE_MODELS_DIR`; gateway `/api/homehub/wake-models*`; satellite `satellite_url` | LAN-only distribution |
| Wake-voice training clips, opt-in turns, export | Implemented | gateway, identity | `services/gateway/wake_voice.py` (recordings, turns, `/export`), `services/identity/wake_voice.py` (opt-in) | capture shipped; pipeline in `services/wake_word/` (prepare/train/evaluate/export, `--dry-run` CI mode); live GPU training + serving pending (`docs/WAKE_WORD.md`, `docs/WAKE_WORD_TRAINING.md`) |
| Continuous on-device wake word (phone) | Implemented | ui (Android) | `MicroWakeWordDetector.java`, `WakeArbitrator.java` (UDP 2330 kiosk + signed HMA1 arbitration), `WakeMicRules.java`, `AssistService.startWakeChain` (commit `62b9afb43`) | model asset `assets/wake/hey_jarvis.tflite` must be provided at build time; graceful fallback when absent |
| Speaker / voice recognition | Implemented | execution, identity, gateway | `services/execution/voiceprint.py`, identity `/api/voice/identify`, gateway `_recognised_speaker`; `docs/VOICE_RECOGNITION.md` | 2 s identify budget; audio never stored; thresholds household-calibrated (0.72–0.90) |
| Voice enrollment + calibration | Implemented | identity | `/api/users/me/enroll`, `/api/admin/voice/calibrate`, candidate approve/reject flows | calibration needs candidate samples per voice |
| STT vocabulary biasing | Implemented | execution, gateway | `services/execution/stt_vocabulary.py`, `stt_vocabulary_routes.py` | rebuilt every 30 min, not persisted |
| Fast paths (lights/media/volume/read/garden/drop-in/BT) | Implemented | gateway | `fast_lights.py`, `fast_media.py`, `fast_volume.py`, `fast_read.py`, `fast_garden.py`, `fast_drop_in.py`, `fast_echo_bluetooth.py`, `intent_engine.py` | semantic threshold 0.65; bare "stop" demoted to slow path |
| Multi-turn conversation context | Implemented | gateway | `orchestrator.py` (`conversation_id`) | context window bounded by the local model |
| Phone voice assistant (listen/speak/transcribe) | Implemented | gateway, ui (Android) | `/api/voice/listen`, `/api/voice/speak`, `/api/stt/transcribe`; `AssistService`, `JarvisVoiceInteractionService`, `VoiceAssistWidget`, `AssistTileService`; `docs/VOICE_PHONE.md` | 900 ms "One moment." ack; assistant role must be granted in Android |
| Intercom and drop-in | Implemented | execution, gateway, homehub | `handlers/intercom.py`, `drop_in.py` (`may_see_room`), `echo_dropin_bridge.py` (HMD1) | drop-in respects room-visibility rules |
| Satellite voice pipeline (VAD, follow-up, hold) | Implemented | homehub | `voice_pipeline.py` (EnergyVAD, 1.5× follow-up gate, hold phrase), `voice_api.py` | English-only pipeline |
| Whisper mode (quiet-volume voice replies) | Implemented | homehub | `voice_whisper.py` (`HOMEHUB_VOICE_WHISPER_VOLUME`) | per-hub setting |
| Voice signatures | Implemented | identity, execution | enrollment + `/voice/signature` (Resemblyzer GE2E, vector only); `docs/VOICE_RECOGNITION.md` is canonical | audio never stored |
| SIM two-tier memory (problems/attempts) | Implemented | rag, gateway | `services/rag/sim.py`, `/rag/sim/*`, trainer `/sim/*`; `docs/SIM_MEMORY.md` | 600-char injection cap into prompts |
| Echo light ring + sound guard | Implemented | homehub | `echo_ring.py` (notify/progress/music/flash), `sound_guard.py` | 15 s corroboration before acting on sound |
| Echo tunnel (off-LAN satellites) | Implemented | homehub, gateway | `echo_tunnel.py`, `echo_tunnel_routes.py`, `scripts/echo_mobile_tunnel.py` | per-device tokens, sha256-only |
| Bluetooth A2DP speaker mode | Implemented | gateway, ui | `fast_echo_bluetooth.py`, `EspHomeDevicesPanel.tsx` | manual pairing |
| Display kiosk + Jarvis Head face | Partial | ui | `DisplayKiosk.tsx`, `JarvisHead.tsx`, `jarvisFace.ts`; `docs/JARVIS_HEAD.md` | ESPHome display hardware not wired |
| Echo flashing | Implemented (script) | scripts | `scripts/echo_flash.sh`; `docs/ECHO_FLASHING.md` | only D9N29T/C7H6N3 boards; Dot bricking risk |
| Languages / accessibility | Partial | homehub, execution | `HOMEHUB_VOICE_LANGUAGE` | single language; no captions/visual-ring/vibration docs yet |
| Presence (family + devices) | Implemented | geo, telemetry | `services/geo/main.py` (presence batching, 90 s window); `services/telemetry/device_tracker.py` | DeviceTracker exists but is not wired into `telemetry/main.py` |

## 2. Alarms, timers, reminders, routines & automations

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Timer CRUD, multiple timers per user | Implemented | execution | `handlers/timer.py` (keyed `timer:{user_id}:{id}`) | — |
| Snooze / +1 minute / stop / reset | Implemented | execution, gateway | `timer.py` actions; `push_callbacks.py` (`timer_stop`, `timer_snooze`, `timer_add_minute`) | on recurring alarms Stop clears the ring only |
| Recurring rules | Implemented | automation | `_next_recurrence`: every N min/hour/day/week, hourly, weekday, weekend, biweek, weekly, monthly, yearly | unknown rules advance +1 day |
| Alarm types, sounds, labels, emoji | Implemented | execution | `ALARM_SOUNDS`, RTTTL, `synthesize_alarm_wav`, `resolve_sound_spec` | sound set is fixed + rtttl |
| Fired-timer speaker alert | Implemented | execution | `execute_trigger` → ESPHome client + `dispatch_announce` | — |
| Push notices + action callbacks | Implemented | execution, gateway, telemetry | `notify_timer_done`, `common/notify.py`, ntfy; alarm priority 5 | — |
| Satellite alarm sync (LED ring countdown) | Implemented | execution | `satellite_timers.py` (`VoiceAssistantTimerEvent`) | never fails the timer if satellite unreachable |
| Timers of an unrecognised voice; countdown on Echo screens | Implemented | execution, homehub | `execute_trigger` (`resolve_household`), `handlers/timer.py` (`_on_this_satellite`), `hassmic.py` (`Timers on screen`) | rings as the limited household user, never as the full default account; an Echo Show shows the countdown from adoption on |
| A ringing timer stops by voice | Implemented | homehub | `echo_timer_ring.py`, `voice_pipeline.py` (`_stop_ring`) | "Hey Jarvis, stop" or a bare "stop", also from across the room: a short chime and keener listening while it rings |
| Timer countdown on a round Echo's light ring | Implemented | homehub | `echo_timer_light.py` | the ring empties LED by LED; played by the Echo itself |
| Scheduler loop + dispatch allowlist | Implemented | automation | `scheduler_loop`, `DISPATCH_TARGETS` (execution/identity/geo/rag) | SSRF guard: timers reach only 4 allowlisted services; internal-only port |
| Failure retry / park / history | Implemented | automation | `_handle_failure` (backoff 30 s→30 min, max 5 attempts, park 7 d, history 20) | recurring rules still advance after failure |
| Automation inspection API | Implemented | automation | `/api/automation/status`, `/timers`, `/timers/{id}/history` | `X-Internal-Secret` only |
| HomeHub automations (HA-style triggers) | Implemented | homehub | `automation.py`, `automation_editor.py`, gateway `/api/homehub/*` | distinct from the automation service; name collision confuses docs |
| Quiet hours | Partial | execution | `weather.py` `in_quiet_hours` (10 PM–7 AM) | applies to weather notices only — not timers, announcements, or intercom |
| Calendar reminders | Implemented | execution | `calendar_reminders.py`; `docs/CALENDAR.md` | — |
| Bible reading reminders | Implemented | bible | `reminders.py` (5-min loop, per-day key, 2 h window) | quiet hours + sticky dismissal open |

## 3. Announcements & broadcasts

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Single-device announce (power-on, volume, TTS, verify) | Implemented | execution | `_announce_one` (power-on waits: Samsung 15 s, webOS 10 s, else 2 s) | playback the hub cannot observe is reported as sent-but-unconfirmed, never as a failure (so it is not announced twice) |
| Fan-out: person / everywhere / rooms / entity ids | Implemented | execution | `execute_announce`, `announce_targets.py` | "everywhere" reaches every announcing device (best speaker per physical device; TVs and speaker groups excluded) and is limited to parents/admins; voice satellites go through `assist_satellite.announce` |
| Dispatch matrix (Cast, Roku, webOS, Android TV, Samsung, Bravia, MA, ESPHome, DLNA, generic) | Implemented | execution | `announce_handlers.py` (`dispatch_announce` + per-brand handlers) | MA-wrapped Roku special case in `main.py` |
| Our TV games on webOS (app: launch games as webOS app) | Partial | execution, gateway, ui | `tv_stage.py` (`WEB_METHODS` includes `"webos_app"`); `services/gateway/main.py` (`/api/arcade/tvs`); `services/ui/src/components/family/FamilyGames.tsx` | Launches the installed webOS games app full-screen with the page's address; falls back to the browser if the app is not installed. The page says "Games app" only for a TV that confirmed it. How to install: `docs/TV_GAMES_APP.md`. Not yet tried on a real TV. |
| TTS chain: Kokoro local → alpaca GPU → Piper → HA last resort | Implemented | execution | `tts.py`, `piper_tts.py` | cold GPU start ~15 s |
| HA-down direct routes (MA → Cast) | Implemented | execution | `direct_announce.py` (`announce_direct`, `mass_direct`, `cast_direct`) | speaker matched by HA entity slug; locks/alarm panels/garage stay HA-only by design (`docs/HA_OUTAGE.md`) |
| Volume raise + restore after announce | Implemented | execution | `raise_volume_for_announce` / `restore_volume_after_announce`, `announce_clips.py` restore delay | — |
| Announcements leave a video alone | Implemented | execution, homehub | `announce_handlers.py` (`real_playing`, `screen_in_use`, `room_alternative`), `_announce_one`, `sound_router.py` | a TV showing an app is not spoken over: another speaker in the room talks, else an on-screen notice; emergencies still use the TV; an old music queue is never restarted |
| API + UI paths | Implemented | gateway, execution, ui | `/api/communication/announcements`, `/execute/intercom/*`, `AnnouncementsPanel.tsx`; room→speaker map in identity | — |
| Document broadcast (doc → LLM summary → TTS) | Implemented | execution | `handlers/composite.py` `handle_document_broadcast` | requires a Nextcloud document |
| Priority preemption of Raven missions | Implemented | gateway | `messaging.py` (`register_raven_mission`, `request_preemption`, `release_preemption`); `docs/PRIORITY_PREEMPTION.md` | only tier-3 (Raven) is preemptible; one mission at a time; registry per process, pause flag in `raven:mission:pause:<id>` |
| Entity protection on announce paths | Implemented | execution | `verify_entity_access` on `/execute/announce`, `/execute/tv_cast`, `/execute/video/play` | — |
| Failure behaviour + phone-push fallback | Partial | execution | `announce_targets.summary`; push fallback when hub down | no retry queue for failed targets; summary says what was skipped |
| Playback-target resolution for announcements | Implemented | execution | `playback_target.py`, `capability_index.py` (`docs/MEDIA_PLAYBACK_TARGETS.md`) | no-op when no capability index |

## 4. Family & collaboration

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Family Hub page (Chat/Calls/Announce/Games/Create) | Implemented | ui | `pages/Family.tsx`; `docs/FAMILY_HUB.md` | — |
| Family dashboard tiles + celebrations | Implemented | ui, gateway | `FamilyDashboardWidgets.tsx`, `CelebrationWidget.tsx`; `gateway/celebrations.py` (`/api/celebrations/*`) | seasons from the config, birthdays and anniversaries from the calendar; announcing asks first |
| What's new (changelog of every deploy) | Implemented | ui, gateway | `pages/Changelog.tsx`; `/api/changelog`; `scripts/changelog.py`, run by `deploy_remote.sh` | written from the merged changes, per service, once it is live; failed deploys for admins only; a tap on a deploy's notice opens its entry |
| Family pages: short header, chats higher up, SOS and Hang up that stay red in every theme | Implemented | ui | `pages/Family.tsx`; `lib/signalColours.ts`; `e2e/layout/every-page-family.spec.ts` | none known |
| Family chat (text/voice/polls/reactions) | Implemented | execution, gateway | `handlers/talk.py`; `/api/communication/talk/*` | runs on Nextcloud Talk today; internal-chat replacement planned (`docs/FAMILY_CHAT_PLAN.md`) |
| Shared chat parts and sending with an effect | Implemented | ui, gateway | `components/conversation/`, `chat_effects.py`; `docs/CONVERSATION_LIBRARY.md` | family and private chat draw with the same parts; hearts, confetti, fireworks or a glow by holding send; sealed in the private chat |
| @Jarvis answers in chat | Implemented | execution, gateway | `talk.py` (Redis-claimed, room context) | — |
| Typed chat envelope + post_card | Implemented | execution, ui | `_encode_envelope`, `EnvelopeBody.tsx` | — |
| Admin identity switching in chat | Implemented | gateway | `SendAsSelector.tsx` | admin-only |
| Phone notifications for new messages | Implemented | gateway | `chat_notify.py` | self-hosted ntfy; no outside push service |
| Offline BLE chat (mesh hand-off) | Implemented | gateway | `family_mesh.py` (`/api/family-mesh/*`), sealed AES-256-GCM envelopes (`common/sealed.py`) | parents' E2EE private chats stay online-only |
| Offline snapshot for phones that pass it on | Implemented | gateway | `offline_cache.py` (`/api/offline/snapshot`) | sealed per member; sources asked at the same time, one that is down keeps its last good item for a day |
| Memories: family photos | Implemented | execution, gateway, ui | `services/execution/photos.py`; `memories_routes.py`; `components/memories/` | pictures and videos; a video plays in pieces from an address signed for one person and one file (`/api/memories/videos/{source}/{id}`); its still needs a Nextcloud that makes video previews; reads the folders named in `memories_photo_folders`; nothing of Beloved or the private chat, which keep their own gallery and memories |
| Memories: stories, hearts and words | Implemented | execution, gateway, ui | `services/execution/photo_stories.py`; `photo_marks.py`; `components/memories/MemoryStories.tsx`, `PhotoViewer.tsx`; `e2e/home/memory-stories.spec.ts` | on this day, holidays through the years, this week years ago, last month, a year; chosen by date and name only, no faces are looked at; marks on one's own photos are seen by oneself only; a picture or a day can be hidden, for everyone by a parent |
| Memories: the morning's "On this day" | Implemented | gateway, telemetry, identity, ui, android | `services/gateway/memory_notice.py`; category `memories` in `notificationCategories.ts`, `PushCategories.java` | between 8 and 11, once a day, from three photos on; everybody has a switch; opens the story (`/memories?story=day`); never from hidden photos |
| Phone photo backup | Implemented, untested on a real phone | android, ui, gateway | `PhotoBackupPass.java` (what goes, when it stops), `PhotoBackupLedger.java`, `PhotoBackup.java`, `PhotoBackupWorker.java`; `components/settings/PhotoBackupPanel.tsx` (Settings, This device) | off until its owner switches it on; to one's own Nextcloud only; every file is remembered by itself, so late or older ones are not missed; belongs to who switched it on, not to whoever signs in next; an album named Beloved is neither offered nor sent; only reads from the phone |
| Memories: add photos, share with the family | Implemented | execution, gateway, ui | `services/execution/photo_uploads.py`; `POST /api/memories/photos/mine`, `/known`, `/mine/{id}/share`; `components/memories/AddPhotos.tsx` | uploads go to one's own Nextcloud account only, once, up to `PHOTO_UPLOAD_MAX_MB` (default 1024); the family gets a copy only when its owner shares it; nothing is deleted or replaced |
| Memories: family albums everybody can add to | Implemented | execution, gateway, ui | `services/execution/photo_albums.py`; `GET/POST /api/memories/albums`, `/albums/{id}`, `/albums/{id}/photos`; `components/memories/Albums.tsx`, `AlbumPage.tsx`, `AlbumPicker.tsx` | an own photo goes in as the copy the family gets, and the page says so first; taking out and deleting never touch a photo |
| Frameo picture frames | Implemented | frames, gateway, ui | `services/frames/main.py`; `services/gateway/frames_routes.py`; `components/memories/PictureFrames.tsx`, `SendToFrame.tsx`; `e2e/home/picture-frames.spec.ts` | pairs a Frameo frame via the pinned `unframeo` client, lists/renames/forgets frames, sends a picture (JPEG/PNG/WebP, EXIF-upright, max long side 2048 px, max 30 MB) with optional caption, confirms frame receipt, and queues unreachable sends on a volume for retry (up to 3 days); parents add, rename and remove frames on the Memories page, everybody signed in sends from a photo's More menu |
| Backup watch | Implemented | control_plane | `backup_watch.py`; `scripts/backup_databases.sh` | tells admins when the newest archive is missing, older than 26 hours or half the size |
| Family safety: On my way / SOS / battery alerts | Implemented | gateway, identity | `family_safety.py`, `battery_alerts.py` (15 % threshold, once/day) | rate-limited (1 SOS/min, 1 On-my-way/5 min) |
| Family member page + Guardian | Implemented | gateway, identity, ui | `member_page.py`; `FamilyMember.tsx`, `Guardian.tsx`; `docs/FAMILY_MEMBER_PAGE.md` | open items listed in that doc's "Not built" section |
| Shared calendar (Nextcloud/Skylight/iCal) | Implemented | execution, gateway | `handlers/calendar.py`, `leave_by.py`; `docs/CALENDAR.md` | RECURRENCE-ID per-occurrence overrides not handled; planned Jarvis OS access model (family/member profile permissions, provider-neutral private MailCow/SOGo/Nextcloud/Graph calendars, cross-source dedupe) not yet implemented - see `docs/CALENDAR.md` |
| Notes (Keep-style over Nextcloud) | Implemented | execution, gateway | `handlers/note.py`; `docs/NOTES.md` | attachments need a connection |
| Household to-do lists (HA to-do) | Implemented | gateway, ui | `todo_routes.py`; `pages/Lists.tsx` | separate from the recipe shopping list by design |
| Recipes, meal plan, shopping list, imports | Implemented | execution, gateway | `handlers/meal_plan.py`, `recipe_import.py`; week suggestions with nutrition targets (`WeeklyDinners.tsx`); `docs/RECIPES.md` | Skylight write paths never live-verified; Wikibooks Cookbook import optional/open |
| Family cookbook (shared shelf + suggestions) | Implemented | gateway | `cookbook.py` | — |
| Family games in chat (trivia, memory, Bible trivia) | Implemented | execution | `handlers/family_games.py`, `bible_trivia_bank.py` | `FAMILY_GAMES_ENABLED` gate (default on); one game per room |
| Family game nights (schedule/invite/RSVP) | Implemented | execution, gateway | `handlers/game_nights.py`; `/api/family/game-nights*` | — |
| Quiz nights: scheduled game nights played in teams | Implemented | execution, gateway, ui | `handlers/game_nights.py` (`mode: "quiz"`, `teams`, `score`/`leaderboard` actions); `/api/family/game-nights/{id}/score` + `/leaderboard`; `FamilyGames.tsx` teams field + team standings | teams are the organiser's lists (no auto-roster); points are trust-based (+1 taps), no per-question scoring yet |
| Draw together + improve pass | Implemented | ui, gateway | `DrawCanvas.tsx`, `drawing.py`, `handlers/image_edit.py` | board state in memory, lost on gateway restart |
| Make music (songs) | Implemented | gateway | `/api/music/songs`; `MakeMusic.tsx` | requires `ALPACA_AUDIO_URL` |
| Calls (WebRTC drop-in, TURN) | Implemented | gateway, ui, Android | `calls.py`; `FamilyCalls.tsx`; `lib/callVerify.ts` | rooms in memory; TURN env required |
| Video call screen: full screen on phones and tablets, Hang up never covered, clear Answer and Reconnecting | Implemented | ui | `CallContext.tsx`; `e2e/calls/video-call-layout.spec.ts` | draggable small window and quality badge open (`docs/PENDING_TASKS.md`) |
| Achievements, points, goals, activity sharing | Implemented | geo, identity | `achievements.py` (19 badges); `docs/ACHIEVEMENTS.md` | "@Jarvis steps" chat command not built |
| Bonus stars ledger + Skylight write-through | Implemented | geo, execution | `/api/geo/stars`; `skylight_chores.py` | `skylight_stars_path` has no default (fail fast); unofficial Skylight API |
| Arcade games shelf (curated + Family Games collection) | Implemented | gateway | `/api/arcade/*`; `ArcadeGames.tsx`, `FamilyGames.tsx`; `docs/ARCADE_INTEGRATION.md` | requires `ALPACA_ARCADE_URL`/`PUBLIC_URL` |
| Family Games Android app (phones, tablets, Android TV) | Partial | family-games-app | `services/family-games-app`; workflow `family-games-app.yml`; `docs/TV_GAMES_APP.md` | not yet tried on a real Android TV |
| Arcade live rooms / party rooms / TV stage cast | Implemented | gateway | `/api/arcade/live`, `/party/rooms`, `/tvs`, `/cast` | — |
| Game encouragement notices | Implemented | gateway | `games_encouragements.py` (one warm line/day, quiet-hours aware) | — |
| Family page: calls, announcements, games and create are readable (12 px and up, whole names, nothing cut, no sideways scroll) | Implemented | ui | `services/ui/src/components/family/`; `services/ui/e2e/layout/family-labels.spec.ts` | the chat tab's list still shortens previews |
| Devices and Knowledge: labels large enough to read (12 px and up, whole names, nothing cut, no sideways scroll) | Implemented | ui | `services/ui/src/pages/Devices.tsx`; `services/ui/src/pages/KnowledgeHub.tsx`; `services/ui/src/components/knowledge/LibraryPanel.tsx`; `services/ui/e2e/layout/devices-knowledge-labels.spec.ts` | e2e hermetic tests at 100% and 130% text on 320/360/360 px viewports |
| Guests | Implemented | identity, gateway, ui | `services/chat/guests.py`; `services/gateway/guest_routes.py`; `services/ui/src/pages/Guest.tsx` (`/guest`); `services/ui/src/pages/FamilyGuests.tsx` (`/family/guests`) | Guest chat/invite flow shipped: single-use links, chat-only web app with no app-shell import, guest↔child controls, parents invite/pause/remove. Still open: showing guests in the new internal chat page (`docs/PENDING_TASKS.md`). |
| Family scores: who won most, per game, last matches, names for guests | Implemented | gateway, ui | `services/gateway/main.py` (`/api/arcade/scores`, `/api/arcade/people/{person}`); `ArcadeScores.tsx` | For every member of the household; only an administrator gives a guest a name, makes them family or joins two phones of one person. |
| Native family chat (replace Talk) | Partial | chat, gateway | `services/chat/main.py`, `services/chat/files.py` (pictures and files in the household's Nextcloud), `services/chat/importer.py` (old Talk chats), `services/chat/guests.py` (invited guests, known to the chat only); `gateway/guest_routes.py`; `gateway/chat_routes.py`; `docs/FAMILY_CHAT_PLAN.md` | Internal household chat modeled on Beloved's in-app chat; preserve all Talk features + UI improvements; Beloved excluded; 6 phases; decisions 1–5 and G1–G5 open |
| Link cards in the family chat | Implemented | gateway, ui | `services/common/link_preview.py` (shared with the private chat; no data is), `POST /api/chat/rooms/{room}/link-preview` in `services/gateway/chat_routes.py` (members only, one fetch a day per page), `services/ui/src/components/chat/ChatLinkCard.tsx`; YouTube, Vimeo, video and audio play in the card after a tap; `<address>` sends a link without one; reactions play over the message (`ReactionBurst`) | - |
| Share text and links from other apps into the family chat | Implemented | ui | `services/ui/android/app/src/main/java/com/jarvisos/app/ShareTargetPlugin.java` (`ACTION_SEND` `text/plain`, cold start and `singleTask` `onNewIntent`), `ShareTargetRules.java` (8000-character cap, plain text, one delivery per share), `services/ui/src/plugins/shareTarget.ts`, `services/ui/src/components/chat/ShareTargetHandler.tsx` and `ShareTargetSheet.tsx` (family conversations only, newest first with search), `shareTargetHandoff.ts` (text goes into the composer, nothing is sent); tests `ShareTargetRulesTest.java`, `src/plugins/shareTarget.test.ts`, `e2e/chat/share-target.spec.ts` | Text and links only, first piece of `docs/PENDING_TASKS.md`'s share work: pictures and files from other apps still open, and there is no iOS share target (the web build never offers the sheet) |
| Bring over old Talk chat files | Implemented | chat, gateway | `services/chat/main.py` (`GET /import/files/pending`, `POST /import/files`), `services/gateway/talk_import.py` (`POST /import/talk/files`), `gateway/chat_routes.py` (`POST /import/talk/files`); `docs/FAMILY_CHAT_PLAN.md` | Streams each imported message's file via a member's Nextcloud login into the household Nextcloud, linked to its message; idempotent restart; missing/refused counted with reason; private chats skipped |
| Beloved as its own parents-only app | Proposed | gateway, ui, identity | `docs/BELOVED.md`, `docs/FAMILY_CHAT_PLAN.md` | Remove Beloved from family chat surfaces; standalone parent-only app entry; existing E2EE private couple chat stays separate and invisible to children/guests |

## 5. Marriage & relationship support

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Beloved couples page (Us/Days/Today/Notes/Dates/Just us) | Implemented | gateway, ui | `beloved.py`; `BelovedPage.tsx`; `docs/BELOVED.md` | couple-only; 404 for everyone else by design; to become its own parents-only app and be removed from family chat |
| Beloved gallery: slideshow choices, albums, compare, on this day | Implemented | ui | `components/chat/PrivateGallery.tsx`; `components/gallery/`; `docs/BELOVED.md` | collage is basic (no stickers/text) |
| Living pictures: photos merged into a short film | Implemented | ui | `lib/livingPicture/`; `components/gallery/living/` | made on the device; 2 to 20 photos |
| Gallery collage: one picture made of 2 to 9 photos | Implemented (basic) | ui | `lib/collage/`; `components/gallery/collage/CollageEditor.tsx`; `components/chat/PrivateGallery.tsx` | made on the device; layouts, swap, pan/zoom, border/corners/colour; no stickers or text |
| Surprise us: a date idea picked for the couple | Implemented | ui | `components/chat/beloved/SurpriseUs.tsx` | none known |
| Private couple chat (E2EE, sealed records) | Implemented | gateway | `private_chat*.py` | server sees metadata only; remains separate inside the Beloved app, not part of family chat |
| Daily encouragements | Implemented | gateway | `beloved_encouragements.py` | once/day, quiet hours 22–07 |
| Daily study (Calibre excerpt + Bible + local model) | Implemented | gateway | `beloved_studies.py`, `beloved_study_queue.py`, `beloved_catalog.py` | needs local model + Calibre; falls back to ordinary devotion |
| Cycle support | Implemented | gateway, health | `_wife_cycle_support` (health `/cycle`, safe summary fields only) | wife opt-in; phase/tips only, never raw logs |
| Reading signals + activity log | Implemented | gateway | `/seen`, `/activity` | metadata only |
| Private chat reply reminders | Implemented | gateway | `private_chat_reminders.py`; `docs/PRIVATE_CHAT_REMINDERS.md` | question detection device-side |
| Encrypted backups / export / restore | Implemented | gateway, scripts | `private_chat_export.py`; `scripts/private_chat_backup.py`; `docs/PRIVATE_CHAT_BACKUP.md` | whole backup held in device memory when opened |
| Date nights / love notes / couple prayer requests | Implemented | ui | `lib/beloved/content.ts` (64 devotions, 66 questions, 54 date ideas) | prayers are couple-only; no household prayer feature yet |
| Just us (private couple calendar/plans) | Implemented | ui | `JustUsSection.tsx` | reminders generic on lock screen |
| Special-day reminders (Android) | Implemented | Android, ui | `BelovedRemindersPlugin.java`; `lib/beloved/reminders.ts` | device-side only |
| Children's birthdays in Beloved | Implemented | gateway, ui | `lib/beloved/children.ts` | editing changes nothing elsewhere in Jarvis |
| Privacy boundaries (admin excluded, E2EE, FLAG_SECURE) | Implemented | gateway, ui | `private_chat.is_couple`; `e2e/layout/beloved.spec.ts` | — |

## 6. Faith & Biblical worldview

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Bible reader (66 books, offline, focus mode, read-aloud) | Implemented | bible | `services/bible/main.py`; `ChapterReader.tsx`, `FocusReader.tsx`; `docs/BIBLE_STUDY.md` | — |
| Bible pages redesigned for every screen size | Implemented | ui | `pages/Bible.tsx`; `components/bible/`; `e2e/layout/every-page-bible.spec.ts` | the medal and streak icons on Progress still need polish |
| Reading plans (12) + reminders + streak freeze route | Implemented | bible | `plans.py`, `games/plans.json`, `reminders.py` | reminder quiet hours + sticky dismissal open |
| Reading-along plan groups | Implemented | bible, gateway | `models.py` (`PlanGroup`), plan-group routes, `test_bible_groups.py` | — |
| Jarvis study help (streaming ask, chips, child/teen/adult depths) | Implemented | bible | `study_ask.py`; `JarvisStudyThread.tsx` | workspace export still planned; study-aid generation + topic quizzes not built |
| Voice Bible intent routing (look up / search / explain / notes / daily / memorize / quiz) | Implemented | gateway | `services/gateway/fast_bible.py`; `docs/BIBLE_STUDY.md` phase 7 | topic quizzes not built; grounded prompts never reach the fast path |
| Bible, devotional and study questions go first | Implemented | gateway / bible | `services/gateway/messaging.py` (`BIBLE_SOURCE`); `services/bible/study_ask.py` | order at the model: emergency, voice assistant, Bible, other chats, background work; notes written ahead of time stay in the background |
| Study books import/reformat/read-aloud | Implemented | bible, storage | `epub_study.py`, `study_pdf.py`, `study_docx.py` | scanned PDFs need OCR |
| Memorization (SRS ladder, 6 sets) | Implemented | bible | `memorize.py`; `games/memory_sets.json` | timed/chain challenge modes not built |
| Quizzes/games (server-scored) | Implemented | bible | `games.py` (which_book, fill_blank, book_after, chapter_count, next_verse) | guess_the_verse / word_find / true-false not built |
| Bible trivia in family chat (174-question pool) | Implemented | execution | `bible_trivia_bank.py` + `family_games.py` | — |
| Interlinear (STEPBible) + Blue Letter Bible links | Implemented | bible | `interlinear.py`, `blb_links.py` | interlinear needs admin-imported files; BLB fallback otherwise |
| Share verse to family chat + Verse chip/banner | Implemented | ui, bible | `lib/verseShare.ts`, `VerseBanner.tsx` | — |
| Devotionals (BLB links + local + imported books, cadence) | Implemented | bible | `devotionals/` registry | BLB devotionals are deep links |
| Verse of the Day + context | Implemented | bible | `votd.py` (deterministic) | — |
| Encouragement verses + streak freeze | Partial (broken wiring) | bible, gateway, ui | service implements 4 routes (`bible/main.py`); UI calls them (`api.ts`) | gateway has no proxy routes → 404 in production; e2e mocks mask it; tracked in `docs/PENDING_TASKS.md` |
| Quiz nudges to family | Implemented | bible | `quiz_nudges.py` | one/day, consent-gated |
| Bible achievements (22 badges) | Implemented | bible, geo | `achievements.py`; banks to geo stars | — |
| Family Bible sharing (bible scope, feed) | Implemented | bible, identity | `/activity/*`; consent via identity | — |
| AI guardrails (deterministic games, validated answers, caps) | Implemented | bible | `games.py` pure functions; study-ask caps | — |
| Household prayer requests / devotion thread / scripture cards / kind-speech nudge / seasonal rhythms | Proposed | — | `docs/FAMILY_CHAT_PLAN.md` "Biblical-worldview features" | not built |
| Catechism / doctrine Q&A | Proposed | — | none | no code or doc |
| Sermon notes | Proposed | — | none (user-facing) | "sermon" appears only in trainer/Calibre contexts |

## 7. Kids, family safety & guardianship

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Roles / RBAC | Implemented | identity, gateway, execution, ui | `roles.py` (`PERMISSIONS`, `DEFAULT_ROLES`, `has_permission`); `task_permissions.py` (`tasks.*`: what Jarvis may do for someone, edited in Admin > Users > Roles); `capability_policy.py`, `guardian_readonly.py`; `docs/ROLES.md` | users/network/services pages stay admin-only |
| Household account | Implemented | identity, execution, gateway, ui | `household_account.py`: a real account for speakers and wall displays that recognise nobody, with copies of the shared logins and a role that cannot delete or change the system; `docs/ROLES.md` | |
| Device sharing between family members | Implemented | identity, execution | device-share routes; `entity_access.py` `may_control` | a shared device does not identify the speaker to the child |
| Family roles + mother/child links | Implemented | identity | `roles.py` `sync_family_role`; `_require_family_manager`, `_force_minor_activity_sharing` | minor circle sharing is locked on |
| Guardian (family member page, read-only parent view) | Implemented | gateway, ui | `member_page.py`; `Guardian.tsx`; `docs/FAMILY_MEMBER_PAGE.md` | open items in that doc |
| Screen time & earn-time rules | Implemented | common, identity, gateway, ui (Android) | `common/screen_time.py`; `ScreenRules`; `/api/screen-time/{user}/status` + `/rules`; `GuardOverlay.java` enforcement; `docs/HEALTH_HUB.md` Phase 10 | earn sources: steps/exercise/chore/max; a chore earns only after a parent confirms "Done right"; web filtering needs the next APK + a device check |
| App control (uninstall / block) | Implemented | common, ui (Android) | `screen_time.py` (`uninstall_apps`, `blocked_apps`); `DeviceOwnerGuard.java`, `DeviceOwnerRules.java` | removal needs Jarvis to be the device owner, else the server 409s |
| Device policies (OS update, VPN lockdown, Wi-Fi, CA certs) | Implemented | common, ui | `screen_time.py` (`os_update_policy`, `vpn_lockdown`, `wifi_networks`, `ca_certs`); `DevicePolicyCard.tsx` | device-owner phones only |
| Video-call checks + block | Implemented | common, ui | `screen_time.py` (`video_calls.blocked_apps`); `VideoCallsCard.tsx` | — |
| App vetting (review, stalkerware, MalwareBazaar, Common Sense) | Implemented | gateway, telemetry, common | `app_vetting_routes.py`; `telemetry/app_catalog.py`; `common/app_vetting.py`, `app_security.py`, `app_review.py`, `play_listing.py`; `docs/APP_VETTING.md` | only minors' devices report; a child never sees verdicts on their own apps; MalwareBazaar needs an abuse.ch key; Common Sense needs the hub integration |
| Content monitoring + photo/video safety scan | Implemented | telemetry | `telemetry/guardian.py`; concern-image/concern-reviews Redis keys | local model only, no cloud; "highest concern pages a parent immediately" unverified |
| A picture or video marked as a false alarm stays quiet | Implemented | telemetry, ui | `services/common/picture_match.py`; `store.known_false_alarm`; Redis `tel:false-alarms` | recognised by how it looks, also re-sent smaller or at another quality, for every child of the parent who said it; an edited or cropped copy is checked again; confirming it later undoes it |
| Weekly guardian recap | Partial | common, gateway | `common/guardian_recap.py`; `/api/guardian/recap/{user}` | recap exists; immediate paging on top concerns not verified |
| Recommendation lanes (music/video/podcast/book/game/activity) | Implemented | common, gateway, identity | `common/*_recommendations.py`; lane routes; `SuggestionLanesControls.tsx` | — |
| Prayer / guidance / talk journal | Implemented | common, identity, ui | `common/guidance.py`; `GuardianNote`; `GuidanceCard.tsx`, `JournalCard.tsx`, `TalkRequestCard.tsx` | Jarvis drafts; a parent reviews before anything is sent |
| Parent rings child's phone | Implemented | gateway, ui | `family_safety.py` `POST /api/guardian/find-phone/{user}`; `FindPhoneCard.test.tsx` | — |
| App tamper resistance | Partial | ui (Android), gateway | `GuardAdminReceiver.java`, `GuardService.java`, `GuardOverlay.java`, `BootReceiver.java`; `guard_tamper` | split-screen / multi-user detection unverified |
| MDM (Android + ESPHome companion nodes) | Implemented | gateway, identity | `mdm.py` (Android flows; ESPHome OTA / workspace flash / validate); `docs/MDM.md` | queued notices wait for the next check-in; single global build; wipe needs device owner + confirm |
| Windows lock screen / Windows Guard | Partial | agent (`jarvis-guard`), gateway, CI | `agent/jarvis-guard/` (agent, service, lock enforcer, overlay, tray + xunit tests); gateway `/api/app-updates/windows*`; `.github/workflows/windows-build.yml` (test, publish, PE gate, Inno Setup, GitHub Release); `docs/WINDOWS_LOCK_SCREEN.md` | code signing + agent-side updater missing; never run on a real PC |
| Entity protection (locked entities) | Implemented | identity, execution | `entity_access.py`; identity protected-entity routes; `common/last_known_good.py`; `docs/ENTITY_PROTECTION.md` | rename rebind, assignment visibility, structured lock-change audit not started |
| Family safety alerts (SOS, On my way, battery) | Implemented | gateway, identity | `family_safety.py`, `battery_alerts.py` | rate-limited |
| Offline screen-time guard | Implemented | gateway, ui | `offline_guard.py` | — |
| Location / geofencing / presence | Implemented | geo, identity | `services/geo/main.py` (`_geofence_alert_on`); identity geofence alerts; `GeofenceAlertsCard.tsx`; `docs/GEO_SERVICE.md` | needs "Allow all the time" or trips never form; presence batching window 90 s |
| Person watches (one-shot "keep an eye on X") | Implemented | geo | `geo/person_watches.py`; `/person-watches` | one-shot; expires the day after |
| BLE proximity / travelling together | Implemented | geo, ui | `geo/proximity.py`; `/proximity/*`; `NearbyChildCard.tsx` | band only (next to you / same room / nearby), never metres |
| Meetup, driving events, heading | Implemented | geo | `/meetup`, `/driving-events`, `/people/{user}/heading`, `/day`, `/driving`, `/city-name`, `/places/nearby` | no dedicated doc until this audit |
| Digital wellbeing + Jarvis-use cards | Implemented | health, common, ui (Android) | `DigitalWellbeingCard.tsx` + `PhoneUsagePlugin.java` (Android-only); `common/jarvis_use.py` (`/api/activity/use`) | only derived counts leave the device |
| Sharing follows family roles | Implemented | health, identity | minor cycle/fasting/digital writes get 422s; `roles.MINOR_FAMILY_ROLES`; `test_kid_mode_forced.py`, `test_fasting_share_roles.py` | — |
| Raw-data visibility (parents only) | Implemented | identity, execution | `may_view_raw_data`; `/api/internal/may-view-raw`; `room_presence.py` | — |
| Age-appropriate study depths + reading level | Implemented | bible, identity, gateway, ui | `study_ask.py` child/teen/adult depths; `identity/persona.py`; `ReadingLevelPicker` | chosen by a parent only, never a filter |
| Safe-search for video | Implemented | execution | `video_safety.py` (strict for minors/unknown speakers) | — |
| Homework helper / stories / education | Proposed | — | none found | — |
| Parent alerts for kids' requests | Partial | gateway | guardian notices | family-chat surface for kids' requests is proposed only |

## 8. Health & wellness

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Health Hub profiles + open metric store | Implemented | health | `GET/PUT /profile`; `/metrics/catalog`, `POST /metrics` (batch ≤500, source-tagged, idempotent); `docs/HEALTH_HUB.md` | the metric store is the Health Connect / wearable door |
| Sleep + readiness | Implemented | health | `/sleep` routes + `scoring.sleep_score`; `/checkins`; `ReadinessCard.tsx` | readiness needs signals, else no score |
| Nutrition logging + food data | Implemented | health | `/food`, `/nutrition/day`, `/nutrition/history`, `/food/search`, `/food/estimate`, `/food/barcode/{code}`; `food_seed.py` (USDA seed + Open Food Facts) | minors get guidance-only ranges, never a deficit; seed missing → OFF only |
| Photo / voice food logging | Implemented | health, ui | `/food/estimate`; `VoiceFoodDraft.tsx` | drafts are editable before saving |
| Steps (native pedometer, fusion, ranges, goals) | Implemented | Android, geo | `StepCounterPlugin.java` + ledger/sync; geo `POST /steps` (0–200000 guard), `/steps/sources`, `/steps/ranges`; goal + weekly notices (`health_notices.py`); `docs/HEALTH_STEPS.md` | distance is a stride estimate, not GPS; fusion takes MAX across sources, never sum; late-filled days never announce |
| Workouts + auto-detect | Implemented | geo, gateway | `/workouts`, `/start`, `/active`, `/stop`, `/{id}/route`, `/workouts/import`; `auto_workouts.py` | GPS speeds only — mtb/dirt/horseback need a manual start |
| Health Connect import | Partial (built, unconfirmed) | ui (Android), health, geo | `HealthConnectPlugin.java`, `HealthConnectReader.kt`, sync classes; health `POST /sleep` `/metrics`; geo `/workouts/import` | needs an APK build + real-device check (`docs/HEALTH_HUB.md` box deliberately unchecked) |
| Cycle tracker | Implemented | health | `cycle.py`; `/cycle*` routes; `CycleCard.tsx`; `docs/design/CYCLE_TRACKER.md` | panel only for sex=female; fertile windows deliberately NOT predicted |
| Clinician summary (print or save) | Implemented | health, gateway, ui | `health/clinician.py`; `/clinician-export`, `/clinician-export/consent`; `ClinicianSummaryCard.tsx`, `lib/clinicianDocument.ts` | off by default; cycle data needs its own switch; sent to nobody |
| Fasting (incl. tradition-aware) | Implemented | health | `fasting.py`, `fasting_traditions.py`, `fasting_notices.py` reminder loop | adults only; a minor is refused |
| Recipes / meal plan / shopping list | Partial (ownership split) | gateway, ui, health, execution | gateway `cookbook.py` (`/api/recipes/cookbook/*`); UI `mealPlanStore.ts` / `shoppingListStore.ts` write Nextcloud markdown notes from the browser; health owns `/recipes/rating`, `/made`, `/rename`, `/stats` + `recipe_estimate.py`; `docs/RECIPES.md` | meal plan + shopping list are NOT server-owned state; optional daily calorie/protein targets open |
| Family challenges | Implemented | health, ui | `/challenges` routes; `FamilyChallengeCard.tsx`; `challenges.py` (water_days, sleep_days, cook_nights, step_days) | veg-servings kind not built — logged food keeps no category to count from |
| Micro-lessons, streaks, cheers | Implemented | health, common | `streaks.py`; `/streaks`, `/cheers`; forgiving by design (`common/streaks.py`) | — |
| Weekly digest | Implemented | health, ui | `weekly.py`; `/weekly`; `WeeklyDigestCard.tsx` | — |
| Coaching / goals / reminders | Partial | health, gateway, ui | weekly goals real (`/goals`, `goals.py`); "chat answers" live in the gateway agent loop; daily reminders are ordinary timers (`CoachCard.tsx`, `lib/healthReminders.ts`) | health exposes NO `/coach`, `/reminders`, or `/lessons` endpoints; medication / visit notes not built |
| Family sharing + privacy | Implemented | health, identity | `GET/PUT /shares`, `GET /family`; scopes sleep/nutrition/cycle/digital/fasting; `UserActivitySharing` | off by default; cycle projection shares at most phase/next-period, never flow/symptoms/notes |
| Account export (health) | Implemented | health, geo, identity | `/export`; `account_export.py` (each service); `test_health_account_export.py` | sharing grants/cheers exported for reading, never restored |
| Dashboard grid + metric detail | Implemented | ui | `DashboardGrid`, `MetricDetailCards`; `lib/healthDashboard.ts`; `/fitness`, `/fitness/:metric` | the UI router redirects `/health` → `/fitness` |
| Family activity feed + AI trends | Implemented | geo, ui | `/activity/summary`, `/activity/feed`; `/trends/activity` + `/analyze` (opt-in, per-user lock); `FamilyActivityCard.tsx` | feed is opt-in, private by default |
| Android health widget | Implemented (needs device check) | ui (Android) | `HealthWidget.java`, `HealthTodayWidget.java` | built; real-device verification pending |

## 9. Home, media & devices

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| HomeHub (replaces Home Assistant) | Implemented | homehub | serves HA's own REST+WS API on `:8123` with the same ids/tokens/URLs, so ~50 call sites keep working (`services/common/ha_redirect.py`); `services/homehub/README.md`, `docs/DEVICE_CAPABILITIES.md` | — |
| KV cache for settings reads | Implemented | homehub | `services/homehub/store.py` (`_kv_cache`, `get_kv`, `set_kv`); reading a setting takes no lock and no database | — |
| HA-outage fallbacks | Implemented | execution | `hardware_router.py`, `direct_announce.py`, `ha_snapshot.py`, `tv_direct.py`; `docs/HA_OUTAGE.md` | locks/alarm panels/garage HA-only by design; HA Assist dependency |
| Entity auto-registration + prune/restore | Implemented | homehub | `core.py` (`ensure_device`/`ensure_entity`, `gone_entities`), `prune.py`; `/hub/prune/plan`, `/hub/prune/restore`, `/hub/prune/undo` | stale rows are found by the integration but removed by a person |
| Music Assistant integration (per-user + household) | Implemented | gateway, identity | `ma_ws_client.py`, `ma_allowlist.py` (49 commands), `ma_scope.py`; `docs/MEDIA_PLAYER.md` | MA tokens expire after 1 yr, no auto-renewal |
| Audiobookshelf (session HLS, progress, podcasts) | Implemented | gateway, execution | `abs_client.py`, `abs_podcasts.py`, `handlers/audiobookshelf.py` | ABS 2.x session-only; cold transcode can 504 |
| Audiobookshelf admin accounts (people beside server accounts, plan-first set-up) | Partial | gateway, ui | `services/gateway/abs_accounts.py`, `/admin/audiobookshelf` (`AdminAudiobookshelf.tsx`) | first piece only: view + link same-name + plan/confirm set-up with per-person random password and Try again; no password reset/library choice/role-based self-link, no usage/logs |
| Audiobookshelf admin account turn off/on and password reset | Shipped (first piece) | gateway, ui | `services/gateway/abs_accounts.py` (POST active/password), `AdminAudiobookshelf.tsx` | admin-only server-enforced; root/Jarvis-used account cannot be turned off; password random, shown once, not logged/stored; linked household token kept; audited without password |
| Audiobookshelf household connection (address + admin key, tested before save) | Implemented | gateway, identity, ui | `services/identity/abs_setup.py`, `services/gateway/abs_accounts.py` (`/api/media/audiobookshelf/admin/connection*`); `/admin/audiobookshelf` (`AbsConnectionCard.tsx` via `lib/abs.ts`) | address reachable + key belongs to an admin, else not saved with plain words; key encrypted in Identity, never shown again; server version best-effort; admins only |
| Calibre library (WebDAV → read-only RAG index, citations, read-aloud) | Implemented | storage, rag, execution | `providers_impl/calibre.py`, `calibre_client.py`; `docs/CALIBRE_LIBRARY.md` | read-only; needs `calibre_library_path` + Nextcloud login |
| Unified media endpoints + contract tests | Implemented | gateway, ui | `/api/media/*`; `media_models.py`; schema drift guard; `docs/MEDIA_PLAYER.md` | — |
| Playback-target resolution (capability-aware, RBAC-safe) | Implemented | execution | `playback_target.py`, `capability_index.py`; `docs/MEDIA_PLAYBACK_TARGETS.md` | no-op without capability index |
| Search everywhere (MA + ABS + YouTube + Calibre) | Implemented | execution, gateway | `media_finder.py`, `fast_media.py` | yt-dlp dependency; 0.85 threshold |
| Video app: YouTube + multi-platform internal subscriptions + on-request cache | Proposed | video (new), gateway, execution, ui | `docs/VIDEO_APP_PLAN.md` | planning only; execution has yt-dlp search/play and `video_safety`, but no video library, subscriptions, or persistent cache |
| Cast / TV / video brand handlers + remote keys | Implemented | execution, homehub | `handlers/{android_tv,roku,samsung,video,tv_stage}.py`, `tv_direct.py`; homehub drivers `androidtv_remote.py`, `roku.py`, `samsungtv.py`, `webostv.py`, `cast.py`, `dlna_dmr.py` (`STANDARD_REMOTE_KEYS`) | brand handlers fall back when entity lacks feature bit; real-device key names unverified (`docs/DEVICE_CAPABILITIES.md`) |
| Multi-room audio (join/unjoin, group volume) | Implemented | execution, gateway | MA allowlist group commands | manual multi-room check unchecked (`docs/MEDIA_OVERHAUL.md` §9.4) |
| Web player (Sendspin + MA control WS proxy) | Implemented | gateway, ui | `/api/sendspin`, `/api/ma-jsonrpc`; `lib/maWebPlayer.ts` | takes the room it was last played in (`homehub/web_player_rooms.py`) |
| Signed media tokens | Implemented | gateway, shared | `shared/media_token.py`; `POST /api/media/token` | 1 h UI / 12 h device TTL; secret falls back to `INTERNAL_SECRET` |
| Media events SSE hub | Implemented | gateway | `media_events.py` | stops after 60 s without listeners |
| Android background playback + native hand-off | Partial | ui (Android) | `MediaPlaybackService.java`, `NativeSendspinPlayer`; `docs/MEDIA_OVERHAUL.md` P8 | emulator-verified only; real-phone checks pending |
| Media UI overhaul | Implemented (phases 3–7) | ui | `features/media/*`, `Remote.tsx`, `MediaPlayerContext.tsx`; `docs/MEDIA_OVERHAUL_QA.md` (53/53 PASS) | phase 8 device checklist + phase 9 release open |
| Cameras (controls, recording, feature discovery) | Implemented | homehub | `camera_controls.py`, `camera_recording.py`, `camera_recording_api.py`; go2rtc container | PTZ not implemented (no PTZ in `reolink.py`; none of the household cameras is PTZ); Reolink/ESP32 feature discovery |
| Covers, doors, garage | Implemented | homehub | `switch_as_x.py` (template cover / momentary / device_class garage), `esphome.py` covers | a pulse-relay-only opener needs a template cover flashed |
| Lights + climate | Implemented | homehub | drivers `wiz.py`, `matter.py`, `esphome.py`, `homekit.py` (HAP characteristics → climate) | — |
| Presence / BLE room detection | Implemented | homehub, execution | `bluetooth_presence.py`, `bluetooth.py`; `room_presence.py` (`sensor.<phone>_room` from device trackers) | only the segment HomeHub is on is heard unless the router reflects mDNS between VLANs |
| mDNS device identification + router syslog / per-device DNS | Implemented | control_plane, homehub, gateway | `mdns_peers.py`, `router_syslog.py` (port 5514), `router.db`; `discovery_api.py` `/api/network/mdns`; `network_ua.py` | encrypted DNS is invisible; identifies guests too (no app/login needed) |
| Garden / plant care | Implemented | garden, gateway, execution | `garden/main.py` (70+ routes: species, plants, care, harvest, plans, pantry batches, hardware discover/bindings, valve run); `weather_care.py` rain interlock; `notices.py` digest; gateway `fast_garden.py`, `garden_assist.py`, `garden_vision.py`, `garden_recipes.py`; execution `vision_ocr.py` plant identify/diagnose; `docs/PLANT_CARE.md` | garden holds no Nextcloud creds (photos go through execution); weather hooks pause uncovered beds |
| Herb tracker and traditional preparations | Implemented | garden, gateway, ui | `garden/herbal_guide.py`, `herbal_remedies.json` (harvest windows, preparation steps, cautions with source), herbal batches in `garden/main.py`, `gateway/garden_routes.py`; Garden page, Herbal section (`HerbalPanel.tsx`): ready to pick, shelf jars with level, make a batch, use and undo | - |
| Preserving tools | Implemented | garden, gateway, ui | `garden/preservation_tools.py`, `preservation_combos.json` (published USDA and NCHFP tables), `/preservation/*` in `garden/main.py` and `gateway/garden_routes.py`; Garden page, Preserve section (`components/garden/preserving/`) | canning by household height with steps, timers and seal reminder; fermentation, drying, tinctures and oils, supplies; see `docs/PRESERVING.md` |
| Seedlings | Implemented | garden, gateway, ui | `seed_starts` and `garden/seed_advisor.py`; `/seed-starts/*` and `/seed-advisor/*` in `garden/main.py` and `gateway/garden_routes.py`; Garden page, Seeds section (`components/garden/SeedlingsPanel.tsx`) | each batch from sowing to the garden with real against expected sprouting, one tap to add it to the plants, and what is good to sow now by zone and frost dates, north and south of the equator |
| Energy dashboard (grid/solar/battery/gas, per-circuit, device consumption) | Implemented | homehub, ui | `energy.py` (imports HA energy prefs), `srp_energy.py`, `emporia.py` (per-circuit W/kW/kWh), `tasmota.py`/`wiz.py` power sensors; `pages/Energy.tsx` | depends on HA/homehub energy sensors being configured |
| Device capabilities index | Implemented | homehub, execution | `capabilities.py`; `docs/DEVICE_CAPABILITIES.md` | — |
| Matter / Thread | Partial | matter-server, homehub | matter-server container (host network); homehub matter references | onboarding UX not documented/verified |
| Sound recognition (smoke/CO/glass/baby/water) | Implemented | homehub | `sound_guard.py` (15 s corroboration); `sound_router.py` announces and tells phones; `tests/test_sound_guard_classification.py` | a notice counts only when it got through; an emergency one is sent again if it failed |
| Weather (alerts, events bus, quiet-hours notices) | Implemented | gateway, execution | `weather_routes.py`, `weather_bus.py`, `weather_metrics.py`; `docs/WEATHER.md` | public api.open-meteo.com unless `weather_api_url` points at a self-hosted instance; quiet hours apply to weather notices only |
| Network device tracking | Partial | control_plane, homehub, telemetry | canonical registry: `control_plane/network_devices.py` (`router.db`; OUI/UA/mDNS/DHCP/DNS/hostname ID); derived preference store: `homehub/registries.py` (`/hub/network_devices`, arrival/departure notify/email config); `telemetry/device_tracker.py` (wired into telemetry's lifecycle) emits `device_arrival`/`device_departure` on the `automation:events` Redis stream; `docs/NETWORK.md`, `docs/NETWORK_DEVICE_TRACKING.md` | ownership split documented (canonical vs. derived) and the Redis `device:registry:` duplicate retired; the automation service does not consume `automation:events` for device triggers yet |
| Mail platform: MailCow, Jarvis Email Client, IMAP/SMTP, Outlook Graph | Partial (dead stub; plan approved) | new mail service, identity, gateway, ui, automation, control_plane | `services/email/main.py` (no FastAPI app, no Dockerfile, not in compose); gateway `email_routes.py` proxies to missing routes; identity already has MailCow fields/discovery; `docs/MAIL_PLATFORM_PLAN.md` | Decision made 2026-12-20: build MailCow-first platform (link/manage existing accounts), first-class Jarvis Email Client frontend, generic IMAP/SMTP, cloud Outlook/Exchange Online Graph OAuth2 (no on-prem/EWS), admin MailCow config/logs/spam, mail automations, opt-in private insights; no mail service/client/admin UI yet - tracked in `docs/PENDING_TASKS.md` |
| Mail setup: connection test, settings finder, MailCow linking | Implemented | mail, identity, gateway, ui | `mail/checks.py`, `mail/discover.py`, `mail/mailcow.py`, `mail/setup_routes.py`, `mail/netguard.py`; `identity/mail_setup.py`; `MailAccountForm.tsx`, `MailcowLink.tsx`, `MailcowConnectionCard.tsx` | POP3 and ManageSieve are tested but not used by the mail client; creating mailboxes is in PENDING_TASKS |
| MailCow overview for admins (the numbers: mailboxes, domains, queue, quarantine, services, disk, version, last sign-ins) | Implemented | mail, gateway, ui | `mail/mailcow.py` (`domains`, `mail_queue`, `quarantine`, `containers`, `vmail` reads); `mail/setup_routes.py` `GET /mailcow/overview`; gateway `mail_routes.py`; `MailcowOverviewCard.tsx` | read-only counts, never mail content or keys; a failing part shows as unavailable with its reason; history charts are in PENDING_TASKS |
| MailCow logs for admins (newest lines per part, filter by level/words) | Implemented | mail, gateway, ui | `mail/mailcow.py` (`logs`, `normalize_logs`, redacts addresses); `mail/setup_routes.py` `GET /mailcow/logs`; gateway `mail_routes.py` `GET /api/mail/mailcow/logs`; `MailcowLogsSection.tsx` in `MailcowOverviewCard.tsx` | admin-only; parts: mail delivery, mail boxes, spam filter, sign-in blocks; max 200 lines; addresses shortened, no subject/body content; not connected/error states in plain words |
| Mail actions: mark read/unread, star/unstar, move, archive, delete | Implemented | mail, gateway, ui | `services/mail/adapter.py` (`apply_action`), `services/mail/main.py` (`POST /messages/actions`), `services/gateway/mail_routes.py` (proxy), `services/ui/src/lib/mail.ts` (`actOnMail`), `services/ui/src/pages/Mail.tsx`, `services/ui/src/components/mail/MailMessageList.tsx`, `services/ui/src/components/mail/MailReadingPane.tsx`; `services/mail/tests/test_actions.py` | undo for move, archive and delete works through each message's new number in the folder it went to; deleting from the trash is for good and asks first |
| ESPHome OTA / satellite fleet | Implemented | esphome, homehub | esphome container; `docs/ECHO_SATELLITES.md`, `docs/ECHO_FLASHING.md` | flashing limited to known boards |
| Robot vacuum (Roborock) | Implemented | homehub | `drivers/roborock.py` (vacuum, segments, maps, consumables, DND) | saved maps are drawn only if the library holds the picture |
| Scenes / hunches | Proposed | — | none found | — |

## 10. Platform, trust & operations

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Identity / auth / strict resolution (no anonymous fallback) | Implemented | identity, gateway | `/api/auth/login`, `/api/resolve`, `validate-api-key`; `docs/api_reference.md` | no fingerprint sign-in |
| Unified login / linked accounts | Implemented | identity, homehub | `LINK_PROVIDERS=("spotify",)`, `common/spotify.py` | Spotify is a linked read-only account; no general OAuth surface |
| Per-user credentials + shared grants | Implemented | identity | credential-shares GET/PUT; `_resolve_service_creds`; `docs/PER_USER_CREDENTIALS.md` | MA/ABS fall back to household default by design; grant audit is app-log only |
| RBAC / entity protection | Implemented | identity, execution, gateway | `entity_access.py`; `docs/ENTITY_PROTECTION.md`, `docs/ROLES.md` | see §7 gaps |
| Push notifications (ntfy, categories, teen locks, callbacks) | Implemented | telemetry, identity, gateway | `notices.py`, `push_routes.py`, `push_callbacks.py`; `docs/PUSH.md` | single public proxy shares one ntfy visitor limit; no Google push by design |
| Backups / encryption (Fernet at rest, key rotation, export) | Implemented (DB backup manual) | identity, scripts | `backup_databases.sh`, `rotate_fernet_key.sh`; `docs/KEY_ROTATION.md`, `docs/ACCOUNT_EXPORT.md` | no in-stack backup job; `INTERNAL_SECRET` rotation not automated |
| Audit / logging (central log, 90-day audit stream, alerts) | Implemented | logging, identity, gateway | `identity/audit.py`, `/api/admin/audit`, `error_alerts.py`; `docs/LOGGING_SERVICE.md` | credential-share grants app-logged only |
| Fault list (each problem once, notices for lasting errors, Known / Solved / Open again) | Implemented | logging, gateway, ui | `services/logging/faults.py`; `/api/admin/faults`; Admin, Database & Audit; `docs/BACKGROUND_JOBS.md` | a person decides what is known; no link to a Curator job yet |
| Offline / local-first (sealed snapshots, BLE relay, offline guard) | Implemented | gateway, ui | `offline_cache.py`, `offline_relay.py`, `family_mesh.py` | no dedicated doc yet |
| Automation event bus | Implemented | automation, execution | Redis scheduler + `weather_bus.py` | timers reach 4 allowlisted services only |
| Observability (readiness board, probes, control-plane monitoring) | Implemented | gateway, telemetry, control_plane | `readiness.py`, `service_probes.py`, `monitored.py`, `disk_alerts.py` | readiness label-driven from compose |
| Onboarding / auto-provisioning | Implemented | identity | `onboarding.py` (best-effort, non-fatal) | best-effort only |
| DNS | Implemented | dns | `services/dns/main.py`; `docs/DNS_SERVICE.md` | UDP/A only |
| Caddy front door + cross-network bridge | Implemented | caddy | `Caddyfile`; `docs/CADDY_CROSS_NETWORK_IMPLEMENTATION.md` | 8443 published but no 443 site defined |
| Control plane (containers, updates, reaper, OSRM, alerts) | Implemented | control_plane | `main.py`, `registry.py`, `recreate.py`; `docs/CONTROL_PLANE_SERVICE.md` | privileged + Docker socket (acknowledged in doc) |
| Background / heavy jobs | Implemented | gateway, control_plane | `background_worker.py`; `scripts/run_heavy_job.sh`; `docs/BACKGROUND_JOBS.md`, `docs/HEAVY_JOBS.md` | heavy capped 2 CPU / 4 GB |
| Mobile OTA (bundle + APK, self-update) | Implemented | gateway, ui, CI | `apk_manifest.py`, `lib/appUpdater.ts`; `docs/MOBILE_OTA_UPDATES.md` | self-signed APK; one-time "install unknown apps" |
| Windows Jarvis for family PCs (desktop client + Jarvis Guard suite) | Proposed | desktop shell (new), gateway, identity, ui, `jarvis-guard` | `docs/WINDOWS_CLIENT_PLAN.md` | planning only; primary target is parent-owned child PCs with mandatory Guard enforcement (limits/apps/web filter/tamper/ask-parent); today `jarvis-guard` and browser access exist separately, no packaged suite |
| Jarvis OS (local-first, Biblical-worldview apps + shared family brain/collab suite) | Partial | Android + ui + gateway + existing services + new domain services | `docs/JARVIS_OS.md` | umbrella product goal, already in progress; three roles: replacement suite for notes, mail, assistant, chat, games, storage, media, books, podcasts, creation, programming, graphics, 3D/printing, R&D, writing, Bible study; shared family brain across voice/HomeHub/RAG/memory/routines/media/workspaces/health/devices; collaboration suite for chat/notes/projects/study/media/games/files/Guardian workflows; each category needs its own plan + parity gate; existing pieces include Android app/voice/Guard/offline primitives, HomeHub, Bible, media, workspace, RAG, family hub/games, and notes over Nextcloud |
| Spelling and grammar while typing in mail and Workspaces documents: underlines, the reason, suggestions, my words, on and off | Implemented | ui | `lib/writingHelp/`; `components/writing/SpellingCard.tsx`; `MarkdownEditor.tsx` | runs on the device, no text is sent; American English; documents need a browser with CSS highlights. Grammar: Harper (`grammar.ts`, `grammarWorker.ts`), a file of 8 MB from the own server, fetched once when somebody writes and not part of the phone app's update; tone, style and dialect are never marked; it knows many common faults, not all |
| Spelling and "Improve my text" in the mail composer | Implemented | ui, gateway, mail | `lib/writingHelp/useTextareaSpelling.ts`; `services/ui/src/pages/Mail.tsx`; `services/gateway/mail_routes.py` (`POST /api/mail/improve`) | underlines quoted-mail-safe mistakes; improve uses the local model with PRIORITY_LOW, returns marked changes with Use this / Keep mine / undo; names/numbers/dates/links are protected and text is never logged |
| Spelling and "Improve my text" in the Workspaces document editors | Implemented | ui, gateway, workspace | `lib/writingHelp/` (shared with mail); `components/workspace/viewers/MarkdownEditor.tsx`, `OfficeEditor.tsx`; `services/gateway/writing_help_routes.py` (`POST /api/documents/improve`) | shared library with mail; underlines + suggestions on device; improve button in editor header; only the changed words are replaced, so headings, lists, bold and links stay; one change, all or none, with undo; at most 12,000 letters at once |
| My way of writing (personal style voice, first piece) | Implemented | identity, gateway, ui, mail | `identity/models.py` (`UserWritingVoice`), `identity/main.py` (`/api/writing-voice`); `gateway/writing_voice_routes.py` (`/api/writing/voice`, learn); `gateway/writing_help.py` (style description passed as marked data, not instructions); `components/writing/WritingVoice.tsx` | per person, off by default, max 800 chars; shared/default logins refused; learn drafts from newest 30 sent messages (only the person's own words, without quoted or forwarded mail and signatures; names, numbers, links and addresses become placeholders) on local model only and is saved only when asked; admin cannot read another person; does not learn from documents yet |
| Word and OpenDocument texts in Workspaces | Implemented | ui | `lib/officeText/` (`surface.ts`, `docx.ts`, `odt.ts`); `components/workspace/viewers/OfficeEditor.tsx` | headings, lists, tables, pictures, links and footnotes are shown; saving writes only the changed words, so everything else stays in the file as it was; unsaved words survive other tabs and pages; spreadsheets and slides are only to read |
| Workspaces for everyday work: terminal and editor take a phone keyboard exactly, own dialogs for names, tables, saving to the device | Implemented | ui | `lib/phoneKeyboard.ts`, `components/editor/CodeEditor.tsx`, `components/ui/askText.tsx`, `lib/saveFile.ts`; `e2e/workspaces/everyday.spec.ts`; `docs/WORKSPACE_STUDIO.md` | a spreadsheet (`.xlsx`) can be read, not changed |
| Readable labels in Workspaces (no text smaller than 12 px) | Implemented | ui | `pages/Workspaces.tsx`, `components/workspace/*.tsx`, `components/workspace/chat/*.tsx`, `components/workspace/review/*.tsx`; `e2e/workspaces/readable-labels.spec.ts` | fixed-size 8-11 px labels replaced with normal text classes; long names wrap instead of being cut; checked at normal and 130% text |
| Preview of every kind of file in Workspaces and mission files (PDF, Office, OpenDocument, pictures, sound, video, ZIP, code) | Implemented | ui | `lib/filePreview.ts`, `components/workspace/viewers/FilePreview.tsx`, `PdfViewer.tsx`, `FilePreviewWindow.tsx`; `docs/WORKSPACE_STUDIO.md` | slides show their words, not their design; old .doc/.xls/.ppt and HEIC explain themselves; the phone app gets it with its next update |
| Workspace chat waits in line, says why, goes on with the page closed, and has Try again | Implemented | gateway, ui | `turn_wait.py`, `workspace_chat.py`; `components/workspace/chat/`; `docs/WORKSPACE_STUDIO.md` | waits at most 30 minutes; a gateway restart ends a waiting turn (Try again stays) |
| Workspace media: pictures, narration, music and animations | Implemented | gateway | `studio/media.py`, `studio/actions.py`; tools `StudioImageRequest`, `StudioNarrationRequest`, `StudioMusicRequest`, `StudioAnimationRequest`; `docs/WORKSPACE_STUDIO.md` | Made by Alpaca's studios and kept in `assets/` with the prompt; needs `alpaca_web_url` |
| Workspace modes: Everything, Music, Writing, Code, Pictures, Slides, Games | Implemented | workspace_runtime, gateway, ui | `PUT /api/workspaces/{id}/mode`; `lib/workspaceModes.ts`; `components/workspace/ModePicker.tsx`; `e2e/workspaces/modes.spec.ts` | the mode only decides what comes first: one main button, the order in Tools, questions to ask and a hint for the assistant; files, chats, open tabs and unsaved words stay; until someone chooses, the files suggest a mode; anyone who may write in the workspace may choose |
| Workspaces as a music studio: songs with own words, one part sung again, other style, longer, taken apart, instrument or band added, several versions with the words that can be made out in each, chords and sheet music that can be corrected bar by bar, podcasts in lifelike voices with music, changed line by line, mixing desk; every finished work keeps its steps, settings and words next to it | Implemented | gateway, ui | `studio/music.py`, `studio/steps.py`, `studio/actions.py`; tools `StudioSongRequest`, `StudioSongChangeRequest`, `StudioSongMixRequest`, `StudioSheetsEditRequest`; `components/workspace/music/`, `lib/songs.ts`, `lib/talkLines.ts`, `lib/sheets.ts`; `e2e/workspaces/music.spec.ts`; `docs/WORKSPACE_STUDIO.md` | needs Alpaca's song engine (`alpaca_web_url`) |
| Trainer / teacher traces / Raven harness / Workspace Studio | Implemented | gateway | `trainer/*.py`, `harness_bridge.py`, `studio/`; `docs/JARVIS_TRAINER.md` et al. | RAVEN_HARNESS "Next" items not built |
| Code review page in Workspaces (difference, line comments, four answers) | Implemented | gateway, ui | `curator_workspace_routes.py`; `components/workspace/review/`; `docs/CURATOR_UI_WORKSPACES_PLAN.md` | approve records the decision, it does not merge or deploy |
| Curator pre-handover checks (lint, type and text scan before hand-in) | Implemented | repo tooling | `.curator/checks.json`; `scripts/check_changed.sh`; `tests/unit/test_check_changed.py` | checks changed UI files with eslint (errors only) and tsc, changed Python files with ruff, and runs the text-char scan on every change; installs UI deps with npm ci when missing |
| Themes (packs, per-user sync, widget tinting) | Implemented | ui, identity | `src/themes/`; `/api/users/me/theme`; `docs/THEMES.md` | assets key validated by readers, not schema |
| RAG store (SQLite + sqlite-vec, BM25 hybrid, per-user collections) | Implemented | rag, storage | `db.py`, `store.py`; `docs/SQLITE_VEC_MIGRATION.md` | numpy fallback when the vec extension is missing |
| Choice boxes show a down arrow | Implemented | ui | `services/ui/src/index.css` (shared select rule); `e2e/select-choice-boxes.spec.ts` | shared CSS; every `<select>` (not multi/size/`.appearance-none`) shows a chevron and keeps text clear of it at 130% text |
| Unified login / SSO across all services | Partial | identity | linked accounts + API keys | delegated per-service permissions beyond grants not built |

## 11. Fun & delight

| Feature | Status | Owning service(s) | Code / docs | Limitations |
|---|---|---|---|---|
| Arcade integration (curated shelf, ratings, scores, desktop noVNC) | Implemented | gateway | `/api/arcade/*`; `docs/ARCADE_INTEGRATION.md` | game catalogue lives in the separate arcade repo |
| Family Games collection (phone-first, test/publish flow) | Implemented | gateway | `/api/arcade/family*`; `FamilyGames.tsx` | — |
| Arcade live multiplayer rooms + party TV stage | Implemented | gateway | `/api/arcade/live`, `/party/rooms`, `/tvs`, `/cast` | — |
| Family trivia + Bible trivia (chat sessions) | Implemented | execution | `family_games.py`, `bible_trivia_bank.py` | one game per room |
| Memory game | Implemented | execution | `family_games.py` | — |
| Draw & Guess | Implemented | execution | `family_games.py` | one game per room |
| Make music | Implemented | gateway | `/api/music/songs` | needs `ALPACA_AUDIO_URL` |
| Avatars (picker/cropper, family directory) | Implemented | ui | `AvatarPicker.tsx`, `AvatarCropper.tsx` | — |
| Challenges / rewards (family health challenges, stars) | Implemented | health, geo | `challenges.py`; stars ledger | see §8 |
| Game home-screen shortcuts + notification dots | Implemented | Android | `GameIconArt.java`, `GameShortcutPickerActivity.java` | unverified in-repo |
| Stories / karaoke / dance party / jokes / celebrations | Proposed | — | none found | celebrations exist only via Beloved special days + game nights |
| Frame around every page: readable labels | In progress | ui | `services/ui/src/components/layout/Header.tsx`, `services/ui/src/components/layout/BottomNav.tsx`, `services/ui/src/components/layout/LockedShell.tsx`, `services/ui/src/components/layout/NotificationActions.tsx`, `services/ui/src/components/layout/ServerConfigBanner.tsx`; `services/ui/e2e/layout/frame-labels.spec.ts` | First piece: frame labels/fields raised to 12/16 px, bottom bar wraps at 320 px/130% text, More sheet/notices/profile-menu covered by e2e. Still open: other frame surfaces beyond these five components. |

---

Maintained as part of the 2026-12-18 docs cleanup. When a feature ships or a
limitation closes, update the row here, the owning doc, and
`docs/PENDING_TASKS.md` together.
