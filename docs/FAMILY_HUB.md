# Family Hub: Chat, Games, Create

One interactive space for the whole household, designed **mobile-first**:
phones and tablets are the primary way this gets used, desktops are the
exception.

Route: `/family` (`src/pages/Family.tsx`). Navigation entry is called
**Family** on both the sidebar and the bottom nav.

## Rule: one implementation of everything

This page reuses existing systems and must not grow parallel copies:

| Need | Reuse |
|---|---|
| Chat (text, voice) | **Nextcloud Talk** via the existing `/api/communication/talk/*` APIs |
| Chat UI | `src/components/chat/ChatPanel.tsx`, the **only** chat surface |
| Drawing / recipes / creations | Nextcloud files (same credentials as Notes) |
| Pictures, music, polish | Raven / Jarvis / Alpaca (`/v1/chat/completions`, image + audio paths) |
| Points, badges, cheers | Achievements engine + points ledger (`docs/ACHIEVEMENTS.md`) |
| Chores & rewards | Skylight integration (`/api/integrations/skylight/*`) |

The Family page's **Announce** tab (timers and spoken announcements) hosts no
chat, calendar or notes of its own - timers and announcements are the whole
panel. Its tests assert the old copies are gone (its notes editor appended the
whole note to itself on every save; its calendar only printed "Loaded N
events"), and the tab no longer links out to `/calendar` or `/notes` either.

## What is there now

- **Rich alarms (alarm experience)** in the Family page's Announce tab: an
  *alarm* can carry an ordered list of what it should say when it rings -
  weather, today's calendar, a funny line, a chime, music (a playlist, artist
  or song), and a custom spoken message - and Execution plays that list in
  order and loops it until somebody stops or snoozes the alarm. An alarm with
  no list keeps the classic behaviour (its sound and its spoken title). The
  order, the per-kind options and the labels are chosen in the create form
  (`components/family/AlarmContentEditor.tsx`) and validated again by
  Execution (`services/execution/handlers/alarm_content.py`): at most 12 items,
  a custom message of at most 500 characters. The list is shown on the alarm's
  row as `1. Weather`, `2. Chime (Classic Alarm)` and on every ringing screen
  (kiosk, phone) so what is about to play is never a surprise.
- **Default snooze length** in Settings > Accounts & Integrations > Alarms: the
  minutes every Snooze button (phone notice, kiosk, voice, Echo) waits, and the
  wake music a `music` item plays when it names nothing of its own. An alarm may
  set its own snooze length when it is created; otherwise the person's default
  is used (9 minutes until they choose, bounds 1-120). Identity stores it
  (`services/identity/alarm_settings.py`), Execution reads it
  (`/api/internal/alarm/settings`) and logs which source answered. A child's
  parents set theirs.
