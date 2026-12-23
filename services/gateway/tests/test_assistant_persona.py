"""The household persona prompt rides at the END of the assistant's system message.

At the top of a ~20K-character system message the model followed the tool guide and
ignored the character, so the persona is appended last. It must be the same text for
every question (the model server keeps that prefix warm) and only the assistant path
gets it.

Reading level (vocabulary/sentence complexity) is appended alongside the persona when
a parent has explicitly set it for a child/teen, or when a grown member sets their own.
"""
from __future__ import annotations

import logging

import pytest

from services.gateway import orchestrator

PERSONA = "# Jarvis: Who You Are\nA cheerful dad-like character."
CHILD_PERSONA = "# Noah's Ark: Who You Are\nA gentle animal-loving character."
TEEN_PERSONA = "# David's Slingshot: Who You Are\nA brave young hero character."

CHILD_READING = "Use simple words and short sentences. Keep explanations brief and concrete."
TEEN_READING = "Use clear, accessible language. Favor shorter sentences and everyday vocabulary."
ADULT_READING = "Use full adult vocabulary and sentence complexity."


def _creds(role: str = "adult", is_minor: bool = False, persona: str | None = None, reading_level: str | None = None):
    return orchestrator.ResolvedCredentials(user="tester", family_role=role, is_minor=is_minor, persona=persona, reading_level=reading_level)


@pytest.fixture
def captured(monkeypatch):
    systems: list[str] = []
    users: list[str] = []

    async def _call_ollama(payload, **kwargs):
        systems.append(payload["messages"][0]["content"])
        users.append(payload["messages"][-1]["content"])
        return {"message": {"content": "Blue, like the sky."}}

    prompts = {
        "single_turn_tool_guide": "## Available Tools\n",
        "assistant_persona": PERSONA,
        "persona_noahs-ark": CHILD_PERSONA,
        "persona_davids-slingshot": TEEN_PERSONA,
    }

    def _load(name):
        if name not in prompts:
            raise ValueError(f"Prompt not found in settings DB: {name}")
        return prompts[name]

    monkeypatch.setattr(orchestrator, "call_ollama", _call_ollama)
    monkeypatch.setattr(orchestrator, "load_prompt_sync", _load)
    monkeypatch.setattr(orchestrator, "knowledge_map_for", lambda *a, **k: "KNOWLEDGE MAP")
    monkeypatch.setattr(orchestrator, "_PERSONA_WARNED", False)
    return systems, prompts, users


async def _ask(question: str, persona: bool, model: str = "test-model", creds=None) -> str:
    return await orchestrator._single_turn_inference(
        query=question, model=model, system_prompt="You are the voice assistant.",
        rag_context="", history=[], creds=creds or _creds(), persona=persona,
    )


async def test_the_persona_is_the_last_thing_in_the_system_message(captured):
    systems, _, _ = captured
    await _ask("What is your favorite color?", persona=True)
    assert systems[0].rstrip().endswith(PERSONA)
    assert systems[0].index("KNOWLEDGE MAP") < systems[0].index(PERSONA)


async def test_the_system_message_is_the_same_for_every_question(captured):
    systems, _, _ = captured
    await _ask("What is your favorite color?", persona=True)
    await _ask("Who wrote Romans?", persona=True)
    assert systems[0] == systems[1]


async def test_other_prompts_do_not_get_the_persona(captured):
    systems, _, _ = captured
    await _ask("Fix this function", persona=False)
    assert PERSONA not in systems[0]


async def test_a_missing_persona_setting_warns_once_and_still_answers(captured, caplog):
    systems, prompts, _ = captured
    del prompts["assistant_persona"]
    with caplog.at_level(logging.WARNING):
        assert await _ask("Hello", persona=True) == "Blue, like the sky."
        await _ask("Hello again", persona=True)
    warnings = [r for r in caplog.records if "assistant_persona" in r.getMessage()]
    assert len(warnings) == 1
    assert PERSONA not in systems[0]


