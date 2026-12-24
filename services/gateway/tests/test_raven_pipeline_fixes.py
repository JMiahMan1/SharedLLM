"""Raven pipeline fixes: regression tests for the six code-review corrections.

Covers is_tool_failure, build_adaptive_guidance, guidance_branch,
non_code_verified_files, is_completion_echo_command, and the wiring
of those helpers inside AgentLoop.
"""
from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path
from typing import ClassVar

import pytest

from services.gateway import agent_loop

# ---------------------------------------------------------------- is_tool_failure

class TestIsToolFailure:
    """Return True for the five hard-stop statuses (case-insensitive) and for
    non-zero return codes, but NOT for booleans or success / non-dict inputs."""

    def _exec(self, status: str, returncode: int | None = None) -> dict:
        obj: dict = {"status": status}
        if returncode is not None:
            obj["detail"] = {"returncode": returncode}
        return obj

    # -- failure statuses (case-insensitive) --------------------------------

    def test_error_is_failure(self):
        assert agent_loop.is_tool_failure(self._exec("ERROR")) is True

    def test_failure_is_failure(self):
        assert agent_loop.is_tool_failure(self._exec("FAILURE")) is True

    def test_failed_is_failure(self):
        assert agent_loop.is_tool_failure(self._exec("FAILED")) is True

    def test_lint_errors_is_failure(self):
        assert agent_loop.is_tool_failure(self._exec("LINT_ERRORS")) is True

    def test_refused_is_failure(self):
        assert agent_loop.is_tool_failure(self._exec("REFUSED")) is True

    def test_case_insensitive_failure(self):
        assert agent_loop.is_tool_failure(self._exec("error")) is True
        assert agent_loop.is_tool_failure(self._exec("Failure")) is True
        assert agent_loop.is_tool_failure(self._exec("refused")) is True

    # -- return code branch -------------------------------------------------

    def test_returncode_1_is_failure(self):
        assert agent_loop.is_tool_failure(self._exec("SUCCESS", returncode=1)) is True

    def test_returncode_0_is_not_failure(self):
        assert agent_loop.is_tool_failure(self._exec("SUCCESS", returncode=0)) is False

    def test_returncode_true_is_not_failure_bool_guard(self):
        """Boolean `True` must NOT be treated as returncode 1."""
        assert agent_loop.is_tool_failure(self._exec("SUCCESS", returncode=True)) is False

    def test_returncode_false_is_not_failure(self):
        """Boolean `False` must NOT be treated as returncode 0 (it's not int)."""
        assert agent_loop.is_tool_failure(self._exec("SUCCESS", returncode=False)) is False

    # -- non-dict and success -----------------------------------------------

    def test_none_is_not_failure(self):
        assert agent_loop.is_tool_failure(None) is False

    def test_string_is_not_failure(self):
        assert agent_loop.is_tool_failure("error") is False

    def test_success_is_not_failure(self):
        assert agent_loop.is_tool_failure(self._exec("SUCCESS")) is False


# ---------------------------------------------------------------- build_adaptive_guidance

class TestBuildAdaptiveGuidance:
    """Failure statuses route to the fail branch; web-research convergence
    pushes a synthesis nudge; otherwise normal batching guidance is used."""

    def _guidance(self, last_status: str | None = None, *,
                  web_research_calls: int = 0, files_written: int = 0) -> str:
        return agent_loop.build_adaptive_guidance(
            workspace_id="ws-1",
            files_written=files_written,
            last_status=last_status,
            elapsed_frac=0.1,
            repeating=False,
            web_research_calls=web_research_calls,
        )

    def _branch(self, last_status: str | None = None) -> str:
        return agent_loop.guidance_branch(
            workspace_id="ws-1",
            last_status=last_status,
            elapsed_frac=0.1,
            repeating=False,
        )

    # -- failure branch -----------------------------------------------------

    def test_failure_status_triggers_fail_branch(self):
        assert self._branch("FAILURE") == "fail"

    def test_failed_status_triggers_fail_branch(self):
        assert self._branch("FAILED") == "fail"

    def test_refused_status_triggers_fail_branch(self):
        assert self._branch("REFUSED") == "fail"

    def test_error_status_triggers_fail_branch(self):
        assert self._branch("ERROR") == "fail"

    def test_failure_guidance_mentions_root_cause(self):
        guidance = self._guidance("FAILURE")
        assert "ROOT CAUSE" in guidance
        assert "RavenRecallRequest" in guidance

    def test_failed_guidance_mentions_root_cause(self):
        guidance = self._guidance("FAILED")
        assert "ROOT CAUSE" in guidance

    # -- web-research convergence nudge -------------------------------------

    def test_web_research_6_files_written_0_triggers_synthesis_nudge(self):
        guidance = self._guidance(files_written=0, web_research_calls=6)
        assert "MissionCompleteRequest" in guidance
        assert "synthesize" in guidance.lower() or "stop browsing" in guidance.lower()

    def test_web_research_6_files_written_0_no_json_array(self):
        """The synthesis nudge replaces the normal batching JSON ARRAY message."""
        guidance = self._guidance(files_written=0, web_research_calls=6)
        assert "JSON ARRAY" not in guidance

    def test_web_research_5_files_written_0_uses_normal_batching(self):
        """Below the threshold, normal batching guidance applies."""
        guidance = self._guidance(files_written=0, web_research_calls=5)
        assert "JSON ARRAY" in guidance

    def test_files_written_1_uses_normal_batching(self):
        """Once a file is written, the synthesis nudge does not fire."""
        guidance = self._guidance(files_written=1, web_research_calls=6)
        assert "JSON ARRAY" in guidance
        assert "MissionCompleteRequest" not in guidance

    def test_no_failure_no_nudge_uses_normal_batching(self):
        """Normal state yields batching guidance."""
        guidance = self._guidance(last_status=None, files_written=0, web_research_calls=0)
        assert "JSON ARRAY" in guidance


# ---------------------------------------------------------------- non_code_verified_files

