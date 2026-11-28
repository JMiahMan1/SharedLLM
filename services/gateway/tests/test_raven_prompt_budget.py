"""The static Raven prompt must leave most of the context window for the mission.

The protocol + knowledge map are prepended to every iteration of a mission, so they
are pure overhead: they must stay small, and no tool may be documented with fields
in both places. Both profiles are built here offline (no gateway, no network).
"""
from __future__ import annotations

import pathlib
import re

from services.gateway.agent_loop import _estimate_tokens
from services.gateway.knowledge_map import knowledge_map_for
from services.gateway.main import is_report_only_mission, protocol_for_mission

PROMPT = (pathlib.Path(__file__).resolve().parents[3] / "prompts" / "raven_autonomous_protocol.md").read_text(
    encoding="utf-8"
)
REPORT_ONLY_LIMIT = 4_500
CODE_LIMIT = 6_500


def _static_prompt(mission: str) -> tuple[str, str]:
    protocol = protocol_for_mission(PROMPT, mission)
    guide = protocol
    return protocol, knowledge_map_for("raven", is_admin=False, guide=guide)


def _count(protocol: str, knowledge_map: str) -> int:
    return _estimate_tokens(f"{protocol}\n\n{knowledge_map}")


def _documented(protocol: str) -> list[str]:
    """Tools the protocol documents with a field list (``- `NameRequest(fields)``)."""
    return re.findall(r"(?m)^- `?([A-Za-z]+Request)\(", protocol)


def test_report_only_static_prompt_fits_budget():
    protocol, knowledge_map = _static_prompt("Research task: write a report on GPU prices, report only.")
    total = _count(protocol, knowledge_map)
    assert total <= REPORT_ONLY_LIMIT, f"report-only static prompt is {total} tokens"
    assert "## Code missions" not in protocol


def test_code_mission_static_prompt_fits_budget():
    protocol, knowledge_map = _static_prompt("Build a Python game and push it to a new repo.")
    total = _count(protocol, knowledge_map)
    assert total <= CODE_LIMIT, f"code-mission static prompt is {total} tokens"
    assert "## Code missions" in protocol


def test_the_knowledge_map_never_redocuments_a_protocol_tool():
    protocol = protocol_for_mission(PROMPT, "Build a Python game and push it to a new repo.")
    knowledge_map = knowledge_map_for("raven", is_admin=False, guide=protocol)
    names = _documented(protocol)
    assert len(names) >= 40, "the compact schema should document the mission tools"
    for name in names:
        assert not re.search(rf"(?m)^- {re.escape(name)}:", knowledge_map), (
            f"{name} is documented in the protocol and described again in the knowledge map"
        )


def test_report_only_detection_is_conservative():
    assert is_report_only_mission("Research task: compare three GPUs")
    assert is_report_only_mission("Write a report on the history of chess, no code changes")
    assert is_report_only_mission("This is a report-only mission")
    # Anything unrecognized keeps the code section: a missing tool section is worse
    # than a few extra tokens.
    assert not is_report_only_mission("Build a Python game and push it")
    assert not is_report_only_mission("Inspect the workspace and fix the tests")