- **Family page** with Chat, Calls, Announce, Games and Create tabs. Each tab shows a small icon and a short name so it is clear on a phone, and the whole row stays visible even on a small screen. The title and the safety buttons sit together in one compact row, so the first chats are visible right away on a phone. The SOS button looks like an emergency button, separate from the everyday buttons, and still asks before sending. The row of family cards runs to the edge of the screen and snaps as you swipe. On phones the chat list scrolls with the page (one scroll) and the last row can be reached above the solid bottom bar; on a wider screen the chat list sits on the left and the conversation sits on the right. Call rows keep the person's name easy to read and use a simple call button.
- **Chat on Nextcloud Talk** (`ChatPanel` and `components/chat/*`): avatars
  from the family directory, conversation management (groups, participants,
  delete), read markers, reactions and polls through Talk's own APIs, voice
  notes with preview, attachments, a verse banner and quick-action chips, and
  `@Jarvis` questions (answered as a Jarvis bubble via the `assistant`
  envelope, posted with the asker's login). A thread opens on the latest 50
  messages; "Show earlier messages" loads 50 more at a time (Talk's cap: 200).
- **@Jarvis, one answer**: a message *starting* with `@Jarvis` sent from the
  app is answered by execution's Talk `send` and claimed in Redis
  (`jarvis:talk:answered:<token>:<id>`); the gateway's Talk monitor answers
  `@jarvis` typed in other Talk apps (rooms the system account is in) and
  skips claimed messages. Either path leads with a live snapshot of the room's
  recent messages - Jarvis's own replies come back as plain answers, everyone
  else as "Name: what they said" - so answers follow the conversation;
  the stored per-room transcript (last ten turns, two hours) is the fallback
  when the conversation cannot be read, and personal chat history stays separate.
- **Phone notifications** for new family messages (no outside push service):
  a gateway worker (`services/gateway/chat_notify.py`) reads each member's own
  Talk list and queues one notice per new, unread message from someone else;
  telemetry publishes it to ntfy, the Android app reads it from the push
  stream `GET /api/push/stream` (`PushService`, see [PUSH.md](PUSH.md)) and
  posts one conversation notification per chat with inline reply; tapping
  opens `/family?chat=<token>`. A
  person's first pass only records where conversations stand; after that a
  brand-new conversation's first message is announced. A Jarvis answer is
  announced as "Jarvis" to the whole room, including the person who asked.
- **Family safety** (`components/family/SafetyButtons.tsx`, beside the title
  on every tab, 44 px targets on phone and desktop): **On my way**
  (`POST /api/family/on-my-way`) tells everyone else you are heading home,
  with the drive time by road from geo when it has your position; **SOS**
  asks first, then `POST /api/family/sos` `{"confirm": true}` sends a
  priority 5 `family_safety` notice to everyone else with your last position
  (how long ago, coordinates, an OpenStreetMap link). Telemetry delivers it
  even to people who switched family safety off. Both live in
  `services/gateway/family_safety.py`. Each person can send one SOS a minute
  and one On my way every five minutes; sooner, the server answers 429 with
  when it can go again, which the app shows as is (an SOS repeat also closes
  the dialog, since the first one went out). A send nobody received does not
  start the wait. The other safety notices: identity
  tells the family once per discharge when a phone drops below 15% and is not
  charging (`services/identity/battery_alerts.py`, `LOW_BATTERY_PCT`; only a
  charging report, or a reading of at least `LOW_BATTERY_PCT` + 5, arms it
  again, and each notice carries a `once` key per person per day, so a
  reading wobbling around 15% or two phones on one account never repeat it
  the same day). The announcement runs after the location upload has been
  answered. Geo sends important places and long stops (GEO_SERVICE.md,
  Notices). Every place lives on the home hub (HomeHub). Only admins mark the
  household's places important and draw zones or move Home (Devices > Rooms &
  places); Wander's Places panel shows those settings read only to everyone
  else, and anyone adds, changes and removes their own saved places there.
- **Job notices** (category `jobs`): a finished song (with "expires in 30
  minutes"), Jarvis's improved drawing and a finished audiobook conversion
  notify whoever asked; the first two open `/family?tab=create`.
- **No standing notification for background work**: Android requires a
  notice while a service runs in the background. Location sharing and the chat
  connection post theirs to the "Background services" channel
  (`BackgroundNotice.java`), which the app creates turned off. On Android 13
  and later the services keep running and appear only under "Active apps" at
  the bottom of the notification shade. Chat messages and family notices use
  their own channel per kind and pop up normally, clearing once read. Android 12 and
  earlier may show a system "running in the background" notice instead.
  Steps need no service of their own: the hardware step counter keeps counting
  and is read on the location service's periodic wake-ups.
- **Background media**: one app-wide player (`MediaPlayerContext`, above the
  router) so switching tabs never stops playback, and an Android media
  foreground service (`MediaPlaybackService`) with lock-screen controls.
- **Location sharing that survives the app closing**: the app asks for
  "Allow all the time" (Android only offers "While using the app" in the first
  prompt) and the battery exemption (`LocationBackgroundNotice`, shown on the
  Dashboard and Location panel); `BootReceiver` resumes location sharing and
  chat notifications after a reboot or app update.
- **Games** (trivia, memory, Bible trivia), **Draw together**, **Make music**,
  **Recipes**, **Voice signatures** and **Calls** (sections below). Bible
  games and memorisation are linked from the Games tab (`/bible?tab=play`,
  `/bible?tab=memorize`). The arcade shelf, the Family Games collection, live
  multiplayer rooms, party rooms and the TV stage live in
  [ARCADE_INTEGRATION.md](ARCADE_INTEGRATION.md) (gateway `/api/arcade/*`).
- **Family game nights** (`services/execution/handlers/game_nights.py`,
  gateway `/api/family/game-nights*`): schedule a game night, invite the
  family and collect RSVPs; notices go through the normal push path
  (docs/PUSH.md).
- **Game encouragement** (`services/gateway/games_encouragements.py`): one
  warm line a day pointing at the Family Games shelf — a favourite or
  recommended pick, or an invite when family members are playing in an arcade
  live room right now — inside the person's hour and never in quiet hours.
- **Guardian schedules over Bluetooth LE**: the child's phone's offline
  lock/unlock windows travel over the same mesh, signed by the parent's
  phone, so a child with no Wi-Fi still gets bedtime/school lock changes
  (see "Guardian schedules over Bluetooth LE" below).
- **Offline chat over Bluetooth LE** (`services/gateway/family_mesh.py`,
  `/api/family-mesh/*`): when Wi-Fi and data are down, phones swap messages
  for every Talk room they are in over BLE in sealed AES-256-GCM envelopes
  (the same scheme as the private chat) and hand them to the server later.
  The parents' end-to-end private chats deliberately stay online-only.
- **House BLE relays on the same mesh** (`services/homehub/ble_family_relay.py`):
  stationary relays (Linux/Pi nodes, kiosks, the HomeHub) join that mesh as
  blind store-and-forward nodes over `/api/family-mesh/relay/*` and
  `/hub/bluetooth/family-relay/*` (see "House BLE relays on the family mesh"
  below).
- **Send to chat** (`components/chat/SendToChat.tsx`): a drawing, Jarvis's
  improved picture or a finished song goes into a conversation the person
  picks, as a Talk attachment (25 MB cap, like the composer).

## Explicitly not doing

- No Matrix/Element/Mattermost/Rocket.Chat migration: they replace the
  backend the family already uses and would orphan Skylight and phone clients.
- No third-party chat-as-a-service (Stream/Sendbird): proprietary, per-seat
  pricing, and the data would leave the house.
- No bespoke reactions/polls/call stack; Talk ships them.

One open proposal would revisit the chat rule:
[FAMILY_CHAT_PLAN.md](FAMILY_CHAT_PLAN.md) (updated 2026-12-19, "planning,
not started") designs an internal, household-hosted Jarvis family chat modeled
on Beloved's in-app chat — roles from Jarvis family roles instead of Talk's
creator-is-owner, full Talk feature parity with improved UI, the same offline
BLE mesh, cards, Guardian and faith features — to replace Talk. Beloved is
excluded from family chat and planned as its own parents-only app. Until that
plan is decided and built, the rule above stands and Talk remains the chat.

## Mobile-first checklist (phones and tablets are primary)

- 44 px minimum targets; composer pinned with `safe-area-inset-bottom`.
- The message list is the scroll region (`min-h-0` + `overscroll-contain`);
  the page itself does not scroll on the chat tab.
- `text-base` inputs (no iOS zoom), thumb-reachable send/voice buttons.
- Conversation switching without a menu dive.
- Every game and canvas usable with one thumb and tolerant of interruption.
- Canvas pointer positions are scaled into the canvas grid (`canvasPoint`),
  so strokes land under the finger whatever the displayed size.

## Admin identity switching in chat (shipped)

Admins may post as their own user or as the shared **Admin (default)**
identity. The request carries only `as_user: "admin"`; the gateway honours it
only when the authenticated caller is an admin (otherwise 403) and forwards it
on every Talk write (send, voice, react, poll create/vote, conversation open);
reads ignore it. The composer's "Send as: Me | Admin" selector is admin-only,
defaults to Me and badges "Sending as Admin" while active. Tests:
`test_talk_identity_switch.py`, `SendAsSelector.test.tsx`.

## Typed chat envelope (shipped)

`services/ui/src/lib/chatEnvelope.ts` + `components/chat/EnvelopeBody.tsx`:
kinds `text | activity | game | creation | system | assistant`, carried as a
fenced `jarvis-envelope` JSON block appended to readable text, so other Talk
clients still see plain text and malformed cards degrade to text. Posting side:
execution action `post_card` (gateway `POST /api/communication/talk/card`).
`achievements.announce_awards()` posts an activity card when a badge is first
earned, only when `FAMILY_CHAT_TOKEN` names a room.

## Tests

- `src/test/Family.test.tsx`: opens on chat, tab switching, DM open, message
  send, voice preview → caption → send, a drawing sent to a picked chat.
- `src/test/ChatFeatures.test.tsx`: envelopes, replies, edits, attachments,
  "Show earlier messages".
- `src/components/family/AnnouncementsPanel.test.tsx`: timers and announcements
  only - no calendar, notes or chat copies anywhere in the panel.
- `services/gateway/tests/test_talk_monitor.py`: the monitor answers other
  Talk apps and skips questions the app already claimed.
- `services/execution/tests/test_family_games.py` and `test_talk_games.py` for games;
  `src/components/family/*.test.*` for drawing and music;
  `services/gateway/tests/test_chat_notify.py` for notifications.
- `services/gateway/tests/test_family_ble_encrypted_relay.py`,
  `services/homehub/tests/test_ble_family_relay.py` and the new tests in
  `services/ui/android/app/src/test/java/com/jarvisos/app/MeshRulesTest.java`
  for the house BLE relays (below).

## Family games (shipped)

`services/execution/handlers/family_games.py` is a small, dependency-free game
kit the Jarvis bot runs inside a conversation, with no model in the loop, so it
never wanders off mid-game:

- **Trivia**: a ten-question session. Questions start easy and the difficulty
  climbs every three correct answers; it never falls, so a struggling kid keeps
  their ground. One guess per player per question; the first correct answer wins
  the round and moves everyone on, and if every player locked into the session
  misses, the answer is revealed and the round moves on too (a quiet round
  expires after two minutes). Matching is forgiving but not loose: case,
  articles, plurals ("Psalm" for "Psalms") and one slip in a long name
  ("Zaccheus") count, a fragment does not ("Jesus" is not "Jesus wept"). One
  star per round won.
- **Fair rounds**: an answer is judged the moment it reaches the server, before
  the player's own message is posted, so the first answer in wins even when that
  player's post is slower. An answer to the question that just closed (within
  20 seconds) is taken as late: it neither scores nor uses up the player's guess
  on the new question, and Jarvis says a new one is up.
- **Jarvis speaks as Jarvis**: questions, verdicts and @Jarvis answers post
  from the `jarvis` Nextcloud account (`JARVIS_BOT_NC_USER`/`_PASS` in the
  server `.env`); the member who triggers the first post adds the bot to a group
  room. One-to-one rooms cannot take a third member, so there the post goes out
  under the member's account with an envelope (`from: jarvis` / `assistant`)
  that the app still draws as Jarvis.
- **Bible trivia**: the same session engine with a 174-question Bible pool (31
  easy, 75 medium, 68 hard; `bible_trivia_bank.py`), started from the chat
  composer's **Bible trivia** action. Every answer is stated plainly in the
  66-book canon; tradition and opinion are left out.
- **Memory**: pick the words, then duplicate them, shuffle, and flip two at a
  time. A pair stays up; a miss flips back.
- **Draw & Guess**: one player draws the secret word on paper (or the Family
  draw canvas) while the room types guesses in chat. The artist rotates
  through the room's participants; a correct guess scores the guesser and the
  artist; every three wrong guesses unlock one letter of the word, last
  letters last. Each round runs 90 seconds - when the clock runs out the word
  is revealed and the next artist takes over - and a session is six rounds.
  Started from the chat composer's **Draw & guess** action; the current artist
  views their secret word privately via the game bar's **My word** button
  (`game_command: "peek"`).

The roster is locked when a session starts, taken from the room's participant
list - the bot and anyone joining later sit the session out, and a display name
and an account id resolve to the same player. One game per room, a leaderboard
in every card, and `FAMILY_GAMES_ENABLED` must be set or the bot refuses to
start; compose enables it by default (`FAMILY_GAMES_ENABLED=1`) and an operator
can set `0` to turn games off. Gateway: `POST /api/communication/talk/game`
with `game_command` (start/answer/flip/stop) and `game_kind`
(trivia/bible/memory/draw). Correct answers are banked in
geo's star ledger (`reason: "game"`) once per round, so stars outlive the
round; a geo outage is logged and never breaks a game in progress. Tests:
`services/execution/tests/test_family_games.py`, `test_talk_games.py`.

## Draw together (shipped, single-device first)

`components/family/DrawCanvas.tsx` lives on Family → Create: colour and brush
pickers, undo, clear, download, **Send to chat**, and a **Make it way better**
pass that sends the PNG to the existing image-edit backend and shows the result
(which can be sent too). A refusal is reported in place; nothing pretends to
have worked. A blank canvas is not sent.

How the improve pass runs: the PNG goes as a data URL to
`POST /api/images/edit/jobs`, which answers at once with a job id. The gateway
hands the edit to execution's `/execute/image_edit_inline` in the background,
and the app polls `GET /api/images/edit/jobs/{id}` every few seconds until the
picture or a refusal is ready. Execution sends the image as multipart to the
`llm_local_url` proxy's `/v1/images/edits` using the
**`family_drawing_edit_model`** setting, falling back to `image_edit_model` if
that setting is blank. The seeded default is
`qwen-image-edit-2511:q3_k_s`, the newest Qwen edit model that runs on an 8 GB
card; it can be changed from **Settings → AI & Compute → Family Drawing**. The
prompt asks the model to keep the child's subject, characters, colours and
playful style while cleaning the lines and adding gentle detail, rather than
replacing the drawing. The same proxy and error wording are used as the
workspace image edit (`handlers/image_edit.py`). The finished job answers
`{"status": "SUCCESS", "data": [{"b64_json": ...}]}` or a `FAILURE` naming the
cause (no model set, proxy down, backend refused). The canvas is 640x416
because edit models work in 16 or 32 pixel blocks.

The job route exists because an edit on a CPU-offloaded model takes minutes;
the UI waits up to 25 minutes and the backend up to 20 minutes for the slower
8 GB-friendly model.
Holding one HTTP request open that long failed as soon as a proxy had a shorter
timeout: the public nginx used its 60s default, answered 504, and the old app
retried the POST as a fresh edit. Jobs also carry an optional `request_id`, so a
repeated tap or a retried start returns the same job instead of starting a
second GPU edit. The job table is in memory and expires after an hour; a gateway
restart loses an unfinished edit, and the app says so rather than polling
forever. `POST /api/images/edit` remains as the synchronous path for app builds
that predate the job route. Measured on the desktop, a 640x416 edit spent 276 s
sampling at the backend's default 20 steps; the `image_edit_steps` setting sends
a lower count (the rapid edit models are made for about 4 to 8), and a model
switch on the desktop adds about a minute. Until this was fixed the gateway
forwarded the JSON body straight to the legacy `ALPACA_SD_URL`
(`<desktop-host>.local:8081`), which the server cannot reach and which
only takes multipart, so every press answered 502 in under 100ms.

Deliberately dependency-free (pointer events, `toDataURL`, the `/api/images/edit`
proxy we already had). On a family device that has to download an APK to get a
change, a new build-time dependency is a real cost, and the component's
interface is small enough that dropping in Excalidraw later is a swap rather
than a rewrite. Multi-user live drawing is shipped through a small gateway
WebSocket (`services/gateway/drawing.py`): the board relays brush segments,
replays them to a late joiner, and holds them in memory for the gateway's
lifetime. Toggle **Draw together**, enter a board code (default `family`), and
everyone on that code draws on the same canvas; **Leave shared board** returns
to the private canvas.

Handling notes worth keeping: pointer capture and PNG export are feature-
detected, and "has anyone drawn yet" tracks the first stroke rather than
reading pixels back.

## Family recipes (shipped)

`/recipes` (also on Family → Create) keeps a shared cookbook as markdown in
Nextcloud under `Recipes/`. It reuses the notes storage the house already has,
so there is one backup, one sync and one mobile app, and no new service. Opening a
recipe and saving edits it in place; changing its name renames the file
(`lib/noteSave.ts`, shared with Notes); delete asks first.

Because notes resolve to the caller's own account, an admin can flip the same
"Send as" control to the Admin identity to keep one house cookbook, and every
other member keeps their own. Non-admins never see the control.

The first 120 imported recipes are level-tagged notes (`#level-1` … `#level-3`).
A recipe can be shared straight into a family chat - the message is a short
`🍽 title: excerpt` with an optional note, sent through the same sheet the
Bible reader uses. The header's **Teach Jarvis** button runs the notes RAG sync
over `Recipes/` so Jarvis can answer from the shelf. A **Week plan** button
opens this week's dinners: seven day slots that pick from the shelf, a tick
for *cooked*, a surprise-me fill and a repeat warning; **Save plan** writes
`Recipes/Meal plan.md` as a checklist note (`#meal-plan`). The same plan is writable from chat:
ask Jarvis to "add a slow-cooker meal to Tuesday" and its `MealPlanRequest` action reads the
day from the sentence, matches the recipe against the shelf and rewrites only that day's line
(a plan it cannot read is reported, never overwritten). **Build shopping list** turns the
week's ingredients into `Recipes/Shopping list.md`, a tickable checklist that keeps what is
already ticked when it is rebuilt. **Import a link** reads a recipe page's published
schema.org data: paste the URL, preview the ingredients and steps, and **Save to Recipes**
adds it with guessed level labels and a source line. When a link is not to hand, the same
panel **searches recipes** - the built-in offline index over the whole CC0 Food.com corpus
answers instantly and a pick reads its full ingredients and steps locally; TheMealDB fills
in the rest with photos, saved with attribution to themealdb.com. A search result whose
source URL is already on the shelf is marked **Already in Recipes** and cannot be picked
again (the guard reads every recipe note, not just a preview), and a pasted link already
imported is refused on save. A name filter above the
shelf narrows the list as you type; the week plan, shopping list and import all pick from
the same shelf.

A recipe can also be added from a **photo or handwriting**: a picture of the page (or a
camera capture on the phone) goes through the local vision OCR into an editable draft
beside the raw transcription, the words the model was unsure of are flagged for a check,
the original photo is kept with the note, and saving adds it with a `#photo-import` label.
The Recipes editor shows a note's own stated per-serving nutrition, or offers an
**Estimate from ingredients (USDA)** when the note states none: each ingredient is matched
in the USDA seed and weighed with a household portion, the result is labelled an estimate,
and any ingredient it cannot match or weigh is shown as **unknown** rather than guessed. A
planned dinner logs into Health with a portion picker; Health → Today shows a **Dinner
tonight** card with the week plan's dinner, its nutrition and what was actually logged for
dinner today (planned vs. eaten), all hidden when nothing is planned or in kid mode.

When the household's **Skylight** account is connected, the Recipes page can send to it:
**Send to Skylight** on a recipe card or in the editor files it into the Skylight Recipe Box
under Dinner (sending the same recipe again updates it rather than duplicating), **Push week**
on the week plan writes each planned dinner as a dated Skylight dinner sitting, and **Send to
Skylight list** mirrors the shopping list onto the frame's grocery list (additive, so a tick
made on the display survives). The account is one shared household credential with a
per-person on/off switch, and when it is not connected the page says so and the buttons never
report a fake success. The Skylight Meals API is unofficial and may change; the connector is
fail-safe and never blocks the local flows.

## Voice signatures (shipped)

Each person enrolls under Identity -> Vocal Signature by reading three short
sentences aloud. Every recording goes to identity (`POST /api/users/me/enroll`),
which has execution turn it into a 256-number speaker signature
(`POST /voice/signature`, Resemblyzer GE2E on CPU, weights bundled in the image)
and keeps only that vector, never the audio. A take that does not sound like
the person's earlier ones is refused rather than averaged in. "Test: who am I?"
(`POST /api/users/me/voice/check`) scores a new recording against everyone
enrolled, exactly as identification does.

Once enrolled, a person can refresh the profile by voice: say "Hey Jarvis,
learn my voice" at a satellite and speak three normal commands. Each take is
checked against the existing profile before it is added, and the audio is still
never stored.

`sharedllm_speaker_identify` signs a workspace clip the same way and asks
identity (`POST /api/voice/identify`, internal) who it is, so two family
members who sound alike come back as "not sure" instead of the wrong name.
Nothing in this path leaves the server. Match thresholds are **calibrated per
household and per person**, not fixed numbers: [VOICE_RECOGNITION.md](VOICE_RECOGNITION.md)
is the canonical doc for identification, calibration and limits
(`services/identity/voice.py`).

## Make music (shipped)

Songs, not just clips: pick a shape (song, pop, ballad, short, or a single
clip) and a length up to 4 minutes. `POST /api/music/songs` queues a job on
the alpaca audio server (`/api/music/jobs`), which writes the song section by
section (intro, verse, chorus, bridge, outro); each section continues the last
4 s of the one before, choruses after the first are reused, and seams are
crossfaded (alpaca `music_song.py`). `GET /api/music/songs/{id}` reports the
place in line or the section being written, and the finished song as a data
URL; the page remembers the job, so leaving it does not lose the song. The
audio server keeps a finished song for 30 minutes, so the way to keep one is
**Send the song to chat**.

Music jobs run one at a time on one queue because the 8 GB card is shared
with the resident LLM: a job uses the GPU only when there is room, otherwise
(or when the GPU runs out mid-song) a CPU copy, about 6x slower but never a
500. `ALPACA_AUDIO_URL` has **no default**: an unset value is a 503 naming the
setting.

## Calls

Family → Calls lists the family rooms and one-to-one conversations. **Drop in**
starts a peer-to-peer WebRTC call inside Jarvis; nothing opens in Nextcloud or
another tab. An active call shows **Join** instead, and the chat header's phone
button starts the same drop-in.

Pressing **Drop in** puts you in the room at once and rings the conversation's
other members. For each of them, the ring is a **drop-in** only when they let
you drop in. Then a device of theirs with drop-in on joins by itself after a
short chime, microphone and speaker on, like a walkie-talkie. Anyone else gets
an ordinary ringing call to answer or decline.

Drop-in is set per account and per device, in **Settings → Family drop-in**
(`components/settings/FamilyDropInSettings.tsx`), and kept on the server
(`services/gateway/calls.py`, Redis hashes `calls:drop_in` and
`calls:drop_in_devices`):

- **Per account:** the family members who may drop in on a person. Nobody
  until chosen. Adults choose their own. A child's or teen's list is chosen by
  a parent (father, mother or an admin), and the child cannot change it. A
  parent cannot change another adult's list.
- **Per device:** whether each phone or tablet answers an allowed drop-in by
  itself. On unless switched off. The same people can change it: adults on
  their own devices, parents on a child's. Each device learns its switch from
  the call-list poll (`GET /api/communication/calls?device_key=`) and stores it
  for the Android side.

A device that used the old per-device "Auto drop-in" switch carries an "on"
over once: its owner's list becomes the whole family. Room speakers such as
ESPHome voice assistants can join later as devices with their own switch.

Browsers may still ask for microphone permission the first time. If auto-join
is blocked, a Join banner is the fallback.

**In the background (Android).** The in-app check only runs while the app is
open, so a phone in a pocket used to get nothing but a "X is calling"
notification. Now the ring's push notice (`category: "call"`) reaches
`PushService`. When the notice's link carries `drop_in=1` (the person lets the
caller drop in) and this device's switch is on, `DropInCall` answers it by
itself: after the distinct pre-drop-in alert it has the web app join the
SharedLLM CallHub room over WebRTC, and `DropInService` holds a `microphone`
foreground service with an ongoing call notification (**Hang up**). The
microphone foreground service is what keeps the microphone and speaker working
from the background, and it needs only `RECORD_AUDIO`: calling is between
Jarvis users over the SharedLLM services, so there is no phone line, no Telecom
call, no phone account and no phone permission. Phones, tablets and desktops
answer identically. The WebView's own call code joins the room (the `DropIn`
plugin's `join` event), or, when the app is not running, the call page opens
over the lock screen. Audio goes to the speaker unless a headset or car is
connected. When the web call ends, `DropIn.ended()` ends the foreground service
too. If the microphone permission was not granted, the device reports
`microphone_permission_missing` and the ordinary ringing notice is shown
instead.

