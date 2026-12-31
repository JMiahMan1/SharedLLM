# Wake Word Training Pipeline

**Local-only training/evaluation/packaging pipeline for household custom wake word models.**

This document describes the `wake_word` package (`services/wake_word/`) that implements the "create a wake word file" half of the retrain feature. The interactive recording UI/session is a separate task.

See also: [`WAKE_WORD.md`](WAKE_WORD.md) for model serving, manifest validation, and rollout plan.

---

## Overview

The pipeline consumes the existing household wake-voice recording store/export (guided "Hey Jarvis" positive clips, household/noise/negative recordings), optionally augments with locally generated child-like synthetic positives, trains a microWakeWord streaming model, evaluates it, and produces validated HomeHub custom wake model files (`hey_jarvis_family.tflite` + v2 JSON manifest) ready to upload/install on household Echo satellites.

### Key Principles

- **Local-only**: No cloud APIs, no data uploads, all processing on household hardware
- **Privacy-first**: Real recordings never leave the household server; synthetic generation uses local TTS
- **Deterministic**: Fixed seeds for reproducible splits, augmentation, and training
- **Hermetic tests**: CI tests use synthetic fixtures and mocked dependencies; no GPU/TensorFlow required
- **Quiet-window GPU**: Actual heavy training runs on RTX 4060 during 01:00–06:00 with memory limits

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                    Wake Word Training Pipeline                      │
├─────────────────────────────────────────────────────────────────────┤
│                                                                     │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐          │
│  │   Prepare    │───▶│    Train     │───▶│  Evaluate    │          │
│  │  (dataset)   │    │ (microMW)    │    │  (gating)    │          │
│  └──────────────┘    └──────────────┘    └──────┬───────┘          │
│         │                   │                   │                  │
│         ▼                   ▼                   ▼                  │
│  ┌──────────────────────────────────────────────────────┐          │
│  │                    Export                            │          │
│  │  (.json manifest + .tflite + SHA256, hassmic valid)  │          │
│  └──────────────────────────────────────────────────────┘          │
│                            │                                       │
│                            ▼                                       │
│  ┌──────────────────────────────────────────────────────┐          │
│  │                    Publish (opt-in)                  │          │
│  │  POST /hub/wake_models/upload → HomeHub → Echoes     │          │
│  └──────────────────────────────────────────────────────┘          │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
```

### Stages

1. **Prepare** (`prepare_dataset`): Read wake_voice export, separate positives/negatives, generate synthetic positives, apply augmentations, deterministic train/val/test split by speaker/style/date
2. **Train** (`train_model`): Wrap microWakeWord streaming recipe (40 mel @10ms, MixedNet, SpecAugment, negative class weight, int8 TFLite export) with checkpoint/resume, GPU memory cap, wall-clock limit
3. **Evaluate** (`evaluate_model`): False accepts/hour on held-out ambient, false rejects on held-out positives, child recall reported separately for held-out real child clips vs synthetic child-shifted clips; JSON report with per-style metrics. Gating requires real held-out child evidence (synthetic-only is insufficient).
4. **Export** (`export_model`): Validate TFLite + manifest against hassmic schema, produce HomeHub-compatible files with SHA256
5. **Publish** (`publish_model`, opt-in): Upload to HomeHub via `/hub/wake_models/upload`, verify via satellite URL, list/delete/rollback support

---

## Installation

### Dependencies

```bash
# Core dependencies (already in project)
pip install pyyaml httpx numpy

# For actual training (not needed for dry-run/CI):
# - TensorFlow 2.x
# - microWakeWord (cloned at pinned commit)
# - Local TTS provider (Kokoro/Piper on audio server)
```

### GPU Setup (for actual training)

```bash
# RTX 4060 8GB shared with llama-server (~6.5GB)
# Set GPU memory limit for training container:
export TF_GPU_MEMORY_LIMIT=1024  # MB

