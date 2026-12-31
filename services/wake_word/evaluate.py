"""Evaluation module for wake word models.

Evaluates trained models on held-out test data, computes false accepts per hour
on ambient audio, false rejects on positive clips, and child recall. Implements
gating criteria for publication.
"""

from __future__ import annotations

import json
import logging
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("wake_word.evaluate")

# Styles that count as "child" for recall gating. Includes real child clips
# (style "child"/"real_child") and synthetic child-shifted clips.
CHILD_STYLE_MARKERS = ("child",)
SYNTHETIC_CHILD_MARKERS = ("synthetic",)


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
    require_real_child: bool = False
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

    # Child-specific metrics (aggregate: real + synthetic child styles)
    child_recall: float = 0.0
    child_fr_count: int = 0
    child_total: int = 0
    child_by_style: dict[str, float] = field(default_factory=dict)

    # Honest real-child evidence (held-out real child clips). Synthetic child
    # clips are useful augmentation but do NOT count as real-child evidence.
    real_child_recall: float = 0.0
    real_child_fr_count: int = 0
    real_child_total: int = 0
    synthetic_child_recall: float = 0.0
    synthetic_child_fr_count: int = 0
    synthetic_child_total: int = 0

    # Baseline comparison
    baseline_fa_per_hour: float | None = None
    baseline_child_recall: float | None = None
    baseline_real_child_recall: float | None = None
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


def evaluate_model(
    cfg: EvaluateConfig,
    *,
    scorer: Callable[[Path], list[float]] | None = None,
    baseline_scorer: Callable[[Path], list[float]] | None = None,
) -> EvaluationReport:
    """Evaluate a trained wake word model.

    For real (non-dry-run) evaluation a frame scorer is required. Pass
    ``scorer`` (callable: wav_path -> list of per-frame probabilities) or
    install a TFLite runtime so the model can be scored directly. Dry-run mode
    produces a mock report and never scores audio.
    """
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

    if cfg.dry_run:
        report = _dry_run_evaluation(cfg, model_hash, dataset_hash)
    else:
        report = _run_evaluation(
            cfg,
            model_hash,
            dataset_hash,
            scorer=scorer,
            baseline_scorer=baseline_scorer,
        )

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
        child_recall=0.85,  # Aggregate (real + synthetic) above 0.8 target
        child_fr_count=3,
        child_total=20,
        child_by_style={"synthetic_child": 0.85, "real_child": 0.8},
        # Honest breakdown: real held-out child clips are the evidence that matters.
        real_child_recall=0.8,
        real_child_fr_count=2,
        real_child_total=10,
        synthetic_child_recall=0.9,
        synthetic_child_fr_count=1,
        synthetic_child_total=10,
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
        report.baseline_real_child_recall = 0.65
        report.baseline_fr_rate = 0.03
        child_for_compare = report.real_child_recall if report.real_child_total > 0 else report.child_recall
        baseline_child_for_compare = (
            report.baseline_real_child_recall
            if report.baseline_real_child_recall is not None and report.real_child_total > 0
            else report.baseline_child_recall
        )
        report.beats_baseline = (
            report.fa_per_hour < report.baseline_fa_per_hour
            and child_for_compare > baseline_child_for_compare
        )

    # Gating
    report.gate_passed, report.gate_reasons = _check_gate(report, cfg)

    # Optimal operating point (mock)
    report.optimal_cutoff = 0.94
    report.optimal_window = 4

    return report


