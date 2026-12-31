"""Command-line interface for the wake word training pipeline."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from services.wake_word.dataset import (
    DatasetConfig,
    prepare_dataset,
)
from services.wake_word.evaluate import (
    EvaluateConfig,
    evaluate_model,
)
from services.wake_word.export import (
    ExportConfig,
    export_model,
)
from services.wake_word.publish import (
    PublishConfig,
    publish_model,
)
from services.wake_word.train import (
    TrainConfig,
    train_model,
)

log = logging.getLogger("wake_word.cli")


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _add_dry_run(subparser, help_text: str = "Dry run (no GPU/heavy deps)") -> None:
    """Add --dry-run to a subparser.

    SUPPRESS keeps an explicitly-set top-level --dry-run intact when the
    flag is not repeated after the subcommand name.
    """
    subparser.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help=help_text)


def cmd_prepare(args: argparse.Namespace) -> int:
    """Prepare dataset from wake_voice export."""
    cfg = DatasetConfig(
        export_path=args.export_path,
        output_dir=args.output_dir,
        include_synthetic=args.include_synthetic,
        tts_provider=args.tts_provider,
        tts_base_url=args.tts_base_url,
        synthetic_count=args.synthetic_count,
        child_pitch_semitones=args.child_pitch_semitones,
        child_formant_factor=args.child_formant_factor,
        augmentation=args.augmentation,
        negative_sources=args.negative_sources,
        train_split=args.train_split,
        val_split=args.val_split,
        test_split=args.test_split,
        seed=args.seed,
        dry_run=args.dry_run,
    )
    result = prepare_dataset(cfg)
    print(json.dumps(result.model_dump(), indent=2, default=str))
    return 0


def cmd_train(args: argparse.Namespace) -> int:
    """Train the microWakeWord model."""
    cfg = TrainConfig(
        dataset_dir=args.dataset_dir,
        output_dir=args.output_dir,
        model_id=args.model_id,
        steps=args.steps,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        negative_class_weight=args.negative_class_weight,
        checkpoint_every=args.checkpoint_every,
        max_wall_clock_hours=args.max_wall_clock_hours,
        gpu_memory_limit_mb=args.gpu_memory_limit_mb,
        micro_wakeword_repo=args.micro_wakeword_repo,
        micro_wakeword_commit=args.micro_wakeword_commit,
        dry_run=args.dry_run,
        resume_from=args.resume_from,
        seed=args.seed,
    )
    result = train_model(cfg)
    print(json.dumps(result.model_dump(), indent=2, default=str))
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    """Evaluate a trained model."""
    cfg = EvaluateConfig(
        model_path=args.model_path,
        dataset_dir=args.dataset_dir,
        output_dir=args.output_dir,
        baseline_model_path=args.baseline_model_path,
        cutoff=args.cutoff,
        window=args.window,
        fa_target_per_hour=args.fa_target_per_hour,
        ambient_hours=args.ambient_hours,
        child_recall_target=args.child_recall_target,
        require_real_child=getattr(args, "require_real_child", False),
        gate=args.gate,
        dry_run=args.dry_run,
    )
    result = evaluate_model(cfg)
    print(json.dumps(result.model_dump(), indent=2, default=str))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """Export model to HomeHub format."""
    cfg = ExportConfig(
        model_path=args.model_path,
        output_dir=args.output_dir,
        model_id=args.model_id,
        wake_word=args.wake_word,
        cutoff=args.cutoff,
        window=args.window,
        sample_rate=args.sample_rate,
        validate_with_hassmic=args.validate_with_hassmic,
        hassmic_ref_path=args.hassmic_ref_path,
        dry_run=args.dry_run,
    )
    result = export_model(cfg)
    print(json.dumps(result.model_dump(), indent=2, default=str))
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    """Publish model to HomeHub."""
    cfg = PublishConfig(
        export_dir=args.export_dir,
        homehub_url=args.homehub_url,
        internal_secret=args.internal_secret,
        model_id=args.model_id,
        verify=args.verify,
        dry_run=args.dry_run,
    )
    result = publish_model(cfg)
    print(json.dumps(result.model_dump(), indent=2, default=str))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Show pipeline status for a pipeline output directory."""
    root = Path(args.output_dir)
    if not root.exists():
        print(json.dumps({
            "output_dir": str(root),
            "status": "missing",
            "error": f"Pipeline output directory not found: {root}",
        }, indent=2))
        return 1

    status = {
        "output_dir": str(root),
        "dataset": _status_dataset(root / "dataset"),
        "train": _status_train(root / "train"),
        "evaluate": _status_evaluate(root / "eval"),
        "export": _status_export(root / "export"),
    }
    status["complete"] = all(stage.get("present") for stage in status.values() if isinstance(stage, dict) and "present" in stage)
    print(json.dumps(status, indent=2))
    return 0


