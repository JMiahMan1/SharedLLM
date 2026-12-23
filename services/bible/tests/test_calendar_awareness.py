"""Tests for liturgical calendar awareness (upcoming observances)."""
from __future__ import annotations

from datetime import date

from services.bible import calendar


def test_observances_for_year_contains_major_days():
    items = calendar.observances_for_year(2025)
    by_key = {item["key"]: item for item in items}
    assert by_key["ash_wednesday"]["date"] == "2025-03-05"
    assert by_key["palm_sunday"]["date"] == "2025-04-13"
    assert by_key["good_friday"]["date"] == "2025-04-18"
    assert by_key["easter_sunday"]["date"] == "2025-04-20"
    assert by_key["ascension_day"]["date"] == "2025-05-29"
    assert by_key["pentecost"]["date"] == "2025-06-08"
    assert by_key["advent_begins"]["date"] == "2025-11-30"
    assert by_key["christmas_day"]["date"] == "2025-12-25"
    assert by_key["epiphany"]["date"] == "2025-01-06"


def test_observances_for_year_baptism_of_lord_is_in_calendar_year():
    # Christmas season that began in 2024 ends in 2025 on Baptism of the Lord.
    items = calendar.observances_for_year(2025)
    by_key = {item["key"]: item for item in items}
    assert by_key["baptism_of_the_lord"]["date"] == "2025-01-12"


def test_observances_are_sorted_and_deterministic():
    a = calendar.observances_for_year(2026)
    b = calendar.observances_for_year(2026)
    assert a == b
    dates = [item["date"] for item in a]
    assert dates == sorted(dates)


def test_upcoming_observances_window_and_limit():
    # From 2025-03-01, next major observance is Ash Wednesday 2025-03-05.
    upcoming = calendar.upcoming_observances(date(2025, 3, 1), days=30, limit=5)
    assert upcoming
    assert upcoming[0]["key"] == "ash_wednesday"
    assert upcoming[0]["date"] == "2025-03-05"
    assert upcoming[0]["days_until"] == 4
    assert len(upcoming) <= 5
    # all within window
    for item in upcoming:
        assert 0 <= int(item["days_until"]) <= 30


def test_upcoming_observances_includes_day_itself():
    upcoming = calendar.upcoming_observances(date(2025, 12, 25), days=0, limit=10)
    keys = [item["key"] for item in upcoming]
    assert "christmas_day" in keys
    xmas = next(i for i in upcoming if i["key"] == "christmas_day")
    assert xmas["days_until"] == 0


def test_upcoming_observances_respects_limit():
    upcoming = calendar.upcoming_observances(date(2025, 1, 1), days=365, limit=3)
    assert len(upcoming) == 3


def test_liturgical_calendar_bundle():
    bundle = calendar.liturgical_calendar(date(2025, 3, 1), days=60, limit=5)
    assert bundle["date"] == "2025-03-01"
    # 2025-03-01 is before Ash Wednesday 2025-03-05, so ordinary_time
    assert bundle["season"] == "ordinary_time"
    assert bundle["season_name"] == "Ordinary Time"
    assert bundle["window_days"] == 60
    assert isinstance(bundle["upcoming"], list)
    assert len(bundle["upcoming"]) <= 5
    assert bundle["upcoming"][0]["key"] == "ash_wednesday"
