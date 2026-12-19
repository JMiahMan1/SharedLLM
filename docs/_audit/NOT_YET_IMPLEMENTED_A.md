# Not yet implemented (audit A)

Generated: 2026-12-02 (branch `docs/audit-a`, worktree `docs-audit-a`). Verified against current code in this worktree; file paths are relative to the repo root unless noted. This report replaces any earlier draft.

> **Historical snapshot (kept for traceability).** This is a point-in-time audit
> of the `docs/audit-a` worktree, not a live status board. Some rows are
> superseded on `microservices` — for example, the row claiming
> `docs/FAMILY_CHAT_PLAN.md` is missing was true in that worktree but the file
> exists on `microservices`. Current status lives in `docs/FEATURE_MAP.md` and
> `docs/PENDING_TASKS.md`.

## Summary (by status)

| Status | Count (items listed) |
|---|---|
| not started | 9 |
| partial | 6 |
| done in code but doc was wrong (fixed in this pass) | 4 |

Notes: "partial" means some code exists but key parts are missing, gated, or not shipped as documented. Items marked "done in code but doc was wrong (fixed in this pass)" are listed for traceability (the doc was corrected) rather than as work to do.

## Table

| Feature | Source doc and section | Status | Evidence (paths) | Rough size | Privacy/safety notes |
|---|---|---|---|---|---|
| Bible Study: study workspace export (opt-in git workspace artifacts for study/journal/memory sets) | `docs/BIBLE_STUDY.md` (Integration map: `workspace_runtime` planned; "Still to do: workspace export") | not started | No bible-specific workspace export implementation found in repo; `workspace_runtime` is generic runtime code (`services/workspace_runtime/`) with no Bible export wiring. Doc states planned/not built. | M | Must remain opt-in per workspace; exported study material can include private reflections/notes and must not leak across households/users. |
| Bible Study: intent routing for study/bible prompts (phase 7) | `docs/BIBLE_STUDY.md` ("Intent routing (planned, phase 7, not built)") | not started | Doc states not built; no intent-engine routing for bible study found in `services/bible/`, `services/gateway/`, or execution handlers in this audit. | S-M | Misrouting could send sensitive questions to wrong handler; any routing must respect per-user privacy and existing auth. |
| Bible Study: Jarvis-authored (validated) quiz/game questions beyond current sets | `docs/BIBLE_STUDY.md` (Games/quizzes "Still to do") | not started | Current generators/sets live in `services/bible/games.py`, `services/bible/games/verses.json`, `services/bible/games/plans.json`, `services/bible/games/memory_sets.json`. No corpus-validated Jarvis authoring pipeline found. | M | Generated questions must be validated against canonical corpus to avoid incorrect theology/content; avoid storing unsafe prompts. |
| Bible Study: additional game modes (`guess_the_verse`, `word_find`, `true/false`) and Talk leaderboard cards | `docs/BIBLE_STUDY.md` (Phase 6 "Still to do") | not started | Game modes implemented in `services/bible/games.py` (e.g. `which_book`, `fill_blank`, `book_after`, `chapter_count`, daily/verse race paths as documented). No evidence of listed modes or Talk leaderboard card posting for those games. | S-M | Family-visible leaderboard content must respect bible sharing consent rules already documented. |
| Achievements: `@Jarvis steps` (and `@Jarvis steps @sam`) chat command to log steps | `docs/ACHIEVEMENTS.md` (Phase 4: "not built") | not started | No matches for `jarvis steps` command handling found in Python sources (searched `services/` for that phrase). UI surfaces achievements via `services/ui/src/components/wander/AchievementsPanel.tsx`, `services/ui/src/components/wander/StarBalance.tsx`, health/family components listed in doc. | S | Must enforce identity/permissions when logging for self vs another person; avoid cross-user writes without authorization. |
| Health Hub: veg-servings challenge kind | `docs/HEALTH_HUB.md` ("Not built yet... veg-servings challenge... logged food keeps no food category to count from") | not started (by design constraint) | `services/health/challenges.py` defines `KINDS = ("water_days","sleep_days","cook_nights","step_days")` with no veg kind. Doc explains missing category data. | M | Requires reliable food categorization and careful guidance for minors (no diet shaming). |
| Recipes: Wikibooks Cookbook bonus import source | `docs/RECIPES.md` (Phase 1 unchecked "Wikibooks Cookbook (bonus)") | not started | `scripts/import_recipes.py` contains no Wikibooks/wikibooks references (searched). Other importers present (e.g. recipe-scrapers based paths as described). | S | Scraping/licensing and attribution must be handled carefully; avoid importing unsafe content. |
| Family Member Page: several "not built (no source yet)" items (examples) | `docs/FAMILY_MEMBER_PAGE.md` ("Not built (no source yet)") | not started | Doc lists: age/birth-year not shown as private profile field in that surface context; no per-category app limits/categories beyond existing controls; no Focus Time/custom schedules beyond bedtime/school routines; no hourly screen-time breakdown; header lacks "for how long"; parent check-ins beyond burden signals not built; notification access/Health Connect/per-permission states and last sync per feed not shown; battery shown only under Devices (not duplicated in header). No contradicting UI/code evidence found in targeted audit. | M-L (aggregate) | These relate to child safety/monitoring transparency; any implementation must follow Family Safety and permission/privacy rules in `docs/FAMILY_SAFETY.md`/roles docs. |
| `docs/FAMILY_CHAT_PLAN.md` referenced by audit brief but missing from repo | Audit brief lists this file under `docs/`; not present in `docs/` | not started (document/file absent) | File not found at `docs/FAMILY_CHAT_PLAN.md` in this worktree. | S | N/A (documentation gap). |

