"""Training module for microWakeWord model.

Wraps the microWakeWord streaming training recipe with configurable
parameters, checkpoint/resume support, and a dry-run/mocked mode for CI.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("wake_word.train")


@dataclass
class TrainConfig:
    """Configuration for model training."""
    dataset_dir: str
    output_dir: str
    model_id: str = "hey_jarvis_family"
    steps: int = 20000
    batch_size: int = 64
    learning_rate: float = 0.001
    negative_class_weight: float = 10.0
    checkpoint_every: int = 1000
    max_wall_clock_hours: float = 5.0
    gpu_memory_limit_mb: int = 1024
    micro_wakeword_repo: str = "https://github.com/kahrendt/microWakeWord"
    micro_wakeword_commit: str = "v0.5.0"
    dry_run: bool = False
    resume_from: str | None = None
    seed: int = 42


@dataclass
class TrainingResult:
    """Result of model training."""
    output_dir: str
    best_checkpoint: str
    final_model: str | None
    steps_completed: int
    training_time_seconds: float
    config: dict[str, Any]
    metrics: dict[str, float] = field(default_factory=dict)
    checkpoints: list[str] = field(default_factory=list)

    def model_dump(self) -> dict[str, Any]:
        import dataclasses
        return dataclasses.asdict(self)


def train_model(cfg: TrainConfig) -> TrainingResult:
    """Train microWakeWord model."""
    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    dataset_dir = Path(cfg.dataset_dir)
    if not dataset_dir.exists():
        raise ValueError(f"Dataset directory not found: {dataset_dir}")

    # Validate dataset structure
    _validate_dataset(dataset_dir)

    start_time = time.time()

    result = _dry_run_training(cfg, output_dir, start_time) if cfg.dry_run else _run_training(cfg, output_dir, start_time)

    # Save training config
    config_path = output_dir / "train_config.json"
    config_path.write_text(json.dumps(cfg.__dict__, indent=2, default=str), encoding="utf-8")

    return result


def _validate_dataset(dataset_dir: Path) -> None:
    """Validate dataset has expected structure."""
    for split in ["train", "val", "test"]:
        split_dir = dataset_dir / split
        if not split_dir.exists():
            raise ValueError(f"Missing split directory: {split_dir}")

        manifest_path = split_dir / "manifest.json"
        if not manifest_path.exists():
            raise ValueError(f"Missing manifest: {manifest_path}")

        manifest = json.loads(manifest_path.read_text())
        if manifest["counts"]["positive"] == 0:
            raise ValueError(f"No positive clips in {split} split")
        if manifest["counts"]["negative"] == 0:
            log.warning("No negative clips in %s split", split)


def _dry_run_training(cfg: TrainConfig, output_dir: Path, start_time: float) -> TrainingResult:
    """Mock training for CI/dry-run - creates fake checkpoints and model."""
    log.info("DRY RUN: Simulating training for %d steps", cfg.steps)

    checkpoints_dir = output_dir / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)

    checkpoints = []
    # Simulate checkpoints
    for step in range(cfg.checkpoint_every, cfg.steps + 1, cfg.checkpoint_every):
        ckpt_path = checkpoints_dir / f"model_step_{step}.tflite"
        _write_mock_tflite(ckpt_path)
        checkpoints.append(str(ckpt_path))
        log.info("DRY RUN: Created mock checkpoint at step %d", step)

        # Simulate time passing
        if step % 5000 == 0:
            time.sleep(0.01)

    # Final model
    final_model = output_dir / f"{cfg.model_id}.tflite"
    _write_mock_tflite(final_model)

    # Best checkpoint (mock: last one)
    best_checkpoint = checkpoints[-1] if checkpoints else str(final_model)

    # Mock metrics
    metrics = {
        "train_loss": 0.1234,
        "val_loss": 0.2345,
        "val_accuracy": 0.9876,
        "val_false_accept_rate": 0.0012,
    }

    training_time = time.time() - start_time

    return TrainingResult(
        output_dir=str(output_dir),
        best_checkpoint=best_checkpoint,
        final_model=str(final_model),
        steps_completed=cfg.steps,
        training_time_seconds=training_time,
        config=cfg.__dict__,
        metrics=metrics,
        checkpoints=checkpoints,
    )


def _run_training(cfg: TrainConfig, output_dir: Path, start_time: float) -> TrainingResult:
    """Run actual microWakeWord training."""
    # Check for GPU
    gpu_available = _check_gpu()
    if not gpu_available:
        raise RuntimeError("GPU not available for training")

    # Set GPU memory limit
    if cfg.gpu_memory_limit_mb > 0:
        os.environ["TF_GPU_MEMORY_LIMIT"] = str(cfg.gpu_memory_limit_mb)

    # Clone microWakeWord if needed
    mw_dir = _ensure_microwakeword(cfg)

    # Prepare training data in microWakeWord format
    data_dir = _prepare_microwakeword_data(cfg.dataset_dir, output_dir / "mw_data")

    # Run training script
    checkpoints_dir = output_dir / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)

    training_script = mw_dir / "training" / "basic_training_notebook.py"
    if not training_script.exists():
        # Try alternative locations
        training_script = mw_dir / "basic_training_notebook.py"
    if not training_script.exists():
        raise FileNotFoundError(f"microWakeWord training script not found in {mw_dir}")

    # Build training command
    cmd = [
        sys.executable, str(training_script),
        "--data_dir", str(data_dir),
        "--model_dir", str(checkpoints_dir),
        "--model_name", cfg.model_id,
        "--steps", str(cfg.steps),
        "--batch_size", str(cfg.batch_size),
        "--learning_rate", str(cfg.learning_rate),
        "--negative_class_weight", str(cfg.negative_class_weight),
        "--checkpoint_every", str(cfg.checkpoint_every),
        "--sample_rate", "16000",
        "--window_size_ms", "30",
        "--feature_step_size", "10",
        "--n_mels", "40",
    ]

    if cfg.resume_from:
        cmd.extend(["--resume_from", cfg.resume_from])

    log.info("Starting microWakeWord training: %s", " ".join(cmd))

    # Run with timeout
    timeout_seconds = int(cfg.max_wall_clock_hours * 3600)
    try:
        result = subprocess.run(
            cmd,
            cwd=mw_dir,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=True,
        )
        log.info("Training completed: %s", result.stdout[-500:] if result.stdout else "no output")
    except subprocess.TimeoutExpired:
        log.warning("Training timed out after %d seconds", timeout_seconds)
        # Check for partial checkpoints
    except subprocess.CalledProcessError as e:
        log.error("Training failed: %s", e.stderr)
        raise RuntimeError(f"Training failed: {e.stderr}") from e

    # Find best checkpoint
    checkpoints = sorted(checkpoints_dir.glob("*.tflite"))
    if not checkpoints:
        raise RuntimeError("No checkpoints produced")

    # For now, use latest checkpoint as best
    # In real implementation, would evaluate on validation set
    best_checkpoint = str(checkpoints[-1])
    final_model = output_dir / f"{cfg.model_id}.tflite"
    shutil.copy2(best_checkpoint, final_model)

    # Export to int8 streaming TFLite (microWakeWord does this via export script)
    # TODO: Run export script

    training_time = time.time() - start_time

    return TrainingResult(
        output_dir=str(output_dir),
        best_checkpoint=best_checkpoint,
        final_model=str(final_model),
        steps_completed=cfg.steps,
        training_time_seconds=training_time,
        config=cfg.__dict__,
        metrics={},  # Would be filled from training logs
        checkpoints=[str(c) for c in checkpoints],
    )


def _check_gpu() -> bool:
    """Check if GPU is available."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.returncode == 0 and bool(result.stdout.strip())
    except (subprocess.SubprocessError, FileNotFoundError):
        return False


