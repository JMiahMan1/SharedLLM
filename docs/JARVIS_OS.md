# Jarvis OS: local-first apps, shared family brain, and collaboration suite

Status: **active umbrella goal, already in progress.** This page is the Jarvis
OS product direction; existing services, the Android app, and the other clients
are the foundation it is built from. For connected-service use cases, milestone
sequencing, and feature-maturity gates, see
[JARVIS_OS_ROADMAP.md](JARVIS_OS_ROADMAP.md).

## What Jarvis OS is

Jarvis OS is the household's own local-first, Biblical-worldview platform across
phone/tablet, desktop, household hub, and satellites. It plays three inseparable
roles:

1. **Replacement suite:** first-party, local-first alternatives to the
   data-harvesting apps the family depends on (notes, mail, chat, audio
   assistant, media, books, study, creation, programming, graphics, 3D, R&D,
   writing, games, storage, etc.), with parity, import/export, and better
   everyday UX.
2. **Shared family brain:** one private household context connecting voice,
   HomeHub, knowledge/RAG, memory, calendar/routines, media/books/Bible,
   workspaces, health/family data, presence, and devices so Jarvis understands
   and helps across the family's life rather than acting as isolated apps. It
   respects roles, per-person privacy, and existing boundaries; private journals
   and couple/Beloved data stay private.
3. **Collaboration suite:** shared spaces for the family to think, plan, study,
   create, play, and work together - family chat, shared notes/writing,
   workspaces/projects, media/books/study, games/events, files/photos, and
   parent/admin workflows with Guardian/roles hooks.

## Goal

At its foundation, Jarvis OS is the household's local-first, Biblical-worldview
platform across phone/tablet, desktop, the household hub, and satellites. On
Android in particular, Jarvis is replacing the everyday apps that depend on
harvesting or using our data with first-party alternatives that:

1. keep the person's and household's data local-first and under their control;
2. match or beat the incumbent apps in features, speed, and everyday polish;
3. are designed from a Biblical worldview rather than merely wrapped in Bible
   verses or stripped down to a "religious" subset; and
4. work together across phone, tablet, desktop, and the household Jarvis hub.

The target list is broad: notes, mail, audio assistant, chat, games, cloud
storage/files, music/media storage and playback, books, podcasts, creation and
playing, programming, graphic editing, 3D modeling and printing, research and
development, writing, Biblical research and study, and the adjacent household
apps that follow. Much of Jarvis OS already exists and is deployed: HomeHub,
media, Bible, voice assistant, family hub/games, Workspace Studio, storage/RAG,
Android voice/wake/Guard/offline primitives, identity/roles, and more. The
ongoing work is to finish the replacements category by category, move the
underlying data off third-party clouds, and make each replacement genuinely
better than what the family depends on now.

This document is the Jarvis OS umbrella strategy and portfolio framing.
Individual categories still keep their own plans (for example
[FAMILY_CHAT_PLAN.md](FAMILY_CHAT_PLAN.md),
[VIDEO_APP_PLAN.md](VIDEO_APP_PLAN.md), and [BIBLE_STUDY.md](BIBLE_STUDY.md));
this page keeps the shared principles, data model, portfolio map, quality bar,
phases, and open decisions in one place so existing work and new work point in
the same direction.

## Core principles

### 1. Data stewardship first

- **Local-first by default.** The phone or tablet is the first copy for personal
  working data, with an encrypted offline store, offline queue, and local reads
  even when the hub is unreachable. The household hub provides durable backup,
  sync, family sharing, search/RAG, and heavy compute.
- **Household-hosted, not rented.** Sync, storage, mail relay/archive, chat, and
  media metadata stay on infrastructure the family owns (Jarvis services and
  the household storage volume). No third-party analytics, ad IDs, trackers,
  contact-upload "features", or cloud lock-in.
- **Everything is exportable and deletable.** Every replacement exposes an
  open-format export, account/data deletion, and import from the incumbent. No
  feature may create data that cannot leave with the person who made it.
