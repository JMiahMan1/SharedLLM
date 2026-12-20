# Video app (YouTube and other video platforms): plan

Status: **planning, not started.** Proposed on 2026-12-19.

## Goal

Add a dedicated video app to Jarvis OS that makes watching and organizing online
video feel first-party instead of a voice-command side effect. It should handle
most public video platforms, starting with YouTube, and provide:

- **Internal subscriptions** - subscriptions stored by Jarvis per person and/or
  for the household, with no Google or YouTube account required.
- **Cached videos when requested** - an explicit offline/save action that
  downloads a video to the household server for reliable playback and later
  viewing on the web, mobile, and TVs.
- **A clean, private viewing experience** - no Google tracking, no algorithmic
  feed owned by an outside platform, no comments/social graph, and consistent
  mobile-first UI that fits the rest of Jarvis.

This document defines the scope, proposed architecture, phases, and the
decisions that still need to be made before implementation starts.

## What exists today

Several pieces already work and should be reused rather than duplicated:

- **Search and playback engine (`services/execution/handlers/video.py`,
  `media_finder.py`, `main.py`).** Execution already has `yt-dlp` and ffmpeg
  (`yt-dlp[default]` + `yt-dlp-ejs` pinned in `services/execution/Dockerfile`),
  searches with `ytsearch`, resolves direct URLs, extracts audio, and downloads
  progressive MP4 files for screens/Roku/other media players
  (`/execute/video/play`).
- **Safety and parental controls (`services/execution/video_safety.py`,
  `services/identity/models.py`).** Admin settings `video_safe_search` and
  `video_blocklist` exist; minors and unrecognized speakers are always treated
  as strict, 13+ is refused for a minor or shared screen, 18+ is always refused,
  and unchecked ratings are refused. This must apply to the video app too.
- **Signed media delivery (`services/shared/media_token.py`,
  `services/execution/main.py`).** Execution has a small media file server
  (port 8888) with `?mt=<signed token>&user=<user>` auth and Range support.
- **Cast/TV handlers (`services/execution/handlers/{roku,samsung,android_tv,
  tv_stage,video}.py`, `services/homehub/drivers/*`).** Playing a video on a TV
  or Roku already has brand handlers and capability-aware target selection.
- **Storage primitives (`services/storage/artifacts.py`).** The storage service
  has artifact metadata, per-user quotas, a local storage provider, and signed
  URLs, but it is built around workspace artifacts with a 24-hour undo window,
  not a video library or a long-lived cache.
- **UI today.** There is no video browsing page. The Media page is
  music/audiobooks/podcasts; chat link cards can embed a YouTube video
  (`youtube-nocookie.com`); video play is mostly initiated through Jarvis or
  cast/remote flows.

### Gaps this app fills

- No persistent video catalog, channel pages, watch history/resume across
  devices, or watch-later/playlist organization.
- No subscriptions independent of YouTube/Google accounts.
- No persistent video cache: downloaded videos live in `TEMP_MEDIA_DIR` and are
  pruned after 24 hours; they are not addressable as a library item.
- No dedicated UI for browsing a feed, searching across platforms, managing
  subscriptions, or seeing download/cache status.
- Platform handling is YouTube-centric (URL patterns, search, metadata);
  other yt-dlp-supported sites are not surfaced consistently to the user.

## Scope

### Platforms

- **First-class: YouTube** (regular videos, Shorts as normal videos, channel
  and playlist feeds; live streams can be played but are not cached).
- **Broad support: other public platforms supported by yt-dlp**, exposed
  through a platform adapter registry after they are explicitly enabled -
  examples: Vimeo, Rumble, PeerTube, Dailymotion, and other public sites with
  reliable extractors. Platform availability should be admin-configurable, not
  hardcoded per household.
- **Out of scope:** DRM-protected services (Netflix, Disney+, Prime Video, etc.),
  paywalled/private content, bypassing login/consent/region restrictions,
  live-stream recording, uploading, comments, and social features.
- Download/cache must respect copyright and the terms of the source platform.
  The app should make the legal/terms trade-off explicit for an admin and
  prefer platform APIs/feeds where available.

