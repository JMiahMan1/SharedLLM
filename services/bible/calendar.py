# services/bible/calendar.py
"""Liturgical calendar calculations for seasonal rhythms.

Deterministic calendar hooks: the same date always yields the same season
and plan, on every device, with no stored state to migrate or re-seed.
"""
from __future__ import annotations

from datetime import date, timedelta


def easter_date(year: int) -> date:
    """Calculate Easter Sunday for a given year using the Anonymous Gregorian algorithm.

    This is the standard computus algorithm used by Western churches.
    Valid for years 1583 onward (Gregorian calendar).
    """
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l_val = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_val) // 451
    month = (h + l_val - 7 * m + 114) // 31
    day = ((h + l_val - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def advent_start(year: int) -> date:
    """Return the date Advent begins for a given year.

    Advent starts on the 4th Sunday before Christmas (December 25).
    This is the Sunday between November 27 and December 3 inclusive.
    """
    christmas = date(year, 12, 25)
    # Find the Sunday on or before Dec 25, then go back 3 more Sundays (21 days)
    # Christmas day of week: 0=Monday, 6=Sunday
    days_back_to_sunday = (christmas.weekday() + 1) % 7  # days to go back to get to Sunday
    last_sunday_before_christmas = christmas - timedelta(days=days_back_to_sunday)
    # Advent starts 3 Sundays before that (21 days)
    return last_sunday_before_christmas - timedelta(days=21)


def lent_start(year: int) -> date:
    """Return the date Lent begins (Ash Wednesday) for a given year.

    Ash Wednesday is 46 days before Easter Sunday (40 days of fasting + 6 Sundays).
    """
    easter = easter_date(year)
    return easter - timedelta(days=46)


def christmas_season_end(christmas_year: int) -> date:
    """Return the date the Christmas season ends (Baptism of the Lord).

    In the Roman calendar, the Christmas season ends on the Sunday after
    Epiphany (Jan 6), which is the Baptism of the Lord. If Epiphany falls
    on Jan 7 or 8, the Baptism is the following Monday.
    Simplified: the Sunday after Jan 6 of the *following* year.
    """
    epiphany = date(christmas_year + 1, 1, 6)
    days_to_sunday = (6 - epiphany.weekday()) % 7
    if days_to_sunday == 0:
        days_to_sunday = 7  # next Sunday if Epiphany is Sunday
    return epiphany + timedelta(days=days_to_sunday)


def easter_season_end(year: int) -> date:
    """Return the date the Easter season ends (Pentecost).

    Pentecost is 50 days after Easter Sunday (inclusive counting = 49 days after).
    """
    easter = easter_date(year)
    return easter + timedelta(days=49)


class LiturgicalSeason:
    """Liturgical season identifiers."""
    ADVENT = "advent"
    CHRISTMAS = "christmas"
    LENT = "lent"
    EASTER = "easter"
    ORDINARY_TIME = "ordinary_time"


def _liturgical_year(d: date) -> int:
    """Return the liturgical year for a given date.

    The liturgical year begins on the first Sunday of Advent (the 4th Sunday
    before Christmas). For dates before Advent begins in a calendar year,
    the liturgical year is the previous calendar year.
    """
    advent_this_year = advent_start(d.year)
    if d >= advent_this_year:
        return d.year
    return d.year - 1


def get_liturgical_season(d: date) -> str:
    """Return the liturgical season for a given date.

    Seasons (Western/Roman calendar):
    - Advent: 4th Sunday before Christmas through Dec 24
    - Christmas: Dec 25 through Baptism of the Lord (Sunday after Jan 6)
    - Lent: Ash Wednesday through Holy Saturday
    - Easter: Easter Sunday through Pentecost (50 days)
    - Ordinary Time: everything else (two periods: after Baptism to Lent, after Pentecost to Advent)
    """
    lyear = _liturgical_year(d)
    advent_begins = advent_start(lyear)
    christmas_begins = date(lyear, 12, 25)
    christmas_ends = christmas_season_end(lyear)
    lent_begins = lent_start(lyear + 1)  # Lent is in the spring of the following calendar year
    easter_begins = easter_date(lyear + 1)
    easter_ends = easter_season_end(lyear + 1)

    if advent_begins <= d < christmas_begins:
        return LiturgicalSeason.ADVENT
    if christmas_begins <= d <= christmas_ends:
        return LiturgicalSeason.CHRISTMAS
    if lent_begins <= d < easter_begins:
        return LiturgicalSeason.LENT
    if easter_begins <= d <= easter_ends:
        return LiturgicalSeason.EASTER
    return LiturgicalSeason.ORDINARY_TIME


def is_lords_day(d: date) -> bool:
    """Return True if the date is a Sunday (the Lord's Day)."""
    return d.weekday() == 6  # Monday=0, Sunday=6


def seasonal_plan_for_date(d: date) -> str | None:
    """Return the seasonal reading plan ID for a given date, if in a season.

    Returns:
    - "advent-28" during Advent (28 days)
    - "lent-46" during Lent (46 days, Ash Wednesday to Holy Saturday)
    - None during Christmas, Easter, or Ordinary Time (those use regular plans)
    """
    season = get_liturgical_season(d)
    if season == LiturgicalSeason.ADVENT:
        return "advent-28"
    if season == LiturgicalSeason.LENT:
        return "lent-46"
    return None


def days_into_season(d: date) -> int | None:
    """Return the 1-based day number within the current season, or None if not in a seasonal plan period."""
    season = get_liturgical_season(d)
    if season == LiturgicalSeason.ADVENT:
        start = advent_start(d.year)
        return (d - start).days + 1
    if season == LiturgicalSeason.LENT:
        start = lent_start(d.year)
        return (d - start).days + 1
    return None


def lords_day_quiet_hours_suggestion(d: date) -> dict | None:
    """Return a quiet-hours suggestion for the Lord's Day (Sunday).

    Returns a dict with suggestion details, or None if not a Sunday.
    """
    if not is_lords_day(d):
        return None
    return {
        "day": d.isoformat(),
        "title": "Lord's Day Quiet Hours",
        "suggestion": "Consider setting aside 10:00-12:00 and 18:00-20:00 for worship, rest, and family.",
        "quiet_windows": [
            {"start": "10:00", "end": "12:00", "label": "Morning Worship"},
            {"start": "18:00", "end": "20:00", "label": "Evening Rest"},
        ],
        "scripture_focus": "Psalm 92:1-2 — It is good to give thanks to the Lord, to sing praises to your name, O Most High; to declare your steadfast love in the morning, and your faithfulness by night.",
    }


def seasonal_announcement_for_date(d: date) -> dict | None:
    """Return a seasonal announcement if today marks a liturgical transition.

    Checks for:
    - First day of Advent
    - Christmas Day
    - First day of Lent (Ash Wednesday)
    - Easter Sunday
    - Pentecost
    - First Sunday of Ordinary Time after Christmas/Easter
    """
    year = d.year
    advent_begins = advent_start(year)
    christmas_day = date(year, 12, 25)
    lent_begins = lent_start(year)
    easter_day = easter_date(year)
    pentecost = easter_season_end(year)
    christmas_ends = christmas_season_end(year)
    easter_ends = easter_season_end(year)
    next_advent_begins = advent_start(year + 1)

    announcements = []

    if d == advent_begins:
        announcements.append({
            "key": "advent_begins",
            "title": "Advent Begins",
            "body": "Today marks the first Sunday of Advent. A season of waiting and preparation for the coming of Christ.",
            "plan_id": "advent-28",
            "season": LiturgicalSeason.ADVENT,
        })
    elif d == christmas_day:
        announcements.append({
            "key": "christmas_day",
            "title": "Christmas Day",
            "body": "For unto us a child is born. The Word became flesh and dwelt among us.",
            "season": LiturgicalSeason.CHRISTMAS,
        })
    elif d == lent_begins:
        announcements.append({
            "key": "lent_begins",
            "title": "Lent Begins — Ash Wednesday",
            "body": "Remember that you are dust, and to dust you shall return. A season of repentance and renewal begins.",
            "plan_id": "lent-46",
            "season": LiturgicalSeason.LENT,
        })
    elif d == easter_day:
        announcements.append({
            "key": "easter_sunday",
            "title": "Easter Sunday — He Is Risen!",
            "body": "Christ is risen! He is risen indeed. The fifty days of Eastertide begin today.",
            "season": LiturgicalSeason.EASTER,
        })
    elif d == pentecost:
        announcements.append({
            "key": "pentecost",
            "title": "Pentecost",
            "body": "The Holy Spirit poured out on the church. The Easter season concludes today.",
            "season": LiturgicalSeason.EASTER,
        })
    elif d == christmas_ends:
        announcements.append({
            "key": "christmas_ends",
            "title": "Christmas Season Ends",
            "body": "The Baptism of the Lord concludes the Christmas season. Ordinary Time begins tomorrow.",
            "season": LiturgicalSeason.ORDINARY_TIME,
        })
    elif d == easter_ends + timedelta(days=1):
        announcements.append({
            "key": "ordinary_time_after_easter",
            "title": "Ordinary Time Resumes",
            "body": "Pentecost has concluded. We enter the long season of Ordinary Time, growing in discipleship.",
            "season": LiturgicalSeason.ORDINARY_TIME,
        })
    elif d == next_advent_begins - timedelta(days=1):
        announcements.append({
            "key": "ordinary_time_ends",
            "title": "Ordinary Time Ends",
            "body": "The final week of Ordinary Time. Advent begins tomorrow.",
            "season": LiturgicalSeason.ORDINARY_TIME,
        })

    return announcements[0] if announcements else None
