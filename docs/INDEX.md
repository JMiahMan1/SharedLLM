# SharedLLM Documentation Index

## Start here

1. `CONTRIBUTING.md`: project rules (temp files, mobile parity, fail fast, build and deploy)
2. `README.md`: architecture and the service/port table
3. `docs/FEATURE_MAP.md`: every feature by category — Implemented / Partial / Proposed, owning service, code paths, limitations (audited 2026-12-18)
4. `docs/CROSS_SERVICE_SYNERGIES.md`: concrete flows that combine services into better features
5. `docs/JARVIS_OS_ROADMAP.md`: connected-service use cases, shared integration contracts, milestones with exit criteria, and the feature-maturity ladder
6. `docs/CONFIG.md`: configuration model (`.env` bootstrap, GlobalSettings)
7. `docs/PENDING_TASKS.md`: the one backlog of open work (P0 safety/parity, P1 family/faith/marriage/kids, P2 platform/fun)
8. `TESTING.md`: what CI runs and how to run tests

Every tracked service, document and repository file is also browsable in the
generated table of contents at `docs/toc.html` (with search and category filters).
It is built from git-tracked paths by `python scripts/gen_docs_toc.py`; do not
edit it by hand.

## Services

- `docs/AUTOMATION_SERVICE.md`: timers and scheduled triggers
- `docs/CONTROL_PLANE_SERVICE.md`: container control, sandbox reaper, OSRM rebuilds
- `docs/GEO_SERVICE.md`: family location, trips, steps, workouts, stars; OSRM/Nominatim
- `docs/MAP_GAPS.md`: map solutions study (Google Maps, MapQuest, open source) and the gaps to fill in Wander
- `docs/LOGGING_SERVICE.md`: central logs
- `docs/SQLITE_VEC_MIGRATION.md`: RAG vector store reference (cited by `services/rag/main.py`)
- `docs/CALIBRE_LIBRARY.md`: Calibre library from Nextcloud into RAG, with chapter citations
- `docs/PER_USER_CREDENTIALS.md`: per-user and shared service credentials

## Features

