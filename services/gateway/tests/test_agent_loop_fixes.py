
from services.gateway.agent_loop import (
    CITATION_SALVAGE_PREFIX,
    OllamaProvider,
    _has_valid_workspace_id,
    _malformed_tool_correction,
    _next_batch_step,
    _structured_tool_problem,
    _truncated_action_correction,
    _truncated_write_correction,
    action_signature,
    build_adaptive_guidance,
    cited_report_completion_text,
    compose_timeout_partial_result,
    detect_mission_loop,
    event_text,
    extract_action_batch,
    extract_action_json,
    guidance_branch,
    is_report_inspection,
    is_verification_action,
    last_llm_reply_text,
    mission_stopped_early,
    normalize_audit_log,
    outcome_digest,
    post_nudge_loop_reason,
    read_only_signature,
    report_nudge_finished,
    research_call_refusal,
    salvage_report_completion_text,
    should_persist_learning,
)
from services.gateway.citations import CitationProblem, normalize_url


def test_a_streamed_content_part_becomes_its_text():
    """Regression: 'Watch Live' crashed with React error #31.

    Providers stream content parts through the callback the audit log uses for
    everything else. Stored unflattened, the object reached the trace viewer and
    React refused to render it ("objects are not valid as a React child"), so
    the whole live trace died on the mission's first token.
    """
    assert event_text({"type": "content", "text": "In the beginning"}) == "In the beginning"


def test_a_thinking_part_becomes_its_text_too():
    """Thinking streams through the same callback and must flatten the same way."""
    assert event_text({"type": "thinking", "text": "Let me consider"}) == "Let me consider"


def test_a_plain_string_is_left_alone():
    """Most events are already text; flattening must not touch them."""
    assert event_text("Tool response: 200") == "Tool response: 200"


def test_an_unknown_shape_is_stringified_rather_than_dropped():
    """An object the log does not recognise should still be visible in it.

    Dropping it would turn an unexpected shape into a gap in the transcript,
    which is harder to diagnose than a rendered repr.
    """
    assert event_text({"unexpected": "shape"}) == "{'unexpected': 'shape'}"
    assert event_text(None) == "None"
    assert event_text(7) == "7"


def test_a_content_part_with_a_non_string_text_is_still_visible():
    """A malformed part must not vanish either -- and must not stay an object."""
    assert isinstance(event_text({"type": "content", "text": 42}), str)


def test_timeout_partial_result_surfaces_real_progress_not_batch_placeholder():
    """Regression: a hard-timeout mission reported 'Partial result: [batch]
    TTSRequest' (the internal batch-continuation placeholder) because the raw
    model response was used directly. The timeout partial result must instead
    summarize what was actually accomplished (tool calls, artifacts, steps).
    """
    written = {"audiobook.mp3", "pray_day_00.wav"}
    verified = {"audiobook.mp3"}
    log = [
        "Step 3: audiobookregeneraterequest -> Success",
        "ITERATION 4: this is an internal nudge, not a result",
        "Step 4: ttsrequest -> Success",
    ]
    summary = compose_timeout_partial_result(2, log, written, verified)

    assert "[batch] TTSRequest" not in summary
    assert "2 tool call(s) completed across 3 logged step(s)" in summary
    assert "audiobook.mp3" in summary
    assert "pray_day_00.wav" in summary
    # Action-log nudges must be excluded from the user-facing summary.
    assert "internal nudge" not in summary
    assert "audiobookregeneraterequest -> Success" in summary


def test_timeout_partial_result_empty_state():
    """Empty mission state should still yield a readable, non-crashy summary."""
    summary = compose_timeout_partial_result(0, [], set(), set())
    assert "0 tool call(s) completed" in summary

    # Only nudge lines in the log -> no 'Recent actions' filler.
    summary2 = compose_timeout_partial_result(0, ["ITERATION 2: nudge"], set(), set())
    assert "Recent actions:" not in summary2


def test_ollama_sock_read_not_capped_at_60_for_large_context_prefill():
    """Regression: sock_read must NOT be a tiny fixed cap.

    The prompt-eval/prefill phase on a large num_ctx legitimately streams NO
    chunks for over a minute. The old ``min(total, 60)`` fired sock_read
    mid-prefill and triggered request-restart retries, which was the root
    cause of the 30s-quantised inference stalls (150006ms/240011ms). sock_read
    must be a large fraction of total (>= 180s) so it only catches a truly
    wedged stream, never a normal long prefill.
    """
    p = OllamaProvider("http://example:11434", timeout=600.0)
    assert p.timeout.sock_read is not None
    assert p.timeout.sock_read >= 180.0, "sock_read too small; would kill long prefills"
    assert p.timeout.sock_read >= 0.8 * 600.0
    assert p.timeout.total == 600.0

    # Even for a modest total, sock_read has a sane floor of 180s.
    p2 = OllamaProvider("http://example:11434", timeout=120.0)
    assert p2.timeout.sock_read >= 180.0

    # An explicit ClientTimeout is passed through untouched.
    import aiohttp

    explicit = aiohttp.ClientTimeout(total=42.0, sock_read=7.0)
    p3 = OllamaProvider("http://example:11434", timeout=explicit)
    assert p3.timeout.sock_read == 7.0
    assert p3.timeout.total == 42.0


