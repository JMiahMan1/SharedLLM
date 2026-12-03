"""A fixed clock shared by the health tests and the code under test.

The service asks ``date.today()`` and ``datetime.now()`` for the current day,
so a test that logs a period "today" can fail when the real clock crosses
midnight between seeding the row and making the request: the service then sees
tomorrow, and an open ended period that started today no longer covers it.

The autouse ``frozen_clock`` fixture in ``conftest.py`` swaps the ``date`` and
``datetime`` names imported by every loaded health module (and every health
test module) for the subclasses below. ``today()`` always reports the same
fixed day, and ``now()`` reports that day at local noon plus a small tick per
call. The tick keeps successive calls ordered (a fast started and stopped in
one test must not share an instant) while the calendar day never moves.

The fixed day sits after every date the suite hardcodes, so those dates stay in
the past just as they were when the tests were written. It is anchored at local
noon so that ``date.today()`` and ``datetime.now().date()`` agree in every
timezone.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

REAL_DATE = date
REAL_DATETIME = datetime

_DAY = date(2026, 11, 15)
FROZEN_DAY = _DAY
FROZEN_TODAY = _DAY.isoformat()
_LOCAL_NOON = datetime(_DAY.year, _DAY.month, _DAY.day, 12, 0).astimezone()
_TICK = timedelta(seconds=1)
_ticks = 0


def reset() -> None:
    """Restart the tick so each test sees the same sequence."""
    global _ticks
    _ticks = 0


def _moment() -> datetime:
    global _ticks
    _ticks += 1
    return _LOCAL_NOON + _TICK * _ticks


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:
        return FROZEN_DAY


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None) -> datetime:
        moment = _moment()
        if tz is None:
            return moment.replace(tzinfo=None)
        return moment.astimezone(tz)

    @classmethod
    def utcnow(cls) -> datetime:
        return _moment().astimezone(UTC).replace(tzinfo=None)


def freeze_module(module, monkeypatch) -> None:
    """Point a module's imported ``date`` and ``datetime`` at the frozen ones."""
    if getattr(module, "date", None) is REAL_DATE:
        monkeypatch.setattr(module, "date", FrozenDate)
    if getattr(module, "datetime", None) is REAL_DATETIME:
        monkeypatch.setattr(module, "datetime", FrozenDateTime)
