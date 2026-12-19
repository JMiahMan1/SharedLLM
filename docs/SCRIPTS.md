# Scripts Directory

Operational scripts, benchmarks and ad-hoc diagnostics in `scripts/`. Only the
deploy, CI and indexing scripts are wired into anything; the rest are manual
tools run against a live stack. Every script reads secrets (`INTERNAL_SECRET`,
API keys, HA token) from the environment; none are hard-coded.

Deployable images are built **only** by the GitHub Actions "Build & Push Images"
workflow (`.github/workflows/build-images.yml`) and pulled from GHCR. There is no
local or server-side image build path in this repository; `deploy_remote.sh`
waits for the CI build and pulls the result.

## Documentation

| Script | Purpose |
|---|---|
| `gen_docs_toc.py` | `python scripts/gen_docs_toc.py [--output PATH] [--check]`: rebuild `docs/toc.html`, the static table of contents of every git-tracked service, document and repository file (search, category filters, collapsible groups, inline CSS/JS, no network). Output is deterministic and built from `git ls-files`, so untracked, ignored and local/private files never appear. `--check` exits non-zero with a diff when the committed page is missing or stale; CI (`Documentation Check`) runs it. Never edit `docs/toc.html` by hand; rerun the script and commit the result. |

## Deploy and operations

