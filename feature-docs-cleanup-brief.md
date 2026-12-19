# Task: Feature audit, roadmap documentation, and docs cleanup

## Goal
Audit the repository's existing features against the actual code/services and
current documentation, then produce a clean, maintainable feature map and
proposed-work documentation that is collaborative, family-oriented,
marriage-supporting, Christian/Biblical-worldview-aware, and fun. Add the
deep-dive suggestions below to the not-finished-yet / roadmap documentation.
Identify cross-service use cases where Jarvis services can be combined into
better features. Remove or update documentation that is stale, duplicated, or
describes already-shipped work as pending.

## Source-of-truth audit
- Read `docs/INDEX.md`, `docs/PENDING_TASKS.md`, and relevant docs including
  but not limited to: `FAMILY_HUB.md`, `FAMILY_CHAT_PLAN.md`,
  `FAMILY_MEMBER_PAGE.md`, `BELOVED.md`, `BIBLE_STUDY.md`, `HEALTH_HUB.md`,
  `HEALTH_STEPS.md`, `RECIPES.md`, `NOTES.md`, `CALENDAR.md`,
  `ACHIEVEMENTS.md`, `PROFILE_STATS.md`, `AUTOMATION_SERVICE.md`,
  `MEDIA_PLAYER.md`, `MEDIA_PLAYBACK_TARGETS.md`, `DEVICE_CAPABILITIES.md`,
  `INTEGRATIONS.md`, `PUSH.md`, `ROLES.md`, `APP_VETTING.md`, `MDM.md`,
  `PLAN_CARE.md` if present, `VOICE_PHONE.md`, `VOICE_RECOGNITION.md`,
  `WAKE_WORD.md`, `HA_OUTAGE.md`, `JARVIS_HEAD.md`, `RECIPES.md`,
  `RAVEN_*`, `DASHBOARD.md`, and current service code/tests. Cross-check
  status claims against implemented services, routes, migrations, UI, and
  tests; do not trust stale text alone.
- Identify docs that are duplicated, superseded, contradictory, or describe
  already-implemented work as TODO/planned. Update status sections and links.
  Remove (`git rm`) only files whose content is genuinely obsolete or fully
  superseded elsewhere, after checking references. Preserve historical design
  records / ADRs / audit records where they still explain decisions; mark them
  clearly as historical if needed. Document every removal/archival in the
  report with rationale and verify no dangling links remain.

## Deliverables
Create concise, well-structured Markdown under `docs/` (multiple category
files are welcome if cleaner than one giant file). At minimum deliver:
1. **Feature map / existing coverage** organized by categories, each item
   marked Implemented / Partial / Proposed, with the owning service, main
   code/doc paths, and important limitations:
   - Voice, conversation, presence: satellites, wake word, speaker/voice
     recognition, fast paths, multi-turn assistant, memory/RAG, voice phone,
     announcements, intercom/drop-in, languages/accessibility.
   - Alarms, timers, reminders, routines & automations: scheduler, recurring
     rules, labels/types, multiple timers, snooze/stop/add-minute, satellite
     alarms, push callbacks, scheduling APIs, pause/resume, quiet hours.
   - Announcements & broadcasts: targeted/everywhere announcements, chat/voice
     and API paths, priority/preemption, TTS/provider fallbacks, media speaker
     targets, displays/lights composite broadcasts, volume restore, power-on,
     entity protection/locks, failure behavior.
   - Family & collaboration: Family Hub, chat, guests, family member pages,
     shared calendar, notes, lists, meals/recipes, games, draw, music, calls,
     notifications, achievements/stars/chores, family meetings/announcements.
   - Marriage & relationship support: Beloved, private couple space,
     encouragements, reminders, date nights, prayer/gratitude, shared goals,
     privacy boundaries.
   - Faith & Biblical worldview: Bible Study service/UI (reader, plans,
     study help, memorization, quizzes/games, interlinear, Blue Letter
     research, sharing), family devotion threads, prayer requests/answered
     history, Advent/Lent/seasonal rhythms, church calendar/liturgy, sermon
     notes, catechism/doctrine, family worship, pastoral/counselor referral,
     worldview-aware AI guardrails.
   - Kids, family safety & guardianship: roles/RBAC, Guardian, app vetting,
     screen time, Windows lock screen, device safety, location/geofencing,
     age-appropriate voice/AI, homework helper, stories/education, parent
     controls and transparency.
   - Health & wellness: steps, Health Hub profiles/metrics/sleep/readiness/
     nutrition, recipes/meal plans/shopping, family guardianship and
     discipleship, coaching/reminders, privacy.
   - Home, media & devices: Home Assistant/HomeHub integrations, media
     players, Music Assistant, Audiobookshelf, Calibre, Cast/TV/video,
     search/playback target resolution, device capabilities, network/MDM/
     ESPHome OTA, locks/entity protection, cameras/security/sensors, energy,
     presence, Matter/Thread/Zigbee/Z-Wave, multi-room audio.
   - Platform, trust & operations: Identity/auth/unified login/OAuth, per-user
     credentials, RBAC/entity protection, push notifications, backups/
     encryption, audit/logging, offline/local-first behavior, automation
     event bus, observability, developer/user onboarding.
   - Fun & delight: games/arcade/draw/music, stories, trivia, karaoke/dance
     party, celebrations/birthdays, seasonal events, avatars, humor, family
     challenges/rewards.