- `docs/DASHBOARD.md`: app shell (navigation, bell, readiness), dashboard widgets, settings, sign-in, docs page
- `docs/INTEGRATIONS.md`: Accounts & Integrations page: each service's fields, API keys
- `docs/UNIFIED_LOGIN.md`: one sign-in for the house: Jarvis issues OAuth2 codes (PKCE), HomeHub delegates "sign in with Home Assistant" to Jarvis, Music Assistant gets a login nobody types twice
- `docs/FAMILY_HUB.md`: family chat (Nextcloud Talk today; internal chat planned), games, drawing, music, recipes, voice signatures, calls, phone notifications
- `docs/PRIVATE_CHAT_BACKUP.md`: the private chat's nightly backups, encrypted so only the chat password opens them, and how to restore one
- `docs/PRIVATE_CHAT_REMINDERS.md`: gentle reply reminders in the private chat: the rules, the one bit of metadata the reader's device sends, settings
- `docs/ACCOUNT_EXPORT.md`: Export my data: what each service exports, the encrypted file format (made and opened on the device), reading it and restoring it
- `docs/WEATHER.md`: Open-Meteo forecast (household default, or each person's own place), reminders to phones and the actions they run, the Weather widget and calendar, any metric against the weather, events and hooks for other services
- `docs/NETWORK.md`: home network monitoring through the OpenWrt router: setup, what is checked, alerts, Admin > Network, the read-only access it uses
- `docs/PUSH.md`: phone notifications over self-hosted ntfy: publishing notices, the phone stream, categories and preferences, action buttons, UnifiedPush for other apps
- `docs/BIBLE_STUDY.md`: Bible reader, study help, plans, games, memorization, interlinear
- `docs/CATECHISM_DOCTRINE.md`: doctrine Q&A over public-domain creeds and catechisms (bundled + admin import) with verified citations, and sermon notes with AI outlines
- `docs/ACHIEVEMENTS.md`: goals, achievements, opt-in sharing, stars
- `docs/PROFILE_STATS.md`: each person's profile stats across Jarvis (opt-in per area for the family) and the admin's per-person page (devices, collector health, features, errors, trends)
- `docs/HEALTH_STEPS.md`: pedometer capture, device ledger, widgets
- `docs/HEALTH_HUB.md`: Health hub service and UI: profiles, open metric ingestion, sleep, readiness, nutrition, sharing
- `docs/RECIPES.md`: recipes, meal plan, shopping list, cookbook, imports (Phases 0-11 built, with a short open list)
- `docs/BELOVED.md`: the sealed parents-only couple space: daily encouragements, private chat, date nights, daily study, cycle support, children's birthdays; planned standalone parents-only app (removed from family chat)
- `docs/FAMILY_MEMBER_PAGE.md`: each member's page and the Guardian view: what family and parents see, and what stays private
- `docs/CONVERSATION_LIBRARY.md`: the chat parts the family chat and the private chat share, and sending with an effect
- `docs/FAMILY_CHAT_PLAN.md`: the open proposal (planning, not started) for an internal family chat to replace Nextcloud Talk with feature parity and UI improvements, guest design, and Beloved moved to its own parents-only app
- `docs/PLANT_CARE.md`: Garden hub (deployed, Phases 0-8): species-specific houseplant care, personal plant names, kitchen herbs, family-sized outdoor garden planner, harvest-driven recipes, food preservation & Put-Up Pantry, weather automation, and opt-in Home Hub sensors/valves
- `docs/APP_VETTING.md`: App vetting on children's devices: installed apps, public Play listing and review lookups, Common Sense Media, the local review, the security scan (stalkerware, sideloads, risky access), the MalwareBazaar check, age policy, notices
- `docs/NOTES.md`: Keep-style notes over Nextcloud markdown (and the Recipes cookbook)
- `docs/CALENDAR.md`: merged Nextcloud/Skylight/iCal agenda, windows, repeats, edit by UID, and planned Jarvis OS access policy/provider-neutral private calendars
- `docs/MAIL_PLATFORM_PLAN.md`: MailCow-first Jarvis Mail platform - Identity auth/account linking, first-class Jarvis Email Client frontend (MailCow, IMAP/SMTP, cloud Outlook/Exchange Online Graph OAuth2; no on-prem EWS), admin logs/spam policies, automations, and opt-in private insights; open decisions
- `docs/ARCADE_INTEGRATION.md`: Alpaca arcade games in the Family hub
- `docs/ENTITY_PROTECTION.md`: locking Home Assistant entities to admins and chosen users
- `docs/ROLES.md`: roles and permissions short of admin, and devices shared by several users
- `docs/WINDOWS_LOCK_SCREEN.md`: a Jarvis lock screen for Windows 10/11 family PCs - bedtime/school windows, time budgets, ask-to-time, managed-device signage, CI-built exe
- `docs/WINDOWS_CLIENT_PLAN.md`: planning proposal for the Windows Jarvis for family PCs suite - desktop client + Jarvis Guard as one managed child-PC product (screen-time/bedtime locks, app control, web filter, tamper reporting, parent approvals), plus tray, notifications, global voice, calls, signed updates; decisions open
- `docs/MDM.md`: device management (MDM): tablet/phone awareness, ESPHome companion control/OTA, OS update policies, always-on VPN lockdown, Wi-Fi & CA cert provisioning, and audit log
- `docs/VOICE_RECOGNITION.md`: recognising who speaks at a Home Assistant voice satellite
- `docs/VOICE_PHONE.md`: the phone as a voice assistant (listen, think, answer out loud), the turn rules, and the on-device wake word (shipped)
- `docs/LOCAL_AI_OUTAGE.md`: what works while the local AI is down — the AI-independent fast paths, the fail-fast offline answer, and the status endpoint the banner reads
- `docs/THEMES.md`: Jarvis-wide theme packs, import/export, widget tinting

## Home, devices & voice

- `docs/ECHO_SATELLITES.md`: the ESPHome voice satellites: voice pipeline, drop-in and intercom, light ring, BLE, off-LAN tunnel, Sendspin pairing
- `docs/ECHO_FLASHING.md`: flashing Echo devices (`scripts/echo_flash.sh`; model limits and bricking risks)
- `docs/WAKE_WORD.md`: wake-word sensitivity, bounded calibration tests and tuning previews, household wake models on the satellites, and the custom "Hey Jarvis" model plan (capture shipped, training not started)
- `docs/VOICE_RUN_DEDUP.md`: run IDs and the answer-once guarantee — how a voice run is named, why a repeated trigger, retry, or cleaned answer never says the same words twice, and what each layer deduplicates
- `docs/HA_OUTAGE.md`: what keeps working while the home hub is unreachable, how the fallbacks work, and what does not
- `docs/JARVIS_HEAD.md`: the Jarvis Head face, drawn the same way on every surface (phone, wall tablet, watch, ESPHome OLED, tray)
- `docs/PRIORITY_PREEMPTION.md`: announcement priority preemption of Raven missions (registry, pause/resume, scoring)
- `docs/DEVICE_CAPABILITIES.md`: what each homehub integration can do, and what homehub exposes (homehub replaced Home Assistant)

## Media

- `docs/MEDIA_PLAYER.md`: media pipeline, device targeting, transport (canonical)
- `docs/MEDIA_PLAYBACK_TARGETS.md`: where playback lands -- the capability-based target resolver (announcement-only satellites, siblings, RBAC)
- `docs/MEDIA_UPSTREAM_API_NOTES.md`: Music Assistant / Audiobookshelf / HA contracts
- `docs/MEDIA_OVERHAUL.md`: remaining media redesign backlog (Phase 8 device checklist + Phase 9 release open)
- `docs/MEDIA_OVERHAUL_QA.md`: the media UX issue ledger and its verification (53/53 rows PASS)
- `docs/VIDEO_APP_PLAN.md`: planning proposal for a dedicated Videos app (YouTube first, other public platforms via yt-dlp) with internal subscriptions and on-request caching; decisions open

## Mobile

- `docs/CURATOR_UI_WORKSPACES_PLAN.md`: approved design for per-job and operator chat on the Curator page, Workspaces TODO/progress artifacts, and model-agnostic orchestrator selection with human confirmation gates
- `docs/CURATOR_OPERATOR_BACKEND.md`: implemented Curator Operator backend contract — persistent operator chat, orchestrator tool schema with human confirmation gates, dynamic model-agnostic selection policy, audit events
- `docs/JARVIS_OS.md`: Jarvis OS umbrella goal - local-first, Biblical-worldview apps plus the shared family brain and collaboration suite across Android/desktop/hub; portfolio map of what already exists, data architecture, quality gate, phases, and open decisions
- `docs/JARVIS_OS_ROADMAP.md`: roadmap companion - review of current strengths/gaps, integration-spine contracts, end-to-end family use cases, milestones M0-M5 with exit criteria, and feature maturity playbook
- `docs/MOBILE_OTA_UPDATES.md`: Android OTA bundle and APK update flow

## Networking

- `docs/DNS_SERVICE.md`: the DNS service (health-checked mappings, upstream cache)
- `docs/CADDY_CROSS_NETWORK_IMPLEMENTATION.md`: Caddy routing and the execution host-port bridge
- `docs/NETWORK_DEVICE_TRACKING.md`: historical design for per-account email, device tracking and arrival/departure triggers (superseded by NETWORK.md; current-state notes inside)

## Raven

- `docs/RAVEN_LEARNING_MEMORY.md`: how Raven works, its tools and its learning memory
- `docs/RAVEN_HARNESS.md`: the workspace field kit — exact patch, numbered reads, capped search, list-files, shell output file
- `docs/JARVIS_TRAINER.md`: the trainer around the local model: the feature catalogue derived from the code, the evaluation curriculum (repairs, sermons, image edits, memory), self-repair proven by workspace tests, dreaming's improvement backlog, and the Lab's Training tab
- `docs/WORKSPACE_STUDIO.md`: the Workspace as a build surface: project detection (Python, Node/Vite/Next, Go, Rust, Java, .NET, static), running and testing in the sandbox, dev-server previews with published ports, generated art and narration, self-contained slide decks and playable single-file games
- `docs/HARNESS_ARCHITECTURE.md`: how Jarvis runs four harnesses on one gateway, sharing identity, memory, retrieval and tools
- `docs/TEACHER_TRACES.md`: teacher traces — teaching the local model from strong cloud models doing real agentic work on the repo
- `docs/SIM_MEMORY.md`: Self-Improvement Memory (SIM): the shared, problem-grouped learning ledger the assistant and Raven learn from

Architecture decision records:

- `docs/adr_004_structured_tracing_sanitizer.md`: structured request tracing and central secret sanitization in logs (proposed, not implemented)
- `docs/adr_005_job_persistence.md`: Raven job checkpoints in Redis so jobs can resume (implemented differently)
- `docs/adr_006_circuit_breaker.md`: circuit breakers around inter-service HTTP calls (partly implemented: `services/common/circuit_breaker.py`, RAG-search breaker, `GET /api/health/circuit-breakers`)
- `docs/adr_007_hard_timeout.md`: hard wall-clock limit per Raven job (partly implemented)
- `docs/adr_008_streaming_first.md`: streaming inference by default in the agent loop (implemented)
- `docs/adr_009_quarantine_guardrails.md`: quarantining workspaces whose files keep failing verification (implemented differently)
- `docs/adr_010_tiered_inference_locks.md`: tiered inference locks so Raven work does not block quick queries (implemented)
- `docs/adr_011_hardened_json_extraction.md`: hardened JSON extraction from LLM responses (implemented)
- `docs/adr_012_raven_routing_guards.md`: keeping Raven requests off the fast path (implemented)
- `docs/adr_013_agentloop_termination_safeguards.md`: success criteria and iteration guards for the agent loop (implemented)
- `docs/adr_014_multidialect_tool_execution_and_resilience.md`: parsing several tool-call dialects and surviving handler failures (implemented; per-user credentials note inside)
- `docs/adr_raven_branch_push_guardrails.md`: Raven pushes only to unprotected branches, enforced in `workspace_runtime`
- `docs/adr_raven_hardening_slice_01.md`: first set of in-place Raven hardening controls

## Reference

- `docs/BACKGROUND_JOBS.md`: every periodic/background job: owner service, interval, what it does
- `docs/HEAVY_JOBS.md`: running heavy jobs (tile builds, imports) next to the services without starving them
- `docs/api_reference.md`: selected endpoints (the full list is the live OpenAPI at `/docs`)
- `docs/SCRIPTS.md`: deploy, test and diagnostic scripts
- `docs/PRODUCTION_READINESS.md`: the 2026-10 readiness review and what it deliberately left
- `tools/README.md`: command-line tools the execution service runs

## Design & audit records (historical)

- `docs/design/HEALTH_REDESIGN.md`: the health redesign research and plan (Phases 2-7 shipped; section 4 is a UI-test feature gate)
- `docs/design/CYCLE_TRACKER.md`: the cycle tracker research and plan (all nine phases shipped)
- `docs/design/WEATHER_REDESIGN.md`: the weather redesign research and plan (Phases 1-5 shipped, Phase 6 open; section 4 is a UI-test feature gate)
- `docs/_audit/NOT_YET_IMPLEMENTED_A.md`: point-in-time "not yet implemented" audit, family/faith/bible/health/recipes (2026-12-02)
- `docs/_audit/NOT_YET_IMPLEMENTED_B.md`: point-in-time "not yet implemented" audit, home/devices/voice/infra (2026-12-02)

## Critical values (verify in code)

- `RAVEN_MAX_TOTAL_SECONDS`: 1800 s; `RAVEN_ITERATION_TIMEOUT`: 600 s, defined but not yet enforced (`services/config.py`)
- `raven_max_iterations`: 60 (`MAX_TOOL_ITERATIONS` in `services/gateway/agent_loop.py`)
- `INTERNAL_SECRET`, `FERNET_KEY`: required bootstrap secrets, `.env` only (`FERNET_KEY_PREVIOUS` only during a rotation)
- `docs/KEY_ROTATION.md`: after a leak: sign everyone out and reset keys, rotate `FERNET_KEY`, the agents' test account

## Quick commands

```bash
# Validate docs (writes docs/DOC_VALIDATION_REPORT.md, which is gitignored)
bash doc_validator.sh

# Deploy (images are built by CI; never on the server)
bash scripts/deploy_remote.sh <user>@<server> /home/<user>/SharedLLM <service> [...]

# Test
python3 -m pytest -q                         # full Python suite
cd services/ui && npx vitest run             # UI unit tests
```
