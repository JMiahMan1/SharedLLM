"""Hung-inference cancel/retry wiring (Raven harness)."""
from __future__ import annotations

import inspect

from services.gateway import agent_loop
from services.gateway.config import RAVEN_HUNG_INFERENCE_TIMEOUT_S, RAVEN_HUNG_THRESHOLD


def test_hung_inference_timeout_config_defaults_to_hung_threshold():
    # Default is aligned to the hung threshold; env can override.
    assert RAVEN_HUNG_INFERENCE_TIMEOUT_S == RAVEN_HUNG_THRESHOLD
    assert RAVEN_HUNG_INFERENCE_TIMEOUT_S > 0


def test_agent_loop_wraps_inference_with_timeout_and_retries():
    src = inspect.getsource(agent_loop.AgentLoop)
    assert "asyncio.wait_for(" in src
    assert "timeout=RAVEN_HUNG_INFERENCE_TIMEOUT_S" in src
    assert "Inference hung" in src
    # Timeout is handled as a retriable failure (not a kill).
    assert "except TimeoutError as e:" in src


def test_agent_loop_persists_waypoints_in_checkpoint():
    src = inspect.getsource(agent_loop.AgentLoop)
    assert '"waypoints": waypoints_to_checkpoint(mission_waypoints)' in src
    assert 'mission_waypoints = waypoints_from_checkpoint(cp.get("waypoints"))' in src
    assert "def _create_mission_waypoint(" in src
    assert "def _rollback_mission_waypoint(" in src