2. **Proposed / not-finished work** — add the deep-dive suggestions below to
   `docs/PENDING_TASKS.md` and/or dedicated roadmap category docs, with clear
   priority (P0 safety/parity, P1 family/faith/marriage/kids, P2 platform/fun),
   dependencies, owning service(s), and cross-service use cases. Every item
   should be actionable ("what can be done"), not just a slogan.
3. **Cross-service synergy ideas** — concrete flows tying services together,
   e.g.: alarm/timer events -> priority announcement + phone push + quiet-hour
   rules; family devotion verse -> chat thread + calendar + optional spoken
   rhythm; meal plan -> shopping list -> calendar -> health/nutrition; health
   reminder -> push controls; Beloved/couple reminder -> private chat/push;
   prayer request -> family hub + notification; achievements/chores ->
   Skylight/calendar + family celebration; school calendar -> kiosk/screen
   time; presence/location -> security/announcement/automation; media target
   resolver + satellite announcements; unified login/RBAC across all services.
4. Update `docs/INDEX.md` links and remove outdated entries.

## Deep-dive ideas to include (expand with use cases and priorities)
- Alarm/announcement parity: wake-up alarms with progressive volume/music/
  radio/TV, custom sounds/voice labels, recurring alarms (weekday/weekend/
  monthly/yearly), multiple/overlapping timers, snooze/+1 minute/stop from
  satellite or phone, bedside/satellite display states, Do Not Disturb/quiet
  hours and emergency bypass, announcement priority/preemption and templates,
  multi-room targeting + new-device adoption, offline/failure notices,
  sound recognition (smoke/CO/glass/baby/water) via supported sensors,
  accessibility (vibration, captions, visual ring/flash), DST/timezone and
  partial-offline correctness.
- Natural conversation & accessibility: stronger local/remote multi-turn
  context and memory with clear privacy controls, interruption/barge-in,
  multilingual support/translation, voice-ID/personalization, whisper mode,
  speech accessibility, noise robustness, latency/fallback transparency.
- Smart home & devices: Matter/Thread/Zigbee/Z-Wave onboarding, energy/solar
  monitoring, cameras/security modes, smart locks/entity protection,
  presence/geofencing, sound/smoke/water leak sensing, vacuum/scenes/hunches,
  better device setup/diagnostics and multi-room media/TV controls.
- Communications/productivity: calls/SMS/voicemail/contacts, email/calendar
  triage, travel/commute, lists/reminders everywhere, package tracking,
  document search, family chat/guests, external calendars.
- Family collaboration: household meeting mode, shared planning/tasks,
  allowance/chore/stars economy, safe guest mode, family announcements,
  multi-user shared lists, collaborative meal planning and recipes, family
  dashboard widgets.
- Marriage/Beloved: voice-accessible private briefings, couple prayer/devotion
  plans, date-night planning/reminders, gratitude journal, love-language
  encouragement queue, shared goals, conflict-repair prompts, privacy/sealed
  boundaries, anniversary/milestone timelines.
- Faith/Biblical worldview: full Bible study parity (offline/audio, reading
  plans, Blue Letter research, interlinear, original languages), family
  worship mode, catechism/doctrine Q&A, sermon notes, church calendar/liturgy,
  Advent/Lent/series, service/ministry coordination, prayer chain/answered
  history, scripture memory/quiz nights, AI guardrails and source citation,
  counselor/pastor resource directory with privacy.
- Kids/safety: age-appropriate assistant persona/content boundaries, safe
  stories/homework helper, positive routines, screen-time/voice-device
  controls, alerts to parents, transparency about AI/knowledge limits.
- Health/wellness: coaching/reminders, medication/visit notes, nutrition/
  meal-plan loops, family health privacy, clinician export/print summaries.
- Fun: collaborative trivia/quiz nights, choose-your-own-adventure family
  stories, karaoke/dance parties, seasonal celebrations, joke/riddle library,
  family awards and shared memories, avatar/character modes.
- Platform: unified login/SSO across services, delegated permissions, offline
  cache, audit/health dashboards, diagnostics for failed announcements/timers.

## Constraints
- Documentation-only task unless a tiny fix is strictly needed to keep docs
  truthful; do not modify runtime behavior.
- No real household names, personal data, credentials, tokens, or private logs
  in new docs/tests; use generic examples.
- Do not modify live services, deploy, or push. Commit on branch
  `microservices` with clear message(s), and write
  `.curator-reports/<job_id>.json` with commit_sha, files changed, checks run,
  docs removed/archived with reasons, and remaining issues.
- Run available docs/link/markdown checks and any relevant tests; ensure no
  dangling links from `docs/INDEX.md` or other docs.
