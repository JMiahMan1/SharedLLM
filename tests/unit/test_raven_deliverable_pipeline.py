"""The deliverable deadline and salvage pipeline, proven without Sendspin.

These tests use only the pipeline's public helpers. Each mission below is a
different kind of work (web research, writing, coding) so a pass here shows the
guarantees are generic, not tuned to one mission's filenames or packages.
"""

from __future__ import annotations

import asyncio
import json

from services.gateway import agent_loop, citations

WEB_QUERY = (
    "Research the best low-water plants for a balcony and write the findings "
    "as notes/garden-plan.md with a URL for every claim"
)
WEB_DELIVERABLE = "notes/garden-plan.md"

SERMON_QUERY = "Write a sermon outline as sermon-joy.md"
SERMON_DELIVERABLE = "sermon-joy.md"

CODE_QUERY = "fix the failing test in app/core.py"


def _gate(action_name, payload, *, due=True, missing=(WEB_DELIVERABLE,)):
    return agent_loop.deliverable_deadline_gate(
        deadline_due=due,
        missing_deliverables=missing,
        action_name=action_name,
        payload=payload,
    )


def _write_reply(path: str, content: str = "# Notes\n") -> str:
    return json.dumps(
        {"@type": "WorkspaceFileWriteRequest", "file_path": path, "content": content}
    )


class TestWebResearchMission:
    """A research task that names a document and asks for a URL per claim."""

    def test_deliverable_is_found_and_citations_are_required(self):
        assert agent_loop.required_deliverables(WEB_QUERY) == [WEB_DELIVERABLE]
        assert citations.citations_required(WEB_QUERY) is True

    def test_step_notice_at_75_percent_names_the_deliverable(self):
        notice = agent_loop.step_budget_notice(
            15, 20, [], missing_deliverables=[WEB_DELIVERABLE]
        )
        assert notice is not None
        assert WEB_DELIVERABLE in notice

    def test_gate_refuses_research_and_allows_the_deliverable_write(self):
        refusal = _gate("WebFetchRequest", {"url": "https://example.org/plants"})
        assert refusal is not None
        assert WEB_DELIVERABLE in refusal
        assert "Only a write that creates" in refusal

        assert (
            _gate(
                "WorkspaceFileWriteRequest",
                {"file_path": WEB_DELIVERABLE, "content": "# Garden"},
            )
            is None
        )
        # A copy in a subfolder is still the same deliverable.
        assert (
            _gate(
                "WorkspaceFileWriteRequest",
                {"file_path": "archive/garden-plan.md", "content": "# Garden"},
            )
            is None
        )

    def test_salvage_accepts_only_a_write_to_the_deliverable(self):
        got = agent_loop.salvage_write_from_reply(
            _write_reply(WEB_DELIVERABLE, "# Garden plan\n"), WEB_DELIVERABLE
        )
        assert got == "# Garden plan\n"
        assert (
            agent_loop.salvage_write_from_reply(
                _write_reply("notes/other-plan.md"), WEB_DELIVERABLE
            )
            is None
        )

    def test_salvage_prompt_asks_for_a_source_per_claim(self):
        prompt = agent_loop.salvage_write_instruction(
            WEB_DELIVERABLE,
            citations_required=citations.citations_required(WEB_QUERY),
        )
        assert "a source (file:line or URL) for each claim" in prompt
        assert "only facts from the findings" in prompt


class TestOnlyAUrlPerClaimDemandRequiresCitations:
    """The word "URL" alone is a lookup, not a demand for sourced evidence."""

    def test_a_url_for_every_claim_requires_citations(self):
        assert citations.citations_required(
            "Write the report with a URL for every claim"
        )

    def test_urls_for_each_claim_requires_citations(self):
        assert citations.citations_required("Include URLs for each claim")

    def test_finding_a_url_does_not_require_citations(self):
        assert not citations.citations_required("find the URL of the school calendar")

    def test_summarising_a_url_does_not_require_citations(self):
        assert not citations.citations_required(
            "summarize this URL: https://example.com"
        )

    def test_sending_a_url_does_not_require_citations(self):
        assert not citations.citations_required("send me the URL")


class TestWritingMissionWithoutCitations:
    """A sermon is a document, but it cites no sources."""

    def test_deliverable_is_found_and_citations_are_not_required(self):
        assert agent_loop.required_deliverables(SERMON_QUERY) == [SERMON_DELIVERABLE]
        assert citations.citations_required(SERMON_QUERY) is False

    def test_step_notice_at_75_percent_names_the_deliverable(self):
        notice = agent_loop.step_budget_notice(
            15, 20, [], missing_deliverables=[SERMON_DELIVERABLE]
        )
        assert notice is not None
        assert SERMON_DELIVERABLE in notice

    def test_gate_refuses_research_and_allows_the_deliverable_write(self):
        refusal = _gate(
            "WebFetchRequest",
            {"url": "https://example.org/sermons"},
            missing=[SERMON_DELIVERABLE],
        )
        assert refusal is not None
        assert SERMON_DELIVERABLE in refusal
        assert (
            _gate(
                "WorkspaceFileWriteRequest",
                {"file_path": SERMON_DELIVERABLE, "content": "# Joy"},
                missing=[SERMON_DELIVERABLE],
            )
            is None
        )

    def test_salvage_prompt_makes_no_citation_demand(self):
        prompt = agent_loop.salvage_write_instruction(
            SERMON_DELIVERABLE,
            citations_required=citations.citations_required(SERMON_QUERY),
        ).lower()
        assert "only facts from the findings" in prompt
        assert "cite" not in prompt
        assert "source" not in prompt
        assert "file:line" not in prompt
        assert "url" not in prompt


