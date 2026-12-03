"""Brief-named evidence: batching, the stall allowance, and source digests.

Every mission here is fictional and unrelated to any real topic: the point is
that the harness reads named items out of a brief, nudges a one-call-per-step
model to batch the rest, excuses a bounded number of first fetches from the
section-progress stall, and hands a pending section bounded excerpts of the
cached sources it references.
"""

from __future__ import annotations

from services.gateway.deliverable_sections import (
    SectionProgressStall,
    evidence_batch_nudge,
    extract_named_evidence,
    first_section_research_notice,
    remaining_named_evidence,
    required_first_fetch_cap,
    section_guidance_digest,
    section_source_digest,
    write_mode_refusal,
)

BRIEF = (
    'Fetch "harbour readings", "tide gauges", "storm notes" and "wind records" '
    "from the survey service. Write the summary as report.md."
)


def test_extract_named_evidence_finds_each_named_shape():
    text = (
        'Read "tide gauges", https://example.test/a, notes/tide.md and Section 4.2.'
    )
    items = extract_named_evidence(text)
    kinds = {item.kind for item in items}
    assert {"url", "path", "term", "reference"} <= kinds
    assert "notes/tide.md" in {item.text for item in items}
    assert "tide gauges" in {item.text for item in items}


def test_extract_named_evidence_excludes_the_deliverable_path():
    items = extract_named_evidence(BRIEF, exclude=["report.md"])
    assert [item.text for item in items] == [
        "harbour readings",
        "tide gauges",
        "storm notes",
        "wind records",
    ]


def test_one_call_per_step_gets_a_batch_nudge_with_the_remaining_items():
    items = extract_named_evidence(BRIEF, exclude=["report.md"])
    fetched = ["harbour readings"]
    remaining = remaining_named_evidence(items, fetched)
    nudge = evidence_batch_nudge(
        {"action": "SurveyReadRequest", "payload": {"ref": "harbour readings"}},
        fetched[0],
        remaining,
    )
    assert nudge is not None
    assert "3 named item(s) remain" in nudge
    for name in ("tide gauges", "storm notes", "wind records"):
        assert name in nudge
    # The ready array carries one call per remaining item, and none for the
    # item already fetched.
    assert nudge.count('"action"') == 3
    assert '"ref": "harbour readings"' not in nudge


def test_required_first_fetch_cap_is_bounded():
    assert required_first_fetch_cap(0, 12) == 0
    assert required_first_fetch_cap(2, 12) == 1
    assert required_first_fetch_cap(14, 12) == 3
    # A long brief cannot buy more than a quarter of the stall budget.
    assert required_first_fetch_cap(100, 12) == 3


def test_first_fetches_of_named_items_do_not_trip_the_stall_until_the_cap():
    stall = SectionProgressStall(4, required_first_fetch_cap=2)
    for _ in range(2):
        assert stall.observe(0, pending=True, required_first_fetch=True) is False
    assert stall.steps == 0
    # The third first fetch is over the cap, so it starts the clock.
    assert stall.observe(0, pending=True, required_first_fetch=True) is False
    assert stall.steps == 1
    for _ in range(2):
        assert stall.observe(0, pending=True) is False
    assert stall.observe(0, pending=True) is True
    assert stall.armed


def test_a_reread_still_counts_against_the_stall():
    stall = SectionProgressStall(2, required_first_fetch_cap=5)
    assert stall.observe(0, pending=True, required_first_fetch=True) is False
    assert stall.steps == 0
    assert stall.observe(0, pending=True, required_first_fetch=False) is False
    assert stall.steps == 1
    assert stall.observe(0, pending=True, required_first_fetch=False) is True
    assert stall.armed


def test_a_model_that_only_reresearches_still_trips_the_stall():
    stall = SectionProgressStall(3, required_first_fetch_cap=1)
    assert stall.observe(0, pending=True, required_first_fetch=True) is False
    trips = [
        stall.observe(0, pending=True, required_first_fetch=False)
        for _ in range(3)
    ]
    assert trips == [False, False, True]
    assert stall.armed


def test_write_mode_reason_appears_in_the_notice():
    refusal = write_mode_refusal(
        "websearchrequest",
        {"query": "another gauge"},
        {},
        deliverable_path="report.md",
        pending_sections=["1. Tide gauge calibration"],
        write_mode_reason="section-progress stall",
    )
    assert refusal is not None
    assert "WRITE MODE (section-progress stall)" in refusal
    assert "new research is paused" in refusal
    assert "1. Tide gauge calibration" in refusal


def test_first_section_named_research_is_allowed_once():
    notice = first_section_research_notice(
        "websearchrequest",
        {"query": "tide gauge calibration"},
        pending_sections=["1. Tide gauge calibration"],
        reason="section-progress stall",
    )
    assert notice is not None
    assert "allowed once" in notice
    assert "section-progress stall" in notice
    # Unrelated research is not covered by the one-shot allowance.
    assert (
        first_section_research_notice(
            "websearchrequest",
            {"query": "volcano ash"},
            pending_sections=["1. Tide gauge calibration"],
        )
        is None
    )


def test_second_deliverable_gets_the_cached_sources_it_quotes():
    sources = {
        "https://example.test/harbour": (
            "The harbour readings show a two metre surge at dawn."
        ),
        "https://example.test/wind": "Wind records list gusts of forty knots.",
    }
    digest = section_source_digest(
        ["harbour readings"],
        sources,
        source_files={
            "https://example.test/harbour": ".sources/harbour.txt",
        },
        section="1. Harbour readings",
    )
    assert digest is not None
    assert ".sources/harbour.txt" in digest
    assert "two metre surge" in digest
    # A source the section does not reference is never included.
    assert "Wind records" not in digest


def test_source_digest_caps_excerpts_and_total():
    sources = {
        "key-one": "alpha " * 500,
        "key-two": "beta " * 500,
    }
    digest = section_source_digest(
        ["alpha", "beta"],
        sources,
        max_excerpt_chars=80,
        max_total_chars=120,
    )
    assert digest is not None
    assert len(digest) < 220
    assert "alpha" in digest
    # The total cap stops before the second entry is appended.
    assert "beta" not in digest


def test_second_deliverable_guidance_digest_uses_its_brief_item():
    """The next deliverable's guidance gets the sources its own item names."""
    sources = {
        "https://example.test/harbour": (
            "The harbour readings show a two metre surge at dawn."
        ),
        "https://example.test/orchard": "The orchard yields fell after frost.",
    }
    digest = section_guidance_digest(
        "2. Compare the readings",
        ['Reuse "harbour readings" for the comparison.'],
        sources,
        source_files={
            "https://example.test/harbour": ".sources/harbour.txt",
        },
    )
    assert digest is not None
    assert ".sources/harbour.txt" in digest
    assert "two metre surge" in digest
    assert "orchard" not in digest


def test_guidance_digest_without_a_named_reference_is_none():
    assert (
        section_guidance_digest(
            "2. Compare the readings",
            ["Reuse the earlier work."],
            {"https://example.test/harbour": "The harbour readings rose."},
        )
        is None
    )


def test_source_digest_skips_unrelated_sources():
    assert (
        section_source_digest(
            ["harbour readings"],
            {"https://example.test/volcano": "Lava flows reached the shore."},
            section="1. Harbour readings",
        )
        is None
    )