def _run_evaluation(
    cfg: EvaluateConfig,
    model_hash: str,
    dataset_hash: str,
    *,
    scorer: Callable[[Path], list[float]] | None = None,
    baseline_scorer: Callable[[Path], list[float]] | None = None,
) -> EvaluationReport:
    """Run evaluation over the held-out test split using a frame scorer.

    The scorer returns per-frame wake-word probabilities for a WAV file. The
    detection rule matches Echo/microWakeWord: sliding window mean >= cutoff,
    with a 1-second hold-off after each detection (prevents double-counting).

    This function never fabricates metrics. If no scorer is available it raises
    a clear error; use --dry-run only for pipeline wiring tests.
    """
    if scorer is None:
        scorer = _build_tflite_scorer(cfg.model_path)
    if scorer is None:
        raise RuntimeError(
            "Real evaluation requires a TFLite runtime (tflite_runtime or tensorflow) "
            "or an injected scorer. Install a TFLite runtime for on-device scoring, "
            "or pass --dry-run to exercise the pipeline wiring without scoring audio."
        )

    dataset_dir = Path(cfg.dataset_dir)
    test_dir = dataset_dir / "test"
    manifest = _load_test_manifest(test_dir)

    clips = manifest.get("clips", [])
    if not clips:
        # Fall back to scanning the split dirs when manifest has no clip list.
        clips = _scan_split_clips(test_dir)

    report = EvaluationReport(
        model_path=cfg.model_path,
        dataset_dir=cfg.dataset_dir,
        output_dir=cfg.output_dir,
        cutoff=cfg.cutoff,
        window=cfg.window,
    )

    total_negative_seconds = 0.0
    style_counts: dict[str, dict[str, float]] = {}

    for clip in clips:
        label = str(clip.get("label", ""))
        style = str(clip.get("style", "unknown"))
        wav_path = _clip_path(test_dir, clip)
        if wav_path is None or not wav_path.exists():
            log.warning("Skipping missing test clip: %s", clip.get("filename"))
            continue

        probs = scorer(wav_path)
        detected, fa_events = _detect_events(probs, cfg.cutoff, cfg.window)

        style_counts.setdefault(style, {"positive_total": 0, "positive_hits": 0, "fa": 0, "neg_seconds": 0.0})

        if label == "positive":
            report.positive_total += 1
            style_counts[style]["positive_total"] += 1
            if detected:
                style_counts[style]["positive_hits"] += 1
            else:
                report.fr_count += 1
            if _is_child_style(style):
                report.child_total += 1
                is_real = _is_real_child_style(style)
                if is_real:
                    report.real_child_total += 1
                else:
                    report.synthetic_child_total += 1
                if not detected:
                    report.child_fr_count += 1
                    if is_real:
                        report.real_child_fr_count += 1
                    else:
                        report.synthetic_child_fr_count += 1
        elif label == "negative":
            duration = _wav_duration_seconds(wav_path)
            total_negative_seconds += duration
            style_counts[style]["neg_seconds"] += duration
            report.fa_count += fa_events
            style_counts[style]["fa"] += fa_events
        else:
            log.warning("Skipping clip with unknown label %r: %s", label, wav_path)

    # Aggregate metrics
    report.ambient_hours_evaluated = total_negative_seconds / 3600.0
    if report.ambient_hours_evaluated > 0:
        report.fa_per_hour = report.fa_count / report.ambient_hours_evaluated
    else:
        # No negative duration measured; report count but no rate.
        report.fa_per_hour = float(report.fa_count)
        log.warning("No negative audio duration measured; fa_per_hour is raw count")

    if report.positive_total > 0:
        report.fr_rate = report.fr_count / report.positive_total
    if report.child_total > 0:
        report.child_recall = 1.0 - (report.child_fr_count / report.child_total)
    if report.real_child_total > 0:
        report.real_child_recall = 1.0 - (report.real_child_fr_count / report.real_child_total)
    if report.synthetic_child_total > 0:
        report.synthetic_child_recall = 1.0 - (report.synthetic_child_fr_count / report.synthetic_child_total)

    # Per-style metrics
    for style, counts in style_counts.items():
        metrics: dict[str, float] = {}
        pos_total = int(counts["positive_total"])
        if pos_total > 0:
            metrics["recall"] = counts["positive_hits"] / pos_total
        neg_hours = counts["neg_seconds"] / 3600.0
        if neg_hours > 0:
            metrics["fa_per_hour"] = counts["fa"] / neg_hours
        elif counts["fa"] > 0:
            metrics["fa_count"] = counts["fa"]
        if metrics:
            report.style_metrics[style] = metrics
            if pos_total == 0 and counts["neg_seconds"] > 0:
                report.fa_by_style[style] = metrics.get("fa_per_hour", counts["fa"])
            if pos_total > 0:
                report.fr_by_style[style] = 1.0 - metrics.get("recall", 0.0)
            if _is_child_style(style) and pos_total > 0:
                report.child_by_style[style] = metrics.get("recall", 0.0)

    # Baseline comparison (only when a baseline scorer is available)
    if cfg.baseline_model_path and baseline_scorer is not None:
        baseline = _run_evaluation(
            EvaluateConfig(
                model_path=cfg.baseline_model_path,
                dataset_dir=cfg.dataset_dir,
                output_dir=cfg.output_dir,
                cutoff=cfg.cutoff,
                window=cfg.window,
                fa_target_per_hour=cfg.fa_target_per_hour,
                ambient_hours=cfg.ambient_hours,
                child_recall_target=cfg.child_recall_target,
                gate=False,
                dry_run=False,
            ),
            model_hash=_file_hash(Path(cfg.baseline_model_path)),
            dataset_hash=dataset_hash,
            scorer=baseline_scorer,
            baseline_scorer=None,
        )
        report.baseline_fa_per_hour = baseline.fa_per_hour
        report.baseline_child_recall = baseline.child_recall
        report.baseline_real_child_recall = baseline.real_child_recall
        report.baseline_fr_rate = baseline.fr_rate
        # Prefer real-child recall for an honest comparison when available.
        child_recall_for_compare = report.real_child_recall if report.real_child_total > 0 else report.child_recall
        baseline_child_for_compare = (
            baseline.real_child_recall if baseline.real_child_total > 0 else baseline.child_recall
        )
        report.beats_baseline = (
            report.fa_per_hour < baseline.fa_per_hour
            and child_recall_for_compare > baseline_child_for_compare
        )
    elif cfg.baseline_model_path:
        log.warning("Baseline model provided but no baseline scorer; skipping baseline comparison")

    report.gate_passed, report.gate_reasons = _check_gate(report, cfg)
    report.optimal_cutoff = cfg.cutoff
    report.optimal_window = cfg.window
    return report



