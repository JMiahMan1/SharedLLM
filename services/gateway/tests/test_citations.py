"""Citation verification: URLs, line numbers, hedges, and code quotes.

The regression these tests protect is a research report that cited
"Approximate location: lines 200-250 in connection.py" for a file it never
fetched; the report was still counted as verified because ``cat`` on the report
succeeded. Every detector below must stand on its own, positive and negative.
"""

from __future__ import annotations

from services.gateway import citations


def _problems(report: str, sources: dict[str, str] | None = None) -> list:
    return citations.verify_citations(report, sources or {})


# ---------------------------------------------------------------- URL equivalence


def test_github_blob_and_raw_are_the_same_source():
    blob = "https://github.com/Sendspin/aiosendspin/blob/main/src/sendspin/server.py"
    raw = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/server.py"
    assert citations.github_raw_url(blob) == raw
    assert citations.normalize_url(blob) == citations.normalize_url(raw)


def test_normalize_folds_case_fragment_and_trailing_slash():
    assert citations.normalize_url("HTTPS://Example.COM/Docs/") == "https://example.com/docs"
    assert citations.normalize_url("https://example.com/a#L10-L20") == "https://example.com/a"
    assert citations.normalize_url("https://www.example.com:443/a") == "https://example.com/a"


def test_record_source_accepts_raw_text_for_a_blob_url():
    sources: dict[str, str] = {}
    citations.record_source(
        sources,
        "https://github.com/acme/repo/blob/main/pkg/mod.py",
        "x = 1\n",
    )
    raw = "https://raw.githubusercontent.com/acme/repo/main/pkg/mod.py"
    assert sources[citations.normalize_url(raw)] == "x = 1\n"


def test_requested_url_is_an_alias_of_the_auto_resolved_source():
    sources: dict[str, str] = {}
    requested = "https://github.com/acme/repo/blob/v2.10.9/pkg/mod.py"
    resolved = "https://raw.githubusercontent.com/acme/repo/2.10.9/pkg/mod.py"
    citations.record_source(sources, resolved, "x = 1\n")
    citations.record_url_alias(sources, requested, resolved)

    problems = citations.verify_citations(
        f"See {requested} and {resolved}.", sources
    )

    assert problems == []


def test_dead_source_is_remembered_and_a_real_fetch_replaces_it():
    sources: dict[str, str] = {}
    citations.record_dead_source(sources, "https://example.com/gone")
    assert citations.is_dead_source(sources[citations.normalize_url("https://example.com/gone")])
    citations.record_source(sources, "https://example.com/gone", "now live")
    assert sources[citations.normalize_url("https://example.com/gone")] == "now live"


# ---------------------------------------------------------------- (a) URLs


def test_cited_url_never_fetched_is_flagged():
    report = "See https://example.com/source for details."
    problems = _problems(report)
    assert [p.kind for p in problems] == ["unfetched_url"]
    assert "https://example.com/source" in problems[0].message


def test_cited_fetched_url_is_not_flagged():
    report = "See https://example.com/source for details."
    sources = {"https://example.com/source": "the actual source text"}
    assert _problems(report, sources) == []


def test_source_keys_are_normalized_before_lookup():
    # A caller may pass the raw URL spelling rather than record_source()'s key.
    sources = {"https://raw.githubusercontent.com/acme/repo/main/mod.py": "body"}
    report = "See https://github.com/acme/repo/blob/main/mod.py#L1."
    assert _problems(report, sources) == []


def test_cited_404_url_is_flagged_as_unfetched():
    url = "https://example.com/gone"
    report = f"See {url} for details."
    sources: dict[str, str] = {}
    citations.record_dead_source(sources, url)
    problems = _problems(report, sources)
    assert problems[0].kind == "unfetched_url"
    assert "404" in problems[0].message


# ---------------------------------------------------------------- (b) line citations


def test_file_line_citation_without_a_fetched_file_is_flagged():
    problems = _problems("The retry loop is at connection.py:123.")
    assert problems[0].kind == "unfetched_line_source"
    assert "connection.py:123" in problems[0].message


def test_file_line_citation_inside_fetched_file_is_not_flagged():
    source = "\n".join(f"line {n}" for n in range(1, 201))
    sources = {"https://rawn.example/connection.py": source}
    assert _problems("The retry loop is at connection.py:123.", sources) == []


def test_file_line_range_past_the_fetched_file_is_flagged():
    source = "\n".join(f"line {n}" for n in range(1, 201))
    sources = {"https://rawn.example/connection.py": source}
    problems = _problems("The retry loop is at connection.py:120-250.", sources)
    assert problems[0].kind == "line_range"
    assert "200 lines" in problems[0].message


def test_lines_of_file_form_is_checked():
    report = "The handler spans lines 20-40 of server.py."
    assert _problems(report)[0].kind == "unfetched_line_source"

    source = "\n".join(f"line {n}" for n in range(1, 101))
    sources = {"https://rawn.example/server.py": source}
    assert _problems(report, sources) == []


def test_github_line_fragment_past_the_file_is_flagged():
    url = "https://github.com/acme/repo/blob/main/mod.py"
    report = f"See {url}#L120-L140 for the loop."
    sources: dict[str, str] = {}
    citations.record_source(sources, url, "\n".join(f"line {n}" for n in range(1, 101)))
    problems = _problems(report, sources)
    assert [p.kind for p in problems] == ["line_range"]
    assert "#L120-L140" in problems[0].message


def test_line_fragment_on_an_unfetched_url_is_flagged_as_a_line_source():
    report = "See https://github.com/acme/repo/blob/main/mod.py#L5-L9."
    kinds = {problem.kind for problem in _problems(report)}
    assert "unfetched_url" in kinds
    assert "unfetched_line_source" in kinds


def test_bare_line_fragment_without_a_source_is_flagged():
    problems = _problems("The loop is at #L120-L140.")
    assert [problem.kind for problem in problems] == ["unfetched_line_source"]


def test_github_line_fragment_inside_the_file_is_not_flagged():
    url = "https://github.com/acme/repo/blob/main/mod.py"
    report = f"See {url}#L120-L140 for the loop."
    sources: dict[str, str] = {}
    citations.record_source(sources, url, "\n".join(f"line {n}" for n in range(1, 201)))
    assert _problems(report, sources) == []


# ---------------------------------------------------------------- (c) hedges


def test_real_sendspin_failure_text_is_flagged():
    report = "# Approximate location: lines 200-250 in connection.py"
    problems = _problems(report)
    kinds = {problem.kind for problem in problems}
    assert "hedged" in kinds
    assert "unfetched_line_source" in kinds


def test_approximately_line_is_hedged():
    problems = _problems("The call is approximately line 42 of server.py.")
    assert any(problem.kind == "hedged" for problem in problems)


def test_around_line_and_likely_in_are_hedged():
    assert any(p.kind == "hedged" for p in _problems("The retry is around line 12 in foo.py."))
    assert any(p.kind == "hedged" for p in _problems("The handler is likely in connection.py."))


def test_tilde_tied_to_a_line_reference_is_a_guessed_location():
    for claim in (
        "line ~395",
        "Line: ~395",
        "lines ~10-20",
        "~L395",
        "connection.py:~395",
        "src/a.py#~L10",
        "- **Line:** ~395",
        "**Lines:** ~10-20",
        "*line* ~395",
        "`line` ~395",
    ):
        problems = _problems(f"See {claim} for the handler.")
        assert any(p.kind == "hedged" for p in problems), claim


def test_bare_tilde_is_not_a_guessed_location():
    for claim in (
        "~15 seconds",
        "~2.5 GB",
        "about ~30 users",
        "~5 minutes",
        "~/.config/x",
        "~/.config/file.",
        "Compare a ~ b.",
    ):
        assert not any(p.kind == "hedged" for p in _problems(f"Waits {claim}.")), claim


def test_hedge_without_a_location_reference_is_not_flagged():
    assert _problems("This will likely improve in the next release.") == []


