"""Tests for training module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.wake_word.train import (
    TrainConfig,
    TrainingResult,
    _validate_dataset,
    _write_mock_tflite,
    find_latest_checkpoint,
    train_model,
    validate_checkpoint,
)


class TestTrainConfig:
    """Tests for TrainConfig."""

    def test_default_config(self):
        """Test default configuration values."""
        cfg = TrainConfig(
            dataset_dir="/tmp/dataset",
            output_dir="/tmp/output",
        )
        assert cfg.model_id == "hey_jarvis_family"
        assert cfg.steps == 20000
        assert cfg.batch_size == 64
        assert cfg.learning_rate == 0.001
        assert cfg.negative_class_weight == 10.0
        assert cfg.checkpoint_every == 1000
        assert cfg.max_wall_clock_hours == 5.0
        assert cfg.gpu_memory_limit_mb == 1024
        assert cfg.dry_run is False
        assert cfg.resume_from is None
        assert cfg.seed == 42


class TestDryRunTraining:
    """Tests for dry-run training mode."""

    def create_mock_dataset(self, tmpdir: Path) -> Path:
        """Create a mock prepared dataset."""
        dataset_dir = tmpdir / "dataset"
        dataset_dir.mkdir()

        for split in ["train", "val", "test"]:
            split_dir = dataset_dir / split
            split_dir.mkdir()

            pos_dir = split_dir / "positive"
            neg_dir = split_dir / "negative"
            pos_dir.mkdir()
            neg_dir.mkdir()

            # Create a few mock WAVs
            for i in range(5 if split == "train" else 2):
                wav = pos_dir / f"pos_{i}.wav"
                _write_silence_wav(wav, 2.0)
                sidecar = pos_dir / f"pos_{i}.json"
                sidecar.write_text(json.dumps({"label": "positive"}))

            for i in range(10 if split == "train" else 3):
                wav = neg_dir / f"neg_{i}.wav"
                _write_silence_wav(wav, 2.0)
                sidecar = neg_dir / f"neg_{i}.json"
                sidecar.write_text(json.dumps({"label": "negative"}))

            # Manifest
            manifest = {
                "counts": {"positive": 5 if split == "train" else 2, "negative": 10 if split == "train" else 3},
                "clips": [],
            }
            (split_dir / "manifest.json").write_text(json.dumps(manifest))

        return dataset_dir

    def test_dry_run_training_creates_outputs(self, tmp_path: Path):
        """Test dry-run training creates expected outputs."""
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "train_out"

        cfg = TrainConfig(
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            model_id="test_model",
            steps=1000,
            checkpoint_every=500,
            dry_run=True,
        )

        result = train_model(cfg)

        assert isinstance(result, TrainingResult)
        assert result.output_dir == str(output_dir)
        assert result.steps_completed == 1000
        assert result.final_model is not None
        assert Path(result.final_model).exists()
        assert result.best_checkpoint is not None
        assert Path(result.best_checkpoint).exists()
        assert len(result.checkpoints) == 2  # steps 500, 1000

        # Check mock TFLite files are valid
        assert validate_checkpoint(result.final_model)
        assert validate_checkpoint(result.best_checkpoint)

        # Check config saved
        config_path = Path(output_dir) / "train_config.json"
        assert config_path.exists()
        saved_cfg = json.loads(config_path.read_text())
        assert saved_cfg["model_id"] == "test_model"
        assert saved_cfg["steps"] == 1000

    def test_dry_run_training_metrics(self, tmp_path: Path):
        """Test dry-run training produces mock metrics."""
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "train_out"

        cfg = TrainConfig(
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            dry_run=True,
        )

        result = train_model(cfg)

        assert "train_loss" in result.metrics
        assert "val_loss" in result.metrics
        assert "val_accuracy" in result.metrics
        assert result.metrics["val_accuracy"] > 0.9

    def test_dry_run_training_time(self, tmp_path: Path):
        """Test training time is recorded."""
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "train_out"

        cfg = TrainConfig(
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            dry_run=True,
        )

        result = train_model(cfg)

        assert result.training_time_seconds >= 0
        assert result.training_time_seconds < 10  # Should be very fast for dry-run


class TestDatasetValidation:
    """Tests for dataset validation."""

    def test_validate_dataset_success(self, tmp_path: Path):
        """Test validation passes for valid dataset."""
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()

        for split in ["train", "val", "test"]:
            split_dir = dataset_dir / split
            split_dir.mkdir()
            (split_dir / "positive").mkdir()
            (split_dir / "negative").mkdir()
            (split_dir / "manifest.json").write_text(json.dumps({
                "counts": {"positive": 10, "negative": 20},
                "clips": [],
            }))

        # Should not raise
        _validate_dataset(dataset_dir)

    def test_validate_dataset_missing_split(self, tmp_path: Path):
        """Test validation fails for missing split."""
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()
        (dataset_dir / "train").mkdir()
        (dataset_dir / "val").mkdir()
        # test missing

        with pytest.raises(ValueError, match="Missing manifest"):
            _validate_dataset(dataset_dir)

    def test_validate_dataset_missing_manifest(self, tmp_path: Path):
        """Test validation fails for missing manifest."""
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()

        for split in ["train", "val", "test"]:
            split_dir = dataset_dir / split
            split_dir.mkdir()
            (split_dir / "positive").mkdir()
            (split_dir / "negative").mkdir()

        with pytest.raises(ValueError, match="Missing manifest"):
            _validate_dataset(dataset_dir)

    def test_validate_dataset_no_positives(self, tmp_path: Path):
        """Test validation fails for split with no positives."""
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()

        for split in ["train", "val", "test"]:
            split_dir = dataset_dir / split
            split_dir.mkdir()
            (split_dir / "positive").mkdir()
            (split_dir / "negative").mkdir()
            (split_dir / "manifest.json").write_text(json.dumps({
                "counts": {"positive": 0, "negative": 20},
                "clips": [],
            }))

        with pytest.raises(ValueError, match="No positive clips in train split"):
            _validate_dataset(dataset_dir)


class TestMockTFLite:
    """Tests for mock TFLite file creation."""

    def test_write_mock_tflite(self, tmp_path: Path):
        """Test writing mock TFLite file."""
        path = tmp_path / "model.tflite"
        _write_mock_tflite(path)

        assert path.exists()
        data = path.read_bytes()
        assert len(data) > 8
        assert data[4:8] == b"TFL3"

    def test_validate_checkpoint_valid(self, tmp_path: Path):
        """Test validating a valid mock TFLite."""
        path = tmp_path / "model.tflite"
        _write_mock_tflite(path)

        assert validate_checkpoint(str(path)) is True

    def test_validate_checkpoint_invalid(self, tmp_path: Path):
        """Test validating an invalid file."""
        path = tmp_path / "model.tflite"
        path.write_bytes(b"NOT_TFLITE")

        assert validate_checkpoint(str(path)) is False

    def test_validate_checkpoint_missing(self, tmp_path: Path):
        """Test validating missing file."""
        path = tmp_path / "missing.tflite"

        assert validate_checkpoint(str(path)) is False


class TestCheckpointUtils:
    """Tests for checkpoint utilities."""

    def test_find_latest_checkpoint(self, tmp_path: Path):
        """Test finding latest checkpoint."""
        ckpt_dir = tmp_path / "checkpoints"
        ckpt_dir.mkdir()

        ckpt1 = ckpt_dir / "model_step_1000.tflite"
        ckpt2 = ckpt_dir / "model_step_2000.tflite"
        _write_mock_tflite(ckpt1)
        _write_mock_tflite(ckpt2)

        # Touch with different times
        import time
        time.sleep(0.01)
        ckpt2.touch()

        latest = find_latest_checkpoint(str(ckpt_dir))
        assert latest == str(ckpt2)

    def test_find_latest_checkpoint_empty(self, tmp_path: Path):
        """Test finding latest in empty directory."""
        ckpt_dir = tmp_path / "checkpoints"
        ckpt_dir.mkdir()

        latest = find_latest_checkpoint(str(ckpt_dir))
        assert latest is None


# Helper
def _write_silence_wav(path: Path, duration: float = 1.0) -> None:
    """Write a minimal valid WAV file with silence."""
    import struct

    SAMPLE_RATE = 16000
    num_samples = int(SAMPLE_RATE * duration)
    pcm = b"\x00\x00" * num_samples

    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<I", 16)
    header += struct.pack("<H", 1)
    header += struct.pack("<H", 1)
    header += struct.pack("<I", SAMPLE_RATE)
    header += struct.pack("<I", SAMPLE_RATE * 2)
    header += struct.pack("<H", 2)
    header += struct.pack("<H", 16)
    header += b"data" + struct.pack("<I", len(pcm))

    path.write_bytes(header + pcm)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
