# Task: local wake-word training pipeline -> `hey_jarvis_family` model files

## Goal
Implement the local-only training/evaluation/packaging pipeline that consumes the existing household wake-voice recording store/export (including guided "Hey Jarvis" positive clips and household/noise/negative recordings), optionally augments with locally generated child-like synthetic positives, trains a microWakeWord streaming model, evaluates it, and produces validated HomeHub custom wake model files (`hey_jarvis_family.tflite` + v2 JSON manifest) ready to upload/install on household Echo satellites. This is the "create a wake word file" half of the retrain feature; interactive recording UI/session is a separate task.

## Context / existing pieces
- `docs/WAKE_WORD.md` (sections on custom household wake models and "Plan: a custom 'Hey Jarvis' model that hears children") describes model serving, manifest validation, per-Echo `echo_wake_models`, microWakeWord recipe, quiet-window GPU constraints, evaluation thresholds and rollout plan. `docs/_audit/NOT_YET_IMPLEMENTED_B.md` notes training pipeline was not implemented.
- `services/gateway/wake_voice.py`: recording store layout `<person>/<label>/<style>/<timestamp>.wav` + sidecar, styles `normal`/`quiet`/`excited`/`far`/`natural`, household noise, phone/satellite labels (`positive_phone`, `negative_speech`), `jarvis-wake-voice` tar.gz export with manifest; `scripts/` and `services/homehub/hassmic.py` WakeModelCache/validation code define accepted `.json`/`.tflite` format; HomeHub custom wake models live in `<hub data>/wake_models/`; upload/validate API exists.
- `services/homehub/tests/test_hassmic_household_wake_models.py` and `tests/unit/mww_ref.py` (hassmic) show model validation/compat expectations. Inspect docs/code rather than guessing schema.
- Alpaca stack has local TTS/audio generation and an RTX 4060 (shared 8GB with chat/voice services); actual heavy training must run as a local host/GPU job in quiet hours (01:00–06:00 plan), not in CI or this worktree's test suite.

## Required behavior
1. **Dataset preparation CLI/module**
   - Add a local training tool (e.g. `scripts/wake_word_train.py` or `services/wake_word/...`) with clear subcommands/stages (prepare, train, evaluate, export, publish; support dry-run/status).
   - Read wake_voice export tar.gz and/or local store directory using existing format; preserve provenance/labels; resolve positives by positive labels/styles (and optionally consented real recordings). Treat `negative_speech` (post-wake command audio) as negatives/hard negatives only, never as wake-word positives. Handle household noise/ambient, phone positives, missing/empty/unbalanced data with clear errors/summary.
   - Optional synthetic positives matching docs plan: local-only TTS provider interface (e.g. Kokoro/Piper on local audio server) generating "Hey Jarvis"/natural phrasings across voices/speeds, with child-like pitch/formant shifting (documented ranges), plus augmentation (room impulse/far-field/noise/music/TV/gain) and public microWakeWord negatives. Keep provider injectable/offline-testable; never call cloud APIs or upload data. Deterministic seeds/config; manifest records dataset counts/sources/hashes.
   - Train/validation/test split deterministic by speaker/take and style; keep held-out real/takes for evaluation; do not leak test clips into training.

2. **Training / export**
   - Implement or wrap microWakeWord streaming training recipe pinned/documented (40 mel @10ms, MixedNet streaming, SpecAugment, negative class weight, int8 streaming TFLite export) with configurable steps/checkpoints; include a lightweight/dry-run or mocked trainer mode for CI tests so tests do not require heavy TensorFlow/GPU deps to be present. Provide clear setup/dependency docs if external microWakeWord repo/env is needed.
   - Support checkpoint/resume and quiet-window constraints hooks: GPU memory cap/config, max wall-clock/stop time, pause/resume orchestration notes/options for local chat services; do not automatically kill unrelated services or run heavy training by default.
   - Validate exported TFLite using existing hassmic `mww_ref.py` compatibility check when available; produce manifest matching HomeHub's expected schema and hash/size validation, with configurable model id default `hey_jarvis_family`, human name, phrase `Hey Jarvis`, sample rate, cutoffs/window/sensitivity metadata as required by current HomeHub/hassmic code. Never overwrite official `hey_jarvis` files.

3. **Evaluation / gating**
   - Evaluate candidate at configured cutoffs (including comparison with official `hey_jarvis` at Most sensitive if baseline available): false accepts/hour on held-out ambient/negatives, child recall/false rejects on held-out child-shift/real child positives; output machine-readable JSON report with counts, thresholds, per-style metrics, dataset/model hashes.
   - Gate `publish` on configurable criteria (defaults informed by docs: <=0.5 FA/hour, candidate child recall beats official baseline with no worse FA; configurable overrides with explicit reasons); failed gate must not publish. Clearly mark missing/small real child data as insufficient evidence rather than falsely claiming victory.

4. **Publish / install**
   - Default safe behavior: write artifacts + report to a staging/output directory; `--publish` (opt-in) uploads/installs to HomeHub custom wake model store through existing HomeHub API/validation or documented filesystem path; verify resulting list/validation; support selecting model on Echo separately (do not silently change device wake-word selection without explicit admin action; document command/API for that). Support rollback/keep official Hey Jarvis fallback.
   - Never print secrets; no cloud uploads; paths configurable via env/args; local-only.

5. **Tests / docs**
   - Add focused hermetic tests under appropriate test directory (e.g. `services/...` or `tests/` matching repo conventions) with synthetic tiny WAV fixtures and fake TTS/trainer/API: export reader, label handling (negative_speech never positive), deterministic splits/shift/augment pure functions, manifest/schema/hash validation compatibility, evaluation metric/gating, dry-run pipeline end-to-end producing artifacts, publish validation call, failure/insufficient data handling. Do not require TensorFlow/GPU/network in tests; skip optional external compatibility check cleanly.
   - Create `docs/WAKE_WORD_TRAINING.md` documenting pipeline architecture, commands, dataset/privacy/consent, model/manifest format, evaluation thresholds, quiet-window GPU execution, staging/publish/rollout/rollback. Do NOT edit `docs/WAKE_WORD.md` (separate task owns it); optional link reference in new doc.
   - Run targeted pytest/ruff/lint checks; no live `.205`/host edits, no pushes.

6. **Git / Report**
   - Branch `microservices` in this worktree; clear conventional commit(s); write `.curator-reports/<job_id>.json` with commit_sha, files_changed, tests/results, and remaining caveats (e.g. actual GPU training to be run locally with real data, missing dependencies).
   - Privacy: dev only; generic invented fixtures; no real household names, recordings, entity IDs, tokens, or credentials.