def _check_gate(report: EvaluationReport, cfg: EvaluateConfig) -> tuple[bool, list[str]]:
    """Check if model passes publication gate."""
    reasons = []
    passed = True

    # Gate 1: False accepts per hour <= target
    if report.fa_per_hour > cfg.fa_target_per_hour:
        passed = False
        reasons.append(f"FA/hour {report.fa_per_hour:.2f} exceeds target {cfg.fa_target_per_hour:.2f}")

    # Gate 2: Real held-out child evidence is required for an honest gate.
    # Synthetic child clips are useful but do not count as real-child evidence.
    if cfg.require_real_child or cfg.gate:
        if report.real_child_total <= 0:
            passed = False
            if report.synthetic_child_total > 0:
                reasons.append(
                    "No real child evaluation data available - insufficient evidence "
                    f"(synthetic child clips present: {report.synthetic_child_total}, but they do not satisfy this gate)"
                )
            else:
                reasons.append("No real child evaluation data available - insufficient evidence")
        elif report.real_child_recall < cfg.child_recall_target:
            passed = False
            reasons.append(
                f"Real child recall {report.real_child_recall:.2f} below target {cfg.child_recall_target:.2f}"
            )
    else:
        # Non-gated runs still report honestly: prefer real child metrics when present.
        if report.real_child_total > 0:
            if report.real_child_recall < cfg.child_recall_target:
                reasons.append(
                    f"Real child recall {report.real_child_recall:.2f} below target {cfg.child_recall_target:.2f}"
                )
        elif report.child_total > 0:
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
        f"Child Recall (aggregate): {report.child_recall:.2%} ({report.child_total - report.child_fr_count}/{report.child_total})",
        f"  Real child (held-out): {report.real_child_recall:.2%} ({report.real_child_total - report.real_child_fr_count}/{report.real_child_total})",
        f"  Synthetic child: {report.synthetic_child_recall:.2%} ({report.synthetic_child_total - report.synthetic_child_fr_count}/{report.synthetic_child_total})",
        f"  Target: >= {0.8:.0%} (real-child evidence required for gate)",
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


def _is_child_style(style: str) -> bool:
    s = (style or "").lower()
    return any(marker in s for marker in CHILD_STYLE_MARKERS)


def _is_real_child_style(style: str) -> bool:
    """True for held-out real child clips (not synthetic/pitch-shifted)."""
    s = (style or "").lower()
    if not _is_child_style(s):
        return False
    return not any(marker in s for marker in SYNTHETIC_CHILD_MARKERS)


def _load_test_manifest(test_dir: Path) -> dict[str, Any]:
    manifest_path = test_dir / "manifest.json"
    if not manifest_path.exists():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("Could not read test manifest %s: %s", manifest_path, exc)
        return {}


def _scan_split_clips(test_dir: Path) -> list[dict[str, Any]]:
    """Fallback: build clip list by scanning test/positive and test/negative."""
    clips: list[dict[str, Any]] = []
    for label in ("positive", "negative"):
        label_dir = test_dir / label
        if not label_dir.exists():
            continue
        for wav in sorted(label_dir.glob("*.wav")):
            sidecar = wav.with_suffix(".json")
            style = "unknown"
            if sidecar.exists():
                try:
                    meta = json.loads(sidecar.read_text(encoding="utf-8"))
                    style = str(meta.get("style", style))
                except (json.JSONDecodeError, OSError):
                    pass
            clips.append({"filename": wav.name, "label": label, "style": style, "path": str(wav)})
    return clips


def _clip_path(test_dir: Path, clip: dict[str, Any]) -> Path | None:
    # Prefer explicit path (absolute or relative to test_dir).
    raw = clip.get("path")
    if raw:
        p = Path(str(raw))
        if not p.is_absolute():
            p = test_dir / p
        return p
    filename = clip.get("filename")
    if not filename:
        return None
    label = str(clip.get("label", ""))
    if label in ("positive", "negative"):
        return test_dir / label / str(filename)
    # Unknown label: try both
    for sub in ("positive", "negative"):
        candidate = test_dir / sub / str(filename)
        if candidate.exists():
            return candidate
    return test_dir / str(filename)


