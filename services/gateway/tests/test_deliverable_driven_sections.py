"""Deliverable-driven missions: sections, skeleton, progress, and gates.

Covers the "drive missions by the deliverable, not by the step count" brief:

1. section derivation from numbered questions / bullets / no-list fallbacks;
2. the harness-written skeleton (pending marker per section);
3. pending detection and the "N of M sections answered" progress notice;
4. the escalation before the hard deadline, the output-size guard and the
   truncation notice;
5. salvage filling only still-pending sections;
6. the two mission shapes the brief names (three-question research report and a
   single-deliverable plan mission).
"""

from __future__ import annotations

import json

from services.gateway import agent_loop, citations
from services.gateway import deliverable_sections as ds
from services.gateway.deliverable_sections import (
    FALLBACK_SECTION_TITLE,
    PENDING_MARKER,
    SectionProgressStall,
    cut_off_section_correction,
    deliverable_max_write_chars,
    deliverable_progress,
    deliverable_stall_steps,
    deliverable_title_from_path,
    deliverable_write_too_large,
    derive_sections,
    merge_pending_section_bodies,
    next_section_step,
    parse_section_state,
    pending_titles,
    progress_notice,
    record_workspace_read,
    render_skeleton,
    section_budget_hint,
    section_evidence_hint,
    section_heading,
    section_patch_guidance,
    section_progress_stall_notice,
    section_progress_stall_steps,
    section_write_max_chars,
    stall_notice,
    truncated_write_notice,
    write_mode_after_progress,
    write_mode_refusal,
)

THREE_QUESTION_QUERY = (
    "Research the aiosendspin server. 1. How does the keepalive work? "
    "2. How does it recover after a failed heartbeat? 3. What did the logs show "
    "about the reconnect? Write findings as report.md with a URL for every claim."
)
PLAN_QUERY = "Write a plan for the weekend trip as plan.md"

THREE_SECTIONS = [
    "1. How does the keepalive work?",
    "2. How does it recover after a failed heartbeat?",
    "3. What did the logs show about the reconnect?",
]

DRAFT = (
    "# How the Server Keeps Alive\n\n"
    "## 1. How does the keepalive work?\n"
    "The server pings every 30 seconds.\n\n"
    "## 2. How does it recover after a failed heartbeat?\n"
    f"{PENDING_MARKER}\n\n"
    "## 3. What did the logs show about the reconnect?\n"
    f"{PENDING_MARKER}\n"
)

SALVAGE = (
    "# How the Server Keeps Alive\n\n"
    "## 1. How does the keepalive work?\n"
    "IGNORED: section 1 was already answered.\n\n"
    "## 2. How does it recover after a failed heartbeat?\n"
    "The server backs off with jitter before retrying.\n"
)


# ------------------------------------------------------------------ derivation


def test_derive_sections_uses_numbered_questions_in_order():
    sections = derive_sections(
        "Research it. 1. First question? 2. Second question? 3. Third question?"
    )
    assert sections == [
        "1. First question?",
        "2. Second question?",
        "3. Third question?",
    ]


def test_derive_sections_falls_back_to_bullets_when_unnumbered():
    sections = derive_sections("The tradeoffs are\n- cost\n- risk")
    assert sections == ["1. cost", "2. risk"]


def test_derive_sections_falls_back_to_a_single_findings_section():
    assert derive_sections(PLAN_QUERY) == [FALLBACK_SECTION_TITLE]


def test_derive_sections_is_not_tuned_to_any_one_topic():
    assert derive_sections("How does the Raven keepalive work?") == [FALLBACK_SECTION_TITLE]


def test_derive_sections_uses_last_numbered_list_when_multiple_lists_present():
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
    assert derive_sections(query) == [
        "1. Summarize the architecture.",
        "2. List the risks.",
        "3. Recommend next steps.",
    ]


# -------------------------------------------------------------------- skeleton


def test_render_skeleton_writes_one_pending_section_per_derived_item():
    skeleton = render_skeleton(
        "How the Server Keeps Alive", ["1. How does it keep alive?", "2. How does it recover?"]
    )
    assert skeleton.startswith("# How the Server Keeps Alive")
    assert "## 1. How does it keep alive?" in skeleton
    assert "## 2. How does it recover?" in skeleton
    assert skeleton.count(PENDING_MARKER) == 2
    assert skeleton.endswith(PENDING_MARKER + "\n")


def test_render_skeleton_single_section_uses_the_fallback_heading():
    skeleton = render_skeleton("Weekend Trip", [FALLBACK_SECTION_TITLE])
    assert skeleton == f"# Weekend Trip\n\n## {FALLBACK_SECTION_TITLE}\n\n{PENDING_MARKER}\n"


# ------------------------------------------------------------------- pending


def test_is_pending_body_only_for_empty_or_marker_bodies():
    from services.gateway.deliverable_sections import is_pending_body

    assert is_pending_body("") is True
    assert is_pending_body("   \n  ") is True
    assert is_pending_body(PENDING_MARKER) is True
    assert is_pending_body("  _Pending: no cited answer yet._  ") is True
    assert is_pending_body("The server pings every 30 seconds.") is False


# ------------------------------------------------------------------- progress


def test_deliverable_progress_counts_answered_and_pending_sections():
    assert deliverable_progress(DRAFT, THREE_SECTIONS) == (3, 1, [THREE_SECTIONS[1], THREE_SECTIONS[2]])
    assert pending_titles(DRAFT, THREE_SECTIONS) == [THREE_SECTIONS[1], THREE_SECTIONS[2]]
    complete = DRAFT.replace(f"{PENDING_MARKER}", "The server backs off with jitter.")
    assert deliverable_progress(complete, THREE_SECTIONS) == (3, 3, [])


def test_progress_notice_names_the_count_and_the_pending_sections():
    notice = progress_notice("report.md", 3, 1, [THREE_SECTIONS[1], THREE_SECTIONS[2]])
    assert notice.startswith("DELIVERABLE PROGRESS report.md: 1 of 3 sections answered; pending: ")
    assert "Fill sections one at a time" in notice
    assert THREE_SECTIONS[1] in notice
    assert THREE_SECTIONS[2] in notice


def test_stall_notice_tells_the_model_to_fill_with_what_it_knows():
    notice = stall_notice("report.md", [THREE_SECTIONS[0]])
    assert notice.startswith("DELIVERABLE STALL")
    assert "Fill the pending sections" in notice
    assert "marking any gaps honestly" in notice


