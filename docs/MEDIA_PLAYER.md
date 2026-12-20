# Jarvis OS Media Player

Architecture, API contract and UI notes for the media feature. The upstream
provider contracts live in `docs/MEDIA_UPSTREAM_API_NOTES.md` (kept current with
live probes); task-by-task history lives in `docs/MEDIA_OVERHAUL.md`. The
dedicated multi-platform Videos app (YouTube first, internal subscriptions and
on-request caching) is planned separately in `docs/VIDEO_APP_PLAN.md`; this
Media Player surface remains for music, audiobooks and podcasts.

---

## 1. Architecture

```mermaid
graph TD
    UI[React/Capacitor UI<br/>features/media, pages/Remote.tsx,<br/>context/MediaPlayerContext] -->|REST + WS| GW[Gateway<br/>services/gateway]
    GW -->|JSON-RPC REST + WS| MA[Music Assistant<br/>:8095]
    GW -->|per-user creds| ID[Identity<br/>POST /api/resolve]
    GW -->|REST| EX[Execution<br/>services/execution]
    EX -->|REST| HA[Home Assistant<br/>:8123]
    GW -->|/public/session, /hls| ABS[Audiobookshelf]
    HA -->|controls| PLAYERS[media_player.* / mass_* entities]
```

* **The gateway is the only authenticated surface.** Every media route resolves
  the caller strictly first; an unproven caller gets `401`, never an empty 200.
* **Credentials are per-user and resolved at request time** from Identity
  (`ha_url`/`ha_token`, `mass_url`/`mass_token`, `audiobookshelf_url`/
  `audiobookshelf_api_key`). Nothing media-related is baked into an image.
* **Music Assistant** is called directly over JSON-RPC (`_ma_rpc`, and the
  `MAWebSocketClient` for queue operations). The browser never talks to MA with
  credentials: its control socket is the gateway's `/api/ma-jsonrpc` proxy.
* **Audiobookshelf** listing/search goes through the execution service
  (`/execute/audiobookshelf`); item detail and imageproxy are direct gateway
  calls with the caller's key; playback is session-based HLS without a key.
* **Execution** owns everything that needs Home Assistant: `play`, `transport`,
  `status`, brand TV handlers and the local playback registry.

---

## 2. Authentication

| Mechanism | Where | Notes |
| --- | --- | --- |
| `Authorization: Bearer <api key>` | every REST route | Strict: invalid key → 401 |
| `?mt=<token>&user=<user>` | `/api/media/imageproxy`, `/api/media/stream/*` (ABS session, MA), execution file server `:8888`, `/api/media/events` | `POST /api/media/token` issues it. `?token=<api key>` is refused on every `/api/media/*` route |
| `?token=<api key>` | `/api/ma-jsonrpc`, `/api/sendspin` WebSockets | WebSocket clients cannot set headers |

`POST /api/media/token` returns `{token, expires_at, user}`; `user` goes next to
`mt` in the URL because the token is bound to it. The UI holds it in memory only
(`src/lib/mediaToken.ts`), refreshes it 5 minutes before expiry, drops it when
the stored API key changes, and signs cover URLs with it (`proxiedImage`). The token is
HMAC-SHA256 over `{user, scope:"media", exp}` signed with `MEDIA_TOKEN_SECRET`
(falling back to `INTERNAL_SECRET`); TTL is 1 hour for UI use, 12 hours for
device URLs embedded in HA/Cast/Roku playback (`services/shared/media_token.py`).
Caddy redacts `token` and `mt` query values from its access log. The gateway
checks a presented key against Identity in an `X-Api-Key` header, never in the
URL, so keys stay out of Identity's access log.

`/api/media/events` (SSE) accepts either the bearer header (native) or
`?mt=&user=` (browser `EventSource`).

---

## 3. REST endpoints

### What the app calls today

| Screen | Calls |
| --- | --- |
| Media → Playing on / player card | `POST /execute/media/status` (once, then `GET /api/media/events`; 10 s polling only while the stream is down), `GET /api/entities`, MA `players/all` (over the control socket when connected, else `POST /api/media/ma-command`) |
| Media → Listen Now | `GET /api/media/home`, `GET /api/media/audiobookshelf/last-played` (book progress) |
| Media → Search, Library, details | `GET /api/media/search`, `GET /api/media/library/{tab}`, `GET /api/media/favorites`, `GET /api/media/item?uri=`, `GET /api/media/podcast-episodes` |
| Media → book progress | `POST /api/media/abs/progress` (every 15 s while a book plays, on pause, Mark finished) |
| Playing | web player / MA player: `POST /api/media/ma-library-uri` for Audiobookshelf items, then MA `player_queues/play_media`; HA speaker: `POST /execute/media/play` (MA URIs) or `POST /execute/audiobookshelf` `{action:"play"}` (books, ABS session HLS) |
| Favourite heart | `GET /api/media/detail?uri=`, `POST /api/media/favorite` |
| Remote | `POST /execute/media/status` (every 5 s while visible), `POST /execute/media/transport` |