| Script | Purpose |
|---|---|
| `deploy_remote.sh` | **The deploy, and the only one.** `bash scripts/deploy_remote.sh <user@host> <dir> <service…>`: waits for the CI image build for the commit (not branch-filtered), merges `.env` append-only (`merge_env.py`), pulls the GHCR images and recreates the named services, publishes the latest APK for the in-app updater, verifies, then tells admins it finished (commit, services) or failed (the step, and the server's `[FAIL]` line) |
| `notify_admins.sh` | `scripts/notify_admins.sh "<title>" "<body>" [priority] [tag]`: one admin notice on every admin's phone (category `admin`, `docs/PUSH.md`). Run on the server, from cron or by hand; posts from inside the telemetry container, so `INTERNAL_SECRET` never appears in arguments or output. `deploy_remote.sh` uses it to report each deploy's result |
| `backup_databases.sh` | Backup script for database/data volumes; no in-repo cron or timer runs it. Run manually or from a host scheduler outside this repo; backup artifacts are sensitive. |
| `rotate_fernet_key.sh` | Rotate `FERNET_KEY` on the server: `preflight` (dry run), `rotate` (encrypted backup, new key into `.env`, restart, re-encrypt, verify), `finalize` (drop the old key). Never prints a key (`docs/KEY_ROTATION.md`) |
| `fernet_env.py` | Used by `rotate_fernet_key.sh`: writes a new `FERNET_KEY` into `.env` / drops `FERNET_KEY_PREVIOUS`, atomically, printing only fingerprints |
| `reset_sign_ins.sh` | Sign everyone (or `--user` one person) out and reset their keys from the server console, or `--hub-only` revoke every person's hub login; prints what needs re-enrolling (`docs/KEY_ROTATION.md`) |
| `create_test_account.py` | Run where an automated agent runs: creates or re-keys the least-privileged test account and writes its key to `~/.config/jarvis/test-agent.key` (mode 600) without printing it |
| `merge_env.py` | Append-only `.env` merge used by `deploy_remote.sh` (never overwrites a key the host already has) |
| `deploy.sh` | Restart the stack on the server after a `git pull` (used by the post-merge hook); pulls the CI-built images, never builds |
| `run_heavy_job.sh` | Run a CPU/disk-heavy job (tile build, import, reindex) in a container with hard CPU/memory/IO caps and a gateway-readiness watchdog, so the services stay up (`docs/HEAVY_JOBS.md`) |
| `install-hooks.sh`, `post-merge.hook` | Install the git post-merge hook that runs `deploy.sh` |
| `build-base.sh` | Build the shared base image (`docker/Dockerfile.base`) for local development; CI builds the published one |
| `index_capabilities.py` | Index tool schemas into RAG (run by the `capabilities-sync` service) |
| `patch_container.sh` | Copy files into a running container for a quick experiment (not a deploy) |
| `wait_for_health.py` | Wait until a service's health endpoint reports ready |
| `fetch_logs.py`, `fetch_remote_logs.py` | Pull recent logs (admin logs endpoint) |
| `rvcurl.sh` | Resilient curl wrapper for the gateway/RAG |
| `net_path_test.py` | Network path test to the server |
| `wol_device.py` | Wake-on-LAN helper |
| `python -m services.identity.music_assistant_admin` (in the identity container) | Music Assistant housekeeping: `stale-urls` clears saved URLs on a retired host so those people follow the household server, `accounts` gives everyone without a login their own Music Assistant account; dry run unless `--apply`, names only |
| `build_fdc_seed.py` | Build the Health hub's USDA food seed: downloads the Foundation, SR Legacy and FNDDS bulk archives, asserts the known counts and writes `data/health/fdc-seed.db` (read-only and optional at runtime, `FDC_SEED_PATH`) |
| `import_recipes.py` | Import the CC0 Food.com corpus into family recipe notes: scans `recipes.csv` (anonymous kagglehub cache by default), picks a balanced set per kid level, renders `- [ ]` markdown from each recipe's food.com JSON-LD with ingredients scaled to 7 servings and per-serving nutrition tagged `foodcom`; dry-run by default, `--write` renders the full set to `--out` (default `.tmp/recipes-notes`) |
| `build_recipe_seed.py` | Build the offline recipe index for shelf search: reads the CC0 Food.com corpus (kagglehub cache) and joins the Karo8870 ingredient mirror (units included) on name + author, writing `data/recipes/recipe-seed.db` (SQLite + FTS5, read-only and optional at runtime, `RECIPE_SEED_PATH`) |

## Tests and CI

| Script | Purpose |
|---|---|
| `run_ci_unit_tests.sh` | Quick unit-test subset (used by Workspace Runtime's `/api/admin/tests/unit`) |
| `android_functional_test.sh` | Android smoke tests over adb (artifacts in `.tmp/android-func`) |
| `test_raven_pipeline.sh` | Raven hardening checks (container UIDs, Redis kill switch) |
| `train_jarvis.py` | Drive the Jarvis Trainer from a shell: `catalog`, `curriculum`, `eval`, `cycle`, `repair`, `sermon`, `dataset`. One bounded pass per invocation; authenticates with `INTERNAL_SECRET` from the environment (or `DEPLOY_HOST` to read it over ssh). See `docs/JARVIS_TRAINER.md` |

## Benchmarks

`benchmark_models.py` (all configured models; `BENCHMARK_MODELS` to pick),
`benchmark_single.py`, `benchmark_validation.py`, `benchmark_raven.py`,
`code_helper_fix_eval.py`.

## Live diagnostics (need the real services)

| Area | Scripts |
|---|---|
| Gateway / API | `test_gateway.py`, `test_stream.py`, `test_frontend_api.py`, `test_integration.py`, `test_live_api.py`, `test_remote.py`, `test_remote_endpoint.py`, `test_chat_lifecycle.py`, `test_llm.py`, `test_ollama_direct.py` |
| RAG / Raven | `audit_rag.py`, `test_capabilities_awareness.py`, `verify_autonomous_evolution.py` |
| Home Assistant | `test_ha_integration.py`, `test_ha_connectivity.py`, `ha_production_validator.py`, `test_single_tv.py`, `test_listen_fix.py` |
| Music Assistant / ABS | `test_ma_types.py`, `test_ma_cleaning.py`, `test_ma_search_and_play.py`, `test_abs_auth.py`, `live_test_media_ui_flow.py`, `test-media-player.js` (Playwright; `npm install` in `scripts/` first, via `scripts/package.json`) |
| Media / video | `test_media_playback.py`, `test_music_and_video.py`, `test_video_all_devices.py`, `test_video_switching.py`, `test_volume.py` |
| Roku | `test_roku_power.py`, `test_roku_power_focused.py`, `test_roku_state_diagnostic.py` |
| Network / DNS | `test_ssdp_discovery.py`, `test_dns_record_upsert.py` |

These are diagnostics, not CI: they assume a reachable stack and may change
real device state. Run them with the environment loaded:

```bash
set -a && source .env && set +a
python scripts/test_ha_integration.py
```