- **Least privilege.** Ask only for permissions the feature actually needs.
  Microphone/camera/location/visibility are explicit, attributable, and
  revocable. Audio is not stored unless the user saves it; raw health, location,
  couple chat, and journal data keep their existing privacy boundaries.
- **Encryption and keys are part of the product.** At-rest protection on the
  device and hub, TLS in transit, encrypted backup/export, key rotation and
  re-enrollment paths, and a documented recovery story for the household admin.
- **No covert monitoring.** Jarvis's family safety tools are visible,
  parent-authorized, and bounded (see [APP_VETTING.md](APP_VETTING.md),
  [MDM.md](MDM.md), and the Windows Guard plan). Replacing data-stealing apps
  must not mean building our own surveillance app.

### 2. Shared family brain and collaboration suite

Jarvis is more than a bundle of standalone replacements. Every app should
contribute to and benefit from one household context under existing role and
privacy boundaries: search/RAG, memory, identity, notifications, routines,
HomeHub/device state, and shared family spaces. Collaboration is first-class:
chat, shared notes/docs/writing, projects/workspaces, study, media, games, and
parent/admin workflows should work together across people and devices, while
private/personal and couple/Beloved data stays excluded from shared context.

### 3. Replace, don't merely wrap

For each category the goal is a native Jarvis experience with real parity:
local data model, import/export, Android integrations (share targets, widgets,
document provider, background work, notifications, Assist role), and hub
services where sharing or heavy compute needs them. Embedding an external
website or forwarding to a third-party API is only an interim bridge, never the
final product.

### 4. As good or better, with a Biblical worldview

A replacement must be competitive on the things people actually judge apps by:
opening fast, looking calm and modern, searching instantly, working offline,
not losing edits, respecting battery and bandwidth, supporting widgets and
sharing, and matching the incumbent's top workflows. "Christian" is not an
excuse for a smaller or clunkier app. The worldview is expressed in both:

- **what the app contains and allows** - truthfulness, honesty, purity and
  modesty, age-appropriate content, no occult/new-age promotion, no gambling or
  loot boxes, no manipulative engagement; and
- **how the app treats the person** - no infinite-scroll/ad tech, no dark
  patterns, no thirst for notifications, rest/Sabbath-aware defaults, privacy
  as hospitality, clear AI disclosure and citations, and respect for parents,
  family authority, and the dignity of every person.

### 5. One shared platform, many apps

Replacement apps should share Jarvis's identity, roles, storage/sync, offline
engine, design system, search/RAG, notifications, backup/export, and AI
gateway instead of each becoming a new silo. New services are added only where
the domain needs them (mail, chat, notes, video, etc.), exposed through the
gateway and the existing React/Capacitor UI where practical. Shared identity,
storage, and search/RAG are also what make the shared family brain and
collaboration surfaces work across apps.

## Data architecture

### Tiers of data

| Tier | What belongs there | Default behavior |
|---|---|---|
| **Device-local** | Current drafts, offline caches, secrets/keys, voice notes before save, device-only app state, private personal data where the user chooses local-only | Encrypted at rest on Android; survives offline; excluded from hub unless sync is enabled; included in a local export/backup |
| **Household-hosted** | Notes, chat, files/photos, mail archive, media libraries, books/podcasts metadata, study notes, projects, health/finance/family data the person shares | Synced through Jarvis services on the family's server; per-user and shared scopes with role/permission checks; included in encrypted hub backup and account export |
| **Optional external source** | Podcast RSS, video/platform streams, IMAP/SMTP mail transport, public library metadata, Bible translations/commentary downloads | Used only for the task with clear consent and minimal data sent; metadata/progress/subscriptions stay local/hub-owned where legally allowed; no mandatory account or tracking; DRM/paid content stays out of scope unless explicitly handled by its owner |

### Local-first building blocks to build once

- **Encrypted local store** on Android (Room/SQLite + encrypted files; Android
  Keystore-backed keys) with schema migrations and attachment storage.
