from __future__ import annotations

import importlib.util
import pathlib


def _load():
    import sys

    root = pathlib.Path(__file__).resolve().parents[2]
    name = "benchmark_raven_harness"
    spec = importlib.util.spec_from_file_location(name, root / "scripts/benchmark_raven_harness.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_default_tasks_have_names_and_missions():
    mod = _load()
    tasks = mod.DEFAULT_TASKS
    assert len(tasks) >= 3
    assert all(t.name and t.mission for t in tasks)
    assert len({t.name for t in tasks}) == len(tasks)


def test_summarize_reports_per_runner_rates():
    mod = _load()
    results = [
        mod.BenchmarkResult("raven", "t1", "m", True, 10.0, "completed"),
        mod.BenchmarkResult("raven", "t2", "m", False, 20.0, "failed"),
        mod.BenchmarkResult("opencode", "t1", "kat-coder", True, 5.0, "completed"),
    ]
    summary = mod.summarize(results)
    assert summary["runners"]["raven"]["success_rate"] == 0.5
    assert summary["runners"]["raven"]["avg_elapsed_seconds"] == 15.0
    assert summary["runners"]["opencode"]["success_rate"] == 1.0


def test_parse_args_list_flag():
    mod = _load()
    args = mod.parse_args(["--list"])
    assert args.list is True