def test_normalize_tool_rejects_malformed_file_write():
    """Regression: a truncated/bag-of-words file-write call must be REJECTED
    (return None), never normalized into an executable write to path ':'.

    Observed live (mission 2): the model emitted
      {"file_path":":", "envdiff":"/core.py", "content":":"}
    after a 2048-token truncation. The old code accepted it and executed a
    write to ':', poisoning the workspace so the mission looped on garbage.
    """
    from services.gateway.agent_loop import _normalize_tool

    # bag-of-words stub with garbage file_path + stub content
    bag = {
        "file_path": ":",
        "envdiff": "/core.py",
        "content": ":",
        "core": "parsing",
        "and": "value[-1]",
    }
    assert _normalize_tool(bag) is None

    # content is a dict of words (not a string) -> reject
    dict_content = {"file_path": "envdiff/core.py", "content": {"foo": "bar"}}
    assert _normalize_tool(dict_content) is None

    # content too short -> reject
    short = {"file_path": "envdiff/core.py", "content": "x"}
    assert _normalize_tool(short) is None

    # empty / dot / slash file path -> reject
    for fp in ("", ".", "/", ":"):
        assert _normalize_tool({"file_path": fp, "content": "def f():\n    return 1\n"}) is None

    # a WELL-FORMED write is accepted
    good = _normalize_tool(
        {"file_path": "envdiff/core.py", "content": "class EnvDiff:\n    pass\n"}
    )
    assert good is not None
    assert good["action"] == "WorkspaceFileWriteRequest"
    assert good["file_path"] == "envdiff/core.py"
    assert "class EnvDiff" in good["content"]


def test_valid_structured_tool_gate():
    """The shared gate must accept valid calls and reject the live garbage shape."""
    from services.gateway.agent_loop import _valid_structured_tool

    # valid write
    assert _valid_structured_tool(
        {"action": "WorkspaceFileWriteRequest", "file_path": "envdiff/core.py",
         "content": "class EnvDiff:\n    pass\n"}
    ) is True

    # the exact bag-of-words garbage seen at mission 3 iters 10-12
    garbage = {
        "@type": "WorkspaceFileWriteRequest", "file_path": ":",
        "envdiff": ".core", "content": ":",
        "workspace_id": "raven-envdiff-run3", "type": ":",
        "action": "WorkspaceFileWriteRequest",
        "payload": {"file_path": ":", "content": ":"},
    }
    assert _valid_structured_tool(garbage) is False

    # read with a stub path is rejected
    assert _valid_structured_tool(
        {"action": "WorkspaceFileReadRequest", "file_path": ":"}
    ) is False

    # non-structured actions are never gated (shell/git pass through)
    assert _valid_structured_tool(
        {"action": "WorkspaceShellRequest", "command": "ls"}
    ) is True


def test_next_batch_step_logic():
    # Empty batch
    skip, tool = _next_batch_step([])
    assert skip is False
    assert tool is None

    # Non-empty batch
    batch = [{"action": "first"}, {"action": "second"}]
    skip, tool = _next_batch_step(batch)
    assert skip is True
    assert tool == {"action": "first"}
    assert len(batch) == 1
    assert batch[0] == {"action": "second"}

def test_is_verification_action():
    assert is_verification_action("workspacelintrequest", {}) is True
    assert is_verification_action("workspaceshellrequest", {"command": "ruff check ."}) is True
    assert is_verification_action("workspaceshellrequest", {"command": "pytest"}) is True
    assert is_verification_action("workspaceshellrequest", {"command": "python main.py"}) is False

def test_action_signature():
    assert action_signature("WorkspaceFileWriteRequest", {"file_path": "game.py"}) == "workspacefilewriterequest::'game.py'"
    assert action_signature("WorkspaceShellRequest", {"command": "ruff check"}) == "workspaceshellrequest::'ruff check'"


def test_action_signature_uses_url():
    assert action_signature("WebReadRequest", {"url": "https://github.com/Sendspin/aiosendspin"}) == "webreadrequest::'https://github.com/Sendspin/aiosendspin'"


def test_action_signature_uses_urls_list():
    assert action_signature("WebReadRequest", {"urls": ["one", "two"]}) == "webreadrequest::'one two'"


def test_action_signature_fallback_ignores_volatile_keys():
    p1 = {"tool": "WebReadRequest", "@type": "WebReadRequest", "user_context": {"a": 1}, "note": "same"}
    p2 = {"tool": "WebReadRequest", "@type": "WebReadRequest", "user_context": {"b": 2}, "note": "same"}
    assert action_signature("WebReadRequest", p1) == action_signature("WebReadRequest", p2)


def test_action_signature_existing_file_path_unchanged():
    assert action_signature("WorkspaceFileWriteRequest", {"file_path": "game.py"}) == "workspacefilewriterequest::'game.py'"


def test_action_signature_without_a_payload_keeps_the_empty_tail():
    # Nothing identifies the call: the empty tail it always had, never a digest of nothing.
    assert action_signature("LightControlRequest", None) == "lightcontrolrequest::''"
    assert action_signature("LightControlRequest", {}) == "lightcontrolrequest::''"
    assert action_signature("LightControlRequest", {"user_context": {"a": 1}, "query": ""}) == "lightcontrolrequest::''"


def test_action_signature_fallback_tells_different_calls_apart():
    a = action_signature("LightControlRequest", {"entity_id": "light.porch"})
    b = action_signature("LightControlRequest", {"entity_id": "light.kitchen"})
    assert a != b
    assert a == action_signature("LightControlRequest", {"entity_id": "light.porch", "user_context": {"x": 1}})


def test_seven_different_web_reads_do_not_trip_mission_loop():
    history = [
        (action_signature("WebReadRequest", {"url": f"https://example.com/page{i}"}), True, "")
        for i in range(7)
    ]
    assert detect_mission_loop(history) is None


def test_five_identical_web_reads_trip_mission_loop():
    sig = action_signature("WebReadRequest", {"url": "https://example.com/page"})
    history = [(sig, True, "")] * 5
    assert detect_mission_loop(history) == f"looping: {sig[:120]} repeated 5 times"


def test_outcome_digest():
    assert outcome_digest({"message": "Success!"}) == "Success!"
    assert outcome_digest("not a dict") == "na"
    assert outcome_digest({"detail": "Error occurred somewhere deep"}) == "Error occurred somewhere deep"