- **Replication/outbox engine:** operation log, optimistic local writes,
  conflict resolution (per-record versions/etags or CRDT-like rules where
  needed), resumable sync, idempotent replay, and clear conflict UI - extending
  the patterns already used by notes drafts/outbox (`noteDrafts.ts`,
  `noteOutbox.ts`) and offline cache/relay (`offline_cache.py`,
  `offline_relay.py`, `family_mesh.py`).
- **Common export/import framework:** open formats (Markdown, JSON, ICS/CalDAV,
  vCard, OPML, EPUB/PDF, IMAP/mbox, standard image/audio/video/3D formats) with
  per-provider importers and an export button in every app.
- **Shared search/RAG indexing:** local device search first, optional hub RAG
  with per-user collections and the "teach Jarvis" consent model.
- **Shared media/file primitives:** upload/download queue, thumbnails, signed
  tokens, background transfer, share sheet, Android documents provider, and
  storage-service attachment references.
- **Identity, roles, sharing and Guardian hooks:** existing users/roles,
  family roles, entity/room permissions, parent/child scopes, quiet hours, and
  screen-time/Guard integration.
- **Design system and mobile primitives:** existing React UI/Capacitor shell,
  theming, accessible components, widgets, notifications/push, voice entry
  points, and test harnesses.

### Sync and offline rules

- Writes commit locally first and show immediately; hub sync is background.
- Reads use the local copy when present and refresh in the background; show
  last-synced time and conflicts instead of silently overwriting.
- Per-category scoping: private journals and couple chat stay E2EE/local-first or
  server-sealed as today; shared family data syncs to the hub with role checks;
  large media is downloaded on request and evictable with pinned exceptions.
- Hub storage is the durable backup; device loss must not lose data, and a
  household admin must be able to back up/export/restore without a vendor.
- No silent external uploads from background jobs. Model calls follow the
  existing local-first inference policy; if an external provider is used, it is
  explicit, logged, and never used for child-sensitive data by default.

## Current portfolio map

Status reflects [FEATURE_MAP.md](FEATURE_MAP.md) on 2026-12-18 plus newer plans;
it is a starting inventory, not a claim that every item is complete.

