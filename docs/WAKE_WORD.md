# Wake word: sensitivity now, a household "Hey Jarvis" model later

## How a wake word model reaches an Echo

The Echos (hassmic, echo-dot-assist) run microWakeWord on the device (`wake_mww.c`). The Echo never fetches a
model or a manifest by itself: HomeHub pushes them.

1. HomeHub downloads ESPHome's v2 model once (`<id>.json` and `<id>.tflite` from
   `esphome/micro-wake-word-models`) into `<data>/hassmic_wake_models/`, with the sha256 of the whole download.
2. When an Echo is switched to microWakeWord (or brought up on it), `HassmicManager.ensure_models` uploads each
   model in the entry option `echo_wake_models` that the Echo lacks: `POST /api/mww/add/<id>` with
   `"<manifest length>\n<manifest JSON><model.tflite>"`, signed with the Echo's session key.
3. The Echo checks the model loads, writes its own `manifest.json` (`mww_store.c`, cutoff kept to two decimals,
   clamped to 0.50 to 0.99) and reloads its wake words at once (`core_wake_models_changed`).
4. A model already on the Echo is tuned without an upload: `POST /api/mww/edit/<id>` with `cutoff=0.94` and
   `window=4` lines. The Echo rewrites the manifest and reloads. No reflash, no reboot.

## Sensitivity (per Echo, HomeHub device page)

Devices > the Echo > Wake word > Sensitivity. Saved as the entry option `echo_wake_sensitivity` and applied to
every wanted, installed model; a model installed later gets a manifest already at that level
(`device_manifest`: the published manifest with the new cutoff and window and a `homehub` section saying what it
was made from; same `.tflite`). On every bring-up HomeHub puts back the level if the Echo's values differ. With
no level chosen in HomeHub, nothing is touched.

| Level | Cutoff | Window | hey_jarvis | okay_nabu | hey_mycroft | alexa |
|---|---|---|---|---|---|---|
| Standard | published | published (5) | 0.97 / 5 | 0.97 / 5 | 0.95 / 5 | 0.90 / 5 |
| More sensitive | published - 0.03 | published | 0.94 / 5 | 0.94 / 5 | 0.92 / 5 | 0.87 / 5 |
| Most sensitive | published - 0.06 | published - 1 | 0.91 / 4 | 0.91 / 4 | 0.89 / 4 | 0.84 / 4 |

Floors: no level goes below a cutoff of 0.80 or a window of 3 (a model published below them is left as it is).

Why these values:

- A detection is the mean of the last `sliding_window_size` probabilities (one every 30 ms) above
  `probability_cutoff`, compared in 255ths on the Echo (0.97 is 247/255, 0.94 is 239, 0.91 is 232).
- ESPHome's own manifests sit between 0.90 (alexa) and 0.97 (hey_jarvis): the model author moves the cutoff by
  0.02 to 0.07 between models to put each at a similar false-accept rate. Steps of 0.03 and 0.06 stay inside the
  range the author already uses, so they move along each model's curve rather than off it.
- microWakeWord's published ROC curves (`benchmarks/hey_jarvis_roc_curve.png`, Picovoice's adult test set) are
  steep: "Hey Jarvis" reaches 0 false rejects at about 0.12 false accepts per hour. Adults are already heard; the
  misses are voices the model was not trained on (children: higher pitch and formants, shorter vowels). Lowering the
  cutoff is how those get through, and the price is more false accepts, most of all from speech-like audio (TV).
- A window of 4 instead of 5 averages 120 ms instead of 150 ms, so a short, quick "Hey Jarvis" is not diluted by
  the frames around it. It also makes a single loud TV syllable count for more, which is why it is only in Most.

The device page shows a plain warning, logs each change (`wake word sensitivity changed from ... to ...` and the
per-model cutoff/window), and lists the recent wake-ups the Echo logged (`wake: <word> (microwakeword, mean
N/255)`) with the probability and the cutoff at the time. A wake-up that passed with little to spare means the
setting is close; many nobody asked for mean it is too sensitive. Near misses are not logged by the Echo.

## Calibration: preview each level, run a bounded test, apply and read back

Devices > the Echo > Wake word > Calibration (`services/ui/src/components/devices/WakeCalibration.tsx`, backed by
`services/homehub/wake_calibration.py` and `wake_calibration_api.py`) shows what the Echo runs at now, what each
sensitivity level would set every wanted or installed model to, the recent wake-ups and any false-trigger advice.
Reading, previewing and testing never write to the Echo or its entry; only Apply does.

### Routes (admins only)

