"""Export module for wake word models.

Produces HomeHub-compatible model files (.json manifest + .tflite) with
validation against hassmic's manifest schema and TFLite compatibility checks.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("wake_word.export")


@dataclass
class ExportConfig:
    """Configuration for model export."""
    model_path: str
    output_dir: str
    model_id: str = "hey_jarvis_family"
    wake_word: str = "Hey Jarvis"
    cutoff: float = 0.97
    window: int = 5
    sample_rate: int = 16000
    validate_with_hassmic: bool = True
    hassmic_ref_path: str | None = None
    dry_run: bool = False


@dataclass
class ExportResult:
    """Result of model export."""
    export_dir: str
    manifest_path: str
    model_path: str
    model_hash: str
    manifest_hash: str
    validation_passed: bool
    validation_errors: list[str] = field(default_factory=list)

    def model_dump(self) -> dict[str, Any]:
        import dataclasses
        return dataclasses.asdict(self)


def export_model(cfg: ExportConfig) -> ExportResult:
    """Export model to HomeHub format."""
    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    model_path = Path(cfg.model_path)
    if not model_path.exists():
        raise ValueError(f"Model not found: {model_path}")

    # Validate TFLite
    if not _is_valid_tflite(model_path):
        raise ValueError(f"Invalid TFLite model: {model_path}")

    # Copy model to export dir
    export_model_path = output_dir / f"{cfg.model_id}.tflite"
    shutil.copy2(model_path, export_model_path)

    # Build manifest
    manifest = _build_manifest(cfg)
    manifest_path = output_dir / f"{cfg.model_id}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")

    # Validate manifest
    validation_errors = []
    if cfg.validate_with_hassmic:
        validation_errors = _validate_with_hassmic(manifest, cfg.hassmic_ref_path)

    validation_passed = len(validation_errors) == 0

    # Compute hashes
    model_hash = _file_hash(export_model_path)
    manifest_hash = _file_hash(manifest_path)

    # Write SHA256 files (like hassmic does)
    (output_dir / f"{cfg.model_id}.tflite.sha256").write_text(model_hash, encoding="utf-8")
    (output_dir / f"{cfg.model_id}.json.sha256").write_text(manifest_hash, encoding="utf-8")

    # Write export metadata
    metadata = {
        "format": "homehub-wake-model",
        "version": 2,
        "exported_at": datetime.now(UTC).isoformat(),
        "model_id": cfg.model_id,
        "source_model": str(model_path),
        "model_hash": model_hash,
        "manifest_hash": manifest_hash,
        "validation_passed": validation_passed,
        "validation_errors": validation_errors,
    }
    (output_dir / "export_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    log.info("Export complete: %s", output_dir)
    log.info("  Model: %s (%s)", export_model_path.name, model_hash[:16])
    log.info("  Manifest: %s (%s)", manifest_path.name, manifest_hash[:16])
    if validation_errors:
        log.warning("Validation errors: %s", validation_errors)

    return ExportResult(
        export_dir=str(output_dir),
        manifest_path=str(manifest_path),
        model_path=str(export_model_path),
        model_hash=model_hash,
        manifest_hash=manifest_hash,
        validation_passed=validation_passed,
        validation_errors=validation_errors,
    )


def _build_manifest(cfg: ExportConfig) -> dict[str, Any]:
    """Build ESPHome microWakeWord v2 manifest."""
    # Model filename in manifest should match the .tflite file
    model_filename = f"{cfg.model_id}.tflite"

    manifest = {
        "type": "micro",
        "wake_word": cfg.wake_word,
        "author": "Household Training Pipeline",
        "version": 2,
        "trained_languages": ["en"],
        "model": model_filename,
        "micro": {
            "probability_cutoff": round(cfg.cutoff, 2),
            "feature_step_size": 10,
            "sliding_window_size": cfg.window,
            "sample_rate": cfg.sample_rate,
            "window_size_ms": 30,
            "n_mels": 40,
            "n_fft": 512,
        },
        # HomeHub adds this section when serving to Echo
        "homehub": {
            "source": "household_training",
            "trained_at": datetime.now(UTC).isoformat(),
            "pipeline_version": "0.1.0",
        },
    }

    return manifest


def _validate_with_hassmic(manifest: dict[str, Any], hassmic_ref_path: str | None) -> list[str]:
    """Validate manifest against hassmic's validate_manifest function."""
    errors = []

    # Try to import hassmic's validate_manifest
    try:
        if hassmic_ref_path:
            # Load from specific path
            import importlib.util
            spec = importlib.util.spec_from_file_location("mww_ref", hassmic_ref_path)
            if spec and spec.loader:
                mww_ref = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mww_ref)
                validate_fn = getattr(mww_ref, "validate_manifest", None)
            else:
                validate_fn = None
        else:
            # Try importing from services.homehub.hassmic
            from services.homehub.hassmic import validate_manifest as validate_fn
    except ImportError:
        log.warning("Could not import hassmic validate_manifest, skipping validation")
        return ["hassmic validation not available"]

    if validate_fn:
        try:
            manifest_bytes = json.dumps(manifest, indent=2).encode()
            # Use a dummy model_id for validation
            validate_fn("hey_jarvis_family", manifest_bytes)
        except Exception as e:
            errors.append(str(e))

    return errors