def test_exact_citation_without_a_hedge_is_not_flagged():
    source = "\n".join(f"line {n}" for n in range(1, 101))
    sources = {"https://rawn.example/connection.py": source}
    assert _problems("The retry is at connection.py:12.", sources) == []


# ---------------------------------------------------------------- (d) code quotes


def test_unsourced_code_quote_is_flagged():
    report = (
        "The implementation is:\n\n"
        "```python\n"
        "async def connect(self):\n"
        "    self.socket = await open_socket()\n"
        "    return self.socket\n"
        "```\n"
    )
    problems = _problems(report, {"https://example.com/other.py": "unrelated text"})
    assert [p.kind for p in problems] == ["unsourced_code"]


def test_code_quote_present_in_a_fetched_source_is_not_flagged():
    source = (
        "async def connect(self):\n"
        "    self.socket = await open_socket()\n"
        "    return self.socket\n"
    )
    report = (
        "The implementation is:\n\n"
        "```python\n"
        "async def connect(self):\n"
        "    self.socket = await open_socket()\n"
        "    return self.socket\n"
        "```\n"
    )
    sources = {"https://raw.githubusercontent.com/acme/repo/main/mod.py": source}
    assert _problems(report, sources) == []


def test_short_code_block_is_not_treated_as_a_source_quote():
    report = "```\nx = 1\ny = 2\n```\n"
    assert _problems(report, {}) == []


def test_partially_matching_code_quote_below_sixty_percent_is_flagged():
    source = "def one():\n    return 1\n"
    report = (
        "```python\n"
        "def one():\n"
        "    return 1\n"
        "def two():\n"
        "    return 2\n"
        "```\n"
    )
    problems = _problems(report, {"https://example.com/one.py": source})
    assert [p.kind for p in problems] == ["unsourced_code"]


# ---------------------------------------------------------------- hold budget / appendix


def test_no_problems_completes_immediately():
    may_complete, to_append = citations.citation_completion_decision(0, [])
    assert may_complete is True
    assert to_append == []


def test_problem_holds_before_the_budget_is_spent():
    problem = citations.CitationProblem("unfetched_url", "Cited URL was never fetched", "Fetch it")
    may_complete, to_append = citations.citation_completion_decision(1, [problem])
    assert may_complete is False
    assert to_append == []


def test_third_hold_allows_completion_and_reports_the_rest():
    problem = citations.CitationProblem("unfetched_url", "Cited URL was never fetched", "Fetch it")
    may_complete, to_append = citations.citation_completion_decision(3, [problem])
    assert may_complete is True
    assert to_append == [problem]


def test_unverified_section_lists_every_problem_with_its_fix():
    problems = [
        citations.CitationProblem("hedged", "Hedged location: ...", "Fetch the file"),
        citations.CitationProblem("line_range", "Line citation exceeds the file", "Cite 1-200"),
    ]
    section = citations.unverified_citations_section(problems)
    assert section.startswith("## Unverified citations")
    assert "Hedged location" in section
    assert "Fetch the file" in section
    assert "Cite 1-200" in section


def test_problem_string_is_one_line_with_the_fix():
    problem = citations.CitationProblem(
        "hedged", "Hedged location:\nlines 1-2", "Fetch it\nor remove it"
    )
    text = str(problem)
    assert "\n" not in text
    assert "Fetch it or remove it" in text


# ---------------------------------------------------------------- required citations

REAL_MISSION_20_REPORT = """# Sendspin research

## Architecture

The client lives in `src/player/__init__.py` and the provider in
`src/providers/sendspin/__init__.py`.

**Source:** `aiosendspin` library (public GitHub repository)

## Protocol

The server handles connections in `aiosendspin/server/server.py:12`.
"""


def test_a_citation_query_makes_citations_required():
    assert citations.citations_required(
        "Cite file paths and line numbers or URLs for every claim"
    )
    assert citations.citations_required("Include sources with references")
    assert citations.citations_required("Give line numbers for each change")
    assert citations.citations_required("write a python script") is False


def test_report_only_missions_always_require_citations():
    assert citations.citations_required("Research the Sendspin protocol", report_only=True)
    assert citations.citations_required("Research the Sendspin protocol") is False


def test_real_mission_20_report_is_rejected_for_missing_evidence():
    problems = citations.verify_citations(
        REAL_MISSION_20_REPORT, {}, require_citations=True
    )
    kinds = {problem.kind for problem in problems}

    assert "vague_source" in kinds
    assert "unfetched_file_path" in kinds
    assert "uncited_section" in kinds
    vague = next(p for p in problems if p.kind == "vague_source")
    assert "public GitHub repository" in vague.message
    paths = {p.message for p in problems if p.kind == "unfetched_file_path"}
    assert any("src/player/__init__.py" in path for path in paths)
    assert any("src/providers/sendspin/__init__.py" in path for path in paths)


def test_a_section_citing_a_fetched_raw_url_passes():
    url = (
        "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/"
        "src/sendspin/server.py"
    )
    report = f"## Protocol\n\nConnections are handled in {url}.\n"
    sources = {citations.normalize_url(url): "async def handle(): ..."}
    assert citations.verify_citations(report, sources, require_citations=True) == []


def test_file_path_matches_a_fetched_source_by_suffix():
    report = "## Implementation\n\nThe loop is in `aiosendspin/server/server.py`.\n"
    url = (
        "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/"
        "aiosendspin/server/server.py"
    )
    sources = {citations.normalize_url(url): "def serve(): ..."}
    assert citations.verify_citations(report, sources, require_citations=True) == []


def test_a_file_path_does_not_match_a_different_file_with_the_same_basename():
    report = "## Implementation\n\nThe loop is in `aiosendspin/server/server.py`.\n"
    url = (
        "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/"
        "src/sendspin/server.py"
    )
    sources = {citations.normalize_url(url): "def serve(): ..."}
    problems = citations.verify_citations(report, sources, require_citations=True)
    kinds = {p.kind for p in problems}
    assert "unfetched_file_path" in kinds


def test_summary_sections_are_exempt_from_the_uncited_section_rule():
    report = (
        "## Executive Summary\n\nEverything is fine.\n\n"
        "## Summary\n\nStill fine.\n\n"
        "## Recommendations\n\nShip it.\n\n"
        "## Conclusion\n\nDone.\n"
    )
    problems = citations.verify_citations(report, {}, require_citations=True)
    assert not any(p.kind == "uncited_section" for p in problems)


def test_exempt_sections_still_get_the_other_checks():
    report = "## Summary\n\n**Source:** official docs\n"
    problems = citations.verify_citations(report, {}, require_citations=True)
    assert [p.kind for p in problems] == ["vague_source"]


def test_verify_on_write_feedback_says_ok_when_citations_pass():
    assert citations.citation_write_feedback([]) == citations.CITATIONS_OK_MESSAGE
    assert "MissionCompleteRequest" in citations.CITATIONS_OK_MESSAGE


def test_verify_on_write_feedback_is_a_numbered_list_of_fixes():
    problems = citations.verify_citations(
        REAL_MISSION_20_REPORT, {}, require_citations=True
    )
    feedback = citations.citation_write_feedback(problems)
    assert "CITATION CHECK FAILED" in feedback
    assert feedback.count("1.") >= 1
    assert "Fix:" in feedback


def test_verify_on_write_feedback_lists_at_most_ten_problems():
    problems = [
        citations.CitationProblem(f"kind-{i}", f"problem {i}", "fix it")
        for i in range(12)
    ]
    feedback = citations.citation_write_feedback(problems)
    numbered = [line for line in feedback.splitlines() if line[:1].isdigit()]
    assert len(numbered) == 10
    assert "... and 2 more problem(s)." in feedback