# -------------------------------------------------------------------- notices


def test_truncated_write_notice_names_the_path_and_the_fix():
    notice = truncated_write_notice("report.md")
    assert notice.startswith("Your last write destined for report.md was cut off before it could be saved.")
    assert "Write one section at a time" in notice
    assert truncated_write_notice().startswith("Your last write was cut off before it could be saved.")


def test_oversized_write_notice_names_length_and_limit():
    notice = ds.oversized_write_notice("report.md", 12000, 8000)
    assert notice.startswith("DELIVERABLE WRITE TOO LARGE: your write to report.md was 12000 characters")
    assert "limit 8000" in notice
    assert "Write one section at a time" in notice


# -------------------------------------------------------------------- config


def test_deliverable_max_write_chars_defaults_to_eight_thousand(monkeypatch):
    monkeypatch.delenv("DELIVERABLE_MAX_WRITE_CHARS", raising=False)
    assert deliverable_max_write_chars() == 8000


def test_deliverable_max_write_chars_honors_an_override(monkeypatch):
    monkeypatch.setenv("DELIVERABLE_MAX_WRITE_CHARS", "10")
    assert deliverable_max_write_chars() == 10


def test_deliverable_stall_steps_defaults_to_eight(monkeypatch):
    monkeypatch.delenv("DELIVERABLE_STALL_STEPS", raising=False)
    monkeypatch.delenv("DELLIVERABLE_STALL_STEPS", raising=False)
    assert deliverable_stall_steps() == 8


def test_deliverable_stall_steps_honors_the_env_override(monkeypatch):
    monkeypatch.setenv("DELIVERABLE_STALL_STEPS", "3")
    assert deliverable_stall_steps() == 3


# ------------------------------------------------------------------- output guard


def test_output_size_guard_refuses_a_single_large_deliverable_write():
    refusal = deliverable_write_too_large(
        "workspacefilewriterequest", {"file_path": "report.md", "content": "x" * 9000}, "report.md"
    )
    assert refusal is not None
    assert "DELIVERABLE WRITE TOO LARGE" in refusal
    assert "9000 characters" in refusal
    assert "Write one section at a time" in refusal


def test_output_size_guard_allows_a_small_write():
    assert (
        deliverable_write_too_large(
            "workspacefilewriterequest", {"file_path": "report.md", "content": "x" * 8000}, "report.md"
        )
        is None
    )


def test_output_size_guard_ignores_other_paths_and_reads():
    assert (
        deliverable_write_too_large(
            "workspacefilewriterequest", {"file_path": "notes.md", "content": "x" * 9000}, "report.md"
        )
        is None
    )
    assert (
        deliverable_write_too_large(
            "webreadrequest", {"url": "https://example.com"}, "report.md"
        )
        is None
    )


# ------------------------------------------------------------------------ parse


def test_parse_section_state_reads_the_mission_blob():
    assert parse_section_state(json.dumps({"total": 3, "answered": 2})) == {
        "sections_total": 3,
        "sections_answered": 2,
    }
    assert parse_section_state(json.dumps({"total": 2, "answered": 5})) == {
        "sections_total": 2,
        "sections_answered": 2,
    }
    assert parse_section_state(json.dumps({"total": 3, "answered": 1}).encode()) == {
        "sections_total": 3,
        "sections_answered": 1,
    }
    assert parse_section_state("not json") is None


# --------------------------------------------------------------------- salvage


def test_salvage_only_fills_still_pending_sections():
    merged = merge_pending_section_bodies(DRAFT, SALVAGE, THREE_SECTIONS)
    # An answered section keeps its body; a pending one is filled by salvage.
    assert "The server pings every 30 seconds." in merged
    assert "The server backs off with jitter before retrying." in merged
    assert "IGNORED" not in merged


# ------------------------------------------------------------------ escalation


def _sections_gate(
    action_name: str,
    *,
    pending: list[str] | None = None,
    payload: dict | None = None,
    deadline_due: bool = False,
    escalate: bool = True,
) -> str | None:
    return agent_loop.deliverable_writing_gate(
        escalate=escalate,
        deadline_due=deadline_due,
        pending_sections=pending if pending is not None else list(THREE_SECTIONS),
        deliverable_path="report.md",
        action_name=action_name,
        payload=payload,
        research_refusal_due=True,
    )


def test_writing_gate_is_inert_without_escalation_or_pending_sections():
    assert (
        agent_loop.deliverable_writing_gate(
            escalate=False,
            deadline_due=False,
            pending_sections=list(THREE_SECTIONS),
            deliverable_path="report.md",
        )
        is None
    )
    assert _sections_gate("websearchrequest", pending=[]) is None


def test_writing_gate_allows_the_section_fill_before_the_deadline():
    assert (
        _sections_gate(
            "workspacefilepatchrequest",
            pending=list(THREE_SECTIONS),
            payload={"file_path": "report.md", "patch": [{"new_text": "the answer"}]},
        )
        is None
    )


def test_writing_gate_refuses_research_until_a_section_is_filled():
    refusal = _sections_gate(
        "webreadrequest", pending=list(THREE_SECTIONS), payload={"url": "https://example.com/x"}
    )
    assert refusal is not None
    assert "report.md" in refusal
    assert "the keepalive work?" in refusal or "How does the keepalive work?" in refusal
    assert agent_loop.deliverable_writing_gate(
        escalate=True,
        deadline_due=False,
        pending_sections=list(THREE_SECTIONS),
        deliverable_path="report.md",
        action_name="webreadrequest",
        payload={"url": "https://example.com/x"},
        research_refusal_due=False,
    ) is None


def test_writing_gate_refuses_local_workspace_reads_during_escalation():
    refusal = _sections_gate(
        "workspacefilereadrequest", pending=list(THREE_SECTIONS), payload={"file_path": "x"}
    )
    assert refusal is not None
    assert "pending sections" in refusal.lower() or "fill them" in refusal.lower()


def test_writing_gate_refuses_workspace_shell_during_escalation():
    refusal = _sections_gate(
        "workspaceshellrequest", pending=list(THREE_SECTIONS), payload={"command": "ls"}
    )
    assert refusal is not None
    assert "pending sections" in refusal.lower() or "fill them" in refusal.lower()