def _ensure_microwakeword(cfg: TrainConfig) -> Path:
    """Clone or update microWakeWord repository."""
    cache_dir = Path.home() / ".cache" / "wake_word" / "microWakeWord"
    cache_dir.mkdir(parents=True, exist_ok=True)

    repo_dir = cache_dir / "repo"
    if not repo_dir.exists():
        log.info("Cloning microWakeWord from %s", cfg.micro_wakeword_repo)
        subprocess.run(
            ["git", "clone", cfg.micro_wakeword_repo, "repo"],
            cwd=cache_dir,
            check=True,
        )

    # Checkout specific commit
    log.info("Checking out microWakeWord commit %s", cfg.micro_wakeword_commit)
    subprocess.run(
        ["git", "fetch", "origin", cfg.micro_wakeword_commit],
        cwd=repo_dir,
        check=True,
    )
    subprocess.run(
        ["git", "checkout", cfg.micro_wakeword_commit],
        cwd=repo_dir,
        check=True,
    )

    # Install dependencies (in dry-run, skip)
    if not cfg.dry_run:
        req_file = repo_dir / "requirements.txt"
        if req_file.exists():
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(req_file)],
                check=False,  # Don't fail if already installed
            )

    return repo_dir


def _prepare_microwakeword_data(dataset_dir: str, output_dir: Path) -> Path:
    """Convert our dataset format to microWakeWord expected format."""
    output_dir.mkdir(parents=True, exist_ok=True)

    # microWakeWord expects:
    # data_dir/
    #   positive/
    #     *.wav
    #   negative/
    #     *.wav

    pos_dir = output_dir / "positive"
    neg_dir = output_dir / "negative"
    pos_dir.mkdir(parents=True, exist_ok=True)
    neg_dir.mkdir(parents=True, exist_ok=True)

    # Copy from train split only
    train_dir = Path(dataset_dir) / "train"
    if not train_dir.exists():
        raise ValueError(f"Train split not found: {train_dir}")

    for label_dir_name in ["positive", "negative"]:
        src = train_dir / label_dir_name
        dst = pos_dir if label_dir_name == "positive" else neg_dir
        if src.exists():
            for wav in src.glob("*.wav"):
                shutil.copy2(wav, dst / wav.name)

    pos_count = len(list(pos_dir.glob("*.wav")))
    neg_count = len(list(neg_dir.glob("*.wav")))
    log.info("Prepared microWakeWord data: %d positive, %d negative", pos_count, neg_count)

    if pos_count == 0:
        raise ValueError("No positive training samples")
    if neg_count == 0:
        raise ValueError("No negative training samples")

    return output_dir


def _write_mock_tflite(path: Path) -> None:
    """Write a minimal valid TFLite file (flatbuffer with TFL3 identifier)."""
    # Minimal TFLite flatbuffer: 4 bytes version + "TFL3" + some data
    # This is enough to pass is_tflite() check in hassmic
    data = b"\x00\x00\x00\x00TFL3" + b"\x00" * 100
    path.write_bytes(data)


# Utility for checkpoint resume
def find_latest_checkpoint(checkpoint_dir: str) -> str | None:
    """Find the latest checkpoint in a directory."""
    path = Path(checkpoint_dir)
    checkpoints = sorted(path.glob("model_step_*.tflite"), key=lambda p: p.stat().st_mtime)
    return str(checkpoints[-1]) if checkpoints else None


def validate_checkpoint(checkpoint_path: str) -> bool:
    """Validate a checkpoint file is a valid TFLite model."""
    path = Path(checkpoint_path)
    if not path.exists():
        return False
    try:
        data = path.read_bytes()
        result: bool = len(data) > 8 and data[4:8] == b"TFL3"
        return result
    except OSError:
        return False
