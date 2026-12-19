"""Tests for export module."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from services.wake_word.export import (
    ExportConfig,
    ExportResult,
    _build_manifest,
    _file_hash,
    _is_valid_tflite,
    export_model,
    validate_model_files,
)


class TestExportConfig:
    """Tests for ExportConfig."""

    def test_default_config(self):
        """Test default configuration values."""
        cfg = ExportConfig(
            model_path="/tmp/model.tflite",
            output_dir="/tmp/output",
        )
        assert cfg.model_id == "hey_jarvis_family"
        assert cfg.wake_word == "Hey Jarvis"
        assert cfg.cutoff == 0.97
        assert cfg.window == 5
        assert cfg.sample_rate == 16000
        assert cfg.validate_with_hassmic is True
        assert cfg.hassmic_ref_path is None
        assert cfg.dry_run is False


class TestManifestBuilding:
    """Tests for manifest building."""

    def test_build_manifest_basic(self):
        """Test building basic manifest."""
        cfg = ExportConfig(
            model_path="/tmp/model.tflite",
            output_dir="/tmp/output",
            model_id="hey_jarvis_family",
            wake_word="Hey Jarvis",
            cutoff=0.94,
            window=4,
            sample_rate=16000,
        )

        manifest = _build_manifest(cfg)

        assert manifest["type"] == "micro"
        assert manifest["wake_word"] == "Hey Jarvis"
        assert manifest["author"] == "Household Training Pipeline"
        assert manifest["version"] == 2
        assert manifest["trained_languages"] == ["en"]
        assert manifest["model"] == "hey_jarvis_family.tflite"
        assert manifest["micro"]["probability_cutoff"] == 0.94
        assert manifest["micro"]["feature_step_size"] == 10
        assert manifest["micro"]["sliding_window_size"] == 4
        assert manifest["micro"]["sample_rate"] == 16000
        assert "homehub" in manifest
        assert manifest["homehub"]["source"] == "household_training"

    def test_build_manifest_custom_model_id(self):
        """Test manifest with custom model ID."""
        cfg = ExportConfig(
            model_path="/tmp/model.tflite",
            output_dir="/tmp/output",
            model_id="custom_model",
            wake_word="Custom Wake",
        )

        manifest = _build_manifest(cfg)

        assert manifest["model"] == "custom_model.tflite"
        assert manifest["wake_word"] == "Custom Wake"


class TestExportModel:
    """Tests for export_model function."""

    def create_mock_model(self, tmpdir: Path) -> Path:
        """Create a mock valid TFLite model."""
        model_path = tmpdir / "model.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 1000)
        return model_path

    def test_export_model_dry_run(self, tmp_path: Path):
        """Test export in dry-run mode."""
        model_path = self.create_mock_model(tmp_path)
        output_dir = tmp_path / "export_out"

        cfg = ExportConfig(
            model_path=str(model_path),
            output_dir=str(output_dir),
            model_id="hey_jarvis_family",
            dry_run=True,
        )

        result = export_model(cfg)

        assert isinstance(result, ExportResult)
        assert result.export_dir == str(output_dir)
        assert result.manifest_path == str(output_dir / "hey_jarvis_family.json")
        assert result.model_path == str(output_dir / "hey_jarvis_family.tflite")
        assert result.validation_passed is True  # No hassmic validation in dry-run
        assert result.model_hash != ""
        assert result.manifest_hash != ""

        # Check files exist
        assert Path(result.manifest_path).exists()
        assert Path(result.model_path).exists()
        assert (output_dir / "hey_jarvis_family.tflite.sha256").exists()
        assert (output_dir / "hey_jarvis_family.json.sha256").exists()
        assert (output_dir / "export_metadata.json").exists()

    def test_export_model_validates_tflite(self, tmp_path: Path):
        """Test export validates TFLite file."""
        # Invalid TFLite
        model_path = tmp_path / "model.tflite"
        model_path.write_bytes(b"NOT_TFLITE")
        output_dir = tmp_path / "export_out"

        cfg = ExportConfig(
            model_path=str(model_path),
            output_dir=str(output_dir),
            dry_run=True,
        )

        with pytest.raises(ValueError, match="Invalid TFLite model"):
            export_model(cfg)

    def test_export_model_copies_files(self, tmp_path: Path):
        """Test export copies model and creates manifest."""
        model_path = self.create_mock_model(tmp_path)
        output_dir = tmp_path / "export_out"

        cfg = ExportConfig(
            model_path=str(model_path),
            output_dir=str(output_dir),
            model_id="test_model",
            cutoff=0.91,
            window=4,
            dry_run=True,
        )

        result = export_model(cfg)

        # Check model copied
        exported_model = Path(result.model_path)
        assert exported_model.exists()
        assert exported_model.read_bytes() == model_path.read_bytes()

        # Check manifest content
        manifest = json.loads(Path(result.manifest_path).read_text())
        assert manifest["model"] == "test_model.tflite"
        assert manifest["micro"]["probability_cutoff"] == 0.91
        assert manifest["micro"]["sliding_window_size"] == 4

        # Check SHA256 files
        model_sha = (output_dir / "test_model.tflite.sha256").read_text().strip()
        manifest_sha = (output_dir / "test_model.json.sha256").read_text().strip()
        assert model_sha == result.model_hash
        assert manifest_sha == result.manifest_hash
        assert model_sha == _file_hash(exported_model)
        assert manifest_sha == _file_hash(Path(result.manifest_path))


class TestTFLiteValidation:
    """Tests for TFLite validation."""

    def test_is_valid_tflite_true(self, tmp_path: Path):
        """Test valid TFLite detection."""
        model_path = tmp_path / "model.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)
        assert _is_valid_tflite(model_path) is True

    def test_is_valid_tflite_false_wrong_header(self, tmp_path: Path):
        """Test invalid TFLite detection - wrong header."""
        model_path = tmp_path / "model.tflite"
        # TFL3 must be at bytes 4-8; this has XXXX at bytes 4-8
        model_path.write_bytes(b"\x00\x00\x00\x00XXXX" + b"\x00" * 100)
        assert _is_valid_tflite(model_path) is False

    def test_is_valid_tflite_false_too_short(self, tmp_path: Path):
        """Test invalid TFLite detection - too short."""
        model_path = tmp_path / "model.tflite"
        model_path.write_bytes(b"TFL3")
        assert _is_valid_tflite(model_path) is False

    def test_is_valid_tflite_false_missing(self, tmp_path: Path):
        """Test invalid TFLite detection - missing file."""
        model_path = tmp_path / "missing.tflite"
        assert _is_valid_tflite(model_path) is False


class TestValidateModelFiles:
    """Tests for standalone validate_model_files function."""

    def create_valid_export(self, tmpdir: Path, model_id: str = "hey_jarvis_family") -> Path:
        """Create a valid export directory."""
        export_dir = tmpdir / "export"
        export_dir.mkdir()

        # Model
        model_path = export_dir / f"{model_id}.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 1000)

        # Manifest
        manifest = {
            "type": "micro",
            "wake_word": "Hey Jarvis",
            "model": f"{model_id}.tflite",
            "micro": {
                "probability_cutoff": 0.97,
                "feature_step_size": 10,
                "sliding_window_size": 5,
            },
        }
        manifest_path = export_dir / f"{model_id}.json"
        manifest_path.write_text(json.dumps(manifest, indent=2))

        # SHA256 files
        model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
        manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        (export_dir / f"{model_id}.tflite.sha256").write_text(model_hash)
        (export_dir / f"{model_id}.json.sha256").write_text(manifest_hash)

        return export_dir

    def test_validate_model_files_valid(self, tmp_path: Path):
        """Test validation passes for valid export."""
        export_dir = self.create_valid_export(tmp_path)

        valid, errors = validate_model_files(str(export_dir))
        assert valid is True
        assert errors == []

    def test_validate_model_files_missing_manifest(self, tmp_path: Path):
        """Test validation fails for missing manifest."""
        export_dir = tmp_path / "export"
        export_dir.mkdir()
        model_path = export_dir / "hey_jarvis_family.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("Manifest not found" in e for e in errors)

    def test_validate_model_files_missing_model(self, tmp_path: Path):
        """Test validation fails for missing model."""
        export_dir = tmp_path / "export"
        export_dir.mkdir()
        manifest_path = export_dir / "hey_jarvis_family.json"
        manifest_path.write_text(json.dumps({"type": "micro", "model": "hey_jarvis_family.tflite", "micro": {}}))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("Model not found" in e for e in errors)

    def test_validate_model_files_invalid_json(self, tmp_path: Path):
        """Test validation fails for invalid JSON."""
        export_dir = self.create_valid_export(tmp_path)
        (export_dir / "hey_jarvis_family.json").write_text("not json")

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("not valid JSON" in e for e in errors)

    def test_validate_model_files_wrong_type(self, tmp_path: Path):
        """Test validation fails for wrong manifest type."""
        export_dir = self.create_valid_export(tmp_path)
        manifest = json.loads((export_dir / "hey_jarvis_family.json").read_text())
        manifest["type"] = "wrong"
        (export_dir / "hey_jarvis_family.json").write_text(json.dumps(manifest))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("type must be 'micro'" in e for e in errors)

    def test_validate_model_files_missing_cutoff(self, tmp_path: Path):
        """Test validation fails for missing cutoff."""
        export_dir = self.create_valid_export(tmp_path)
        manifest = json.loads((export_dir / "hey_jarvis_family.json").read_text())
        del manifest["micro"]["probability_cutoff"]
        (export_dir / "hey_jarvis_family.json").write_text(json.dumps(manifest))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("missing probability_cutoff" in e for e in errors)

    def test_validate_model_files_invalid_cutoff(self, tmp_path: Path):
        """Test validation fails for invalid cutoff range."""
        export_dir = self.create_valid_export(tmp_path)
        manifest = json.loads((export_dir / "hey_jarvis_family.json").read_text())
        manifest["micro"]["probability_cutoff"] = 1.5
        (export_dir / "hey_jarvis_family.json").write_text(json.dumps(manifest))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("must be 0-1" in e for e in errors)

    def test_validate_model_files_wrong_feature_step(self, tmp_path: Path):
        """Test validation fails for wrong feature_step_size."""
        export_dir = self.create_valid_export(tmp_path)
        manifest = json.loads((export_dir / "hey_jarvis_family.json").read_text())
        manifest["micro"]["feature_step_size"] = 20
        (export_dir / "hey_jarvis_family.json").write_text(json.dumps(manifest))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("feature_step_size must be 10" in e for e in errors)

    def test_validate_model_files_invalid_window(self, tmp_path: Path):
        """Test validation fails for invalid sliding_window_size."""
        export_dir = self.create_valid_export(tmp_path)
        manifest = json.loads((export_dir / "hey_jarvis_family.json").read_text())
        manifest["micro"]["sliding_window_size"] = 25
        (export_dir / "hey_jarvis_family.json").write_text(json.dumps(manifest))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("sliding_window_size must be 1-20" in e for e in errors)

    def test_validate_model_files_model_mismatch(self, tmp_path: Path):
        """Test validation fails when manifest model field doesn't match file."""
        export_dir = self.create_valid_export(tmp_path)
        manifest = json.loads((export_dir / "hey_jarvis_family.json").read_text())
        manifest["model"] = "other_model.tflite"
        (export_dir / "hey_jarvis_family.json").write_text(json.dumps(manifest))

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("doesn't match expected" in e for e in errors)

    def test_validate_model_files_invalid_tflite(self, tmp_path: Path):
        """Test validation fails for invalid TFLite."""
        export_dir = self.create_valid_export(tmp_path)
        (export_dir / "hey_jarvis_family.tflite").write_bytes(b"NOT_TFLITE")

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("not a valid TFLite" in e for e in errors)

    def test_validate_model_files_size_limits(self, tmp_path: Path):
        """Test validation fails for oversized files."""
        export_dir = self.create_valid_export(tmp_path)
        # Make model > 1 MiB
        big_model = b"\x00\x00\x00\x00TFL3" + b"\x00" * (1024 * 1024)
        (export_dir / "hey_jarvis_family.tflite").write_bytes(big_model)

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("exceeds" in e and "bytes" in e for e in errors)

    def test_validate_model_files_sha256_mismatch(self, tmp_path: Path):
        """Test validation fails for SHA256 mismatch."""
        export_dir = self.create_valid_export(tmp_path)
        # Corrupt SHA256
        (export_dir / "hey_jarvis_family.tflite.sha256").write_text("wrong_hash")

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("SHA256 mismatch" in e for e in errors)

    def test_validate_model_files_missing_sha256(self, tmp_path: Path):
        """Test validation fails for missing SHA256 files."""
        export_dir = self.create_valid_export(tmp_path)
        (export_dir / "hey_jarvis_family.tflite.sha256").unlink()

        valid, errors = validate_model_files(str(export_dir))
        assert valid is False
        assert any("Missing SHA256 file" in e for e in errors)


class TestFileHash:
    """Tests for file hash utility."""

    def test_file_hash_consistent(self, tmp_path: Path):
        """Test hash is consistent."""
        path = tmp_path / "test.txt"
        path.write_bytes(b"hello world")

        h1 = _file_hash(path)
        h2 = _file_hash(path)
        assert h1 == h2
        assert len(h1) == 64


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