def test_writing_gate_allows_verification_shell_before_deadline():
    for command in [
        "pytest -q",
        "python -m pytest tests/unit -q",
        "ruff check services/gateway",
        "git status",
        "git diff --stat",
        "git add -A && git commit -m test",
        "python3 scripts/check_text_chars.py",
    ]:
        assert (
            _sections_gate(
                "workspaceshellrequest",
                pending=list(THREE_SECTIONS),
                payload={"command": command},
            )
            is None
        )


def test_writing_gate_still_refuses_read_only_shell_before_deadline():
    for command in ["cat report.md", "sed -n 1,20p report.md", "rg TODO", "git log --oneline -5"]:
        refusal = _sections_gate(
            "workspaceshellrequest",
            pending=list(THREE_SECTIONS),
            payload={"command": command},
        )
        assert refusal is not None


def test_writing_gate_allows_git_dash_c_verification_shell_before_deadline():
    for command in [
        "git -C ./repo status",
        "git -C repo add . && git -C repo commit -m test",
    ]:
        assert (
            _sections_gate(
                "workspaceshellrequest",
                pending=list(THREE_SECTIONS),
                payload={"command": command},
            )
            is None
        )


def test_writing_gate_refuses_git_dash_c_read_only_shell_before_deadline():
    for command in ["git -C ./repo log --oneline -5", "git -C repo show HEAD"]:
        refusal = _sections_gate(
            "workspaceshellrequest",
            pending=list(THREE_SECTIONS),
            payload={"command": command},
        )
        assert refusal is not None


def test_writing_gate_keeps_hard_deadline_for_verification_shell():
    refusal = _sections_gate(
        "workspaceshellrequest",
        pending=list(THREE_SECTIONS),
        payload={"command": "pytest -q"},
        deadline_due=True,
    )
    assert refusal is not None
    assert "hard deadline" in refusal.lower()


def test_writing_gate_refuses_everything_but_a_deliverable_fill_at_the_hard_deadline():
    refusal = _sections_gate(
        "webreadrequest", pending=list(THREE_SECTIONS), deadline_due=True
    )
    assert refusal is not None
    assert "hard deadline" in refusal.lower() or "REFUSED at the hard deadline" in refusal

    assert (
        _sections_gate(
            "workspacefilewriterequest",
            pending=list(THREE_SECTIONS),
            payload={"file_path": "report.md", "content": "the answer"},
            deadline_due=True,
        )
        is None
    )
    assert (
        _sections_gate(
            "workspacefilepatchrequest",
            pending=list(THREE_SECTIONS),
            payload={"file_path": "notes.md", "patch": [{"new_text": "the answer"}]},
            deadline_due=True,
        )
        is not None
    )


# ---------------------------------------------------------------- mission shapes


def test_three_question_research_report_drives_three_sections():
    sections = derive_sections(THREE_QUESTION_QUERY)
    assert sections == THREE_SECTIONS
    skeleton = render_skeleton("AiSendspin", sections)
    assert deliverable_progress(skeleton, sections) == (3, 0, list(THREE_SECTIONS))
    assert pending_titles(skeleton, sections) == list(THREE_SECTIONS)
    # The gate names the pending sections for a research mission that asks for
    # one URL per claim.
    assert _sections_gate("websearchrequest", pending=list(THREE_SECTIONS)) is not None


def test_single_deliverable_plan_mission_is_one_findings_section():
    assert derive_sections(PLAN_QUERY) == [FALLBACK_SECTION_TITLE]
    refusal = _sections_gate(
        "websearchrequest", pending=[FALLBACK_SECTION_TITLE], payload={"query": "best campsite"}
    )
    assert refusal is not None
    assert FALLBACK_SECTION_TITLE in refusal


# ------------------------------------------------------------------ deliverable budget


def test_deliverable_budget_helpers_are_the_brief_thresholds():
    assert agent_loop.DELIVERABLE_WRITE_NOW_FRACTION == 0.75
    assert agent_loop.DELIVERABLE_HARD_FRACTION == 0.85
    assert frozenset(
        {"workspacefilewriterequest", "multifileeditrequest"}
    ) == agent_loop.DELIVERABLE_WRITE_ACTIONS
    assert "workspacefilepatchrequest" in agent_loop.DELIVERABLE_FILL_ACTIONS
    assert "webreadrequest" in agent_loop._RESEARCH_BLOCK_ACTIONS
    assert agent_loop._deliverable_budget_due(75, 100, None, None) is True
    assert agent_loop._deliverable_budget_due(74, 100, None, None) is False


# ------------------------------------------------------------------ titles & refusals


def test_deliverable_title_from_path_turns_a_path_into_a_title():
    assert deliverable_title_from_path("reports/quarterly_findings.md") == "Quarterly findings"
    assert deliverable_title_from_path("plan.md") == "Plan"


def test_gate_refusal_names_the_pending_sections_and_the_fix():
    refusal = ds.gate_refusal("webreadrequest", "report.md", [THREE_SECTIONS[1]], hard=False)
    assert refusal.startswith("ACTION REFUSED (webreadrequest)")
    assert "report.md" in refusal
    assert THREE_SECTIONS[1] in refusal
    assert "WorkspaceFilePatchRequest" in refusal
    assert "one section per write" in refusal


def test_gate_refusal_at_the_hard_deadline_names_the_research_phase_over():
    refusal = ds.gate_refusal("websearchrequest", "report.md", [FALLBACK_SECTION_TITLE], hard=True)
    assert "The research phase is over" in refusal
    assert FALLBACK_SECTION_TITLE in refusal


def test_section_heading_renders_a_numbered_title():
    assert section_heading("How does it keep alive?", 2) == "## 2. How does it keep alive?"
    assert section_heading("Findings") == "## Findings"


# ------------------------------------------------------- rename-surviving citations


def test_verified_citations_merge_across_a_heading_rename():
    previous = {
        "1. How does the keepalive work?": frozenset(
            {"https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L1-L2"}
        ),
    }
    sources = {
        citations.normalize_url("https://raw.githubusercontent.com/acme/widgets/v1.2.3/src/server.py"): (
            "one\ntwo\n" + citations.UNREAD_LINE + "\n" + citations.WORKSPACE_READ_TAIL
        ),
    }
    renamed = (
        "## The keepalive mechanism\n\n"
        "The server pings every 30 seconds; see "
        "https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L1-L2.\n"
    )
    evidence = citations.verified_sections_with_citations(renamed, sources)
    assert evidence
    assert agent_loop.merge_verified_citations(previous, evidence)