HomeHub serves them under `/hub/echoes/{entry_id}/wake_calibration`; the gateway proxies them at
`/api/homehub/wake-calibration/{entry_id}` behind `_require_admin`. Bad input is a 400 with HomeHub's own words,
an Echo that is not logged in or refuses is a 503, and a second test on one Echo is a 409.

| Route | What it does |
|---|---|
| `GET .../wake_calibration` | `calibration`: the Echo's name/title/engine, its sensitivity (`level`, `label`, `managed`, `options`), one row per wanted or installed model (`current` cutoff/window as the Echo reports it, the `published` pair from its manifest, per-level `previews`, `installed`/`wanted`), `missing` wanted models, the recent `detections` newest first, a passive `recommendation`, and the running or last `test` |
| `POST .../test` | `{"seconds"?: number}`: start a bounded test (5 to 120 seconds, 30 by default, clamped); `session` |
| `GET .../test` | `session`: the running or last test's view (status, `remaining_s` while running, `count`, `detections` newest first with probability and cutoff, `recommendation` once `done`); null when none ran |
| `POST .../test/stop` | end the running test at once (idempotent); `session` |
| `POST .../apply` | `{"sensitivity"?: "Standard"\|"More sensitive"\|"Most sensitive", "models"?: [id, ...]}` (at least one): apply through the device page's own paths (`set_sensitivity`, the `echo_wake_models` option plus `ensure_models`) and answer `applied` plus a fresh `readback` snapshot |

### Bounds and cleanup

- Previews are pure arithmetic over `hassmic.tuned` from the manifests already in HomeHub's cache. Nothing is
  written, uploaded or edited on the Echo; a model without a cached manifest shows no preview rather than a guess.
- A test reads the Echo's log once at start as the baseline and then every 2 seconds (`CALIBRATION_POLL_S`), never
  faster, until its deadline: it ends as `done` at the deadline, `stopped` when stopped, or `failed` with the
  Echo's error. One test runs per Echo at a time; a second start answers 409 until the first is stopped or ends.
- Only lines after the baseline are read, and if the log rotated mid-test only its newest 50 lines
  (`LOG_TAIL_LINES`) are looked at, so a test never scans the whole log. Detections from before the test are never
  counted; what it hears also joins the Echo's shared detection history (best effort).
- A test recommends a change only once it ran to its deadline: it heard the wake word (its sensitivity works),
  heard nothing (one level more sensitive, unless already at Most), or with no test, a long run of recent wake-ups
  as "possibly too sensitive" (Standard). Applying is always a separate step: the UI shows the recommendation with
  an Apply button, sends the choice only when clicked, and then confirms what stuck from the readback (or shows
  the error).
- The Echo must be reachable when Apply runs: nothing is saved for an Echo HomeHub is not logged in to. A bad
  sensitivity, model list or empty choice is refused before anything is written. A model missing from the Echo is
  installed by Apply (the calibration panel offers "Install missing models" for the wanted list).

## Plan: a custom "Hey Jarvis" model that hears children (capture + pipeline shipped, live training pending)

The setting above trades false accepts for children's recall. A model trained with children's voices moves the
whole curve instead. On-device microWakeWord detection now runs on both the Echo satellites and the Android phone
(see [VOICE_PHONE.md](VOICE_PHONE.md)), so a better household model improves both. The recording/export plumbing
below has shipped, and the training pipeline ([`WAKE_WORD_TRAINING.md`](WAKE_WORD_TRAINING.md),
`services/wake_word/`) implements the prepare → train → evaluate → export → publish stages; the live training
run, honest evaluation on held-out real clips, and serving to satellites + phone are still pending real
recordings and quiet-window GPU time. Plan:

### 1. Positives (about 30,000 to 50,000 clips)

- **TTS on the alpaca audio-server** (`POST /api/tts`), in a quiet window:
  - Kokoro: every voice in the registry, blends of two (`af_x,am_y`), speeds 0.8 to 1.3, phrasings "Hey Jarvis",
    "Hey, Jarvis", "Hey Jarvis!", "Hay Jarvis", "Hey Jarvi".
  - Piper (`voice: "piper:<name>"`): every installed voice, `length_scale` 0.8 to 1.3, plus
    `piper-sample-generator`'s multi-speaker model with random speaker embeddings (what microWakeWord's official
    models use).
- **Child-like voices**: no Kokoro voice is a child (every male voice measures 88-166 Hz). Shift pitch up 4 to 8
  semitones and formants up 1.15x to 1.3x (vocal tract length scaling), separately and together, from the higher
  female and blended voices; the arcade's paper boy (`am_eric,af_kore` resampled 1.32x) is a working example. Keep
  a third of positives child-shifted.