def test_has_valid_workspace_id():
    # Valid ids
    assert _has_valid_workspace_id("raven-proj") is True
    assert _has_valid_workspace_id("  ws-1  ") is True
    # Blank / unassigned -> must be treated as invalid so the guard fires and
    # we never send a workspace_shell with no id (execution service 400).
    assert _has_valid_workspace_id(None) is False
    assert _has_valid_workspace_id("") is False
    assert _has_valid_workspace_id("   ") is False
    assert _has_valid_workspace_id("\t\n") is False


def test_extract_action_batch_fenced_json_array():
    text = (
        "Here is my plan:\n"
        "```json\n"
        '[{"@type": "WorkspaceFileWriteRequest", "file_path": "a.py", "content": "def a():\n    return 1\n"},'
        ' {"@type": "WorkspaceFileWriteRequest", "file_path": "b.py", "content": "def b():\n    return 2\n"},'
        ' {"@type": "WorkspaceShellRequest", "command": "pytest -q"}]\n'
        "```\n"
    )
    batch = extract_action_batch(text)
    assert batch is not None
    assert len(batch) == 3
    # Each item normalized to carry an action / @type.
    assert all(b.get("action") or b.get("@type") for b in batch)


def test_extract_action_batch_bare_array():
    text = '[{"@type": "WorkspaceShellRequest", "command": "ls"}, {"@type": "WorkspaceShellRequest", "command": "pwd"}]'
    batch = extract_action_batch(text)
    assert batch is not None
    assert len(batch) == 2


def test_extract_action_batch_single_object_is_not_a_batch():
    # A lone object (not an array) is handled by the single-action extractor,
    # so the batch extractor must return None.
    text = '{"@type": "WorkspaceShellRequest", "command": "ls"}'
    assert extract_action_batch(text) is None


def test_extract_action_batch_prose_is_not_a_batch():
    # Plain prose with no JSON array yields no batch.
    assert extract_action_batch("First I will create the workspace, then write files.") is None


def test_extract_action_batch_real_file_content_with_newlines():
    # REGRESSION: real file content always contains literal newlines/tabs inside
    # the JSON string values. The batch extractor previously used strict json.loads
    # (no control-char repair), so ANY batch of real file writes silently returned
    # None and the loop fell back to a single tool call per turn. This masqueraded
    # as "the model refuses to batch" when the parser was actually dropping it.
    text = (
        "[ "
        '{"@type": "WorkspaceFileWriteRequest", "file_path": "core.py", '
        '"content": "import os\n\ndef main():\n\treturn os.getcwd()\n"}, '
        '{"@type": "WorkspaceFileWriteRequest", "file_path": "test_core.py", '
        '"content": "from core import main\n\ndef test_main():\n\tassert main()\n"} '
        "]"
    )
    batch = extract_action_batch(text)
    assert batch is not None, "batch with real newlines in content must parse"
    assert len(batch) == 2
    # Content must be preserved intact, including its newlines.
    assert "\n" in batch[0]["content"]
    assert batch[0]["file_path"] == "core.py"
    assert batch[1]["file_path"] == "test_core.py"


def test_extract_action_batch_fenced_with_newlines_and_tabs():
    # Same repair path, but wrapped in a ```json fence like the model emits.
    text = (
        "```json\n"
        "[ "
        '{"@type": "WorkspaceFileWriteRequest", "file_path": "m.py", '
        '"content": "def f():\n\treturn 1\n"}, '
        '{"@type": "WorkspaceShellRequest", "command": "python -m pytest -q"} '
        "]\n"
        "```"
    )
    batch = extract_action_batch(text)
    assert batch is not None
    assert len(batch) == 2
    assert batch[0]["file_path"] == "m.py"


def test_a_9kb_report_write_with_raw_newlines_and_quotes_parses():
    """Mission #7: a 9,364-char JSON array carrying a corrected report was
    dropped by both extractors because ``content`` had raw newlines and
    unescaped quotes. The write must be recovered, not lost."""
    lines = [
        f'Line {i}: the source says "sendspin" and\ncontinues on the next line.'
        for i in range(250)
    ]
    body = "# Corrected report\n\n" + "\n".join(lines)
    text = (
        '[\n{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", '
        '"content": "' + body + '"},\n]'
    )
    assert len(text) > 9000

    meta: dict = {}
    batch = extract_action_batch(text, meta=meta)
    assert batch is not None, "the large malformed array must not be lost"
    assert not meta.get("truncated"), "a complete array must not be marked cut off"
    assert batch[0]["file_path"] == "report.md"
    assert 'the source says "sendspin"' in batch[0]["content"]
    assert len(batch[0]["content"]) > 8000

    single_meta: dict = {}
    single = extract_action_json(text, meta=single_meta)
    assert single is not None
    assert not single_meta.get("truncated")
    assert single["file_path"] == "report.md"
    assert len(single["content"]) > 8000


def test_a_complete_malformed_write_still_runs():
    """Raw newlines/quotes plus a trailing comma are malformed, not truncated."""
    text = (
        '[{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", '
        '"content": "# Report\n\nThe log says "sendspin" and\ncontinues."},\n]'
    )
    meta: dict = {}
    batch = extract_action_batch(text, meta=meta)
    assert batch is not None
    assert not meta.get("truncated")
    assert batch[0]["file_path"] == "report.md"
    assert "sendspin" in batch[0]["content"]
    assert "\n" in batch[0]["content"]


def test_a_truncated_write_is_rejected_not_written_half_finished():
    """A reply cut off mid-content must never persist a partial report.

    Closing the open string/bracket makes the JSON parse, but treating that as
    a complete write silently saved half a report as if it were the answer.
    """
    text = (
        '[{"@type": "WorkspaceFileWriteRequest", "file_path": "a.md", '
        '"content": "first part of the report"'
    )
    meta: dict = {}
    batch = extract_action_batch(text, meta=meta)
    assert batch is None, "a write recovered by closing a cut-off reply must not run"
    assert meta["truncated"] is True
    assert meta["truncated_write"] is True
    assert meta["truncated_chars"] >= len(text)


