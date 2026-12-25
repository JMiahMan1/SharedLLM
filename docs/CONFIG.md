# SharedLLM Configuration

## The model

1. **Secrets** (`.env` only): `INTERNAL_SECRET` (service-to-service auth) and
   `FERNET_KEY` (encrypts stored credentials). Required at import time
   (`services/config.py`); a service refuses to start without them. They are
   never stored in the database, code, tests or docs. During a key rotation
   `FERNET_KEY_PREVIOUS` holds the key being replaced (values sealed with it still
   decrypt); `scripts/rotate_fernet_key.sh` sets and removes it (`docs/KEY_ROTATION.md`).
2. **Bootstrap** (`.env`): `NETWORK_MODE` and the network-scoped service URLs
   (below), so a service can reach Identity at all.
3. **Runtime** (Identity GlobalSettings): everything else. Each service calls
   `resolve_runtime_config()` from its FastAPI `lifespan` at startup, which
   reads `GET {IDENTITY_SVC_URL}/api/settings` and fills the module-level
   variables in `services/config.py`. Settings are edited in Admin > LLM & Settings.

`.env` is **seed-only**: on a fresh install `services/identity/seed.py` turns
its values into GlobalSetting rows once; after that the database wins. Any
existing non-empty value in the database is never overwritten by `.env`,
including a setting still holding its shipped default. The deploy merge
(`scripts/merge_env.py`) only appends keys the server's `.env` lacks, so a
value set on the server is never reverted by a deploy.

## Network-scoped service URLs

Execution runs on the host network, everything else on the bridge, so every
service URL exists twice: `BRIDGE_<NAME>_SVC_URL` (Docker names, e.g.
`http://rag:8004`) and `HOST_<NAME>_SVC_URL` (`http://127.0.0.1:8004`, through
Caddy). Each container sets `NETWORK_MODE` (`bridge` default, `host` for
execution) and `_net_url()` reads only `{NETWORK_MODE}_{NAME}_SVC_URL`.

Identity stores the same pairs as settings (`bridge_rag_svc_url`,
`host_rag_svc_url`, ...); `resolve_runtime_config()` reads the one for its own
network, and the gateway orchestrator prefers the scoped key over the plain
legacy `rag_svc_url` (which is a bridge address and must not be used from the
host network).

Names: `IDENTITY`, `EXECUTION`, `RAG`, `STORAGE`, `LOGGING`,
`WORKSPACE_RUNTIME`, `GEO`, `TELEMETRY`, `BIBLE`, plus `SEARXNG_URL`.

## Runtime settings (Identity -> `services/config.py`)