- **Real recordings (capture shipped)**: the household wake-voice store
  (`services/gateway/wake_voice.py`, opt-in switch in Identity) already collects
  opted-in clips and voice turns from the satellites and the phone, exports them
  (`GET /api/wake-voice/export`), and keeps them on the household server only —
  never in git, never in a cloud service, never indexed or logged. Only admins
  and parents can list, play, download or delete them. A few dozen takes of each
  child saying it in different rooms, with the parents' consent, can be drawn
  from that store and used only for evaluation if possible, so the score is
  honest.
- **Augmentation** (microWakeWord's `Augmentation` / audiomentations): room impulse responses (far field, 1 to 5 m),
  household noise and music beds at SNR 0 to 20 dB, TV/radio speech underneath, gain -10 to +10 dB, the Echo's
  far-field front end where possible (record a handful of clips through an Echo's `micAsr` to check the spectrum).

### 2. Negatives

- microWakeWord's pre-generated negative features on Hugging Face (`kahrendt/microwakeword`: speech, dinner party,
  no speech, background), as the official models use.
- Household-specific hard negatives: TV and streaming audio (a few hours captured from the living-room TV's output,
  kept local), children's speech without the phrase, and near phrases ("Hey Charles", "Harvest", "Jars", "Hey
  Jordan", "Garvis") generated with the same TTS and shifts.

### 3. Training (microWakeWord recipe)

- `microwakeword` at a pinned commit, the `basic_training_notebook` recipe as a script: 40 mel features at 10 ms,
  MixedNet streaming model, SpecAugment, `negative_class_weight` raised for the TV negatives, best weights chosen
  first by false accepts per hour on the ambient set, then by recall. Quantise to int8 and export streaming
  `.tflite`. Check it loads in hassmic's interpreter (`tests/unit/mww_ref.py` in echo-dot-assist) before any Echo.
- **Where and when**: the RTX 4060 (8 GB) is shared with household voice, and llama-server holds about 6.5 GB.
  Train only in a quiet window (for example 01:00 to 06:00), with `PROXY_HOME_MODEL` paused so the proxy does not
  reload the chat model under it, the training container capped to the GPU memory left, and stopped at 06:00
  (checkpoint every 1,000 steps so a night can resume). No coding jobs on alpaca at the same time.

### 4. Evaluation

- **False accepts per hour**: run the streaming model over at least 24 hours of held-out ambient audio (DiPCo or
  the dinner-party set plus 10+ hours of the household's own TV audio) with the Echo's exact rule (window mean over
  cutoff, 1 s hold after a detection), and plot false accepts per hour against the cutoff.
- **False rejects**: held-out TTS positives, held-out child-shifted positives, and the real child takes if any,
  each reported separately, at the cutoff that gives 0.5 false accepts per hour or less.
- Ship only if child recall beats `hey_jarvis` at Most sensitive with fewer false accepts; then a week on one Echo
  with the wake-up diagnostics before the others.

### 5. Serving it through HomeHub

The household model is one more model id (for example `hey_jarvis_home`): its `.json` manifest (with its own
published cutoff and window, from the evaluation) and `.tflite` placed in HomeHub's model cache (or a local model
URL beside `WAKE_MODELS_URL`, with its sha256), then added to the Echo's `echo_wake_models` option. HomeHub uploads
it like the official ones, the sensitivity levels apply to its published cutoff, and "Hey Jarvis" and "Alexa"
stay available as they are.

### Estimate

| Step | Effort | GPU time (RTX 4060) |
|---|---|---|
| Positive generation (Kokoro + Piper, ~40k clips) and shifts | 1 day | ~1 h (TTS) |
| Negatives (download, TV capture, near phrases) | 0.5 to 1 day | ~0.5 h (near-phrase TTS) |
| Augmentation and feature generation | 0.5 day | CPU only, ~2 to 3 h |
| Training (2 to 3 runs of ~20k to 40k steps) | 1 day | ~2 to 3 h per run, so 6 to 8 h over 2 or 3 nights |
| Evaluation (24 h+ ambient, plots) and hassmic interpreter check | 1 day | ~0.5 h |
| HomeHub serving, one-Echo trial, rollout | 0.5 day plus a week of observation | none |

Total: about 4 to 5 days of work and 8 to 10 GPU hours, spread over 3 or 4 quiet nights.

## Household wake models

Household wake word models are trained on family voices and are **LAN-only**: HomeHub serves them only to
private/loopback callers, and they are not reachable from outside the home network.

A household-trained microWakeWord v2 model (for example `hey_jarvis_family`) is a pair of files dropped into
HomeHub's data dir: `<data>/wake_models/<id>.json` and the `.tflite` the manifest names (usually `<id>.tflite`).
The folder is overridable with the `HUB_WAKE_MODELS_DIR` environment variable. Each file goes through the same
validation as the official models (model id, v2 manifest, `model` a plain filename in the same folder, TensorFlow
Lite header, size caps) and its sha256 is recorded like a download.

**Install from Jarvis OS (admin, no shell):** upload the pair with `POST /hub/wake_models/upload` (multipart form
fields `manifest` and `model`, optional `model_id`; the gateway proxies this at
`POST /api/homehub/wake-models/upload`). Delete with `DELETE /hub/wake_models/{id}` (gateway:
`DELETE /api/homehub/wake-models/{id}`). List available models with `GET /hub/wake_models` (gateway:
`GET /api/homehub/wake-models`).

**Choose per Echo:** add the model id to the Echo's `echo_wake_models` entry option (Devices > the Echo > Wake word
models). Local models show with a "Household" label. HomeHub installs and tunes them like the official models, and
the same per-Echo sensitivity presets apply.

