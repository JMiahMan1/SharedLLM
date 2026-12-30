"""Tasks: what a role lets someone have done, checked before the execution service does it."""
import os
import typing

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from services.common import task_permissions as tasks
from services.execution import main, schemas

HOUSE = {"user": "household", "permissions": sorted(tasks.HOUSEHOLD_TASKS)}


@pytest.fixture
def client():
    app = FastAPI(dependencies=[Depends(main.require_task)])

    @app.post("/{path:path}")
    async def done(path: str, body: dict):
        return {"status": "SUCCESS"}

    return TestClient(app)


def _status(client, path, ctx, **body):
    return client.post(f"/execute/{path}", json={"user_context": ctx, **body}).status_code


@pytest.mark.parametrize("path,body", [
    ("timer", {"action": "add"}), ("timer", {"action": "delete"}), ("light", {"action": "turn_on"}),
    ("ha_service", {"domain": "scene", "service": "turn_on"}), ("ha_service", {"domain": "media_player", "service": "volume_set"}),
    ("ha_service", {"domain": "homeassistant", "service": "toggle"}), ("media/play", {}), ("media/transport", {"action": "pause"}),
    ("audiobookshelf", {"action": "resume"}), ("tts", {}), ("announce", {}), ("drop_in", {}), ("talk", {"action": "send"}),
    ("todo", {"action": "add"}), ("todo", {"action": "complete"}), ("todo", {}), ("calendar", {"action": "add"}),
    ("note", {"action": "read"}), ("note", {"action": "append"}), ("chores", {"action": "complete"}), ("bible", {"action": "read"}),
    ("web_search", {}), ("recipes", {"action": "recipe_search"}), ("meal_plan", {}), ("location", {}), ("stage/show", {}),
    ("photos/faces", {}), ("photos/mark", {"action": "face_add", "source": "family", "file_id": 1, "text": "Molly"}),
    ("photos/mark", {"action": "face_rename", "source": "family", "file_id": 1, "number": 7, "text": "Mollie"}),
    ("photos/mark", {"action": "face_remove", "source": "family", "file_id": 1, "number": 7}),
])
def test_the_household_can_do_what_anyone_at_home_does(client, path, body):
    assert _status(client, path, HOUSE, **body) == 200
    assert _status(client, path, {"user": "household"}, **body) == 200  # its role was not passed along


@pytest.mark.parametrize("path,body", [
    ("todo", {"action": "remove"}), ("calendar", {"action": "delete"}), ("calendar", {"action": "update"}),
    ("note", {"action": "delete"}), ("note", {"action": "write"}), ("note", {"action": "empty_trash"}),
    ("chores", {"action": "remove"}), ("talk", {"action": "delete_conversation"}), ("game_nights", {"action": "cancel"}),
    ("audiobookshelf", {"action": "user_create"}), ("audiobookshelf", {"action": "user_update"}), ("esphome", {"action": "ota"}), ("groups/lights", {"action": "delete"}),
    ("ha_service", {"domain": "update", "service": "install"}), ("ha_service", {"domain": "homeassistant", "service": "restart"}),
    ("ha_service", {"domain": "automation", "service": "turn_off"}), ("workspace_shell", {}), ("git", {}), ("docker", {}),
    ("deploy", {}), ("identity", {}), ("storage_file_write", {}), ("ha_config", {}), ("a_tool_made_tomorrow", {}),
])
def test_the_household_can_not_delete_or_change_the_system(client, path, body):
    for ctx in (HOUSE, {"user": "household"}, {"user": "Household", "is_admin": True},
                {"user": "household", "permissions": sorted(tasks.TASKS)}, {"user": "anonymous"}):
        assert _status(client, path, ctx, **body) == 403, ctx


def test_people_are_only_limited_by_a_role_that_names_tasks(client):
    ask = {"action": "remove"}
    assert _status(client, "todo", {"user": "sam"}, **ask) == 200
    assert _status(client, "todo", {"user": "sam", "permissions": ["devices.use_all", "services.home"]}, **ask) == 200
    assert _status(client, "todo", {"user": "sam", "permissions": [tasks.LOOK_UP]}, **ask) == 403
    assert _status(client, "todo", {"user": "sam", "permissions": [tasks.LOOK_UP, tasks.CHANGE]}, **ask) == 200
    assert _status(client, "todo", {"user": "sam", "is_admin": True, "permissions": [tasks.LOOK_UP]}, **ask) == 200
    assert client.post("/execute/trigger", json={"timer": {"user_id": "household"}}).status_code == 200


def test_every_action_a_tool_has_belongs_to_a_task_on_purpose():
    """An action nobody placed counts as "change the system"; only these are meant to."""
    models = {"todo": "TodoListRequest", "calendar": "CalendarRequest", "talk": "TalkRequest", "chores": "ChoreRequest",
              "calibre": "CalibreRequest", "audiobookshelf": "AudiobookshelfRequest", "game_nights": "GameNightRequest",
              "household_meetings": "HouseholdMeetingRequest", "recipes": "RecipeRequest", "esphome": "EsphomeRequest", "photos/mark": "PhotoMarkRequest"}
    system = {}
    for path, name in models.items():
        actions = typing.get_args(getattr(schemas, name).model_fields["action"].annotation)
        assert actions, name
        system[path] = {a for a in actions if tasks.task_of(path, {"action": a}) == tasks.SYSTEM}
    assert {k: v for k, v in system.items() if v} == {
        "audiobookshelf": {"podcast_auto_download", "users", "user_create", "user_update"},
        "esphome": {"configure_jarvis", "ota", "forget"},
    }


def test_every_route_is_guarded_and_known():
    assert any(d.dependency is main.require_task for d in main.app.router.dependencies)
    assert os.environ.get("INTERNAL_SECRET")
    paths = {getattr(r, "path", "").removeprefix("/execute/") for r in main.app.routes if "POST" in (getattr(r, "methods", None) or ())}
    named = set(tasks.TOOLS) - {"stage/show", "stage/stop"}
    assert not {p for p in named if p not in paths}, "a tool that is no longer there"


@pytest.mark.parametrize("path", ["photos/list", "photos/file", "photos/faces"])
def test_a_role_that_may_look_things_up_sees_the_photos(client, path):
    assert _status(client, path, {"user": "sam", "permissions": [tasks.LOOK_UP]}) == 200
    assert _status(client, path, {"user": "sam", "permissions": [tasks.TIMERS]}) == 403


def test_a_new_tool_for_people_is_placed_on_purpose():
    """A tool with a ``user_context`` that nobody placed is refused to everyone whose role names tasks."""
    unplaced = set()
    for route in main.app.routes:
        path = getattr(route, "path", "").removeprefix("/execute/")
        body = getattr(getattr(route, "body_field", None), "field_info", None)
        fields = getattr(getattr(body, "annotation", None), "model_fields", {})
        if "user_context" in fields and tasks.task_of(path) == tasks.SYSTEM and path not in tasks.TOOLS:
            unplaced.add(path)
    assert unplaced == {
        "/discovery/network_scan", "deploy", "diagnostics", "discovery_sync", "docker", "docker_logs", "esphome/pair",
        "ha_config", "ha_service", "identity", "identity/manage", "learning", "logs", "media/search", "redis", "volumes",
    }, "name it in TOOLS, or here when it changes the system"