### Core user capabilities

- Browse a **Subscriptions feed** (chronological new uploads from subscribed
  channels/playlists, grouped by day/channel, with watched/unwatched state).
- **Search** across enabled platforms and save results as subscriptions or
  cache requests.
- **Channel page** with recent videos, subscribe/unsubscribe, and optional
  auto-cache preference (off by default until decided).
- **Watch page** with an in-app player, title/channel metadata, description,
  captions where available, cast-to-device, save offline/cache, play next,
  watched/progress tracking.
- **Library**: subscriptions, playlists, watch later, continue watching,
  history, cached/offline videos, and downloads in progress.
- **Internal subscriptions**: per-person and/or household shared lists; no
  external account needed. Kids' subscriptions follow parent/Guardian policy.
- **Explicit caching**: a "Save offline" action queues a download, shows
  progress, lets the user cancel/retry/delete, and makes the cached file
  playable from the app, TVs, and supported devices even if the source removes
  the video.
- **Casting and voice**: cast a live or cached video to a TV/Roku/Streaming
  device; Jarvis can "play/save/subscribe" via assistant tools, with existing
  safety screening.
- **Mobile/tablet**: mobile-first layout, touch-friendly player controls,
  background/PiP behavior where supported, and server-cache playback over LAN
  or remote access. Device-local offline downloads are a separate decision.
- **Privacy**: no third-party analytics or tracking pixels in the app; no
  Google account connection by default; no embedded YouTube player by default
  (direct/cached playback), with an "open on source" link where appropriate.

## Proposed architecture

### New `video` service

A small household-hosted service, following the same pattern as the other
Jarvis services:

- SQLite metadata store on the household server; internal-secret protected;
  no online model dependency.
- Owns **channels, subscriptions, playlists, video metadata, watch progress,
  cache catalog/jobs, and refresh state**.
- Exposes internal APIs for the gateway and a scheduled refresh worker for
  subscription feeds.
- Does not duplicate yt-dlp/ffmpeg: extraction, download, and playback
  processing stay in `execution`, which already has the pinned toolchain and
  media file server. The video service asks execution to resolve/download and
  records the result.
- All user-facing requests go through the gateway; the browser never calls
  third-party video sites for app data by default.

### Services and ownership

| Service | Responsibility |
| --- | --- |
| `video` (new) | Catalog, subscriptions, channel/playlist metadata, feed refresh worker, watch/progress state, cache queue/policy/index, internal API |
| `execution` | yt-dlp search/metadata/download, ffmpeg merge/transcode, video safety screening, signed media file server, cast/TV playback handlers |
| `gateway` | Authenticated `/api/videos/*` routes, streaming/playback tokens, cache-job events (SSE), assistant tool routes, cast integration, rate limits |
| `ui` | `/videos` app route and navigation entry: feed, channel, search, watch, library, subscriptions manager, cache/download UI; mobile-first |
| `identity` | Roles/minors/Guardian checks, global settings (platform allowlist, quotas, cache retention, kids policy), audit records |
| `telemetry` | Push notifications for new subscription uploads and optional cache completion/failure, with categories and quiet-hours awareness |
| `homehub` / TVs | Existing cast targets, playback status and remote-control integration |

### Data model (initial)

- `platforms` / adapter registry: platform key, display name, enabled flag,
  URL patterns; no household-specific values in code.
- `channels`: platform, external channel id, name, avatar/thumbnail reference,
  source feed URL, last refreshed, metadata.
- `subscriptions`: owner scope (user or household), channel/playlist target,
  notification preference, auto-cache preference (default off).
- `videos`: platform, external id, channel, title, description, duration,
  published time, thumbnails, captions metadata, age/rating facts, source URL.
- `user_video_state`: per-user watched state, resume position, last viewed,
  rating/favorite if added later.
- `playlists` / `playlist_items`: user-owned playlists and watch-later.
- `cache_entries`: video id, quality, file size, checksum, status
  (`queued`, `downloading`, `processing`, `ready`, `failed`, `expired`),
  retention/pinned flags, created/accessed times.
- `subscription_events`: dedupe key for new-upload notifications.