# Run only in quiet window (01:00–06:00)
# Pause PROXY_HOME_MODEL to avoid chat model reload
```

---

## Usage

### Command Line Interface

```bash
# Full pipeline (prepare → train → evaluate → export)
python -m services.wake_word.cli run \
    --export-path /path/to/wake_voice.tar.gz \
    --output-dir /path/to/output \
    --model-id hey_jarvis_family \
    --dry-run

# Individual stages
python -m services.wake_word.cli prepare \
    --export-path /path/to/wake_voice.tar.gz \
    --output-dir /path/to/dataset \
    --include-synthetic \
    --tts-provider kokoro \
    --synthetic-count 20000 \
    --child-pitch-semitones 6 \
    --child-formant-factor 1.2 \
    --augmentation \
    --dry-run

python -m services.wake_word.cli train \
    --dataset-dir /path/to/dataset \
    --output-dir /path/to/train \
    --steps 20000 \
    --batch-size 64 \
    --checkpoint-every 1000 \
    --max-wall-clock-hours 5 \
    --gpu-memory-limit-mb 1024 \
    --dry-run

python -m services.wake_word.cli evaluate \
    --model-path /path/to/model.tflite \
    --dataset-dir /path/to/dataset \
    --output-dir /path/to/eval \
    --gate \
    --dry-run

python -m services.wake_word.cli export \
    --model-path /path/to/model.tflite \
    --output-dir /path/to/export \
    --model-id hey_jarvis_family \
    --cutoff 0.94 \
    --window 4 \
    --validate-with-hassmic \
    --dry-run

python -m services.wake_word.cli publish \
    --export-dir /path/to/export \
    --homehub-url http://homehub:8123 \
    --internal-secret $INTERNAL_SECRET \
    --verify \
    --dry-run

# Inspect a pipeline output directory (dataset/train/evaluate/export status)
python -m services.wake_word.cli status --output-dir /path/to/output
```

`--dry-run` may be given before or after the subcommand name. `status` exits 1 when the output
directory does not exist; otherwise it prints a JSON snapshot with per-stage `present` flags, counts
for the prepared dataset splits, the latest training checkpoint, the evaluation gate result, and the
export checksums.

### Programmatic API

```python
from services.wake_word.dataset import DatasetConfig, prepare_dataset
from services.wake_word.train import TrainConfig, train_model
from services.wake_word.evaluate import EvaluateConfig, evaluate_model
from services.wake_word.export import ExportConfig, export_model
from services.wake_word.publish import PublishConfig, publish_model

# Prepare
cfg = DatasetConfig(
    export_path="/path/to/wake_voice.tar.gz",
    output_dir="/path/to/dataset",
    include_synthetic=True,
    tts_provider="kokoro",
    synthetic_count=20000,
    child_pitch_semitones=6.0,
    child_formant_factor=1.2,
    augmentation=True,
    seed=42,
)
result = prepare_dataset(cfg)

# Train
cfg = TrainConfig(
    dataset_dir=result.output_dir,
    output_dir="/path/to/train",
    steps=20000,
    checkpoint_every=1000,
    max_wall_clock_hours=5.0,
    gpu_memory_limit_mb=1024,
    dry_run=False,  # Set True for CI
)
result = train_model(cfg)

# Evaluate
cfg = EvaluateConfig(
    model_path=result.best_checkpoint,
    dataset_dir=result.output_dir,  # dataset dir
    output_dir="/path/to/eval",
    gate=True,
)
result = evaluate_model(cfg)

if not result.gate_passed:
    raise RuntimeError(f"Evaluation gate failed: {result.gate_reasons}")

# Export
cfg = ExportConfig(
    model_path=result.best_checkpoint,
    output_dir="/path/to/export",
    cutoff=result.optimal_cutoff,
    window=result.optimal_window,
    validate_with_hassmic=True,
)
result = export_model(cfg)