The provider endpoints answer `502 {status:"ERROR"}` (MA) or
`200 {…, notice:"ABS unavailable"}` (ABS) when an upstream is down; the UI
shows both as an error with a retry, never as an empty library.

### Unified endpoints (used by the media section)

The endpoints below are live, contract-tested, and called by the media section
(`services/ui/src/features/media/api/client.ts` calls `GET /api/media/home` and
`GET /api/media/search`; the provider endpoints above remain for direct
upstream control). One call per screen. Wire shapes are Pydantic models in
`services/gateway/media_models.py`; the generated JSON Schema dump
(`services/ui/src/features/media/__generated__/schemas.json`) is kept in
lockstep by a pytest drift guard and validated against UI fixtures with ajv
(§8).

### `GET /api/media/home`

Listen Now in one request: five MA shelves + ABS “continue listening”, each
fetched with a 4 s timeout in parallel. Downstream failures degrade to partial
data with a named error, never a 500.

```json
{
  "recent": [], "continue": [], "playlists": [], "favorites": [], "radio": [],
  "errors": {"ma": null, "abs": null}
}
```

### `GET /api/media/search?q=&types=&limit=`

Unified search. `types` is a CSV subset of `tracks,artists,albums,playlists,
audiobooks,podcasts,authors`; ABS is queried only when no filter is given or
the filter touches `audiobooks`/`podcasts`/`authors`. `top` is the first exact
case-insensitive title match, else the first track.

```json
{
  "top": null, "tracks": [], "artists": [], "albums": [], "playlists": [],
  "audiobooks": [], "podcasts": [], "authors": [],
  "errors": {"ma": null, "abs": null}
}
```

### `GET /api/media/item?uri=`

Album/artist/playlist/book/podcast detail with children.

* MA URIs (`library://…`, `spotify://…`, …) → `music/item_by_uri` plus the
  matching child command (`playlist_tracks`, `album_tracks`, `artist_albums`,
  `podcast_episodes`). Child calls pass `item_id` **and**
  `provider_instance_id_or_domain` (live-verified contract).
* `abs://<item_id>` → `GET {abs}/api/items/<id>?expanded=1`; podcast episodes
  and book chapters become `children` with `abs://` URIs.

Unknown URIs are `404`; an unreachable upstream is `502`; missing `uri` is
`422`.

### `GET /api/media/library/{tab}?offset=&limit=&order_by=`

Paginated library. Tabs: `tracks, albums, artists, playlists, radio, podcasts`
→ MA `music/<tab>/library_items` (plus `favorite` where relevant); tab
`audiobooks` → ABS libraries (or the books of one library with `library_id`).
An unknown tab is `422`.

### `GET /api/media/favorites`

Parallel `favorite=true` query across MA tracks/albums/artists/playlists,
merged into one list. (The `favorite` parameter is live-verified on MA.)

### `POST /api/media/abs/progress`

Forwarded to the execution service, which calls
`PATCH /api/me/progress/{item_id}[/{episode_id}]`.

```json
{"item_id": "…", "episode_id": "…", "current_time": 123.4, "duration": 3600, "is_finished": false}
```

Nothing in the app calls this yet: books played through Music Assistant keep
their progress in MA's own Audiobookshelf provider, and HA-speaker playback
uses an ABS session.

### Provider endpoints (kept)

The pre-§7.5 routes remain for the widget and existing screens:

* `GET /api/media/music-assistant/playlists|recent|browse|search`
* `GET /api/media/audiobookshelf/libraries|last-played|library/{id}|search|status`
* `GET /api/media/detail?uri=`, `POST /api/media/favorite`,
  `POST /api/media/ma-library-uri` (ABS item → playable MA URI)
* `GET /api/media/imageproxy?path=&user=&mt=` (per-user ABS/MA image fetch)

---

## 4. Playback and transport (execution)

### `POST /execute/media/play`

```json
{"user_context": {"user": "default"}, "entity_id": "media_player.mass_kitchen",
 "query": "library://track/1759", "media_type": "music"}
```