def test_dropped_verified_sections_survives_a_heading_rename():
    previous = {"1. How does the keepalive work?"}
    previous_citations = {
        "1. How does the keepalive work?": frozenset(
            {"https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L1-L2"}
        ),
    }
    renamed = (
        "# How the Server Keeps Alive\n\n"
        "## The keepalive mechanism\n\n"
        "The server pings every 30 seconds; see "
        "https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L1-L2.\n\n"
        f"## 2. How does it recover after a failed heartbeat?\n{ds.PENDING_MARKER}\n\n"
        f"## 3. What did the logs show about the reconnect?\n{ds.PENDING_MARKER}\n"
    )
    assert citations.dropped_verified_sections(previous, renamed, previous_citations=previous_citations) == set()


def test_dropped_verified_sections_reports_a_genuinely_missing_section():
    assert citations.dropped_verified_sections(
        {"1. How does the keepalive work?"}, "# How the Server Keeps Alive\n\nNothing here yet.\n"
    ) == {"1. How does the keepalive work?"}


# ------------------------------------------------- every deliverable has sections

MULTI_FILE_QUERY = """Deliverables to create inside workspace demo-ws:
1. Orchard-Guide.md: A practical guide with these parts:
   1. Which soil suits apples?
   2. How often should a young tree be watered?
2. Harbor-Log.md: A captain's log covering:
   1. What did the night watch record?
   2. Which repairs are still open?
3. Kite-Plan.md: A short build plan with:
   1. Which materials are required?
   2. What is the first assembly step?
"""

MULTI_FILE_PATHS = ["Orchard-Guide.md", "Harbor-Log.md", "Kite-Plan.md"]

MULTI_FILE_SECTIONS = {
    "Orchard-Guide.md": [
        "1. Which soil suits apples?",
        "2. How often should a young tree be watered?",
    ],
    "Harbor-Log.md": [
        "1. What did the night watch record?",
        "2. Which repairs are still open?",
    ],
    "Kite-Plan.md": [
        "1. Which materials are required?",
        "2. What is the first assembly step?",
    ],
}


def test_every_deliverable_gets_sections_from_its_own_description():
    assert agent_loop.required_deliverables(MULTI_FILE_QUERY) == MULTI_FILE_PATHS
    for path in MULTI_FILE_PATHS:
        assert ds.section_titles_for_deliverable(
            MULTI_FILE_QUERY, MULTI_FILE_PATHS, path
        ) == MULTI_FILE_SECTIONS[path]
    # No file's question list is attached to another file.
    assert "Which soil suits apples?" not in MULTI_FILE_SECTIONS["Harbor-Log.md"][0]


def test_progress_counts_across_files_and_next_pending_follows_file_order():
    titles = {
        path: ds.section_titles_for_deliverable(MULTI_FILE_QUERY, MULTI_FILE_PATHS, path)
        for path in MULTI_FILE_PATHS
    }
    drafts = {
        path: render_skeleton(deliverable_title_from_path(path), titles[path])
        for path in MULTI_FILE_PATHS
    }
    # Answer only the first Orchard section.
    drafts["Orchard-Guide.md"] = drafts["Orchard-Guide.md"].replace(
        PENDING_MARKER, "Loam with good drainage.", 1
    )
    progress = {
        path: deliverable_progress(drafts[path], titles[path]) for path in MULTI_FILE_PATHS
    }
    assert sum(total for total, _a, _p in progress.values()) == 6
    assert sum(answered for _t, answered, _p in progress.values()) == 1
    path, pending = ds.first_pending_section(MULTI_FILE_PATHS, progress)
    assert path == "Orchard-Guide.md"
    assert pending == ["2. How often should a young tree be watered?"]

    # Finish Orchard; the next pending section is in the next file, in order.
    drafts["Orchard-Guide.md"] = drafts["Orchard-Guide.md"].replace(
        PENDING_MARKER, "Water deeply once a week.", 1
    )
    progress = {
        path: deliverable_progress(drafts[path], titles[path]) for path in MULTI_FILE_PATHS
    }
    path, pending = ds.first_pending_section(MULTI_FILE_PATHS, progress)
    assert path == "Harbor-Log.md"
    assert pending == MULTI_FILE_SECTIONS["Harbor-Log.md"]


def test_single_file_missions_keep_the_whole_query_derivation():
    assert ds.section_titles_for_deliverable(
        THREE_QUESTION_QUERY, ["report.md"], "report.md"
    ) == THREE_SECTIONS
    assert ds.section_titles_for_deliverable(PLAN_QUERY, ["plan.md"], "plan.md") == [
        FALLBACK_SECTION_TITLE
    ]


# ------------------------------------------- prose descriptions still name sections

PROSE_QUERY = """Deliverables to create inside workspace demo-ws:
1. Trail-Study.md: A thorough study document covering (a) term studies (alpha, beta) and (b) exegesis of P, Q and R using verbatim text, (c) the history of Zephyr, explicitly noting the old road, and (d) verified citations (URLs for every claim).
2. Lantern-Slides.md: A clear slide-by-slide presentation outline (title card, section dividers, verbatim verses, vocabulary callouts, key points, and closing reflection).
3. Hearth-Talk.md: A complete preachable manuscript (structured for a 25-35 minute talk) and an extended script with delivery cues, transitions, illustrations, verbatim readings, and practical application.
"""

PROSE_PATHS = ["Trail-Study.md", "Lantern-Slides.md", "Hearth-Talk.md"]

PROSE_SECTIONS = {
    "Trail-Study.md": [
        "Term studies",
        "Exegesis",
        "History of Zephyr",
        "Verified citations",
    ],
    "Lantern-Slides.md": [
        "Title card",
        "Section dividers",
        "Verbatim verses",
        "Vocabulary callouts",
        "Key points",
        "Closing reflection",
    ],
    "Hearth-Talk.md": [
        "Opening",
        "Delivery cues",
        "Transitions",
        "Illustrations",
        "Verbatim readings",
        "Practical application",
        "Closing",
    ],
}


def test_lettered_description_yields_one_section_per_item():
    assert ds.section_titles_for_deliverable(
        PROSE_QUERY, PROSE_PATHS, "Trail-Study.md"
    ) == PROSE_SECTIONS["Trail-Study.md"]


def test_parenthesized_description_yields_one_section_per_item():
    assert ds.section_titles_for_deliverable(
        PROSE_QUERY, PROSE_PATHS, "Lantern-Slides.md"
    ) == PROSE_SECTIONS["Lantern-Slides.md"]