The gateway is only the signalling relay. Browsers connect to
`/api/communication/calls/ws`, exchange SDP offers, answers and ICE candidates,
then send audio and video directly to each other. Media never touches the
gateway and nothing is recorded. `GET /api/communication/calls` lists rooms
that currently have someone in them, which is what the Calls tab and the
in-app banner poll.

Calls are a mesh: each participant encodes one stream per other participant.
`CALL_MAX_PEERS` (default 8) refuses a room beyond that, rather than melting
the family's phones.

**TURN relay.** A phone on mobile data usually cannot reach another phone
directly (carrier NAT), and the call connects with no audio without a relay. The `coturn` service in `docker-compose.yml` is
the relay. The gateway gives every caller a short-lived credential in the
socket's `welcome` (coturn's `use-auth-secret` scheme:
`username = "<expiry>:<user>"`, `credential = base64(HMAC-SHA1(TURN_SECRET,
username))`, valid six hours), so no TURN password is stored or shared. Set in
`.env`:

| Variable | Meaning |
| --- | --- |
| `TURN_SECRET` | Shared by coturn and the gateway (`openssl rand -hex 32`) |
| `TURN_URLS` | What phones are told, e.g. `turn:turn.example.com:3478?transport=udp,turn:turn.example.com:3478?transport=tcp` |
| `TURN_PUBLIC_IP` | The public address the router forwards to this host |
| `TURN_PRIVATE_IP` | This host's LAN address, required (e.g. `192.0.2.205`) |
| `TURN_REALM` | coturn's realm, your domain, required (e.g. `example.com`) |
| `TURN_PORT` | Listening port (default 3478) |
| `TURN_MIN_PORT` / `TURN_MAX_PORT` | Relay port range (default 49160-49200) |