def test_salvage_appends_the_unverified_section_and_keeps_the_report():
    report = "# Report\n\n## Findings\n\nA claim.\n"
    problems = [citations.CitationProblem("uncited_section", "Uncited section: Findings", "Cite it")]
    updated = citations.append_unverified_section(report, problems)
    assert report.rstrip() in updated
    assert citations.UNVERIFIED_CITATIONS_HEADING in updated
    assert "Uncited section: Findings" in updated
    # Appending again must not duplicate the appendix.
    assert citations.append_unverified_section(updated, problems) == updated


# ---------------------------------------------------------------- mission text, subtitle, references


def test_mission_query_text_is_a_citable_source():
    query = (
        "Analyse this log: 2026-11-28 17:39:53 ERROR sendspin: connection lost"
    )
    report = (
        "# Sendspin review\n\n"
        "## Appendix: Log Analysis\n\n"
        "The mission reported `2026-11-28 17:39:53 ERROR sendspin: connection lost`, "
        "which is the exact failure users saw.\n"
    )
    sources: dict[str, str] = {}
    citations.record_mission_source(sources, query)
    assert citations.verify_citations(report, sources, require_citations=True) == []


def test_mission_reference_without_a_matching_quote_does_not_pass():
    report = (
        "# Review\n\n"
        "## Analysis\n\n"
        "The mission description says the connection dropped, but nothing is quoted.\n"
    )
    sources: dict[str, str] = {}
    citations.record_mission_source(sources, "Analyse the sendspin connection logs")
    kinds = {
        p.kind
        for p in citations.verify_citations(report, sources, require_citations=True)
    }
    assert "uncited_section" in kinds


def test_an_h2_subtitle_directly_under_the_h1_is_not_a_section():
    report = (
        "# Sendspin report\n\n"
        "## Music Assistant 2.10.9 + aiosendspin + Echo Dot 3 (hassmic/ESPHome)\n\n"
        "## Executive Summary\n\nDone.\n"
    )
    problems = citations.verify_citations(report, {}, require_citations=True)
    assert not any(p.kind == "uncited_section" for p in problems)


def test_references_and_sources_sections_are_exempt_from_citations():
    report = (
        "# Report\n\n"
        "## Findings\n\nSee https://example.com/fetched.\n\n"
        "## References\n\n- https://example.com/fetched\n\n"
        "## Sources\n\n- internal notes\n"
    )
    sources = {"https://example.com/fetched": "body"}
    problems = citations.verify_citations(report, sources, require_citations=True)
    assert not any(p.kind == "uncited_section" for p in problems)


# ---------------------------------------------------------------- one completion gate


def test_a_stalled_completion_with_uncited_report_is_held_then_salvaged():
    problem = citations.CitationProblem(
        "unfetched_url",
        "Cited URL was never fetched: https://github.com/music-assistant/server/tree/2.10.9",
        "Fetch https://raw.githubusercontent.com/music-assistant/server/2.10.9/README.md",
    )
    # A stall before the hold budget is spent must not complete.
    held = citations.citation_gate([problem], 1)
    assert held.may_complete is False
    assert held.unverified is False
    assert held.problems == (problem,)
    # At the budget, or when the mission is stopping, it may finish only with
    # the unverified appendix.
    for gate in (
        citations.citation_gate([problem], citations.MAX_CITATION_HOLDS),
        citations.citation_gate([problem], 0, stopping=True),
    ):
        assert gate.may_complete is True
        assert gate.unverified is True
        report = "# Report\n\n## Findings\n\nA claim.\n"
        updated = citations.append_unverified_section(report, list(gate.problems))
        assert citations.UNVERIFIED_CITATIONS_HEADING in updated
        assert "Cited URL was never fetched" in updated


# ---------------------------------------------------------------- SourceQuoteRequest
#
# Mission #8 (Sendspin v11) rewrote its report three times but the same invented
# fences survived every hold: "async def pon..." matched 2/9 fetched lines, another
# block 1/7, another 0/6. The tool below must copy the real lines, and a report
# being salvaged must never deliver invented code.

SENDSPIN_CONNECTION = """import asyncio


class Connection:
    \"\"\"A websocket that keeps itself alive.\"\"\"

    def __init__(self, ws):
        self.ws = ws
        self.closed = False

    async def _keepalive_loop(self):
        while not self.closed:
            try:
                await self.ws.ping()
                await asyncio.sleep(15)
            except ConnectionError:
                self.closed = True
                await self.reconnect()

    async def reconnect(self):
        self.ws = await self.ws.reconnect()
        self.closed = False
"""

SENDSPIN_RAW = (
    "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/"
    "src/sendspin/connection.py"
)


def _sendspin_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    citations.record_source(sources, SENDSPIN_RAW, SENDSPIN_CONNECTION)
    return sources


RAW_KEY = citations.normalize_url(SENDSPIN_RAW)


def test_source_quote_returns_exact_lines_and_citation_string():
    result = citations.quote_source(
        _sendspin_sources(), SENDSPIN_RAW, start_line=12, end_line=19
    )
    assert result["status"] == "SUCCESS"
    assert result["content"] == (
        "        while not self.closed:\n"
        "            try:\n"
        "                await self.ws.ping()\n"
        "                await asyncio.sleep(15)\n"
        "            except ConnectionError:\n"
        "                self.closed = True\n"
        "                await self.reconnect()\n"
    )
    assert result["citation"] == f"{RAW_KEY}#L12-L19"
    assert result["quote"].startswith("```python\n")
    assert result["quote"].rstrip().endswith("```")


def test_source_quote_find_mode_returns_context_around_the_symbol():
    result = citations.quote_source(
        _sendspin_sources(), SENDSPIN_RAW, find="def _keepalive_loop", context_lines=2
    )
    assert result["status"] == "SUCCESS"
    assert (result["start_line"], result["end_line"]) == (9, 13)
    assert "async def _keepalive_loop(self):" in "\n".join(result["content"].splitlines())
    assert result["citation"] == f"{RAW_KEY}#L9-L13"


def test_source_quote_refuses_a_source_the_mission_never_fetched():
    result = citations.quote_source(
        _sendspin_sources(),
        "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/missing.py",
        start_line=1,
        end_line=3,
    )
    assert result["status"] == "ERROR"
    assert "never fetched" in result["message"]
    assert "SourceQuoteRequest" in result["message"]


def test_source_quote_handles_long_source_lines_800_to_810():
    """SourceQuoteRequest must work on a 900-line source and return exactly
    lines 800-810 when asked, regardless of how the source was persisted."""
    long_source = "\n".join(f"line {i}" for i in range(1, 901))
    long_url = "https://example.test/long.py"
    sources: dict[str, str] = {}
    citations.record_source(sources, long_url, long_source)
    result = citations.quote_source(sources, long_url, start_line=800, end_line=810)
    assert result["status"] == "SUCCESS"
    lines = result["content"].splitlines()
    assert len(lines) == 11  # 800..810 inclusive
    assert lines[0] == "line 800"
    assert lines[-1] == "line 810"
    assert result["citation"] == f"{citations.normalize_url(long_url)}#L800-L810"


def test_source_quote_far_apart_matches_quote_first_window():
    source = "\n".join(f"line {i}" for i in range(1, 2001))
    source = source.splitlines()
    source[39] = "needle_here"
    source[1839] = "needle_here"
    url = "https://example.test/far.py"
    sources: dict[str, str] = {}
    citations.record_source(sources, url, "\n".join(source))
    result = citations.quote_source(sources, url, find="needle_here", context_lines=15)
    assert result["status"] == "SUCCESS"
    assert result["end_line"] - result["start_line"] + 1 <= 2 * 15 + 1
    assert result["start_line"] <= 40 <= result["end_line"]
    assert "L40" in result["message"]
    assert "L1840" in result["message"]
    assert "needle_here" in result["message"]


