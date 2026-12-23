"""Dataset preparation for wake word training.

Handles reading wake_voice export tar.gz, processing positive/negative clips,
generating synthetic positives via local TTS, applying augmentations, and
creating deterministic train/val/test splits by speaker/take/style.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import random
import shutil
import tarfile
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger("wake_word.dataset")

# Constants from wake_voice.py
SAMPLE_RATE = 16000
POSITIVE_STYLES = ("normal", "quiet", "excited", "far", "natural")
PHONE_POSITIVE = "positive_phone"
NEGATIVE_SPEECH = "negative_speech"
HOUSEHOLD_STYLE = "household"
NEAR_PHRASE_STYLE = "near_phrase"
SYNTHETIC_CHILD_STYLE = "synthetic_child"
SYNTHETIC_ADULT_STYLE = "synthetic_adult"

# Positive phrasings from docs/WAKE_WORD.md ("Hey Jarvis" and the mishearings worth training).
POSITIVE_PHRASINGS = ("Hey Jarvis", "Hey, Jarvis", "Hey Jarvis!", "Hay Jarvis", "Hey Jarvi")
# Near phrases (docs/WAKE_WORD.md): sound like the wake word but must never trigger it.
NEAR_PHRASES = ("Hey Charles", "Harvest", "Jars", "Hey Jordan", "Garvis")
# TTS speeds from docs/WAKE_WORD.md (0.8 to 1.3).
SPEED_CHOICES = (0.8, 0.9, 1.0, 1.1, 1.2, 1.3)
# Child-like shift ranges from docs/WAKE_WORD.md: pitch +4..8 semitones, formants 1.15x..1.3x.
CHILD_PITCH_RANGE = (4.0, 8.0)
CHILD_FORMANT_RANGE = (1.15, 1.3)

# Pre-generated negative feature sets on Hugging Face (kahrendt/microwakeword), as the
# official models use. Each zip extracts to a feature dir with training/validation/
# testing/validation_ambient/testing_ambient mmap folders.
MICROWAKEWORD_DATASET_URL = "https://huggingface.co/datasets/kahrendt/microwakeword/resolve/main"
MICROWAKEWORD_SETS = (
    "speech",
    "speech_background",
    "no_speech",
    "no_speech_background",
    "dinner_party",
    "dinner_party_background",
    "dinner_party_eval",
)


@dataclass
class ClipInfo:
    """Information about a single audio clip."""
    path: Path
    person: str
    label: str  # "positive" or "negative"
    style: str
    filename: str
    created_at: str
    seconds: float
    sidecar: dict[str, Any] = field(default_factory=dict)


@dataclass
class DatasetConfig:
    """Configuration for dataset preparation."""
    export_path: str
    output_dir: str
    include_synthetic: bool = False
    tts_provider: str = "mock"  # "kokoro", "piper", "mock"
    tts_base_url: str = "http://localhost:8880"
    synthetic_count: int = 10000
    child_pitch_semitones: float = 6.0
    child_formant_factor: float = 1.2
    augmentation: bool = False
    negative_sources: list[str] = field(default_factory=lambda: ["microwakeword", "household"])
    # Generate near-phrase negatives ("Hey Charles", "Harvest", ...) with the same TTS and shifts.
    near_phrase_negatives: bool = True
    # Voices (Kokoro voice ids or blends like "af_bella,am_fenrir", Piper "piper:<name>") used for
    # synthetic clips. Required for real TTS generation; empty means the caller must set it.
    tts_voices: list[str] = field(default_factory=list)
    # Which pre-generated kahrendt/microwakeword feature sets to download (empty list = none).
    mw_negative_sets: list[str] = field(default_factory=lambda: list(MICROWAKEWORD_SETS))
    # Refuse to download more than this many bytes of negative features (safety cap).
    max_download_bytes: int = 8 * 1024 * 1024 * 1024
    train_split: float = 0.7
    val_split: float = 0.15
    test_split: float = 0.15
    seed: int = 42
    dry_run: bool = False

    def __post_init__(self):
        total = self.train_split + self.val_split + self.test_split
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Splits must sum to 1.0, got {total}")


@dataclass
class DatasetManifest:
    """Manifest describing the prepared dataset."""
    format: str = "jarvis-wake-dataset"
    version: int = 1
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    config: dict[str, Any] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    splits: dict[str, list[str]] = field(default_factory=dict)  # split -> list of clip hashes
    clip_index: list[dict[str, Any]] = field(default_factory=list)  # all clips with metadata
    hashes: dict[str, str] = field(default_factory=dict)  # clip_hash -> sha256


@dataclass
class PrepareResult:
    """Result of dataset preparation."""
    output_dir: str
    manifest_path: str
    summary: dict[str, Any]
    manifest: DatasetManifest

    def model_dump(self) -> dict[str, Any]:
        import dataclasses
        return dataclasses.asdict(self)


def load_export(export_path: str, cache_dir: Path | None = None) -> list[ClipInfo]:
    """Load clips from wake_voice export tar.gz or directory.

    If cache_dir is provided and export is a tar.gz, extracts there (persistent).
    Otherwise uses a temporary directory (files will be copied by caller).
    """
    path = Path(export_path)
    clips: list[ClipInfo] = []

    if path.is_file() and path.suffix == ".gz":
        # tar.gz export
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)
            extract_dir = cache_dir / "export_extract"
            if extract_dir.exists():
                shutil.rmtree(extract_dir)
            with tarfile.open(path, "r:gz") as tar:
                tar.extractall(extract_dir)
            clips = _scan_export_dir(extract_dir)
        else:
            with tempfile.TemporaryDirectory() as tmpdir:
                with tarfile.open(path, "r:gz") as tar:
                    tar.extractall(tmpdir)
                clips = _scan_export_dir(Path(tmpdir))
    elif path.is_dir():
        clips = _scan_export_dir(path)
    else:
        raise ValueError(f"Export path not found or not a tar.gz/directory: {export_path}")

    log.info("Loaded %d clips from export", len(clips))
    return clips


def _scan_export_dir(root: Path) -> list[ClipInfo]:
    """Scan extracted export directory for clips."""
    clips: list[ClipInfo] = []

    for wav_path in root.rglob("*.wav"):
        # Expected layout: <category>/<person>/<style>/<filename>.wav
        # or: <category>/<filename>.wav (for phone/household)
        rel = wav_path.relative_to(root)
        parts = rel.parts

        if len(parts) < 2:
            continue

        # Parse based on export layout from wake_voice.py _export_member
        # hey_jarvis/<person>/<style>/<timestamp>.wav or hey_jarvis/<person>/<timestamp>.wav
        #   (style then comes from the sidecar; negative_speech is never positive)
        # positive_phone/<person>-<timestamp>.wav -> positive
        # negative_household/<person>-<timestamp>.wav -> negative

        category = parts[0]
        sidecar_path = wav_path.with_suffix(".json")
        sidecar = {}
        if sidecar_path.exists():
            with contextlib.suppress(json.JSONDecodeError, OSError):
                sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))

        if category == "hey_jarvis" and len(parts) >= 3:
            # hey_jarvis/<person>[/<style>]/<filename>; style falls back to the sidecar.
            person = parts[1]
            style = parts[2] if len(parts) >= 4 else str(sidecar.get("style", "unknown"))
            # negative_speech style is never positive (post-wake commands)
            label = "negative" if style == NEGATIVE_SPEECH else "positive"
        elif category == "positive_phone" and len(parts) >= 2:
            # positive_phone/<person>-<filename>
            filename = parts[1]
            person = filename.split("-")[0] if "-" in filename else "unknown"
            style = PHONE_POSITIVE
            label = "positive"
        elif category == "negative_household" and len(parts) >= 2:
            # negative_household/<person>-<filename>
            filename = parts[1]
            person = filename.split("-")[0] if "-" in filename else "household"
            style = HOUSEHOLD_STYLE
            label = "negative"
        else:
            # Fallback: try to infer from sidecar
            label = sidecar.get("label", "unknown")
            style = sidecar.get("style", "unknown")
            person = sidecar.get("person", "unknown")

        created_at = sidecar.get("created_at", datetime.fromtimestamp(wav_path.stat().st_mtime, UTC).isoformat())
        seconds = sidecar.get("seconds", 0.0)

        clips.append(ClipInfo(
            path=wav_path,
            person=person,
            label=label,
            style=style,
            filename=wav_path.name,
            created_at=created_at,
            seconds=seconds,
            sidecar=sidecar,
        ))

    return clips


def prepare_dataset(cfg: DatasetConfig) -> PrepareResult:
    """Prepare dataset from wake_voice export."""
    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Load export (extract to persistent cache dir if tar.gz)
    cache_dir = output_dir / "_export_cache"
    clips = load_export(cfg.export_path, cache_dir=cache_dir)

    # Separate positives and negatives
    positives = [c for c in clips if c.label == "positive"]
    negatives = [c for c in clips if c.label == "negative"]

    # Handle negative_speech: never treat as positive (already labeled negative by _scan_export_dir)
    negative_speech = [c for c in clips if c.style == NEGATIVE_SPEECH]
    if negative_speech:
        log.info("Found %d negative_speech clips (post-wake commands), already labeled as negatives", len(negative_speech))
        # They're already in negatives since label="negative", no need to extend

    # Validate we have data
    if not positives:
        raise ValueError("No positive clips found in export")
    if not negatives:
        log.warning("No negative clips found; training may not work well")

    # Generate synthetic positives if requested
    synthetic_clips: list[ClipInfo] = []
    if cfg.include_synthetic and not cfg.dry_run:
        synthetic_clips = _generate_synthetic_positives(cfg, output_dir / "synthetic")
        log.info("Generated %d synthetic positive clips", len(synthetic_clips))
        positives.extend(synthetic_clips)
    elif cfg.include_synthetic and cfg.dry_run:
        # Mock synthetic clips for dry run
        synthetic_clips = _mock_synthetic_positives(cfg, output_dir / "synthetic")
        positives.extend(synthetic_clips)

    # Near-phrase negatives ("Hey Charles", "Harvest", ...) with the same TTS and shifts
    near_phrase_clips: list[ClipInfo] = []
    if "household" in cfg.negative_sources and cfg.near_phrase_negatives and not cfg.dry_run:
        if cfg.tts_provider == "mock":
            near_phrase_clips = _mock_near_phrase_negatives(cfg, output_dir / "near_phrases")
        else:
            near_phrase_clips = _generate_near_phrase_negatives(cfg, output_dir / "near_phrases")
        log.info("Generated %d near-phrase negative clips", len(near_phrase_clips))
        negatives.extend(near_phrase_clips)

    # Download/prepare microWakeWord negatives if requested
    mw_negatives: list[ClipInfo] = []
    mw_feature_sets: dict[str, str] = {}
    if "microwakeword" in cfg.negative_sources and not cfg.dry_run:
        mw_feature_sets = _prepare_microwakeword_negatives(
            output_dir / "microwakeword_negatives", sets=cfg.mw_negative_sets, max_bytes=cfg.max_download_bytes)
        log.info("Prepared %d microWakeWord negative feature sets", len(mw_feature_sets))
    elif "microwakeword" in cfg.negative_sources and cfg.dry_run:
        mw_negatives = _mock_microwakeword_negatives(output_dir / "microwakeword_negatives")
        negatives.extend(mw_negatives)

    # Deterministic split by (person, style, take)
    all_clips = positives + negatives
    splits = _split_deterministic(all_clips, cfg.train_split, cfg.val_split, cfg.test_split, cfg.seed)

    # Write splits
    for split_name, split_clips in splits.items():
        split_dir = output_dir / split_name
        split_dir.mkdir(parents=True, exist_ok=True)
        _write_split(split_dir, split_clips)

    # Build manifest
    manifest = _build_manifest(cfg, all_clips, synthetic_clips, mw_negatives, splits, output_dir)
    manifest.counts["microwakeword_feature_sets"] = len(mw_feature_sets)
    manifest_path = output_dir / "manifest.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest.__dict__, sort_keys=False), encoding="utf-8")

    summary = {
        "total_clips": len(all_clips),
        "positives": len(positives),
        "negatives": len(negatives),
        "synthetic": len(synthetic_clips),
        "near_phrase_negatives": len(near_phrase_clips),
        "microwakeword_negatives": len(mw_negatives),
        "microwakeword_feature_sets": dict(sorted(mw_feature_sets.items())),
        "splits": {k: len(v) for k, v in splits.items()},
        "positive_styles": _count_styles(positives),
        "negative_styles": _count_styles(negatives),
        "persons": sorted(set(c.person for c in all_clips)),
    }

    return PrepareResult(
        output_dir=str(output_dir),
        manifest_path=str(manifest_path),
        summary=summary,
        manifest=manifest,
    )


def _synthetic_plan(voices: list[str], rng: random.Random) -> list[tuple[str, str, float]]:
    """The (phrasing, voice, speed) combinations to speak, in generation order.

    Deterministic given the seeded rng so reruns speak the same plan.
    """
    plan: list[tuple[str, str, float]] = []
    for voice in voices:
        for phrase in POSITIVE_PHRASINGS:
            for speed in SPEED_CHOICES:
                plan.append((phrase, voice, speed))
    rng.shuffle(plan)
    return plan


def _generate_synthetic_positives(cfg: DatasetConfig, output_dir: Path) -> list[ClipInfo]:
    """Generate synthetic positive clips using the configured TTS provider.

    Every third clip is child-shifted (pitch up 4..8 semitones, formants 1.15x..1.3x,
    docs/WAKE_WORD.md), chosen deterministically from the seed.
    """
    if cfg.tts_provider == "mock":
        return _mock_synthetic_positives(cfg, output_dir)
    if not cfg.tts_voices:
        raise ValueError(
            "No TTS voices configured: set tts_voices (Kokoro voice ids or blends like "
            "'af_bella,am_fenrir', Piper 'piper:<name>') so synthetic clips can be generated")

    provider = get_tts_provider(cfg.tts_provider, cfg.tts_base_url)
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(cfg.seed)
    plan = _synthetic_plan(cfg.tts_voices, rng)

    clips: list[ClipInfo] = []
    for i in range(min(cfg.synthetic_count, len(plan))):
        phrase, voice, speed = plan[i]
        child = i % 3 == 0  # keep a third of the positives child-shifted
        pitch = rng.uniform(*CHILD_PITCH_RANGE) if child else 0.0
        formant = rng.uniform(*CHILD_FORMANT_RANGE) if child else 1.0
        filename = f"synthetic_{i:06d}.wav"
        wav_path = output_dir / filename
        samples = _render_tts_clip(provider, phrase, voice, speed, pitch, formant)
        _write_pcm16_wav(wav_path, samples)

        style = SYNTHETIC_CHILD_STYLE if child else SYNTHETIC_ADULT_STYLE
        sidecar = {
            "person": "synthetic",
            "label": "positive",
            "style": style,
            "room": "synthetic",
            "device": "tts",
            "source": "synthetic",
            "text": phrase,
            "voice": voice,
            "speed": speed,
            "created_at": datetime.now(UTC).isoformat(),
            "seconds": round(len(samples) / SAMPLE_RATE, 3),
            "synthetic": True,
            "pitch_shift": round(pitch, 3),
            "formant_factor": round(formant, 3),
        }
        (output_dir / f"{filename}.json").write_text(
            json.dumps(sidecar, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        clips.append(ClipInfo(
            path=wav_path,
            person="synthetic",
            label="positive",
            style=style,
            filename=filename,
            created_at=str(sidecar["created_at"]),
            seconds=float(sidecar["seconds"]),
            sidecar=sidecar,
        ))
    return clips


def _mock_synthetic_positives(cfg: DatasetConfig, output_dir: Path) -> list[ClipInfo]:
    """Create mock synthetic clips for dry-run/testing."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clips: list[ClipInfo] = []

    # Create minimal valid WAV files (just headers + silence)
    for i in range(min(cfg.synthetic_count, 100)):  # Limit for testing
        filename = f"synthetic_{i:06d}.wav"
        wav_path = output_dir / filename
        _write_silence_wav(wav_path, duration=2.0)

        sidecar = {
            "person": "synthetic",
            "label": "positive",
            "style": "synthetic_child" if i % 3 == 0 else "synthetic_adult",
            "room": "synthetic",
            "device": "tts",
            "source": "synthetic",
            "created_at": datetime.now(UTC).isoformat(),
            "seconds": 2.0,
            "synthetic": True,
            "pitch_shift": cfg.child_pitch_semitones if i % 3 == 0 else 0,
            "formant_factor": cfg.child_formant_factor if i % 3 == 0 else 1.0,
        }
        sidecar_path = output_dir / f"{filename}.json"
        sidecar_path.write_text(json.dumps(sidecar, ensure_ascii=False, sort_keys=True), encoding="utf-8")

        clips.append(ClipInfo(
            path=wav_path,
            person="synthetic",
            label="positive",
            style=str(sidecar["style"]),
            filename=filename,
            created_at=str(sidecar["created_at"]),
            seconds=2.0,
            sidecar=sidecar,
        ))

    return clips