| Category | What Jarvis has today | Where data lives now / dependency | Main replacement work |
|---|---|---|---|
| **Notes** | Keep-style notes UI, checklists, rich text, attachments, versions, sharing, offline drafts/outbox (`docs/NOTES.md`, `handlers/note.py`) | Markdown/files in **Nextcloud** over WebDAV | Native notes service + local-first Android store/sync, import from Nextcloud/Keep/etc., export, search/RAG, sharing/reminders without Nextcloud dependency |
| **Mail** | Dead email stub (`services/email/main.py` has no app/Dockerfile/compose; gateway `/api/user/...` proxies 404); Identity already has MailCow URL/API key/mailbox fields + discovery; household MailCow server already has most users' accounts (`docs/MAIL_PLATFORM_PLAN.md`) | Core mail server is **MailCow** (existing accounts); no Jarvis mail service/client/admin UI yet | Build MailCow-first Jarvis Mail platform: link/adopt and manage accounts via Jarvis Identity, first-class **Jarvis Email Client** frontend, generic IMAP/SMTP, cloud Outlook/Exchange Online via Microsoft Graph OAuth2 (no on-prem/EWS), parent/admin MailCow config/logs/spam policies, mail automations, opt-in owner-scoped insights; replace dead stub; see `MAIL_PLATFORM_PLAN.md` |
| **Audio assistant** | Phone voice assistant (listen/speak/transcribe), on-device wake word, AssistService/VoiceInteractionService, voiceprint, local STT/TTS options, gateway fast paths, HomeHub satellites (`docs/VOICE_PHONE.md`, `docs/VOICE_RECOGNITION.md`) | Audio processed locally/hub; weather uses public Open-Meteo unless self-hosted; some inference may use Alpaca fallback | Harden fully local/offline assistant paths and app actions, self-hosted defaults for weather/search, explicit outbound-provider controls, continuous improvement of on-device wake/VAD/TTS, phone control center for Jarvis actions |
| **Chat** | Family chat over Nextcloud Talk; Beloved E2EE couple chat; offline BLE mesh hand-off; calls/games/announcements; plan to replace Talk (`docs/FAMILY_CHAT_PLAN.md`) | **Nextcloud Talk** for family chat; private chat sealed separately | Build native internal chat service modeled on Beloved's architecture, local-first cache/sync, migrate Talk history/media or decide import scope, remove Beloved from family chat into its own parents-only app, preserve every feature/UI improvement |
| **Games** | Arcade shelf/live rooms/party TV stage via external arcade service; family trivia/Bible trivia/memory/Draw & Guess/game nights; Workspace Studio single-file game creation; Android game shortcuts (`docs/ARCADE_INTEGRATION.md`, `FEATURE_MAP.md`) | Arcade catalogue lives in separate arcade repo; game state in gateway/Redis; family games in execution | Self-hosted offline/local family game library, first-party educational/worldview games, local save data/export, kid-safe content/age policy, no ads/loot boxes/gambling, screen-time/Guardian hooks, keep party/TV modes |
| **Cloud storage / files / backup** | Storage service with providers (Nextcloud, Calibre WebDAV, local?), signed artifacts, MDM shared School/Library folders, export/backup scripts, RAG indexes (`docs/CALIBRE_LIBRARY.md`, `docs/MDM.md`, `docs/ACCOUNT_EXPORT.md`) | Core files still largely in **Nextcloud**; storage provider abstracts it; no full Android offline file provider yet | Jarvis-native file storage/sync service + Android DocumentsProvider/local cache/photo sync/versioning/share links/conflict rules; migrate off Nextcloud provider where appropriate; encrypted backups, retention, quotas, restore tests |
| **Music & media storage/playback** | Music Assistant + Audiobookshelf integration, radio stations, Sendspin web/Android player, Music Assistant groups/cast, Android background playback/car hand-off (`docs/MEDIA_PLAYER.md`, `docs/MEDIA_OVERHAUL.md`) | Self-hosted MA/Audiobookshelf plus owned/purchased/local files; dependencies on external media sources/accounts exist | Owned-library-first storage/indexing, local offline downloads/cache on phone, complete native background/lock-screen/Android Auto playback, import from streaming services where legal, remove remaining third-party cloud dependencies |
| **Books** | Calibre library (WebDAV read-only shelf, RAG citations), Bible reader, study books import/reformat/read-aloud, read-aloud narration (`docs/CALIBRE_LIBRARY.md`, `docs/BIBLE_STUDY.md`) | Books in Calibre/Nextcloud; Bible service own DB; offline limited on mobile | Native ebook library/reader (EPUB/PDF/etc.), local downloads/offline reading, highlights/notes/bookmarks/progress sync, TTS/read-aloud, import/export, family sharing and parental age filtering; reduce Calibre/Nextcloud runtime coupling |
| **Podcasts** | Audiobookshelf podcasts integration (`abs_podcasts.py`), unified media search/playback | Self-hosted Audiobookshelf; RSS fetched upstream | Offline podcast downloads/subscriptions, OPML import/export, self-hosted RSS fetch/proxy to avoid per-device tracking, skip/speed/sleep timers, queue/sync across devices, no ads/analytics |
| **Creation & playing** | Make Music (`/api/music/songs`, needs `ALPACA_AUDIO_URL`), Draw together + image-edit pass, Workspace Studio assets/narration/decks/games, drawing/game tools (`FEATURE_MAP.md`, `docs/WORKSPACE_STUDIO.md`) | Gateway/workspace/ALPACA services; assets in workspaces or browser memory; not full creative suites | Local project formats + offline editing: audio/music recording/DAW-lite, drawing/painting/photo, video creation, slide/deck/game authoring, export open formats, collaboration/family sharing, AI assist with consent/worldview guardrails; "playing" integrates local media/games/creation showcase |
| **Programming** | Workspace Studio (auto-detected stacks, tests/build/preview in sandbox, art/narration/decks/games), Workspace IDE, Raven agent, GitHub/local git integrations (`docs/WORKSPACE_STUDIO.md`, `docs/RAVEN_HARNESS.md`) | Workspace files on hub/sandbox; git remotes optional; Android client is mainly web UI | Mobile-first code editor/LSP/terminal/git for Android with local repo cache/offline viewing, hub sandbox run/test/preview, local-first project storage/sync, import from GitHub/GitLab or local git without lock-in, kid/learner coding curriculum with ethics/worldview |
| **Graphic editing** | Workspace generates images (`/api/studio/assets/image`) and self-contained game/deck assets; Draw canvas/image-edit pass; no full image editor (`docs/WORKSPACE_STUDIO.md`, `FEATURE_MAP.md`) | Hub/ALPACA assets; browser canvas for drawing; no project format | Native/local-first raster + vector editor (layers, masks, selections, text, filters, retouch/collage), SVG/PNG/WebP/PDF/open formats, optional PSD/ORA import, offline projects, pressure/touch/stylus support, family asset library |
| **3D modeling & printing** | Workspace STL transform endpoint (scale/rotate/translate/fit/center, binary/ascii) (`docs/api_reference.md`); no modeling UI, slicer, print queue | Workspace `.stl` files on hub; no printer integration in repo | Local-first 3D viewer/modeler (STL/OBJ/3MF), primitives/booleans/sculpt/slicing or slicer hand-off, print queue/monitor for self-hosted printers (Moonraker/OctoPrint/Klipper if present), camera/filament tracking, kid-safe print approval, project/export formats |
| **Research & Development** | Raven agent/harness, workspaces, RAG/SQLite-vec, SIM self-improvement memory, trainer/teacher traces, research notes/workspaces, sandbox runtime (`docs/RAVEN_HARNESS.md`, `docs/SIM_MEMORY.md`, `docs/WORKSPACE_STUDIO.md`) | Workspaces on hub, RAG DB, SIM memory Redis/SQLite; no dedicated R&D notebook/local corpus app | Local-first research notebooks with sources/citations/annotations, offline reading/corpus snapshots, experiment logs/reproducible runs, patent/literature tracking, safe web/APIs, team/family sharing, ethics/worldview review, link to workspaces and training |
| **Writing** | Notes editor, Bible study notes, Workspace decks/docs, Beloved studies/notes; no dedicated long-form writing app | Notes in Nextcloud; decks/docs in workspaces; editor primitives in UI | Local-first long-form writing studio: Markdown/docx/EPUB/PDF export, chapters/projects, focus mode, versions, citations/research integration, grammar/spell, offline sync, AI co-writer with disclosure/citations and household content rules |
| **Biblical research & study** | Bible reader, plans, study help with depth, memorization, quizzes, interlinear, imported study books/commentaries, devotionals, VOTD, read-aloud, family sharing (`docs/BIBLE_STUDY.md`) | Bible service SQLite; study books imported to storage; BLB web links; offline limited to last 120 passages; gateway encouragement/freeze routes currently broken | Complete gateway wiring, full offline Bible/commentary/lexicon downloads, original-language/topical/sermon-note workflows, local LLM study help/citations for kids/teens/adults, import/export, family/parental sharing, licensed translations management |
| **Adjacent apps ("etc.")** | Calendar (Nextcloud/Skylight/iCal), Recipes/meal plan/shopping list (partly Nextcloud notes), Health/family/Guardian, HomeHub, contacts not present, photos/backup not native | Mixed: Nextcloud/Skylight/health DB/homehub; many still external | Follow-on portfolio candidates: calendar/contacts/tasks, photos/backup, passwords/authenticator, browser/search, launcher/assistant surface, maps/navigation, translation/dictionary, finance, learning/homework. Prioritize after core data apps and evaluate each with the same replacement gate |

