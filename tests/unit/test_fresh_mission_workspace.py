"""Every new Raven mission must write into a fresh workspace.

Regression coverage for two ways old files leaked into a new mission:
  * a file name like ``raven-project-report.md`` being read as a workspace id;
  * idempotent ``POST /workspaces`` adopting a workspace from an earlier run.
"""

import re


class _Response:
    def __init__(self, payload, status=200):
        self.status = status
        self._payload = payload

    async def json(self):
        return self._payload


class _State:
    def __init__(self, workspaces=(), ids=(), ids_status=200):
        self.workspaces = list(workspaces)
        self.ids = list(ids)
        self.ids_status = ids_status
        self.created = []
        self.calls = []


class _FakeClient:
    def __init__(self, state):
        self.state = state

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, **kwargs):
        self.state.calls.append(("GET", url, kwargs))
        if url.endswith("/workspaces/internal/ids"):
            if self.state.ids_status != 200:
                return _Response({}, self.state.ids_status)
            return _Response({"ids": list(self.state.ids)})
        if url.endswith("/workspaces"):
            return _Response({"workspaces": list(self.state.workspaces)})
        raise AssertionError(f"unexpected GET {url}")

    async def post(self, url, json=None, **kwargs):
        self.state.calls.append(("POST", url, json))
        if url.endswith("/workspace/resolve"):
            wid = (json or {}).get("workspace_id")
            for workspace in self.state.workspaces:
                if workspace.get("id") == wid:
                    return _Response({"workspace": workspace})
            return _Response({"detail": "not found"}, 404)
        if url.endswith("/workspaces"):
            workspace = {
                "id": (json or {}).get("id"),
                "display_name": (json or {}).get("display_name", ""),
            }
            self.state.created.append(workspace)
            return _Response({"workspace": workspace})
        raise AssertionError(f"unexpected POST {url}")


def _patch_http(monkeypatch, state):
    from services.gateway import agent_loop

    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeClient(state))
    return agent_loop


def test_whole_id_mentions_exclude_file_names_and_paths():
    from services.gateway.agent_loop import _mentions_workspace

    assert _mentions_workspace("continue in workspace raven-foo", "raven-foo") is True
    assert _mentions_workspace("save the report as raven-foo.md", "raven-foo") is False
    assert _mentions_workspace("write docs/raven-foo/notes.md", "raven-foo") is False


async def test_file_name_in_query_does_not_resolve_an_existing_workspace(monkeypatch):
    state = _State(workspaces=[{"id": "raven-foo-report", "resolved_path": "/ws/raven-foo-report"}])
    agent_loop = _patch_http(monkeypatch, state)

    result = await agent_loop.resolve_mission_workspace(
        "user-1", query="Write the report as raven-foo-report.md"
    )

    assert result is None
    assert not any(method == "POST" and url.endswith("/workspace/resolve") for method, url, _ in state.calls)


async def test_workspace_phrase_reuses_existing_workspace(monkeypatch):
    existing = {"id": "raven-foo", "resolved_path": "/ws/raven-foo"}
    agent_loop = _patch_http(monkeypatch, _State(workspaces=[existing]))

    result = await agent_loop.resolve_mission_workspace("user-1", query="continue in workspace raven-foo")

    assert result == existing


async def test_assigned_workspace_id_is_reused(monkeypatch):
    existing = {"id": "raven-foo", "resolved_path": "/ws/raven-foo"}
    agent_loop = _patch_http(monkeypatch, _State(workspaces=[existing]))

    result = await agent_loop.resolve_mission_workspace("user-1", assigned_workspace_id="raven-foo")

    assert result == existing


async def test_existing_create_id_gets_fresh_workspace_and_message(monkeypatch):
    agent_loop = _patch_http(monkeypatch, _State(ids=["raven-foo"]))
    created = set()
    renamed = {}

    payload, replaced_id, new_id = await agent_loop._prepare_workspace_create_payload(
        {"id": "raven-foo", "display_name": "raven-foo"},
        owner_user="user-1",
        mission_id="mission-42",
        assigned_ws=None,
        created_workspaces=created,
        renamed_workspaces=renamed,
    )

    assert replaced_id == "raven-foo"
    assert new_id == "raven-foo-mission-42"
    assert payload["id"] == new_id
    assert payload["display_name"] == new_id
    assert (
        agent_loop._fresh_workspace_message(replaced_id, new_id)
        == "Workspace raven-foo already exists from an earlier run; created raven-foo-mission-42 for this mission."
    )
    # The adoption step uses the rewritten payload id, so the loop runs in the
    # new sandbox and records it on the mission.
    assert agent_loop._created_workspace_id(
        {"status": "SUCCESS", "workspace": {"id": new_id}}, payload
    ) == new_id
    assert agent_loop._created_workspace_id({"status": "SUCCESS"}, payload) == new_id


async def test_retries_in_same_mission_stay_on_the_fresh_workspace(monkeypatch):
    state = _State(ids=["raven-foo"])
    agent_loop = _patch_http(monkeypatch, state)
    created = set()
    renamed = {}

    first, replaced_id, new_id = await agent_loop._prepare_workspace_create_payload(
        {"id": "raven-foo"},
        owner_user="user-1",
        mission_id="mission-42",
        assigned_ws=None,
        created_workspaces=created,
        renamed_workspaces=renamed,
    )
    created.add(new_id)

    retry, replaced_again, new_again = await agent_loop._prepare_workspace_create_payload(
        {"id": "raven-foo"},
        owner_user="user-1",
        mission_id="mission-42",
        assigned_ws=None,
        created_workspaces=created,
        renamed_workspaces=renamed,
    )
    by_new_id, replaced_by_id, new_by_id = await agent_loop._prepare_workspace_create_payload(
        {"id": new_id},
        owner_user="user-1",
        mission_id="mission-42",
        assigned_ws=None,
        created_workspaces=created,
        renamed_workspaces=renamed,
    )

    assert replaced_id == "raven-foo"
    assert first["id"] == new_id
    assert (replaced_again, new_again) == (None, None)
    assert (replaced_by_id, new_by_id) == (None, None)
    assert retry["id"] == by_new_id["id"] == new_id
    assert not any(method == "POST" for method, _, _ in state.calls)


async def test_suffix_collision_appends_short_hex(monkeypatch):
    agent_loop = _patch_http(monkeypatch, _State(ids=["raven-foo", "raven-foo-mission-42"]))

    new_id, original_id = await agent_loop._fresh_workspace_id("raven-foo", "mission-42", set(), {})

    assert original_id == "raven-foo"
    assert re.fullmatch(r"raven-foo-mission-42-[0-9a-f]{4}", new_id)


async def test_id_lookup_failure_keeps_original_behavior(monkeypatch):
    agent_loop = _patch_http(monkeypatch, _State(ids_status=500))

    new_id, original_id = await agent_loop._fresh_workspace_id("raven-foo", "mission-42", set(), {})

    assert (new_id, original_id) == ("raven-foo", None)