def test_source_quote_close_matches_keep_one_span():
    source = "\n".join(f"line {i}" for i in range(1, 201))
    source = source.splitlines()
    source[39] = "needle_here"
    source[49] = "needle_here"
    url = "https://example.test/close.py"
    sources: dict[str, str] = {}
    citations.record_source(sources, url, "\n".join(source))
    result = citations.quote_source(sources, url, find="needle_here", context_lines=15)
    assert result["status"] == "SUCCESS"
    assert result["start_line"] <= 40
    assert result["end_line"] >= 50
    assert "L40" in result["message"]
    assert "L50" in result["message"]


def test_unsourced_quote_hold_proposes_the_real_span_for_a_garbled_function():
    # Mission #8 shape: the function was renamed and the body half-invented, so
    # it fails the 60 % quote check, yet four real lines still overlap.
    block = (
        "```python\n"
        "async def pon(self):\n"
        "    while not self.closed:\n"
        "        await self.ws.ping()\n"
        "        await asyncio.sleep(15)\n"
        "    return self.socket\n"
        "    self.closed = True\n"
        "    await self.flush()\n"
        "```\n"
    )
    report = f"# Sendspin review\n\n## Findings\n\nThe loop is:\n\n{block}"
    sources = _sendspin_sources()
    problems = citations.verify_citations(report, sources)
    unsourced = [p for p in problems if p.kind == "unsourced_code"]
    assert len(unsourced) == 1
    match = citations.find_quote_match(block.split("```")[1].split("\n", 1)[1], sources)
    assert match is not None
    assert "async def _keepalive_loop" in sources[RAW_KEY].splitlines()[match.start_line - 1]
    hint = str(unsourced[0])
    assert (
        f"Replace this block with lines L{match.start_line}-L{match.end_line} of {RAW_KEY}"
        in hint
    )
    assert "SourceQuoteRequest(" in hint


def test_labeled_example_fence_is_not_treated_as_a_source_quote():
    invented = (
        "```python\n"
        "async def pon(self):\n"
        "    while self.alive:\n"
        "        await self.send_heartbeat()\n"
        "        await asyncio.sleep(9)\n"
        "```\n"
    )
    for label in ("Example", "Suggested change", "Proposed fix", "Sketch", "Pseudo-code"):
        report = f"# Report\n\n## Findings\n\n{label}:\n\n{invented}"
        problems = citations.verify_citations(report, _sendspin_sources())
        assert not any(p.kind == "unsourced_code" for p in problems), label
    info_tagged = "# Report\n\n## Findings\n\n```example\n" + invented.split("\n", 1)[1]
    assert not any(
        p.kind == "unsourced_code"
        for p in citations.verify_citations(info_tagged, _sendspin_sources())
    )


def test_unlabeled_invented_fence_is_still_flagged():
    invented = (
        "```python\n"
        "async def pon(self):\n"
        "    while self.alive:\n"
        "        await self.send_heartbeat()\n"
        "        await asyncio.sleep(9)\n"
        "```\n"
    )
    report = f"# Report\n\n## Findings\n\n{invented}"
    kinds = [p.kind for p in citations.verify_citations(report, _sendspin_sources())]
    assert "unsourced_code" in kinds


def test_salvage_replaces_invented_code_and_notes_the_correction():
    block = (
        "```python\n"
        "async def pon(self):\n"
        "    while not self.closed:\n"
        "        await self.ws.ping()\n"
        "        await asyncio.sleep(15)\n"
        "    return self.socket\n"
        "    self.closed = True\n"
        "    await self.flush()\n"
        "```\n"
    )
    report = f"# Sendspin review\n\n## Findings\n\nThe loop is:\n\n{block}"
    sources = _sendspin_sources()
    problems = citations.verify_citations(report, sources)
    updated = citations.salvage_report(report, problems, sources)
    assert "async def pon" not in updated
    assert "async def _keepalive_loop" in updated
    assert citations.CORRECTIONS_HEADING in updated
    assert "Replaced an invented code block with lines L" in updated
    assert RAW_KEY in updated


def test_salvage_removes_an_invented_block_with_no_matching_fetched_span():
    # Mission #8's worst fence matched 0/6 fetched lines. Nothing real can be
    # substituted, so the delivered report drops it rather than shipping code
    # that no source contains.
    block = (
        "```python\n"
        "async def pon(self):\n"
        "    self.queue = asyncio.Queue()\n"
        "    while self.running:\n"
        "        item = await self.queue.get()\n"
        "        await self.dispatch(item)\n"
        "    return self.queue\n"
        "```\n"
    )
    report = f"# Report\n\n## Findings\n\n{block}"
    sources = _sendspin_sources()
    updated = citations.salvage_report(
        report, citations.verify_citations(report, sources), sources
    )
    assert "async def pon" not in updated
    assert "Removed an invented code quote" in updated
    assert citations.CORRECTIONS_HEADING in updated


# ---------------------------------------------------------------- Metadata exemption