def test_with_list_description_ignores_the_length_note_and_frames_a_talk():
    sections = ds.section_titles_for_deliverable(
        PROSE_QUERY, PROSE_PATHS, "Hearth-Talk.md"
    )
    assert sections == PROSE_SECTIONS["Hearth-Talk.md"]
    assert not any("25-35" in title or "minute" in title for title in sections)


def test_every_prose_deliverable_gets_more_than_the_fallback_section():
    for path in PROSE_PATHS:
        assert ds.section_titles_for_deliverable(PROSE_QUERY, PROSE_PATHS, path) == (
            PROSE_SECTIONS[path]
        )


SHARED_ITEM_QUERY = """Deliverables to create inside workspace demo-ws:
1. Lantern-Notes.md, Lantern-Notes.docx, Lantern-Script.md and Lantern-Script.docx: A complete preachable manuscript (structured for a 20-30 minute talk) and an extended script with delivery cues, transitions, illustrations, verbatim readings, and practical application.
"""

SHARED_ITEM_PATHS = ["Lantern-Notes.md", "Lantern-Script.md"]


def test_shared_item_splits_paired_descriptions_in_deliverable_order():
    descriptions = ds.deliverable_descriptions(SHARED_ITEM_QUERY, SHARED_ITEM_PATHS)
    assert "manuscript" in descriptions["Lantern-Notes.md"]
    assert "extended script" not in descriptions["Lantern-Notes.md"]
    assert "extended script" in descriptions["Lantern-Script.md"]
    assert "manuscript" not in descriptions["Lantern-Script.md"]
    assert ds.section_titles_for_deliverable(
        SHARED_ITEM_QUERY, SHARED_ITEM_PATHS, "Lantern-Notes.md"
    ) == ["Opening", "Closing"]
    script = ds.section_titles_for_deliverable(
        SHARED_ITEM_QUERY, SHARED_ITEM_PATHS, "Lantern-Script.md"
    )
    assert script[0] == "Opening"
    assert script[-1] == "Closing"
    assert "Delivery cues" in script


def test_descriptions_drop_every_file_name_and_stray_separators():
    query = """Deliverables to create inside workspace demo-ws:
1. Cedar-Study.md, Cedar-Study.docx, Cedar-Talk.md and Cedar-Talk.docx: A study document covering (a) term studies and (b) citations, , and a manuscript with delivery cues.
"""
    paths = ["Cedar-Study.md", "Cedar-Talk.md"]
    descriptions = ds.deliverable_descriptions(query, paths)
    for description in descriptions.values():
        assert "Cedar-Study" not in description
        assert "Cedar-Talk" not in description
        assert ".md" not in description
        assert ".docx" not in description
        assert ", ," not in description
        assert not description.startswith((",", "and", "or"))


def test_unpaired_shared_description_is_shared_by_every_deliverable():
    query = """Deliverables to create inside workspace demo-ws:
1. Fern-Log.md and Fern-Notes.md: A matched set covering these parts:
   1. What changed?
   2. What stayed?
"""
    paths = ["Fern-Log.md", "Fern-Notes.md"]
    expected = ["1. What changed?", "2. What stayed?"]
    for path in paths:
        assert ds.section_titles_for_deliverable(query, paths, path) == expected


def _multi_file_gate(
    action_name: str,
    payload: dict,
    *,
    deadline_due: bool = False,
    pending: list[str] | None = None,
) -> str | None:
    return agent_loop.deliverable_writing_gate(
        escalate=True,
        deadline_due=deadline_due,
        pending_sections=(
            pending if pending is not None else MULTI_FILE_SECTIONS["Harbor-Log.md"]
        ),
        deliverable_path="Harbor-Log.md",
        action_name=action_name,
        payload=payload,
        research_refusal_due=True,
        deliverable_paths=MULTI_FILE_PATHS,
    )


def test_gate_allows_sources_and_deliverable_reads_while_sections_are_pending():
    for payload, deadline in [
        ({"file_path": ".sources/harbor-notes.txt"}, False),
        ({"file_path": "Harbor-Log.md"}, False),
        ({"file_path": "Orchard-Guide.md"}, False),
        ({"file_path": ".sources/harbor-notes.txt"}, True),
        ({"file_path": "Kite-Plan.md"}, True),
    ]:
        assert (
            _multi_file_gate(
                "workspacefilereadrequest", payload, deadline_due=deadline
            )
            is None
        )
    # A read of an unrelated workspace file is still not evidence for a section.
    assert (
        _multi_file_gate(
            "workspacefilereadrequest", {"file_path": "unrelated-notes.md"}
        )
        is not None
    )


def test_gate_still_refuses_new_research_while_sections_are_pending():
    for action, payload in [
        ("websearchrequest", {"query": "best orchard soil"}),
        ("webreadrequest", {"url": "https://example.com/orchards"}),
        ("workspacefilereadrequest", {"file_path": "some-other-file.md"}),
    ]:
        refusal = _multi_file_gate(action, payload)
        assert refusal is not None
        assert "pending sections" in refusal.lower() or "fill them" in refusal.lower()
    # At the hard deadline external research is still refused.
    assert (
        _multi_file_gate(
            "webreadrequest", {"url": "https://example.com"}, deadline_due=True
        )
        is not None
    )


def test_deadline_and_salvage_see_pending_sections_in_any_file():
    progress = {
        "Orchard-Guide.md": (2, 2, []),
        "Harbor-Log.md": (2, 1, ["2. Which repairs are still open?"]),
        "Kite-Plan.md": (2, 0, list(MULTI_FILE_SECTIONS["Kite-Plan.md"])),
    }
    # The next pending section is in a later file, not silently skipped.
    assert ds.first_pending_section(MULTI_FILE_PATHS, progress) == (
        "Harbor-Log.md",
        ["2. Which repairs are still open?"],
    )
    refusal = _multi_file_gate(
        "websearchrequest",
        {"query": "harbor records"},
        deadline_due=True,
        pending=["2. Which repairs are still open?"],
    )
    assert refusal is not None
    assert "Harbor-Log.md" in refusal
    assert "Which repairs are still open?" in refusal

    # Salvage visits every deliverable that needs work, missing or still pending.
    assert ds.salvage_deliverables(
        MULTI_FILE_PATHS, missing=[], progress=progress
    ) == ["Harbor-Log.md", "Kite-Plan.md"]
    assert ds.salvage_deliverables(
        MULTI_FILE_PATHS, missing=["Orchard-Guide.md"], progress=progress
    ) == ["Orchard-Guide.md", "Harbor-Log.md", "Kite-Plan.md"]
    # A write to a later pending deliverable is still a fill, at any deadline.
    assert (
        _multi_file_gate(
            "workspacefilepatchrequest",
            {"file_path": "Kite-Plan.md", "patch": [{"new_text": "Bamboo and paper."}]},
            deadline_due=True,
            pending=list(MULTI_FILE_SECTIONS["Kite-Plan.md"]),
        )
        is None
    )


