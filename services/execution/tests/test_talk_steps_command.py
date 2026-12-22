"""@Jarvis steps chat command: parses and answers from geo activity summary."""

import pytest

from services.execution.handlers import talk as talk_handler


def test_parse_steps_command_self():
    assert talk_handler.parse_steps_command("steps") == ""
    assert talk_handler.parse_steps_command("Steps") == ""
    assert talk_handler.parse_steps_command("  steps  ") == ""
    assert talk_handler.parse_steps_command("steps for me") == "me"
    assert talk_handler.parse_steps_command("steps myself") == "myself"


def test_parse_steps_command_target_user():
    assert talk_handler.parse_steps_command("steps sam") == "sam"
    assert talk_handler.parse_steps_command("steps @sam") == "sam"
    assert talk_handler.parse_steps_command("steps for @Sam") == "sam"
    assert talk_handler.parse_steps_command("steps for sam") == "sam"


def test_parse_steps_command_non_match():
    assert talk_handler.parse_steps_command("how many steps did I take") is None
    assert talk_handler.parse_steps_command("steps to fix the printer") is None
    assert talk_handler.parse_steps_command("step") is None
    assert talk_handler.parse_steps_command("") is None
    assert talk_handler.parse_steps_command("what are my steps") is None


def test_format_steps_reply_includes_key_fields():
    reply = talk_handler._format_steps_reply(
        "sam",
        {
            "user_id": "sam",
            "window": "week",
            "days": 7,
            "steps_today": 4321,
            "steps_total": 18500,
            "steps_average": 2643,
            "workout_count": 2,
            "workout_distance_miles": 3.1,
            "points": 45,
            "achievements_earned": 6,
        },
        {"daily_steps": 10000},
    )
    assert "Steps for Sam" in reply
    assert "4,321 / 10,000 steps" in reply
    assert "43% of goal" in reply
    assert "This week: 18,500 steps (avg 2,643/day)" in reply
    assert "Workouts: 2 (3.1 mi)" in reply
    assert "Points: 45 | Badges: 6" in reply


def test_format_steps_reply_without_goal_or_workouts():
    reply = talk_handler._format_steps_reply(
        "alex",
        {
            "user_id": "alex",
            "window": "week",
            "days": 7,
            "steps_today": 100,
            "steps_total": 100,
            "steps_average": 14,
            "workout_count": 0,
            "workout_distance_miles": 0.0,
            "points": 0,
            "achievements_earned": 0,
        },
        None,
    )
    assert "Today: 100 steps" in reply
    assert "Workouts: none logged yet" in reply
    assert "/ 10,000" not in reply


@pytest.mark.asyncio
async def test_handle_steps_command_returns_none_for_non_command():
    result = await talk_handler.handle_steps_command("what's for dinner?", actor_user_id="sam")
    assert result is None


@pytest.mark.asyncio
async def test_handle_steps_command_self_success(monkeypatch):
    calls = []

    async def fake_fetch(path, params):
        calls.append((path, dict(params)))
        if path == "/activity/summary":
            return 200, {
                "user_id": "sam",
                "window": "week",
                "days": 7,
                "steps_today": 2500,
                "steps_total": 12000,
                "steps_average": 1714,
                "workout_count": 1,
                "workout_distance_miles": 1.2,
                "points": 10,
                "achievements_earned": 2,
            }
        if path == "/goals":
            return 200, {"goals": {"daily_steps": 8000}}
        return 404, {}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)

    reply = await talk_handler.handle_steps_command("steps", actor_user_id="sam")

    assert "Steps for Sam" in reply
    assert "2,500 / 8,000 steps" in reply
    assert ("/activity/summary", {"user_id": "sam", "window": "week", "viewer": "sam"}) in calls
    assert ("/goals", {"user_id": "sam", "viewer": "sam"}) in calls


@pytest.mark.asyncio
async def test_handle_steps_command_target_user(monkeypatch):
    async def fake_fetch(path, params):
        if path == "/activity/summary":
            assert params["user_id"] == "alex"
            assert params["viewer"] == "sam"
            return 200, {
                "user_id": "alex", "window": "week", "days": 7,
                "steps_today": 9000, "steps_total": 40000, "steps_average": 5714,
                "workout_count": 3, "workout_distance_miles": 5.0,
                "points": 30, "achievements_earned": 4,
            }
        if path == "/goals":
            return 200, {"goals": {"daily_steps": 10000}}
        return 404, {}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)

    reply = await talk_handler.handle_steps_command("steps @alex", actor_user_id="sam")
    assert "Steps for Alex" in reply
    assert "9,000 / 10,000 steps" in reply