def test_metadata_only_section_is_exempt_from_uncited_section():
    """A section whose body is only **Key:** value lines needs no citation."""
    report = (
        "# Report\n\n"
        "## Timeline\n\n"
        "**Date:** 2026-11-28\n"
        "**Source:** official release notes\n"
        "---\n\n"
        "## Findings\n\n"
        "The connection drops under load.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_citations(report, _sendspin_sources(), require_citations=True)
    uncited = [p for p in problems if p.kind == "uncited_section"]
    assert uncited == []
    assert any(p.kind == "vague_source" for p in problems)


def test_metadata_only_section_with_plain_key_colon_is_exempt():
    """Plain ``Key: value`` lines are also treated as metadata."""
    report = (
        "# Report\n\n"
        "## Metadata\n\n"
        "Date: 2026-01-01\n"
        "Author: test\n\n"
        "## Findings\n\n"
        "Everything works.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_citations(report, _sendspin_sources(), require_citations=True)
    uncited = [p for p in problems if p.kind == "uncited_section"]
    assert uncited == []


def test_metadata_exempt_section_still_checks_vague_source():
    """Metadata exemption does not suppress the vague-source check."""
    report = "## Metadata\n\n**Date:** 2026-01-01\n\n**Source:**\n"
    problems = citations.verify_citations(report, {}, require_citations=True)
    kinds = [p.kind for p in problems]
    assert "uncited_section" not in kinds
    assert "vague_source" in kinds


def test_empty_source_line_produces_specific_message():
    """An empty ``Sources:`` line produces a targeted hint, not a vague-source generic."""
    report = "## Findings\n\nNothing to cite.\n\nSources:\n"
    problems = citations.verify_citations(report, {}, require_citations=True)
    assert any("this Source line is empty" in p.message for p in problems)


def test_empty_plain_sources_line_produces_specific_message():
    """A ``Source:`` line with no value is also caught with the same targeted hint."""
    report = "## Findings\n\nNothing to cite.\n\nSource:\n"
    problems = citations.verify_citations(report, {}, require_citations=True)
    assert any("this Source line is empty" in p.message for p in problems)


# ---------------------------------------------------------------- Required-items coverage

def test_extract_required_items_picks_numbered_and_bulleted():
    """Only numbered items are extracted; bullets are dropped."""
    query = (
        "Research sendspin v12.\n\n"
        "1. What changed in the connection loop?\n"
        "* How does the ping interval differ?\n"
        "- List the new configuration keys.\n"
        "(3) What is the impact on Echo Dot 3?\n"
        "Some plain prose that should be ignored.\n"
        "4. Summarise the breaking changes.\n"
    )
    items = citations.extract_required_items(query)
    assert len(items) == 3
    assert items[0] == "What changed in the connection loop?"
    assert items[1] == "What is the impact on Echo Dot 3?"
    assert items[2] == "Summarise the breaking changes."


def test_extract_required_items_drops_bullets():
    """A query with only bullets returns an empty list (fewer than 2 numbered items)."""
    query = (
        "* First bullet\n"
        "- Second bullet\n"
        "* Third bullet\n"
    )
    items = citations.extract_required_items(query)
    assert items == []


def test_extract_required_items_strips_trailing_paren():
    """A trailing parenthetical like ``(for example ...)`` is removed."""
    query = (
        "1. What should a client do differently (for example answering pings while busy decoding).\n"
        "2. How does the keepalive work?\n"
    )
    items = citations.extract_required_items(query)
    assert len(items) == 2
    assert items[0] == "What should a client do differently"
    assert items[1] == "How does the keepalive work?"


def test_extract_required_items_returns_fewer_than_two_returns_empty():
    """Fewer than two numbered items yields an empty list."""
    query = "1. Only one question.\n"
    items = citations.extract_required_items(query)
    assert items == []


def test_extract_required_items_returns_at_most_twelve():
    """More than twelve items are truncated to the first twelve."""
    query = "\n".join(f"{i}. item {i}" for i in range(15))
    items = citations.extract_required_items(query)
    assert len(items) == 12


def test_extract_required_items_uses_last_numbered_list_when_multiple_lists_present():
    query = (
        "Selection priority:\n"
        "1. Prefer official docs.\n"
        "2. Prefer recent sources.\n"
        "3. Prefer primary sources.\n"
        "Deliverables:\n"
        "1. Summarize the architecture.\n"
        "2. List the risks.\n"
        "3. Recommend next steps.\n"
    )
    assert citations.extract_required_items(query) == [
        "Summarize the architecture.",
        "List the risks.",
        "Recommend next steps.",
    ]


def test_verify_required_items_flags_missing_item():
    """An item whose keywords do not appear in any verified section becomes a problem."""
    report = (
        "# Report\n\n"
        "## Findings\n\n"
        "The system works as expected.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_required_items(
        report,
        ["What changed in the connection loop?", "How does the ping interval differ?"],
        _sendspin_sources(),
    )
    messages = [p.message for p in problems]
    assert any("What changed in the connection loop?" in m for m in messages)
    assert any("How does the ping interval differ?" in m for m in messages)


def test_verify_required_items_passes_when_item_is_answered():
    """An item whose keyword appears in a cited section heading is satisfied."""
    report = (
        "# Report\n\n"
        "## Connection loop changes\n\n"
        "The loop was rewritten.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_required_items(
        report,
        ["What changed in the connection loop?"],
        _sendspin_sources(),
    )
    assert problems == []


def test_verify_required_items_ignores_unverified_sections():
    """A section that matches the keyword but has no verified citation does not satisfy the item."""
    report = (
        "# Report\n\n"
        "## Connection loop changes\n\n"
        "The loop was rewritten.\n\n"
        "**Source:** https://example.com/unfetched\n"
    )
    problems = citations.verify_required_items(
        report,
        ["What changed in the connection loop?"],
        _sendspin_sources(),
    )
    assert len(problems) == 1
    assert "What changed in the connection loop?" in problems[0].message


def test_verify_citations_with_required_items_checks_coverage():
    """When required_items is passed, missing items surface as problems alongside citation issues."""
    report = (
        "# Report\n\n"
        "## Findings\n\n"
        "The system works as expected.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_citations(
        report,
        _sendspin_sources(),
        require_citations=True,
        required_items=["What changed in the connection loop?"],
    )
    kinds = [p.kind for p in problems]
    assert "required_item" in kinds
    assert "uncited_section" not in kinds  # Findings has a verified citation


# ---------------------------------------------------------------- Sendspin-query coverage tests (scratchpad item 5)

SENDSPIN_QUERY = (
    "1. How the aiosendspin server keepalive works (ping interval, PONG timeout), "
    "what a client must do to satisfy it, and whether 15 s is configurable.\n"
    "2. Why a universal_player could stay unavailable after its protocol player "
    "re-registers, and what brings it back.\n"
    "3. What a Sendspin client on a slow single-core device should do differently "
    "(for example answering pings while busy decoding).\n"
)


def test_all_three_sendspin_items_answered_with_verified_citations():
    """All three required items answered -> no required_item problems."""
    report = (
        "# Sendspin report\n\n"
        "## 1. Keepalive\n\n"
        "The aiosendspin server keepalive works by sending pings at 15 s intervals. "
        "A client must respond with PONGs in time. The interval is configurable.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
        "\n"
        "## 2. Universal player recovery\n\n"
        "A universal_player can stay unavailable after re-registration until the "
        "protocol player's session is fully established.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
        "\n"
        "## 3. Slow single-core clients\n\n"
        "A Sendspin client on a slow single-core device should answer pings while "
        "busy decoding to keep the connection alive.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    items = citations.extract_required_items(SENDSPIN_QUERY)
    assert len(items) == 3
    problems = citations.verify_required_items(report, items, _sendspin_sources())
    assert problems == []


def test_sendspin_query_drops_unverified_section_and_returns_three_problems():
    """Only a generic verified section -> all three items are Not answered."""
    report = (
        "# Sendspin report\n\n"
        "## Overview\n\n"
        "This document covers general topics.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    items = citations.extract_required_items(SENDSPIN_QUERY)
    problems = citations.verify_required_items(report, items, _sendspin_sources())
    messages = [p.message for p in problems]
    assert len(problems) == 3
    assert any("keepalive" in m.lower() for m in messages)
    assert any("universal_player" in m.lower() for m in messages)
    assert any("single-core" in m.lower() for m in messages)


def test_sendspin_query_with_only_bullets_returns_empty():
    """A query with only bullets yields no required items."""
    query = (
        "* How does the keepalive work?\n"
        "- What about universal player recovery?\n"
        "  * And single-core clients?\n"
    )
    items = citations.extract_required_items(query)
    assert items == []


def test_title_block_with_subtitle_and_metadata_has_no_uncited_section():
    """A title block with ## Subtitle and metadata lines is not a claiming section."""
    report = (
        "# T\n\n"
        "## Subtitle\n\n"
        "**Date:** 2026-11-28\n"
        "**Mission ID:** 8\n"
        "---\n"
    )
    problems = citations.verify_citations(report, {}, require_citations=True)
    uncited = [p for p in problems if p.kind == "uncited_section"]
    assert uncited == []


# ---------------------------------------------------------------- Distinct-keyword scoring (scratchpad item a)

def test_verify_required_items_scores_distinct_keywords_not_occurrences():
    """Repeating one keyword 20 times must NOT satisfy an item that needs distinct keywords."""
    report = (
        "# Report\n\n"
        "## Findings\n\n"
        "keepalive keepalive keepalive keepalive keepalive "
        "keepalive keepalive keepalive keepalive keepalive "
        "keepalive keepalive keepalive keepalive keepalive "
        "keepalive keepalive keepalive keepalive keepalive keepalive\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_required_items(
        report,
        [
            "What changed in the connection loop?",
            "How does the ping interval differ?",
        ],
        _sendspin_sources(),
    )
    # "keepalive" appears but "connection" and "loop" are missing, so the item
    # about the connection loop is NOT answered (needs distinct keywords).
    messages = [p.message for p in problems]
    assert any("connection loop" in m.lower() for m in messages)


# ---------------------------------------------------------------- Numbered-heading path (scratchpad item b)

def test_verify_required_items_numbered_heading_answers_item():
    """A verified section whose heading is '## Q2: Recovery' answers item 2."""
    report = (
        "# Report\n\n"
        "## Q2: Recovery\n\n"
        "The universal player recovers after re-registration.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_required_items(
        report,
        [
            "What changed in the connection loop?",
            "Why a universal_player could stay unavailable after re-registers.",
        ],
        _sendspin_sources(),
    )
    messages = [p.message for p in problems]
    # Item 2 is answered by the numbered heading; item 1 is not.
    assert any("connection loop" in m.lower() for m in messages)
    assert not any("recovery" in m.lower() or "re-registers" in m.lower() for m in messages)


def test_verify_required_items_numbered_heading_various_formats():
    """Headings like '1. foo', '1) foo', '(1) foo' are accepted."""
    report = (
        "# Report\n\n"
        "## 1) First item\n\n"
        "Content for item 1.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
        "\n"
        "## (2) Second item\n\n"
        "Content for item 2.\n\n"
        "**Source:** https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py\n"
    )
    problems = citations.verify_required_items(
        report,
        ["First item description", "Second item description"],
        _sendspin_sources(),
    )
    assert problems == []


# ---------------------------------------------------------------- extract_required_items with parens (scratchpad item c)

def test_extract_required_items_accepts_parens():
    """(1), 1), and 1. are all accepted."""
    query = (
        "(1) First question\n"
        "2) Second question\n"
        "3. Third question\n"
    )
    items = citations.extract_required_items(query)
    assert len(items) == 3
    assert items[0] == "First question"
    assert items[1] == "Second question"
    assert items[2] == "Third question"


def test_extract_required_items_two_items_from_list():
    """'1) foo\\n2) bar' extracts two items."""
    query = "1) foo\n2) bar\n"
    items = citations.extract_required_items(query)
    assert items == ["foo", "bar"]


# ---------------------------------------------------------------- Anti-shrink (dropped_verified_sections)

def test_dropped_verified_sections_detects_removed_heading():
    """A report that drops a previously-verified section returns it."""
    previous = {"## 1. A", "## 2. B"}
    report_md = "# Report\n\n## 1. A\n\nContent.\n"
    assert citations.dropped_verified_sections(previous, report_md) == {"## 2. B"}


def test_dropped_verified_sections_ignores_numbering_differences():
    """'## 1. Keepalive' and '## Keepalive' are the same section."""
    previous = {"## 1. Keepalive"}
    report_md = "# Report\n\n## Keepalive\n\nContent.\n"
    assert citations.dropped_verified_sections(previous, report_md) == set()


def test_dropped_verified_sections_ignores_case():
    """Heading case is ignored."""
    previous = {"## 2. B"}
    report_md = "# Report\n\n## 2. b\n\nContent.\n"
    assert citations.dropped_verified_sections(previous, report_md) == set()


def test_dropped_verified_sections_empty_when_all_present():
    """No drop when every previous heading is present."""
    previous = {"## 1. A", "## 2. B"}
    report_md = "# Report\n\n## 1. A\n\nContent.\n\n## 2. B\n\nContent.\n"
    assert citations.dropped_verified_sections(previous, report_md) == set()


def test_dropped_verified_sections_empty_when_report_new():
    """An empty previous set yields no drops."""
    assert citations.dropped_verified_sections(set(), "## 1. A\n\nContent.\n") == set()


def test_verified_section_headings_sees_blob_url_source():
    """verified_section_headings uses the same normalized sources as verify_citations."""
    blob = (
        "https://github.com/music-assistant/aiosendspin/blob/"
        "main/aiosendspin/server/client.py"
    )
    sources: dict[str, str] = {}
    citations.record_source(sources, blob, "async def handle(): pass\n")
    report = (
        "## 1. Keepalive\n"
        "Connections are handled in client.py.\n"
        f"**Source:** {blob}\n"
    )
    # verify_citations should pass (no problems)
    assert citations.verify_citations(report, sources) == []
    # verified_section_headings should find the heading too
    headings = citations.verified_section_headings(report, sources)
    assert any("Keepalive" in h for h in headings)


def test_dropped_verified_sections_with_blob_verified_heading():
    """Dropped check fires when a section was verified via a blob URL source."""
    blob = (
        "https://github.com/music-assistant/aiosendspin/blob/"
        "main/aiosendspin/server/client.py"
    )
    sources: dict[str, str] = {}
    citations.record_source(sources, blob, "async def handle(): pass\n")
    report_full = (
        "## 1. Keepalive\n"
        "Connections are handled in client.py.\n"
        f"**Source:** {blob}\n"
    )
    verified = citations.verified_section_headings(report_full, sources)
    assert verified  # at least one heading should be verified
    report_dropped = "# Report\n\n## 1. Keepalive\n\nContent.\n"
    assert citations.dropped_verified_sections(verified, report_dropped) == set()
    report_missing = "# Report\n\n"
    assert citations.dropped_verified_sections(verified, report_missing) == verified


# ---------------------------------------------------------------- v13 fixture tests (GAP 1 & GAP 2)

with open(
    "services/gateway/tests/fixtures/v13_report.md", encoding="utf-8"
) as _f13:
    V13_REPORT = _f13.read()

with open(
    "services/gateway/tests/fixtures/v13_source.txt", encoding="utf-8"
) as _f13s:
    V13_SOURCE = _f13s.read()

V13_RAW_URL = (
    "https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/"
    "main/aiosendspin/server/connection.py"
)


def _v13_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    citations.record_source(sources, V13_RAW_URL, V13_SOURCE)
    return sources


def test_v13_report_answers_item_1_but_not_2_or_3():
    """GAP 1: the v13 report only covers keepalive (item 1); items 2 and 3 are Not answered."""
    items = citations.extract_required_items(SENDSPIN_QUERY)
    assert len(items) == 3
    problems = citations.verify_required_items(V13_REPORT, items, _v13_sources())
    messages = [p.message for p in problems]
    # Item 1 (keepalive) is answered by the "## 1. How the aiosendspin Server Keepalive Works" section.
    assert not any("keepalive" in m.lower() for m in messages)
    # Items 2 and 3 have no dedicated sections.
    assert any("universal_player" in m.lower() for m in messages)
    assert any("single-core" in m.lower() for m in messages)
    assert len([m for m in messages if "universal_player" in m.lower()]) == 1
    assert len([m for m in messages if "single-core" in m.lower()]) == 1


def test_v13_report_line_fragment_triggers_line_range_mismatch():
    """GAP 2: a URL fragment citing lines whose quoted code is outside the tolerance window flags line_range_mismatch."""
    problems = _problems(V13_REPORT, _v13_sources())
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) >= 1
    assert any("L320-L330" in p.message for p in mismatch)
    assert any("L325" in p.message for p in mismatch)


def test_line_range_mismatch_passes_when_code_is_in_range():
    """Positive test: when the quoted code falls within the cited range (±tolerance), no mismatch is raised."""
    report = (
        "# Report\n\n"
        "```python\n"
        "async def connect(self):\n"
        "    self.socket = await open_socket()\n"
        "    return self.socket\n"
        "```\n"
        "\n"
        "See https://example.com/mod.py#L1-L3 for the implementation.\n"
    )
    sources = {"https://example.com/mod.py": "async def connect(self):\n    self.socket = await open_socket()\n    return self.socket\n"}
    problems = _problems(report, sources)
    assert not any(p.kind == "line_range_mismatch" for p in problems)


def test_line_range_mismatch_fails_when_code_is_outside_range():
    """Negative test: when the quoted code is not in the cited range (±tolerance), line_range_mismatch is raised."""
    # 20 filler lines so L1-L3 (expanded ±3 -> L1-L6) does not reach the code at L18-L20.
    source = "\n".join(f"filler line {i}" for i in range(1, 19))
    source += "\nasync def connect(self):\n    self.socket = await open_socket()\n    return self.socket\n"
    report = (
        "## Implementation\n\n"
        "```python\n"
        "async def connect(self):\n"
        "    self.socket = await open_socket()\n"
        "    return self.socket\n"
        "```\n"
        "\n"
        "See https://example.com/mod.py#L1-L3 for the implementation.\n"
    )
    sources = {"https://example.com/mod.py": source}
    problems = _problems(report, sources)
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) == 1
    assert "L1-L3" in mismatch[0].message


def test_line_range_mismatch_passes_when_no_fence_exists():
    """No fence -> no mismatch, even if the cited lines have no matching content."""
    report = (
        "# Report\n\n"
        "The implementation is at https://example.com/mod.py#L1-L3.\n"
    )
    sources = {"https://example.com/mod.py": "nothing matches\nnothing matches\neither\n"}
    problems = _problems(report, sources)
    assert not any(p.kind == "line_range_mismatch" for p in problems)


# ---------------------------------------------------------------- numbered-source tests

# Build a numbered source from the v13 fixture: "   N| line" format.
V13_NUMBERED_SOURCE = "\n".join(
    f"{n:>5}| {line}" for n, line in enumerate(V13_SOURCE.splitlines(), 1)
)


def test_numbered_source_correct_range_passes():
    """Correct cited range on a numbered source -> no line_range_mismatch."""
    report = (
        "# Report\n\n"
        "```python\n"
        "class OtherComponent:\n"
        "    pass\n"
        "```\n"
        "\n"
        "See https://example.com/connection.py#L341-L342.\n"
    )
    sources = {"https://example.com/connection.py": V13_NUMBERED_SOURCE}
    problems = _problems(report, sources)
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) == 0


def test_numbered_source_wrong_range_reports_actual_line():
    """Wrong cited range on a numbered source -> reports 'it is at L341'."""
    report = (
        "## Analysis\n\n"
        "```python\n"
        "class OtherComponent:\n"
        "    pass\n"
        "```\n"
        "\n"
        "See https://example.com/connection.py#L1-L10.\n"
    )
    sources = {"https://example.com/connection.py": V13_NUMBERED_SOURCE}
    problems = _problems(report, sources)
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) == 1
    assert "it is at L341" in mismatch[0].message


