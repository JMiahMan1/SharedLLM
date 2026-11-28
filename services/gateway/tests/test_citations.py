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