# ------------------------------------- one named section per write after a cut-off

# Two unrelated fictional mission shapes: a three-section research report and a
# docs-writing task with two files. Nothing here is tuned to a real mission.
BEACON_QUERY = (
    "Research the tide gauges. 1. How do the gauges stay calibrated? "
    "2. What happened during the storm surge? 3. Which readings are missing? "
    "Write findings as Beacon-Report.md."
)
COOKBOOK_QUERY = """Deliverables to create inside workspace demo-ws:
1. Orchard-Card.md: A short card covering:
   1. Which pears ripen first?
   2. How should the crates be stacked?
2. Kite-Card.md: A short card covering:
   1. Which knots hold best?
   2. When is the wind too strong?
"""
COOKBOOK_PATHS = ["Orchard-Card.md", "Kite-Card.md"]


def test_cut_off_refusal_names_the_next_section_and_a_budget_from_num_predict():
    sections = ds.section_titles_for_deliverable(
        BEACON_QUERY, ["Beacon-Report.md"], "Beacon-Report.md"
    )
    correction = cut_off_section_correction(
        11461, "Beacon-Report.md", sections[1:], 3072
    )
    # Derived from num_predict (3072 x 3 x 0.6), never a hardcoded character cap.
    assert str(section_write_max_chars(3072)) == "5529"
    assert "5529" in correction
    assert "cut off after 11461 characters" in correction
    assert sections[1] in correction
    assert "Beacon-Report.md" in correction
    assert "WorkspaceFilePatchRequest" in correction
    # Another output limit moves the budget with it.
    assert section_write_max_chars(2048) == 3686
    assert "3686" in next_section_step(
        "Beacon-Report.md", sections[1:], 2048
    )


def test_cut_off_refusal_shows_an_evidence_hint_when_the_skeleton_has_one():
    skeleton = (
        "# Beacon report\n\n"
        "## 1. How do the gauges stay calibrated?\n\n"
        "_Pending: no cited answer yet._\n\n"
        "## 2. What happened during the storm surge?\n\n"
        "_Pending: no cited answer yet._\n"
        "Source to use: .sources/tide-gauge-log.txt lines 40-80.\n"
    )
    hint = section_evidence_hint(
        skeleton, ["2. What happened during the storm surge?"]
    )
    assert hint == "Source to use: .sources/tide-gauge-log.txt lines 40-80."
    correction = cut_off_section_correction(
        9000,
        "Beacon-Report.md",
        ["2. What happened during the storm surge?"],
        3072,
        evidence_hint=hint,
    )
    assert ".sources/tide-gauge-log.txt lines 40-80" in correction
    # A section holding only the pending marker has no hint to show.
    assert (
        section_evidence_hint(skeleton, ["1. How do the gauges stay calibrated?"])
        is None
    )


def test_write_mode_refuses_a_full_reread_of_an_already_read_file():
    reads: dict[str, dict] = {}
    record_workspace_read(
        reads,
        "workspacefilereadrequest",
        {"path": "Beacon-Report.md", "offset_lines": 1},
        {
            "path": "Beacon-Report.md",
            "start_line": 1,
            "total_lines": 12,
            "next_offset": None,
            "content": "\n".join(f"{i}| line" for i in range(1, 13)),
        },
        4,
    )
    refusal = write_mode_refusal(
        "workspacefilereadrequest",
        {"path": "Beacon-Report.md"},
        reads,
        deliverable_path="Beacon-Report.md",
        pending_sections=["2. What happened during the storm surge?"],
        num_predict=3072,
    )
    assert refusal is not None
    assert "already read at step 4" in refusal
    assert "write section '2. What happened during the storm surge?'" in refusal
    assert "5529" in refusal


def test_write_mode_allows_reading_a_range_never_read_before():
    reads: dict[str, dict] = {}
    record_workspace_read(
        reads,
        "workspacefilereadrequest",
        {"path": "Kite-Card.md", "offset_lines": 1, "limit_lines": 50},
        {
            "path": "Kite-Card.md",
            "start_line": 1,
            "total_lines": 300,
            "next_offset": 51,
            "content": "\n".join(f"{i}| line" for i in range(1, 51)),
        },
        6,
    )
    # A later window that was never seen is legitimate evidence gathering.
    assert (
        write_mode_refusal(
            "workspacefilereadrequest",
            {"path": "Kite-Card.md", "offset_lines": 201, "limit_lines": 40},
            reads,
            deliverable_path="Kite-Card.md",
            pending_sections=["1. Which knots hold best?"],
        )
        is None
    )
    # A re-read wholly inside the seen window adds nothing.
    assert (
        write_mode_refusal(
            "workspacefilereadrequest",
            {"path": "Kite-Card.md", "offset_lines": 10, "limit_lines": 20},
            reads,
            deliverable_path="Kite-Card.md",
            pending_sections=["1. Which knots hold best?"],
        )
        is not None
    )


def test_write_mode_refuses_new_external_research_until_a_section_lands():
    refusal = write_mode_refusal(
        "websearchrequest",
        {"query": "more tide gauge records"},
        {},
        deliverable_path="Beacon-Report.md",
        pending_sections=["2. What happened during the storm surge?"],
    )
    assert refusal is not None
    assert "new research is paused" in refusal
    assert "2. What happened during the storm surge?" in refusal


ANCHOR_PATH = "Harbour-Log.md"
ANCHOR_TITLES = [
    "1. How did the crew signal?",
    "2. What did the lantern log record?",
    "3. When did the skiff return?",
]
ANCHOR_SKELETON = render_skeleton("Harbour log", ANCHOR_TITLES)


def _exact_anchor(guidance: str) -> str:
    return guidance.split("BEGIN EXACT SECTION ANCHOR\n", 1)[1].split(
        "\nEND EXACT SECTION ANCHOR", 1
    )[0]