def test_two_fences_one_section_each_judged_by_own_citation():
    """Two fenced blocks in one section, each citing a different file.
    Each fence is judged against its own citation only.
    """
    src_a = "\n".join(f"{n:>5}| value = compute_line_{n}()" for n in range(1, 21))
    src_b = "\n".join(f"{n:>5}| value = compute_line_{n}()" for n in range(1, 21))
    sources = {
        "https://example.com/a.py": src_a,
        "https://example.com/b.py": src_b,
    }
    report = (
        "# Report\n\n"
        "## Analysis\n\n"
        "```python\n"
        "value = compute_line_5()\n"
        "```\n"
        "See https://example.com/a.py#L1-L1 for the first block.\n\n"
        "```python\n"
        "value = compute_line_15()\n"
        "```\n"
        "See https://example.com/b.py#L1-L1 for the second block.\n"
    )
    problems = _problems(report, sources)
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) == 2
    messages = [p.message for p in mismatch]
    assert any("L5" in m for m in messages)
    assert any("L15" in m for m in messages)


def test_fence_matching_its_citation_passes_even_if_neighbour_fence_differs():
    """A fence whose quoted line matches its own citation should pass even
    when another fence in the same section cites a different range.
    """
    src_a = "\n".join(f"{n:>5}| value = compute_line_{n}()" for n in range(1, 21))
    sources = {"https://example.com/a.py": src_a}
    report = (
        "# Report\n\n"
        "## Analysis\n\n"
        "```python\n"
        "value = compute_line_5()\n"
        "```\n"
        "See https://example.com/a.py#L4-L6 for the first block.\n\n"
        "```python\n"
        "value = compute_line_15()\n"
        "```\n"
        "See https://example.com/a.py#L14-L16 for the second block.\n"
    )
    problems = _problems(report, sources)
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) == 0


