# Jarvis Garden Service

Port **8012**, container `sharedllm_garden`. Garden hub service for plant care, species lookup, harvest/preservation tracking, weather-aware care, and Home Hub/Skylight integrations.

## Databases

- `/data/garden.db` - household store (`GARDEN_DATABASE_URL` / `GARDEN_DB_PATH`): profile, locations, plants, care rules/logs, harvests, and related garden state.
- `/data/plants-seed.db` - read-only botanical seed (`PLANT_SEED_PATH`), built offline by `scripts/build_plants_seed.py` from `data/plants_seed/*.json`. A missing seed degrades gracefully.

## Auth

All routes except `GET /health` require `X-Internal-Secret`. The gateway forwards `X-User-Id`, `X-User-Role`, `X-Is-Admin`, `X-Family-Manage`.

Permissions are role-aware: everyone can view and log routine care; adults/admins manage structure (locations/plants/rules/assignments) and admin-only actions where applicable.

## Main endpoint groups

- Health/species: `/health`, `/species/search`, `/species/{key}`, `/species`, `/species/lookup`, `/species/custom`.
- Profile/locations/plants: `/profile`, `/locations`, `/plants`, `/plants/resolve`, `/plants/{id}`.
- Care/today: `/today`, `/plants/{id}/care`, `/plants/{id}/snooze`, `/locations/{id}/water-all`, `/plants/{id}/logs`, `/streaks`.
- Harvest/preservation/care rules: `/plants/{id}/harvest`, `/harvests`, `/harvest/ready`, `/plants/{id}/care-rules`.
- Integrations/hooks: `/hooks/weather`, `/internal/weather/pause`, `/hooks/skylight-chore-completed`, `/hooks/skylight-chore-uncompleted`, `/notices/test`.

## Key modules

- `cadence.py` - adaptive care cadence/snooze logic.
- `weather_care.py` - weather-aware garden care and pause handling.
- `homehub_hardware.py`, `hub_rooms.py` - Home Hub/garden hardware and room mapping.
- `preservation.py`, `planner.py` - harvest preservation and planning.
- `skylight_sync.py` - Skylight chore sync hooks.
- `achievements.py`, `notices.py` - garden achievements and notices.

## Build

Image builds run in GitHub Actions. Deploy with `scripts/deploy_remote.sh <host> <path> garden`.