async def test_active_model_is_in_user_context_not_system_message(captured):
    systems, _, users = captured
    await _ask("What model are you running?", persona=True, model="ternary-bonsai-2.5-27b:pq2_0-mtp")
    assert "Active LLM Model: ternary-bonsai-2.5-27b:pq2_0-mtp" in users[0]
    assert "ternary-bonsai-2.5-27b:pq2_0-mtp" not in systems[0]


async def test_minor_without_parent_set_persona_gets_household_default(captured):
    """Minors without a parent-set persona use the household default (never auto-assigned)."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(role="child", is_minor=True))
    assert systems[0].rstrip().endswith(PERSONA)
    await _ask("Hello", persona=True, creds=_creds(role="teen", is_minor=True))
    assert systems[1].rstrip().endswith(PERSONA)


async def test_adult_without_persona_gets_household_default(captured):
    """An adult with no persona set gets the household default persona."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(role="adult_child", is_minor=False))
    assert systems[0].rstrip().endswith(PERSONA)


async def test_unknown_explicit_persona_falls_back_to_household_default(captured):
    """An explicit persona whose prompt file is missing falls back to the household default."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(role="child", is_minor=True, persona="jonahs-whale"))
    assert systems[0].rstrip().endswith(PERSONA)


async def test_parent_set_explicit_persona_is_loaded(captured):
    """An explicit parent-selected persona is loaded for the user."""
    systems, prompts, _ = captured
    prompts["persona_jonahs-whale"] = "# Jonah's Whale: Who You Are\nA big fish character."
    await _ask("Hello", persona=True, creds=_creds(role="child", is_minor=True, persona="jonahs-whale"))
    assert "Jonah's Whale" in systems[0]


# --- Reading Level Tests ---


async def test_reading_level_child_adds_instruction(captured):
    """When reading_level='child', the child vocabulary instruction is appended."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(reading_level="child"))
    assert systems[0].rstrip().endswith(CHILD_READING)


async def test_reading_level_teen_adds_instruction(captured):
    """When reading_level='teen', the teen vocabulary instruction is appended."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(reading_level="teen"))
    assert systems[0].rstrip().endswith(TEEN_READING)


async def test_reading_level_adult_adds_instruction(captured):
    """When reading_level='adult', the adult vocabulary instruction is appended."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(reading_level="adult"))
    assert systems[0].rstrip().endswith(ADULT_READING)


async def test_reading_level_unset_adds_no_instruction(captured):
    """When reading_level is None (unset), no instruction is added."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(reading_level=None))
    # Should end with the household persona, not a reading level instruction
    assert systems[0].rstrip().endswith(PERSONA)
    assert CHILD_READING not in systems[0]
    assert TEEN_READING not in systems[0]
    assert ADULT_READING not in systems[0]


async def test_reading_level_cleared_adds_no_instruction(captured):
    """When reading_level is explicitly cleared (None), no instruction is added."""
    systems, _, _ = captured
    await _ask("Hello", persona=True, creds=_creds(reading_level=None))
    assert systems[0].rstrip().endswith(PERSONA)


async def test_reading_level_and_persona_both_present(captured):
    """When both persona and reading_level are set, both are appended (persona first, then reading level)."""
    systems, prompts, _ = captured
    prompts["persona_noahs-ark"] = CHILD_PERSONA
    await _ask("Hello", persona=True, creds=_creds(persona="noahs-ark", reading_level="child"))
    # Persona comes first, then reading level
    assert systems[0].index(CHILD_PERSONA) < systems[0].index(CHILD_READING)
    assert systems[0].rstrip().endswith(CHILD_READING)


async def test_reading_level_not_added_when_persona_false(captured):
    """Reading level instruction is only added when persona=True (assistant path)."""
    systems, _, _ = captured
    await _ask("Fix this function", persona=False, creds=_creds(reading_level="child"))
    assert CHILD_READING not in systems[0]
    assert TEEN_READING not in systems[0]
    assert ADULT_READING not in systems[0]
