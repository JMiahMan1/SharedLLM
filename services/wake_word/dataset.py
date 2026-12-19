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
from typing import Any

import yaml

log = logging.getLogger("wake_word.dataset")

# Constants from wake_voice.py
SAMPLE_RATE = 16000
POSITIVE_STYLES = ("normal", "quiet", "excited", "far", "natural")
PHONE_POSITIVE = "positive_phone"
NEGATIVE_SPEECH = "negative_speech"
HOUSEHOLD_STYLE = "household"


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
        # hey_jarvis/<person>/<style>/<timestamp>.wav -> positive
        # positive_phone/<person>-<timestamp>.wav -> positive
        # negative_household/<person>-<timestamp>.wav -> negative

        category = parts[0]
        sidecar_path = wav_path.with_suffix(".json")
        sidecar = {}
        if sidecar_path.exists():
            with contextlib.suppress(json.JSONDecodeError, OSError):
                sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))

        if category == "hey_jarvis" and len(parts) >= 4:
            # hey_jarvis/<person>/<style>/<filename>
            person = parts[1]
            style = parts[2]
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

    # Download/prepare microWakeWord negatives if requested
    mw_negatives: list[ClipInfo] = []
    if "microwakeword" in cfg.negative_sources and not cfg.dry_run:
        mw_negatives = _prepare_microwakeword_negatives(output_dir / "microwakeword_negatives")
        log.info("Prepared %d microWakeWord negative clips", len(mw_negatives))
        negatives.extend(mw_negatives)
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
    manifest = _build_manifest(cfg, clips, synthetic_clips, mw_negatives, splits, output_dir)
    manifest_path = output_dir / "manifest.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest.__dict__, sort_keys=False), encoding="utf-8")

    summary = {
        "total_clips": len(all_clips),
        "positives": len(positives),
        "negatives": len(negatives),
        "synthetic": len(synthetic_clips),
        "microwakeword_negatives": len(mw_negatives),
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


def _generate_synthetic_positives(cfg: DatasetConfig, output_dir: Path) -> list[ClipInfo]:
    """Generate synthetic positive clips using local TTS provider."""
    # This is a placeholder - real implementation would call TTS API
    # For now, return empty list in non-dry-run (would need actual TTS integration)
    if cfg.tts_provider == "mock":
        return _mock_synthetic_positives(cfg, output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    clips: list[ClipInfo] = []

    # Phrasings from WAKE_WORD.md

    # TODO: Implement actual TTS calls to kokoro/piper
    # For each voice, speed, phrasing:
    #   1. Generate TTS audio
    #   2. Apply pitch/formant shift for child-like voices
    #   3. Apply augmentation (RIR, noise, gain)
    #   4. Save as WAV + sidecar

    log.warning("Synthetic generation not fully implemented for provider %s", cfg.tts_provider)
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


def _prepare_microwakeword_negatives(output_dir: Path) -> list[ClipInfo]:
    """Download and prepare microWakeWord pre-generated negatives."""
    # TODO: Implement download from Hugging Face kahrendt/microwakeword
    # For now, return empty
    log.warning("microWakeWord negative download not implemented")
    return []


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

    splits: dict[str, list[ClipInfo]] = {"train": [], "val": [], "test": []}
    for key, group_clips in groups.items():
        if key in train_keys:
            splits["train"].extend(group_clips)
        elif key in val_keys:
            splits["val"].extend(group_clips)
        else:
            splits["test"].extend(group_clips)

    log.info("Split: train=%d, val=%d, test=%d (groups: %d/%d/%d)",
             len(splits["train"]), len(splits["val"]), len(splits["test"]),
             len(train_keys), len(val_keys), len(test_keys))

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


# TTS Provider Interface (for future implementation)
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


def get_tts_provider(provider: str, base_url: str) -> TTSProvider:
    """Factory for TTS providers."""
    if provider == "mock":
        return MockTTSProvider()
    # TODO: Implement KokoroProvider, PiperProvider
    raise NotImplementedError(f"TTS provider {provider} not implemented")