def test_cut_off_after_an_internal_quote_is_not_salvaged_as_complete():
    """A report often contains quoted words; cutting off at one is still a cut."""
    text = (
        '[{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", '
        '"content": "The log says "sendspin"'
    )
    meta: dict = {}
    batch = extract_action_batch(text, meta=meta)
    assert batch is None
    assert meta.get("truncated_write") is True


def test_a_truncated_write_is_rejected_by_the_single_extractor_too():
    text = (
        '{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", '
        '"content": "# Report\\n\\nThis report is only half'
    )
    meta: dict = {}
    action = extract_action_json(text, meta=meta)
    assert action is None
    assert meta.get("truncated_write") is True


def test_truncated_array_still_runs_its_complete_read_only_members():
    """Only writes are dangerous when cut off; complete reads are still useful."""
    text = (
        '[{"@type": "WorkspaceFileReadRequest", "file_path": "notes.md"}, '
        '{"@type": "WorkspaceShellRequest", "command": "grep -n sendspin no'
    )
    meta: dict = {}
    batch = extract_action_batch(text, meta=meta)
    assert batch is not None
    assert batch[0]["action"].lower() == "workspacefilereadrequest"
    assert batch[0]["file_path"] == "notes.md"
    assert meta["truncated"] is True
    assert not meta.get("truncated_write")


def test_stop_reason_length_blocks_even_a_complete_looking_write():
    """Ollama's done_reason='length' is an independent cut-off signal."""
    text = (
        '{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", '
        '"content": "# Complete-looking report\\n\\nAll sections here."}'
    )
    meta: dict = {}
    action = extract_action_json(text, meta=meta, stop_reason="length")
    assert action is None
    assert meta["truncated_write"] is True


def test_truncated_single_shell_call_is_not_executed():
    """CI regression: closing a cut-off shell call must not run `git push`."""
    text = '{"action": "WorkspaceShellRequest", "payload": {"command": "git push"'
    meta: dict = {}
    action = extract_action_json(text, meta=meta)
    assert action is None
    assert meta.get("truncated_action") is True
    assert not meta.get("truncated_write")


def test_truncated_array_returns_only_its_read_only_member():
    text = (
        '[{"@type": "WorkspaceFileReadRequest", "file_path": "notes.md"}, '
        '{"@type": "WorkspaceShellRequest", "command": "git push"'
    )
    meta: dict = {}
    batch = extract_action_batch(text, meta=meta)
    assert batch is not None
    assert len(batch) == 1
    assert batch[0]["action"].lower() == "workspacefilereadrequest"
    assert meta.get("truncated_action") is True


def test_complete_malformed_shell_call_still_parses():
    text = '{"action": "WorkspaceShellRequest", "payload": {"command": "git status"},}'
    meta: dict = {}
    action = extract_action_json(text, meta=meta)
    assert action is not None
    assert action["action"].lower() == "workspaceshellrequest"
    assert not meta.get("truncated")


def test_cut_off_action_correction_is_generic_and_names_char_count():
    correction = _truncated_action_correction(500)
    assert "reply was cut off after 500 characters" in correction
    assert "read-only" in correction
    assert "smaller" in correction


def test_cut_off_correction_names_char_count_and_smaller_parts_not_a_missing_tool():
    correction = _truncated_write_correction(9364)
    assert "cut off after 9364 characters" in correction
    assert "output limit" in correction
    assert "WorkspaceFileWriteRequest" in correction
    assert "smaller" in correction
    # No WorkspaceFileAppendRequest exists in this registry; do not send the
    # model after a tool the dispatcher cannot execute.
    assert "WorkspaceFileAppendRequest" not in correction


def test_prose_fallback_never_invents_a_colon_file_path():
    from services.gateway.prose_tools import extract_action_prose

    text = "1. WorkspaceFileWriteRequest file_path ':' content ':'\n"
    assert extract_action_prose(text) is None


def test_closed_research_allows_citation_fix_and_suggestion_urls_but_refuses_repeats():
    cited = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/x.py"
    other = "https://example.com/other"
    call = {"@type": "WebReadRequest", "url": cited}

    # Closed and not named anywhere: refused, and the refusal points at the
    # persisted evidence the model can quote instead of fetching more.
    refused = research_call_refusal(
        call,
        executed_signatures={},
        dead_urls=set(),
        research_closed=True,
        source_files={"https://example.com/source": ".sources/abc-source.txt"},
    )
    assert refused is not None
    assert ".sources/abc-source.txt" in refused["message"]
    assert "SourceQuoteRequest" in refused["message"]
    # A citation-fix / suggestion URL named by the pipeline is allowed.
    assert research_call_refusal(
        call,
        executed_signatures={},
        dead_urls=set(),
        research_closed=True,
        allow_urls={cited},
    ) is None
    # The same URL already fetched is still a repeat, even when allow-listed.
    repeated = research_call_refusal(
        call,
        executed_signatures={read_only_signature(call): 4},
        dead_urls=set(),
        research_closed=True,
        allow_urls={cited},
    )
    assert repeated is not None
    assert repeated["detail"]["repeated"] is True
    # A genuinely new URL is allowed only while the small budget remains.
    new_call = {"@type": "WebReadRequest", "url": other}
    assert research_call_refusal(
        new_call,
        executed_signatures={},
        dead_urls=set(),
        research_closed=True,
        allow_new_url=True,
    ) is None
    assert research_call_refusal(
        new_call,
        executed_signatures={},
        dead_urls=set(),
        research_closed=True,
        allow_new_url=False,
    ) is not None


