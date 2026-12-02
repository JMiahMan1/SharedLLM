"""Tests for WorkspaceBrowseRequest registration and cross-workspace citation behavior."""

from __future__ import annotations

import inspect

from services.gateway import citations, knowledge_map, tool_registry


def test_workspace_browse_registered_in_tool_registry():
    schemas = tool_registry.get_tool_schemas()
    names = {s["function"]["name"] for s in schemas}
    assert "WorkspaceBrowseRequest" in names

    row = next(r for r in tool_registry._RAVEN_TOOL_TABLE if r[0] == "WorkspaceBrowseRequest")
    assert row[1] == tool_registry.SVC_EXECUTION
    assert row[2] == "POST"
    assert row[3] == "/execute/workspace_browse"


def test_workspace_browse_in_knowledge_map():
    assert knowledge_map.TOOL_AREAS.get("WorkspaceBrowseRequest") == "workspace"
    assert knowledge_map.area_of("WorkspaceBrowseRequest") == "workspace"


def test_workspace_browse_in_index_capabilities():
    from scripts import index_capabilities

    src = inspect.getsource(index_capabilities.index_capabilities)
    assert "WorkspaceBrowseRequest" in src


def test_agent_loop_preserves_target_workspace_id_not_pinned():
    from services.gateway import agent_loop

    assert "workspacebrowserequest" not in agent_loop.WORKSPACE_TOOL_ACTIONS
    # The mission-workspace pinning set must not include browse.
    src = inspect.getsource(agent_loop.AgentLoop)
    # Find the _ws_actions set definition; it should not contain workspacebrowserequest
    assert '"workspacebrowserequest"' not in src.split("_ws_actions = {")[1].split("}")[0].lower()


def test_agent_loop_records_workspace_browse_source():
    from services.gateway.agent_loop import record_workspace_browse_source

    sources: dict[str, str] = {}
    uri = record_workspace_browse_source(sources, "sermon-joy-advent", "Sermons/Dec 6/Sermon-WIP.md", "line1\nline2")
    assert uri == "workspace://sermon-joy-advent/Sermons/Dec 6/Sermon-WIP.md"
    # Should be retrievable via citations normalization
    key = citations.normalize_url(uri)
    assert key in sources
    assert "line1" in sources[key]


def test_citations_verify_workspace_uri():
    sources: dict[str, str] = {}
    uri = "workspace://sermon-joy-advent/Sermons/Dec6/Sermon-WIP.md"
    citations.record_source(sources, uri, "Advent hope\nPeace\nJoy\n")
    report = "See workspace://sermon-joy-advent/Sermons/Dec6/Sermon-WIP.md for reference."
    problems = citations.verify_citations(report, sources)
    assert not any(p.kind == "unfetched_url" for p in problems)
