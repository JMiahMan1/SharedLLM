"""A missing deliverable gets an explicit write-now instruction at 75% of budget."""

from __future__ import annotations

import inspect

from services.gateway import agent_loop
from services.gateway.agent_loop import step_budget_notice

_WRITE_NOW = "Write report.md now with what you have; you can keep researching and revise it afterwards."


def test_v19_missing_deliverable_at_three_quarters_of_the_steps_says_write_now():
    assert step_budget_notice(44, 60, ["write report.md"], missing_deliverables=["report.md"]) is None

    notice = step_budget_notice(45, 60, ["write report.md"], missing_deliverables=["report.md"])
    assert _WRITE_NOW in notice
    assert "15 of 60 steps left" in notice


def test_v19_write_now_notice_repeats_on_every_remaining_step():
    for iteration in (45, 46, 47, 48, 49, 50):
        notice = step_budget_notice(
            iteration, 60, ["write report.md"], missing_deliverables=["report.md"]
        )
        assert _WRITE_NOW in notice


def test_v19_written_deliverable_gets_the_ordinary_notice():
    notice = step_budget_notice(45, 60, [])
    assert "STEP BUDGET: 15 of 60 steps left." in notice
    assert "now with what you have" not in notice


def test_v19_missing_deliverable_at_three_quarters_of_the_clock_says_write_now():
    notice = step_budget_notice(
        10,
        60,
        ["write report.md"],
        seconds_left=450,
        seconds_total=1800,
        missing_deliverables=["report.md"],
    )
    assert _WRITE_NOW in notice
    assert "BUDGET: about 7 minutes" in notice


def test_v19_threshold_is_a_module_setting():
    assert agent_loop.DELIVERABLE_WRITE_NOW_FRACTION == 0.75
    assert "DELIVERABLE_WRITE_NOW_FRACTION" in inspect.getsource(
        agent_loop._deliverable_budget_due
    )


def test_v19_agent_loop_passes_missing_documents_into_the_notice():
    source = inspect.getsource(agent_loop.AgentLoop)
    assert "missing_deliverables=_missing_documents" in source
