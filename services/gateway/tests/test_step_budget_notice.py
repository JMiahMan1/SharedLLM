"""Step countdown and mission-specific time-budget guidance."""

import asyncio
import inspect

from services.gateway import agent_loop
from services.gateway.agent_loop import (
    build_adaptive_guidance,
    missing_required_deliverable,
    missing_required_deliverables,
    step_budget_notice,
)


def test_60_step_cap_stays_quiet_until_the_last_quarter():
    assert step_budget_notice(40, 60, []) is None
    notice = step_budget_notice(45, 60, [])
    assert "15 of 60 steps left" in notice
    assert notice.startswith("STEP BUDGET: ")
    assert "Finish and verify the deliverable now." in notice


def test_60_step_cap_escalates_in_the_final_steps():
    notice = step_budget_notice(58, 60, [])
    assert notice.startswith("FINAL STEPS: ")
    assert "2 of 60 steps left" in notice
    assert "Write or finish the deliverable in THIS step." in notice


def test_remaining_work_is_listed_in_the_notice():
    notice = step_budget_notice(45, 60, ["write report.md", "answer question 2 (ping interval)"])
    assert "Still to do: write report.md; answer question 2 (ping interval)." in notice
    assert "WorkspaceFileWriteRequest" in notice
    assert "stop gathering more material" in notice


def test_10_step_cap_uses_the_last_five_rule():
    assert step_budget_notice(4, 10, []) is None
    assert "5 of 10 steps left" in step_budget_notice(5, 10, [])


def test_time_budget_fires_with_plenty_of_steps_and_names_the_minutes():
    notice = step_budget_notice(10, 60, ["write report.md"], seconds_left=240, seconds_total=3000)
    assert "BUDGET: about 4 minutes and 50 steps left." in notice
    assert "Still to do: write report.md." in notice
    assert "Finish and verify the deliverable now." in notice


def test_both_budgets_plenty_stays_quiet():
    assert step_budget_notice(10, 60, [], seconds_left=3000, seconds_total=3000) is None


def test_time_budget_uses_the_larger_of_five_minutes_and_a_quarter():
    assert step_budget_notice(10, 60, [], seconds_left=751, seconds_total=3000) is None
    assert step_budget_notice(10, 60, [], seconds_left=300, seconds_total=60) is not None
    assert "about 5 minutes" in step_budget_notice(10, 60, [], seconds_left=300, seconds_total=60)


def test_time_budget_under_two_minutes_is_final():
    notice = step_budget_notice(10, 60, [], seconds_left=90, seconds_total=3000)
    assert notice.startswith("FINAL ")
    assert "BUDGET: about 1 minutes and 50 steps left." in notice
    assert "Write or finish the deliverable in THIS step." in notice


def _guidance(**kwargs) -> str:
    base = dict(
        workspace_id="ws-1",
        files_written=1,
        last_status=None,
        elapsed_frac=0.85,
        repeating=False,
    )
    base.update(kwargs)
    return build_adaptive_guidance(**base)


def test_report_time_advice_says_write_not_push():
    guidance = _guidance(deliverable_kind="report")
    assert "past 70% of your time budget" in guidance
    assert "Stop gathering: write the missing parts of the deliverable" in guidance
    assert "GitHub" not in guidance
    assert "PUSH" not in guidance


def test_code_time_advice_still_says_commit_and_push():
    guidance = _guidance(deliverable_kind="code")
    assert "PUSH" in guidance
    assert "GitHub" in guidance
    # Default stays the code wording for existing callers.
    assert _guidance() == guidance


def test_step_notice_is_the_last_guidance_part_even_on_other_branches():
    notice = step_budget_notice(58, 60, [])
    failing = _guidance(last_status="ERROR", step_notice=notice)
    assert failing.endswith(notice)
    assert "FAILED" in failing
    closed = _guidance(research_closed=True, step_notice=notice)
    assert closed.endswith(notice)
    assert "RESEARCH PHASE CLOSED" in closed


def test_agent_loop_wires_step_budget_notice():
    assert "step_budget_notice(" in inspect.getsource(agent_loop.AgentLoop)


def test_missing_required_deliverables_lists_every_absent_document():
    async def absent(_path: str) -> str | None:
        return None

    query = "Write report.md. Write docs/notes.md."
    assert asyncio.run(missing_required_deliverables(query, absent)) == ["report.md", "docs/notes.md"]
    assert asyncio.run(missing_required_deliverable(query, absent)) == "report.md"
