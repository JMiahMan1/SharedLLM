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
        "scripture_focus": "Psalm 92:1-2 - It is good to give thanks to the Lord, to sing praises to your name, O Most High; to declare your steadfast love in the morning, and your faithfulness by night.",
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
            "title": "Lent Begins - Ash Wednesday",
            "body": "Remember that you are dust, and to dust you shall return. A season of repentance and renewal begins.",
            "plan_id": "lent-46",
            "season": LiturgicalSeason.LENT,
        })
    elif d == easter_day:
        announcements.append({
            "key": "easter_sunday",
            "title": "Easter Sunday - He Is Risen!",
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


def palm_sunday(year: int) -> date:
    """Return Palm Sunday for a given year (Sunday before Easter)."""
    return easter_date(year) - timedelta(days=7)


def good_friday(year: int) -> date:
    """Return Good Friday for a given year (Friday before Easter)."""
    return easter_date(year) - timedelta(days=2)


def holy_saturday(year: int) -> date:
    """Return Holy Saturday for a given year (day before Easter)."""
    return easter_date(year) - timedelta(days=1)


def ascension_day(year: int) -> date:
    """Return Ascension Day (40th day of Easter, Thursday after Easter).

    Some traditions observe Ascension on the following Sunday; this returns
    the traditional Thursday observance (39 days after Easter Sunday).
    """
    return easter_date(year) + timedelta(days=39)


def trinity_sunday(year: int) -> date:
    """Return Trinity Sunday (Sunday after Pentecost)."""
    return easter_season_end(year) + timedelta(days=7)


def christ_the_king(year: int) -> date:
    """Return Christ the King Sunday (last Sunday before Advent)."""
    return advent_start(year) - timedelta(days=7)


def epiphany(year: int) -> date:
    """Return Epiphany (January 6)."""
    return date(year, 1, 6)


def ash_wednesday(year: int) -> date:
    """Alias for lent_start (Ash Wednesday)."""
    return lent_start(year)


def observances_for_year(year: int) -> list[dict[str, object]]:
    """Return major Western liturgical observances for a calendar year.

    Deterministic and stateless. Dates are computed from the liturgical
    calendar rules used elsewhere in this module.
    """
    easter = easter_date(year)
    advent = advent_start(year)
    lent = lent_start(year)
    pentecost = easter_season_end(year)
    items = [
        {
            "key": "epiphany",
            "name": "Epiphany",
            "date": epiphany(year).isoformat(),
            "season": LiturgicalSeason.CHRISTMAS,
            "description": "The manifestation of Christ to the nations; the visit of the Magi is remembered.",
        },
        {
            "key": "baptism_of_the_lord",
            "name": "Baptism of the Lord",
            "date": christmas_season_end(year - 1).isoformat(),
            "season": LiturgicalSeason.CHRISTMAS,
            "description": "The Baptism of the Lord concludes the Christmas season.",
        },
        {
            "key": "ash_wednesday",
            "name": "Ash Wednesday",
            "date": lent.isoformat(),
            "season": LiturgicalSeason.LENT,
            "description": "The beginning of Lent: repentance, prayer, and preparation for Easter.",
        },
        {
            "key": "palm_sunday",
            "name": "Palm Sunday",
            "date": palm_sunday(year).isoformat(),
            "season": LiturgicalSeason.LENT,
            "description": "The beginning of Holy Week, remembering Christ's entry into Jerusalem.",
        },
        {
            "key": "good_friday",
            "name": "Good Friday",
            "date": good_friday(year).isoformat(),
            "season": LiturgicalSeason.LENT,
            "description": "The commemoration of the crucifixion of Jesus Christ.",
        },
        {
            "key": "holy_saturday",
            "name": "Holy Saturday",
            "date": holy_saturday(year).isoformat(),
            "season": LiturgicalSeason.LENT,
            "description": "The day of waiting between the cross and the resurrection.",
        },
        {
            "key": "easter_sunday",
            "name": "Easter Sunday",
            "date": easter.isoformat(),
            "season": LiturgicalSeason.EASTER,
            "description": "The resurrection of Jesus Christ, the central feast of the Christian year.",
        },
        {
            "key": "ascension_day",
            "name": "Ascension Day",
            "date": ascension_day(year).isoformat(),
            "season": LiturgicalSeason.EASTER,
            "description": "The ascension of Christ, observed on the 40th day of Eastertide.",
        },
        {
            "key": "pentecost",
            "name": "Pentecost",
            "date": pentecost.isoformat(),
            "season": LiturgicalSeason.EASTER,
            "description": "The outpouring of the Holy Spirit and the birth of the church.",
        },
        {
            "key": "trinity_sunday",
            "name": "Trinity Sunday",
            "date": trinity_sunday(year).isoformat(),
            "season": LiturgicalSeason.ORDINARY_TIME,
            "description": "A Sunday devoted to the doctrine of the Holy Trinity.",
        },
        {
            "key": "christ_the_king",
            "name": "Christ the King",
            "date": christ_the_king(year).isoformat(),
            "season": LiturgicalSeason.ORDINARY_TIME,
            "description": "The final Sunday of the liturgical year, celebrating Christ's reign.",
        },
        {
            "key": "advent_begins",
            "name": "Advent Begins",
            "date": advent.isoformat(),
            "season": LiturgicalSeason.ADVENT,
            "description": "The first Sunday of Advent and the beginning of the liturgical year.",
        },
        {
            "key": "christmas_day",
            "name": "Christmas Day",
            "date": date(year, 12, 25).isoformat(),
            "season": LiturgicalSeason.CHRISTMAS,
            "description": "The Nativity of our Lord Jesus Christ.",
        },
    ]
    # Deduplicate by (key, date) while preserving stable order.
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, object]] = []
    for item in items:
        k = (str(item["key"]), str(item["date"]))
        if k in seen:
            continue
        seen.add(k)
        out.append(item)
    out.sort(key=lambda x: str(x["date"]))
    return out


def upcoming_observances(d: date, *, days: int = 30, limit: int = 10) -> list[dict[str, object]]:
    """Return upcoming liturgical observances within the next `days` days.

    Includes observances on `d` itself. Deterministic and stateless.
    """
    window_days = max(0, min(int(days), 366))
    max_items = max(0, min(int(limit), 50))
    if max_items == 0:
        return []
    end = d + timedelta(days=window_days)
    candidates: list[dict[str, object]] = []
    for year in (d.year - 1, d.year, d.year + 1):
        for item in observances_for_year(year):
            item_date = date.fromisoformat(str(item["date"]))
            if d <= item_date <= end:
                enriched = dict(item)
                enriched["days_until"] = (item_date - d).days
                candidates.append(enriched)
    candidates.sort(key=lambda x: (str(x["date"]), str(x["key"])))
    # Deduplicate by key+date
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, object]] = []
    for item in candidates:
        k = (str(item["key"]), str(item["date"]))
        if k in seen:
            continue
        seen.add(k)
        result.append(item)
        if len(result) >= max_items:
            break
    return result


def liturgical_calendar(d: date, *, days: int = 30, limit: int = 10) -> dict[str, object]:
    """Return a calendar-awareness bundle for the given date.

    Combines the current season with upcoming observances so clients can show
    "what's coming up" without storing any user state.
    """
    season = get_liturgical_season(d)
    return {
        "date": d.isoformat(),
        "season": season,
        "season_name": season.replace("_", " ").title(),
        "upcoming": upcoming_observances(d, days=days, limit=limit),
        "window_days": max(0, min(int(days), 366)),
    }