class TestCodingMissionWithNoDocument:
    """A code fix names a source file, not a document to write."""

    def test_no_deliverable_is_invented(self):
        assert agent_loop.required_deliverables(CODE_QUERY) == []
        assert citations.citations_required(CODE_QUERY) is False

    def test_gate_never_fires_at_any_iteration(self):
        missing = agent_loop.required_deliverables(CODE_QUERY)
        for iteration in range(1, 101):
            due = iteration / 100 >= agent_loop.DELIVERABLE_HARD_FRACTION
            assert (
                _gate(
                    "WorkspaceShellRequest",
                    {"command": "pytest app/tests/test_core.py"},
                    due=due,
                    missing=missing,
                )
                is None
            )

    def test_no_salvage_attempt_is_triggered(self):
        async def never_read(_path: str) -> str | None:
            return None

        missing = asyncio.run(
            agent_loop.missing_required_deliverables(
                CODE_QUERY,
                never_read,
                citations_required=citations.citations_required(CODE_QUERY),
            )
        )
        assert missing == []


class TestWorkspaceReadsRecordOnlyShownLines:
    """Shell reads of an unrelated repo prove exactly the lines they printed."""

    @staticmethod
    def _record(command: str, stdout: str) -> dict[str, str]:
        sources: dict[str, str] = {}
        detail = {"command": command, "stdout": stdout, "returncode": 0}
        agent_loop.record_workspace_read_sources(
            {"status": "SUCCESS", "detail": detail},
            "workspaceshellrequest",
            {"command": command},
            sources,
        )
        return sources

    def test_sed_range_records_only_its_window(self):
        stdout = "\n".join(f"export const value{number} = {number};" for number in range(10, 21))
        sources = self._record("sed -n '10,20p' src/lib/util.ts", stdout + "\n")
        util = sources[citations.normalize_url("src/lib/util.ts")]

        assert citations.unseen_lines(util, 10, 20) == []
        assert citations.unseen_lines(util, 5, 5) == [5]

    def test_grep_records_only_the_hit_lines(self):
        sources = self._record(
            "grep -n foo docs/a.md",
            "docs/a.md:3:foo one\ndocs/a.md:7:foo two\n",
        )
        doc = sources[citations.normalize_url("docs/a.md")]

        assert citations.unseen_lines(doc, 3, 3) == []
        assert citations.unseen_lines(doc, 7, 7) == []
        assert citations.unseen_lines(doc, 5, 5) == [5]

    def test_cat_numbered_records_only_the_printed_numbers(self):
        sources = self._record(
            "cat -n README.md",
            "     1| # Project\n     6| ## Usage\n",
        )
        readme = sources[citations.normalize_url("README.md")]

        assert citations.unseen_lines(readme, 1, 1) == []
        assert citations.unseen_lines(readme, 6, 6) == []
        assert citations.unseen_lines(readme, 3, 3) == [3]

    def test_citation_of_an_unshown_line_is_reported_unseen(self):
        stdout = "\n".join(f"export const value{number} = {number};" for number in range(10, 21))
        sources = self._record("sed -n '10,20p' src/lib/util.ts", stdout + "\n")
        report = (
            "# Garden plan\n\n"
            "A shown line is `src/lib/util.ts:12`.\n\n"
            "An unshown line is `src/lib/util.ts:5`.\n"
        )

        problems = citations.verify_citations(report, sources, require_citations=True)
        unseen = [problem for problem in problems if problem.kind == "unseen_line_source"]
        assert any("src/lib/util.ts:5" in problem.message for problem in unseen)
        assert not any("src/lib/util.ts:12" in problem.message for problem in unseen)


class TestTimeBudgetDeadline:
    """85% of the clock fires the gate even when few steps were used."""

    def test_gate_fires_on_time_alone(self):
        due = agent_loop._deliverable_deadline_due(
            iteration=2,
            max_iterations=100,
            seconds_left=150.0,
            seconds_total=1000.0,
        )
        assert due is True
        refusal = _gate(
            "WebFetchRequest",
            {"url": "https://example.org/plants"},
            due=due,
        )
        assert refusal is not None
        assert WEB_DELIVERABLE in refusal

    def test_gate_stays_open_below_85_percent_of_the_clock(self):
        due = agent_loop._deliverable_deadline_due(
            iteration=2,
            max_iterations=100,
            seconds_left=160.0,
            seconds_total=1000.0,
        )
        assert due is False
        assert (
            _gate(
                "WebFetchRequest",
                {"url": "https://example.org/plants"},
                due=due,
            )
            is None
        )