def _prepare_microwakeword_negatives(
    output_dir: Path,
    sets: list[str] | None = None,
    max_bytes: int = 8 * 1024 * 1024 * 1024,
) -> dict[str, str]:
    """Download and unpack microWakeWord's pre-generated negative feature sets.

    The kahrendt/microwakeword zips hold spectrogram features (mmap format), not audio:
    each set extracts to a feature dir with training/validation/testing/
    validation_ambient/testing_ambient subfolders and is consumed directly by the
    microWakeWord training config (see train.py). Returns ``{set_name: features_dir}``.
    """
    import urllib.error
    import urllib.request
    import zipfile

    wanted = list(sets) if sets else list(MICROWAKEWORD_SETS)
    output_dir.mkdir(parents=True, exist_ok=True)
    prepared: dict[str, str] = {}

    for name in wanted:
        if name not in MICROWAKEWORD_SETS:
            raise ValueError(
                f"Unknown microWakeWord feature set '{name}'; known sets: {', '.join(MICROWAKEWORD_SETS)}")
        feature_dir = output_dir / name
        marker = feature_dir / "_provenance.json"
        if (feature_dir / "training").is_dir():
            prepared[name] = str(feature_dir)
            continue

        url = f"{MICROWAKEWORD_DATASET_URL}/{name}.zip"
        zip_path = output_dir / f"{name}.zip"
        log.info("Downloading %s (this can take a while)", url)
        total = 0
        try:
            with urllib.request.urlopen(url, timeout=120) as resp, open(zip_path, "wb") as fh:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(
                            f"microWakeWord feature set {name} exceeds the {max_bytes} byte download cap")
                    fh.write(chunk)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            zip_path.unlink(missing_ok=True)
            raise RuntimeError(f"Could not download {url}: {exc or type(exc).__name__}") from exc

        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(output_dir)
        zip_path.unlink()
        # Some zips extract into their own top folder; find the dir that holds the splits.
        if not (feature_dir / "training").is_dir():
            candidates = [d for d in output_dir.iterdir()
                          if d.is_dir() and d != output_dir and (d / "training").is_dir()
                          and name in d.name]
            if len(candidates) == 1:
                candidate = candidates[0]
                if feature_dir.exists():
                    shutil.rmtree(feature_dir)
                candidate.rename(feature_dir)
        if not (feature_dir / "training").is_dir():
            raise RuntimeError(f"Feature set {name} did not unpack to a training/ features folder")

        provenance = {
            "set": name,
            "url": url,
            "bytes": total,
            "downloaded_at": datetime.now(UTC).isoformat(),
            "source": "kahrendt/microwakeword (cc-by-nc-4.0)",
        }
        marker.write_text(json.dumps(provenance, indent=2), encoding="utf-8")
        prepared[name] = str(feature_dir)

    return prepared