def _is_valid_tflite(path: Path) -> bool:
    """Check if file is a valid TFLite model."""
    try:
        data = path.read_bytes()
        return len(data) > 8 and data[4:8] == b"TFL3"
    except OSError:
        return False


def _file_hash(path: Path) -> str:
    """Compute SHA256 hash of file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


# Standalone validation function for CI/testing
def validate_model_files(export_dir: str, model_id: str = "hey_jarvis_family") -> tuple[bool, list[str]]:
    """Validate exported model files match HomeHub/hassmic expectations."""
    export_path = Path(export_dir)
    errors = []

    manifest_path = export_path / f"{model_id}.json"
    model_path = export_path / f"{model_id}.tflite"

    if not manifest_path.exists():
        errors.append(f"Manifest not found: {manifest_path}")
        return False, errors

    if not model_path.exists():
        errors.append(f"Model not found: {model_path}")
        return False, errors

    # Check manifest
    try:
        manifest = json.loads(manifest_path.read_text())
    except json.JSONDecodeError as e:
        errors.append(f"Manifest not valid JSON: {e}")
        return False, errors

    # Required fields
    required_fields = ["type", "wake_word", "model", "micro"]
    for field_name in required_fields:
        if field_name not in manifest:
            errors.append(f"Manifest missing required field: {field_name}")

    if manifest.get("type") != "micro":
        errors.append(f"Manifest type must be 'micro', got {manifest.get('type')}")

    micro = manifest.get("micro", {})
    if "probability_cutoff" not in micro:
        errors.append("Manifest micro section missing probability_cutoff")
    elif not (0 < micro["probability_cutoff"] < 1):
        errors.append(f"probability_cutoff must be 0-1, got {micro['probability_cutoff']}")

    if micro.get("feature_step_size") != 10:
        errors.append(f"feature_step_size must be 10, got {micro.get('feature_step_size')}")

    window = micro.get("sliding_window_size", 5)
    if not isinstance(window, int) or not (1 <= window <= 20):
        errors.append(f"sliding_window_size must be 1-20, got {window}")

    # Model filename in manifest must match actual file
    manifest_model = manifest.get("model", "")
    if manifest_model != f"{model_id}.tflite":
        errors.append(f"Manifest model field '{manifest_model}' doesn't match expected '{model_id}.tflite'")

    # Check TFLite
    if not _is_valid_tflite(model_path):
        errors.append("Model file is not a valid TFLite (missing TFL3 identifier)")

    # Check size limits (from hassmic)
    MODEL_MAX_BYTES = 1 << 20  # 1 MiB
    MANIFEST_MAX_BYTES = 8192
    if model_path.stat().st_size > MODEL_MAX_BYTES:
        errors.append(f"Model exceeds {MODEL_MAX_BYTES} bytes")
    if manifest_path.stat().st_size > MANIFEST_MAX_BYTES:
        errors.append(f"Manifest exceeds {MANIFEST_MAX_BYTES} bytes")

    # Check SHA256 files exist
    for suffix in [".tflite.sha256", ".json.sha256"]:
        sha_path = export_path / f"{model_id}{suffix}"
        if not sha_path.exists():
            errors.append(f"Missing SHA256 file: {sha_path.name}")
        else:
            recorded = sha_path.read_text().strip()
            actual = _file_hash(model_path if suffix == ".tflite.sha256" else manifest_path)
            if recorded != actual:
                errors.append(f"SHA256 mismatch for {suffix}: recorded={recorded[:16]} actual={actual[:16]}")

    return len(errors) == 0, errors


# Quantization/export utilities (for future real implementation)
def quantize_to_int8(model_path: Path, output_path: Path, representative_data: Path | None = None) -> bool:
    """Quantize model to int8 using TensorFlow Lite converter."""
    # This would use TF Lite converter with representative dataset
    # For now, just copy
    log.warning("Int8 quantization not implemented, copying model")
    shutil.copy2(model_path, output_path)
    return True


def convert_to_streaming_tflite(model_path: Path, output_path: Path) -> bool:
    """Convert model to streaming TFLite format expected by hassmic."""
    # microWakeWord export script does this
    # For now, just copy
    log.warning("Streaming TFLite conversion not implemented, copying model")
    shutil.copy2(model_path, output_path)
    return True