## What "Biblical worldview" means in practice

Use a written review rubric for every replacement and major feature, applied
before release (owner: parent/admin product review plus automated content
checks where possible):

- **Truth and honesty:** clear labels for AI-generated content, citations for
  Bible study/research, no deceptive UI, no fake urgency or hidden costs.
- **Purity and modesty:** age-appropriate content defaults, configurable
  filters for images/video/text, no promotion of occult/new-age practices,
  affectionate content, gambling, or exploitative material; kids/teens have stricter
  defaults enforced server-side and by Guard.
- **Stewardship of time and attention:** no ads, infinite scroll, autoplay
  traps, loot boxes, streak guilt, or engagement-maximizing notifications;
  quiet hours/rest defaults (including Lord's Day/Sabbath-aware options where
  the household wants them); screen-time/Guardian integration is first-class.
- **Family and authority:** parent/child roles, guardian consent, shared family
  spaces, and privacy boundaries are designed in; no hidden accounts or
  surveillance; parents can see/limits what is appropriate without reading
  private Beloved/couple content.
- **Charity and community:** sharing, encouragement, service, hospitality, and
  collaboration features are positive defaults, not growth hacks.
- **Excellence and craft:** honest work, accessible design, reliable sync, no
  data loss; "as good or better" is a stewardship obligation, not a marketing
  claim.