| Setting key | Variable | What |
|---|---|---|
| `llm_local_url` | `LLM_URL` | Local inference server |
| `{mode}_execution_svc_url`, `{mode}_rag_svc_url`, `{mode}_storage_svc_url`, `{mode}_logging_svc_url`, `{mode}_workspace_runtime_svc_url`, `{mode}_bible_svc_url`, `{mode}_searxng_url` | `*_SVC_URL`, `SEARXNG_URL` | Network-scoped URLs |
| `geo_svc_url`, `control_plane_url` | `GEO_SVC_URL`, `CONTROL_PLANE_URL` | |
| `ha_url`, `ha_token` | `HA_URL`, `HA_TOKEN` | Home Assistant (optional integration; blank = off) |
| `homehub_url` | `HOMEHUB_URL` | HomeHub (optional integration; blank = off, no default) |
| `nextcloud_url`, `nextcloud_user`, `nextcloud_pass` | `NEXTCLOUD_*` | System Nextcloud account |
| `git_url`, `git_user`, `git_token` | `GIT_*` | System git identity |
| `audiobookshelf_url`, `audiobookshelf_user`, `audiobookshelf_pass` | `AUDIOBOOKSHELF_*` | |
| `assistant_model`, `coding_model`, `librarian_model`, `default_model` | `*_MODEL` | Model roles |
| `thinking_harnesses` | `THINKING_HARNESSES` | Comma-separated harnesses that keep the model's reasoning on (`raven`, `mission`, `selffix`, `workspace`, `satellite`, `voice`, `lookup`); default empty, so every request asks for no reasoning as before. Voice turns and lookups never think, even when listed. `show_thinking` only controls whether reasoning is shown to the user, not whether the model reasons. |
| `alpaca_web_url`, `alpaca_arcade_url`, `alpaca_arcade_public_url`, `alpaca_audio_url`, `arcade_admin_token`, `alpaca_api_key`, `alpaca_benchmarks_path`, `alpaca_benchmark_results_dir`, `alpaca_shared_benchmark_results_dir` | `ALPACA_*`, `ARCADE_ADMIN_TOKEN` | Non-LLM alpaca backends, benchmarks, and API tokens (secrets masked for UI callers) |
| `memories_photo_folders` | `MEMORIES_PHOTO_FOLDERS` | Nextcloud folders the Memories page shows pictures from, separated by commas; empty means `Photos, InstantUpload, Camera` |
| `jarvis_host`, `household_phone_country_code`, `ha_url_redirects` | `JARVIS_HOST`, `HOUSEHOLD_PHONE_COUNTRY_CODE`, `HA_URL_REDIRECTS` | Public host (CORS/pairing/HTTPS), phone E.164 country code, and retired HA redirects |
| `jarvis_bot_nc_user`, `jarvis_bot_nc_pass`, `family_chat_token` | `JARVIS_BOT_NC_*`, `FAMILY_CHAT_TOKEN` | Dedicated Talk bot account and family announcement room |
| `osrm_url`, `osrm_foot_url`, `nominatim_url`, `github_repository`, `osrm_map_branch` | `OSRM_*`, `NOMINATIM_URL`, `GITHUB_REPOSITORY` | Geo routing/geocoding endpoints and control_plane OSRM map workflow |
| `trainer_teacher_uploaders`, `git_webhook_secret`, `local_notes_root` | `TRAINER_TEACHER_UPLOADERS`, `GIT_WEBHOOK_SECRET`, `LOCAL_NOTES_ROOT` | Trainer uploaders, workspace webhook secret, and local notes fallback |
| `homehub_voice_stt`, `homehub_voice_jarvis_url`, `homehub_voice_jarvis_timeout_s`, `homehub_voice_vad_min_rms`, `homehub_external_url` | `HOMEHUB_VOICE_*`, `HOMEHUB_EXTERNAL_URL` | HomeHub voice satellite and TTS speaker delivery settings |
| `embedding_model`, `fast_path_threshold` | | Fast-path router |
| `default_tts_voice`, `speech_server_url`, `temp_media_dir`, `piper_tts` | | TTS |
| `mass_config_entry_id` | | Music Assistant config entry |
| `blb_base_url`, `bible_devotional_dir`, `bible_import_dir`, `bible_books_path`, `bible_api_key`, `bible_provider_cache`, `bible_provider_call_budget`, `calibre_library_path` | | Bible and Calibre (`bible_api_key` is read live per request) |
| `log_retention_days`, `log_max_entries`, `log_info_max_bytes`, `log_audit_retention_days`, `rag_retention_days` | | Retention (30 d for warnings/errors, INFO capped at 50000 entries and 32 MiB, audit 90 d) |
| `raven_max_total_seconds`, `raven_iteration_timeout`, `raven_heartbeat_interval`, `raven_hung_threshold`, `raven_error_threshold`, `raven_check_interval` | | Raven limits (1800 s, 600 s, 30 s, 600 s, 5, 300 s) |
| `alert_error_spike_threshold`, `alert_error_repeat_threshold`, `alert_disk_free_percent`, `alert_desktop_down_minutes` | `ALERT_*` | Admin alerts (20 errors in 5 min, one error 10 times, 10% free, 10 min); see `docs/BACKGROUND_JOBS.md`. The gateway reads them live each pass, logging at startup, the control plane each hourly check |
| `alert_tls_hosts`, `alert_tls_days` | `ALERT_TLS_HOSTS`, `ALERT_TLS_DAYS` | Public HTTPS names whose certificates the gateway checks every 6 hours (comma-separated; empty watches nothing) and how many days ahead admins are warned (14). See `docs/BACKGROUND_JOBS.md` |
| | `HOME_DEVICE_STALE_HOURS`, `HOME_DEVICE_SWEEP_MINUTES` | The home device index in RAG (`home_devices`): a row no sync has refreshed for this many hours (72), and that no search has returned in that time, is removed; the sweep runs when RAG starts and then every N minutes (60). Read once at startup. See `docs/BACKGROUND_JOBS.md` |
| `workspace_root`, `workspace_runtime_root` | | Workspaces |
| `upstream_dns`, `dns_poll_interval` | | DNS |
| `execution_external_host` | | Host used in links to execution media |
| `voice_stt_upstream` | `VOICE_STT_UPSTREAM`, `VOICE_STT_PORT` | Voice recognition for Home Assistant: the Wyoming speech-to-text server that transcribes (`host:port`, or several comma-separated, tried in order with a logged fallback; unset turns it off) and the port Jarvis listens on for Home Assistant (10310); see `docs/VOICE_RECOGNITION.md` |