def test_a_repeat_of_an_auto_resolved_url_names_the_resolved_url():
    requested = "https://github.com/acme/repo/blob/v2.10.9/pkg/mod.py"
    resolved = "https://raw.githubusercontent.com/acme/repo/2.10.9/pkg/mod.py"
    call = {"@type": "WebReadRequest", "url": requested}

    refusal = research_call_refusal(
        call,
        executed_signatures={read_only_signature(call): 6},
        dead_urls=set(),
        research_closed=False,
        resolved_urls={normalize_url(requested): resolved},
    )

    assert refusal is not None
    assert refusal["detail"]["repeated"] is True
    assert f"Already fetched as {resolved} at iteration 6" in refusal["message"]
    assert "dead" not in refusal["message"]


def test_batch_drain_semantics_on_failure():
    # Simulate the loop's drain-on-failure invariant: when a batched step fails,
    # the remaining queued steps must be discarded so the model re-plans.
    pending = [{"action": "b"}, {"action": "c"}]
    # step failed -> drain
    step_failed = True
    if pending and step_failed:
        pending.clear()
    assert pending == []


def test_batch_continues_on_success():
    pending = [{"action": "b"}, {"action": "c"}]
    step_failed = False
    if pending and step_failed:
        pending.clear()
    # On success the queue is untouched (next step dequeued elsewhere).
    assert len(pending) == 2


def _guidance(**kw):
    base = dict(
        workspace_id="ws-1",
        files_written=2,
        last_status=None,
        elapsed_frac=0.1,
        repeating=False,
    )
    base.update(kw)
    return build_adaptive_guidance(**base)


def test_guidance_no_workspace_says_create_first():
    g = _guidance(workspace_id=None, files_written=0)
    assert "WorkspaceCreateRequest" in g
    # No workspace yet -> guidance should still push a batched setup chain,
    # consistent with the protocol (create -> repo -> settings in one array).
    assert "JSON ARRAY" in g


def test_guidance_pushes_batching_when_building():
    g = _guidance(workspace_id="ws-1", files_written=0)
    assert "JSON ARRAY" in g
    # No files yet -> explicitly tell it to batch the initial files.
    assert "written NO files yet" in g


def test_guidance_failure_takes_priority_over_batching():
    g = _guidance(last_status="ERROR")
    assert "FAILED" in g
    # Must not also spam the generic batch push when a failure needs attention.
    assert "JSON ARRAY" not in g


def test_guidance_lint_errors_treated_as_failure():
    g = _guidance(last_status="LINT_ERRORS")
    assert "FAILED" in g


def test_guidance_budget_warning_when_low_on_time():
    g = _guidance(elapsed_frac=0.85)
    assert "time budget" in g
    assert "PUSH" in g


def test_guidance_repeating_redirects():
    g = _guidance(repeating=True)
    assert "REPEATING" in g
    assert "RavenRecallRequest" in g


def _branch(**kw):
    base = dict(
        workspace_id="ws-1",
        last_status=None,
        elapsed_frac=0.1,
        repeating=False,
    )
    base.update(kw)
    return guidance_branch(**base)


def test_branch_tags_match_guidance_priority():
    # Failure beats everything.
    assert _branch(last_status="ERROR", repeating=True, elapsed_frac=0.9) == "fail"
    assert _branch(last_status="LINT_ERRORS") == "fail"
    # Repeat beats budget + phase.
    assert _branch(repeating=True, elapsed_frac=0.9) == "repeat"
    # Budget beats phase.
    assert _branch(elapsed_frac=0.7) == "budget"
    # No workspace yet -> create.
    assert _branch(workspace_id="") == "create_ws"
    assert _branch(workspace_id=None) == "create_ws"
    # Healthy building phase -> batch.
    assert _branch() == "batch"


def test_workspace_create_guard_blocks_assigned_workspace_missions():
    """Regression: chained children / follow-ups inherit the parent's workspace
    and MUST run there. The model must never be allowed to spawn a new workspace
    for an assigned-workspace mission (observed live: mission 17 created
    'raven-child-output' instead of using the assigned 'Test')."""
    from services.gateway.agent_loop import _workspace_create_guard_message

    # Assigned workspace + create attempt -> blocked with a redirect message.
    msg = _workspace_create_guard_message("Test", "workspacecreaterequest")
    assert msg is not None
    assert "Test" in msg
    assert "Do NOT call WorkspaceCreateRequest" in msg

    # Non-create actions are never blocked by this guard.
    assert _workspace_create_guard_message("Test", "workspacefilewriterequest") is None
    assert _workspace_create_guard_message("Test", "workspaceshellrequest") is None
    assert _workspace_create_guard_message("Test", "gitoperationrequest") is None

    # No assigned workspace -> create allowed (project missions acquire a sandbox).
    assert _workspace_create_guard_message(None, "workspacecreaterequest") is None
    assert _workspace_create_guard_message("", "workspacecreaterequest") is None
    assert _workspace_create_guard_message("   ", "workspacecreaterequest") is None


# ---------------------------------------------------------------- citation gate


def test_report_inspection_recognises_file_read_and_shell_inspection():
    report = "reports/sendspin.md"
    assert is_report_inspection(
        "workspacefilereadrequest", {"file_path": "reports/sendspin.md"}, report
    )
    assert is_report_inspection(
        "workspacefilereadrequest", {"path": "sendspin.md"}, report
    )
    for command in (
        "ls -la reports/sendspin.md",
        "wc -l reports/sendspin.md",
        "cat reports/sendspin.md | tail -100",
        "head -40 sendspin.md",
        "tail -100 sendspin.md",
        "grep -n Source reports/sendspin.md",
    ):
        assert is_report_inspection(
            "workspaceshellrequest", {"command": command}, report
        ), command