- **Dignity and privacy:** people are not products; data is not harvested,
  sold, or used to train third-party models without explicit consent; AI
  providers are disclosed and configurable.
- **Age-appropriate depth:** Bible study/research/AI answers use child/teen/
  adult depths with citations and parent-review paths where the existing
  system already requires them.

Content and app vetting standards in [APP_VETTING.md](APP_VETTING.md) and the
existing Guardian/roles rules still apply to every replacement and to any
external content source it uses.

## Quality bar and acceptance gate

Every replacement app/feature must pass a written gate before it is called a
"replacement":

1. **Parity inventory:** list the top workflows of the incumbent (at least the
   ones the household actually uses), mark each as matched or intentionally
   out of scope, and get sign-off for any intentional omission.
2. **Import/export:** import existing data from the incumbent(s) and export all
   own data in documented open formats; test a round-trip.
3. **Offline core:** creating, reading, editing, searching, and queuing changes
   work without the hub; reconnect syncs safely and surfaces conflicts.
4. **Performance:** cold start, navigation, search, sync, and media playback
   meet or beat the incumbent on a real mid-range phone/tablet; no unbounded
   background drain.
5. **Android integration:** share targets, widgets where useful, notifications/
   push, background work, document provider/backup, microphone/camera/stylus
   roles, and accessibility (TalkBack, keyboard, font scaling, contrast).
6. **Security/privacy:** encryption at rest/in transit, minimal permissions,
   scoped tokens, no third-party analytics/trackers, redacted logs, export/
   delete, and auditability for admin actions.
7. **Family/Guardian:** roles, kid/teen defaults, quiet hours, screen-time and
   content boundaries; private couple/personal data stays private.
8. **Worldview rubric:** completed review above; content sources and AI prompts
   have citations/guardrails and no dark patterns.
9. **Tests and docs:** unit/server tests, UI/E2E tests, real-device checks, a
   current doc/feature-map/backlog update, and no CI failures.
10. **Family brain and collaboration integration:** contributes to and consumes
    shared household context, search, notifications, sharing, and roles under
    permission boundaries without leaking private data.

If a replacement misses a critical incumbent workflow or fails offline/data
export, it is still **beta**, not a replacement.

## Phased roadmap

The order is chosen to retire the biggest data-harvesting dependencies and
reuse what Jarvis already has. Detailed category plans should be written or
updated before each phase starts. See
[JARVIS_OS_ROADMAP.md](JARVIS_OS_ROADMAP.md) for how these phases map to
cross-service use cases, milestones M0-M5, and L0-L4 feature maturity.

### Phase 0 - remaining foundation and decisions

- Decide Android product shape (see D1 below) and app packaging (D2).
- Write the shared local-first store/sync/outbox design and pick Android
  storage/crypto libraries; define export/import framework and conflict rules.
- Decide sync semantics per data category (device-first vs hub-first, E2EE vs
  server-sealed, retention/backup/key recovery).
