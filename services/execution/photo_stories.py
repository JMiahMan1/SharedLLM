"""Which stories the family's pictures tell today. Only dates and names go in, nothing is looked at.

A story is a handful of pictures worth a minute: this day in earlier years, this week some years
ago, Christmas through the years, last month, a year in review. It says nothing when there is
too little to show, and leaves out screenshots and all but one of a burst.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

#: One picture as the list has it, with the account it comes from: ``(item, source)``.
Pair = tuple[dict[str, Any], str]

LONGEST = 24
LONGEST_YEAR = 40
BURST_S = 60
WEEK_LEAST, MONTH_LEAST, YEAR_LEAST, DAY_LEAST = 4, 8, 20, 1
_NOT_A_MEMORY = re.compile(r"(?i)screen.?shot|screen.?rec|whatsapp.?sticker")


def _day(item: dict[str, Any]) -> date:
    return datetime.fromtimestamp(item["taken"], UTC).date()


def easter(year: int) -> date:
    """Western Easter Sunday (the anonymous Gregorian way)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def _thanksgiving(year: int) -> date:
    first = date(year, 11, 1)
    return first + timedelta(days=(3 - first.weekday()) % 7 + 21)


def _span(start: date, days: int) -> tuple[date, date]:
    return start, start + timedelta(days=days - 1)


#: Name and the days it covers in a year. Shown from a few days before until a week after.
HOLIDAYS: tuple[tuple[str, str, Callable[[int], tuple[date, date]]], ...] = (
    ("new-year", "New Year", lambda y: _span(date(y - 1, 12, 31), 2)),
    ("easter", "Easter", lambda y: _span(easter(y) - timedelta(days=2), 4)),
    ("mothers-day", "Mother's Day", lambda y: _span(_nth_sunday(y, 5, 2), 1)),
    ("fathers-day", "Father's Day", lambda y: _span(_nth_sunday(y, 6, 3), 1)),
    ("fourth-of-july", "The Fourth of July", lambda y: _span(date(y, 7, 4), 1)),
    ("thanksgiving", "Thanksgiving", lambda y: _span(_thanksgiving(y), 4)),
    ("christmas", "Christmas", lambda y: _span(date(y, 12, 24), 3)),
)
_BEFORE, _AFTER = timedelta(days=3), timedelta(days=7)


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def choose(pairs: Iterable[Pair], most: int, loved: Callable[[Pair], int] = lambda _pair: 0) -> list[Pair]:
    """The pictures to show, oldest first: one of each burst, the loved ones, and the rest spread evenly."""
    kept: list[Pair] = []
    for pair in sorted(pairs, key=lambda p: (p[0]["taken"], p[0]["id"])):
        if _NOT_A_MEMORY.search(pair[0]["name"]):
            continue
        if kept and pair[0]["taken"] - kept[-1][0]["taken"] <= BURST_S:
            if loved(pair) > loved(kept[-1]):
                kept[-1] = pair
            continue
        kept.append(pair)
    if len(kept) <= most:
        return kept
    first = sorted((i for i, pair in enumerate(kept) if loved(pair)), key=lambda i: -loved(kept[i]))[: most // 2]
    rest = [i for i in range(len(kept)) if i not in set(first)]
    free = most - len(first)
    even = [rest[i * len(rest) // free] for i in range(free)]
    return [kept[i] for i in sorted({*first, *even})]


def _years(pairs: list[Pair]) -> str:
    years = sorted({_day(item).year for item, _ in pairs}, reverse=True)
    if len(years) > 4:
        return f"{len(years)} years, {years[-1]} to {years[0]}"
    return ", ".join(map(str, years))


def _ago(years: int) -> str:
    return "1 year ago" if years == 1 else f"{years} years ago"


def stories(pairs: list[Pair], today: date, loved: Callable[[Pair], int] = lambda _pair: 0) -> list[dict[str, Any]]:
    """Today's stories, the most fitting first: ``id``, ``title``, ``subtitle`` and ``pictures``."""
    by_day: dict[date, list[Pair]] = defaultdict(list)
    for pair in pairs:
        by_day[_day(pair[0])].append(pair)
    out: list[dict[str, Any]] = []

    def add(key: str, title: str, subtitle: Callable[[list[Pair]], str] | str, found: list[Pair], least: int, most: int = LONGEST) -> bool:
        shown = choose(found, most, loved)
        if len(shown) < least:
            return False
        out.append({"id": key, "title": title, "subtitle": subtitle if isinstance(subtitle, str) else subtitle(shown), "pictures": shown})
        return True

    earlier = [d for d in by_day if d.year < today.year]
    add("day", "On this day", _years, [p for d in earlier if (d.month, d.day) == (today.month, today.day) for p in by_day[d]], DAY_LEAST)

    for key, name, days in HOLIDAYS:
        # New Year begins in the year before, so the next year's has to be looked at too.
        near = [y for y in (today.year, today.year + 1) if days(y)[0] - _BEFORE <= today <= days(y)[1] + _AFTER]
        if not near:
            continue
        found = []
        for year in {d.year + n for d in earlier for n in (0, 1)} - set(near):
            start, end = days(year)
            found += [p for n in range((end - start).days + 1) for p in by_day.get(start + timedelta(days=n), [])]
        if len({_day(item).year for item, _ in found}) > 1:
            add(f"holiday-{key}", f"{name} through the years", _years, found, DAY_LEAST, LONGEST_YEAR)

    weeks = 0
    for years in range(1, 60):
        try:
            middle = today.replace(year=today.year - years)
        except ValueError:  # February 29
            middle = today.replace(year=today.year - years, day=28)
        found = [p for n in range(-3, 4) for p in by_day.get(middle + timedelta(days=n), [])]
        weeks += add(f"week-{middle.year}", "This week", _ago(years), found, WEEK_LEAST)
        if weeks == 4:
            break

    last = today.replace(day=1) - timedelta(days=1)
    in_month = [p for d, there in by_day.items() if (d.year, d.month) == (last.year, last.month) for p in there]
    add(f"month-{last:%Y-%m}", last.strftime("%B"), str(last.year), in_month, MONTH_LEAST)

    # From mid December until the end of January it is the year just lived; otherwise another one every day.
    new = today.year if (today.month, today.day) >= (12, 10) else today.year - 1 if today.month == 1 else None
    full = sorted(y for y, n in _count_years(by_day).items() if n >= YEAR_LEAST and y < today.year and y != new)
    for year in ([new] if new else []) + ([full[today.toordinal() % len(full)]] if full else []):
        found = [p for d, there in by_day.items() if d.year == year for p in there]
        add(f"year-{year}", f"Our {year}", "The year in pictures", found, YEAR_LEAST if year != new else MONTH_LEAST, LONGEST_YEAR)
    return out


def _count_years(by_day: dict[date, list[Pair]]) -> dict[int, int]:
    counts: dict[int, int] = defaultdict(int)
    for day, there in by_day.items():
        counts[day.year] += len(there)
    return counts