**ESPHome satellites (LAN-only):** HomeHub serves local models at `/api/wake_models/{token}/{id}.json` (and the sibling
`.tflite`) to LAN callers only; the unguessable token is the credential (like `/api/tts_proxy/`). Get the satellite-ready
LAN manifest URL with `GET /hub/wake_models/{id}/satellite_url` (gateway:
`GET /api/homehub/wake-models/{id}/satellite-url`), then paste it into ESPHome:

```yaml
substitutions:
  wake_model_url: "http://HOMEHUB_LAN_IP:8123/api/wake_models/<TOKEN>/<id>.json"

micro_wake_word:
  id: mww
  models:
    - model: ${wake_model_url}
      probability_cutoff: 0.90
      sliding_window_size: 5
  on_wake_word_detected:
    - voice_assistant.start:
        wake_word: !lambda return wake_word;
```

Use the cutoff/window from the model's own evaluation; the sensitivity levels HomeHub applies to hassmic Echos do
not change ESPHome satellites.

## Interactive retraining session (voice satellite, guided)

Parents/admins can collect real "Hey Jarvis" takes from a household voice satellite without using the browser
recorder. The flow is driven by HomeHub's voice pipeline (the only component that hears the raw satellite
utterance) and the clips are stored through the existing wake-voice store.

### How it works

1. Open **Settings > Voice > Wake word recordings** and use the **Retrain with a voice satellite** panel.
2. Pick the person and an eligible satellite. The panel shows why a satellite is not ready (offline, voice pipeline
   off, firmware missing `start conversation`, pipeline not configured, or already running a conversation/session).
3. Confirm the local-only consent note, then start the session. Only do this with the person named in the picker.
4. The satellite speaks a short prompt for each take and then listens. Say "Hey Jarvis" the way the prompt asks
   (normal, quiet, excited, far away, natural). The session captures ~10 takes (2 per style) by default.
5. After each take Jarvis speaks back: saved/count, or a short retry message if the take was too short or missed.
   Say **"stop"** / **"cancel"** / **"never mind"** to end the session early; takes already saved are kept.
6. When the session completes, the clips are ready for the next training run. Training/building the model is a
   separate step (the session never fabricates a model).

### What is captured (and what is not)

- The RAW utterance audio for each take is saved as a **positive** wake-word clip for the selected person/style in the
  normal wake-voice store (same layout/retention as the browser recorder), tagged with source `retrain`.
- The utterance is **never** routed to the LLM/chat and is **not** stored as a transcript. The session does not run
  normal voice commands.
- Session status shown to the UI contains counts/labels only (no audio, no transcript, no secrets).

### Safety / scope

- Start/status/cancel are parent/admin only (gateway enforced) and proxied to HomeHub over the internal stack path.
- HomeHub delivers the clip to the gateway over an internal-only endpoint (`X-Internal-Secret`); the gateway
  validates person/style and stores a real 16 kHz mono 16-bit WAV.
- State is scoped per satellite: one capturing session per satellite, and a session refuses to start while a
  conversation is already running on that satellite.
- Disconnects, timeouts, and errors fail the session cleanly and restore the satellite to normal voice mode; a
  cancelled/stopped session keeps the clips that were already saved.
- If no eligible satellite is available, use the browser recorder on the same page (the original flow is unchanged).
