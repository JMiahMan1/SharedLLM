"""Tests for CLI module."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from services.wake_word.cli import (
    cmd_evaluate,
    cmd_export,
    cmd_prepare,
    cmd_publish,
    cmd_run_pipeline,
    cmd_status,
    cmd_train,
    main,
)
from services.wake_word.dataset import DatasetConfig, _write_silence_wav
from services.wake_word.evaluate import EvaluateConfig
from services.wake_word.export import ExportConfig
from services.wake_word.publish import PublishConfig
from services.wake_word.train import TrainConfig


class TestCLIHelpers:
    """Tests for CLI helper functions."""

    def test_write_silence_wav(self, tmp_path: Path):
        """Test writing silence WAV for test fixtures."""
        wav_path = tmp_path / "test.wav"
        _write_silence_wav(wav_path, 1.0)

        assert wav_path.exists()
        data = wav_path.read_bytes()
        assert data[:4] == b"RIFF"
        assert data[8:12] == b"WAVE"


class TestCmdPrepare:
    """Tests for prepare command."""

    def create_mock_export(self, tmpdir: Path) -> Path:
        """Create a mock wake_voice export tar.gz."""
        import tarfile

        export_dir = tmpdir / "export_root"
        export_dir.mkdir()

        person_dir = export_dir / "hey_jarvis" / "alice" / "normal"
        person_dir.mkdir(parents=True)
        for i in range(2):
            wav = person_dir / f"20260101T120000{i}Zabc123.wav"
            _write_silence_wav(wav, 2.0)
            sidecar = person_dir / f"20260101T120000{i}Zabc123.json"
            sidecar.write_text(json.dumps({
                "person": "alice", "label": "positive", "style": "normal",
                "room": "living_room", "device": "echo_1", "source": "recorder",
                "created_at": "2026-01-01T12:00:00Z", "seconds": 2.0,
            }))

        neg_dir = export_dir / "negative_household"
        neg_dir.mkdir()
        wav = neg_dir / "household-001.wav"
        _write_silence_wav(wav, 2.0)
        sidecar = neg_dir / "household-001.json"
        sidecar.write_text(json.dumps({
            "person": "household", "label": "negative", "style": "household",
            "room": "kitchen", "device": "recorder", "source": "recorder",
            "created_at": "2026-01-01T12:00:00Z", "seconds": 2.0,
        }))

        tar_path = tmpdir / "wake_voice.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(export_dir, arcname=".")

        return tar_path

    @patch("services.wake_word.cli.prepare_dataset")
    def test_cmd_prepare_calls_prepare_dataset(self, mock_prepare, tmp_path: Path):
        """Test cmd_prepare calls prepare_dataset with correct config."""
        export_path = self.create_mock_export(tmp_path)
        output_dir = tmp_path / "dataset_out"

        # Mock return value
        mock_result = MagicMock()
        mock_result.model_dump.return_value = {"output_dir": str(output_dir), "summary": {}}
        mock_prepare.return_value = mock_result

        # Create args namespace
        args = argparse.Namespace(
            export_path=str(export_path),
            output_dir=str(output_dir),
            include_synthetic=False,
            tts_provider="mock",
            tts_base_url="http://localhost:8880",
            synthetic_count=10000,
            child_pitch_semitones=6.0,
            child_formant_factor=1.2,
            augmentation=False,
            negative_sources=["microwakeword", "household"],
            train_split=0.7,
            val_split=0.15,
            test_split=0.15,
            seed=42,
            dry_run=True,
        )
        result = cmd_prepare(args)

        assert result == 0
        mock_prepare.assert_called_once()
        called_cfg = mock_prepare.call_args[0][0]
        assert isinstance(called_cfg, DatasetConfig)
        assert called_cfg.export_path == str(export_path)
        assert called_cfg.output_dir == str(output_dir)
        assert called_cfg.dry_run is True


class TestCmdTrain:
    """Tests for train command."""

    def create_mock_dataset(self, tmpdir: Path) -> Path:
        """Create a mock prepared dataset."""
        dataset_dir = tmpdir / "dataset"
        dataset_dir.mkdir()

        for split in ["train", "val", "test"]:
            split_dir = dataset_dir / split
            split_dir.mkdir()
            (split_dir / "positive").mkdir()
            (split_dir / "negative").mkdir()
            (split_dir / "manifest.json").write_text(json.dumps({
                "counts": {"positive": 10, "negative": 20}, "clips": []
            }))

        return dataset_dir

    @patch("services.wake_word.cli.train_model")
    def test_cmd_train_calls_train_model(self, mock_train, tmp_path: Path):
        """Test cmd_train calls train_model with correct config."""
        dataset_dir = self.create_mock_dataset(tmp_path)
        output_dir = tmp_path / "train_out"

        mock_result = MagicMock()
        mock_result.model_dump.return_value = {"output_dir": str(output_dir), "best_checkpoint": "model.tflite"}
        mock_train.return_value = mock_result

        args = argparse.Namespace(
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            model_id="hey_jarvis_family",
            steps=20000,
            batch_size=64,
            learning_rate=0.001,
            negative_class_weight=10.0,
            checkpoint_every=1000,
            max_wall_clock_hours=5.0,
            gpu_memory_limit_mb=1024,
            micro_wakeword_repo="https://github.com/kahrendt/microWakeWord",
            micro_wakeword_commit="v0.5.0",
            resume_from=None,
            seed=42,
            dry_run=True,
        )
        result = cmd_train(args)

        assert result == 0
        mock_train.assert_called_once()
        called_cfg = mock_train.call_args[0][0]
        assert isinstance(called_cfg, TrainConfig)
        assert called_cfg.dataset_dir == str(dataset_dir)
        assert called_cfg.dry_run is True


class TestCmdEvaluate:
    """Tests for evaluate command."""

    @patch("services.wake_word.cli.evaluate_model")
    def test_cmd_evaluate_calls_evaluate_model(self, mock_eval, tmp_path: Path):
        """Test cmd_evaluate calls evaluate_model with correct config."""
        model_path = tmp_path / "model.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()
        output_dir = tmp_path / "eval_out"

        mock_result = MagicMock()
        mock_result.model_dump.return_value = {"gate_passed": True}
        mock_eval.return_value = mock_result

        args = argparse.Namespace(
            model_path=str(model_path),
            dataset_dir=str(dataset_dir),
            output_dir=str(output_dir),
            baseline_model_path=None,
            cutoff=0.97,
            window=5,
            fa_target_per_hour=0.5,
            ambient_hours=24.0,
            child_recall_target=0.8,
            gate=True,
            dry_run=True,
        )
        result = cmd_evaluate(args)

        assert result == 0
        mock_eval.assert_called_once()
        called_cfg = mock_eval.call_args[0][0]
        assert isinstance(called_cfg, EvaluateConfig)
        assert called_cfg.model_path == str(model_path)
        assert called_cfg.gate is True


class TestCmdExport:
    """Tests for export command."""

    @patch("services.wake_word.cli.export_model")
    def test_cmd_export_calls_export_model(self, mock_export, tmp_path: Path):
        """Test cmd_export calls export_model with correct config."""
        model_path = tmp_path / "model.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)
        output_dir = tmp_path / "export_out"

        mock_result = MagicMock()
        mock_result.model_dump.return_value = {"export_dir": str(output_dir), "validation_passed": True}
        mock_export.return_value = mock_result

        args = argparse.Namespace(
            model_path=str(model_path),
            output_dir=str(output_dir),
            model_id="hey_jarvis_family",
            wake_word="Hey Jarvis",
            cutoff=0.97,
            window=5,
            sample_rate=16000,
            validate_with_hassmic=True,
            hassmic_ref_path=None,
            dry_run=True,
        )
        result = cmd_export(args)

        assert result == 0
        mock_export.assert_called_once()
        called_cfg = mock_export.call_args[0][0]
        assert isinstance(called_cfg, ExportConfig)
        assert called_cfg.model_path == str(model_path)


class TestCmdPublish:
    """Tests for publish command."""

    @patch("services.wake_word.cli.publish_model")
    def test_cmd_publish_calls_publish_model(self, mock_publish, tmp_path: Path):
        """Test cmd_publish calls publish_model with correct config."""
        export_dir = tmp_path / "export"
        export_dir.mkdir()

        mock_result = MagicMock()
        mock_result.model_dump.return_value = {"status": "success"}
        mock_publish.return_value = mock_result

        args = argparse.Namespace(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
            model_id="hey_jarvis_family",
            verify=True,
            dry_run=True,
        )
        result = cmd_publish(args)

        assert result == 0
        mock_publish.assert_called_once()
        called_cfg = mock_publish.call_args[0][0]
        assert isinstance(called_cfg, PublishConfig)
        assert called_cfg.export_dir == str(export_dir)
        assert called_cfg.homehub_url == "http://homehub:8123"


class TestCmdRunPipeline:
    """Tests for run pipeline command."""

    def create_full_mock_setup(self, tmpdir: Path) -> dict:
        """Create full mock setup for pipeline test."""
        export_path = tmpdir / "wake_voice.tar.gz"
        export_path.write_bytes(b"mock")  # Will be mocked anyway

        return {
            "export_path": str(export_path),
            "output_dir": str(tmpdir / "pipeline_out"),
        }

    @patch("services.wake_word.cli.prepare_dataset")
    @patch("services.wake_word.cli.train_model")
    @patch("services.wake_word.cli.evaluate_model")
    @patch("services.wake_word.cli.export_model")
    def test_cmd_run_pipeline_dry_run(
        self, mock_export, mock_eval, mock_train, mock_prepare, tmp_path: Path
    ):
        """Test cmd_run_pipeline runs all stages in dry-run."""
        setup = self.create_full_mock_setup(tmp_path)

        # Mock all stage results
        mock_prepare.return_value = MagicMock(
            summary={"total_clips": 100},
            output_dir=str(tmp_path / "pipeline_out" / "dataset"),
        )
        mock_train.return_value = MagicMock(
            best_checkpoint=str(tmp_path / "pipeline_out" / "train" / "model.tflite"),
            output_dir=str(tmp_path / "pipeline_out" / "train"),
        )
        mock_eval.return_value = MagicMock(
            gate_passed=True,
            optimal_cutoff=0.94,
            optimal_window=4,
            output_dir=str(tmp_path / "pipeline_out" / "eval"),
        )
        mock_export.return_value = MagicMock(
            export_dir=str(tmp_path / "pipeline_out" / "export"),
        )

        class Args:
            export_path = setup["export_path"]
            output_dir = setup["output_dir"]
            model_id = "hey_jarvis_family"
            publish = False
            homehub_url = None
            internal_secret = None
            gate = True
            dry_run = True
            verbose = False

        args = Args()
        result = cmd_run_pipeline(args, MagicMock())

        assert result == 0
        mock_prepare.assert_called_once()
        mock_train.assert_called_once()
        mock_eval.assert_called_once()
        mock_export.assert_called_once()

    @patch("services.wake_word.cli.prepare_dataset")
    @patch("services.wake_word.cli.train_model")
    @patch("services.wake_word.cli.evaluate_model")
    @patch("services.wake_word.cli.export_model")
    def test_cmd_run_pipeline_gate_failure(
        self, mock_export, mock_eval, mock_train, mock_prepare, tmp_path: Path
    ):
        """Test cmd_run_pipeline stops on gate failure."""
        setup = self.create_full_mock_setup(tmp_path)

        mock_prepare.return_value = MagicMock(summary={}, output_dir="dataset")
        mock_train.return_value = MagicMock(best_checkpoint="model.tflite", output_dir="train")
        mock_eval.return_value = MagicMock(gate_passed=False, optimal_cutoff=0.97, optimal_window=5)

        class Args:
            export_path = setup["export_path"]
            output_dir = setup["output_dir"]
            model_id = "hey_jarvis_family"
            publish = False
            homehub_url = None
            internal_secret = None
            gate = True
            dry_run = True
            verbose = False

        args = Args()
        result = cmd_run_pipeline(args, MagicMock())

        assert result == 1  # Should fail
        mock_export.assert_not_called()

    @patch("services.wake_word.cli.prepare_dataset")
    @patch("services.wake_word.cli.train_model")
    @patch("services.wake_word.cli.evaluate_model")
    @patch("services.wake_word.cli.export_model")
    @patch("services.wake_word.cli.publish_model")
    def test_cmd_run_pipeline_with_publish(
        self, mock_publish, mock_export, mock_eval, mock_train, mock_prepare, tmp_path: Path
    ):
        """Test cmd_run_pipeline with publish stage."""
        setup = self.create_full_mock_setup(tmp_path)

        mock_prepare.return_value = MagicMock(summary={}, output_dir="dataset")
        mock_train.return_value = MagicMock(best_checkpoint="model.tflite", output_dir="train")
        mock_eval.return_value = MagicMock(gate_passed=True, optimal_cutoff=0.94, optimal_window=4)
        mock_export.return_value = MagicMock(export_dir="export")
        mock_publish.return_value = MagicMock(status="success")

        class Args:
            export_path = setup["export_path"]
            output_dir = setup["output_dir"]
            model_id = "hey_jarvis_family"
            publish = True
            homehub_url = "http://homehub:8123"
            internal_secret = "secret123"
            gate = True
            dry_run = True
            verbose = False

        args = Args()
        result = cmd_run_pipeline(args, MagicMock())

        assert result == 0
        mock_publish.assert_called_once()


class TestMainEntryPoint:
    """Tests for main entry point."""

    def test_main_no_args_shows_help(self, capsys):
        """Test main with no args shows help."""
        with pytest.raises(SystemExit):
            main([])

    def test_main_invalid_command(self, capsys):
        """Test main with invalid command."""
        with pytest.raises(SystemExit):
            main(["invalid_command"])

    @patch("services.wake_word.cli.cmd_prepare")
    def test_main_prepare_command(self, mock_prepare):
        """Test main routes to cmd_prepare."""
        mock_prepare.return_value = 0
        result = main(["--dry-run", "prepare", "--export-path", "x.tar.gz", "--output-dir", "out"])
        assert result == 0
        mock_prepare.assert_called_once()

    @patch("services.wake_word.cli.cmd_train")
    def test_main_train_command(self, mock_train):
        """Test main routes to cmd_train."""
        mock_train.return_value = 0
        result = main(["--dry-run", "train", "--dataset-dir", "ds", "--output-dir", "out"])
        assert result == 0
        mock_train.assert_called_once()


class TestStatus:
    """Tests for status command."""

    def test_status_missing_output_dir_returns_1(self, tmp_path: Path, capsys):
        """Missing output dir -> exit 1 with error payload."""
        result = cmd_status(argparse.Namespace(output_dir=str(tmp_path / "nope")))
        out = capsys.readouterr().out
        payload = json.loads(out)
        assert result == 1
        assert payload["status"] == "missing"
        assert "not found" in payload["error"]

    def test_status_reports_stages_and_marks_complete(self, tmp_path: Path, capsys):
        """A full dry-run pipeline tree reports every stage present."""
        import tarfile

        from services.wake_word.dataset import DatasetConfig, prepare_dataset
        from services.wake_word.evaluate import EvaluateConfig, evaluate_model
        from services.wake_word.export import ExportConfig, export_model
        from services.wake_word.train import TrainConfig, train_model

        # Build a fixture with one group per region so all splits end non-empty:
        # alice|normal(2) bob|quiet(2) alice|positive_phone(1) alice|excited(1) + household neg(1)
        export_dir = tmp_path / "export_root"
        pos_person = export_dir / "hey_jarvis" / "alice" / "normal"
        pos_person.mkdir(parents=True)
        for i in range(2):
            wav = pos_person / f"20260101T120000{i}Zabc123.wav"
            _write_silence_wav(wav, 2.0)
            (pos_person / f"20260101T120000{i}Zabc123.json").write_text(json.dumps({
                "person": "alice", "label": "positive", "style": "normal",
                "room": "living_room", "device": "echo_1", "source": "recorder",
                "created_at": "2026-01-01T12:00:00Z", "seconds": 2.0,
            }))
        pos_person2 = export_dir / "hey_jarvis" / "bob" / "quiet"
        pos_person2.mkdir(parents=True)
        for i in range(2):
            wav = pos_person2 / f"20260101T120000{i}Zbob123.wav"
            _write_silence_wav(wav, 2.0)
            (pos_person2 / f"20260101T120000{i}Zbob123.json").write_text(json.dumps({
                "person": "bob", "label": "positive", "style": "quiet",
                "room": "bedroom", "device": "echo_1", "source": "recorder",
                "created_at": "2026-01-01T12:00:00Z", "seconds": 2.0,
            }))
        phone_dir = export_dir / "positive_phone"
        phone_dir.mkdir(parents=True)
        wav = phone_dir / "alice-20260101T120000Zdef456.wav"
        _write_silence_wav(wav, 2.0)
        (phone_dir / "alice-20260101T120000Zdef456.json").write_text(json.dumps({
            "person": "alice", "label": "positive", "style": "positive_phone",
            "room": "", "device": "phone", "source": "phone",
            "created_at": "2026-01-01T12:00:00Z", "seconds": 2.0,
        }))
        neg_dir = export_dir / "negative_household"
        neg_dir.mkdir(parents=True)
        wav = neg_dir / "household-20260101T120000Zghi789.wav"
        _write_silence_wav(wav, 2.0)
        (neg_dir / "household-20260101T120000Zghi789.json").write_text(json.dumps({
            "person": "household", "label": "negative", "style": "household",
            "room": "kitchen", "device": "recorder", "source": "recorder",
            "created_at": "2026-01-01T12:00:00Z", "seconds": 2.0,
        }))
        export_path = tmp_path / "export.tar.gz"
        with tarfile.open(export_path, "w:gz") as tar:
            tar.add(export_dir, arcname=".")

        root = tmp_path / "pipeline"
        dataset_dir = root / "dataset"
        prepare_dataset(DatasetConfig(
            export_path=str(export_path),
            output_dir=str(dataset_dir),
            include_synthetic=False,
            dry_run=True,
        ))
        train_dir = root / "train"
        train = train_model(TrainConfig(
            dataset_dir=str(dataset_dir),
            output_dir=str(train_dir),
            steps=10,
            checkpoint_every=5,
            dry_run=True,
        ))
        eval_dir = root / "eval"
        evaluate_model(EvaluateConfig(
            model_path=train.best_checkpoint,
            dataset_dir=str(dataset_dir),
            output_dir=str(eval_dir),
            gate=False,
            dry_run=True,
        ))
        export_dir = root / "export"
        export_model(ExportConfig(
            model_path=train.best_checkpoint,
            output_dir=str(export_dir),
            validate_with_hassmic=False,
            dry_run=True,
        ))

        result = cmd_status(argparse.Namespace(output_dir=str(root)))
        out = capsys.readouterr().out
        payload = json.loads(out)

        assert result == 0
        assert payload["dataset"]["present"] is True
        assert payload["dataset"]["manifest"] is True
        assert payload["train"]["present"] is True
        assert payload["train"]["train_config"] is True
        assert payload["train"]["final_model"] is not None
        assert payload["evaluate"]["present"] is True
        assert payload["evaluate"]["report"] is True
        assert payload["export"]["present"] is True
        assert payload["export"]["export_metadata"] is True
        assert payload["complete"] is True

    def test_status_incomplete_tree_not_complete(self, tmp_path: Path, capsys):
        """An incomplete tree reports complete=False."""
        result = cmd_status(argparse.Namespace(output_dir=str(tmp_path)))
        payload = json.loads(capsys.readouterr().out)
        assert result == 0
        assert payload["complete"] is False
        assert payload["dataset"]["present"] is False
        assert payload["train"]["present"] is False


class TestDryRunSubcommandFlag:
    """Tests for --dry-run being accepted after the subcommand name."""

    @patch("services.wake_word.cli.cmd_prepare")
    def test_dry_run_after_subcommand_is_accepted(self, mock_prepare):
        """`--dry-run` after the subcommand must not be rejected."""
        mock_prepare.return_value = 0
        result = main(["prepare", "--export-path", "x.tar.gz", "--output-dir", "out", "--dry-run"])
        assert result == 0
        mock_prepare.assert_called_once()
        called_args = mock_prepare.call_args[0][0]
        assert called_args.dry_run is True

    @patch("services.wake_word.cli.cmd_run_pipeline")
    def test_dry_run_after_run_subcommand_is_accepted(self, mock_run):
        """The documented `run ... --dry-run` form must parse."""
        mock_run.return_value = 0
        result = main(["run", "--export-path", "x.tar.gz", "--output-dir", "out", "--dry-run"])
        assert result == 0
        mock_run.assert_called_once()
        called_args = mock_run.call_args[0][0]
        assert called_args.dry_run is True

    @patch("services.wake_word.cli.cmd_train")
    def test_top_level_dry_run_still_applies(self, mock_train):
        """The legacy top-level `--dry-run` form keeps working."""
        mock_train.return_value = 0
        result = main(["--dry-run", "train", "--dataset-dir", "ds", "--output-dir", "out"])
        assert result == 0
        called_args = mock_train.call_args[0][0]
        assert called_args.dry_run is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