@pytest.mark.asyncio
async def test_handle_steps_command_not_shared(monkeypatch):
    async def fake_fetch(path, params):
        if path == "/activity/summary":
            return 404, {"detail": "activity not shared"}
        return 404, {}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)

    reply = await talk_handler.handle_steps_command("steps alex", actor_user_id="sam")
    assert reply == "I can't show alex's steps because they haven't shared their activity with you."


@pytest.mark.asyncio
async def test_handle_steps_command_self_no_data(monkeypatch):
    async def fake_fetch(path, params):
        if path == "/activity/summary":
            return 404, {"detail": "activity not shared"}
        return 404, {}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)

    reply = await talk_handler.handle_steps_command("steps", actor_user_id="sam")
    assert reply == "I don't have any step data for you yet."


@pytest.mark.asyncio
async def test_handle_steps_command_geo_error(monkeypatch):
    async def fake_fetch(path, params):
        raise RuntimeError("boom")

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)

    reply = await talk_handler.handle_steps_command("steps", actor_user_id="sam")
    assert "couldn't reach the health data" in reply.lower()


@pytest.mark.asyncio
async def test_handle_steps_command_geo_non_200(monkeypatch):
    async def fake_fetch(path, params):
        if path == "/activity/summary":
            return 500, {"error": "nope"}
        return 404, {}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)

    reply = await talk_handler.handle_steps_command("steps", actor_user_id="sam")
    assert "couldn't load steps" in reply.lower()


@pytest.mark.asyncio
async def test_handle_steps_command_me_normalizes_to_actor(monkeypatch):
    async def fake_fetch(path, params):
        if path == "/activity/summary":
            assert params["user_id"] == "sam"
            assert params["viewer"] == "sam"
            return 200, {
                "user_id": "sam", "window": "week", "days": 7,
                "steps_today": 10, "steps_total": 10, "steps_average": 1,
                "workout_count": 0, "workout_distance_miles": 0.0,
                "points": 0, "achievements_earned": 0,
            }
        return 200, {"goals": {"daily_steps": 10000}}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)
    reply = await talk_handler.handle_steps_command("steps for me", actor_user_id="nextcloud.sam")
    assert "Steps for Sam" in reply


@pytest.mark.asyncio
async def test_run_jarvis_orchestration_fast_paths_steps(monkeypatch):
    posted = []
    history = []

    async def fake_fetch(path, params):
        if path == "/activity/summary":
            return 200, {
                "user_id": "sam", "window": "week", "days": 7,
                "steps_today": 3210, "steps_total": 15000, "steps_average": 2142,
                "workout_count": 0, "workout_distance_miles": 0.0,
                "points": 5, "achievements_earned": 1,
            }
        return 200, {"goals": {"daily_steps": 10000}}

    async def fake_post(provider, token, data):
        posted.append((token, data))
        return True, {"id": 99}, ""

    async def fake_update(token, role, content):
        history.append((token, role, content))

    class Ctx:
        def model_dump(self):
            return {"user": "sam", "is_admin": False}

    monkeypatch.setattr(talk_handler, "_fetch_geo_json", fake_fetch)
    monkeypatch.setattr(talk_handler, "resolve_personal_data_provider", lambda _ctx: object())
    monkeypatch.setattr(talk_handler, "_post_as_jarvis", fake_post)

    # Patch history update used inside run_jarvis_orchestration
    import sys
    import types
    fake_history = types.ModuleType("services.gateway.history")
    fake_history.get_room_history = lambda *a, **k: []
    fake_history.update_room_history = fake_update
    fake_orch = types.ModuleType("services.gateway.orchestrator")
    fake_orch.process_full_orchestration = lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM should not run"))
    fake_orch.strip_json_from_response = lambda x: x
    monkeypatch.setitem(sys.modules, "services.gateway.history", fake_history)
    monkeypatch.setitem(sys.modules, "services.gateway.orchestrator", fake_orch)

    await talk_handler.run_jarvis_orchestration("steps", "room1", Ctx(), reply_to=77)

    assert len(posted) == 1
    token, data = posted[0]
    assert token == "room1"
    assert data["replyTo"] == "77"
    assert "Steps for Sam" in data["message"]
    assert "3,210 / 10,000 steps" in data["message"]
    assert ("room1", "user", "steps") in history
    assert any(h[1] == "assistant" and "Steps for Sam" in h[2] for h in history)