def _status_dataset(dataset_dir: Path) -> dict:
    if not dataset_dir.exists():
        return {"present": False, "error": f"Dataset directory not found: {dataset_dir}"}
    splits = {}
    for split in ["train", "val", "test"]:
        split_dir = dataset_dir / split
        manifest_path = split_dir / "manifest.json"
        entry: dict = {"present": split_dir.exists(), "manifest": manifest_path.exists()}
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                entry["counts"] = manifest.get("counts", {})
            except (json.JSONDecodeError, OSError) as exc:
                entry["error"] = f"Could not read manifest: {exc}"
        splits[split] = entry
    return {
        "present": True,
        "manifest": (dataset_dir / "manifest.yaml").exists(),
        "splits": splits,
    }


def _status_train(train_dir: Path) -> dict:
    if not train_dir.exists():
        return {"present": False, "error": f"Training output directory not found: {train_dir}"}
    checkpoints = sorted((train_dir / "checkpoints").glob("model_step_*.tflite")) if (train_dir / "checkpoints").exists() else []
    train_config = train_dir / "train_config.json"
    entry: dict = {
        "present": True,
        "checkpoints": len(checkpoints),
        "latest_checkpoint": str(checkpoints[-1]) if checkpoints else None,
        "train_config": train_config.exists(),
        "final_model": _find_final_model(train_dir),
    }
    return entry


def _find_final_model(train_dir: Path) -> str | None:
    candidates = sorted(p for p in train_dir.glob("*.tflite") if not p.name.startswith("model_step_"))
    return str(candidates[-1]) if candidates else None


def _status_evaluate(eval_dir: Path) -> dict:
    if not eval_dir.exists():
        return {"present": False, "error": f"Evaluation output directory not found: {eval_dir}"}
    report_path = eval_dir / "evaluation_report.json"
    if not report_path.exists():
        return {"present": True, "report": False, "error": f"Evaluation report not found: {report_path}"}
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return {"present": True, "report": False, "error": f"Could not read evaluation report: {exc}"}
    return {
        "present": True,
        "report": True,
        "gate_passed": report.get("gate_passed"),
        "fa_per_hour": report.get("fa_per_hour"),
        "child_recall": report.get("child_recall"),
        "optimal_cutoff": report.get("optimal_cutoff"),
        "optimal_window": report.get("optimal_window"),
    }


