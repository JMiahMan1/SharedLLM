"""Gateway vacuum voice fast-path: floor phrases and multi-floor detection."""
from __future__ import annotations

import pytest

from services.gateway.orchestrator import _floor_phrases, _vacuum_voice_fast_path


@pytest.mark.parametrize("query,expected", [
    ("vacuum the whole downstairs", ["downstairs"]),
    ("vacuum entire upstairs", ["upstairs"]),
    ("vacuum all of downstairs", ["downstairs"]),
    ("vacuum upstairs floor", ["upstairs"]),
    ("vacuum downstairs floor", ["downstairs"]),
    ("vacuum first floor", ["downstairs"]),
    ("vacuum 1st floor", ["downstairs"]),
    ("vacuum ground floor", ["downstairs"]),
    ("vacuum main floor", ["downstairs"]),
    ("vacuum second floor", ["upstairs"]),
    ("vacuum 2nd floor", ["upstairs"]),
    ("vacuum basement", ["basement"]),
    ("vacuum downstairs", ["downstairs"]),
    ("vacuum upstairs", ["upstairs"]),
])
def test_floor_phrases(query, expected):
    assert _floor_phrases(query) == expected


def test_floor_phrases_multi_floor_order():
    assert _floor_phrases("vacuum upstairs and downstairs") == ["upstairs", "downstairs"]
    assert _floor_phrases("vacuum downstairs and upstairs") == ["downstairs", "upstairs"]
    assert _floor_phrases("vacuum the whole basement and upstairs") == ["basement", "upstairs"]


def test_floor_phrases_none_when_no_floor():
    assert _floor_phrases("vacuum the kitchen") == []
    assert _floor_phrases("vacuum in here") == []
    assert _floor_phrases("pause the vacuum") == []


@pytest.mark.parametrize("query,expected_rooms", [
    ("vacuum the whole downstairs", ["downstairs"]),
    ("vacuum entire upstairs", ["upstairs"]),
    ("vacuum first floor", ["downstairs"]),
    ("vacuum second floor", ["upstairs"]),
    ("vacuum basement", ["basement"]),
    ("vacuum upstairs and downstairs", ["upstairs", "downstairs"]),
    ("vacuum the second floor", ["upstairs"]),
])
def test_vacuum_voice_fast_path_floors(query, expected_rooms):
    match = _vacuum_voice_fast_path(query)
    assert match is not None, query
    assert match["action"] == "clean_room"
    assert match["rooms"] == expected_rooms
    assert match["here"] is False
    assert match["exclude_occupied"] is False


def test_vacuum_voice_fast_path_floor_with_exclude_occupied():
    match = _vacuum_voice_fast_path("vacuum the whole downstairs except occupied")
    assert match is not None
    assert match["rooms"] == ["downstairs"]
    assert match["exclude_occupied"] is True


def test_vacuum_voice_fast_path_still_matches_rooms():
    match = _vacuum_voice_fast_path("vacuum the kitchen")
    assert match is not None
    assert match["action"] == "clean_room"
    assert match["rooms"] == ["kitchen"]


def test_vacuum_voice_fast_path_non_vacuum_returns_none():
    assert _vacuum_voice_fast_path("turn on the lights") is None
    assert _vacuum_voice_fast_path("clean the kitchen") is None
