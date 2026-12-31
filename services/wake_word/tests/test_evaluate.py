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
            real_child_recall=0.9,
            real_child_total=10,
            synthetic_child_recall=0.8,
            synthetic_child_total=10,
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

    def test_gate_fails_on_low_real_child_recall(self):
        """Test gate fails when real held-out child recall is below target."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.5,
            child_total=20,
            real_child_recall=0.5,
            real_child_fr_count=5,
            real_child_total=10,
            synthetic_child_recall=0.5,
            synthetic_child_fr_count=5,
            synthetic_child_total=10,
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
        assert any("Real child recall" in r for r in reasons)

    def test_gate_fails_when_only_synthetic_child_evidence(self):
        """Synthetic child clips do not satisfy the real-child evidence gate."""
        report = EvaluationReport(
            model_path="model.tflite",
            dataset_dir="dataset",
            output_dir="output",
            fa_per_hour=0.3,
            child_recall=0.9,
            child_total=20,
            real_child_total=0,
            synthetic_child_recall=0.9,
            synthetic_child_total=20,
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
        assert any("insufficient evidence" in r.lower() for r in reasons)
        assert any("synthetic" in r.lower() for r in reasons)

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
            real_child_recall=0.85,
            real_child_total=10,
            synthetic_child_recall=0.85,
            synthetic_child_total=10,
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


class TestRealEvaluation:
    """Tests for non-dry-run evaluation over actual test-split WAVs."""

    def _write_wav(self, path: Path, seconds: float = 1.0, rate: int = 16000) -> None:
        import wave

        path.parent.mkdir(parents=True, exist_ok=True)
        n = int(seconds * rate)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(b"\x00\x00" * n)

    def _make_dataset(self, tmp_path: Path) -> Path:
        dataset_dir = tmp_path / "dataset"
        test_dir = dataset_dir / "test"
        (test_dir / "positive").mkdir(parents=True)
        (test_dir / "negative").mkdir(parents=True)

        clips = []
        for i in range(45):
            name = f"pos_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "normal"})
        for i in range(5):
            name = f"child_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "real_child"})
        for i in range(20):
            name = f"neg_{i}.wav"
            self._write_wav(test_dir / "negative" / name, seconds=1.0)
            clips.append({"filename": name, "label": "negative", "style": "ambient"})

        (test_dir / "manifest.json").write_text(json.dumps({
            "split": "test",
            "counts": {"positive": 50, "negative": 20},
            "clips": clips,
        }))
        (dataset_dir / "manifest.yaml").write_text("format: jarvis-wake-dataset\nversion: 1\n")
        return dataset_dir

    def _make_model(self, tmp_path: Path) -> Path:
        model = tmp_path / "model.tflite"
        model.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)
        return model

    def test_real_evaluation_uses_scorer_over_test_clips(self, tmp_path: Path):
        """Non-dry-run evaluation scores actual WAVs and computes metrics."""
        model = self._make_model(tmp_path)
        dataset = self._make_dataset(tmp_path)
        out = tmp_path / "out"

        def scorer(path: Path) -> list[float]:
            name = path.name
            if name.startswith("neg_"):
                return [0.1] * 20
            if name.startswith("child_2"):
                return [0.1] * 20
            return [0.99] * 20

        cfg = EvaluateConfig(
            model_path=str(model),
            dataset_dir=str(dataset),
            output_dir=str(out),
            cutoff=0.9,
            window=3,
            dry_run=False,
        )
        report = evaluate_model(cfg, scorer=scorer)

        assert report.positive_total == 50
        assert report.fr_count == 1
        assert report.child_total == 5
        assert report.child_fr_count == 1
        assert report.child_recall == pytest.approx(0.8)
        assert report.fa_count == 0
        assert report.fa_per_hour == pytest.approx(0.0)
        assert report.ambient_hours_evaluated == pytest.approx(20 / 3600.0)
        assert report.style_metrics["real_child"]["recall"] == pytest.approx(0.8)
        assert report.style_metrics["normal"]["recall"] == pytest.approx(1.0)
        assert report.gate_passed is True

        saved = json.loads((out / "evaluation_report.json").read_text())
        assert saved["child_recall"] == pytest.approx(0.8)
        assert saved["positive_total"] == 50
    def test_real_evaluation_counts_false_accepts_with_holdoff(self, tmp_path: Path):
        """False accepts are counted as held-off events over negative audio."""
        model = self._make_model(tmp_path)
        dataset = self._make_dataset(tmp_path)
        out = tmp_path / "out"

        def scorer(path: Path) -> list[float]:
            if path.name.startswith("neg_"):
                return [0.99] * 5 + [0.0] * 40 + [0.99] * 5 + [0.0] * 10
            return [0.99] * 20

        cfg = EvaluateConfig(
            model_path=str(model),
            dataset_dir=str(dataset),
            output_dir=str(out),
            cutoff=0.9,
            window=3,
            dry_run=False,
        )
        report = evaluate_model(cfg, scorer=scorer)

        assert report.fa_count == 40
        assert report.ambient_hours_evaluated == pytest.approx(20 / 3600.0)
        assert report.fa_per_hour == pytest.approx(40 / (20 / 3600.0))

    def test_real_evaluation_requires_scorer_when_no_tflite(self, tmp_path: Path, monkeypatch):
        """Without dry-run and without a scorer/runtime, evaluation fails honestly."""
        import services.wake_word.evaluate as ev

        model = self._make_model(tmp_path)
        dataset = self._make_dataset(tmp_path)
        out = tmp_path / "out"

        monkeypatch.setattr(ev, "_build_tflite_scorer", lambda _p: None)

        cfg = EvaluateConfig(
            model_path=str(model),
            dataset_dir=str(dataset),
            output_dir=str(out),
            dry_run=False,
        )
        with pytest.raises(RuntimeError, match="Real evaluation requires"):
            evaluate_model(cfg)

    def test_real_evaluation_gate_fails_without_child_clips(self, tmp_path: Path):
        """Honest gate fails when there are no child-styled clips in test split."""
        model = self._make_model(tmp_path)
        dataset_dir = tmp_path / "dataset"
        test_dir = dataset_dir / "test"
        (test_dir / "positive").mkdir(parents=True)
        (test_dir / "negative").mkdir(parents=True)
        clips = []
        for i in range(10):
            name = f"pos_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "normal"})
        for i in range(10):
            name = f"neg_{i}.wav"
            self._write_wav(test_dir / "negative" / name, seconds=1.0)
            clips.append({"filename": name, "label": "negative", "style": "ambient"})
        (test_dir / "manifest.json").write_text(json.dumps({"clips": clips}))
        (dataset_dir / "manifest.yaml").write_text("format: jarvis-wake-dataset\nversion: 1\n")

        report = evaluate_model(
            EvaluateConfig(
                model_path=str(model),
                dataset_dir=str(dataset_dir),
                output_dir=str(tmp_path / "out"),
                gate=True,
                dry_run=False,
            ),
            scorer=lambda _p: [0.99] * 20,
        )
        assert report.child_total == 0
        assert report.gate_passed is False
        assert any("child" in r.lower() for r in report.gate_reasons)

    def test_real_child_evidence_is_reported_separately_from_synthetic(self, tmp_path: Path):
        """An honest evaluation distinguishes held-out real child clips from synthetic ones."""
        model = self._make_model(tmp_path)
        dataset_dir = tmp_path / "dataset"
        test_dir = dataset_dir / "test"
        (test_dir / "positive").mkdir(parents=True)
        (test_dir / "negative").mkdir(parents=True)
        clips = []
        for i in range(40):
            name = f"pos_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "normal"})
        for i in range(8):
            name = f"real_child_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "real_child"})
        for i in range(8):
            name = f"synth_child_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "synthetic_child"})
        for i in range(10):
            name = f"neg_{i}.wav"
            self._write_wav(test_dir / "negative" / name, seconds=1.0)
            clips.append({"filename": name, "label": "negative", "style": "ambient"})
        (test_dir / "manifest.json").write_text(json.dumps({"clips": clips}))
        (dataset_dir / "manifest.yaml").write_text("format: jarvis-wake-dataset\nversion: 1\n")

        def scorer(path: Path) -> list[float]:
            if path.name.startswith("neg_"):
                return [0.1] * 20
            # Miss one real child clip and one synthetic child clip.
            if path.name in {"real_child_0.wav", "synth_child_0.wav"}:
                return [0.1] * 20
            return [0.99] * 20

        report = evaluate_model(
            EvaluateConfig(
                model_path=str(model),
                dataset_dir=str(dataset_dir),
                output_dir=str(tmp_path / "out"),
                gate=True,
                dry_run=False,
            ),
            scorer=scorer,
        )

        assert report.child_total == 16
        assert report.real_child_total == 8
        assert report.synthetic_child_total == 8
        assert report.real_child_fr_count == 1
        assert report.synthetic_child_fr_count == 1
        assert report.real_child_recall == pytest.approx(0.875)
        assert report.synthetic_child_recall == pytest.approx(0.875)
        # Gate passes because real held-out child evidence exists and meets target.
        assert report.gate_passed is True

    def test_synthetic_only_child_clips_fail_honest_gate(self, tmp_path: Path):
        """Synthetic child clips alone must not count as real held-out child evidence."""
        model = self._make_model(tmp_path)
        dataset_dir = tmp_path / "dataset"
        test_dir = dataset_dir / "test"
        (test_dir / "positive").mkdir(parents=True)
        (test_dir / "negative").mkdir(parents=True)
        clips = []
        for i in range(50):
            name = f"pos_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "normal"})
        for i in range(10):
            name = f"synth_child_{i}.wav"
            self._write_wav(test_dir / "positive" / name, seconds=1.0)
            clips.append({"filename": name, "label": "positive", "style": "synthetic_child"})
        for i in range(10):
            name = f"neg_{i}.wav"
            self._write_wav(test_dir / "negative" / name, seconds=1.0)
            clips.append({"filename": name, "label": "negative", "style": "ambient"})
        (test_dir / "manifest.json").write_text(json.dumps({"clips": clips}))
        (dataset_dir / "manifest.yaml").write_text("format: jarvis-wake-dataset\nversion: 1\n")

        def scorer(path: Path) -> list[float]:
            if path.name.startswith("neg_"):
                return [0.1] * 20
            return [0.99] * 20

        report = evaluate_model(
            EvaluateConfig(
                model_path=str(model),
                dataset_dir=str(dataset_dir),
                output_dir=str(tmp_path / "out"),
                gate=True,
                dry_run=False,
            ),
            scorer=scorer,
        )

        assert report.child_total == 10
        assert report.synthetic_child_total == 10
        assert report.real_child_total == 0
        assert report.gate_passed is False
        assert any("insufficient evidence" in r.lower() for r in report.gate_reasons)
        assert any("synthetic" in r.lower() for r in report.gate_reasons)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