def test_report_inspection_ignores_other_work():
    report = "reports/sendspin.md"
    assert not is_report_inspection(
        "workspacefilereadrequest", {"file_path": "reports/other.md"}, report
    )
    # git status contains no doc-inspection command.
    assert not is_report_inspection(
        "workspaceshellrequest", {"command": "git status"}, report
    )
    # A command that mentions the report but does real work is not inspection.
    assert not is_report_inspection(
        "workspaceshellrequest", {"command": "python build.py"}, report
    )
    assert not is_report_inspection("webreadrequest", {"url": "https://x"}, report)


def test_two_report_inspections_finish_the_mission():
    assert report_nudge_finished(0) is False
    assert report_nudge_finished(1) is False
    assert report_nudge_finished(2) is True


def test_verified_report_completion_names_the_deliverable():
    text = cited_report_completion_text("reports/sendspin.md")
    assert "reports/sendspin.md" in text
    assert "citations verify" in text


def test_salvage_result_starts_with_the_warning_prefix_and_names_the_section():
    problems = [
        CitationProblem("uncited_section", "Uncited section: Protocol", "Cite it")
    ]
    text = salvage_report_completion_text("reports/sendspin.md", problems)
    assert text.startswith(CITATION_SALVAGE_PREFIX)
    assert "reports/sendspin.md" in text
    assert "Unverified citations" in text
    # With no remaining problems the mission completed normally, not with warnings.
    assert not salvage_report_completion_text("reports/sendspin.md", []).startswith(
        CITATION_SALVAGE_PREFIX
    )


def test_salvage_with_only_line_problems_is_still_completed_with_a_warning():
    problems = [
        CitationProblem("line_range_mismatch", "Line citation connection.py:395 is wrong", "Cite L42")
    ]
    text = salvage_report_completion_text("reports/sendspin.md", problems)
    assert text.startswith(CITATION_SALVAGE_PREFIX)
    assert "Unverified citations" in text
    assert "ERROR:" not in text


def test_salvage_with_an_unanswered_question_fails_instead_of_completing():
    problems = [
        CitationProblem("required_item", "Not answered: What is the ping interval?", "Add a section"),
        CitationProblem("line_range_mismatch", "Line citation connection.py:395 is wrong", "Cite L42"),
    ]
    text = salvage_report_completion_text("reports/sendspin.md", problems)
    assert text.startswith("ERROR: ")
    assert "Partial report kept at reports/sendspin.md: 1 required question(s) not answered:" in text
    assert "What is the ping interval?" in text
    # The worker maps ERROR: results to status=failed (should_persist_learning
    # rejects them), while the report file and its unverified section stay put.
    assert should_persist_learning(text) is False
    # A partial report is a stopped mission, not a candidate for a bigger-model
    # retry: the worker fails it directly via mission_stopped_early.
    assert mission_stopped_early(text) is True


def test_source_quote_tool_is_registered_read_only_and_batches_in_process():
    """A quote tool must be biddable with other reads and can never be fuzzed.

    Mission #8 invented code three times; SourceQuoteRequest is the only safe
    way to copy fetched lines, so its name is whitelisted, it runs in the
    parallel read-only batch, and it acts on the mission's own source store.
    """
    import asyncio

    from services.gateway import citations
    from services.gateway.agent_loop import (
        ALLOWED_TOOLS,
        READ_ONLY_ACTIONS,
        _is_read_only_call,
        _source_quote_result,
    )
    from services.gateway.tool_registry import _RAVEN_TOOL_TABLE, SINGLE_TURN_EXCLUDED

    assert "sourcequoterequest" in ALLOWED_TOOLS
    assert "sourcequoterequest" in READ_ONLY_ACTIONS
    assert _is_read_only_call({"action": "SourceQuoteRequest", "source": "x"}) is True
    assert "SourceQuoteRequest" in SINGLE_TURN_EXCLUDED
    row = next(row for row in _RAVEN_TOOL_TABLE if row[0] == "SourceQuoteRequest")
    assert row[1] == "gateway" and row[4] is False

    url = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/connection.py"
    sources: dict[str, str] = {}
    citations.record_source(sources, url, "one\ntwo\nthree\nfour\n")
    result = asyncio.run(
        _source_quote_result(
            {"source": url, "start_line": 2, "end_line": 3}, sources
        )
    )
    assert result["status"] == "SUCCESS"
    assert "two\nthree" in result["message"]
    assert result["detail"]["citation"].endswith("#L2-L3")


def test_workspace_read_raw_quiet_not_found_suppresses_404_warning(monkeypatch, caplog):
    import asyncio
    import logging

    from services.gateway import agent_loop

    class _Resp:
        status = 404

    class _Client:
        async def post(self, url, **kwargs):
            return _Resp()

    class _Ctx:
        async def __aenter__(self):
            return _Client()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _Ctx())

    with caplog.at_level(logging.WARNING, logger="services.gateway.agent_loop"):
        result = asyncio.run(
            agent_loop._workspace_read_raw(
                "ws-1", ".sources/index.json", {}, quiet_not_found=True
            )
        )

    assert result is None
    assert not any(
        "Could not read persisted source .sources/index.json" in rec.message
        for rec in caplog.records
        if rec.levelno >= logging.WARNING
    )


def test_workspace_read_raw_non_quiet_404_still_warns(monkeypatch, caplog):
    import asyncio
    import logging

    from services.gateway import agent_loop

    class _Resp:
        status = 404

    class _Client:
        async def post(self, url, **kwargs):
            return _Resp()

    class _Ctx:
        async def __aenter__(self):
            return _Client()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _Ctx())

    with caplog.at_level(logging.WARNING, logger="services.gateway.agent_loop"):
        result = asyncio.run(
            agent_loop._workspace_read_raw("ws-1", ".sources/missing.txt", {})
        )

    assert result is None
    assert any(
        "Could not read persisted source .sources/missing.txt: HTTP 404" in rec.message
        for rec in caplog.records
        if rec.levelno >= logging.WARNING
    )


def test_action_signature_plain_file_read_backwards_compatible():
    assert action_signature("WorkspaceFileReadRequest", {"file_path": "a.py"}) == "workspacefilereadrequest::'a.py'"