def _wav_duration_seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate() or 16000
            return frames / float(rate)
    except Exception:
        # Fall back to file-size estimate for 16kHz 16-bit mono PCM.
        try:
            size = path.stat().st_size
            data_bytes = max(0, size - 44)
            return data_bytes / float(16000 * 2)
        except OSError:
            return 0.0


def _detect_events(probs: list[float], cutoff: float, window: int) -> tuple[bool, int]:
    """Return (any_detection, false_accept_event_count) for a frame stream.

    A detection is a sliding-window mean >= cutoff. After a detection we apply
    a 1-second hold-off (33 frames at 30ms) to avoid double-counting the same
    event, matching the Echo's runtime behavior.
    """
    if not probs or window <= 0:
        return False, 0
    holdoff_frames = 33  # ~1s at 30ms step
    holdoff = 0
    detected = False
    events = 0
    buf: list[float] = []
    for p in probs:
        buf.append(float(p))
        if len(buf) > window:
            buf.pop(0)
        if holdoff > 0:
            holdoff -= 1
            continue
        if len(buf) == window:
            mean_prob = sum(buf) / window
            if mean_prob >= cutoff:
                detected = True
                events += 1
                holdoff = holdoff_frames
                buf.clear()
    return detected, events


def _build_tflite_scorer(model_path: str) -> Callable[[Path], list[float]] | None:
    """Build a TFLite streaming scorer when a runtime is available.

    Returns None when no runtime is installed. The scorer reads 16kHz mono
    16-bit PCM WAV files and returns one probability per 30ms frame by running
    the microWakeWord-style streaming model. This is best-effort: if the model
    input/output shape is not compatible, the scorer raises a clear error.
    """
    interpreter = None
    try:
        from tflite_runtime.interpreter import Interpreter  # type: ignore
        interpreter = Interpreter(model_path=model_path)
    except Exception:
        try:
            import tensorflow as tf  # type: ignore
            interpreter = tf.lite.Interpreter(model_path=model_path)
        except Exception:
            return None

    try:
        interpreter.allocate_tensors()
        input_details = interpreter.get_input_details()
        output_details = interpreter.get_output_details()
    except Exception as exc:
        raise RuntimeError(f"Could not initialize TFLite interpreter for {model_path}: {exc}") from exc

    def score(wav_path: Path) -> list[float]:
        audio = _read_wav_int16(wav_path)
        if audio.size == 0:
            return []
        # microWakeWord models typically accept [1, 1] int16 samples or raw features.
        # We feed 30ms chunks (480 samples @16kHz) when the model takes raw audio;
        # otherwise we fall back to a single-shot inference and spread the result.
        inp = input_details[0]
        in_shape = list(inp.get("shape", []))
        in_dtype = inp.get("dtype")
        probs: list[float] = []
        frame_samples = 480  # 30ms @ 16kHz
        if len(in_shape) >= 2 and in_shape[-1] in (1, frame_samples):
            # Streaming frame-by-frame.
            for start in range(0, len(audio), frame_samples):
                frame = audio[start:start + frame_samples]
                if len(frame) < frame_samples:
                    frame = np.pad(frame, (0, frame_samples - len(frame)))
                data = frame.astype(in_dtype).reshape(in_shape)
                interpreter.set_tensor(inp["index"], data)
                interpreter.invoke()
                out = interpreter.get_tensor(output_details[0]["index"]).flatten()
                probs.append(float(out[-1]))
        else:
            # Fallback: run once over the whole clip, return a single probability per window.
            data = audio.astype(in_dtype).reshape(in_shape) if np.prod(in_shape) == audio.size else None
            if data is None:
                raise RuntimeError(
                    f"Unsupported TFLite input shape {in_shape} for audio of {audio.size} samples; "
                    "provide a custom scorer for this model."
                )
            interpreter.set_tensor(inp["index"], data)
            interpreter.invoke()
            out = interpreter.get_tensor(output_details[0]["index"]).flatten()
            probs = [float(v) for v in out]
        return probs

    return score


def _read_wav_int16(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        n = wf.getnframes()
        data = wf.readframes(n)
        sampwidth = wf.getsampwidth()
    if sampwidth == 2:
        return np.frombuffer(data, dtype=np.int16)
    if sampwidth == 1:
        return (np.frombuffer(data, dtype=np.uint8).astype(np.int16) - 128) * 256
    if sampwidth == 4:
        return (np.frombuffer(data, dtype=np.int32) / 65536).astype(np.int16)
    return np.frombuffer(data, dtype=np.int16)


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