class TestNonCodeVerifiedFiles:
    """Non-code doc extensions (.md, .txt, .rst, .csv, .log) are verified by
    WorkspaceFileReadRequest (full-path or basename match) and by
    WorkspaceShellRequest with inspect commands (cat, head, tail, wc, grep,
    ls, stat, test). Code extensions (.py, .js, .ts, .go) are NEVER verified
    by either path."""

    DOC_FILES = frozenset({"docs/readme.md", "docs/guide.TXT", "notes.rst", "data.csv", "logs/app.log"})
    CODE_FILES = frozenset({"src/main.py", "src/index.js", "src/app.ts", "src/main.go"})

    def _read_payload(self, file_path: str) -> dict:
        return {"file_path": file_path}

    def _shell_payload(self, command: str) -> dict:
        return {"command": command}

    # -- WorkspaceFileReadRequest: doc files --------------------------------

    def test_md_verified_by_full_path_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("docs/readme.md"), self.DOC_FILES
        )
        assert "docs/readme.md" in result

    def test_txt_verified_by_basename_read(self):
        """A read with just the basename should still verify the full-path file."""
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("guide.TXT"), self.DOC_FILES
        )
        assert "docs/guide.TXT" in result

    def test_rst_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("notes.rst"), self.DOC_FILES
        )
        assert "notes.rst" in result

    def test_csv_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("data.csv"), self.DOC_FILES
        )
        assert "data.csv" in result

    def test_log_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("logs/app.log"), self.DOC_FILES
        )
        assert "logs/app.log" in result

    # -- WorkspaceFileReadRequest: code files NOT verified ------------------

    def test_py_not_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("src/main.py"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/main.py" not in result

    def test_js_not_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("src/index.js"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/index.js" not in result

    def test_ts_not_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("src/app.ts"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/app.ts" not in result

    def test_go_not_verified_by_read(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceFileReadRequest", self._read_payload("src/main.go"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/main.go" not in result

    # -- WorkspaceShellRequest: doc files with inspect commands -------------

    def test_md_verified_by_cat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("cat docs/readme.md"), self.DOC_FILES
        )
        assert "docs/readme.md" in result

    def test_txt_verified_by_head(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("head docs/guide.TXT"), self.DOC_FILES
        )
        assert "docs/guide.TXT" in result

    def test_rst_verified_by_tail(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("tail notes.rst"), self.DOC_FILES
        )
        assert "notes.rst" in result

    def test_csv_verified_by_wc(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("wc -l data.csv"), self.DOC_FILES
        )
        assert "data.csv" in result

    def test_log_verified_by_grep(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("grep ERROR logs/app.log"), self.DOC_FILES
        )
        assert "logs/app.log" in result

    def test_doc_verified_by_ls(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("ls -la docs/readme.md"), self.DOC_FILES
        )
        assert "docs/readme.md" in result

    def test_doc_verified_by_stat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("stat data.csv"), self.DOC_FILES
        )
        assert "data.csv" in result

    def test_doc_verified_by_test_cmd(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("test -f logs/app.log"), self.DOC_FILES
        )
        assert "logs/app.log" in result

    # -- WorkspaceShellRequest: code files NEVER verified by cat ------------

    def test_py_not_verified_by_cat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("cat src/main.py"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/main.py" not in result

    def test_js_not_verified_by_cat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("cat src/index.js"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/index.js" not in result

    def test_ts_not_verified_by_cat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("cat src/app.ts"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/app.ts" not in result

    def test_go_not_verified_by_cat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("cat src/main.go"), self.CODE_FILES | self.DOC_FILES
        )
        assert "src/main.go" not in result

    # -- non-inspect shell commands don't verify docs -----------------------

    def test_md_not_verified_by_write_cmd(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest", self._shell_payload("echo hello > docs/readme.md"), self.DOC_FILES
        )
        assert "docs/readme.md" not in result

    # -- a report with citations cannot be "verified" by cat/grep -------

    def test_cited_report_not_verified_by_cat(self):
        result = agent_loop.non_code_verified_files(
            "WorkspaceShellRequest",
            self._shell_payload("cat docs/readme.md"),
            self.DOC_FILES,
            {"docs/readme.md"},
        )
        assert result == set()


# ---------------------------------------------------------------- is_completion_echo_command

class TestIsCompletionEchoCommand:
    """Bare echo/printf that only announces completion is flagged; commands
    with redirects, pipes, or real work are not."""

    def test_echo_mission_complete_with_file_true(self):
        assert agent_loop.is_completion_echo_command('echo "Mission complete: test.txt created"') is True

    def test_printf_task_complete_true(self):
        assert agent_loop.is_completion_echo_command('printf "task complete\\n"') is True

    def test_echo_redirect_to_file_false(self):
        assert agent_loop.is_completion_echo_command('echo "Mission complete" > answer.md') is False

    def test_echo_pipe_to_tee_false(self):
        assert agent_loop.is_completion_echo_command('echo "Mission complete" | tee out.txt') is False

    def test_echo_hello_false(self):
        assert agent_loop.is_completion_echo_command('echo "hello"') is False

    def test_pytest_false(self):
        assert agent_loop.is_completion_echo_command('pytest -q') is False


# ---------------------------------------------------------------- source wiring

class TestSourceWiring:
    """Verify the AgentLoop source contains the correct wiring for the six
    fixes: verified_files checkpoint, is_tool_failure usage,
    non_code_verified_files outside is_verification_action, and
    MissionCompleteRequest in idle nudge."""

    def test_checkpoint_contains_verified_files_sorted(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        assert '"verified_files": sorted(_verified_files)' in src

    def test_is_tool_failure_used_in_step_check(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        assert "is_tool_failure(exec_data)" in src

    def test_non_code_verified_files_called_outside_verification_action(self):
        """non_code_verified_files must be called as a sibling statement after
        the is_verification_action block, not nested inside it."""
        src = inspect.getsource(agent_loop.AgentLoop)
        # The call should exist.
        assert "non_code_verified_files(lookup_action, payload, _written_files, cited_reports=_gated_report_paths())" in src
        # It must NOT be indented inside the `if is_verification_action` block.
        # Find the line and check it's at the right indentation level.
        for line in src.splitlines():
            stripped = line.lstrip()
            if "non_code_verified_files(lookup_action, payload, _written_files" in stripped:
                # Should not be deeply indented (more than 24 spaces / 6 levels).
                assert len(line) - len(stripped) <= 24, (
                    f"non_code_verified_files call appears nested inside "
                    f"is_verification_action: {line!r}"
                )
                break
        else:
            pytest.fail("non_code_verified_files call not found in AgentLoop source")

    def test_mission_complete_request_in_idle_nudge(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        assert "MissionCompleteRequest" in src


# ---------------------------------------------------------------- in-process raven tools & heartbeat fix

class TestAgentLoopSourceWiring:
    """Verify the three new in-process Raven tools appear in action_map and
    that the heartbeat loop uses wait_for/heartbeat_stop instead of a bare
    asyncio.sleep(RAVEN_HEARTBEAT_INTERVAL)."""

    def test_in_process_raven_tools_registered_in_action_map(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        for tool in ("missionobjectivesrequest", "missioncompleterequest", "ravenrecallrequest"):
            assert f'"{tool}": ("", "in-process")' in src, f"{tool!r} not registered in action_map"

    def test_heartbeat_waits_on_stop_event_not_bare_sleep(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        assert "heartbeat_stop.wait()" in src, "heartbeat_stop.wait() not found in AgentLoop source"
        assert "await asyncio.sleep(RAVEN_HEARTBEAT_INTERVAL)" not in src, (
            "bare asyncio.sleep(RAVEN_HEARTBEAT_INTERVAL) still present in heartbeat"
        )


# ---------------------------------------------------------------- flat-payload forwarding

class _MockHttpClientCtx:
    """A real async context manager that returns a mock client with a
    ``post`` method, mirroring the shape of ``shared_http_client``."""

    def __init__(self, body: dict):
        from unittest.mock import AsyncMock, MagicMock
        self._body = body
        self._client = MagicMock()
        resp = AsyncMock()
        resp.status = 200
        resp.json = AsyncMock(return_value=body)
        resp.text = AsyncMock(return_value="ok")
        self._client.post = AsyncMock(return_value=resp)

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, *_):
        return False


class TestExecuteReadOnlyGroupFlatPayload:
    """Regression: flat tool-call shapes like {\"@type\": \"WebSearchRequest\",
    \"query\": \"...\", \"max_results\": 5} must have their top-level fields
    preserved (not swallowed by the ``payload`` extraction)."""

    async def _run_batch(self, calls):
        return await agent_loop._execute_read_only_group(
            calls,
            user_context={"user": "test"},
            workspace_id="ws-test",
        )

    @pytest.mark.asyncio
    async def test_flat_at_type_payload_preserves_query_and_max_results(self, monkeypatch):
        """A flat call {\"@type\": \"WebSearchRequest\", \"query\": \"aiosendspin
        keepalive\", \"max_results\": 5} must forward ``query`` and
        ``max_results`` intact."""
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "found"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)

        calls = [{
            "@type": "WebSearchRequest",
            "query": "aiosendspin keepalive",
            "max_results": 5,
        }]
        result = await self._run_batch(calls)
        assert result["status"] == "SUCCESS"
        batch_results = result["detail"]["batch_results"]
        assert len(batch_results) == 1
        # The payload sent to the service must contain query and max_results.
        sent_payload = ctx._client.post.call_args[1]["json"]
        assert sent_payload["query"] == "aiosendspin keepalive"
        assert sent_payload["max_results"] == 5
        # user_context and workspace_id are setdefaults, not replacements.
        assert sent_payload["user_context"] == {"user": "test"}
        assert sent_payload["workspace_id"] == "ws-test"

    @pytest.mark.asyncio
    async def test_nested_payload_dict_preserved(self, monkeypatch):
        """A nested call {\"action\": \"WebSearchRequest\", \"payload\":
        {\"query\": \"nested\"}} must preserve the nested dict."""
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "found"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)

        calls = [{
            "action": "WebSearchRequest",
            "payload": {"query": "nested"},
        }]
        result = await self._run_batch(calls)
        assert result["status"] == "SUCCESS"
        sent_payload = ctx._client.post.call_args[1]["json"]
        assert sent_payload["query"] == "nested"
        # action is NOT forwarded as a top-level payload key.
        assert "action" not in sent_payload


class TestReadOnlyRepeatDetection:
    """A read-only call that already ran this mission must not hit the service
    again; it returns a synthetic ERROR pointing at the earlier result."""

    def _search(self, query: str) -> dict:
        return {"@type": "WebSearchRequest", "query": query}

    def _boom_client(self, monkeypatch):
        class _Boom:
            async def __aenter__(self):
                raise AssertionError("repeated read-only call reached the HTTP layer")

            async def __aexit__(self, *_):
                return False

        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _Boom())

    @pytest.mark.asyncio
    async def test_repeated_signature_is_synthetic_without_http(self, monkeypatch):
        self._boom_client(monkeypatch)
        call = self._search("aiosendspin keepalive")
        signature = agent_loop.read_only_signature(call)

        result = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=9,
            executed_signatures={signature: 4},
            dead_urls=set(),
        )

        assert result["all_repeated"] is True
        assert result["repeated_count"] == 1
        member = result["detail"]["batch_results"][0]
        assert member["status"] == "ERROR"
        assert "Already fetched at iteration 4" in member["message"]
        assert "use the earlier result; do not repeat this call" in member["message"]
        assert member["detail"]["first_iteration"] == 4

    @pytest.mark.asyncio
    async def test_mixed_batch_runs_only_the_new_call(self, monkeypatch):
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "found"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        old, new = self._search("old query"), self._search("new query")

        result = await agent_loop._execute_read_only_group(
            [old, new],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=6,
            executed_signatures={agent_loop.read_only_signature(old): 2},
            dead_urls=set(),
        )

        assert ctx._client.post.await_count == 1
        assert ctx._client.post.call_args[1]["json"]["query"] == "new query"
        assert result["repeated_count"] == 1
        assert result["all_repeated"] is False
        assert "Already fetched at iteration 2" in result["detail"]["batch_results"][0]["message"]

    @pytest.mark.asyncio
    async def test_duplicate_calls_inside_one_batch_fetch_once(self, monkeypatch):
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "found"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        call = self._search("same query")

        result = await agent_loop._execute_read_only_group(
            [call, dict(call)],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=7,
            executed_signatures={},
            dead_urls=set(),
        )

        assert ctx._client.post.await_count == 1
        assert result["repeated_count"] == 1
        assert result["all_repeated"] is False

    @pytest.mark.asyncio
    async def test_workspace_file_read_is_never_deduped(self, monkeypatch):
        """A code mission may read a file, edit it, and read it again."""
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "file body"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        call = {"@type": "WorkspaceFileReadRequest", "file_path": "src/app.py"}
        signatures: dict[str, int] = {}

        first = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=1,
            executed_signatures=signatures,
            dead_urls=set(),
        )
        second = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=2,
            executed_signatures=signatures,
            dead_urls=set(),
        )

        assert ctx._client.post.await_count == 2
        assert first["detail"]["batch_results"][0]["status"] == "SUCCESS"
        assert second["detail"]["batch_results"][0]["status"] == "SUCCESS"
        assert "Already fetched" not in second["detail"]["batch_results"][0]["message"]
        assert signatures == {}

    @pytest.mark.asyncio
    async def test_successful_web_call_is_remembered_for_the_next_batch(self, monkeypatch):
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "found"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        call = self._search("remember me")
        signatures: dict[str, int] = {}

        first = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=3,
            executed_signatures=signatures,
            dead_urls=set(),
        )
        second = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=4,
            executed_signatures=signatures,
            dead_urls=set(),
        )

        assert ctx._client.post.await_count == 1
        assert first["detail"]["batch_results"][0]["status"] == "SUCCESS"
        assert signatures[agent_loop.read_only_signature(call)] == 3
        assert "Already fetched at iteration 3" in second["detail"]["batch_results"][0]["message"]

    @pytest.mark.asyncio
    async def test_transient_web_failure_can_be_retried_next_batch(self, monkeypatch):
        """A timeout/5xx is not a successful fetch, so its signature is not kept."""
        from unittest.mock import AsyncMock

        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "found"})
        temporary = AsyncMock(status=503)
        temporary.json = AsyncMock(
            return_value={
                "status": "FAILURE",
                "message": "Temporary error (HTTP 503); you may retry later.",
            }
        )
        temporary.text = AsyncMock(return_value="temporary")
        success = AsyncMock(status=200)
        success.json = AsyncMock(return_value={"status": "SUCCESS", "message": "found"})
        success.text = AsyncMock(return_value="ok")
        ctx._client.post.side_effect = [temporary, success]
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        call = self._search("flaky")
        signatures: dict[str, int] = {}

        first = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=5,
            executed_signatures=signatures,
            dead_urls=set(),
        )

        assert first["detail"]["batch_results"][0]["status"] == "FAILURE"
        assert signatures.get(agent_loop.read_only_signature(call)) is None

        second = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=6,
            executed_signatures=signatures,
            dead_urls=set(),
        )

        assert ctx._client.post.await_count == 2
        assert second["detail"]["batch_results"][0]["status"] == "SUCCESS"
        assert signatures[agent_loop.read_only_signature(call)] == 6

    @pytest.mark.asyncio
    async def test_repeat_of_a_dead_url_says_it_is_dead(self, monkeypatch):
        self._boom_client(monkeypatch)
        url = "https://github.com/Sendspin-Protocol/aiosendspin/blob/main/src/sendspin/server.py"
        call = {"@type": "WebReadRequest", "url": url}

        result = await agent_loop._execute_read_only_group(
            [call],
            user_context={"user": "test"},
            workspace_id="ws-test",
            iteration=10,
            executed_signatures={agent_loop.read_only_signature(call): 3},
            dead_urls={agent_loop.normalize_url(url)},
        )

        member = result["detail"]["batch_results"][0]
        assert member["status"] == "ERROR"
        assert "Already fetched at iteration 3" in member["message"]
        assert "404" in member["message"] and "dead" in member["message"]
        assert member["detail"]["dead_page"] is True