- Define shared family brain and collaboration-suite contracts: what each
  service contributes to household search/RAG/memory, how roles and privacy
  boundaries scope it (excluding private journal and couple/Beloved data), and
  which shared collaboration primitives ship first.
- Audit incumbents in use and pick the first three replacements by data pain x
  feasibility (likely Notes, Family Chat, Storage/Files, Bible offline gaps).
- Write the worldview/content review rubric and make it part of the release
  checklist.
- Finish the existing P0 blockers that these depend on (email decision, Bible
  gateway routes, media device checks, etc.).

### Phase 1 - daily essentials

- **Notes:** native notes service + local-first Android store/import/export,
  moving off Nextcloud; search/RAG/sharing/reminders parity.
- **Family chat:** build native internal chat from [FAMILY_CHAT_PLAN.md](FAMILY_CHAT_PLAN.md)
  with offline cache/sync and Talk migration; split Beloved into its own
  parents-only app.
- **Audio assistant:** harden offline/local voice, app actions, self-hosted
  defaults, and explicit external-provider controls.
- **Storage/files/backup:** Jarvis-native storage/sync and Android document
  provider/local cache; replace Nextcloud dependency where practical; encrypted
  backup/restore.
- **Bible study:** fix gateway wiring and expand offline/local study/notes/
  commentary downloads.

### Phase 2 - library, writing, and study

- **Books:** local ebook library/reader, annotations/progress sync, read-aloud,
  import/export and family sharing.
- **Podcasts:** offline downloads/subscriptions, OPML import/export,
  self-hosted RSS fetch, skip/speed/sleep.
- **Music/media:** owned-library-first local/offline playback, native Android
  background/media controls, import and family libraries; retire remaining
  third-party streaming dependencies where legal/possible.
- **Writing:** long-form writing studio integrated with notes/research/citations
  and export.
- **Biblical research & study:** full offline library, original languages,
  commentaries, sermon notes, local study help with citations and family
  sharing.
- **Mail:** build the MailCow-first Jarvis Mail platform and first-class
  Email Client frontend per [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md):
  Identity account linking/manage, MailCow admin/logs/spam, generic IMAP/SMTP,
  cloud Outlook/Exchange Online via Graph OAuth2, automations, opt-in private
  insights, import/export/search, family accounts.

### Phase 3 - creation, programming, R&D, and 3D

- **Graphic editing:** raster/vector editor with layers, import/export, stylus,
  local projects.
- **Creation & playing:** music/audio creation, video editing, decks/games/
  slides, local projects and family showcase.
- **Programming:** mobile-first editor/LSP/terminal/git + hub sandbox
  build/test/preview, local repo cache and teaching curriculum.
- **3D modeling & printing:** local viewer/modeler, slicer hand-off, print
  queue/monitor, kid-safe approvals.
- **R&D:** research notebooks, source/citation manager, local corpus snapshots,
  experiment logs, integration with Raven/workspaces/RAG.

### Phase 4 - games, adjacent apps, and hardening

- Self-hosted/offline family games catalog, educational/worldview games,
  tournament/party modes, screen-time/Guardian integration, no ads/loot boxes.
- Adjacent replacements as prioritized: calendar/contacts/tasks, photos/backup,
  passwords/authenticator, browser/search, maps, translation, finance, learning.
- Cross-app data portability, encrypted backup/restore tests, performance/
  battery audits, real-device matrix, retire legacy provider routes/config only
  after parity and migration checks.

## Decisions and resolved choices

1. **Android product shape:** is this a suite of Jarvis apps/entry points on
   stock Android (with the existing Capacitor app + Device Owner/Guard, widgets,
   share targets, assist role, document provider), a single super-app with
   launcher shortcuts, or a custom ROM/launcher? Recommendation: start with the
   app suite + shared core on stock Android; do not fork AOSP unless required.