### API sketch (`/api/videos/*` behind the gateway)

- `GET /feed?filter=...` - subscriptions feed with cursor/paging.
- `GET /search?q=&platform=` - enabled-platform search (through execution).
- `GET /channels/{platform}/{id}` - channel metadata and recent videos.
- `GET/POST/DELETE /subscriptions` - list/add/remove per-user or shared
  subscriptions; `POST /subscriptions/import` if import is approved.
- `GET /videos/{id}` / `POST /videos/{id}/progress` - detail and resume state.
- `GET/POST /playlists` - playlists and watch later.
- `POST /videos/{id}/cache` - request an offline copy; `GET /cache`,
  `GET /cache/{id}/status`, `DELETE /cache/{id}`, `POST /cache/{id}/retry`.
- `POST /videos/{id}/cast` - play live or cached video on a resolved device.
- `GET /stream/{cache_id}` or signed media redirect - browser/TV playback
  using `shared/media_token.py`; never expose cache files without a signed
  token and user/role check.
- `GET /events` (SSE) - cache progress and subscription refresh status.

### Feed refresh and notifications

- Adding a subscription accepts a channel/playlist URL or an in-app search
  result; no Google login is required.
- The refresh worker uses the most reliable available public source per
  platform (RSS/Atom/WebSub where offered, yt-dlp metadata/channel listing
  fallback), respects rate limits/backoff, and deduplicates by platform id.
- New uploads can create a push notification through the existing
  ntfy/UnifiedPush/telemetry path, with a per-user preference and quiet-hours
  behavior (shared quiet-hours helper is a separate P0 dependency).
- The feed is chronological and user-controlled; there is no external
  recommendation algorithm or tracking.

### On-request cache pipeline

- The user presses **Save offline** on a video (or an approved playlist).
  The app shows selected quality/subtitle options and estimated size before
  queueing.
- `video` checks permissions, quota, and safety; `execution` resolves the
  video, runs the existing `video_safety` screening, downloads with yt-dlp to
  a temporary path, verifies size/format, and promotes it into a durable
  cache location.
- Default format is a broadly compatible MP4 (H.264/AAC) with optional
  subtitles saved as WebVTT. Audio-only caching can reuse the existing audio
  extraction path if enabled.
- Cache files live in a persistent household cache volume (not
  `TEMP_MEDIA_DIR`). The metadata database records ownership, size, quality,
  checksum, status, last access, and retention policy.
- Eviction: explicit delete always works; LRU/TTL eviction applies when a
  household or per-user quota is exceeded, and pinned/offline items are kept
  until unpinned or expired. Active playback is not evicted underneath the
  user.
- Cache playback uses signed media URLs and the same Range/streaming support
  the execution media server already provides; TVs/Roku can receive a signed
  URL just like live playback today.
- Account deletion and privacy export/purge hooks remove a user's cache
  entries and subscription state like other services.

### Safety, kids, and privacy

- Every search result, live play, and cache request passes through
  `video_safety` with the existing setting rules: strict for minors and
  unrecognized speakers, 13+ blocked on shared screens/minors, 18+ always
  blocked, blocklist enforced, unknown rating refused.
- Kids' subscriptions/cache requests can require parent approval; this is a
  policy decision, not a hardcoded household rule.
- Guardian/screen-time integration should be explicit: video app playback can
  be counted under existing screen-time rules if approved as a decision.
- No Google/YouTube account login or OAuth token is required for the default
  experience. If a platform later needs optional linked credentials, it must
  use the existing per-user credential store and never appear in logs.
- No third-party scripts or tracking in the UI; cached files and metadata stay
  on household infrastructure. All cache/subscription admin actions are
  auditable.

### UI shape

- New navigation entry **Videos** (route `/videos`; sub-routes for channel,
  watch, subscriptions, cache library).
- Home: Continue watching, Subscriptions (new since last visit), Saved offline,
  and Search.
- Mobile-first: bottom-friendly navigation within the app, large touch
  targets, reliable loading/empty/error/offline-cache states, accessible
  controls and captions.
