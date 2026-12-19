# Dynamic voice-recognition calibration: keep thresholds responsive and accurate when profiles change

## Objective

Fix voice identity calibration/threshold behavior so thresholds are genuinely dynamic when voices are added, approved, refreshed, or removed — and adding new voices does not make existing enrolled family members (especially adults) fail recognition.

## Baseline

SharedLLM `microservices` at `9f6ffae4d`, assigned worktree.

Relevant code:
- `services/identity/voice.py`: `calibrate`, `decide`, `rank`, `profiles_key`, `calibration_is_current`, constants (`MATCH_THRESHOLD`, `CALIBRATION_*`, `CROSS_AGE_*`, `MAX_MARGIN`, `MIN_MARGIN`, etc.).
- `services/identity/main.py`: `_voice_calibration`, `_calibration_cache`, `CALIBRATION_SETTING`, `/api/voice/identify`, `/api/voice/enroll`, `/api/voice/learn`, `/api/admin/voice`, `/api/admin/voice/calibrate`, pending approval/delete/refresh paths.
- Existing tests under `services/identity/tests/` (voice signatures/calibration/choices/pending/envelope).
- Docs: `docs/VOICE_RECOGNITION.md`, `docs/FAMILY_HUB.md`.

## Observed problem from live logs (Dec 19)

Profiles now exist for five members (`jeremiah`, `madelyn`, `michele`, `noah`, `zachary`). After Madelyn and Michele were added/enrolled, thresholds moved from ~0.749–0.779 to ~0.797–0.842 and adults started failing at their normal satellites:

- Jeremiah at Loft: top `jeremiah 0.814`, second `zachary 0.654`, margin **0.16**, but effective threshold **0.84** → rejected/default household.
- Michele at Master Bedroom (`dad_moms_jarvis_echo`): after her profile was approved, `michele 0.784`, runner-up ~0.771, threshold **0.827** → rejected (low margin 0.013).
- Jeremiah later at Loft scored 0.703/0.789/0.808 with threshold .797–.84; Jeremiah profile was refreshed via Loft satellite teaching where takes 2–4 scored .781/.789/.808 below .84 but were still stored as teaching takes.

Current implementation already has dynamic cache invalidation via `profiles_key` (sha256 of username/fingerprint/age_group) and `calibration_is_current`; `_voice_calibration` recomputes and stores in GlobalSetting, admin calibrate clears cache. The problem is the **calibration/decision math**:
1. `calibrate()` sets one household threshold from impostor scores: `base + .03`, with `base = max(other)` when `<8` samples or 90th percentile; adding profiles can raise this globally.
2. `decide()` adds `CROSS_AGE_SCORE_LIFT (.03)` to `need_score` whenever best and runner-up age groups differ (and raises required margin to `MAX_MARGIN .10`). Thus a stored threshold ~.81 becomes effective `.84` when the runner-up is a child/teen, rejecting an adult with a large .16 lead over the child.
3. Low-margin cases (Michele .784 vs runner-up .771, margin .013) should still be reported as uncertain rather than wrongly identified; avoid over-correcting thresholds so ambiguity gets misidentified.

## Requirements

### 1. Dynamic recalibration correctness
- Verify every profile mutation recalculates/invalidates calibration: enrollment samples (`/api/users/me/enroll`), satellite teaching save, pending approval, auto-sample approval, `/api/voice/learn` refresh, delete/forget profile, admin edits/candidates, and admin `/api/admin/voice/calibrate`.
- Ensure cache invalidation works across request/process boundaries (at least DB `GlobalSetting` key/version checked on each identity resolution; avoid stale in-memory cache if another worker/process updates profiles).
- Log recalibration with profile names/key/version and threshold/margin (no embeddings/audio).
- Add tests proving threshold/margin update immediately after adding/removing/refreshing a profile and returning to earlier calibration when reverted.

### 2. Fix threshold inflation / cross-age decision math
Design and implement a better dynamic calibration that preserves safety but fixes false negatives:
- Threshold should reflect genuine same-speaker score distribution vs impostor separation; adding a new profile must not blindly push the global threshold above existing genuine speakers' normal scores.
- Prefer per-profile thresholds and/or margin-aware decision; revisit the cross-age lift so a clear adult match with a strong lead over a child runner-up is accepted, while true adult/child ambiguity still returns “not sure”/default. Do not simply remove all safety checks; preserve conservative behavior for close scores and unknown voices.
- Ensure `MIN_MARGIN`/`MAX_MARGIN`, relative-margin logic, and existing `decide()` behavior for normal non-cross-age cases remain sound.
- Make threshold/margin/effective decision values observable in logs/admin/API (e.g. include effective threshold after any cross-age adjustment) to avoid confusing diagnostics.
- Keep recognition of other family members and existing voice-learning/pending flows working; never let voice identity perform security actions (locks/alarms/garage etc. remain disallowed for voice).

### 3. Tests (synthetic embeddings; no real household audio)
- Unit tests for `calibrate`/`decide`/`profiles_key`:
  - 3-profile case → add 4th/5th profile (including child/adult groups) → calibration recomputes; existing adult high-margin genuine scores remain accepted; low-margin ambiguous scores rejected.
  - Jeremiah-style case: adult genuine score ~0.814 with runner-up child ~0.654 and stored threshold ~.81 should be accepted (margin strong).
  - Michele-style case: score ~0.784 vs runner-up ~0.771 with low margin should be rejected/default.
  - Add/remove/refresh profile updates threshold/margin promptly; admin calibrate clears cache; stale stored calibration with old key/version recomputes.
  - Boundary cases around thresholds/margins/cross-age; existing voice tests all pass.
- Add/extend identity API tests for recalibration after enroll/approve/delete/learn if changed.
- Update `docs/VOICE_RECOGNITION.md` (and any user-facing copy) to explain dynamic recalibration and fallback behavior.

### 4. Operational follow-up (report only; don't touch real data)
- After deploying the fix, live profiles (especially Jeremiah, refreshed via satellite) may need clean re-enrollment from phone samples (`Accounts & Integrations → Vocal Signature`) and a calibration refresh via Admin → Users & Devices → Voice recognition. Document this in the report; do not read/modify production DB or audio.

## Constraints / verification

- Keep edits inside assigned worktree; commit locally, write standard Curator JSON report; do not push.
- Run targeted/full identity tests, `ruff check` on touched Python, and `bash scripts/check_no_dashes.sh`. Preserve existing behavior/API compatibility; no real names in tests/fixtures beyond synthetic placeholders.