def _patch_template(guidance: str) -> dict:
    raw = guidance.split("BEGIN READY PATCH TEMPLATE\n", 1)[1].split(
        "\nEND READY PATCH TEMPLATE", 1
    )[0]
    return json.loads(raw)


def _other_file_reads() -> dict[str, dict]:
    reads: dict[str, dict] = {}
    record_workspace_read(
        reads,
        "workspacefilereadrequest",
        {"path": "notes.md"},
        {
            "path": "notes.md",
            "start_line": 1,
            "total_lines": 1,
            "next_offset": None,
            "content": "1| The north lamp was lit.",
        },
        3,
    )
    return reads


def test_write_mode_refusal_supplies_a_patch_anchor_that_answers_the_section():
    guidance = section_patch_guidance(
        ANCHOR_SKELETON, ANCHOR_PATH, ANCHOR_TITLES, "workspace-17"
    )
    assert guidance is not None
    refusal = write_mode_refusal(
        "workspacefilereadrequest",
        {"path": "notes.md"},
        _other_file_reads(),
        deliverable_path=ANCHOR_PATH,
        pending_sections=ANCHOR_TITLES,
        patch_anchor=guidance,
    )
    assert refusal is not None
    assert guidance in refusal
    patch = _patch_template(refusal)
    assert patch["@type"] == "WorkspaceFilePatchRequest"
    assert patch["file_path"] == ANCHOR_PATH
    assert patch["workspace_id"] == "workspace-17"
    assert len(patch["chunks"]) == 1
    chunk = patch["chunks"][0]
    assert chunk["old_text"] == _exact_anchor(guidance)
    chunk["new_text"] = chunk["new_text"].replace(
        "<your section text>", "The crew used two amber flashes."
    )
    patched = ANCHOR_SKELETON.replace(chunk["old_text"], chunk["new_text"], 1)
    assert pending_titles(patched, ANCHOR_TITLES) == ANCHOR_TITLES[1:]


def test_write_mode_deliverable_read_returns_the_anchor_without_a_refusal():
    guidance = section_patch_guidance(
        ANCHOR_SKELETON, ANCHOR_PATH, ANCHOR_TITLES, "workspace-17"
    )
    response = write_mode_refusal(
        "workspacefilereadrequest",
        {"path": "./Harbour-Log.md", "limit_lines": 60},
        {},
        deliverable_path=ANCHOR_PATH,
        pending_sections=ANCHOR_TITLES,
        patch_anchor=guidance,
    )
    assert response == guidance
    assert "WRITE MODE" not in response
    assert "already read" not in response


def test_identical_write_mode_refusal_says_it_is_repeating_and_shows_anchor():
    guidance = section_patch_guidance(
        ANCHOR_SKELETON, ANCHOR_PATH, ANCHOR_TITLES, "workspace-17"
    )
    arguments = {
        "deliverable_path": ANCHOR_PATH,
        "pending_sections": ANCHOR_TITLES,
        "patch_anchor": guidance,
    }
    first = write_mode_refusal(
        "workspacefilereadrequest",
        {"path": "notes.md"},
        _other_file_reads(),
        **arguments,
    )
    second = write_mode_refusal(
        "workspacefilereadrequest",
        {"path": "notes.md"},
        _other_file_reads(),
        previous_refusal=first,
        **arguments,
    )
    assert first is not None and second is not None
    assert second != first
    assert "this exact request was already refused; the anchor you need is below" in second
    assert _exact_anchor(second) == _exact_anchor(first)


def test_patch_anchor_is_bounded_verbatim_and_preserves_non_ascii_text():
    text = ANCHOR_SKELETON.replace(
        PENDING_MARKER,
        "_Pending: cafe\u0301 東京 λ._\n" + "x" * 1500,
        1,
    )
    guidance = section_patch_guidance(
        text, ANCHOR_PATH, ANCHOR_TITLES, "workspace-17"
    )
    assert guidance is not None
    anchor = _exact_anchor(guidance)
    assert len(anchor) <= 1200
    assert anchor == text[text.index(anchor):text.index(anchor) + len(anchor)]
    assert "cafe\u0301 東京 λ" in anchor
    assert "ANCHOR TRUNCATED" in guidance
    assert _patch_template(guidance)["chunks"][0]["old_text"] == anchor


def test_section_steering_accepts_the_exact_patch_anchor():
    guidance = section_patch_guidance(
        ANCHOR_SKELETON, ANCHOR_PATH, ANCHOR_TITLES, "workspace-17"
    )
    assert guidance in next_section_step(
        ANCHOR_PATH, ANCHOR_TITLES, 3072, patch_anchor=guidance
    )
    assert guidance in cut_off_section_correction(
        9000, ANCHOR_PATH, ANCHOR_TITLES, 3072, patch_anchor=guidance
    )
    assert guidance in section_progress_stall_notice(
        ANCHOR_PATH, ANCHOR_TITLES, 3072, patch_anchor=guidance
    )


def test_write_mode_ends_as_soon_as_a_section_is_answered():
    assert write_mode_after_progress(True, 0, 0) is True  # nothing landed yet
    assert write_mode_after_progress(True, 0, 1) is False  # one section answered
    assert write_mode_after_progress(True, None, 3) is True  # first observation
    assert write_mode_after_progress(False, 0, 1) is False  # already normal


def test_section_budget_hint_is_stated_from_the_start():
    multi = section_budget_hint(3072, file_count=2)
    single = section_budget_hint(3072, file_count=1)
    for hint in (multi, single):
        assert "Write one section per write call" in hint
        assert "at most 5529 chars" in hint
    assert "across 2 files" in multi
    assert "across" not in single


def test_progress_notice_states_the_per_write_budget_for_multi_and_single_files():
    multi = progress_notice(
        "Kite-Card.md", 4, 1, ["2. When is the wind too strong?"],
        file_count=2, max_chars=5529,
    )
    single = progress_notice(
        "Beacon-Report.md", 3, 0, ["1. How do the gauges stay calibrated?"],
        file_count=1, max_chars=5529,
    )
    for notice in (multi, single):
        assert "one section per write call, at most 5529 chars per section" in notice
    assert "across 2 files" in multi