def _mock_microwakeword_negatives(output_dir: Path) -> list[ClipInfo]:
    """Create mock negative clips for dry-run/testing."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clips: list[ClipInfo] = []

    for i in range(500):  # Mock 500 negative clips
        filename = f"mw_neg_{i:06d}.wav"
        wav_path = output_dir / filename
        _write_silence_wav(wav_path, duration=2.0)

        sidecar = {
            "person": "microwakeword",
            "label": "negative",
            "style": "ambient",
            "room": "synthetic",
            "device": "synthetic",
            "source": "microwakeword",
            "created_at": datetime.now(UTC).isoformat(),
            "seconds": 2.0,
        }
        sidecar_path = output_dir / f"{filename}.json"
        sidecar_path.write_text(json.dumps(sidecar, ensure_ascii=False, sort_keys=True), encoding="utf-8")

        clips.append(ClipInfo(
            path=wav_path,
            person="microwakeword",
            label="negative",
            style="ambient",
            filename=filename,
            created_at=str(sidecar["created_at"]),
            seconds=2.0,
            sidecar=sidecar,
        ))

    return clips


def _mock_near_phrase_negatives(cfg: DatasetConfig, output_dir: Path) -> list[ClipInfo]:
    """Create mock near-phrase negative clips (dry-run / mock provider)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clips: list[ClipInfo] = []
    for i, phrase in enumerate(NEAR_PHRASES):
        for j, speed in enumerate(SPEED_CHOICES[:3]):
            filename = f"near_{i:02d}_{j}.wav"
            wav_path = output_dir / filename
            _write_silence_wav(wav_path, duration=2.0)
            child = (i + j) % 3 == 0
            sidecar = {
                "person": "synthetic_near",
                "label": "negative",
                "style": NEAR_PHRASE_STYLE,
                "room": "synthetic",
                "device": "tts",
                "source": "synthetic",
                "text": phrase,
                "speed": speed,
                "created_at": datetime.now(UTC).isoformat(),
                "seconds": 2.0,
                "synthetic": True,
                "pitch_shift": cfg.child_pitch_semitones if child else 0,
                "formant_factor": cfg.child_formant_factor if child else 1.0,
            }
            (output_dir / f"{filename}.json").write_text(
                json.dumps(sidecar, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            clips.append(ClipInfo(
                path=wav_path,
                person="synthetic_near",
                label="negative",
                style=NEAR_PHRASE_STYLE,
                filename=filename,
                created_at=str(sidecar["created_at"]),
                seconds=2.0,
                sidecar=sidecar,
            ))
    return clips


def _generate_near_phrase_negatives(cfg: DatasetConfig, output_dir: Path) -> list[ClipInfo]:
    """Generate near-phrase negatives with the same TTS voices and child shifts as positives.

    Near phrases sound like the wake word ("Hey Charles", "Harvis", ...) and must never
    trigger it, so they get the identical TTS + shift treatment the positives get.
    """
    if not cfg.tts_voices:
        raise ValueError(
            "No TTS voices configured: set tts_voices so near-phrase negatives can be generated")

    provider = get_tts_provider(cfg.tts_provider, cfg.tts_base_url)
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(cfg.seed + 1)

    clips: list[ClipInfo] = []
    i = 0
    for voice in cfg.tts_voices:
        for phrase in NEAR_PHRASES:
            for speed in SPEED_CHOICES:
                child = i % 3 == 0  # same shift treatment as the positives
                pitch = rng.uniform(*CHILD_PITCH_RANGE) if child else 0.0
                formant = rng.uniform(*CHILD_FORMANT_RANGE) if child else 1.0
                filename = f"near_{i:06d}.wav"
                wav_path = output_dir / filename
                samples = _render_tts_clip(provider, phrase, voice, speed, pitch, formant)
                _write_pcm16_wav(wav_path, samples)

                sidecar = {
                    "person": "synthetic_near",
                    "label": "negative",
                    "style": NEAR_PHRASE_STYLE,
                    "room": "synthetic",
                    "device": "tts",
                    "source": "synthetic",
                    "text": phrase,
                    "voice": voice,
                    "speed": speed,
                    "created_at": datetime.now(UTC).isoformat(),
                    "seconds": round(len(samples) / SAMPLE_RATE, 3),
                    "synthetic": True,
                    "pitch_shift": round(pitch, 3),
                    "formant_factor": round(formant, 3),
                }
                (output_dir / f"{filename}.json").write_text(
                    json.dumps(sidecar, ensure_ascii=False, sort_keys=True), encoding="utf-8")
                clips.append(ClipInfo(
                    path=wav_path,
                    person="synthetic_near",
                    label="negative",
                    style=NEAR_PHRASE_STYLE,
                    filename=filename,
                    created_at=str(sidecar["created_at"]),
                    seconds=float(sidecar["seconds"]),
                    sidecar=sidecar,
                ))
                i += 1
    return clips


def _split_deterministic(
    clips: list[ClipInfo],
    train_ratio: float,
    val_ratio: float,
    test_ratio: float,
    seed: int,
) -> dict[str, list[ClipInfo]]:
    """Split clips deterministically by (person, style, take_group).

    Ensures no leakage: clips from same person+style+recording_session go to same split.
    """
    # Group by person+style+session (approximate by date prefix of created_at)
    groups: dict[str, list[ClipInfo]] = {}
    for clip in clips:
        # Use person+style+date as grouping key
        date_prefix = clip.created_at[:10]  # YYYY-MM-DD
        key = f"{clip.person}|{clip.style}|{date_prefix}"
        groups.setdefault(key, []).append(clip)

    group_keys = list(groups.keys())
    rng = random.Random(seed)
    rng.shuffle(group_keys)

    n = len(group_keys)
    n_train = int(n * train_ratio)
    n_val = int(n * val_ratio)

    train_keys = set(group_keys[:n_train])
    val_keys = set(group_keys[n_train:n_train + n_val])
    test_keys = set(group_keys[n_train + n_val:])

    # Map each group to its split, then re-balance so every split carries at
    # least one positive and one negative clip when the dataset has enough
    # groups to spare (whole groups move, so no person+style+date leaks across
    # splits). Whole-group moves are deterministic (shuffled group order).
    split_group_map: dict[str, str] = {}
    for key in train_keys:
        split_group_map[key] = "train"
    for key in val_keys:
        split_group_map[key] = "val"
    for key in test_keys:
        split_group_map[key] = "test"

    # Guarantee every split holds at least one group when the dataset has
    # enough groups: move the smallest group out of the largest split,
    # deterministically, so no split is left empty.
    if len(split_group_map) >= 3:
        for split_name in ("train", "val", "test"):
            if any(v == split_name for v in split_group_map.values()):
                continue
            counts = {s: sum(1 for v in split_group_map.values() if v == s) for s in ("train", "val", "test")}
            source_split = max(counts, key=lambda s: counts[s])
            if source_split == split_name:
                continue
            source_keys_list = sorted(
                [k for k, v in split_group_map.items() if v == source_split],
                key=lambda k: len(groups[k]),
            )
            if source_keys_list:
                split_group_map[source_keys_list[0]] = split_name
                log.info("Forced %s -> %s: no-group split rebalance", source_split, split_name)

    def _split_has_label(split_name: str, label: str) -> bool:
        return any(
            c.label == label
            for key, clips in groups.items()
            if split_group_map[key] == split_name
            for c in clips
        )

    for split_name in ("train", "val", "test"):
        for label, required in (("positive", True), ("negative", False)):
            if _split_has_label(split_name, label):
                continue
            # Pick the smallest group containing the needed label, from a
            # source that can afford to give it up (every split requires
            # at least one positive clip; whole groups move so no
            # person+style+date leaks across splits).
            candidates = []
            for key in group_keys:
                if split_group_map[key] == split_name:
                    continue
                group_clips = groups[key]
                if not any(c.label == label for c in group_clips):
                    continue
                source = split_group_map[key]
                source_keeps_positive = any(
                    c.label == "positive"
                    for other_key, other_clips in groups.items()
                    if other_key != key and split_group_map[other_key] == source
                    for c in other_clips
                )
                if not source_keeps_positive:
                    continue
                if label != "positive":
                    source_keeps_label = any(
                        c.label == label
                        for other_key, other_clips in groups.items()
                        if other_key != key and split_group_map[other_key] == source
                        for c in other_clips
                    )
                    if not source_keeps_label:
                        continue
                clips_to_move = sum(1 for c in group_clips if c.label == label)
                candidates.append((clips_to_move, key, source))
            if not candidates:
                if required:
                    log.warning("Split %s still has no positive clips; further splits may fail validation", split_name)
                continue
            candidates.sort(key=lambda c: (c[0], c[1]))
            clips_to_move, key, source = candidates[0]
            split_group_map[key] = split_name
            log.info("Rebalanced %s -> %s: moved group %s (%d %s clips)",
                     source, split_name, key, clips_to_move, label)

    splits: dict[str, list[ClipInfo]] = {"train": [], "val": [], "test": []}
    for key, group_clips in groups.items():
        splits[split_group_map[key]].extend(group_clips)

    group_counts = {"train": 0, "val": 0, "test": 0}
    for v in split_group_map.values():
        group_counts[v] += 1
    log.info("Split: train=%d, val=%d, test=%d (groups: %d/%d/%d)",
             len(splits["train"]), len(splits["val"]), len(splits["test"]),
             group_counts["train"], group_counts["val"], group_counts["test"])

    return splits


def _write_split(split_dir: Path, clips: list[ClipInfo]) -> None:
    """Write clips to split directory with manifest."""
    pos_dir = split_dir / "positive"
    neg_dir = split_dir / "negative"
    pos_dir.mkdir(parents=True, exist_ok=True)
    neg_dir.mkdir(parents=True, exist_ok=True)

    split_manifest: dict[str, Any] = {
        "clips": [],
        "counts": {"positive": 0, "negative": 0},
    }

    for clip in clips:
        target_dir = pos_dir if clip.label == "positive" else neg_dir
        # Copy WAV
        target_wav = target_dir / clip.filename
        shutil.copy2(clip.path, target_wav)
        # Copy sidecar
        sidecar_src = clip.path.with_suffix(".json")
        sidecar_dst = target_wav.with_suffix(".json")
        if sidecar_src.exists():
            shutil.copy2(sidecar_src, sidecar_dst)
        else:
            # Write minimal sidecar
            sidecar_dst.write_text(json.dumps(clip.sidecar, ensure_ascii=False, sort_keys=True), encoding="utf-8")

        split_manifest["clips"].append({
            "filename": clip.filename,
            "label": clip.label,
            "person": clip.person,
            "style": clip.style,
            "seconds": clip.seconds,
            "hash": _file_hash(target_wav),
        })
        split_manifest["counts"][clip.label] += 1

    (split_dir / "manifest.json").write_text(json.dumps(split_manifest, indent=2), encoding="utf-8")


def _build_manifest(
    cfg: DatasetConfig,
    all_clips: list[ClipInfo],
    synthetic_clips: list[ClipInfo],
    mw_negatives: list[ClipInfo],
    splits: dict[str, list[ClipInfo]],
    output_dir: Path,
) -> DatasetManifest:
    """Build dataset manifest with hashes and provenance."""
    clip_index = []
    hashes = {}

    for clip in all_clips:
        clip_hash = _file_hash(clip.path)
        hashes[clip_hash] = clip_hash  # In real use, this would be sha256 of file
        clip_index.append({
            "hash": clip_hash,
            "person": clip.person,
            "label": clip.label,
            "style": clip.style,
            "filename": clip.filename,
            "created_at": clip.created_at,
            "seconds": clip.seconds,
            "synthetic": clip.person == "synthetic",
            "source": clip.sidecar.get("source", "recorder"),
        })

    split_hashes = {}
    for split_name, split_clips in splits.items():
        split_hashes[split_name] = [_file_hash(c.path) for c in split_clips]

    return DatasetManifest(
        config={
            "export_path": cfg.export_path,
            "include_synthetic": cfg.include_synthetic,
            "tts_provider": cfg.tts_provider,
            "synthetic_count": cfg.synthetic_count,
            "child_pitch_semitones": cfg.child_pitch_semitones,
            "child_formant_factor": cfg.child_formant_factor,
            "augmentation": cfg.augmentation,
            "negative_sources": cfg.negative_sources,
            "train_split": cfg.train_split,
            "val_split": cfg.val_split,
            "test_split": cfg.test_split,
            "seed": cfg.seed,
            "dry_run": cfg.dry_run,
        },
        counts={
            "total": len(all_clips),
            "positive": len([c for c in all_clips if c.label == "positive"]),
            "negative": len([c for c in all_clips if c.label == "negative"]),
            "synthetic": len(synthetic_clips),
            "microwakeword_negatives": len(mw_negatives),
        },
        splits=split_hashes,
        clip_index=clip_index,
        hashes=hashes,
    )


def _count_styles(clips: list[ClipInfo]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for clip in clips:
        counts[clip.style] = counts.get(clip.style, 0) + 1
    return counts


def _file_hash(path: Path) -> str:
    """Compute SHA256 hash of file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_silence_wav(path: Path, duration: float = 1.0) -> None:
    """Write a minimal valid WAV file with silence."""
    import struct

    num_samples = int(SAMPLE_RATE * duration)
    pcm = b"\x00\x00" * num_samples  # 16-bit silence

    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<I", 16)
    header += struct.pack("<H", 1)  # PCM
    header += struct.pack("<H", 1)  # mono
    header += struct.pack("<I", SAMPLE_RATE)
    header += struct.pack("<I", SAMPLE_RATE * 2)  # byte rate
    header += struct.pack("<H", 2)  # block align
    header += struct.pack("<H", 16)  # bits per sample
    header += b"data" + struct.pack("<I", len(pcm))

    path.write_bytes(header + pcm)


# ---- audio helpers (stdlib wave + numpy; no soundfile/scipy in this environment) ----

def _read_wav_samples(path: Path) -> tuple[int, np.ndarray]:
    """Read a WAV file as float mono samples in [-1, 1] plus its sample rate."""
    import wave

    with wave.open(str(path), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    import numpy as np

    if width == 2:
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float64) / 32768.0
    elif width == 4:
        audio = np.frombuffer(frames, dtype=np.int32).astype(np.float64) / 2147483648.0
    elif width == 1:
        audio = (np.frombuffer(frames, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width {width} in {path}")
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return sample_rate, audio


def _write_pcm16_wav(path: Path, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    """Write float samples in [-1, 1] as a 16-bit PCM mono WAV."""
    import struct

    import numpy as np

    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16).tobytes()
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<I", 16)
    header += struct.pack("<H", 1)  # PCM
    header += struct.pack("<H", 1)  # mono
    header += struct.pack("<I", sample_rate)
    header += struct.pack("<I", sample_rate * 2)  # byte rate
    header += struct.pack("<H", 2)  # block align
    header += struct.pack("<H", 16)  # bits per sample
    header += b"data" + struct.pack("<I", len(pcm))
    path.write_bytes(header + pcm)


def _resample(samples: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
    """Linear-interpolation resampler (good enough for TTS output and pitch shifts)."""
    import numpy as np

    if from_rate == to_rate or len(samples) == 0:
        return np.asarray(samples, dtype=np.float64)
    n_out = round(len(samples) * to_rate / from_rate)
    if n_out == 0:
        return np.zeros(0)
    positions = np.arange(n_out) * (from_rate / to_rate)
    idx = np.floor(positions).astype(int)
    frac = positions - idx
    last = max(len(samples) - 1, 0)
    idx_clipped = np.clip(idx, 0, last)
    next_idx = np.clip(idx_clipped + 1, 0, last)
    return samples[idx_clipped] * (1.0 - frac) + samples[next_idx] * frac


def _pitch_shift_resample(samples: np.ndarray, semitones: float) -> np.ndarray:
    """Plain pitch shift by resampling (the accepted approach; duration scales too).

    The arcade's paper boy is a 1.32x resample, i.e. about +4.7 semitones.
    """
    factor = 2.0 ** (semitones / 12.0)
    n_out = max(round(len(samples) / factor), 1)
    import numpy as np

    if n_out == 0 or len(samples) == 0:
        return np.zeros(0)
    positions = np.arange(n_out) * factor
    idx = np.clip(np.floor(positions).astype(int), 0, len(samples) - 1)
    frac = positions - np.floor(positions)
    next_idx = np.clip(idx + 1, 0, len(samples) - 1)
    return samples[idx] * (1.0 - frac) + samples[next_idx] * frac


def _formant_shift(samples: np.ndarray, factor: float, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Vocal-tract-length scaling: warp the spectrum's formant peaks up by ``factor``.

    STFT frequency-axis warping (vocal tract length scaling shifts formants by a
    constant factor); numpy only, no scipy in this environment.
    """
    import numpy as np

    if factor == 1.0 or len(samples) == 0:
        return np.asarray(samples, dtype=np.float64)

    n_fft = 512
    hop = 256
    window = np.hanning(n_fft)
    n_frames = max((len(samples) - n_fft) // hop + 1, 1)
    padded = np.zeros(n_frames * hop + n_fft)
    padded[:len(samples)] = samples
    freqs = np.arange(n_fft // 2 + 1) * sample_rate / n_fft
    out = np.zeros_like(padded)
    window_energy = np.zeros_like(padded)
    for f in range(n_frames):
        frame = padded[f * hop:f * hop + n_fft] * window
        spectrum = np.fft.rfft(frame)
        magnitude = np.abs(spectrum)
        phase = spectrum / (magnitude + 1e-12)
        # Warp the magnitude: the feature at input bin j appears at output bin j*factor
        # (formant peaks move up by factor); keep the original phase.
        warped_magnitude = np.interp(freqs / factor, freqs, magnitude, left=0.0, right=0.0)
        frame_out = np.fft.irfft(warped_magnitude * phase, n=n_fft)
        out[f * hop:f * hop + n_fft] += frame_out * window
        window_energy[f * hop:f * hop + n_fft] += window ** 2
    nonzero = window_energy > 1e-9
    if nonzero.any():
        # Floor the divisor so the OLA edges (where the window sum is ~0) cannot explode.
        floor = max(float(window_energy.max()), 1e-6) * 1e-3
        safe = np.maximum(window_energy, floor)
        out[nonzero] /= safe[nonzero]
    return out[:len(samples)]


def _normalize_peak(samples: np.ndarray, peak: float = 0.9) -> np.ndarray:
    import numpy as np

    if len(samples) == 0:
        return samples
    current = np.max(np.abs(samples))
    if current < 1e-9:
        return samples
    return samples * (peak / current)


def _render_tts_clip(provider: TTSProvider, phrase: str, voice: str, speed: float,
                     pitch: float, formant: float) -> np.ndarray:
    """Speak one clip through the provider, resample to 16 kHz, apply child shifts.

    Runs the async provider on a fresh event loop (the pipeline is synchronous).
    """
    import asyncio
    import tempfile


    async def _run() -> bytes:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "tts.wav"
            await provider.generate(phrase, voice, speed, tmp)
            return tmp.read_bytes()

    raw = asyncio.run(_run())
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "tts.wav"
        tmp.write_bytes(raw)
        sample_rate, samples = _read_wav_samples(tmp)

    out = _resample(samples, sample_rate, SAMPLE_RATE)
    if pitch:
        out = _pitch_shift_resample(out, pitch)
    if formant != 1.0:
        out = _formant_shift(out, formant)
    return _normalize_peak(out)


# ---- TTS providers ----

class TTSProvider:
    """Abstract base for local TTS providers."""

    async def generate(self, text: str, voice: str, speed: float, output_path: Path) -> None:
        raise NotImplementedError

    async def get_voices(self) -> list[str]:
        raise NotImplementedError


class MockTTSProvider(TTSProvider):
    """Mock TTS provider for testing."""

    async def generate(self, text: str, voice: str, speed: float, output_path: Path) -> None:
        _write_silence_wav(output_path, duration=2.0)

    async def get_voices(self) -> list[str]:
        return ["mock_voice_1", "mock_voice_2"]


class AlpacaTTSProvider(TTSProvider):
    """TTS via alpaca's audio server: ``POST {base_url}/api/tts`` -> ``{"audio_b64": wav}``.

    ``voice`` is a Kokoro voice or blend ("af_bella,am_fenrir") or Piper "piper:<name>";
    ``speed`` maps to the server's length_scale. The reply WAV may be any sample rate
    (24 kHz from the GPU box); callers resample to 16 kHz.
    """

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def generate(self, text: str, voice: str, speed: float, output_path: Path) -> None:
        import base64

        import httpx

        body = {"text": text, "voice": voice, "normalize": False, "speed": speed}
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{self.base_url}/api/tts", json=body)
            data = resp.json() if resp.status_code == 200 else None
        audio_b64 = data.get("audio_b64") if isinstance(data, dict) else None
        if resp.status_code != 200 or not audio_b64:
            detail = data.get("error") if isinstance(data, dict) else resp.text
            raise RuntimeError(f"TTS server refused ({resp.status_code}): {detail}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(base64.b64decode(audio_b64))


class KokoroTTSProvider(AlpacaTTSProvider):
    """Kokoro voices and blends on alpaca's audio server."""


class PiperTTSProvider(AlpacaTTSProvider):
    """Piper voices (``piper:<name>``) on alpaca's audio server."""


def get_tts_provider(provider: str, base_url: str) -> TTSProvider:
    """Factory for TTS providers."""
    if provider == "mock":
        return MockTTSProvider()
    if provider == "kokoro":
        return KokoroTTSProvider(base_url)
    if provider == "piper":
        return PiperTTSProvider(base_url)
    raise NotImplementedError(f"TTS provider {provider} not implemented")