`thinking_harnesses` is seeded once from `THINKING_HARNESSES` in `.env` and read
from Identity at runtime (with env fallback). A configured harness leaves the
model's reasoning on; `show_thinking` decides only whether that reasoning is
shown or streamed. Raven missions write hidden reasoning to the mission's
`.raven/events` log, never into the LLM conversation. Voice replies and lookups
stay fast and never think.

Feature settings read directly from Identity by the service that uses them
(not through `resolve_runtime_config`) include `dns_mappings`,
`dns_failover_enabled`, `dns_health_ports` (`docs/DNS_SERVICE.md`) and
`raven_max_iterations` (default 60).

`REDIS_URL` is environment-only (it differs between bridge and host).

Push (`docs/PUSH.md`) is environment-only too, because the values are
secrets shared with the ntfy container:

| Variable | Read by | What |
|---|---|---|
| `NTFY_AUTH_USERS`, `NTFY_AUTH_TOKENS` | ntfy container | The `jarvis` user (bcrypt hash) and its access token, provisioned on every start. Single-quoted in `.env` (the hash contains `$`); `.env.example` shows how to generate them |
| `NTFY_TOKEN` | `services/config.py` (telemetry, gateway) | The same token. Blank: nothing is published and `/api/push/stream` answers 503 |
| `NTFY_URL` | `services/config.py` | Internal ntfy address, default `http://ntfy:80` |
| `PUBLIC_PROXY_IP` | Caddy, ntfy | Address of the reverse proxy in front of the stack (the `remote_ip` in Caddy's access log for the public host name). Caddy's `:80` site trusts its `X-Forwarded-For` and ntfy drops it again, so outside UnifiedPush senders are limited by their own address (PUSH.md, Limits). Blank: `127.0.0.1`, nothing is trusted |
| `JARVIS_HOST` | gateway | Public base of UnifiedPush endpoints (`<JARVIS_HOST>/push/up<id>`); blank: `https://` plus the request's host |

**Not here:** Music Assistant and per-service logins are per-user credentials
in Identity, with admin grants for sharing; see `docs/PER_USER_CREDENTIALS.md`.

## Integrations

HomeHub and Home Assistant are both optional, and neither is required. Each
has one switch, its address, resolved once at each service's startup:

| Integration | Setting (wins) | `.env` | Off when |
|---|---|---|---|
| HomeHub | `homehub_url` | `HOMEHUB_URL` | blank (there is no default address) |
| Home Assistant | `ha_url` (with `ha_token`) | `HA_URL` (with `HA_TOKEN`) | blank |

A setting saved blank turns its integration off even when `.env` names one
(other settings ignore a blank value and keep the `.env` one). Services read
the switches from `services.config.integrations()`; the UI reads them from
`GET /api/integrations/status` (`{"homehub": {"enabled": bool}, "home_assistant":
{"enabled": bool}}`). A change needs the services restarted.

An integration that is off is never contacted: no requests, no retries, no
"is down" admin notices. With HA off, identity stops refilling the household
account's HA login from `.env` and no longer hands that stored login out as the
stack's; callers use HomeHub instead (`services/common/hub_login.py`). With
neither on, the loops that need a hub (energy telemetry, home notices, entity
sync) do not run, and device features answer "No home hub is set up".

## Time zone

One household time zone governs Jarvis and the hub. Every service resolves it
through `services/common/household_tz.py`, in this order:

1. **Household time zone setting**: Identity global setting `timezone` (an IANA
   name such as `America/Denver`). An admin sets it in Settings > Household time
   zone (`GET`/`PUT /api/household-timezone` on the gateway). Blank by default.
2. **`TZ` in the server's `.env`** (docker-compose passes it to every container
   and refuses to start without it). The older `TIMEZONE` variable is read as an
   alias when `TZ` is unset.