The router must forward `TURN_PORT` (UDP and TCP) and the relay range (UDP)
to the host. coturn refuses to relay to private addresses other than its own,
so it cannot be used to reach the rest of the LAN.

**STUN stays at home.** coturn answers STUN on the same listener as TURN, so
with `TURN_SECRET`/`TURN_URLS` set the gateway hands out `stun:<host>:<port>`
for each `turn:` URL and no public STUN server at all: no third party learns
that a family device is starting a call, or from where. Public STUN (Google,
Cloudflare) is only the fallback when neither TURN nor `CALL_ICE_SERVERS` is
set, and the gateway logs a warning once when it uses it. `CALL_ICE_SERVERS`
(a JSON list) replaces the STUN list as given.
Rooms live in the gateway's memory, so restarting the gateway ends active
calls; signalling reconnects are not preserved across a deploy.

### Privacy

- **Who can join.** A call's room is a conversation, and only its members join
  its call; anyone else is refused (WebSocket close code 1008, with the reason).
  The parents' private chat: exactly its two members, never anyone else, an
  admin included. A Talk conversation: someone Talk lists the room to (one of
  their own conversations, asked of Talk as them, a yes kept for a minute), or
  someone the call rang (a ring is built from the conversation's members, so a
  drop-in reaches exactly the people it rang, and a one-to-one chat still
  reaches the other person after they left it). The call list shows a call only
  to its members and the people in it; a call nobody has rung yet is shown only
  to the people in it.