2. **Packaging:** one APK with modular screens plus deep links/shortcuts, or
   multiple APKs (Notes, Chat, Media, Studio, etc.) sharing libraries and
   storage? How do users install/update them (current self-updated APK,
   Play/F-Droid later)? How do Device Owner/Guard and per-app permissions map?
   *Current direction:* Gradle product flavors now build standalone split APKs
   per app entry point with shared libraries, distinct `applicationId`s, and
   flavor-aware update metadata (see [ANDROID_APK_FLAVORS.md](ANDROID_APK_FLAVORS.md)).
3. **Sync model and ownership:** which data is device-primary + hub backup vs
   hub-primary + device cache? How are multi-device conflicts resolved? What is
   local-only vs optionally synced? How do household sharing, guest access, and
   per-user encryption keys work?
4. **Local-first storage technology:** Room/SQLite + files on Android, hub
   store on existing service DB volumes vs a new sync/storage service; do we
   adopt an existing sync engine or build the outbox/replication layer on
   existing Jarvis primitives? How do encrypted backup, recovery, account
   deletion, and key rotation work?
5. **Retiring Nextcloud:** which current Nextcloud dependencies (Talk, Notes,
   Calibre/WebDAV, storage provider, calendar, contacts) do we replace first,
   and do we keep Nextcloud as an optional compatibility provider or remove it
   completely after migration? What data migration path is mandatory?
6. **Mail scope (resolved 2026-12-20):** MailCow is the core household email
   server with existing accounts linked/adopted through Jarvis Identity; build
   a first-class Jarvis Email Client frontend plus generic IMAP/SMTP and cloud
   Outlook/Exchange Online via Microsoft Graph OAuth2 (no on-prem Exchange/EWS),
   parent/admin MailCow config/logs/spam controls, automations, and opt-in
   owner-scoped insights. The dead email stub is replaced as part of this
   platform. Details and remaining questions: [MAIL_PLATFORM_PLAN.md](MAIL_PLATFORM_PLAN.md).
7. **Content sources and legality:** which external sources are allowed
   (podcast RSS, video platforms via yt-dlp, Bible translations with licenses,
   book imports, streaming-service imports)? How do we respect copyrights/DRM,
   license translations/commentaries, and avoid rebuilding a data-harvesting
   service? What is downloaded on request vs stored permanently?
8. **Quality baseline and priorities:** which incumbents and workflows are the
   parity benchmark for each category? Which three replacements go first, and
   what measurable criteria (speed/offline/parity/real-device test) count as
   "as good or better"?
9. **Worldview review governance:** who applies the Biblical-worldview rubric
   (parents/admins/product review, automated checks)? How do we handle
   differing Christian traditions (translation choices, commentaries, worship/
   Sabbath practices, alcohol/gambling/dress/media content) without hardcoding
   one household's values? What is configurable per household/role?
10. **AI and local/cloud inference:** which features run on-device, on the
    household hub, or optionally through an external provider? What is the
    disclosure/citation policy? How do children's data and private/couple data
    stay excluded from external calls? How do local model packages train/update
    on Android?
11. **Android native scope:** which features need deep OS integration (assist
    role, always-on wake word vs battery, widgets, background media, camera/
    microphone, print services, stylus, VPN/Guard, Device Owner)? Which are
    impossible or unwise on stock Android and need a later launcher/ROM plan?
12. **Games scope:** self-hosted web/arcade games vs native offline Android
    games; who authors content (family/curated/community); age ratings and
    content review; competition/leaderboards without gambling/loot boxes; how
    games interact with screen-time/earn-time/Guardian.
13. **Creation/3D/programming tool depth:** are we building full professional
    editors, lightweight family-friendly creation tools, or integrating
    local/hub engines? Which formats/print protocols/programming sandbox
    capabilities are required for v1? Where does heavy compute run?
14. **Research & development scope:** what counts as R&D (personal research
    notebooks, literature/reference manager, lab/experiment logs, code/project
    lab, AI research assistant)? What external sources/corpora are allowed,
    and how are citations/worldview review handled?
15. **Metrics and rollout:** how do we measure whether a replacement actually
    displaced the incumbent (usage, data migrated, user/parent satisfaction,
    data-leaving-events = 0)? What beta/cutover/rollback process keeps the
    family's existing data safe while replacements mature?