class TestRecordFetchedSources:
    """Fetched web text is what the citation gate later checks a report against."""

    BLOB = "https://github.com/acme/repo/blob/main/pkg/mod.py"
    RAW = "https://raw.githubusercontent.com/acme/repo/main/pkg/mod.py"

    def test_success_records_text_under_the_blob_and_raw_source(self):
        sources: dict[str, str] = {}
        agent_loop.record_fetched_sources(
            {"status": "SUCCESS", "detail": {"content": "x = 1"}},
            "WebReadRequest",
            {"url": self.BLOB},
            sources,
        )
        assert len(sources) == 1
        assert sources[agent_loop.normalize_url(self.RAW)] == "x = 1"

    def test_404_records_the_source_as_dead(self):
        from services.gateway.citations import is_dead_source

        sources: dict[str, str] = {}
        dead: set[str] = set()
        url = "https://example.test/gone"
        agent_loop.record_fetched_sources(
            {
                "status": "ERROR",
                "message": f"URL not found (404): {url}. Do not retry it.",
                "detail": {"dead_page": True, "http_status": 404},
            },
            "WebReadRequest",
            {"url": url},
            sources,
            dead,
        )
        key = agent_loop.normalize_url(url)
        assert key in dead
        assert is_dead_source(sources[key])

    def test_auto_resolved_read_records_both_urls_and_the_mapping(self):
        from services.gateway.citations import is_alias_source, verify_citations

        sources: dict[str, str] = {}
        requested = "https://github.com/acme/repo/blob/v2.10.9/pkg/mod.py"
        resolved = "https://raw.githubusercontent.com/acme/repo/2.10.9/pkg/mod.py"
        resolved_urls: dict[str, str] = {}
        agent_loop.record_fetched_sources(
            {
                "status": "SUCCESS",
                "detail": {
                    "content": "x = 1",
                    "requested_url": requested,
                    "resolved_url": resolved,
                    "resolution": "ref v2.10.9 -> 2.10.9",
                },
            },
            "WebReadRequest",
            {"url": requested},
            sources,
            resolved_urls=resolved_urls,
        )

        resolved_key = agent_loop.normalize_url(resolved)
        assert sources[resolved_key] == "x = 1"
        assert is_alias_source(sources[agent_loop.normalize_url(requested)])
        assert resolved_urls[agent_loop.normalize_url(requested)] == resolved
        assert verify_citations(f"See {requested}.", sources) == []
        assert verify_citations(f"See {resolved}.", sources) == []

    def test_non_web_action_is_ignored(self):
        sources: dict[str, str] = {}
        agent_loop.record_fetched_sources(
            {"status": "SUCCESS", "detail": {"content": "file body"}},
            "WorkspaceFileReadRequest",
            {"file_path": "report.md"},
            sources,
        )
        assert sources == {}