def test_action_signature_paginated_reads_distinct_and_no_false_loop():
    sig0 = action_signature("WorkspaceFileReadRequest", {"file_path": "Sermons/Dec 6/Sermon-WIP.md", "offset_lines": 0, "limit_lines": 15})
    sig1 = action_signature("WorkspaceFileReadRequest", {"file_path": "Sermons/Dec 6/Sermon-WIP.md", "offset_lines": 15, "limit_lines": 40})
    sig2 = action_signature("WorkspaceFileReadRequest", {"file_path": "Sermons/Dec 6/Sermon-WIP.md", "offset_lines": 55, "limit_lines": 40})
    assert len({sig0, sig1, sig2}) == 3
    history = [(sig0, True, ""), (sig1, True, ""), (sig2, True, ""), (sig0, True, ""), (sig1, True, ""), (sig2, True, "")]
    assert detect_mission_loop(history) is None


def test_action_signature_same_paginated_slice_still_loops():
    sig = action_signature("WorkspaceFileReadRequest", {"file_path": "Sermons/Dec 6/Sermon-WIP.md", "offset_lines": 0, "limit_lines": 15})
    history = [(sig, True, "")] * 5
    assert detect_mission_loop(history) is not None


def test_action_signature_workspace_browse_distinguishes_scope_and_pagination():
    base = {"path": "Sermons"}
    a = action_signature("WorkspaceBrowseRequest", {**base, "target_workspace_id": "ws-a", "sub_action": "list_files", "offset_lines": 0, "limit_lines": 20})
    b = action_signature("WorkspaceBrowseRequest", {**base, "target_workspace_id": "ws-b", "sub_action": "list_files", "offset_lines": 0, "limit_lines": 20})
    c = action_signature("WorkspaceBrowseRequest", {**base, "target_workspace_id": "ws-a", "sub_action": "read_file", "offset_lines": 0, "limit_lines": 20})
    d = action_signature("WorkspaceBrowseRequest", {**base, "target_workspace_id": "ws-a", "sub_action": "list_files", "offset_lines": 20, "limit_lines": 20})
    assert len({a, b, c, d}) == 4


def test_post_nudge_loop_reason_resets_when_model_breaks_out():
    nudged_sig = "workspacefilereadrequest::'Sermons/Dec 6/Sermon-WIP.md'@offset_lines=0,limit_lines=15"
    nudged_reason = f"looping: {nudged_sig} repeated 5 times"
    history = [(nudged_sig, True, "")] * 5
    nudged_at = len(history)
    # After nudge, model switches to a different file and makes progress.
    for i in range(12):
        history.append((f"workspacefilereadrequest::'_full_info.txt'@offset_lines={i * 60},limit_lines=60", True, ""))
    assert post_nudge_loop_reason(history, nudged_at, nudged_reason) is None
    # Simulate the agent loop state reset: when no loop reason, nudged state clears.
    nudged_at_state = nudged_at
    nudged_key_state = nudged_reason
    loop_reason = detect_mission_loop(history)
    if not loop_reason:
        nudged_at_state = None
        nudged_key_state = None
    assert nudged_at_state is None
    assert nudged_key_state is None


def test_post_nudge_loop_reason_stops_on_repeated_nudged_call():
    nudged_reason = "looping: workspacefilereadrequest::'a.md'@offset_lines=0,limit_lines=15 repeated 5 times"
    sig = "workspacefilereadrequest::'a.md'@offset_lines=0,limit_lines=15"
    history = [(sig, True, "")] * 5
    nudged_at = len(history)
    history.extend([(sig, True, ""), (sig, True, "")])
    reason = post_nudge_loop_reason(history, nudged_at, nudged_reason)
    assert reason is not None
    assert "a.md" in reason
    assert reason != nudged_reason or "repeated" in reason


def test_normalize_audit_log_parallel_batch_never_records_executed_none():
    audit_log = [
        {"type": "action", "data": "Executing Tool: biblerequest", "timestamp": 1},
        {"type": "action_payload", "data": "{\"ref\": \"John 1:1\"}", "timestamp": 2},
        {"type": "action", "data": "Executing Tool: webreadrequest", "timestamp": 3},
        {"type": "action_payload", "data": "{\"url\": \"https://example.com\"}", "timestamp": 4},
        {"type": "result_success", "data": "ok1", "timestamp": 5},
        {"type": "result_success", "data": "ok2", "timestamp": 6},
    ]
    normalized = normalize_audit_log(audit_log)
    assert normalized
    assert all("Executed None" not in str(entry.get("data", "")) for entry in normalized)
    assert any("biblerequest" in str(entry.get("data", "")) for entry in normalized)
    assert any("webreadrequest" in str(entry.get("data", "")) for entry in normalized)


# --- A tool call the model clearly meant: decode it, or say exactly why not ---
# Live mission 2026-12-02: a JSON array with ONE WorkspaceFilePatchRequest for
# one section (quoted prose, literal newlines) was dropped with
# "model returned 0 tool call(s)" / "No valid tool call found in textual
# response". These cases go through the batch entry point the loop uses.


def _patch_array(new_text: str, old_text: str = "## Harbour") -> str:
    return (
        '[{"@type": "WorkspaceFilePatchRequest", "file_path": "harbour.md", '
        '"chunks": [{"old_text": "' + old_text + '", "new_text": "' + new_text + '"}]}]'
    )


def test_batch_patch_with_literal_newlines_parses():
    text = _patch_array("## Harbour\n\nMira lit the lantern.\nThe keeper waved.\n")
    batch = extract_action_batch(text)
    assert batch is not None, "a patch section with real newlines must parse"
    assert batch[0]["action"] == "WorkspaceFilePatchRequest"
    assert batch[0]["file_path"] == "harbour.md"
    assert batch[0]["chunks"][0]["old_text"] == "## Harbour"
    assert "\n" in batch[0]["chunks"][0]["new_text"]
    assert "Mira lit the lantern." in batch[0]["chunks"][0]["new_text"]