### Partial / in progress (verified)

| Feature | Source doc and section | Status | Evidence (paths) | Rough size | Privacy/safety notes |
|---|---|---|---|---|---|
| Bible Study: in-chat Bible trivia (Talk `kind=bible`) | `docs/BIBLE_STUDY.md` (Phase 4/6 notes) | partial (wired, feature-flagged) | `services/execution/handlers/family_games.py` (`bible_trivia_bank`, bible trivia handling). `services/execution/handlers/talk.py` starts bible trivia when enabled. UI: `services/ui/src/components/chat/ChatPanel.tsx` exposes Bible trivia and calls `startTalkGame(...,'bible')`, `services/ui/src/services/api.ts` game start wiring. Gated by `FAMILY_GAMES_ENABLED`. | S (to fully roll out/validate) | Family game content should stay appropriate; respect existing Talk/family permissions. |
| Bible Study: study memory via RAG (`bible_study` collection) | `docs/BIBLE_STUDY.md` (Study memory / integration map) | partial (implemented for key flows, broader recall evolving) | Gateway ingests study turns/reflections/promoted notes into RAG `bible_study` (see `services/gateway/main.py` around bible study proxy/ingest handlers). Study-memory search exposed via Bible study routes. Broader cross-collection/advanced recall not fully described as complete. | S-M | Study notes/reflections may be sensitive; ingestion and search must remain scoped to authorized users/families per existing rules. |
| Bible Study: Talk games integration beyond trivia breadth | `docs/BIBLE_STUDY.md` (integration map: execution family games) | partial | `services/execution/handlers/family_games.py`, gateway `POST /api/communication/talk/game` usage as documented. Bible trivia is present; other corpus-validated/Jarvis-authored experiences remain planned. | M | Same as above for family game safety and consent. |
| Bible Study: HA speaker playback for read-aloud ("play on kitchen speaker") | `docs/BIBLE_STUDY.md` (integration map notes "planned") | partial/planned in doc | Doc lists `POST /execute/ha_service` (`tts.piper`) as planned for that flow; core TTS/read-aloud paths exist elsewhere (`/execute/tts`, narration routes) but kitchen-speaker flow not confirmed implemented in this audit. | S | Voice playback in shared spaces; respect household device permissions and opt-in behavior. |
| Health Connect import on Android (steps/sleep/HR/weight/walks-runs-rides) | `docs/HEALTH_HUB.md`, `docs/HEALTH_STEPS.md` | partial (built in app, needs real-device confirmation) | Doc states built but requires APK build and real-phone check. Code references exist (e.g. health connect UI/components and related flows referenced in docs). Not verified end-to-end on device in this audit. | S (validation) | Health data is sensitive; imports must be opt-in, accurate, and clearly sourced. |
| Android Health today home-screen widget | `docs/HEALTH_HUB.md` | partial (built, needs real-device confirmation) | Doc states built but needs real-phone check; widget code references exist in Android/UI areas per prior notes. | S (validation) | Widget may expose glanceable health info; respect device/lock-screen privacy expectations. |

### Done in code but documentation was incorrect (fixed in this pass)

| Feature | Source doc and section | Status | Evidence (paths) | Rough size | Privacy/safety notes |
|---|---|---|---|---|---|
| In-chat Bible trivia (Talk `kind=bible`) was documented as unwired/not built | `docs/BIBLE_STUDY.md` (Phase 4/6, integration map) | done-doc-fixed | `services/execution/handlers/family_games.py`; `services/execution/handlers/talk.py`; `services/ui/src/components/chat/ChatPanel.tsx`; `services/ui/src/services/api.ts`. Doc updated in this pass. | S | Family game content remains behind `FAMILY_GAMES_ENABLED` and normal Talk permissions. |
| Bible study memory/RAG ingest was documented as planned/not built | `docs/BIBLE_STUDY.md` (Study memory, integration map) | done-doc-fixed | `services/gateway/main.py` (bible study RAG ingest/search handlers using `bible_study` collection). Doc updated in this pass. | S | Study memory ingestion/search must stay scoped to authorized users/families. |
| Weather alerts API was missing from weather docs | `docs/WEATHER.md` (API section) | done-doc-fixed | `services/gateway/weather_routes.py` exposes `GET /api/weather/alerts`; `services/execution/weather.py` exposes `/weather/alerts`; UI uses it (`services/ui/src/services/api.ts`). Doc updated in this pass. | S | Alerts are location-derived; follow existing weather/location privacy rules. |
| MEDIA_OVERHAUL E2E spec count was stale ("five specs") | `docs/MEDIA_OVERHAUL.md` (Phase 4 E2E note) | done-doc-fixed | `services/ui/e2e/media/` contains more than the original five specs (directory currently has 18 entries). Doc updated in this pass. | S | No privacy/safety impact (test/documentation accuracy only). |

## Notes on scope

- "Not built" and "partial" items above were checked against code paths cited; absence of evidence in searched paths is treated as not implemented unless docs stated otherwise.
- Some roadmap/backlog text in large docs (for example `MEDIA_OVERHAUL.md`) contains many future ideas. This report lists clear, verified items from the audited docs rather than exhaustively restating every unchecked checkbox in long-form plans.
- `docs/BELOVED.md` was not edited. Other audited docs only mention Beloved with a link where needed.