A `query` containing `://` is played directly; plain text goes through MA
search first. Local targets (`local`, `web_player`) update the in-process
playback registry instead of calling HA.

#### Playback target resolution

Before anything plays, the entity is run through the one resolver every media
path asks (`services/execution/playback_target.py`): an announcement-only
endpoint (a voice satellite's TTS player) is mapped to the playable entity
that shares its device, a named target is never replaced by the initiating
satellite, and an RBAC denial fails clearly instead of falling back. The full
contract -- precedence, sibling rules, what deliberately stays on the named
endpoint -- lives in `docs/MEDIA_PLAYBACK_TARGETS.md`.

#### Per-person media accounts and attribution

Every playback start uses the identified person's `UserContext`: identity
supplies `mass_url`, `mass_token`, `mass_server` (`own` | `household` |
`absent`), `mass_user_id`, `mass_error`, the person's `audiobookshelf_*`
credentials, and the voice identity fields (`identified_by`, `voice_satellite`).
Gateway voice/fast paths forward these credentials; a missing or uncertain
voice uses the default account (on a shared/multi-person device never an
arbitrary assigned parent; see `docs/VOICE_RECOGNITION.md`).

- **Household Music Assistant (through HomeHub's HA integration):**
  `ma_identity.act_as(ctx)` returns `{"user": str(mass_user_id)}` only when
  `mass_server == "household"` and `mass_user_id` exists. Every MA start/search
  call carries it: `music_assistant.search` / `play_media` / `get_library` in
  `services/execution/handlers/media.py` (music, podcasts, web audio, direct
  URL/Nextcloud fallbacks), `roku.py` (`roku_play_music`, with optional
  `user_context`), `audiobookshelf.py` (`_dispatch_stream` and
  `_roku_play_audiobook`), `mass_ha_client.py` (search/library), `media_finder.py`,
  and STT vocabulary library reads. Direct MA calls with the person's own token
  are already theirs.
- **A person's own Music Assistant server:** `play_music_direct` and
  `_play_url_via_own_ma` use `ctx.mass_url`/`ctx.mass_token`; playback-speed
  `player_queues/set_speed` likewise uses the person's token. If their own MA
  fails, execution returns `FAILURE` with `ma_identity.unreachable_message` and
  never falls back to the household HA/MA or another person's account. Search,
  playlists and recent direct calls do the same; `/execute/media/music-assistant/browse`
  refuses an own-server user through the household HA proxy rather than showing
  household library data.
- **Audiobookshelf:** playback uses the person's ABS credentials. ABS -> MA
  playback (`_dispatch_stream`, `_roku_play_audiobook`) passes
  `ma_identity.act_as(req.user_context)` on MA calls.
- **Paths that cannot impersonate:** generic `media_player.play_media` on a
  plain (non-Music-Assistant) player, a plain non-Roku speaker direct URL, or a
  plain-player fallback is a documented household/device fallback. When the
  target is a Music Assistant player and an identified person context exists
  (`act_as` truthy, or their own server matches a player), execution routes
  through the person-aware MA call and returns `FAILURE` if MA refuses instead
  of silently retrying via generic `media_player.play_media` under the
  household account. Transport/queue controls (seek, chapter, pause/resume,
  volume, Roku remote buttons, announcements) are device-level controls on the
  existing queue/device and do not start new attributed media; announcements
  use the person's own token when configured. No tokens or secrets are logged.

#### Search everywhere (`"search_everywhere": true`)

What a spoken `Play <name>` sends (`services/execution/media_finder.py`). The
name is searched in every media source that is set up and usable now, and the
best match plays on the player:

| Source | Searched when | Finds |
|---|---|---|
| Music Assistant | the hub's `music_assistant` entry is loaded, or the person's own MA server (Identity) | tracks, artists, albums, playlists, radio, podcasts, audiobooks |
| Audiobookshelf | an Audiobookshelf login in Accounts & Integrations | audiobooks, series, authors, podcasts |
| YouTube (yt-dlp, built in) | the player is a screen (capability index) or a video was asked for; `voice_video_search` is not `off`; only when the libraries had nothing | a few results, screened (below) |
| The book library (Calibre) | `calibre_library_path` and a Nextcloud login; only when nothing playable matched | a book, offered to be read aloud |

Web video is guarded for the children who use the household's screens
(`services/execution/video_safety.py`):

- Safe search is the `video_safe_search` setting: `strict` (default; also what
  an unreadable or unknown value means), `moderate` or `off`. Only an admin can
  change it, and it stays strict for a child or teen (`is_minor`, from the
  Identity family role) and for a speaker nobody recognised. It is sent as
  YouTube Restricted Mode and as SearXNG `safesearch` (2 when strict).
- Before anything plays on a device, each video is read from the site: rated
  13+ is refused (every TV is a shared screen; a child's request too), 18+
  always, a title or channel matching the `video_blocklist` setting (empty by
  default) is refused, and a video whose rating cannot be read is not played.
- Only a strong title match (`video_safety.match_score` >= 0.85, by the library
  title rules on the title, its parts and channel plus title) plays without
  asking. A weaker one is offered: "I found 'X' on YouTube. Play it?" with a
  one-option `detail.choice`; "yes" plays it (screened again), "no" drops it.
- Each decision is logged at INFO as `[Reply] video_search: query=... chosen=...
  score=... safe_search=... decision=... why=...`, with no user or device.

YouTube at a speaker. "On YouTube" says where to look, never which device
(`fast_media.split_youtube_source`): "Play X on YouTube" at a satellite with
no device named goes to the satellite's own speaker, and "Play X on YouTube on
the den TV" to that TV. A speaker shows no picture, so execution
(`media_finder.find_and_play`):

- plays the video's sound when only YouTube was named: the same search, safe
  search, screening, blocklist and strong-match rule as a video ("I found 'X'
  on YouTube. Play its audio?" for a weaker match). The audio stream
  (`extract_audio_stream_url`, AAC first) goes to the speaker's Music
  Assistant player, else straight to the player: "Playing the audio of 'X' from
  YouTube on the Office speaker."
- asks "Which TV should I put it on, the Den TV or the Playroom TV?" when the
  picture was asked for ("the video of X", "watch X"), naming the household's
  available screens; the TV named in the answer is where it plays (the option's
  `entity_id`).

What a screen is sent. YouTube offers almost every video only as separate video
and audio streams now; the old single-file formats (22, 18) are gone or missing
for some clients, and asking only for them failed with "Requested format is not
available". `video.VIDEO_FORMAT` asks for H.264 video with AAC audio, merged by
yt-dlp (ffmpeg, in the image) into one MP4 with its index first, then a
single-file H.264/AAC MP4, then any pair, then anything. A merged file appears
only once both streams are down; that is quick (a one-hour video at 1080p took
26 s on the server).

The gateway never crashes on an execution answer that is not a result (an HTTP
error with a string or list `detail`, a bare JSON string): it is logged and the
person hears a plain sentence (`read_execution_reply`).

A disabled, not-loaded or failing source is skipped and named in the answer.
Titles are compared by `services/common/media_titles.py` (case, punctuation,
"(Unabridged)", leading articles and spoken numbers do not matter; a number
said must be in the title). Words in the request choose the kind ("the
audiobook X", "X the song", "X on YouTube", "the movie X"); otherwise when two
kinds match equally well the answer is a question ("Harbor: the song by ...,
or the audiobook?") with `detail.choice`, and the gateway plays the option
named in the next turn (`pick`). The same audiobook in Audiobookshelf and Music
Assistant plays from Audiobookshelf (progress, chapters, resume). Nothing found
says which sources were searched.

The answer to that question (`fast_media.read_choice_answer`) is read before
anything else in the gateway, and the model never sees a pending question:

* a close variant names its option: "the audio", "audio book", "the book one",
  "the song one", "music", the artist's name, a misspelling ("audibook");
* the option plays on the device that asked the question (the choice's
  `entity_id`), never the household's last player;
* "no" or "never mind" calls it off ("Okay.");
* a sentence that starts like a new request ("turn off the lights", "Play the
  playlist `<name>`") drops the question and is routed as itself;
* anything else is asked again once, briefly ("Sorry, the song or the
  audiobook?"); a second unclear answer drops it ("Sorry, I still didn't catch
  that...").

"X by Y": the artist or author counts when it is the same name or sounds like it
(`names_sound_alike`: "the Great Evens" is "The Gray Havens"), a misheard one is
replaced by the library's when exactly one sounds like it
(`media_finder.known_name`), and the title is searched both alone and with the
artist ("Return" is a common title). A playlist heard as different words ("so
fast" for "Some favs") is too far for any matching; that is the speech-to-text
vocabulary's job (docs/VOICE_RECOGNITION.md, "The household's words").

A spoken reply never says an entity id: execution names the player by its
friendly name and the item by its real title ("Playing Example FM, the radio
station, on Den Echo."), and the gateway replaces any id left in a spoken reply,
fast or from the model, with the device's friendly name, else a name made from
the id (`services/common/spoken_names.py`), and logs a warning when it had to.

Heard wrong: titles also match by how they sound (`phonetic_key` /
`spoken_similarity` in `media_titles.py`; a long sound key must be 85% alike, a
short one identical, and a number said is still required), Music Assistant's
playlists and stations are matched locally as well as through its search, and
the book library reads the title that is clearly closest by sound. A request
whose first word sounds like "play" (`Late <title>`, `Lake <name>`, `Player <name>`) is played
only when `POST /execute/media/find` (a search that plays nothing) finds a
strong library match for the rest. The gateway logs what it said for fast media,
read and device answers as one `[Reply] <intent>: ...` line (200 characters), so
a voice test can be graded from its log.

Before any of this, a spoken request whose verb speech to text glued to the
next word or misheard is repaired (`voice_transcript.py`, logged as `[Heard]`):
"PlayDork Diaries 3" is "Play Dork Diaries 3", "ReDork Diaries" is "Read Dork
Diaries", "Reach after one of `<title>`" is "Read chapter one of `<title>`". Only
those shapes at the start of the sentence; "After one of these" or "PlayStation"
are left alone.

Spoken "Read ..." requests are the gateway's `fast_read.py`: scripture with a
chapter ("Read John 3:16") from the Bible service, `Read chapter N of <title>`
and `Read <title>` from the book library in voice-sized parts, "keep reading"
for the next part. "Read my messages", "read the news" and the like are not
books and are left to the model.

### `POST /execute/media/transport`

`MediaTransportRequest.command` is a `Literal`; unknown values are rejected
with `422` before reaching HA.

| Command | Extra field | Effect |
| --- | --- | --- |
| `play`, `resume` | none | `media_play` |
| `pause` | none | `media_pause` |
| `stop` | none | `media_stop` |
| `next`, `previous` | none | `media_next_track` / `media_previous_track` |
| `seek` | `position` (s) | `media_seek`; missing position → explicit FAILURE |
| `volume_set` | `volume_level` (0-1) | `volume_set` |
| `volume_up`, `volume_down` | none | `volume_set` step |
| `volume_mute`, `mute` | `muted` (bool) | `volume_mute` |
| `home`, `back` | none | `remote.send_command` (TV) |
| `shuffle_set` | `shuffle` (bool) | `media_player.shuffle_set` |
| `repeat_set` | `repeat` (`off`/`one`/`all`) | `media_player.repeat_set` |
| `join` | `group_members` (list) | `media_player.join` |
| `unjoin` | none | `media_player.unjoin` |
| `power_on`, `power_off` | none | `media_player.turn_on` / `turn_off` (bits 128 / 256); else the brand POWER key |
| `up`, `down`, `left`, `right`, `select`, `menu` | none | remote key press (Remote page d-pad) |

Any other command (e.g. `unmute`) is a `422`.

**Remote keys** go to the TV's companion `remote.*` entity, found through HA's
device registry (`ha_client.find_companion_remote`: same device → name match →
same-named entity, cached 10 min). The names rarely match (live,
`media_player.office_tv` is driven by `remote.office_tv_remote`), and HA does
not fail a call to a missing entity, so guessing the name lost key presses
silently.

**Routing rule (BUG-28):** the standard `media_player.*` service is used
whenever the entity advertises the feature bit for the requested command
(`supported_features`). Brand handlers (Android TV, webOS, Samsung, Roku) are a
**fallback** for entities that do not advertise it; their key maps were
verified against the HA integrations, and an unmappable command fails fast.
`PLAY_MEDIA` is bit `512`.

### `POST /execute/media/status`

Returns `{active, available, all_players}`. Each player is enriched for the UI:
state/metadata/volume, plus `media_content_id`, `media_position_updated_at`,
`shuffle`, `repeat`, `group_members`, `app_name`, `icon_kind` (`tv`/`speaker`)
and `ma_player_id` for Music Assistant players. Optional `area` / `entity_id`
filters. Until the event hub cache is wired into execution, this performs the
HA states read itself; the hub snapshot remains the source of truth for SSE.

### `POST /execute/media/state/sync`

Local (browser/Capacitor) players report their own state
(the UI sends `entity_id: "web_player"`; `local`, `browser` and `android` are
accepted aliases) so the dashboard widget, the Android home-screen widget and
voice see what is playing. `MediaStateSyncRequest` carries the same enriched
fields as above. Rules:

* `MediaPlayerProvider` reports on every play/pause/track change and every
  15 s while playing, from any page.
* A local report that is not `playing` never takes the "chosen device" back
  from a speaker the person picked (it is acknowledged and dropped).
* `status` treats a stored local `playing` row older than 2 min (paused: 30 min)
  as gone (the app was closed mid-song) and does not report it as active.
* Picking an HA speaker on the Media page records it as the chosen device
  (`state: "idle"`), which `transport` without an `entity_id` then targets.

### MA control socket (`WS /api/ma-jsonrpc`)

The only way the browser talks to MA. Two server-side gates apply to every
client→MA frame:

1. **Command allowlist** (`services/gateway/ma_allowlist.py`, 49 commands):
   anything else is answered with
   `{"error_code": "forbidden", "message_id": "<same id>"}` and never forwarded.
2. **Per-user player scope** (`services/gateway/ma_scope.py`): commands that
   reference `player_id`/`queue_id`/`target_player`/`source_queue_id`/
   `target_queue_id`/`child_player_ids` must map to an entity the user may
   control (same rules as `verify_entity_access`). The user's own web player
   (its `sendspin` client id is recorded from `client/hello`) is exempt.

---

## 4b. Alarms as media (`alarm_content`)

A rich alarm is a list of content items Execution plays in order and loops
until stop or snooze (`services/execution/handlers/alarm_content.py`,
`alarm_delivery.py`, `alarm_loops.py`). Each cycle builds a list of segments
and the delivery announces or plays each one on the alarm's targets:

| Kind | What plays | Limits |
|---|---|---|
| `weather` | Kokoro TTS of the current conditions for the person's place | Nothing to say when the source is unreachable; skipped, the loop goes on |
| `calendar` | Kokoro TTS of today's events | Skipped with no events, or when the calendar backend is down |
| `funny` | one generated line, spoken | Generated locally; skipped if the generator fails |
| `chime` | the alarm's sound through `play_media` (ESPHome alert, MA, Cast) | `sound` is one of the alarm sounds the UI offers |
| `music` | a Music Assistant query (playlist, artist or song) | MA only; without a query it uses the person's default wake music; skipped if MA is unreachable |
| `tts` | the person's own message, spoken with Kokoro | at most 500 characters |

Every kind degrades to the plain chime rather than failing the alarm: a
builder never raises, and a segment the target cannot play is dropped, so the
alarm always rings. The list is capped at 12 items and validated both in the
UI (`AlarmContentEditor.tsx`) and again in Execution. An alarm with no
`alarm_content` keeps the classic path (its sound and its spoken title). The
loop lives in the Execution process and is capped at 2 h; a claim in Redis
keeps one loop per `(timer, occurrence)` across replicas, and the stop state is
checked between items so a Stop from any device ends the loop on every target.

### Music Assistant (`POST`/`GET /api/media/stream/music-assistant`)

* `POST` starts playback on the target player via the MA WebSocket
  (`player_queues/play_media`, replace), waits up to 15 s for the queue to
  report a stream URL, caches it for later byte `GET`s and returns
  `{"status": "SUCCESS"}` (no URL, no bytes).
* `GET` resolves the stream URL for a queue that is already playing
  (`player_queues/get`). No resolvable session → `409`; start playback with
  `POST` first.
* The gateway holds no long-lived MA connection: each request uses a
  short-lived client and disconnects.

### Audiobookshelf session HLS

`GET /api/media/stream/abs-session/{session_id}/{track_index}` (and the
`/{segment}` sibling). ABS 2.x removed `GET /api/items/:id/stream`, so playback
is session-based: the execution service starts a session
(`POST /api/items/{bookId}/play`, or `.../play/{episodeId}` for podcasts) and
hands the device this URL. A session id is the capability; no ABS key is used
on `/public/session/...` or `/hls/...`. The playlist only appears once ABS has
started transcoding; a cold session is polled and answers `504` if it never
appears. Book tracks are 1-based (`media.tracks[0].index`), podcast episodes 0.

### Execution file server (`:8888`)

Locally generated media (TTS announcements, timer audio, cached video) is
served from `http://<execution-host>:8888/media/<id>?user=&mt=`. The server
verifies the signed media token before answering. The TTS byte cache is a
byte-ledgered LRU (32 entries / 128 MiB, reads refresh recency) and a hourly
lifespan task deletes `.mp4`/`.mp4.part`/`.wav` older than 24 h from the temp
media directory (the YouTube cookie jar is never touched).

---

## 6. Events (`GET /api/media/events`, SSE)

One hub per user (`services/gateway/media_events.py`) fans out normalized
events from HA (`state_changed` for `media_player.*`) and MA
(`player_updated`, `queue_updated`, `queue_items_updated`,
`queue_time_updated`). The stream starts with:

```text
retry: 3000

event: snapshot
{"type":"snapshot","players":[…normalized players…]}

event: player
{"type":"player","output_id":"media_player.kitchen","state":"playing","item":{…},"position":0,"volume":35,"muted":false,"shuffle":false,"repeat":"off","available":true,"group_members":[]}

event: queue
{"type":"queue","output_id":"ma:abcd","items_changed":true}

event: heartbeat
{"type":"heartbeat"}
```

Heartbeats arrive every 15 s when idle; the hub subscribes on the first
listener and stops 60 s after the last one leaves. Hubs are keyed by user and
never cross. Clients should reconnect on error, re-take the snapshot, and fall
back to 10 s status polling when the stream is down. The media screens do
exactly that through `features/media/engine/statusFeed.ts` (one shared,
ref-counted feed: one full `status` read for names, then the stream; polling
only after it has been down 5 s). The Remote page still polls `status`.

---

## 7. UI

Files: `features/media/` (the media section, §6 of `docs/MEDIA_OVERHAUL.md`):
`pages/` (`MediaRoutes` behind `/media/*`, `MediaScreen` frame, Listen Now,
Search, Library, album/artist/playlist, book, podcast), `components/` (cards,
rows, the item menu, the output picker, the mini player, Now Playing, the
queue and output sheets, shortcuts), `store/` (zustand: selected output and
every remote player), `engine/` (adapters per output kind, `usePlayback`, the
event stream, `maRpc`, the Sendspin audio output, tab lock, OS media session,
Audiobookshelf progress), `api/` (query keys, typed client, queries).
`pages/Media.tsx` only re-exports the routes. Also `pages/Remote.tsx`,
`lib/maWebPlayer.ts` (the web player hook), `context/MediaPlayerContext.tsx`
(app-wide mount, state reporting, tab lock, media session, Android bridge),
`context/webPlayerContext.ts` (the bare context and `useOptionalWebPlayer()`,
so widgets can reach the player without importing the engine),
`components/widgets/ActiveMediaWidget.tsx` (dashboard card),
`plugins/jarvisMedia.ts` + Android `MediaPlaybackService` / `JarvisMediaPlugin`.

### Media section

* **Playing on**: a chip in each media page's header names the output the
  controls drive and opens the list: "This device" (the web player) first,
  then every HA media player, then Music Assistant players HA does not also
  expose (matched via `ma_player_id`; our own Sendspin player is never listed
  twice), each with what it is playing; offline devices are dimmed. A speaker
  already playing is followed automatically until the person picks; the
  choice is remembered across restarts. Picking a speaker does **not** stop
  the web player.
* **One routing for every action** (`engine/adapters`, `usePlayback`): this
  device → the web player; `ma:<id>` → `POST /api/media/ma-command`; an HA
  entity → `/execute/media/*`. Play, Play next, Add to queue, transport,
  seek, volume (150 ms debounce, optimistic, 1.5 s grace), mute, shuffle and
  repeat all go through it; remote outputs roll back with a toast when the
  device refuses. Audiobookshelf books are resolved with
  `POST /api/media/ma-library-uri` for MA outputs and start an ABS session on
  HA speakers; a failed lookup is shown, never replaced by a guessed URI.
* **Listen Now** (`/media`): the active output's card, "Playing in your home",
  then Continue listening, Recently played, Your playlists, Favorites and Radio
  from `GET /api/media/home`, each with skeleton, empty, partial (one service
  down) and error states.
* **Search** (`/media/search?q=&type=`), **Library** (`/media/library/:tab`,
  paged as it scrolls), **album / artist / playlist**
  (`/media/<kind>/<provider>/<id>`), **book** (`/media/book/<id>`: chapters,
  resume, ±15/30 s, speed, Mark finished, progress saved back every 15 s) and
  **podcast** (`/media/podcast/<id>`: episodes newest first).
* Every card and row has a "…" menu: Play next, Add to queue, Go to artist /
  album, Favorite.

### Web player engine (`lib/maWebPlayer.ts`)

* Connects lazily (first play), over two gateway WebSockets: `/api/sendspin`
  (audio) and `/api/ma-jsonrpc` (control). Concurrent callers share one
  connection attempt.
* `connectionState`: `DISCONNECTED` → `CONNECTING` → `CONNECTED`; on an
  unexpected close of either socket it tears down (sockets + `<audio>`), goes
  `RECONNECTING` and retries with backoff 1 s, 2 s, 4 s … 30 s, up to 10 tries,
  then `FAILED` (the card shows **Reconnect**). Returning to the app or coming
  back online retries at once. `disconnect()` stops retrying.
* `stop()` sends `players/cmd/stop` and clears the now-playing fields, which
  also removes the Android notification and reports `idle`.

### Playback outlives the page

The web player is mounted once above the router (`MediaPlayerProvider` in
`App.tsx`), so switching tabs never stops it; pages read it with
`useSharedMAWebPlayer()`. On Android, `MediaPlaybackService` (a
`mediaPlayback` foreground service while playing) keeps the WebView alive in
the background and shows a MediaStyle notification / lock-screen controls
(play, pause, next, previous) that route back to the web player through
`JarvisMediaPlugin`. Paused: the notification stays but the service leaves the
foreground. Nothing loaded: the service is stopped (it is not touched at all
until something has played). Swiping the app away from recents still stops
playback (the service is `START_NOT_STICKY`; there is no web player to resume).

### Dashboard widget

`ActiveMediaWidget` polls `POST /execute/media/status` every 5 s and shows the
active player. When that player is this app's own web player
(`entity_id: "web_player"`), play, pause, next, previous, seek and volume go
straight to the in-app player through `useOptionalWebPlayer()`: the server only
holds the web player's last report, so a `/execute/media/transport` call would
change that record while the audio kept playing. Every other player (and any
other command) goes through `/execute/media/transport`. Seek and volume drags
are debounced (200 ms) so only the settled value is sent.

### Remote page

Lists HA media players from `status` (TVs first; the web player is excluded),
starts on a TV that is on, and shows the device's own power state, volume and
mute (polled). Buttons: power (`power_on`/`power_off` by state), d-pad + OK
(`up/down/left/right/select`), back, home, menu, previous/play-pause/next,
volume −/+ (±5 %, or `volume_up/down` when the device reports no level),
slider (debounced `volume_set`), mute (`volume_mute` with an explicit
`muted`). Offline devices show a message instead of dead buttons.

### Mobile

Touch targets are ≥ 44 px everywhere on both pages (checked with Playwright at
360 px / 130 % text, 412 px and 1280 px, no horizontal overflow); the device
strip scrolls sideways on phones and wraps on desktop, keeping the selected
device in view; the browse dialog is a bottom sheet sized with `dvh` and the
safe-area inset.

## 8. Contract tests

* `services/gateway/tests/test_media_schema_contract.py` dumps every model in
  `media_models.py` to `services/ui/src/features/media/__generated__/schemas.json`
  (`UPDATE_MEDIA_SCHEMAS=1 pytest …` regenerates) and fails CI when the dump
  drifts from the models.
* `services/ui/src/features/media/schemaContract.test.ts` validates realistic
  fixtures against the dump with ajv (`strict: false`, draft 2020-12) and
  asserts every generated schema has a fixture.
* Endpoint tests: `services/gateway/tests/test_media_endpoints.py`
  (merges, partial upstreams, exact MA/ABS arguments, 404/422/502, progress
  proxy) and the anonymous-access matrix in
  `test_anonymous_access_is_refused.py`.

## 9. Troubleshooting

* **401 on every media route**: the caller was not proven; sign in again.
  There is no anonymous fallback by design.
* **“Music Assistant is unreachable”**: per-user `mass_url`/`mass_token`
  missing or MA down; check Identity settings, then MA on its own port. The
  same pattern names ABS failures. A person's own MA failure is reported as
  `FAILURE` and is never silently played under the household account; `/browse`
  through HA is not available for an own-server user.
* **Transport does nothing**: check `supported_features`: a feature the
  entity does not advertise falls through to the brand handler, and an
  unmappable command is rejected loudly. For remote keys, check which
  `remote.*` entity the execution log says it sent to (`[android_tv] Sending …
  to remote.…`); it must be the TV's companion entity.
* **Dashboard says the web player is playing but nothing is**: the app stopped
  reporting (closed, offline). It clears itself after 2 min.
* **Web player keeps "reconnecting"**: the gateway's `/api/sendspin` or
  `/api/ma-jsonrpc` proxy cannot reach MA; after 10 tries the card offers
  Reconnect.
* **Stream 409**: playback has not been started (or has ended); POST the
  stream route first. **504** on an ABS session means ABS never produced the
  HLS playlist.
* **Stale player list**: the SSE hub stops after 60 s without listeners;
  reconnect and wait for the snapshot.