def _status_export(export_dir: Path) -> dict:
    if not export_dir.exists():
        return {"present": False, "error": f"Export directory not found: {export_dir}"}
    json_files = sorted(p.name for p in export_dir.glob("*.json"))
    tflite_files = sorted(p.name for p in export_dir.glob("*.tflite"))
    sha_files = sorted(p.name for p in export_dir.glob("*.sha256"))
    export_metadata = export_dir / "export_metadata.json"
    entry: dict = {
        "present": True,
        "manifests": json_files,
        "models": tflite_files,
        "checksums": sha_files,
        "export_metadata": export_metadata.exists(),
    }
    if export_metadata.exists():
        try:
            metadata = json.loads(export_metadata.read_text(encoding="utf-8"))
            entry["validation_passed"] = metadata.get("validation_passed")
        except (json.JSONDecodeError, OSError) as exc:
            entry["error"] = f"Could not read export metadata: {exc}"
    return entry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Wake word training pipeline for household custom models",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    parser.add_argument("--dry-run", action="store_true", help="Dry run (no GPU/heavy deps)")

    sub = parser.add_subparsers(dest="command", required=True)

    # prepare
    p_prepare = sub.add_parser("prepare", help="Prepare dataset from wake_voice export")
    p_prepare.add_argument("--export-path", required=True, help="Path to wake_voice export tar.gz or directory")
    p_prepare.add_argument("--output-dir", required=True, help="Output directory for prepared dataset")
    p_prepare.add_argument("--include-synthetic", action="store_true", help="Generate synthetic positives")
    p_prepare.add_argument("--tts-provider", default="kokoro", choices=["kokoro", "piper", "mock"], help="TTS provider for synthetic")
    p_prepare.add_argument("--tts-base-url", default="http://localhost:8880", help="TTS provider base URL")
    p_prepare.add_argument("--synthetic-count", type=int, default=10000, help="Number of synthetic clips to generate")
    p_prepare.add_argument("--child-pitch-semitones", type=float, default=6.0, help="Pitch shift for child-like voices (semitones)")
    p_prepare.add_argument("--child-formant-factor", type=float, default=1.2, help="Formant shift factor for child-like voices")
    p_prepare.add_argument("--augmentation", action="store_true", help="Apply audio augmentation")
    p_prepare.add_argument("--negative-sources", nargs="+", default=["microwakeword", "household"], help="Negative data sources")
    p_prepare.add_argument("--train-split", type=float, default=0.7, help="Train split ratio")
    p_prepare.add_argument("--val-split", type=float, default=0.15, help="Validation split ratio")
    p_prepare.add_argument("--test-split", type=float, default=0.15, help="Test split ratio")
    p_prepare.add_argument("--seed", type=int, default=42, help="Random seed for deterministic splits")
    _add_dry_run(p_prepare)
    p_prepare.set_defaults(func=cmd_prepare)

    # train
    p_train = sub.add_parser("train", help="Train microWakeWord model")
    p_train.add_argument("--dataset-dir", required=True, help="Prepared dataset directory")
    p_train.add_argument("--output-dir", required=True, help="Output directory for checkpoints/model")
    p_train.add_argument("--model-id", default="hey_jarvis_family", help="Model identifier")
    p_train.add_argument("--steps", type=int, default=20000, help="Training steps")
    p_train.add_argument("--batch-size", type=int, default=64, help="Batch size")
    p_train.add_argument("--learning-rate", type=float, default=0.001, help="Learning rate")
    p_train.add_argument("--negative-class-weight", type=float, default=10.0, help="Weight for negative class")
    p_train.add_argument("--checkpoint-every", type=int, default=1000, help="Checkpoint every N steps")
    p_train.add_argument("--max-wall-clock-hours", type=float, default=5.0, help="Max training time (hours)")
    p_train.add_argument("--gpu-memory-limit-mb", type=int, default=1024, help="GPU memory limit (MB)")
    p_train.add_argument("--micro-wakeword-repo", default="https://github.com/kahrendt/microWakeWord", help="microWakeWord repo URL")
    p_train.add_argument("--micro-wakeword-commit", default="v0.5.0", help="microWakeWord commit/tag")
    p_train.add_argument("--resume-from", help="Resume from checkpoint path")
    p_train.add_argument("--seed", type=int, default=42, help="Random seed")
    _add_dry_run(p_train)
    p_train.set_defaults(func=cmd_train)

    # evaluate
    p_eval = sub.add_parser("evaluate", help="Evaluate trained model")
    p_eval.add_argument("--model-path", required=True, help="Path to trained .tflite model")
    p_eval.add_argument("--dataset-dir", required=True, help="Prepared dataset directory (for held-out test)")
    p_eval.add_argument("--output-dir", required=True, help="Output directory for evaluation report")
    p_eval.add_argument("--baseline-model-path", help="Path to baseline model (e.g., official hey_jarvis) for comparison")
    p_eval.add_argument("--cutoff", type=float, default=0.97, help="Detection cutoff")
    p_eval.add_argument("--window", type=int, default=5, help="Sliding window size")
    p_eval.add_argument("--fa-target-per-hour", type=float, default=0.5, help="Target false accepts per hour")
    p_eval.add_argument("--ambient-hours", type=float, default=24.0, help="Hours of ambient audio for FA evaluation")
    p_eval.add_argument("--child-recall-target", type=float, default=0.8, help="Target child recall")
    p_eval.add_argument("--require-real-child", action="store_true", help="Require held-out real child clips as evidence (synthetic-only child data is insufficient)")
    p_eval.add_argument("--gate", action="store_true", help="Enforce gating criteria (includes real-child evidence requirement)")
    _add_dry_run(p_eval)
    p_eval.set_defaults(func=cmd_evaluate)

    # export
    p_export = sub.add_parser("export", help="Export model to HomeHub format")
    p_export.add_argument("--model-path", required=True, help="Path to trained .tflite model")
    p_export.add_argument("--output-dir", required=True, help="Output directory for export artifacts")
    p_export.add_argument("--model-id", default="hey_jarvis_family", help="Model identifier")
    p_export.add_argument("--wake-word", default="Hey Jarvis", help="Wake word phrase")
    p_export.add_argument("--cutoff", type=float, default=0.97, help="Published probability cutoff")
    p_export.add_argument("--window", type=int, default=5, help="Published sliding window size")
    p_export.add_argument("--sample-rate", type=int, default=16000, help="Sample rate")
    p_export.add_argument("--validate-with-hassmic", action="store_true", help="Validate with hassmic mww_ref")
    p_export.add_argument("--hassmic-ref-path", help="Path to hassmic mww_ref.py for validation")
    _add_dry_run(p_export)
    p_export.set_defaults(func=cmd_export)

    # publish
    p_publish = sub.add_parser("publish", help="Publish model to HomeHub")
    p_publish.add_argument("--export-dir", required=True, help="Export directory with .json and .tflite")
    p_publish.add_argument("--homehub-url", required=True, help="HomeHub base URL")
    p_publish.add_argument("--internal-secret", required=True, help="Internal secret for HomeHub API")
    p_publish.add_argument("--model-id", default="hey_jarvis_family", help="Model identifier")
    p_publish.add_argument("--verify", action="store_true", help="Verify after upload")
    _add_dry_run(p_publish)
    p_publish.set_defaults(func=cmd_publish)

    # status
    p_status = sub.add_parser("status", help="Show pipeline status")
    p_status.add_argument("--output-dir", required=True, help="Root pipeline output directory to inspect")
    p_status.set_defaults(func=cmd_status)

    # run pipeline
    p_run = sub.add_parser("run", help="Run full pipeline (prepare -> train -> evaluate -> export)")
    p_run.add_argument("--export-path", required=True, help="Path to wake_voice export tar.gz or directory")
    p_run.add_argument("--output-dir", required=True, help="Root output directory")
    p_run.add_argument("--model-id", default="hey_jarvis_family", help="Model identifier")
    p_run.add_argument("--publish", action="store_true", help="Also publish to HomeHub")
    p_run.add_argument("--homehub-url", help="HomeHub base URL (required if --publish)")
    p_run.add_argument("--internal-secret", help="Internal secret (required if --publish)")
    p_run.add_argument("--gate", action="store_true", help="Enforce evaluation gating")
    _add_dry_run(p_run)
    p_run.set_defaults(func=lambda args: cmd_run_pipeline(args, parser))

    args = parser.parse_args(argv)
    setup_logging(args.verbose)

    # Pass dry_run to subcommands that support it
    if hasattr(args, "func"):
        return args.func(args)
    parser.print_help()
    return 1


