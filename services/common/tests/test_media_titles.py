""""Moon Garden Book 4" names the fourth of a series, and "The Hidden Door" names by subtitle.

The rules here are shared by every service that matches spoken titles (see media_titles.py):
this file covers the series position ("Book 4", "number four") and how a subtitle or a
series position counts next to an exact title. No household name or title is real.
"""
from __future__ import annotations

import pytest

from services.common.media_titles import MATCH_THRESHOLD, NEAR_EXACT, series_position_score, series_query, title_score


@pytest.mark.parametrize(("said", "expected"), [
    ("Moon Garden Book 4", ("moon garden", 4)),
    ("Moon Garden book four", ("moon garden", 4)),
    ("Moon Garden 4", ("moon garden", 4)),
    ("Moon Garden number four", ("moon garden", 4)),
    ("Moon Garden number 4", ("moon garden", 4)),
    ("Moon Garden no. 4", ("moon garden", 4)),
    ("the fourth Moon Garden book", ("moon garden", 4)),
    ("Moon Garden Three", ("moon garden", 3)),
    ("Moon Garden volume 2", ("moon garden", 2)),
    ("2 Moon Garden", ("moon garden", 2)),
])
def test_series_query_reads_the_name_and_the_position_said(said, expected):
    assert series_query(said) == expected


@pytest.mark.parametrize("said", [
    "Moon Garden",        # the whole series, not book 1
    "The Lost Key",       # a subtitle, no series in it
    "1984",               # a number is all there is
    "Book 4",             # no series named
    "Moon Garden Book",   # a number must be said
])
def test_series_query_sees_no_position_when_none_is_said(said):
    assert series_query(said) == ("", None)


def test_a_series_position_said_for_its_own_book_matches_just_under_an_exact_title():
    assert series_position_score("Moon Garden Book 4", "Moon Garden", 4) == NEAR_EXACT
    assert series_position_score("Moon Garden 4", "Moon Garden", 4) == NEAR_EXACT
    assert NEAR_EXACT < 1.0  # an item actually titled with the words still wins


@pytest.mark.parametrize(("said", "index"), [
    ("Moon Garden Book 4", 2),   # another book of the series
    ("Moon Garden 4", None),     # the position was lost
    ("Moon Garden", 4),          # no number said: the series, not one book
    ("The Lost Key", 4),         # no series named
    ("Harbor Lights Book 4", 4),  # a different series
])
def test_a_series_position_only_counts_when_the_book_and_the_number_are_its_own(said, index):
    assert series_position_score(said, "Moon Garden", index) == 0.0


def test_a_partly_said_series_name_still_counts_when_it_names_the_series():
    said = "Garden Book 4"
    assert MATCH_THRESHOLD <= series_position_score(said, "Moon Garden", 4) < NEAR_EXACT


def test_a_series_position_is_capped_like_the_kind_it_is_scored_for():
    assert series_position_score("Moon Garden Book 4", "Moon Garden", 4, cap=0.97) == round(0.97 * NEAR_EXACT, 4)


def test_the_title_rules_themselves_are_unchanged():
    assert title_score("1 Chronicle", "1 Chronicle (Unabridged)") == 1.0
    assert title_score("first chronicle", "1 Chronicle (Unabridged)") >= 0.98
    assert title_score("Moon Garden", "Moon Garden (Unabridged) | The Hidden Door") == NEAR_EXACT
    assert title_score("Moon Garden Book 4", "Moon Garden (Unabridged)") < MATCH_THRESHOLD


def test_series_query_embedded_position_with_subtitle():
    assert series_query("Moon Garden 4 The Hidden Door") == ("moon garden", 4)
    assert series_query("Dork Diaries 4 The Not-So-Graceful Ice Princess") == ("dork diaries", 4)
    assert series_position_score("Moon Garden 4 The Hidden Door", "Moon Garden", 4) == NEAR_EXACT