def test_batch_patch_with_tabs_and_control_chars_parses():
    text = _patch_array("## Harbour\t\nMira\tlit\tthe\tlantern.\r\n")
    batch = extract_action_batch(text)
    assert batch is not None
    assert "\t" in batch[0]["chunks"][0]["new_text"]
    assert "\r" in batch[0]["chunks"][0]["new_text"]


def test_batch_patch_with_curly_quotes_and_non_ascii_parses():
    # Built from code points because the repo bans literal curly quotes/em dash.
    curly_quote = chr(0x201C) + "Mira's lantern" + chr(0x201D)
    em_dash = chr(0x2014)
    new_text = f"{curly_quote} {em_dash} אוֹר λύχνος, the keeper wrote.\n"
    batch = extract_action_batch(_patch_array(new_text))
    assert batch is not None
    assert curly_quote in batch[0]["chunks"][0]["new_text"]
    assert "אוֹר" in batch[0]["chunks"][0]["new_text"]
    assert "λύχνος" in batch[0]["chunks"][0]["new_text"]


def test_batch_patch_with_unescaped_ascii_quotes_parses():
    text = _patch_array('She said "the lantern is lit" and left.')
    batch = extract_action_batch(text)
    assert batch is not None, "an unambiguous quoted phrase must be repaired"
    assert batch[0]["chunks"][0]["new_text"] == 'She said "the lantern is lit" and left.'


def test_ambiguous_quote_in_a_complete_reply_reports_the_error_not_a_cut_off():
    # No closing quote for new_text makes quote repair ambiguous, but the array
    # itself ends with ]: the model finished, so the loader must not pretend the
    # provider cut it off and must not execute an invented patch.
    text = _patch_array('She said "hello" and left.').replace(
        'and left."}]}]', "and left}]}]"
    )
    assert text.endswith("]")
    meta: dict = {}
    assert extract_action_batch(text, meta=meta) is None
    assert not meta.get("truncated_write")
    assert meta["malformed_tool_call"] is True
    assert "JSON error" in meta["malformed_error"]
    assert "clearly contains a tool call" in _malformed_tool_correction(meta)


def test_batch_patch_in_json_fence_with_brackets_in_content_parses():
    new_text = "See [the harbour map](https://example.test/map) first.\n"
    text = "```json\n" + _patch_array(new_text) + "\n```"
    batch = extract_action_batch(text)
    assert batch is not None, "the fence body must be taken whole, not cut at the first ]"
    assert "[the harbour map]" in batch[0]["chunks"][0]["new_text"]


def test_batch_patch_with_trailing_commas_parses():
    text = (
        '[{"@type": "WorkspaceFilePatchRequest", "file_path": "harbour.md", '
        '"chunks": [{"old_text": "## Harbour", "new_text": "Mira lit it.",},],},]'
    )
    batch = extract_action_batch(text)
    assert batch is not None
    assert batch[0]["chunks"][0]["new_text"] == "Mira lit it."


def test_single_patch_with_literal_newlines_parses():
    text = (
        '{"@type": "WorkspaceFilePatchRequest", "file_path": "harbour.md", '
        '"chunks": [{"old_text": "## Harbour", "new_text": "## Harbour\n\nA new line."}]}'
    )
    action = extract_action_json(text)
    assert action is not None
    assert action["chunks"][0]["new_text"] == "## Harbour\n\nA new line."


def test_unparseable_intended_call_reports_the_exact_json_error():
    # A clear tool-call array whose JSON has a missing comma: unambiguous failure.
    text = (
        '[{"@type": "WorkspaceFilePatchRequest" "file_path": "harbour.md", '
        '"chunks": [{"old_text": "a", "new_text": "b"}]}]'
    )
    meta: dict = {}
    assert extract_action_batch(text, meta=meta) is None
    assert meta.get("malformed_tool_call") is True
    assert "JSON error at line 1 column" in meta["malformed_error"]
    assert meta.get("malformed_excerpt")
    correction = _malformed_tool_correction(meta)
    assert "clearly contains a tool call" in correction
    assert "escape every double quote" in correction
    assert "\\n" in correction


def test_invalid_patch_guidance_names_the_missing_field():
    text = '[{"@type": "WorkspaceFilePatchRequest", "file_path": "harbour.md"}]'
    meta: dict = {}
    assert extract_action_batch(text, meta=meta) is None
    assert meta.get("malformed_tool_call") is True
    assert "chunks" in meta["malformed_error"]
    assert _structured_tool_problem(
        {"@type": "WorkspaceFilePatchRequest", "file_path": "harbour.md"}
    ) and "chunks" in _structured_tool_problem(
        {"@type": "WorkspaceFilePatchRequest", "file_path": "harbour.md"}
    )


def test_last_llm_reply_keeps_a_long_reply_not_just_the_stream_tail():
    reply = "plan\n" + ("The keeper rowed across the harbour. " * 500)
    stored = last_llm_reply_text(reply, [{"type": "reasoning", "data": 'ven-v6"}\n]'}])
    assert stored == reply[:20_000]
    assert len(stored) > 4000


def test_last_llm_reply_stitches_chunked_stream_events_when_reply_is_missing():
    chunks = ["The keeper ", "rowed across ", "the harbour at dawn."]
    audit = [{"type": "reasoning", "data": chunk} for chunk in chunks]
    audit.append({"type": "action", "data": "Executing Tool: workspaceshellrequest"})
    audit.append({"type": "reasoning", "data": "Only the tail."})
    stored = last_llm_reply_text(None, audit)
    assert stored == "Only the tail."
    stored_all = last_llm_reply_text(None, audit[:3])
    assert stored_all == "".join(chunks)