- **What the server sees.** The gateway relays SDP offers and answers and ICE
  candidates, so it sees who is in which call and when, and the addresses in
  those candidates. It never logs them, or the API key (the WebSocket
  handshake's `?token=` is masked on `uvicorn.error` too), and the app's
  console warnings print an error's name and message, never the SDP or
  candidate.
- **Media path.** Audio and video are DTLS-SRTP, sent directly between the
  devices, or through the home coturn when they cannot reach each other. The
  relay forwards encrypted packets and cannot decrypt them. Nothing is
  recorded anywhere.
- **The private chat is verified end to end.** A compromised gateway could swap
  the DTLS fingerprints in the SDP it relays and sit in the middle. So in the
  parents' private chat each device derives an HMAC key from the chat's data
  key on the device (HKDF-SHA256, label `jarvis-call-fingerprint-v1`), sends a
  fresh nonce, then proves its own fingerprints and the ones it received, bound
  to the room and both nonces (`services/ui/src/lib/callVerify.ts`). The other
  device checks that against its own view and hangs up with "This call could
  not be verified" when it fails, is missing (20 s) or reuses a nonce. Until a
  peer is verified no audio or video is sent to it and nothing it sends is
  played. The chat must be unlocked to call or answer: a locked chat shows
  **Unlock to call** with a button that opens the chat, and never connects
  unverified. The key, and anything derived from it, never leaves the device.
- **Relay-only was considered and not chosen** for the private chat: direct
  connections show each device's address only to the other parent's device
  (and to the gateway, which relays the candidates anyway), and the media is
  end-to-end encrypted either way, so forcing every call through the relay
  would cost quality and the home upload for no privacy gain.

Nextcloud Talk still owns the chat and its conversations. Talk calls are not
used by this surface; the room token is only the shared name both people join.
Audio-capable ESP devices can join the same rooms as WebRTC clients; a native
ESP client is still a separate piece of work. Tests:
`services/gateway/tests/test_calls.py`,
`services/gateway/tests/test_call_privacy.py`,
`services/ui/src/lib/callVerify.test.ts`,
`services/ui/src/test/PrivateCalls.test.tsx`,
`services/ui/src/test/FamilyCalls.test.tsx`,
`services/ui/src/test/CallContext.test.ts`,
`services/ui/src/test/ChatManage.test.tsx`.

## Alarms page and shared alarms (shipped)

The Mobile App has a first-class **Alarms** page (`/alarms`, nav entry "Alarms"
under Everyday) beside the Family page's Announcements tab and the dashboard
timer widget. All three surfaces read and write the same timer APIs
(`GET/POST/DELETE /api/communication/timers`, `GET /api/communication/timers/devices`)
and share one ring state (`services/ui/src/lib/ringingAlarms.ts`): the first
surface to spot an expired alarm starts the audible loop (lib/chime's
singleton), later surfaces only share the banner, and stopping an alarm on any
surface silences it everywhere. The kiosk keeps its own hardware ring path
(`KioskHardware.startAlarmRing`), and the Android app rings from push notices
(docs/PUSH.md); neither double-rings with the app.

What the page does:

- **Filters**: All / Mine / Household / For kids. Personal alarms are visible
  only to their owner (enforced by the execution service's list); household
  alarms are visible to every member and show their creator; an alarm a parent
  set for a child shows "For `<member>`" and appears in the child's list too.
- **Create/edit**: alarm, timer or reminder with title, time or duration
  (local timezone shown), recurrence, emoji and sound. Scope toggle Personal
  (my devices) vs Household (family): household is admin-only, the button is
  disabled with a clear message for everyone else. **For** selector: parents,
  guardians and admins pick a family member; the alarm is stored with
  `target_user` so it rings on that member's phone and appears in their list,
  while the creator keeps managing it (`created_by`). Children never see the
  selector and the backend rejects a `target_user` they did not earn.
- **Devices**: multi-target selection from the device listing (Mobile App /
  Phone plus ESPHome nodes, TVs and HA speakers; parents additionally see each
  member's phone as `phone:<username>` and their children's ESPHome devices).
  The payload sends `scope`, `target_device` (primary) and `target_devices`
  (the rest), exactly like the widget and the Announcements tab.
- **Actions**: pause/resume, reset, stop, delete, and Snooze 5 min / +1 min on
  a ringing alarm (stop + re-set, keeping sound, emoji, targets and
  `target_user`). Editing replaces the timer (the backend has no update
  action): the new one is created, then the old one deleted.
- **Ringing**: an expired alarm rings through `chatNotify.ringAlarm`/chime
  with an obvious banner (Stop / Snooze 5 min / +1 min). Stop, Snooze and +1
  are also push-callback buttons on the phone notice.

Backend semantics (services/execution/handlers/timer.py):

- `target_user` names whose device an alarm is for. Only parents/guardians
  (Identity `family_role` father/mother) and admins may set it for another
  member; the target member sees the alarm, gets the fired notice on their own
  phone/topic (with the creator copied so they can act too), and can stop or
  snooze it, but only its creator or an admin can reschedule or delete it.
- Household scope is unchanged: admin-only, shared by every member, and never
  combined with `target_user`.
- Member phone targets ring by ntfy push notice (`ring_phone`), never as
  hardware; `phone:<member>` ids are excluded from hardware playback in
  `/execute/trigger`.
- Background/local scheduling on Android (the OS alarm service ringing with
  the app closed) is a separate local-device job; it should report rings
  through the same `startRinging`/`stopRinging` store and keep timer fields
  (`target_user`, `target_devices`, `scope`) consistent with these payloads.

Tests: `services/ui/src/test/Alarms.test.tsx`,
`services/ui/src/lib/ringingAlarms.test.ts`,
`services/execution/tests/test_timer_target_user.py`,
`services/gateway/tests/test_push_callbacks_timers.py`.


## Guardian schedules over Bluetooth LE (shipped)

A child's lock/unlock schedule reaches the phone even with no Wi-Fi and no
data. The same signed snapshot the child's status poll carries
(`offline_schedule`, `docs/MDM.md`) is handed out over the family BLE mesh:

- **Fetch (parent, online).** A parent's phone fetches the signed snapshot
  from the gateway with `GET /api/offline-guard/schedule?child=<name>`.
  Parents and the child themself may fetch it; anyone else gets 403. The
  snapshot carries a monotonic `sched_version` (the gateway bumps it with a
  Redis `INCR`, so it only ever grows), the `jarvis-guard-schedule-v1` body
  (bedtime/school windows, per-day limits, household timezone, the server's
  UTC time) and a `schedule_id`. `GuardSchedule`/`OfflineRules.scheduleSnapshot`
  on the parent's phone signs the envelope with the parent's device key;
  the payload hash, not the raw JSON, is signed.
- **Send and relay.** `OfflineMode.sendSchedule` broadcasts the signed
  envelope as mesh item type `gs` (`MeshRules.T_SCHEDULE`) to nearby family
  phones. The mesh carries it like any cached item: the newest version wins,
  with no hop limit, so a parent out of range can be replaced by any family
  phone that holds a newer copy. While online, a parent's phone re-sends each
  child's snapshot whenever it is near one (`autoSendSchedules`), so the
  newest snapshot keeps circulating rather than expiring on one handset.
- **Receive (child, offline).** The child's phone verifies the envelope
  before touching anything: it must be addressed to this child, signed by a
  known parent key (`OfflineRules.checkSchedule`, `ScheduleVerdict`), and
  carry a version newer than the last one applied (`DUP`/`STALE` are dropped
  and logged, older parents' snapshots never roll the phone back). On accept
  the phone persists the snapshot at once and the `GuardScheduleAlarms`
  re-arms around it, so bedtime/school lock and unlock still happen on time
  with no server. Envelopes not addressed to this child are ignored.
- **Receipts.** Every accept/reject is recorded with its `sched_version` and
  `schedule_id`; the phone posts them to `/api/offline-guard/schedule-report`
  when it is next online and the parent reads them at
  `/api/offline-guard/schedule-status`, so "did the kid's phone get the new
  bedtime?" is answerable.
- **Clock skew.** The snapshot carries the server's UTC time. A child whose
  clock is off applies a persisted correction bounded to plus/minus 24 h
  (`OfflineRules.MAX_CLOCK_OFFSET_MS`, stored as `guard_clock_offset_ms`);
  the correction shifts only schedule evaluation, never the system clock,
  and an offset beyond the bound is clamped, not applied. DST and timezone
  changes are handled by evaluating in the household zone from the snapshot,
  not from raw device locale.

Limits, stated plainly:

- BLE must be on and permitted (Android 12+: `BLUETOOTH_CONNECT`/`SCAN`;
  older releases need location for scanning). A phone with BLE off cannot
  receive schedule updates any more than chat.
- Delivery is store-and-forward, not real-time: some family phone holding a
  recent signed snapshot must be in range. The parent's own phone must have
  been online to fetch that snapshot; a family member who has never held it
  cannot invent one. There is no delivery to a child with no family phone in
  BLE range.
- The snapshot carries scheduled windows only, never usage counters, so
  daily budgets and per-app limits still need the server (or a future local
  usage tracker), exactly as in `docs/MDM.md`.
- Exact-time alarms need the exact-alarm permission (`SCHEDULE_EXACT_ALARM` /
  `USE_EXACT_ALARM`); without it Android defers the lock/unlock to an
  inexact window and Doze can stretch it further. `BootReceiver` re-arms at
  boot and on app update.
- The relay carries the snapshot only inside the family mesh; it is not
  routed through the gateway or any third party, and a snapshot that fails
  verification on the child is dropped, not stored.
- Guardian schedules are delivered to the Android app; ESPHome voice
  satellites and other BLE-only peripherals do not consume them.

## House BLE relays on the family mesh (shipped)

A stationary relay (a Linux/Pi node with a BLE adapter, a Jarvis kiosk, the
HomeHub) hears the same `MeshRules` sealed items the phones exchange over the
air and hands them to the family mesh, so a message written on one floor
reaches a phone on another and a sensor read in the porch reaches an offline
phone - without either ever seeing plaintext (`services/homehub/ble_family_relay.py`,
`services/gateway/family_mesh.py`).

- **The item is exactly the phone's** (`MeshRules.java`): a 32-hex `id`, one
  of the `T_*` types (`chat`, `rq`, `rs`, `cache`, `gc`, `ga`, `own`, `gs`),
  `exp` (unix seconds), `hops` (at most `HOP_LIMIT` 4 for the hop-limited
  types), the routing tag inside `meta.rt` (the same HMAC of the room key,
  the period and the id as `route_tag`), and `env`: the private chat's
  `sealed` envelope, AES-256-GCM
  with a fresh 12-byte IV and the 16-byte tag after the ciphertext. The Python
  helpers `seal_mesh_item` / `open_mesh_item` / `validate_sealed_item` /
  `route_tag` are byte-compatible with the phones and with
  `family_mesh.open_sealed`.
- **Push** - `POST /api/family-mesh/relay/push` (gateway, authenticated) and
  `POST /hub/bluetooth/family-relay/push` (HomeHub, admins): a batch of sealed
  items heard by any relay. Each is validated fail-closed - plaintext, a
  missing or tampered envelope, an expired item or too many hops gets a
  reason, never a place in the store - and kept once by `id`, so two relays
  that heard the same item store one copy. `chat` stays room-keyed and `own`
  user-keyed: a relay forwards them on `{id, type, exp, hops,
  meta.rt, env}` alone and cannot open them.
- **Jarvis data only is opened.** When a `cache` / `rq` / `rs` item opens with
  the household chat key, its sensor snapshot (relayed Govee H5075 / ThermoPro
  TP359 / open-air temperature readings) or offline request kind updates the
  live Jarvis data; a wrong key or a tampered envelope opens nothing. No
  communication content is ever logged.
- **Pending** - `GET /api/family-mesh/relay/pending` and
  `GET /hub/bluetooth/family-relay/pending`: the unexpired sealed items queued
  for the house relays to rebroadcast to nearby family devices - ciphertext and
  blind headers only, never plaintext. With `include_snapshot=1` (and a key on
  the hub) a fresh `T_CACHE` Jarvis sensor snapshot is sealed in and handed out.
- **Snapshot sealing** - `POST /api/family-mesh/relay/jarvis-snapshot` seals
  the household's latest sensor summary (or the one posted in the body, which
  wins) as a fresh `T_CACHE` item for the relays to serve to offline phones;
  the phone reads it with `MeshRules.sensorSnapshot`.

Limits, stated plainly:

- A relay is another hop, not a member: it stores and forwards sealed items
  and can read nothing of `chat` / `own`. Only the gateway, which issues the
  keys, opens Jarvis-data items, and only for the sensor snapshot and request
  kinds.
- The hub's store is in memory (bounded, pruned by expiry); the gateway keeps
  relayed items in Redis until they expire. Neither outlives the mesh's TTLs
  (72 h for messages, 7 d for cached household information).
- A phone still needs a family device or relay in BLE range; a relay extends
  the mesh's reach around the house, it does not make it global.
