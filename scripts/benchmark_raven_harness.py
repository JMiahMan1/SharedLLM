#!/usr/bin/env python3
"""Harness benchmark: run the same tasks as Raven missions and (optionally)
through opencode on kat-coder, so progress is measured.

Usage examples:
  python scripts/benchmark_raven_harness.py --list
  GATEWAY_URL=http://localhost:8080 INTERNAL_SECRET=... \
    python scripts/benchmark_raven_harness.py --runner raven
  python scripts/benchmark_raven_harness.py --runner opencode --model kat-coder

The script is intentionally dependency-light (stdlib only) so it can run in CI
or on a dev box. It reports one JSON object per task to stdout and writes a
summary JSON file when --output is provided.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class BenchmarkTask:
    name: str
    mission: str
    success_markers: list[str]


DEFAULT_TASKS: list[BenchmarkTask] = [
    BenchmarkTask(
        name="python_cli",
        mission=(
            "Create a Python CLI script named greet.py that takes a --name argument "
            "and prints 'Hello, <name>!'. Verify it runs."
        ),
        success_markers=["greet.py", "Hello"],
    ),
    BenchmarkTask(
        name="fix_bug",
        mission=(
            "Create a file math_bug.py with a function add(a,b) that wrongly returns a-b, "
            "then fix it so it returns a+b, and verify with a small test."
        ),
        success_markers=["def add", "a+b"],
    ),
    BenchmarkTask(
        name="small_refactor",
        mission=(
            "Create utils.py with duplicate code in two functions and refactor it to remove "
            "the duplication while keeping behavior the same. Verify with python."
        ),
        success_markers=["utils.py"],
    ),
]


@dataclass
class BenchmarkResult:
    runner: str
    task: str
    model: str
    success: bool
    elapsed_seconds: float
    status: str
    detail: str = ""


def _http_json(method: str, url: str, payload: dict | None, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body) if body.strip() else {}


def run_raven_task(task: BenchmarkTask, *, gateway_url: str, internal_secret: str, model: str, timeout_s: float) -> BenchmarkResult:
    headers = {"X-Internal-Secret": internal_secret}
    start = time.time()
    create = _http_json(
        "POST",
        f"{gateway_url.rstrip('/')}/api/raven/missions",
        {"query": task.mission, "model": model, "source": "harness-benchmark"},
        headers,
        timeout=30.0,
    )
    mission_id = create.get("id") or create.get("mission_id")
    if not mission_id:
        return BenchmarkResult("raven", task.name, model, False, time.time() - start, "error", f"no mission id in response: {create}")
    deadline = start + timeout_s
    last = create
    while time.time() < deadline:
        time.sleep(5)
        last = _http_json(
            "GET",
            f"{gateway_url.rstrip('/')}/api/raven/missions/{mission_id}",
            None,
            headers,
            timeout=30.0,
        )
        status = str(last.get("status") or "").lower()
        if status in {"completed", "failed", "cancelled", "paused"}:
            result = str(last.get("result") or "")
            ok = status == "completed"
            marker_ok = any(m.lower() in result.lower() for m in task.success_markers) if task.success_markers else ok
            return BenchmarkResult("raven", task.name, model, ok and marker_ok, time.time() - start, status, result[:500])
    return BenchmarkResult("raven", task.name, model, False, time.time() - start, "timeout", str(last.get("status")))


def run_opencode_task(task: BenchmarkTask, *, model: str, timeout_s: float, workdir: str) -> BenchmarkResult:
    start = time.time()
    cmd = ["opencode", "run", "--model", model, "--format", "json", task.mission]
    try:
        proc = subprocess.run(
            cmd,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError:
        return BenchmarkResult("opencode", task.name, model, False, time.time() - start, "error", "opencode CLI not found in PATH")
    except subprocess.TimeoutExpired as e:
        return BenchmarkResult("opencode", task.name, model, False, time.time() - start, "timeout", str(e)[:500])

    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    ok = proc.returncode == 0
    marker_ok = any(m.lower() in out.lower() for m in task.success_markers) if task.success_markers else ok
    status = "completed" if ok else "failed"
    return BenchmarkResult("opencode", task.name, model, ok and marker_ok, time.time() - start, status, out[:500])


def summarize(results: list[BenchmarkResult]) -> dict[str, Any]:
    by_runner: dict[str, dict[str, Any]] = {}
    for r in results:
        bucket = by_runner.setdefault(r.runner, {"total": 0, "success": 0, "elapsed_seconds": 0.0})
        bucket["total"] += 1
        bucket["success"] += 1 if r.success else 0
        bucket["elapsed_seconds"] += r.elapsed_seconds
    for bucket in by_runner.values():
        total = bucket["total"] or 1
        bucket["success_rate"] = bucket["success"] / total
        bucket["avg_elapsed_seconds"] = bucket["elapsed_seconds"] / total
    return {"runners": by_runner, "results": [asdict(r) for r in results]}


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Benchmark Raven harness vs opencode on the same tasks.")
    p.add_argument("--runner", choices=["raven", "opencode", "both"], default="raven")
    p.add_argument("--model", default=os.environ.get("RAVEN_BENCH_MODEL", "").strip())
    p.add_argument("--gateway-url", default=os.environ.get("GATEWAY_URL", "").strip())
    p.add_argument("--internal-secret", default=os.environ.get("INTERNAL_SECRET", "").strip())
    p.add_argument("--timeout-s", type=float, default=float(os.environ.get("RAVEN_BENCH_TIMEOUT_S", "600")))
    p.add_argument("--workdir", default=os.environ.get("RAVEN_BENCH_WORKDIR", os.getcwd()))
    p.add_argument("--output", default=os.environ.get("RAVEN_BENCH_OUTPUT", "").strip())
    p.add_argument("--list", action="store_true", help="List benchmark tasks and exit")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.list:
        print(json.dumps([asdict(t) for t in DEFAULT_TASKS], indent=2))
        return 0

    model = args.model
    results: list[BenchmarkResult] = []
    for task in DEFAULT_TASKS:
        if args.runner in ("raven", "both"):
            if not args.gateway_url:
                print("ERROR: --gateway-url or GATEWAY_URL is required for raven runner", file=sys.stderr)
                return 2
            if not args.internal_secret:
                print("ERROR: --internal-secret or INTERNAL_SECRET is required for raven runner", file=sys.stderr)
                return 2
            if not model:
                print("ERROR: --model or RAVEN_BENCH_MODEL is required", file=sys.stderr)
                return 2
            res = run_raven_task(task, gateway_url=args.gateway_url, internal_secret=args.internal_secret, model=model, timeout_s=args.timeout_s)
            results.append(res)
            print(json.dumps(asdict(res), flush=True))
        if args.runner in ("opencode", "both"):
            if not model:
                print("ERROR: --model or RAVEN_BENCH_MODEL is required (e.g. kat-coder)", file=sys.stderr)
                return 2
            res = run_opencode_task(task, model=model, timeout_s=args.timeout_s, workdir=args.workdir)
            results.append(res)
            print(json.dumps(asdict(res), flush=True))

    summary = summarize(results)
    print(json.dumps({"summary": summary["runners"]}, flush=True))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        print(f"Wrote {args.output}", flush=True)
    return 0 if results and all(r.success for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