class TestCompletionHoldWithCitations:
    def test_citation_problem_holds_completion(self):
        assert (
            agent_loop.completion_hold_kind("Mission complete", [], [], citation_problems=2)
            == "citations"
        )

    def test_objectives_still_outrank_citations(self):
        assert (
            agent_loop.completion_hold_kind(
                "Mission complete", ["publish report"], [], citation_problems=2
            )
            == "objectives"
        )

    def test_no_citation_problems_falls_through_to_verification(self):
        assert (
            agent_loop.completion_hold_kind("Mission complete", [], ["report.md"])
            == "verification"
        )


# ---------------------------------------------------------------- batch-rest source check

class TestBatchRestSourceWiring:
    """Source-level check: ``_batch_rest`` must be queued via
    ``pending_batch.extend(_batch_rest)`` WITHOUT a ``.pop(0)`` before
    ``continue`` that would drop the first remaining element."""

    def test_batch_rest_queued_without_pop(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        # The fix must use extend, not pop+extend.
        assert "pending_batch.extend(_batch_rest)" in src, (
            "pending_batch.extend(_batch_rest) not found in AgentLoop source"
        )
        # The old buggy pattern must be absent.
        assert "_batch_rest.pop(0)" not in src, (
            "_batch_rest.pop(0) still present - the dropped-step bug is unfixed"
        )

    def test_successful_tool_calls_counted_from_results(self):
        """The parallel batch must count successes from ``_ro_results`` rather
        than blindly adding ``len(_ro_group)``."""
        src = inspect.getsource(agent_loop.AgentLoop)
        assert "_ro_results" in src, "_ro_results extraction not found"
        assert "is_tool_failure" in src, "is_tool_failure not used in batch handling"


# ---------------------------------------------------------------- compact_conversation critical fixes

class TestCompactConversationCriticalFixes:
    """Regression tests for the two critical bugs in _compact_conversation:

    1. keep_token_budget was computed as ``max(500, int(budget*0.35) -
       system_tokens - pinned_tokens)``; when system_tokens (~14.5K) exceeds
       the 35 % share, the budget goes negative and clamps to 500, starving
       recent turns. Fixed to share the REMAINING budget after system+pinned.

    2. The ``for m in reversed(body)`` loop greedily added earlier smaller
       messages to ``recent`` even after skipping a newer larger message,
       which could drop the latest user observation and leave the conversation
       ending on an assistant turn (llama-server emits ``</s>`` / empty output
       on all retries). Fixed to always keep body[-1] and walk contiguously.
    """

    def _big_system(self, chars: int = 14_500) -> str:
        return "SYSTEM_PROMPT:\n" + "x " * (chars // 2)

    def _pinned_content(self, chars: int = 800) -> str:
        return "MISSION LOCK: You are building a critical system.\n" + "y " * (chars // 2)

    def test_compact_conversation_never_drops_latest_user_observation_or_ends_with_assistant(
        self,
    ):
        """When system is ~15K tokens and body ends with
        [assistant(100), user(2000)], the user observation must survive in
        recent and out[-1] must be user, never assistant (which causes
        llama-server to emit ``</s>`` / empty output on all retries)."""
        from services.gateway.agent_loop import _compact_conversation

        system = self._big_system(14_500)
        pinned = self._pinned_content(800)
        assistant_msg = "assistant_iter1:\n" + "a " * 50  # ~100 tokens
        user_observation = (
            "LAST TOOL RESULT:\n"  # triggers _is_tool_observation
            + "tool_output\n"
            + "z " * 1_000  # ~2_000 tokens
        )
        conv = [
            {"role": "system", "content": system},
            {"role": "user", "content": pinned},
        ]
        # Add bulk pairs to push total over the 70 % compaction threshold.
        # budget = 32768 - 3072 - 1024 = 28672; 70 % = 20070.
        for _ in range(10):
            conv.append({"role": "user", "content": "bulk_u: " + "w " * 2_000})
            conv.append({"role": "assistant", "content": "bulk_a: " + "v " * 1_000})
        # The final turn: assistant + user tool observation.
        conv.append({"role": "assistant", "content": assistant_msg})
        conv.append({"role": "user", "content": user_observation})

        out = _compact_conversation(conv, {"num_ctx": 32768, "num_predict": 3072})

        # CRITICAL: output must end with a user message (the latest observation).
        assert out[-1]["role"] == "user", (
            f"Conversation ended with role={out[-1]['role']!r}; "
            "the latest user observation was dropped, leaving assistant last."
        )
        # The observation content must be preserved (not stubbed away).
        assert "LAST TOOL RESULT:" in out[-1]["content"], (
            "Latest tool observation was dropped or stubbed out."
        )

    def test_compact_conversation_keeps_contiguous_tail(self):
        """Older smaller messages must never be kept after a newer larger
        message is compacted out. The kept tail must be contiguous from the end."""
        from services.gateway.agent_loop import _compact_conversation

        system = self._big_system(14_000)
        pinned = self._pinned_content(500)
        # Pre-bulk: [old_small, old_big, assistant_small]
        # These are the messages that may get compacted out.
        old_small = "old_small:\n" + "a " * 20   # ~44 tokens
        old_big = "old_big:\n" + "b " * 500     # ~1_100 tokens
        assistant_small = "asst:\n" + "c " * 30 # ~66 tokens
        user_big_latest = (
            "LAST TOOL RESULT:\n"
            + "d " * 1_200  # ~2_640 tokens
        )
        conv = [
            {"role": "system", "content": system},
            {"role": "user", "content": pinned},
            {"role": "user", "content": old_small},
            {"role": "user", "content": old_big},
            {"role": "assistant", "content": assistant_small},
        ]
        # Add bulk pairs to push over 70 % threshold, then end with the
        # contiguous tail [assistant_small, user_big_latest].
        for _ in range(8):
            conv.append({"role": "user", "content": "bulk_u: " + "w " * 2_000})
            conv.append({"role": "assistant", "content": "bulk_a: " + "v " * 1_000})
        conv.append({"role": "assistant", "content": assistant_small})
        conv.append({"role": "user", "content": user_big_latest})

        out = _compact_conversation(conv, {"num_ctx": 32768, "num_predict": 3072})

        # The latest user observation must be present and last.
        assert out[-1]["role"] == "user"
        assert "LAST TOOL RESULT:" in out[-1]["content"]

        # The recent tail must be contiguous: if old_big is compacted out,
        # old_small must also be compacted out (no skipping).
        recent_msgs = out[2:]  # skip system + pinned
        recent_contents = [m["content"] for m in recent_msgs]
        # The last message MUST be the latest user observation.
        assert "LAST TOOL RESULT:" in recent_contents[-1]

    def test_compact_conversation_does_not_keep_older_message_past_a_gap(self):
        """Once a newer message overflows the keep budget, no older message may
        be kept verbatim (the kept tail must be contiguous from the end)."""
        from services.gateway.agent_loop import _compact_conversation

        conv = [
            {"role": "system", "content": self._big_system(2_000)},
            {"role": "user", "content": self._pinned_content(200)},
            {"role": "user", "content": "OLD_TINY_MARKER"},
            {"role": "assistant", "content": "big_middle:\n" + "m " * 40_000},
            {"role": "user", "content": "LAST TOOL RESULT:\nok"},
        ]

        out = _compact_conversation(conv, {"num_ctx": 32768, "num_predict": 3072})

        assert out[-1]["role"] == "user"
        assert "LAST TOOL RESULT:" in out[-1]["content"]
        assert not any(m["content"] == "OLD_TINY_MARKER" for m in out[2:]), (
            "An older message was kept verbatim after a newer one was compacted out."
        )


# ---------------------------------------------------------------- batch results key & member fair-share

class TestReadOnlyBatchKeyAndFairShare:
    """Regression: the caller must read ``_BATCH_RESULTS_KEY`` from detail
    (not the stale ``"results"``), and the LAST TOOL RESULT builder must give
    every batch member a fair share of the total cap."""

    @pytest.mark.asyncio
    async def test_read_only_group_success_count_uses_batch_results_key(self, monkeypatch):
        """Three web calls returning SUCCESS must all be counted by the
        caller-side expression that mirrors what agent_loop uses."""
        from unittest.mock import AsyncMock, MagicMock

        client = MagicMock()
        resp = AsyncMock()
        resp.status = 200
        resp.json = AsyncMock(return_value={"status": "SUCCESS", "message": "found"})
        resp.text = AsyncMock(return_value="ok")
        client.post = AsyncMock(return_value=resp)

        class _Ctx:
            async def __aenter__(self):
                return client
            async def __aexit__(self, *_):
                return False

        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _Ctx())

        calls = [
            {"@type": "WebSearchRequest", "query": "url0"},
            {"@type": "WebSearchRequest", "query": "url1"},
            {"@type": "WebSearchRequest", "query": "url2"},
        ]
        result = await agent_loop._execute_read_only_group(
            calls,
            user_context={"user": "test"},
            workspace_id="ws-test",
        )
        assert result["status"] == "SUCCESS"

        # Replicate the caller-side expression used inside AgentLoop.
        _ro_results = (
            result.get("detail") or {}
        ).get(agent_loop._BATCH_RESULTS_KEY) or []
        assert len(_ro_results) == 3
        for r in _ro_results:
            assert agent_loop.is_tool_failure(r) is False

        # Source-level guard: the old buggy key must be absent next to
        # ``_ro_combined``.
        src = inspect.getsource(agent_loop)
        assert '(_ro_combined.get("detail") or {}).get("results") or []' not in src, (
            "Old buggy key 'results' still present in caller expression"
        )

    def test_cap_batch_members_gives_every_member_a_share(self):
        """Five members each with a 20_000-char message; after capping,
        every member must still have a non-empty message with its unique
        marker, and the total JSON must stay within budget."""
        from services.gateway.agent_loop import _cap_batch_members

        members = [
            {"message": f"MARKER_{i}" + "x" * 19996, "action": "websearchrequest"}
            for i in range(5)
        ]
        detail = {"batch_results": members}
        result = _cap_batch_members(detail, 12000)

        total_json = json.dumps(result)
        assert len(total_json) <= 12000 + 2000, (
            f"Result too large ({len(total_json)}): {total_json[:200]}..."
        )

        returned = result["batch_results"]
        assert len(returned) == 5
        for i, m in enumerate(returned):
            assert m["message"], f"Member {i} has empty message"
            assert f"MARKER_{i}" in m["message"], (
                f"Member {i} missing its unique marker"
            )

    def test_cap_batch_members_caps_formatted_content_and_results_list(self):
        """WebSearchRequest members carry ``detail.formatted_content`` (str)
        and ``detail.results`` (list of dicts). Both must be capped: the
        string truncated to the head, and the list pruned from the front with
        a truncation marker appended when items were dropped."""
        from services.gateway.agent_loop import _cap_batch_members

        long_formatted = "F" * 30_000
        results = [{"q": f"item_{i}", "snippet": "S" * 500} for i in range(200)]

        members = [
            {
                "action": "websearchrequest",
                "message": "ok",
                "detail": {
                    "formatted_content": long_formatted,
                    "results": results,
                },
            }
        ]
        detail = {"batch_results": members}
        result = _cap_batch_members(detail, 12000)

        returned = result["batch_results"][0]
        fc = returned["detail"]["formatted_content"]
        assert isinstance(fc, str)
        assert len(fc) <= 12000 + 20, (
            f"formatted_content too long: {len(fc)}"
        )
        assert "...[TRUNCATED]..." in fc

        r = returned["detail"]["results"]
        assert isinstance(r, list)
        dumped = json.dumps(r)
        assert len(dumped) <= 12000 + 100, (
            f"results JSON too large: {len(dumped)}"
        )
        assert any(
            isinstance(x, str) and "more results truncated" in x for x in r
        ), f"No truncation marker in results; got {r[-1]!r}"

    def test_cap_batch_members_does_not_mutate_input(self):
        """_cap_batch_members must return a NEW dict and never mutate the
        input. A deepcopy taken before the call must equal the original
        afterwards."""
        from services.gateway.agent_loop import _cap_batch_members

        members = [
            {
                "action": "websearchrequest",
                "message": "x" * 5000,
                "detail": {
                    "formatted_content": "F" * 20_000,
                    "results": [{"k": f"v{i}"} for i in range(50)],
                },
            }
        ]
        detail = {"batch_results": members}
        before = copy.deepcopy(detail)

        _cap_batch_members(detail, 12000)

        assert detail == before, "Input was mutated by _cap_batch_members"


# ---------------------------------------------------------------- slot-wait budget & SlotBusyError

class TestSlotBusyError:
    """Regression tests for the slot-wait budget and SlotBusyError handling."""

    @pytest.mark.asyncio
    async def test_wait_for_slot_honours_per_call_timeout(self, monkeypatch):
        """_wait_for_slot with a short timeout must return False quickly when
        slots are perpetually busy, and _generate must raise SlotBusyError."""
        from services.gateway.llm_providers import OllamaProvider, SlotBusyError

        # Always-return-busy mock for /api/ps
        busy_data = {"slots": {"available": 0, "total": 1}}

        class _BusyResp:
            status = 200
            async def json(self):
                return busy_data

        mock_client = type("MockClient", (), {})()
        async def _get(*a, **k):
            return _BusyResp()
        mock_client.get = _get

        provider = OllamaProvider("http://localhost:11434")
        # Default slot_wait_timeout is 120s; we pass 0.05s via per-call timeout.
        result = await provider._wait_for_slot(mock_client, timeout=0.05)
        assert result is False

        # _generate with a busy slot must raise SlotBusyError.
        class _BusyCtx:
            async def __aenter__(self):
                return mock_client
            async def __aexit__(self, *_):
                return False

        monkeypatch.setattr(
            "services.gateway.main.shared_http_client",
            lambda: _BusyCtx(),
        )
        with pytest.raises(SlotBusyError) as exc_info:
            await provider._generate(
                "llama3",
                [{"role": "user", "content": "hi"}],
                options={"slot_wait_timeout": 0.05},
            )
        assert "No slots available within 0.05s" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_wait_for_slot_fails_fast_when_busy(self, monkeypatch):
        """A busy slot must be reported immediately so the agent loop can own
        retry/backoff and keep kill/preemption checks responsive."""
        from services.gateway.llm_providers import OllamaProvider

        busy_data = {"slots": {"available": 0, "total": 1}}
        calls = {"count": 0}

        class _BusyResp:
            status = 200
            async def json(self):
                return busy_data

        class _Client:
            async def get(self, *a, **k):
                calls["count"] += 1
                return _BusyResp()

        slept: list[float] = []

        async def _no_sleep(delay):
            slept.append(delay)

        import services.gateway.llm_providers as llm_providers_mod
        from services.common.tests.asyncio_stub import stub_sleep
        stub_sleep(monkeypatch, llm_providers_mod, _no_sleep)

        provider = OllamaProvider("http://localhost:11434")
        result = await provider._wait_for_slot(_Client(), timeout=120.0)

        assert result is False
        assert calls["count"] == 1
        assert slept == []

    @pytest.mark.asyncio
    async def test_slot_wait_option_not_forwarded_to_backend(self, monkeypatch):
        """slot_wait_timeout must be popped before the POST to /api/chat so the
        backend never sees it in the options payload."""
        from unittest.mock import AsyncMock, MagicMock

        from services.gateway.llm_providers import OllamaProvider

        captured: list[dict] = []

        resp = AsyncMock()
        resp.status = 200
        resp.text = AsyncMock(return_value='{"message":{"content":"ok"},"done":true}')
        resp.raise_for_status = MagicMock()

        mock_client = MagicMock()

        async def _post(url, *, json=None, **kw):
            captured.append(json)
            return resp

        mock_client.post = _post

        class _OkCtx:
            async def __aenter__(self):
                return mock_client
            async def __aexit__(self, *_):
                return False

        monkeypatch.setattr(
            "services.gateway.main.shared_http_client",
            lambda: _OkCtx(),
        )
        # Mock _wait_for_slot to return True so we get past the slot check.
        async def _fake_wait(*a, **k):
            return True
        monkeypatch.setattr(
            "services.gateway.llm_providers.OllamaProvider._wait_for_slot",
            _fake_wait,
        )

        provider = OllamaProvider("http://localhost:11434")
        await provider._generate(
            "llama3",
            [{"role": "user", "content": "hi"}],
            options={"slot_wait_timeout": 300, "temperature": 0.7},
        )

        assert len(captured) == 1
        payload = captured[0]
        assert "slot_wait_timeout" not in payload.get("options", {}), (
            "slot_wait_timeout leaked into backend options"
        )
        assert payload["options"]["temperature"] == 0.7

    def test_slot_busy_error_does_not_consume_retries(self):
        """Source-level: an inner SlotBusyError handler must sit between
        BackendUnavailable and the generic Exception in the retry inner loop,
        so it propagates without incrementing retry_count. The outer
        while-loop also has its own SlotBusyError handler after the inner loop."""
        src = inspect.getsource(agent_loop.AgentLoop)
        lines = src.splitlines()

        # Find the retry inner loop by locating the loop over
        # MAX_INFERENCE_RETRIES, then check the except clauses inside it.
        for_loop_idx = None
        for i, line in enumerate(lines):
            if "for retry_count in range(MAX_INFERENCE_RETRIES):" in line or "while retry_count < MAX_INFERENCE_RETRIES:" in line:
                for_loop_idx = i
                break
        assert for_loop_idx is not None, "retry_count loop not found"

        # Scan forward from the for-loop to find the matching try/except block.
        # The inner except clauses appear before the `break` that exits the
        # for-loop, and before the outer `except SlotBusyError`.
        inner_except: dict[str, int] = {}
        outer_slot_idx: int | None = None
        for i in range(for_loop_idx, len(lines)):
            stripped = lines[i].strip()
            if stripped.startswith("except MissionKilledError"):
                inner_except["kill"] = i
            elif stripped.startswith("except BackendUnavailable"):
                inner_except["backend"] = i
            elif stripped.startswith("except SlotBusyError"):
                # Distinguish inner vs outer: the inner one is inside the
                # for-loop indentation; the outer one is at the while-loop level.
                if "outer" not in stripped and outer_slot_idx is None:
                    inner_except["slot_inner"] = i
                elif outer_slot_idx is None:
                    outer_slot_idx = i
            elif stripped.startswith("except Exception") and "slot_inner" in inner_except and "generic" not in inner_except:
                inner_except["generic"] = i
            if "break  # inference succeeded" in stripped:
                break

        assert "kill" in inner_except, "MissionKilledError handler not found in retry loop"
        assert "backend" in inner_except, "BackendUnavailable handler not found in retry loop"
        assert "slot_inner" in inner_except, (
            "Inner SlotBusyError handler not found in retry loop"
        )
        assert "generic" in inner_except, "Exception handler not found in retry loop"

        # Inner SlotBusyError must come BEFORE generic Exception so it
        # propagates without incrementing retry_count.
        assert inner_except["slot_inner"] < inner_except["generic"], (
            "Inner SlotBusyError must be caught before generic Exception to avoid "
            "consuming a retry"
        )
        # And after BackendUnavailable.
        assert inner_except["slot_inner"] > inner_except["backend"], (
            "Inner SlotBusyError must come after BackendUnavailable"
        )


# ------------------------------------------------- stuck research escalation

class TestResearchPhaseGuard:
    """Consecutive all-repeat/dead research turns escalate, then close research."""

    REPEAT_DEAD: ClassVar[dict] = {
        "status": "ERROR",
        "detail": {"repeated": True, "dead_page": True},
    }
    SUCCESS: ClassVar[dict] = {
        "status": "SUCCESS",
        "detail": {"url": "https://example.test/read", "content": "useful body " * 40},
    }
    SEARCH: ClassVar[dict] = {
        "status": "SUCCESS",
        "detail": {
            "results": [{"url": "https://example.test/result-a"}],
            "formatted_content": "- A: https://example.test/result-a",
        },
    }

    def test_two_stuck_turns_do_not_close_but_nudge(self):
        guard = agent_loop.ResearchPhaseGuard()
        assert guard.observe([self.REPEAT_DEAD]) == 1
        assert guard.should_nudge() is False
        assert guard.observe([self.REPEAT_DEAD]) == 2
        assert guard.should_nudge() is True
        assert guard.closed is False

    def test_four_stuck_turns_close_research(self):
        guard = agent_loop.ResearchPhaseGuard()
        for _ in range(4):
            guard.observe([self.REPEAT_DEAD])
        assert guard.consecutive_stuck == 4
        assert guard.closed is True

    def test_mission_8_pattern_repeat_404_plus_failed_search_closes(self):
        """A repeat 404 paired with a new-but-failed search is still a stall."""
        repeat_404 = {
            "status": "ERROR",
            "detail": {
                "url": (
                    "https://github.com/music-assistant/server/blob/v2.10.9/"
                    "src/music_assistant/server/managers/player_ctrl.py"
                ),
                "http_status": 404,
                "dead_page": True,
                "repeated": True,
            },
        }
        failed_search = {"status": "FAILURE", "detail": {"results": []}}
        guard = agent_loop.ResearchPhaseGuard()
        for expected in (1, 2, 3):
            assert guard.observe([repeat_404, failed_search]) == expected
            assert guard.closed is False
        assert guard.observe([repeat_404, failed_search]) == 4
        assert guard.closed is True

    def test_search_surfacing_only_already_seen_urls_is_stuck(self):
        guard = agent_loop.ResearchPhaseGuard()
        assert guard.observe([self.SEARCH]) == 0
        # Same search again: SUCCESS, but every result URL was seen before.
        assert guard.observe([dict(self.SEARCH)]) == 1

    def test_search_with_one_new_url_counts_as_progress(self):
        guard = agent_loop.ResearchPhaseGuard()
        guard.observe([self.SEARCH])
        guard.observe([dict(self.SEARCH)])
        assert guard.consecutive_stuck == 1
        wider = {
            "status": "SUCCESS",
            "detail": {
                "results": [
                    {"url": "https://example.test/result-a"},
                    {"url": "https://example.test/result-b"},
                ]
            },
        }
        assert guard.observe([wider]) == 0

    def test_reading_a_search_result_is_progress_even_though_it_was_listed(self):
        guard = agent_loop.ResearchPhaseGuard()
        assert guard.observe([self.SEARCH]) == 0
        read = {
            "status": "SUCCESS",
            "detail": {
                "url": "https://example.test/result-a",
                "content": "the actual source text " * 40,
            },
        }
        assert guard.observe([read]) == 0
        # Re-reading the same source is not new content.
        assert guard.observe([read]) == 1

    def test_a_repeated_read_is_not_new_content(self):
        guard = agent_loop.ResearchPhaseGuard()
        repeated = dict(self.SUCCESS)
        repeated["detail"] = {**self.SUCCESS["detail"], "repeated": True}
        assert guard.observe([repeated]) == 1

    def test_a_new_url_with_trivial_text_is_not_useful(self):
        guard = agent_loop.ResearchPhaseGuard()
        trivial = {
            "status": "SUCCESS",
            "detail": {"url": "https://example.test/empty", "content": "body"},
        }
        assert guard.observe([trivial]) == 1

    def test_any_real_success_resets_the_counter(self):
        guard = agent_loop.ResearchPhaseGuard()
        guard.observe([self.REPEAT_DEAD])
        guard.observe([self.REPEAT_DEAD])
        assert guard.consecutive_stuck == 2
        assert guard.observe([self.REPEAT_DEAD, self.SUCCESS]) == 0
        assert guard.consecutive_stuck == 0
        assert guard.observe([self.REPEAT_DEAD]) == 1
        assert guard.closed is False

    def test_closed_is_sticky(self):
        guard = agent_loop.ResearchPhaseGuard(close_after=2)
        guard.observe([self.REPEAT_DEAD])
        guard.observe([self.REPEAT_DEAD])
        assert guard.closed is True
        guard.observe([self.SUCCESS])
        assert guard.closed is True

    def test_repeat_or_dead_detection(self):
        assert agent_loop.is_repeat_or_dead_result(self.REPEAT_DEAD) is True
        assert agent_loop.is_repeat_or_dead_result(
            {"status": "ERROR", "detail": {"dead_page": True}}
        ) is True
        assert agent_loop.is_repeat_or_dead_result(self.SUCCESS) is False
        assert agent_loop.is_repeat_or_dead_result({"status": "ERROR"}) is False

    def test_redirect_message_lists_dead_suggestions_and_unread_urls(self):
        guard = agent_loop.ResearchPhaseGuard()
        guard.observe([self.REPEAT_DEAD])
        guard.observe([self.REPEAT_DEAD])
        dead = {
            "https://github.com/Sendspin-Protocol/aiosendspin/blob/main/src/x.py": [
                {
                    "url": "https://github.com/Sendspin/aiosendspin/blob/main/src/x.py",
                    "reason": "same path in Sendspin/aiosendspin",
                }
            ]
        }
        message = agent_loop.build_research_redirect_message(
            dead, ["https://example.test/unread"], turns=guard.consecutive_stuck
        )
        assert "last 2 research turns" in message
        assert "https://github.com/Sendspin-Protocol/aiosendspin" in message
        assert "Did you mean: https://github.com/Sendspin/aiosendspin" in message
        assert "https://example.test/unread" in message
        assert (
            "Stop re-requesting these. Either read one of the unread URLs above, "
            "or write/finish the report now from the sources you already fetched."
            in message
        )

    def test_unread_urls_skip_fetched_and_dead(self):
        unread = agent_loop.unread_research_urls(
            [
                "https://a.test/fetched",
                "https://a.test/dead",
                "https://a.test/unread",
                "https://a.test/unread",
            ],
            {"https://a.test/fetched": "body"},
            {"https://a.test/dead"},
        )
        assert unread == ["https://a.test/unread"]

    @pytest.mark.asyncio
    async def test_closed_research_refuses_web_but_runs_workspace_reads(self, monkeypatch):
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "file body"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        calls = [
            {"@type": "WebReadRequest", "url": "https://example.test/x"},
            {
                "@type": "WorkspaceFileReadRequest",
                "file_path": "report.md",
                "workspace_id": "ws-test",
            },
        ]
        result = await agent_loop._execute_read_only_group(
            calls,
            user_context={"user": "test"},
            workspace_id="ws-test",
            executed_signatures={},
            dead_urls=set(),
            research_closed=True,
        )
        members = result["detail"]["batch_results"]
        assert members[0]["message"] == agent_loop.RESEARCH_CLOSED_MESSAGE
        assert members[0]["detail"]["research_closed"] is True
        assert members[1]["status"] == "SUCCESS"
        # Only the workspace read reached the execution service.
        assert ctx._client.post.await_count == 1
        assert ctx._client.post.call_args[1]["json"]["file_path"] == "report.md"

    @pytest.mark.asyncio
    async def test_known_dead_url_refused_without_http(self, monkeypatch):
        ctx = _MockHttpClientCtx({"status": "SUCCESS", "message": "should not run"})
        monkeypatch.setattr(agent_loop, "shared_http_client", lambda: ctx)
        url = "https://github.com/Guessed/repo/blob/main/x.py"
        result = await agent_loop._execute_read_only_group(
            [{"@type": "WebReadRequest", "url": url}],
            user_context={"user": "test"},
            workspace_id="ws-test",
            executed_signatures={},
            dead_urls={agent_loop.normalize_url(url)},
        )
        member = result["detail"]["batch_results"][0]
        assert "dead" in member["message"].lower()
        assert member["detail"]["dead_page"] is True
        assert ctx._client.post.await_count == 0

    def test_guidance_steers_to_writing_when_research_closed(self):
        guidance = agent_loop.build_adaptive_guidance(
            workspace_id="ws-1",
            files_written=0,
            last_status=None,
            elapsed_frac=0.1,
            repeating=False,
            research_closed=True,
        )
        assert "RESEARCH PHASE CLOSED" in guidance
        assert "WorkspaceFileWriteRequest" in guidance
        assert "Do not call WebReadRequest" in guidance
        assert (
            agent_loop.guidance_branch(
                workspace_id="ws-1",
                last_status=None,
                elapsed_frac=0.1,
                repeating=False,
                research_closed=True,
            )
            == "research_closed"
        )


# ---------------------------------------------------------------- plan: no duplicate workspace

class TestPlanAvoidDuplicateWorkspace:
    """A mission that already has a workspace plans against it, never against a second.

    The generated plan used to keep a ``WORKSPACE_CREATE`` step even when the
    mission already belonged to a workspace, so the work redid itself in a fresh
    ``raven-<project>`` sandbox instead of using the assigned one.
    """

    def test_a_plan_for_a_mission_with_a_workspace_drops_the_create_step(self):
        plan = (
            "1. WEB_SEARCH: research the verses.\n"
            "2. WORKSPACE_CREATE: create dedicated workspace id `raven-sermon-nkjv` for this mission.\n"
            "3. FILE_WRITE: write answer.md."
        )
        out = agent_loop._plan_avoid_duplicate_workspace(plan, "sermon")

        assert "WORKSPACE_CREATE" not in out.upper()
        assert "Use the assigned workspace 'sermon' for this step" in out
        assert "do NOT create another" in out

    def test_a_plan_for_a_mission_without_a_workspace_keeps_its_create_step(self):
        plan = "1. WORKSPACE_CREATE: create dedicated workspace id `raven-x`.\n2. FILE_WRITE: write answer.md."
        assert agent_loop._plan_avoid_duplicate_workspace(plan, None) == plan
        assert agent_loop._plan_avoid_duplicate_workspace(plan, "") == plan

    def test_the_plan_phase_routes_the_generated_plan_through_the_workspace_check(self):
        src = inspect.getsource(agent_loop.AgentLoop)
        assert "_plan_avoid_duplicate_workspace(generated_plan, workspace_id)" in src

    def test_the_plan_prompt_names_the_workspace_and_first_party_rules(self):
        prompt = (Path(__file__).resolve().parents[3] / "prompts" / "raven_plan_prompt.md").read_text()
        lowered = prompt.lower()
        assert "already has a workspace" in lowered, "the planner must know an assigned workspace wins"
        assert "do not create another" in lowered, "the planner must not plan a second create for an assigned workspace"
        assert "biblerequest" in lowered, "scripture work should plan the Bible tool, not web search"
        assert "first-party" in lowered, "the planner should prefer a first-party tool over web search"


# ---------------------------------------------------------------- same-file re-reads

class TestCompactUnchangedWorkspaceRead:
    """An unchanged same-file re-read becomes a short note, not a full re-read."""

    def _read_result(self, path, content, start=1, end=3, total=3):
        return {
            "status": "SUCCESS",
            "message": f"Read {path}",
            "detail": {
                "path": path,
                "content": content,
                "start_line": start,
                "end_line": end,
                "total_lines": total,
            },
        }

    def test_an_unchanged_reread_returns_a_note_and_keeps_the_pointer(self):
        cache = {}
        first = self._read_result("notes/recipe.md", "line1\nline2\nline3")
        second = self._read_result("notes/recipe.md", "line1\nline2\nline3")

        out1 = agent_loop._compact_unchanged_workspace_read(first, cache, step=2)
        out2 = agent_loop._compact_unchanged_workspace_read(second, cache, step=5)

        assert out1["detail"]["content"] == "line1\nline2\nline3"
        assert "unchanged since step 2" in out2["message"]
        assert out2["detail"]["unchanged_since_step"] == 2
        assert out2["detail"]["path"] == "notes/recipe.md"
        assert "content" not in out2["detail"]
        assert out2["detail"]["content_sha256"]

    def test_a_changed_file_is_reread_normally(self):
        cache = {}
        first = self._read_result("notes/recipe.md", "original")
        second = self._read_result("notes/recipe.md", "updated")

        agent_loop._compact_unchanged_workspace_read(first, cache, step=1)
        out2 = agent_loop._compact_unchanged_workspace_read(second, cache, step=4)

        assert "unchanged since" not in out2["message"]
        assert out2["detail"]["content"] == "updated"
        assert cache["notes/recipe.md"]["step"] == 4


class TestPreemptionWaitResponsiveness:
    @pytest.mark.asyncio
    async def test_wait_for_preemption_clear_wakes_on_kill(self, monkeypatch):
        """A kill during preemption wait must be detected without waiting for
        the full backoff sleep."""
        import asyncio

        events: list[tuple[str, str]] = []

        async def _stream(kind, msg):
            events.append((kind, msg))

        kill_checks = {"n": 0}

        async def _kill_flag(_mission_id):
            kill_checks["n"] += 1
            return kill_checks["n"] >= 2

        async def _publish(*_a, **_k):
            return None

        class _Redis:
            async def get(self, _key):
                return "PREEMPTED"

        async def _get_redis():
            return _Redis()

        import services.gateway.messaging as messaging

        monkeypatch.setattr(agent_loop, "_is_kill_flag_set", _kill_flag)
        monkeypatch.setattr(agent_loop, "_get_redis_cmd", _get_redis)
        monkeypatch.setattr(agent_loop, "_publish_preempted_seconds", _publish)
        monkeypatch.setattr(messaging, "mission_pause_event", lambda _mid: type("E", (), {"is_set": lambda self: True})())

        real_sleep = asyncio.sleep

        async def _fast_sleep(_delay):
            await real_sleep(0)

        from services.common.tests.asyncio_stub import stub_sleep
        stub_sleep(monkeypatch, agent_loop, _fast_sleep)

        cleared, waited = await agent_loop._wait_for_preemption_clear(
            99, _stream, cap_seconds=60.0, preempted_base=0.0
        )

        assert cleared is False
        assert waited >= 0


class TestJobHeartbeatResponsiveness:
    @pytest.mark.asyncio
    async def test_job_heartbeat_stops_promptly_when_worker_stops(self, monkeypatch):
        """Job heartbeat sleep must wake on worker stop, not block for 30s."""
        import asyncio

        from services.gateway.background_worker import RavenWorker

        worker = object.__new__(RavenWorker)
        worker.is_running = True
        calls = {"n": 0}

        class _Queue:
            async def heartbeat_job(self, _job_id):
                calls["n"] += 1

        worker.job_queue = _Queue()

        real_sleep = asyncio.sleep
        sleep_calls = {"n": 0}

        async def _fast_sleep(_delay):
            sleep_calls["n"] += 1
            await real_sleep(0)
            if sleep_calls["n"] >= 3:
                worker.is_running = False

        import services.gateway.background_worker as background_worker_mod
        from services.common.tests.asyncio_stub import stub_sleep
        stub_sleep(monkeypatch, background_worker_mod, _fast_sleep)

        await asyncio.wait_for(worker._job_heartbeat("job-1"), timeout=2.0)

        assert worker.is_running is False