3. **Derived from the home location**, only when the admin turns on "Derive from
   home location" (setting `timezone_from_location`). The point is Home on the
   home hub (`zone.home`, moved on Devices > Rooms & places; HomeHub passes it)
   or, on a setup with no hub, the `weather_location` setting (Admin > Weather
   reminders). The lookup is offline (`timezonefinder`).
4. **Otherwise the service fails** with:
   `No household time zone is configured: ... Set the household time zone in
   Settings > Household time zone, or TZ in the server's .env (e.g.
   TZ=America/Denver), or turn on 'Derive from home location' with a home
   location set ...`. There is no UTC guess: a wrong zone moves every schedule
   by hours without a word. geo and homehub refuse to start; the gateway,
   execution and telemetry log the error at startup and fail each feature that
   needs the zone with the same message.

Each service logs the result once at startup, e.g.
`gateway: time zone America/Denver (from household setting)`, and the
Settings control shows the effective zone and its source. A change to the
setting applies to the gateway at once and to the other services when they
restart. Settings that cannot be read at startup are reported in the log and
resolution continues with `TZ`.

Per-person and per-device zones (a phone's reported zone in geo, a person's
own `timezone`, a report job's `timezone`) are used when present and valid;
otherwise the household zone is used and the log says so. `APP_TIMEZONE`
overrides the zone for geo alone (tests pin it).

What depends on it: schedules (telemetry reports, automations, quiet hours and
screen-time windows), sun times (homehub sunrise/sunset triggers), energy
time-of-use periods (SRP), reminders (calendar, leave-by, weather), the time
and date answers, and geo's day summaries (steps, trips, timelines).

The health service still follows the container's own local zone (`TZ`), not
the household setting; keep the two the same until it moves to the resolver.

## Paths and stores

| Variable | Value (`docker-compose.yml`) | Where |
|---|---|---|
| `RAG_DB_PATH` | `/data/rag.db` (also the code default) | RAG's SQLite + sqlite-vec store (`services/rag/db.py`) |
| `IDENTITY_DATABASE_URL` | `sqlite:////data/identity.db` | Identity |
| `BIBLE_DATABASE_URL` | `sqlite:////data/bible.db` | Bible |
| `WORKSPACE_DATABASE_URL` | `sqlite:////data/workspace_runtime.db` | Workspace runtime |
| `MODELS_DIR` | `/workspaces/models` (execution) | Kokoro TTS models |

Apart from `RAG_DB_PATH`, `services/config.py` has no code default for these,
so the compose file must set them.

## Adding a setting

1. Add the variable to `services/config.py` with a safe default (or none, if
   an unset value must be visible as "not configured").
2. Add it to `resolve_runtime_config()`'s `settings_map`.
3. Seed it in `services/identity/models.py` / `seed.py` so it appears in
   Admin > LLM & Settings.

Never add a new runtime value to `.env`, and never put a secret value in code,
tests or docs; tests read `INTERNAL_SECRET` from the environment.

## Testing with seeded values

E2E runs use a `test.env` (see `test.env.example`) with throwaway values,
mounted into Identity to seed its database:

```env
INTERNAL_SECRET=<any value for the test stack>
FERNET_KEY=<generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
NETWORK_MODE=bridge
BRIDGE_IDENTITY_SVC_URL=http://identity:8001
```