def test_two_unrelated_mission_shapes_keep_their_own_section_lists():
    # Research report with three sections.
    report = ds.section_titles_for_deliverable(
        BEACON_QUERY, ["Beacon-Report.md"], "Beacon-Report.md"
    )
    assert len(report) == 3
    # Docs-writing task with two files, each with its own two sections.
    for path in COOKBOOK_PATHS:
        assert len(
            ds.section_titles_for_deliverable(COOKBOOK_QUERY, COOKBOOK_PATHS, path)
        ) == 2
    assert ds.section_titles_for_deliverable(
        COOKBOOK_QUERY, COOKBOOK_PATHS, "Orchard-Card.md"
    ) != ds.section_titles_for_deliverable(
        COOKBOOK_QUERY, COOKBOOK_PATHS, "Kite-Card.md"
    )


# ------------------------------------- section progress beats "new sources"

def test_section_progress_stall_steps_comes_from_the_budget(monkeypatch):
    monkeypatch.delenv("SECTION_PROGRESS_STALL_STEPS", raising=False)
    assert section_progress_stall_steps(60) == 12
    assert section_progress_stall_steps(40) == 8
    assert section_progress_stall_steps(100) == 20
    # A short mission still gets at least eight evidence steps.
    assert section_progress_stall_steps(10) == 8
    assert section_progress_stall_steps(None) == 8


def test_section_progress_stall_steps_honors_the_env_override(monkeypatch):
    monkeypatch.setenv("SECTION_PROGRESS_STALL_STEPS", "3")
    assert section_progress_stall_steps(60) == 3


def test_single_file_mission_trips_the_section_progress_stall(monkeypatch):
    """New sources every step never reset the clock without an answer."""
    monkeypatch.delenv("SECTION_PROGRESS_STALL_STEPS", raising=False)
    title = "Beacon-Report.md"
    titles = ds.section_titles_for_deliverable(BEACON_QUERY, [title], title)
    stall = SectionProgressStall(section_progress_stall_steps(40))
    sources: set[str] = set()
    tripped_at = None
    for step in range(1, 10):
        # A brand new source lands every step; it must not count as progress.
        sources.add(f"https://example.test/tide/{step}")
        tripped = stall.observe(0, pending=True)
        assert tripped == (step == 8)
        if tripped:
            tripped_at = step
    assert tripped_at == 8
    assert stall.armed
    assert len(sources) == 9

    notice = section_progress_stall_notice(title, titles, 3072)
    assert titles[0] in notice
    assert title in notice
    assert "5529" in notice
    assert "new research" in notice


def test_multi_file_mission_names_the_first_pending_file_and_section(monkeypatch):
    monkeypatch.delenv("SECTION_PROGRESS_STALL_STEPS", raising=False)
    titles = {
        path: ds.section_titles_for_deliverable(COOKBOOK_QUERY, COOKBOOK_PATHS, path)
        for path in COOKBOOK_PATHS
    }
    stall = SectionProgressStall(section_progress_stall_steps(60))
    for step in range(1, 13):
        assert stall.observe(0, pending=True) is (step == 12)
    assert stall.armed
    path = COOKBOOK_PATHS[0]
    notice = section_progress_stall_notice(path, titles[path], 2048)
    assert path in notice
    assert titles[path][0] in notice
    assert str(section_write_max_chars(2048)) in notice
    assert titles[COOKBOOK_PATHS[1]][0] not in notice


def test_answering_a_section_resets_the_section_progress_stall():
    stall = SectionProgressStall(4)
    for _ in range(3):
        assert stall.observe(0, pending=True) is False
    assert stall.observe(0, pending=True) is True
    assert stall.armed and stall.steps == 4
    # One answered section clears the clock and the armed state.
    assert stall.observe(1, pending=True) is False
    assert not stall.armed and stall.steps == 0
    # Three more unanswered steps stay under the threshold...
    for _ in range(3):
        assert stall.observe(1, pending=True) is False
    # ...and the fourth arms it again.
    assert stall.observe(1, pending=True) is True
    assert stall.armed and stall.steps == 4


def test_a_mission_that_answers_sections_steadily_never_trips(monkeypatch):
    monkeypatch.delenv("SECTION_PROGRESS_STALL_STEPS", raising=False)
    stall = SectionProgressStall(section_progress_stall_steps(60))
    for answered in range(1, 31):
        assert stall.observe(answered, pending=True) is False
        assert not stall.armed
        assert stall.steps == 0


def test_answering_every_section_idles_the_section_progress_stall():
    stall = SectionProgressStall(4)
    for _ in range(4):
        stall.observe(0, pending=True)
    assert stall.armed
    assert stall.observe(3, pending=False) is False
    assert not stall.armed and stall.steps == 0


def test_armed_section_progress_stall_refuses_research_and_full_rereads():
    title = "Beacon-Report.md"
    titles = ds.section_titles_for_deliverable(BEACON_QUERY, [title], title)
    stall = SectionProgressStall(3)
    for _ in range(3):
        stall.observe(0, pending=True)
    assert stall.armed

    reads: dict[str, dict] = {}
    record_workspace_read(
        reads,
        "workspacefilereadrequest",
        {"path": "tide-notes.md", "offset_lines": 1},
        {
            "path": "tide-notes.md",
            "start_line": 1,
            "total_lines": 5,
            "next_offset": None,
            "content": "\n".join(f"{i}| line" for i in range(1, 6)),
        },
        2,
    )
    research = write_mode_refusal(
        "websearchrequest",
        {"query": "another tide gauge"},
        reads,
        deliverable_path=title,
        pending_sections=titles,
        num_predict=3072,
    )
    assert research is not None
    assert titles[0] in research and title in research and "5529" in research
    reread = write_mode_refusal(
        "workspacefilereadrequest",
        {"path": "tide-notes.md"},
        reads,
        deliverable_path=title,
        pending_sections=titles,
    )
    assert reread is not None and "already read" in reread

    # The same state refuses new research through the section escalation.
    assert (
        agent_loop.deliverable_writing_gate(
            escalate=stall.armed,
            deadline_due=False,
            pending_sections=titles,
            deliverable_path=title,
            action_name="websearchrequest",
            payload={"query": "another tide gauge"},
            research_refusal_due=True,
            deliverable_paths=[title],
        )
        is not None
    )
    # Writing the named section is the one allowed move.
    assert (
        agent_loop.deliverable_writing_gate(
            escalate=stall.armed,
            deadline_due=False,
            pending_sections=titles,
            deliverable_path=title,
            action_name="workspacefilepatchrequest",
            payload={"file_path": title, "content": "The gauges are calibrated monthly."},
            deliverable_paths=[title],
        )
        is None
    )


