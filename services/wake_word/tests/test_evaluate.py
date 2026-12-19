"""Tests for evaluation module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.wake_word.evaluate import (
    EvaluateConfig,
    EvaluationReport,
    StreamingEvaluator,
    _check_gate,
    _dataset_hash,
    _file_hash,
    evaluate_model,
)


class TestEvaluateConfig:
    """Tests for EvaluateConfig."""

    def test_default_config(self):
        """Test default configuration values."""
        cfg = EvaluateConfig(
            model_path="/tmp/model.tflite",
            dataset_dir="/tmp/dataset",
            output_dir="/tmp/output",
        )
        assert cfg.baseline_model_path is None
        assert cfg.cutoff == 0.97
        assert cfg.window == 5
        assert cfg.fa_target_per_hour == 0.5
        assert cfg.ambient_hours == 24.0
        assert cfg.child_recall_target == 0.8
        assert cfg.gate is False
        assert cfg.dry_run is False


class TestDryRunEvaluation:
    """Tests for dry-run evaluation mode."""

    def create_mock_model(self, tmpdir: Path) -> Path:
        """Create a mock TFLite model."""
        model_path = tmpdir / "model.tflite"
        # Minimal valid TFLite
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)
        return model_path

    def create_mock_dataset(self, tmpdir: Path) -> Path:
        """Create a mock dataset with test split."""
        dataset_dir = tmpdir / "dataset"
        dataset_dir.mkdir()

        test_dir = dataset_dir / "test"
        test_dir.mkdir()
        (test_dir / "positive").mkdir()
        (test_dir / "negative").mkdir()

        # Manifest with some positive clips including child styles
        manifest = {
            "counts": {"positive": 50, "negative": 100},
            "clips": [
                {"filename": f"pos_{i}.wav", "label": "positive", "style": "normal"} for i in range(40)
            ] + [
                {"filename": f"child_{i}.wav", "label": "positive", "style": "synthetic_child"} for i in range(10)
            ] + [
                {"filename": f"neg_{i}.wav", "label": "negative", "style": "ambient"} for i in range(100)
            ],
        }
        (test_dir / "manifest.json").write_text(json.dumps(manifest))

        # Also create manifest.yaml for dataset hash
        (dataset_dir / "manifest.yaml").write_text("format: jarvis-wake-dataset\nversion: 1\n")

        return dataset_dir

    def test_dry_run_evaluation_creates_report(self, tmp_path: Path):
        """Test dry-run evaluation produces report."""
        model_path = self.create_mock_model(tmp_path)
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "eval_out"

        cfg = EvaluateConfig(
            model_path=str(model_path),
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            dry_run=True,
        )

        report = evaluate_model(cfg)

        assert isinstance(report, EvaluationReport)
        assert report.model_path == str(model_path)
        assert report.dataset_dir == str(dataset_dir)
        assert report.output_dir == str(output_dir)
        assert report.fa_per_hour == 0.3
        assert report.child_recall == 0.85
        assert report.gate_passed is True  # Should pass default gates

        # Check report file written
        report_path = Path(output_dir) / "evaluation_report.json"
        assert report_path.exists()

        # Check summary file written
        summary_path = Path(output_dir) / "summary.txt"
        assert summary_path.exists()

    def test_dry_run_evaluation_with_baseline(self, tmp_path: Path):
        """Test dry-run evaluation with baseline comparison."""
        model_path = self.create_mock_model(tmp_path)
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "eval_out"

        baseline_path = tmp_path / "baseline.tflite"
        baseline_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)

        cfg = EvaluateConfig(
            model_path=str(model_path),
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            baseline_model_path=str(baseline_path),
            dry_run=True,
        )

        report = evaluate_model(cfg)

        assert report.baseline_fa_per_hour == 0.6
        assert report.baseline_child_recall == 0.7
        assert report.beats_baseline is True

    def test_dry_run_evaluation_hashes(self, tmp_path: Path):
        """Test that model and dataset hashes are computed."""
        model_path = self.create_mock_model(tmp_path)
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "eval_out"

        cfg = EvaluateConfig(
            model_path=str(model_path),
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            dry_run=True,
        )

        report = evaluate_model(cfg)

        assert report.model_hash != ""
        assert len(report.model_hash) == 64  # SHA256
        assert report.dataset_hash != ""


class TestGateChecking:
    """Tests for gate checking logic."""

    def test_gate_passes_when_all_criteria_met(self):
        """Test gate passes when all criteria met."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.85,
            child_total=20,
            positive_total=100,
        )
        cfg = EvaluateConfig(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_target_per_hour=0.5,
            child_recall_target=0.8,
            gate=True,
        )

        passed, reasons = _check_gate(report, cfg)
        assert passed is True
        assert "All gates passed" in reasons

    def test_gate_fails_on_high_fa(self):
        """Test gate fails when FA/hour exceeds target."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=1.0,
            child_recall=0.9,
            child_total=20,
            positive_total=100,
        )
        cfg = EvaluateConfig(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_target_per_hour=0.5,
            gate=True,
        )

        passed, reasons = _check_gate(report, cfg)
        assert passed is False
        assert any("FA/hour" in r for r in reasons)

    def test_gate_fails_on_low_child_recall(self):
        """Test gate fails when child recall below target."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.5,
            child_total=20,
            positive_total=100,
        )
        cfg = EvaluateConfig(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            child_recall_target=0.8,
            gate=True,
        )

        passed, reasons = _check_gate(report, cfg)
        assert passed is False
        assert any("Child recall" in r for r in reasons)

    def test_gate_fails_no_child_data(self):
        """Test gate fails when no child evaluation data."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.0,
            child_total=0,
            positive_total=100,
        )
        cfg = EvaluateConfig(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            gate=True,
        )

        passed, reasons = _check_gate(report, cfg)
        assert passed is False
        assert any("insufficient evidence" in r.lower() for r in reasons)

    def test_gate_fails_baseline_not_beaten(self):
        """Test gate fails when baseline not beaten."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.85,
            child_total=20,
            positive_total=100,
            baseline_fa_per_hour=0.2,  # Baseline better
            baseline_child_recall=0.9,
            beats_baseline=False,
        )
        cfg = EvaluateConfig(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            baseline_model_path="baseline.tflite",
            gate=True,
        )

        passed, reasons = _check_gate(report, cfg)
        assert passed is False
        assert any("baseline" in r.lower() for r in reasons)

    def test_gate_fails_insufficient_positives(self):
        """Test gate fails with too few positive test samples."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.9,
            child_total=20,
            positive_total=30,  # Less than 50
        )
        cfg = EvaluateConfig(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            gate=True,
        )

        passed, reasons = _check_gate(report, cfg)
        assert passed is False
        assert any("Insufficient positive test samples" in r for r in reasons)


class TestUtilities:
    """Tests for utility functions."""

    def test_file_hash(self, tmp_path: Path):
        """Test file hash computation."""
        model_path = tmp_path / "model.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)

        hash1 = _file_hash(model_path)
        hash2 = _file_hash(model_path)
        assert hash1 == hash2
        assert len(hash1) == 64

    def test_dataset_hash(self, tmp_path: Path):
        """Test dataset hash computation."""
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()
        (dataset_dir / "manifest.yaml").write_text("format: test\n")

        hash_val = _dataset_hash(dataset_dir)
        assert hash_val != ""
        assert len(hash_val) == 64

    def test_dataset_hash_missing_manifest(self, tmp_path: Path):
        """Test dataset hash with missing manifest."""
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()

        hash_val = _dataset_hash(dataset_dir)
        assert hash_val == ""


class TestStreamingEvaluator:
    """Tests for streaming evaluator."""

    def test_process_frame(self):
        """Test frame processing logic."""
        evaluator = StreamingEvaluator("model.tflite", cutoff=0.9, window=3)

        # Below cutoff
        assert evaluator.process_frame(0.5) is False
        assert evaluator.process_frame(0.6) is False
        assert evaluator.process_frame(0.7) is False  # Window full, mean=0.6 < 0.9

        # Above cutoff
        evaluator.reset()
        assert evaluator.process_frame(0.95) is False
        assert evaluator.process_frame(0.95) is False
        assert evaluator.process_frame(0.95) is True  # Window full, mean=0.95 >= 0.9

    def test_window_sliding(self):
        """Test sliding window behavior."""
        evaluator = StreamingEvaluator("model.tflite", cutoff=0.9, window=2)

        evaluator.process_frame(0.5)
        assert evaluator.process_frame(0.5) is False  # mean=0.5

        evaluator.process_frame(0.95)
        assert evaluator.process_frame(0.95) is True  # mean=0.95 (last 2)

        # Window slides
        assert evaluator.process_frame(0.5) is False  # mean=0.725


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
