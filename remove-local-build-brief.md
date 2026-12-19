# Remove local-build deployment path; enforce CI-only image builds

## Objective

There must be **no local/server-side image build path** in SharedLLM. Remove `scripts/deploy_local_build.sh` and every reference to it, and make documentation/tests/comments unambiguous that deployable images come only from GitHub Actions CI (GHCR).

## Baseline

- Repository: SharedLLM `microservices` (assigned worktree; verify clean HEAD includes timer fixes/docs cleanup).
- Do not use any local build script in this job. Do not push.

## Required changes

1. **Delete `scripts/deploy_local_build.sh`** completely. Ensure no other local-build/CI-bypass deploy script exists (audit `scripts/` and docs for any equivalent server-side image build command; if one exists, remove it or report why it stays).
2. **Remove/update all references** (verify with `rg -n "deploy_local_build|local[- ]build|build images on the server|server-side build|GHCR/Actions are down" .` excluding caches/.worktrees):
   - `docs/MOBILE_OTA_UPDATES.md` (remove from Publishing table)
   - `docs/SCRIPTS.md` (remove the `deploy_local_build.sh` row; ensure wording says images are built in CI and deployed from GHCR)
   - `scripts/deploy_remote.sh` comments that mention `deploy_local_build.sh` (rewrite as standalone comments; preserve behavior)
   - `.dockerignore` comment mentioning server-side build
   - `tests/unit/test_deploy_safety.py` and `tests/unit/test_wake_voice_deploy_dir.py` (remove script references; add/adjust regression test that `scripts/deploy_local_build.sh` does not exist and docs/comments do not advertise a local build path)
   - `CONTRIBUTING.md` or any other docs mentioning a local/server build path — update to CI-only deployment (`deploy_remote.sh` / GitHub Actions `build-images.yml` / GHCR).
3. **No behavioral deploy changes:** keep `scripts/deploy_remote.sh` working as the normal CI/GHCR deployment path; do not add any replacement local build fallback.
4. Run `rg` to confirm no stale references in tracked files; run relevant tests (`tests/unit/test_deploy_safety.py`, `tests/unit/test_wake_voice_deploy_dir.py`, any docs tests) and lint/style checks if configured. Commit locally, write JSON report; do not push.

## Acceptance

- `scripts/deploy_local_build.sh` absent.
- No tracked references to local-build deployment instructions/script remain.
- Tests pass (or only pre-existing environment failures identical on base; report them).
- Normal deploy path remains `scripts/deploy_remote.sh` + CI-built GHCR images.