# Publish (opt-in)
cfg = PublishConfig(
    export_dir=result.export_dir,
    homehub_url="http://homehub:8123",
    internal_secret=os.environ["INTERNAL_SECRET"],
    verify=True,
)
result = publish_model(cfg)
```

---

## Dataset Preparation

### Input: wake_voice Export

The gateway's wake_voice export (`GET /api/wake-voice/export`) produces a tar.gz with layout:

```
hey_jarvis/<person>/<style>/<timestamp>.wav (+ .json sidecar)
positive_phone/<person>-<timestamp>.wav (+ .json)
negative_household/<person>-<timestamp>.wav (+ .json)
manifest.json (counts)
```

Styles for guided positives: `normal`, `quiet`, `excited`, `far`, `natural` (targets 20/10/10/10/10 per person).

### Positive/Negative Handling

| Source | Label | Treatment |
|--------|-------|-----------|
| `hey_jarvis/*` (5 styles) | Positive | Wake word recordings |
| `positive_phone` | Positive | Phone turns starting with "hey jarvis" |
| `negative_household` | Negative | Ambient household noise (2s chunks) |
| `negative_speech` | **Negative** | Post-wake command audio — **never positive** |

### Synthetic Positives (Optional)

When `--include-synthetic` enabled:

1. **TTS Generation**: Local Kokoro/Piper via audio server (`POST /api/tty`)
   - All voices, blends, speeds 0.8–1.3
   - Phrasings: "Hey Jarvis", "Hey, Jarvis", "Hey Jarvis!", "Hay Jarvis", "Hey Jarvi"
2. **Child-like Shifts** (⅓ of synthetic):
   - Pitch +4 to +8 semitones (configurable, default +6)
   - Formant ×1.15 to ×1.3 (default ×1.2)
   - Applied to higher female/blended voices
3. **Augmentation** (audiomentations):
   - Room impulse responses (1–5m far-field)
   - Household noise/music/TV at SNR 0–20 dB
   - Gain −10 to +10 dB

Provider is injectable (`mock`/`kokoro`/`piper`) for offline testing.

### Deterministic Splits

Clips grouped by `(person, style, date_prefix)` → shuffled with fixed seed → split 70/15/15.
**No leakage**: All clips from same person+style+day go to same split. Held-out test clips never used in training.

### Output Structure

```
<output_dir>/
├── manifest.yaml          # Full dataset manifest with hashes/provenance
├── train/
│   ├── positive/*.wav
│   ├── negative/*.wav
│   └── manifest.json
├── val/
│   ├── positive/*.wav
│   ├── negative/*.wav
│   └── manifest.json
├── test/
│   ├── positive/*.wav
│   ├── negative/*.wav
│   └── manifest.json
└── synthetic/ (if generated)
    ├── *.wav + *.json
```

---

## Training

### microWakeWord Recipe (Pinned)

- **Repo**: `https://github.com/kahrendt/microWakeWord` at `v0.5.0` (configurable)
- **Features**: 40 mel @ 10ms step, 30ms window, 16kHz
- **Model**: MixedNet streaming
- **Augmentation**: SpecAugment
- **Loss**: Negative class weight (default 10×) for TV/hard negatives
- **Export**: int8 quantized streaming TFLite

### Configuration

| Parameter | Default | Description |
|-----------|---------|-------------|
| `steps` | 20000 | Training steps |
| `batch_size` | 64 | Batch size |
| `learning_rate` | 0.001 | Adam learning rate |
| `negative_class_weight` | 10.0 | Weight for negative class |
| `checkpoint_every` | 1000 | Checkpoint interval |
| `max_wall_clock_hours` | 5.0 | Hard timeout |
| `gpu_memory_limit_mb` | 1024 | GPU memory cap |

### Checkpoint/Resume

- Checkpoints saved every `checkpoint_every` steps
- Resume with `--resume-from <checkpoint.tflite>`
- Automatic resume on timeout (next quiet window)

### Quiet-Window Constraints

```bash
# GPU memory: limit training container to available VRAM
docker run --gpus all -e TF_GPU_MEMORY_LIMIT=1024 ...

# Wall clock: stop at 06:00, checkpoint every 1000 steps
# Orchestration: systemd timer / cron at 01:00, with PROXY_HOME_MODEL paused
```

### Dry-Run Mode (CI)

```bash
--dry-run  # Creates mock checkpoints/TFLite, no TensorFlow/GPU needed
```

---

## Evaluation & Gating

### Metrics

| Metric | Target | Description |
|--------|--------|-------------|
| False Accepts/hour | ≤ 0.5 | On 24h+ held-out ambient (DiPCo + household TV) |
| Child Recall | ≥ 0.8 | On held-out real child clips (required for gate); synthetic child-shifted recall reported separately |
| False Reject Rate | < 0.05 | On held-out adult positives |
| Beats Baseline | Yes | Lower FA + higher child recall vs `hey_jarvis` at Most sensitive |

### Evaluation Procedure

1. Stream model over held-out ambient audio (24h+)
2. Apply Echo's exact detection rule: window mean ≥ cutoff, 1s hold-off
3. Count false accepts per hour vs cutoff curve
4. Evaluate held-out positives (per style) and child-shifted at target FA cutoff
5. Compare with baseline model if provided

Real (non-dry-run) evaluation scores the test-split WAVs with a frame scorer
(injectable in code, or a TFLite runtime when available) and fails loudly when
no scorer/runtime is available. `--dry-run` produces mock metrics for wiring
tests only and is not evidence for a real model.

### Gating Criteria (Default)

```python
gate_passed = (
    fa_per_hour <= 0.5 and
    child_recall >= 0.8 and
    (not baseline or beats_baseline) and
    positive_test_samples >= 50
)
```

**Failed gate → no publish**. Missing/small real child data marked as "insufficient evidence" not victory.

### Output Report

```
<output_dir>/
├── evaluation_report.json  # Machine-readable full report
├── summary.txt             # Human-readable summary
```

---

## Export & Manifest

### HomeHub Format (ESPHome microWakeWord v2)

```json
{
  "type": "micro",
  "wake_word": "Hey Jarvis",
  "author": "Household Training Pipeline",
  "version": 2,
  "trained_languages": ["en"],
  "model": "hey_jarvis_family.tflite",
  "micro": {
    "probability_cutoff": 0.94,
    "feature_step_size": 10,
    "sliding_window_size": 4,
    "sample_rate": 16000,
    "window_size_ms": 30,
    "n_mels": 40,
    "n_fft": 512
  },
  "homehub": {
    "source": "household_training",
    "trained_at": "2026-01-15T03:30:00Z",
    "pipeline_version": "0.1.0"
  }
}
```

### Validation

Export validates against `services.homehub.hassmic.validate_manifest`:
- Model ID: `^[a-z0-9][a-z0-9_-]{0,39}$`
- Manifest ≤ 8 KiB, Model ≤ 1 MiB
- TFLite identifier `TFL3` at bytes 4–8
- `probability_cutoff` ∈ (0,1), `feature_step_size` = 10, `sliding_window_size` ∈ [1,20]
- Model filename in manifest matches actual `.tflite` file

### Output Files

```
<export_dir>/
├── hey_jarvis_family.json
├── hey_jarvis_family.tflite
├── hey_jarvis_family.json.sha256
├── hey_jarvis_family.tflite.sha256
└── export_metadata.json
```

---

## Publish & Install

### Upload to HomeHub

```bash
POST /hub/wake_models/upload
Headers: X-Internal-Secret: <secret>
Form: manifest=@hey_jarvis_family.json, model=@hey_jarvis_family.tflite
```

### Verification

1. `GET /hub/wake_models` → model listed with `"label": "Household"`
2. `GET /hub/wake_models/hey_jarvis_family/satellite_url` → LAN URL with token
3. Fetch satellite manifest → validates serving path

### Per-Echo Selection

**Admin action required** — never automatic:
- Device page → Echo → Wake word models → add `hey_jarvis_family`
- HomeHub uploads via `/api/mww/add/hey_jarvis_family`
- Sensitivity presets apply to model's published cutoff

### Rollback

- Keep official `hey_jarvis` in `echo_wake_models`
- Remove household model from Echo's list
- `DELETE /hub/wake_models/hey_jarvis_family` to delete from HomeHub

---

## Testing

### Run Tests

```bash
# All wake_word tests (hermetic, no GPU/TF)
pytest services/wake_word/tests/ -v

# Specific modules
pytest services/wake_word/tests/test_dataset.py -v
pytest services/wake_word/tests/test_train.py -v
pytest services/wake_word/tests/test_evaluate.py -v
pytest services/wake_word/tests/test_export.py -v
pytest services/wake_word/tests/test_publish.py -v
pytest services/wake_word/tests/test_cli.py -v
```

### Test Strategy

| Test Type | Coverage |
|-----------|----------|
| `test_dataset.py` | Export reading, label handling, synthetic mock, deterministic splits, negative_speech never positive |
| `test_train.py` | Dry-run training, mock checkpoints, dataset validation, checkpoint utils |
| `test_evaluate.py` | Dry-run evaluation, gate logic (FA, child recall, baseline, sample count) |
| `test_export.py` | Manifest building, TFLite validation, hassmic schema, SHA256, size limits |
| `test_publish.py` | Upload, verify, list, delete, error handling (mocked HTTP) |
| `test_cli.py` | Command routing, argument parsing, pipeline orchestration |

All tests use synthetic fixtures (`_write_silence_wav`) and mocked external dependencies.

---

## Privacy & Consent

- **Real recordings**: Only from opted-in users (Identity service switch), admins/parents can list/play/delete
- **Export**: Admin-only (`GET /api/wake-voice/export`), pulled over LAN
- **Synthetic**: Generated locally via on-prem TTS (Kokoro/Piper), no cloud calls
- **Training**: Runs on household GPU, no data leaves machine
- **Model**: Served LAN-only via HomeHub token-authenticated endpoints
- **No secrets in logs**: Audio/transcripts never logged

---

## Troubleshooting

### Common Issues

| Issue | Cause | Resolution |
|-------|-------|------------|
| "No positive clips found" | Export empty or wrong path | Check `wake_voice` summary, verify opt-in |
| "GPU OOM" | llama-server using VRAM | Increase `gpu_memory_limit_mb`, pause proxy |
| "Gate failed: insufficient child data" | No child-shifted/real clips | Generate more synthetic, or accept "insufficient evidence" |
| "TFLite validation failed" | Model not exported as streaming int8 | Run microWakeWord export script, check `TFL3` header |
| "Upload 403" | Wrong internal secret | Verify `INTERNAL_SECRET` matches HomeHub `.env` |

### Logs

```bash
# Enable verbose logging
python -m services.wake_word.cli ... -v

# Check HomeHub logs for upload/serve
docker logs homehub | grep wake_model
```

---

## Future Work

- [ ] Full microWakeWord training integration (TF dependencies)
- [ ] Kokoro/Piper TTS provider implementation
- [ ] Audiomentations augmentation pipeline
- [ ] Real streaming evaluation with TFLite interpreter
- [ ] Optimal cutoff/window search automation
- [ ] Prometheus metrics export for training/eval
- [ ] Web UI for pipeline monitoring

---

## References

- [`WAKE_WORD.md`](WAKE_WORD.md) — Model serving, sensitivity, rollout plan
- `services/gateway/wake_voice.py` — Recording store, export API
- `services/homehub/hassmic.py` — Model validation, cache, serving
- `services/homehub/tests/test_hassmic_household_wake_models.py` — Validation test vectors
- microWakeWord: https://github.com/kahrendt/microWakeWord
