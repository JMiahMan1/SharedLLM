"""Explicit workspace directives take precedence over free-text name matching."""

import logging

import pytest


class _Response:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def json(self):
        return self._payload


class _Runtime:
    def __init__(self, workspaces=(), create_status=200):
        self.workspaces = list(workspaces)
        self.create_status = create_status
        self.resolved = []
        self.created = []
        self.list_calls = 0


class _Client:
    def __init__(self, runtime):
        self.runtime = runtime

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, **kwargs):
        assert url.endswith("/workspaces")
        self.runtime.list_calls += 1
        return _Response({"workspaces": self.runtime.workspaces})

    async def post(self, url, json=None, **kwargs):
        payload = json or {}
        if url.endswith("/workspace/resolve"):
            workspace_id = payload["workspace_id"]
            self.runtime.resolved.append(workspace_id)
            workspace = next(
                (
                    item
                    for item in self.runtime.workspaces
                    if item["id"].casefold() == workspace_id.casefold()
                ),
                None,
            )
            if workspace is None:
                return _Response({"detail": "not found"}, 404)
            return _Response({"workspace": workspace})

        assert url.endswith("/workspaces")
        self.runtime.created.append(payload)
        if self.runtime.create_status != 200:
            return _Response({"detail": "unavailable"}, self.runtime.create_status)
        workspace = {
            "id": payload["id"].lower(),
            "display_name": payload["display_name"],
            "owner_user": payload["owner_user"],
        }
        return _Response({"workspace": workspace})


def _patch_runtime(monkeypatch, workspaces=(), create_status=200):
    from services.gateway import agent_loop

    runtime = _Runtime(workspaces, create_status)
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _Client(runtime))
    monkeypatch.setattr(agent_loop, "is_system_maintenance_task", lambda query: False)
    return agent_loop, runtime


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("workspace cli-tools", "cli-tools"),
        ("Research in workspace reading-notes", "reading-notes"),
        ("Work ONLY inside workspace `data_pipeline`", "data_pipeline"),
        ("Fix `tokenizer` in WORKSPACE: `Cli-Tools` before testing", "Cli-Tools"),
        ("continue in workspace `alpha`", "alpha"),
    ],
)
def test_explicit_workspace_directive_syntax(query, expected):
    from services.gateway.agent_loop import _parse_explicit_workspace_directive

    assert _parse_explicit_workspace_directive(query) == expected


@pytest.mark.parametrize(
    "query",
    [
        "create a workspace and add tests for the parser",
        "clean the workspace before starting the build",
        "list every workspace in the account",
    ],
)
def test_prose_after_workspace_is_not_a_directive(query):
    from services.gateway.agent_loop import _parse_explicit_workspace_directive

    assert _parse_explicit_workspace_directive(query) is None


async def test_missing_directed_workspace_is_created_for_coding_task(monkeypatch, caplog):
    agent_loop, runtime = _patch_runtime(
        monkeypatch,
        workspaces=[{"id": "cli"}, {"id": "cli-todo"}],
    )
    query = "Work ONLY inside workspace cli-todo-tracker. Fix the argument parser and add tests."

    with caplog.at_level(logging.INFO):
        result = await agent_loop.resolve_mission_workspace("user-1", query=query)

    assert result["id"] == "cli-todo-tracker"
    assert runtime.resolved == ["cli-todo-tracker"]
    assert [payload["id"] for payload in runtime.created] == ["cli-todo-tracker"]
    assert runtime.list_calls == 0
    assert "created from directive" in caplog.text


async def test_existing_directed_workspace_is_used_for_research_task(monkeypatch, caplog):
    existing = {"id": "reading-notes", "resolved_path": "/ws/reading-notes"}
    agent_loop, runtime = _patch_runtime(
        monkeypatch,
        workspaces=[{"id": "reading"}, existing],
    )
    query = "Research the sources in WORKSPACE: `Reading-Notes` and write the report."

    with caplog.at_level(logging.INFO):
        result = await agent_loop.resolve_mission_workspace("user-1", query=query)

    assert result == existing
    assert runtime.resolved == ["Reading-Notes"]
    assert runtime.created == []
    assert runtime.list_calls == 0
    assert "explicit directive" in caplog.text


async def test_failed_directed_creation_does_not_adopt_another_workspace(monkeypatch):
    agent_loop, runtime = _patch_runtime(
        monkeypatch,
        workspaces=[{"id": "cli"}],
        create_status=503,
    )

    result = await agent_loop.resolve_mission_workspace(
        "user-1",
        query="Fix the parser in workspace cli-todo-tracker",
    )

    assert result is None
    assert runtime.list_calls == 0
    assert [payload["id"] for payload in runtime.created] == ["cli-todo-tracker"]


async def test_assigned_workspace_beats_directive(monkeypatch):
    assigned = {"id": "assigned-code", "resolved_path": "/ws/assigned-code"}
    agent_loop, runtime = _patch_runtime(
        monkeypatch,
        workspaces=[assigned, {"id": "other-writing"}],
    )

    result = await agent_loop.resolve_mission_workspace(
        "user-1",
        assigned_workspace_id="assigned-code",
        query="Work only inside workspace other-writing and fix the parser",
    )

    assert result == assigned
    assert runtime.resolved == ["assigned-code"]
    assert runtime.created == []
    assert runtime.list_calls == 0


@pytest.mark.parametrize(
    "query",
    [
        "Researching sources for a long-form article",
        "Prepare a research-summary outline and draft the article",
    ],
)
async def test_free_text_without_a_whole_id_reference_does_not_match(monkeypatch, query):
    agent_loop, runtime = _patch_runtime(monkeypatch, workspaces=[{"id": "research"}])

    result = await agent_loop.resolve_mission_workspace("user-1", query=query)

    assert result is None
    assert runtime.resolved == []
    assert runtime.created == []
    assert runtime.list_calls == 1


async def test_free_text_whole_id_reference_uses_auto_detection(monkeypatch, caplog):
    existing = {"id": "research", "resolved_path": "/ws/research"}
    agent_loop, runtime = _patch_runtime(monkeypatch, workspaces=[existing])

    with caplog.at_level(logging.INFO):
        result = await agent_loop.resolve_mission_workspace(
            "user-1",
            query="Use research from the bibliography to draft a report",
        )

    assert result == existing
    assert runtime.created == []
    assert "auto-detected" in caplog.text


async def test_auto_detection_prefers_the_longest_matching_id(monkeypatch):
    shorter = {"id": "code"}
    longer = {"id": "code-review"}
    agent_loop, _ = _patch_runtime(monkeypatch, workspaces=[shorter, longer])

    result = await agent_loop.resolve_mission_workspace(
        "user-1",
        query="Compare code with code-review, then patch the parser",
    )

    assert result == longer


async def test_free_text_id_inside_a_longer_hyphenated_id_does_not_match(monkeypatch):
    agent_loop, runtime = _patch_runtime(monkeypatch, workspaces=[{"id": "notes"}])

    result = await agent_loop.resolve_mission_workspace(
        "user-1",
        query="Draft the sermon-notes outline and file it under research-notes",
    )

    assert result is None
    assert runtime.resolved == []
    assert runtime.created == []
    assert runtime.list_calls == 1
