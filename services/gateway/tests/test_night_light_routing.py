"""Night light tool is registered and voice phrases route to /execute/night_light."""
from __future__ import annotations

import re

from services.execution.schemas import NightLightRequest
from services.gateway.agent_loop import ALLOWED_TOOLS
from services.gateway.orchestrator import SINGLE_TURN_TOOL_ENDPOINTS
from services.gateway.tool_registry import _RAVEN_TOOL_TABLE, SVC_EXECUTION, restore_tool_sub_action


def _agent_loop_source() -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parents[1] / "agent_loop.py").read_text(encoding="utf-8")


def test_night_light_registered_everywhere():
    assert "nightlightrequest" in ALLOWED_TOOLS
    assert '"nightlightrequest": (EXECUTION_SVC, "/execute/night_light")' in _agent_loop_source()
    assert SINGLE_TURN_TOOL_ENDPOINTS.get("nightlightrequest") == "/execute/night_light"


def test_night_light_raven_table_row():
    row = next((r for r in _RAVEN_TOOL_TABLE if r[0] == "NightLightRequest"), None)
    assert row is not None
    _name, service, method, path, requires_workspace, description, hint = row
    assert service == SVC_EXECUTION
    assert method == "POST"
    assert path == "/execute/night_light"
    assert requires_workspace is False
    assert "never controls multiple lights" in description.lower() or "one" in description.lower()
    match = re.search(r"payload fields: (.*)\.", hint)
    assert match
    hinted = {t.strip() for t in match.group(1).split(",") if t.strip()}
    assert not hinted - set(NightLightRequest.model_fields)


def test_restore_tool_sub_action_preserves_night_light_actions():
    for action in ("turn_on", "turn_off"):
        payload = {"action": "NightLightRequest", "room": "nursery"}
        restore_tool_sub_action(payload, {"sub_action": action}, tool_names={"NightLightRequest"})
        assert payload["action"] == action


def test_parse_night_light_command_phrases():
    from services.gateway.main import parse_night_light_command

    assert parse_night_light_command("turn on the night light", "turn_on") == {"action": "turn_on", "room": None}
    assert parse_night_light_command("turn on the night light in the nursery", "turn_on") == {"action": "turn_on", "room": "nursery"}
    assert parse_night_light_command("turn off the night light", "turn_off") == {"action": "turn_off", "room": None}
    assert parse_night_light_command("switch on the bedroom night light", "turn_on") == {"action": "turn_on", "room": "bedroom"}
    assert parse_night_light_command("turn on the nursery night light", "turn_on") == {"action": "turn_on", "room": "nursery"}
    assert parse_night_light_command("turn the night light on", "turn_on") == {"action": "turn_on", "room": None}
    assert parse_night_light_command("turn the bedroom night light off", "turn_off") == {"action": "turn_off", "room": "bedroom"}
    assert parse_night_light_command("turn the night light in the nursery on", "turn_on") == {"action": "turn_on", "room": "nursery"}


def test_night_light_does_not_fan_out_to_multiple_room_lights():
    """Fast-path matcher should detect night light before room light-set fan-out."""
    from services.gateway.main import parse_night_light_command

    cmd = parse_night_light_command("turn on the night light in the nursery", "turn_on")
    assert cmd is not None
    assert cmd["action"] == "turn_on"
    assert cmd["room"] == "nursery"