def test_short_quoted_lines_are_not_judged():
    """A fence whose quoted lines are all shorter than 12 chars is skipped."""
    src_a = "\n".join(f"{n:>5}| value = compute_line_{n}()" for n in range(1, 21))
    sources = {"https://example.com/a.py": src_a}
    report = (
        "# Report\n\n"
        "## Analysis\n\n"
        "```python\n"
        "x = 1\n"
        "```\n"
        "See https://example.com/a.py#L10-L12 for the block.\n"
    )
    problems = _problems(report, sources)
    mismatch = [p for p in problems if p.kind == "line_range_mismatch"]
    assert len(mismatch) == 0


def test_numbered_conclusions_heading_is_summary():
    assert citations._is_summary_heading("6. Conclusions")
    assert citations._is_summary_heading("Executive Summary")
    assert not citations._is_summary_heading("3. Recommendations for slow single-core clients")
    assert not citations._is_summary_heading("Background")


def test_v13_numbered_source_answers_item_1_but_not_2_or_3():
    """GAP 1 with numbered source: items 2 and 3 are still Not answered."""
    items = citations.extract_required_items(SENDSPIN_QUERY)
    assert len(items) == 3
    problems = citations.verify_required_items(V13_REPORT, items, _v13_sources())
    messages = [p.message for p in problems]
    # Item 1 (keepalive) is answered by the "## 1. How the aiosendspin..." section.
    assert not any("keepalive" in m.lower() for m in messages)
    # Items 2 and 3 have no dedicated sections.
    assert any("universal_player" in m.lower() for m in messages)
    assert any("single-core" in m.lower() for m in messages)
    assert len([m for m in messages if "universal_player" in m.lower()]) == 1
    assert len([m for m in messages if "single-core" in m.lower()]) == 1


# ------------------------------------------------------------ find-mode SourceQuote
# Sendspin v18 asked for find="ping|pong|keepalive" plus a line range twenty
# times. A literal-only find called that "not found" and ignored the range, so
# the model retried the identical dead end all mission.


FIND_URL = "https://example.test/find.py"
FIND_TEXT = "\n".join([
    "line 1: preamble",
    "line 2: PING uppercase",
    "line 3: nothing",
    "line 4: pong lower",
    "line 5: nothing",
    "line 6: KeepAlive mixed",
    "line 7: tail",
])


def _find_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    citations.record_source(sources, FIND_URL, FIND_TEXT)
    return sources


def test_source_quote_alternation_finds_any_word_and_counts_matches():
    result = citations.quote_source(
        _find_sources(), FIND_URL,
        find="ping|pong|keepalive", start_line=1, end_line=7, context_lines=0,
    )
    assert result["status"] == "SUCCESS"
    assert result["matches"] == [2, 4, 6]
    assert result["match_count"] == 3
    assert "3 matches" in result["message"]
    for line_no in (2, 4, 6):
        assert f"L{line_no}:" in result["message"]
    assert "PING uppercase" in result["content"]
    assert "pong lower" in result["content"]
    assert "KeepAlive mixed" in result["content"]


def test_source_quote_find_is_case_insensitive():
    result = citations.quote_source(_find_sources(), FIND_URL, find="KEEPALIVE", context_lines=1)
    assert result["status"] == "SUCCESS"
    assert (result["start_line"], result["end_line"]) == (5, 7)
    assert "KeepAlive mixed" in result["content"]


def test_source_quote_find_searches_only_inside_the_given_range():
    result = citations.quote_source(
        _find_sources(), FIND_URL,
        find="ping|pong|keepalive", start_line=3, end_line=5, context_lines=0,
    )
    assert result["status"] == "SUCCESS"
    assert result["matches"] == [4]
    assert result["content"] == "line 4: pong lower"


def test_source_quote_not_found_with_range_returns_the_range_with_a_note():
    result = citations.quote_source(
        _find_sources(), FIND_URL, find="absent", start_line=2, end_line=4
    )
    assert result["status"] == "SUCCESS"
    assert result["message"].startswith("'absent' was not found; showing L2-L4 instead.")
    assert result["content"] == (
        "line 2: PING uppercase\nline 3: nothing\nline 4: pong lower"
    )
    assert (result["start_line"], result["end_line"]) == (2, 4)


def test_source_quote_invalid_regex_falls_back_to_literal_handling():
    # With a range it degrades to the same useful note as any other miss...
    result = citations.quote_source(
        _find_sources(), FIND_URL, find="(foo", start_line=2, end_line=3
    )
    assert result["status"] == "SUCCESS"
    assert result["message"].startswith("'(foo' was not found; showing L2-L3 instead.")

    # ...and without one it reports the miss instead of raising re.error.
    missed = citations.quote_source(_find_sources(), FIND_URL, find="(foo")
    assert missed["status"] == "ERROR"
    assert "was not found" in missed["message"]

    literal_sources: dict[str, str] = {}
    citations.record_source(literal_sources, FIND_URL, "first\n(foo here\nlast\n")
    found = citations.quote_source(literal_sources, FIND_URL, find="(foo", context_lines=0)
    assert found["status"] == "SUCCESS"
    assert found["content"] == "(foo here"