- Cache UI: per-video status chip, save/cancel/retry/delete, storage usage in
  Settings/Admin, clear explanation when quota is full.
- Existing Jarvis look and theme support; no duplicate media-player state
  machine where a shared player/transport can be reused.

## Phases

0. **Decisions and spike (this plan).** Resolve decisions below; validate
   yt-dlp metadata/feed extraction and a persistent cache volume on the live
   stack; confirm supported platform list and storage path. No production code
   until scope is agreed.
1. **Core video app and playback.** New `video` service skeleton, gateway
   `/api/videos/*`, `/videos` UI with search, channel/watch page, playback via
   existing execution streaming/casting, and basic watch progress. No
   subscriptions or persistent cache yet.
2. **Internal subscriptions and feed.** Add channel/playlist subscriptions
   (per-user/shared scope), subscription manager UI, scheduled refresh worker,
   feed view, import/export if approved, and new-upload push notifications.
3. **On-request cache and offline library.** Durable cache queue/worker,
   quality choices, quota/eviction, cache status UI, requests/cancel/retry/
   delete, cached playback in web and on TVs/Roku, and account-deletion purge.
4. **Family, kids, and Jarvis integration.** Parent/Guardian policy for kids'
   subscriptions/cache, screen-time integration if approved, Jarvis voice and
   assistant tools (`play`, `save offline`, `subscribe`), family-chat/card
   sharing, cast/remote polish.
5. **Hardening and release.** Real-device checks for phones/tablets/TV/Roku,
   accessibility, backups/restore and export for subscriptions/cache state,
   docs update in FEATURE_MAP/PENDING_TASKS/MEDIA_PLAYER, and release notes.

## Decisions to make

1. **Name and scope.** Call the app **Videos** (with YouTube as the first
   platform) or **YouTube**? Which additional platforms are enabled at launch,
   and should the admin be able to toggle platforms from settings?
2. **Subscription ownership.** Per-person only, household shared only, or both
   (recommended: both - a shared household list plus private personal lists,
   with kids governed by parent policy)?
3. **Adding subscriptions.** Channel/playlist URL or in-app "Subscribe" button
   first; do we also need OPML/JSON import from an existing YouTube/reader
   subscription list? Is importing a Google/YouTube account explicitly out of
   scope (recommended: yes, no Google login)?
4. **Caching behavior.** Confirm "cached videos when requested" means an
   explicit Save offline action by default. Should subscribed channels also
   support optional auto-cache of new uploads (off by default)? What default
   quality (recommended: 720p or up to 1080p), and should audio-only/subtitles
   be selectable?
5. **Cache storage and quotas.** Use a dedicated persistent video-cache volume
   managed by `execution`/`video`, or extend the storage service's artifact
   backend for this? What are the household and per-person storage budgets,
   retention (keep until deleted vs TTL/LRU), and who can pin/keep videos?
6. **Legal/terms posture.** Confirm only public, personal-use, non-DRM video
   caching with an admin acknowledgement for platforms whose terms restrict
   downloads; keep DRM/paid/private content out of scope.
7. **Kids and Guardian.** Can kids add their own subscriptions/cache videos,
   or do parents approve? Should the video app's playback time count toward
   existing screen-time limits and be visible on the Guardian page?
8. **Notifications.** Should new uploads push immediately, batch into a daily
   digest, or stay in-app only by default? Which watch-history/dedup rules?
9. **Playback privacy.** Default to direct/cached playback with no third-party
   embed, and offer "Open on source" for commenting/sharing? Is embedding the
   YouTube nocookie player ever needed?
10. **Phone offline copies.** Start with household-server cache streaming to
    phones/tablets, or also download files into the Android app for true
    offline playback? If native downloads are required, what is the
    Wi-Fi/charging/storage policy?
11. **Live and TV behavior.** Confirm live streams are playable but not
    cacheable, and that casting cached videos to TVs/Roku is in the first
    cache release rather than a later phase.
12. **Existing voice play path.** Keep voice `"play <video>"` working through
    the current execution fast path initially and have the video app use the
    same screening, then migrate it to the video service once subscriptions/
    cache ship. Agree this avoids breaking current TV/voice behavior.