def cmd_run_pipeline(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Run the full pipeline end-to-end."""
    root = Path(args.output_dir)
    root.mkdir(parents=True, exist_ok=True)

    # Prepare
    log.info("=== Stage 1: Prepare dataset ===")
    prepare_cfg = DatasetConfig(
        export_path=args.export_path,
        output_dir=str(root / "dataset"),
        include_synthetic=True,
        tts_provider="mock",  # Use mock for pipeline dry-run
        synthetic_count=1000,
        child_pitch_semitones=6.0,
        child_formant_factor=1.2,
        augmentation=True,
        negative_sources=["microwakeword", "household"],
        train_split=0.7,
        val_split=0.15,
        test_split=0.15,
        seed=42,
        dry_run=args.dry_run,
    )
    prepare_result = prepare_dataset(prepare_cfg)
    log.info("Dataset prepared: %s", prepare_result.summary)

    # Train
    log.info("=== Stage 2: Train model ===")
    train_cfg = TrainConfig(
        dataset_dir=str(root / "dataset"),
        output_dir=str(root / "train"),
        model_id=args.model_id,
        steps=20000 if not args.dry_run else 10,
        batch_size=64,
        learning_rate=0.001,
        negative_class_weight=10.0,
        checkpoint_every=1000,
        max_wall_clock_hours=5.0,
        gpu_memory_limit_mb=1024,
        dry_run=args.dry_run,
        seed=42,
    )
    train_result = train_model(train_cfg)
    log.info("Training complete: %s", train_result.best_checkpoint)

    # Evaluate
    log.info("=== Stage 3: Evaluate model ===")
    eval_cfg = EvaluateConfig(
        model_path=train_result.best_checkpoint,
        dataset_dir=str(root / "dataset"),
        output_dir=str(root / "eval"),
        cutoff=0.97,
        window=5,
        fa_target_per_hour=0.5,
        ambient_hours=24.0,
        child_recall_target=0.8,
        gate=args.gate,
        dry_run=args.dry_run,
    )
    eval_result = evaluate_model(eval_cfg)
    log.info("Evaluation complete: passed=%s", eval_result.gate_passed)

    if args.gate and not eval_result.gate_passed:
        log.error("Evaluation gate failed, stopping pipeline")
        return 1

    # Export
    log.info("=== Stage 4: Export model ===")
    export_cfg = ExportConfig(
        model_path=train_result.best_checkpoint,
        output_dir=str(root / "export"),
        model_id=args.model_id,
        wake_word="Hey Jarvis",
        cutoff=eval_result.optimal_cutoff,
        window=eval_result.optimal_window,
        sample_rate=16000,
        validate_with_hassmic=True,
        dry_run=args.dry_run,
    )
    export_result = export_model(export_cfg)
    log.info("Export complete: %s", export_result.export_dir)

    # Publish (optional)
    if args.publish:
        if not args.homehub_url or not args.internal_secret:
            log.error("--homehub-url and --internal-secret required for --publish")
            return 1
        log.info("=== Stage 5: Publish model ===")
        publish_cfg = PublishConfig(
            export_dir=export_result.export_dir,
            homehub_url=args.homehub_url,
            internal_secret=args.internal_secret,
            model_id=args.model_id,
            verify=True,
            dry_run=args.dry_run,
        )
        publish_result = publish_model(publish_cfg)
        log.info("Publish complete: %s", publish_result.status)

    return 0


if __name__ == "__main__":
    sys.exit(main())