def test_source_quote_plain_literal_keeps_its_original_result():
    result = citations.quote_source(
        _sendspin_sources(), SENDSPIN_RAW, find="def _keepalive_loop", context_lines=2
    )
    assert result["status"] == "SUCCESS"
    assert (result["start_line"], result["end_line"]) == (9, 13)
    assert result["citation"] == f"{RAW_KEY}#L9-L13"
    assert result["message"] == (
        f"Exact lines L9-L13 of {RAW_KEY}. Paste the fenced block and cite {RAW_KEY}#L9-L13."
    )


def test_source_quote_find_shows_at_most_ten_matches():
    many = "\n".join(f"ping {n}" for n in range(1, 13))
    sources: dict[str, str] = {}
    citations.record_source(sources, FIND_URL, many)
    result = citations.quote_source(
        sources, FIND_URL, find="ping", start_line=1, end_line=12, context_lines=0
    )
    assert result["status"] == "SUCCESS"
    assert result["match_count"] == 12
    assert len(result["matches"]) == 12
    assert "showing first 10 of 12" in result["message"]
    assert "L10:" in result["message"]
    assert "L11:" not in result["message"]


def test_sources_alias_path_resolves_without_ambiguity():
    from services.gateway.source_store import source_path

    key = "repo/services/execution/handlers/light.py"
    text = "\n".join(f"line {n}" for n in range(1, 21))
    sources = {key: text}
    persisted = source_path(key)
    report = (
        "## Findings\n\n"
        f"See light.py:10, services/execution/handlers/light.py:10, "
        f"repo/services/execution/handlers/light.py:10, and {persisted}:10.\n"
    )
    problems = citations.verify_citations(report, sources)
    assert problems == []


def test_sources_alias_path_respects_line_bounds():
    from services.gateway.source_store import source_path

    key = "repo/services/execution/handlers/light.py"
    text = "\n".join(f"line {n}" for n in range(1, 6))
    sources = {key: text}
    persisted = source_path(key)
    report = f"## Findings\n\nSee {persisted}:10.\n"
    problems = citations.verify_citations(report, sources)
    assert any(problem.kind == "line_range" for problem in problems)


def test_dotfile_source_path_is_not_stripped():
    sources = {".sources/example.txt": "a\nb\nc\n"}
    report = "## Findings\n\nSee .sources/example.txt:2.\n"
    problems = citations.verify_citations(report, sources)
    assert problems == []


# ---------------------------------------------------------------- required_items_for_file


def test_required_items_for_file_isolates_sibling_deliverables():
    items = [
        "1. Joy-for-Advent-Study.md: Write a Bible study on joy.",
        "2. Sermon-Manuscript-Joy-for-Advent.md: Write the sermon manuscript.",
        "3. Slides-Outline-Joy-for-Advent.md: Write the slides outline.",
    ]
    assert citations.required_items_for_file(items, "Joy-for-Advent-Study.md") == [items[0]]
    assert citations.required_items_for_file(items, "Sermon-Manuscript-Joy-for-Advent.md") == [items[1]]
    assert citations.required_items_for_file(items, "Slides-Outline-Joy-for-Advent.md") == [items[2]]


def test_required_items_for_file_preserves_fileless_items():
    items = [
        "1. Joy-for-Advent-Study.md: Write a Bible study on joy.",
        "Include a short prayer at the end.",
        "2. Sermon-Manuscript-Joy-for-Advent.md: Write the sermon manuscript.",
    ]
    filtered = citations.required_items_for_file(items, "Joy-for-Advent-Study.md")
    assert filtered == [items[0], items[1]]


def test_required_items_for_file_matches_relative_path_and_basename():
    items = [
        "reports/1. Joy-for-Advent-Study.md: Write a Bible study on joy.",
        "reports/2. Sermon-Manuscript-Joy-for-Advent.md: Write the sermon manuscript.",
    ]
    assert citations.required_items_for_file(items, "reports/1. Joy-for-Advent-Study.md") == [items[0]]
    assert citations.required_items_for_file(items, "1. Joy-for-Advent-Study.md") == [items[0]]
    assert citations.required_items_for_file(items, "./reports/2. Sermon-Manuscript-Joy-for-Advent.md") == [items[1]]


def test_required_items_for_file_handles_backticks_bold_and_multiple_files():
    items = [
        "Create `Sermon-Manuscript.md`, **Sermon-Manuscript.docx**, and Sermon-Extended-Script.md: include the full sermon.",
        "Slides-Outline.md: outline the slides.",
    ]
    assert citations.required_items_for_file(items, "Sermon-Manuscript.md") == [items[0]]
    assert citations.required_items_for_file(items, "Sermon-Manuscript.docx") == [items[0]]
    assert citations.required_items_for_file(items, "Sermon-Extended-Script.md") == [items[0]]
    assert citations.required_items_for_file(items, "Slides-Outline.md") == [items[1]]


def test_required_items_for_file_does_not_leak_sibling_items_into_qna_only_missions():
    items = [
        "1. What is the main theme?",
        "2. What are the key verses?",
    ]
    assert citations.required_items_for_file(items, "report.md") == items


# ---------------------------------------------------------------- natural bible refs


def test_verify_citations_accepts_natural_bible_reference_for_fetched_source():
    sources: dict[str, str] = {}
    citations.record_source(sources, "bible://nkjv/isaiah-9-2-3", "The people who walked in darkness")
    report = (
        "## Scripture\n\n"
        "The prophecy points to hope (Isaiah 9:2-3, NKJV).\n"
    )
    problems = citations.verify_citations(report, sources, require_citations=True)
    assert not [p for p in problems if p.kind == "uncited_section"]


def test_verify_citations_accepts_single_verse_within_fetched_range():
    sources: dict[str, str] = {}
    citations.record_source(sources, "bible://nkjv/isaiah-9-2-3", "The people who walked in darkness")
    report = (
        "## Scripture\n\n"
        "The prophecy points to hope (Isaiah 9:2, NKJV).\n"
    )
    problems = citations.verify_citations(report, sources, require_citations=True)
    assert not [p for p in problems if p.kind == "uncited_section"]


def test_verify_citations_rejects_unfetched_natural_bible_reference():
    sources: dict[str, str] = {}
    citations.record_source(sources, "bible://nkjv/isaiah-9-2-3", "The people who walked in darkness")
    report = (
        "## Scripture\n\n"
        "Another passage says something (John 3:16, NKJV).\n"
    )
    problems = citations.verify_citations(report, sources, require_citations=True)
    assert any(p.kind == "uncited_section" for p in problems)


def test_required_items_for_file_preserves_underscores_and_avoids_suffix_collisions():
    items = [
        "1. `my_report.md`: Main analysis",
        "2. `bible-study.md`: Separate study notes",
    ]
    assert citations.required_items_for_file(items, "my_report.md") == [items[0]]
    assert citations.required_items_for_file(items, "study.md") == []


def test_verify_citations_accepts_whole_chapter_bible_source():
    sources: dict[str, str] = {}
    citations.record_source(sources, "bible://nkjv/isaiah-35", "The wilderness and the wasteland shall be glad")
    report = (
        "## Wilderness Joy\n\n"
        "The desert rejoices and blossoms (Isaiah 35:1-2, NKJV).\n\n"
        "## Chapter Summary\n\n"
        "Isaiah 35 traces restoration from exile to Zion.\n"
    )
    problems = citations.verify_citations(report, sources, require_citations=True)
    assert not [p for p in problems if p.kind == "uncited_section"]
