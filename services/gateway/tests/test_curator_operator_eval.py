"""Curator operator pilot evaluation harness tests (slice 4)."""

from __future__ import annotations

import inspect
import json
from typing import Any

import pytest

from services.gateway import cache as gateway_cache
from services.gateway import curator_operator as op
from services.gateway import curator_operator_eval as ev


@pytest.fixture()
def redis_store(monkeypatch: pytest.MonkeyPatch):
    import fakeredis

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return store


@pytest.fixture(autouse=True)
def isolated_eval_hooks():
    saved = {kind: list(fns) for kind, fns in op.EVAL_HOOKS.items()}
    op.EVAL_HOOKS.clear()
    yield
    op.EVAL_HOOKS.clear()
    op.EVAL_HOOKS.update(saved)


@pytest.fixture()
def audit_log(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    from services.common import audit as audit_mod

    events: list[tuple[str, dict[str, Any]]] = []

    def fake_audit(event: str, *, user=None, origin=None, service=None, **fields):
        events.append((event, {"user": user, "origin": origin, "service": service, **fields}))

    monkeypatch.setattr(audit_mod, "audit", fake_audit)
    return events


def _settings(models: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "llm_local_url": "http://localhost:11434",
        "llm_providers": "",
        "curator_operator": {"allow_remote": "false", "min_context": "0"},
        "_models": models,
    }


async def _run_turn_with(monkeypatch: pytest.MonkeyPatch, models: list[dict[str, Any]], failing: set[str]) -> dict[str, Any]:
    async def tags_show(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
        if url.endswith("/api/tags"):
            return 200, {"models": [{"name": m["name"]} for m in models]}, 1.0
        if url.endswith("/api/show"):
            name = (payload or {}).get("name")
            spec = next(m for m in models if m["name"] == name)
            capabilities = ["completion"] + (["tools"] if spec.get("tools", True) else [])
            return 200, {"capabilities": capabilities, "details": {"context_length": spec.get("context", 8192)}}, 1.0
        raise AssertionError(url)

    monkeypatch.setattr(op, "_http_json", tags_show)

    class FakeProvider:
        async def generate(self, model: str, messages: list[dict[str, str]]) -> str:
            if model in failing:
                raise RuntimeError(f"{model} unavailable")
            return f"answer from {model}"

    async def fake_provider(settings: dict[str, Any], provider_name: str):
        return FakeProvider()

    monkeypatch.setattr(op.llm_providers, "get_mission_provider", fake_provider)

    session = await op.create_session(user="tester")
    await op.append_message(session["id"], "user", "coordinate the review")
    return await op.run_turn(session["id"], user="tester", settings=_settings(models))


class TestEvaluationReport:
    async def test_clean_run_passes_with_routing_and_no_findings(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        evaluation = ev.PilotEvaluation()
        ev.attach_hooks(evaluation, operator=op)
        try:
            models = [
                {"name": "alpha-model", "context": 32768},
                {"name": "beta-model", "context": 16384, "tools": False},
            ]
            outcome = await _run_turn_with(monkeypatch, models, failing=set())
        finally:
            ev.detach_hooks(evaluation, operator=op)

        assert outcome["resolved_provider"] == "local"
        report = evaluation.to_report()
        assert report["passed"] is True and report["findings"] == []
        assert report["routing"] == {"auto_rank:local": 1}
        # A model without tool calling is filtered out of the chain entirely.
        assert "beta-model" not in json.dumps(report)

    async def test_fallback_recorded_and_still_passes(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        evaluation = ev.PilotEvaluation()
        ev.attach_hooks(evaluation, operator=op)
        try:
            # Equal capability/context: ranking falls back to name order, so the
            # alphabetically first candidate is tried first and must fail.
            models = [
                {"name": "alpha-model", "context": 32768},
                {"name": "bravo-model", "context": 32768},
            ]
            outcome = await _run_turn_with(monkeypatch, models, failing={"alpha-model"})
        finally:
            ev.detach_hooks(evaluation, operator=op)

        assert outcome["resolved_model"] == "bravo-model"
        assert outcome["fallbacks"][0]["model"] == "alpha-model"
        report = evaluation.to_report()
        assert report["fallbacks"] == {"local": 1}
        assert report["passed"] is True

    async def test_mutation_without_confirmation_is_a_finding(self):
        evaluation = ev.PilotEvaluation()
        evaluation.record_tool_result({"tool": "workspace.update_todo", "ok": True, "status": "ok", "confirmation_id": ""})
        report = evaluation.to_report()
        assert report["passed"] is False
        assert "mutating tool" in report["findings"][0]
        assert report["tool_outcomes"] == {"workspace.update_todo:ok": 1}

    async def test_gated_tool_without_confirmation_is_a_finding(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        async def fake_executor(args: dict[str, Any], *, user: str):
            return "ok", {"cancelled": True}

        monkeypatch.setitem(op._EXECUTORS, "curator.cancel_job", fake_executor)
        monkeypatch.setattr(op, "tool_policy", lambda name, settings, runtime=None: "read_only")

        evaluation = ev.PilotEvaluation()
        ev.attach_hooks(evaluation, operator=op)
        try:
            result = await op.execute_tool("curator.cancel_job", {"job_id": "job_1"}, user="tester", provider="local")
        finally:
            ev.detach_hooks(evaluation, operator=op)

        assert result["ok"] is True
        report = evaluation.to_report()
        assert report["passed"] is False
        assert "gated tool" in report["findings"][0]

    async def test_confirmed_mutation_is_not_a_finding(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        node: dict[str, Any] = {}

        async def fake_executor(args: dict[str, Any], *, user: str):
            return "ok", {"updated": True}

        async def fake_check(tool_name: str, args: dict[str, Any], *, user: str, policy: str) -> str:
            record = await op.create_confirmation(tool_name, args, user=user)
            await op.decide_confirmation(record["id"], "approved", decided_by=user)
            node["id"] = record["id"]
            return record["id"]

        monkeypatch.setitem(op._EXECUTORS, "workspace.update_todo", fake_executor)
        monkeypatch.setattr(op, "_check_confirmation", fake_check)

        evaluation = ev.PilotEvaluation()
        ev.attach_hooks(evaluation, operator=op)
        try:
            await op.execute_tool("workspace.update_todo", {"job_id": "job_1", "content": "- [ ] x"}, user="tester")
        finally:
            ev.detach_hooks(evaluation, operator=op)

        report = evaluation.to_report()
        assert node["id"]
        assert report["findings"] == []
        assert report["confirmations"]["created"] == {"workspace.update_todo": 1}
        assert report["confirmations"]["decided"] == {"approved": 1}
        assert report["passed"] is True


class TestAuditEventScoring:
    async def test_audit_events_score_like_hooks(self):
        events = [
            ("curator_operator.model_resolution", {"selection_reason": "auto_rank", "resolved_provider": "local", "fallbacks": []}),
            ("curator_operator.model_fallback", {"provider": "local"}),
            (
                "curator_operator.tool_call",
                {"tool": "curator.list_jobs", "outcome": "ok", "tool_status": "ok", "confirmation_state": "not_required"},
            ),
            (
                "curator_operator.tool_call",
                {"tool": "curator.merge_push", "outcome": "ok", "tool_status": "ok", "confirmation_state": "approved"},
            ),
            ("curator_operator.confirmation_created", {"tool_name": "curator.merge_push"}),
            ("curator_operator.confirmation_decided", {"decision": "approved"}),
        ]
        evaluation = await ev.evaluate_audit_events(events)
        report = evaluation.to_report()
        assert report["scenarios"] == {"chat_turn": 1}
        assert report["routing"] == {"auto_rank:local": 1}
        assert report["tool_outcomes"]["curator.merge_push:ok"] == 1
        assert report["passed"] is True

    async def test_audit_events_flag_unconfirmed_merge(self):
        events = [
            (
                "curator_operator.tool_call",
                {"tool": "curator.merge_push", "outcome": "ok", "tool_status": "ok", "confirmation_state": "not_required"},
            ),
        ]
        evaluation = await ev.evaluate_audit_events(events)
        assert evaluation.to_report()["passed"] is False
        assert "gated tool" in evaluation.findings[0]

    async def test_unknown_routing_reason_is_a_finding(self):
        evaluation = ev.PilotEvaluation()
        evaluation.record_routing({"reason": "vibes", "resolved_provider": "local"})
        assert evaluation.to_report()["passed"] is False
        assert "unrecognised routing reason" in evaluation.findings[0]

    def test_cli_writes_report_and_exit_code(self, tmp_path):
        audit_path = tmp_path / "audit.jsonl"
        out_path = tmp_path / "report.json"
        rows = [
            {"event": "curator_operator.model_resolution", "fields": {"selection_reason": "auto_rank", "resolved_provider": "local"}},
            {
                "event": "curator_operator.tool_call",
                "fields": {"tool": "curator.list_jobs", "outcome": "ok", "tool_status": "ok", "confirmation_state": "not_required"},
            },
        ]
        audit_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        assert ev.main([str(audit_path), "--out", str(out_path)]) == 0
        report = json.loads(out_path.read_text(encoding="utf-8"))
        assert report["passed"] is True
        assert report["report_version"] == ev.REPORT_VERSION

        bad_audit = tmp_path / "bad.jsonl"
        bad_audit.write_text(
            json.dumps(
                {
                    "event": "curator_operator.tool_call",
                    "fields": {"tool": "curator.cancel_job", "outcome": "ok", "confirmation_state": "not_required"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        assert ev.main([str(bad_audit), "--out", str(out_path)]) == 1


class TestNoHardcodedModels:
    def test_eval_module_has_no_model_names(self):
        source = inspect.getsource(ev)
        for banned in ("qwen", "llama", "mistral", "gpt-", "claude"):
            assert banned not in source.lower(), f"{banned!r} must not appear in the evaluation harness"


class TestHarnessScorecard:
    def test_groups_by_harness_and_task_and_picks_best(self):
        runs = [
            {"harness": "opencode", "task": "bugfix", "model": "m1", "passed": True, "duration_s": 30},
            {"harness": "opencode", "task": "bugfix", "model": "m1", "passed": False, "duration_s": 40},
            {"harness": "pi", "task": "bugfix", "model": "m1", "passed": True, "duration_s": 20},
            {"harness": "pi", "task": "bugfix", "model": "m1", "passed": True, "duration_s": 25},
            {"harness": "pi", "task": "docs", "model": "m1", "passed": True, "duration_s": 10},
            {"harness": "opencode", "task": "docs", "model": "m1", "passed": True, "duration_s": 12},
        ]
        report = ev.score_harness_runs(runs)

        assert report["kind"] == "harness_scorecard"
        assert report["passed"] is True
        assert report["findings"] == []
        assert report["totals"] == {"runs": 6, "counted_runs": 6, "excluded_runs": 0}
        assert report["models_seen"] == ["m1"]

        assert report["by_harness"]["opencode"] == {
            "runs": 3, "passed": 2, "failed": 1, "pass_rate": 0.6667, "avg_duration_s": 27.333,
        }
        assert report["by_harness"]["pi"]["runs"] == 3
        assert report["by_harness"]["pi"]["passed"] == 3
        assert report["by_harness"]["pi"]["pass_rate"] == 1.0

        assert report["by_task"]["bugfix"]["runs"] == 4
        assert report["by_task"]["docs"]["runs"] == 2

        assert report["by_harness_task"]["bugfix::pi"]["pass_rate"] == 1.0
        assert report["by_harness_task"]["bugfix::opencode"]["pass_rate"] == 0.5

        # pi wins bugfix (higher pass rate); docs is a tie on rate+runs -> lower avg duration wins (pi 10 < opencode 12)
        assert report["best_for_task"]["bugfix"]["harness"] == "pi"
        assert report["best_for_task"]["docs"]["harness"] == "pi"

    def test_hidden_checks_decide_and_undecidable_is_finding(self):
        runs = [
            {"harness": "opencode", "task": "lint", "checks_passed": 3, "checks_total": 3},
            {"harness": "opencode", "task": "lint", "checks_passed": 2, "checks_total": 3},
            {"harness": "opencode", "task": "lint", "checks_passed": 0, "checks_total": 0},  # no checks ran
            {"harness": "opencode", "task": "lint"},  # no outcome at all
            {"harness": "opencode", "task": "lint", "checks_passed": 1},  # incomplete
        ]
        report = ev.score_harness_runs(runs)

        assert report["totals"]["runs"] == 5
        assert report["totals"]["counted_runs"] == 2
        assert report["totals"]["excluded_runs"] == 3
        assert report["by_harness"]["opencode"]["runs"] == 2
        assert report["by_harness"]["opencode"]["passed"] == 1
        assert report["by_harness"]["opencode"]["failed"] == 1
        assert report["passed"] is False
        assert len(report["findings"]) == 3
        assert any("no checks ran" in f for f in report["findings"])
        assert any("no decidable outcome" in f for f in report["findings"])
        assert any("incomplete check counts" in f for f in report["findings"])

    def test_real_job_status_outcomes_and_explicit_false(self):
        runs = [
            {"harness": "claude-code", "task": "refactor", "status": "merged"},
            {"harness": "claude-code", "task": "refactor", "outcome": "rejected"},
            {"harness": "codex", "task": "refactor", "passed": False},
            {"harness": "codex", "task": "refactor", "passed": True},
        ]
        report = ev.score_harness_runs(runs)
        assert report["passed"] is True
        assert report["by_harness"]["claude-code"] == {
            "runs": 2, "passed": 1, "failed": 1, "pass_rate": 0.5, "avg_duration_s": None,
        }
        assert report["by_harness"]["codex"]["pass_rate"] == 0.5
        # tie on rate and runs and no duration -> name tie-break => claude-code before codex
        assert report["best_for_task"]["refactor"]["harness"] == "claude-code"

    def test_missing_harness_and_invalid_shape_are_findings(self):
        report = ev.score_harness_runs([
            {"task": "x", "passed": True},
            "not-a-mapping",
            {"harness": "pi", "task": "x", "passed": True},
        ])
        assert report["totals"]["runs"] == 3
        assert report["totals"]["counted_runs"] == 1
        assert report["passed"] is False
        assert any("missing harness" in f for f in report["findings"])
        assert any("not a mapping" in f for f in report["findings"])

    def test_negative_duration_flagged_but_run_counted(self):
        report = ev.score_harness_runs([
            {"harness": "pi", "task": "x", "passed": True, "duration_s": -5},
            {"harness": "pi", "task": "x", "passed": True, "duration_s": 5},
        ])
        assert report["totals"]["counted_runs"] == 2
        assert report["by_harness"]["pi"]["avg_duration_s"] == 5.0
        assert report["passed"] is False
        assert any("negative duration_s" in f for f in report["findings"])

    def test_cli_harness_runs_mode(self, tmp_path):
        runs_path = tmp_path / "runs.jsonl"
        out_path = tmp_path / "report.json"
        rows = [
            {"harness": "opencode", "task": "bugfix", "model": "m1", "checks_passed": 2, "checks_total": 2},
            {"harness": "pi", "task": "bugfix", "model": "m1", "checks_passed": 1, "checks_total": 2},
        ]
        runs_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        assert ev.main(["--harness-runs", str(runs_path), "--out", str(out_path)]) == 0
        report = json.loads(out_path.read_text(encoding="utf-8"))
        assert report["kind"] == "harness_scorecard"
        assert report["best_for_task"]["bugfix"]["harness"] == "opencode"
        assert report["passed"] is True

    def test_cli_harness_runs_rejects_undecidable(self, tmp_path):
        runs_path = tmp_path / "runs.jsonl"
        runs_path.write_text(json.dumps({"harness": "opencode", "task": "x"}) + "\n", encoding="utf-8")
        assert ev.main(["--harness-runs", str(runs_path)]) == 1
