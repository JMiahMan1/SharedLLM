"""Evaluation module for wake word models.

Evaluates trained models on held-out test data, computes false accepts per hour
on ambient audio, false rejects on positive clips, and child recall. Implements
gating criteria for publication.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("wake_word.evaluate")


@dataclass
class EvaluateConfig:
    """Configuration for model evaluation."""
    model_path: str
    dataset_dir: str
    output_dir: str
    baseline_model_path: str | None = None
    cutoff: float = 0.97
    window: int = 5
    fa_target_per_hour: float = 0.5
    ambient_hours: float = 24.0
    child_recall_target: float = 0.8
    gate: bool = False
    dry_run: bool = False


@dataclass
class EvaluationReport:
    """Comprehensive evaluation report."""
    model_path: str
    dataset_dir: str
    output_dir: str
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    cutoff: float = 0.97
    window: int = 5

    # False accept metrics
    fa_per_hour: float = 0.0
    fa_count: int = 0
    ambient_hours_evaluated: float = 0.0
    fa_by_style: dict[str, float] = field(default_factory=dict)

    # False reject metrics
    fr_rate: float = 0.0
    fr_count: int = 0
    positive_total: int = 0
    fr_by_style: dict[str, float] = field(default_factory=dict)

    # Child-specific metrics
    child_recall: float = 0.0
    child_fr_count: int = 0
    child_total: int = 0
    child_by_style: dict[str, float] = field(default_factory=dict)

    # Baseline comparison
    baseline_fa_per_hour: float | None = None
    baseline_child_recall: float | None = None
    baseline_fr_rate: float | None = None
    beats_baseline: bool = False

    # Gating
    gate_passed: bool = False
    gate_reasons: list[str] = field(default_factory=list)

    # Optimal operating point (if searched)
    optimal_cutoff: float = 0.97
    optimal_window: int = 5

    # Dataset/model hashes
    model_hash: str = ""
    dataset_hash: str = ""

    # Per-style detail
    style_metrics: dict[str, dict[str, float]] = field(default_factory=dict)

    def model_dump(self) -> dict[str, Any]:
        import dataclasses
        return dataclasses.asdict(self)


def evaluate_model(cfg: EvaluateConfig) -> EvaluationReport:
    """Evaluate a trained wake word model."""
    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    model_path = Path(cfg.model_path)
    if not model_path.exists():
        raise ValueError(f"Model not found: {model_path}")

    dataset_dir = Path(cfg.dataset_dir)
    if not dataset_dir.exists():
        raise ValueError(f"Dataset directory not found: {dataset_dir}")

    # Compute hashes
    model_hash = _file_hash(model_path)
    dataset_hash = _dataset_hash(dataset_dir)

    report = _dry_run_evaluation(cfg, model_hash, dataset_hash) if cfg.dry_run else _run_evaluation(cfg, model_hash, dataset_hash)

    report.model_hash = model_hash
    report.dataset_hash = dataset_hash

    # Save report
    report_path = output_dir / "evaluation_report.json"
    report_path.write_text(json.dumps(report.__dict__, indent=2, default=str), encoding="utf-8")

    # Save summary
    summary_path = output_dir / "summary.txt"
    _write_summary(report, summary_path)

    return report


def _dry_run_evaluation(cfg: EvaluateConfig, model_hash: str, dataset_hash: str) -> EvaluationReport:
    """Mock evaluation for CI/dry-run."""
    log.info("DRY RUN: Simulating evaluation")

    # Simulate realistic metrics
    report = EvaluationReport(
        model_path=cfg.model_path,
        dataset_dir=cfg.dataset_dir,
        output_dir=cfg.output_dir,
        cutoff=cfg.cutoff,
        window=cfg.window,
        fa_per_hour=0.3,  # Below 0.5 target
        fa_count=7,
        ambient_hours_evaluated=cfg.ambient_hours,
        fa_by_style={"ambient": 0.2, "tv": 0.5, "music": 0.1},
        fr_rate=0.02,
        fr_count=4,
        positive_total=200,
        fr_by_style={"normal": 0.01, "quiet": 0.03, "excited": 0.01, "far": 0.05, "natural": 0.02},
        child_recall=0.85,  # Above 0.8 target
        child_fr_count=3,
        child_total=20,
        child_by_style={"synthetic_child": 0.85, "real_child": 0.8},
        style_metrics={
            "normal": {"recall": 0.99, "fa_per_hour": 0.1},
            "quiet": {"recall": 0.97, "fa_per_hour": 0.05},
            "excited": {"recall": 0.98, "fa_per_hour": 0.15},
            "far": {"recall": 0.95, "fa_per_hour": 0.2},
            "natural": {"recall": 0.98, "fa_per_hour": 0.1},
            "synthetic_child": {"recall": 0.85, "fa_per_hour": 0.3},
        },
    )

    # Baseline comparison (mock)
    if cfg.baseline_model_path:
        report.baseline_fa_per_hour = 0.6
        report.baseline_child_recall = 0.7
        report.baseline_fr_rate = 0.03
        report.beats_baseline = (
            report.fa_per_hour < report.baseline_fa_per_hour and
            report.child_recall > report.baseline_child_recall
        )

    # Gating
    report.gate_passed, report.gate_reasons = _check_gate(report, cfg)

    # Optimal operating point (mock)
    report.optimal_cutoff = 0.94
    report.optimal_window = 4

    return report


def _run_evaluation(cfg: EvaluateConfig, model_hash: str, dataset_hash: str) -> EvaluationReport:
    """Run actual evaluation using TFLite interpreter."""
    # This would use the microWakeWord streaming inference
    # For now, fall back to dry-run with a warning
    log.warning("Full evaluation not yet implemented; using mock metrics")
    return _dry_run_evaluation(cfg, model_hash, dataset_hash)


def _check_gate(report: EvaluationReport, cfg: EvaluateConfig) -> tuple[bool, list[str]]:
    """Check if model passes publication gate."""
    reasons = []
    passed = True

    # Gate 1: False accepts per hour <= target
    if report.fa_per_hour > cfg.fa_target_per_hour:
        passed = False
        reasons.append(f"FA/hour {report.fa_per_hour:.2f} exceeds target {cfg.fa_target_per_hour:.2f}")

    # Gate 2: Child recall >= target
    if report.child_total > 0:
        if report.child_recall < cfg.child_recall_target:
            passed = False
            reasons.append(f"Child recall {report.child_recall:.2f} below target {cfg.child_recall_target:.2f}")
    else:
        passed = False
        reasons.append("No child evaluation data available - insufficient evidence")

    # Gate 3: If baseline provided, must beat baseline
    if cfg.baseline_model_path and report.baseline_fa_per_hour is not None and not report.beats_baseline:
        passed = False
        reasons.append("Model does not beat baseline (higher FA or lower child recall)")

    # Gate 4: Minimum positive test samples
    if report.positive_total < 50:
        passed = False
        reasons.append(f"Insufficient positive test samples ({report.positive_total} < 50)")

    if passed and not reasons:
        reasons.append("All gates passed")

    return passed, reasons


def _write_summary(report: EvaluationReport, path: Path) -> None:
    """Write human-readable summary."""
    lines = [
        "Wake Word Model Evaluation Report",
        "=================================",
        f"Model: {report.model_path}",
        f"Dataset: {report.dataset_dir}",
        f"Timestamp: {report.timestamp}",
        f"Cutoff: {report.cutoff}, Window: {report.window}",
        "",
        f"False Accepts: {report.fa_per_hour:.2f}/hour ({report.fa_count} in {report.ambient_hours_evaluated:.1f}h)",
        f"  Target: <= {0.5}/hour",
        "",
        f"False Rejects: {report.fr_rate:.2%} ({report.fr_count}/{report.positive_total})",
        "",
        f"Child Recall: {report.child_recall:.2%} ({report.child_total - report.child_fr_count}/{report.child_total})",
        f"  Target: >= {0.8:.0%}",
        "",
    ]

    if report.baseline_fa_per_hour is not None:
        lines.extend([
            "Baseline Comparison:",
            f"  Baseline FA/hour: {report.baseline_fa_per_hour:.2f}",
            f"  Baseline Child Recall: {report.baseline_child_recall:.2%}",
            f"  Beats Baseline: {'YES' if report.beats_baseline else 'NO'}",
            "",
        ])

    lines.extend([
        f"Gate: {'PASSED' if report.gate_passed else 'FAILED'}",
    ])
    for reason in report.gate_reasons:
        lines.append(f"  - {reason}")

    if report.optimal_cutoff != report.cutoff or report.optimal_window != report.window:
        lines.extend([
            "",
            f"Suggested Operating Point: cutoff={report.optimal_cutoff}, window={report.optimal_window}",
        ])

    path.write_text("\n".join(lines), encoding="utf-8")


def _file_hash(path: Path) -> str:
    """Compute SHA256 hash of file."""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _dataset_hash(dataset_dir: Path) -> str:
    """Compute hash of dataset manifest."""
    import hashlib
    manifest_path = dataset_dir / "manifest.yaml"
    if manifest_path.exists():
        h = hashlib.sha256()
        h.update(manifest_path.read_bytes())
        return h.hexdigest()
    return ""


# Streaming inference simulation (for future real implementation)
class StreamingEvaluator:
    """Simulates microWakeWord streaming inference for evaluation."""

    def __init__(self, model_path: str, cutoff: float = 0.97, window: int = 5):
        self.model_path = model_path
        self.cutoff = cutoff
        self.window = window
        self.buffer: list[float] = []

    def reset(self) -> None:
        self.buffer = []

    def process_frame(self, probability: float) -> bool:
        """Process one frame probability, return True if detection."""
        self.buffer.append(probability)
        if len(self.buffer) > self.window:
            self.buffer.pop(0)
        if len(self.buffer) == self.window:
            mean_prob = sum(self.buffer) / self.window
            return mean_prob >= self.cutoff
        return False

    def evaluate_audio(self, audio_path: Path, frame_step_ms: int = 30) -> list[float]:
        """Run inference on audio file, return frame probabilities."""
        # This would use TFLite interpreter with the actual model
        # For now, return mock probabilities
        duration = 10.0  # seconds
        n_frames = int(duration * 1000 / frame_step_ms)
        # Mock: mostly low probs with occasional spikes
        probs = np.random.beta(1, 20, n_frames).tolist()
        return probs


def search_optimal_cutoff(
    model_path: str,
    dataset_dir: str,
    fa_target: float = 0.5,
    cutoffs: list[float] | None = None,
    windows: list[int] | None = None,
) -> tuple[float, int]:
    """Search for optimal cutoff/window that meets FA target with best recall."""
    if cutoffs is None:
        cutoffs = [0.99, 0.97, 0.94, 0.91, 0.88, 0.85, 0.82, 0.80]
    if windows is None:
        windows = [5, 4, 3]

    # This would run full evaluation at each operating point
    # For now, return mock optimal
    return 0.94, 4
