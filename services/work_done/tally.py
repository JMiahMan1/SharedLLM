# Work done tally: tracks features finished and work by hour, day, and week.

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

log = logging.getLogger("work_done.tally")

GIT_LOG_FORMAT = "%H|%an|%ad|%s"
"""Git log format: hash|author|datetime|subject"""


@dataclass
class WorkEntry:
    """A single work entry recorded in the tally."""
    feature: str
    description: str
    started_at: datetime
    finished_at: datetime | None = None
    minutes: float | None = None
    commits: int = 0
    lines_changed: int = 0
    model: str | None = None
    sent_back: bool = False
    notes: str = ""

    @property
    def duration_minutes(self) -> float | None:
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds() / 60.0
        return self.minutes

    def to_dict(self) -> dict[str, Any]:
        return {
            "feature": self.feature,
            "description": self.description,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "minutes": self.minutes,
            "duration_minutes": self.duration_minutes,
            "commits": self.commits,
            "lines_changed": self.lines_changed,
            "model": self.model,
            "sent_back": self.sent_back,
            "notes": self.notes,
        }


class DailySummary:
    """Summary of work done on a single day."""

    def __init__(self, date: str, entries: list[WorkEntry], total_minutes: float | None = None,
                 total_commits: int | None = None, total_lines: int | None = None, features_finished: int | None = None):
        self.date = date
        self.entries = entries
        self.total_minutes = total_minutes if total_minutes is not None else sum(
            (e.duration_minutes or 0) for e in entries
        ) if entries else 0.0
        self.total_commits = total_commits if total_commits is not None else sum(e.commits for e in entries)
        self.total_lines = total_lines if total_lines is not None else sum(e.lines_changed for e in entries)
        self.features_finished = features_finished if features_finished is not None else sum(1 for e in entries if e.finished_at is not None)

    @property
    def average_minutes_per_feature(self) -> float:
        if self.features_finished == 0:
            return 0.0
        return self.total_minutes / self.features_finished

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "total_minutes": round(self.total_minutes, 2),
            "total_commits": self.total_commits,
            "total_lines": self.total_lines,
            "features_finished": self.features_finished,
            "average_minutes_per_feature": round(self.average_minutes_per_feature, 2),
            "entry_count": len(self.entries),
        }


class WeeklySummary:
    """Summary of work done in a week (Monday-Sunday)."""

    def __init__(self, week_start: str, entries: list[WorkEntry],
                 total_minutes: float | None = None, total_commits: int | None = None,
                 total_lines: int | None = None, features_finished: int | None = None,
                 models_used: set | None = None):
        self.week_start = week_start
        self.entries = entries
        self.total_minutes = total_minutes if total_minutes is not None else sum(
            (e.duration_minutes or 0) for e in entries
        )
        self.total_commits = total_commits if total_commits is not None else sum(e.commits for e in entries)
        self.total_lines = total_lines if total_lines is not None else sum(e.lines_changed for e in entries)
        self.features_finished = features_finished if features_finished is not None else sum(1 for e in entries if e.finished_at is not None)
        self.models_used = models_used if models_used is not None else {
            e.model for e in entries if e.model is not None
        }

    def _monday_of_week(self, dt: datetime) -> str:
        """Get the Monday date string for a given datetime."""
        days_since_monday = (dt.weekday() - 0) % 7  # 0 = Monday
        monday = dt - timedelta(days=days_since_monday)
        return monday.strftime("%Y-%m-%d")

    @property
    def average_minutes_per_feature(self) -> float:
        if self.features_finished == 0:
            return 0.0
        return self.total_minutes / self.features_finished

    def to_dict(self) -> dict[str, Any]:
        return {
            "week_start": self.week_start,
            "total_minutes": round(self.total_minutes, 2),
            "total_commits": self.total_commits,
            "total_lines": self.total_lines,
            "features_finished": self.features_finished,
            "average_minutes_per_feature": round(self.average_minutes_per_feature, 2),
            "entry_count": len(self.entries),
            "models_used": sorted(self.models_used),
        }


class Tally:
    """Main tally class that accumulates work entries and produces summaries."""

    def __init__(self) -> None:
        self.entries: list[WorkEntry] = []
        self._by_day: dict[str, list[WorkEntry]] = defaultdict(list)
        self._by_week: dict[str, list[WorkEntry]] = defaultdict(list)

    def add_entry(self, entry: WorkEntry) -> None:
        """Add a work entry to the tally."""
        self.entries.append(entry)
        day_key = entry.started_at.strftime("%Y-%m-%d") if entry.started_at else "unknown"
        self._by_day[day_key].append(entry)
        week_key = self._monday_of_week(entry.started_at) if entry.started_at else "unknown"
        self._by_week[week_key].append(entry)

    @staticmethod
    def _monday_of_week(dt: datetime) -> str:
        """Get the Monday date string for a given datetime."""
        days_since_monday = (dt.weekday() - 0) % 7  # 0 = Monday
        monday = dt - timedelta(days=days_since_monday)
        return monday.strftime("%Y-%m-%d")

    def daily_summary(self, date: str | None = None) -> DailySummary:
        """Get a daily summary for a specific date or today."""
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        entries = self._by_day.get(date, [])
        total_minutes = sum(
            (e.duration_minutes or 0) for e in entries
        )
        total_commits = sum(e.commits for e in entries)
        total_lines = sum(e.lines_changed for e in entries)
        features_finished = sum(1 for e in entries if e.finished_at is not None)
        return DailySummary(
            date=date,
            entries=entries,
            total_minutes=total_minutes,
            total_commits=total_commits,
            total_lines=total_lines,
            features_finished=features_finished,
        )

    def weekly_summary(self, week_start: str | None = None) -> WeeklySummary:
        """Get a weekly summary for a specific week or current week."""
        if week_start is None:
            today = datetime.now()
            week_start = self._monday_of_week(today)
        entries = self._by_week.get(week_start, [])
        total_minutes = sum(
            (e.duration_minutes or 0) for e in entries
        )
        total_commits = sum(e.commits for e in entries)
        total_lines = sum(e.lines_changed for e in entries)
        features_finished = sum(1 for e in entries if e.finished_at is not None)
        models_used = set(
            e.model for e in entries if e.model is not None
        )
        return WeeklySummary(
            week_start=week_start,
            entries=entries,
            total_minutes=total_minutes,
            total_commits=total_commits,
            total_lines=total_lines,
            features_finished=features_finished,
            models_used=models_used,
        )

    def feature_finished_notice(self, feature: str) -> str:
        """Generate a short notice when a feature is finished."""
        entry = next(
            (e for e in self.entries if e.feature == feature),
            None,
        )
        if entry is None:
            return f"Feature '{feature}' not found in tally."

        duration = entry.duration_minutes or 0
        model_info = f" by {entry.model}" if entry.model else ""
        sent_back_str = " (sent back)" if entry.sent_back else ""
        return (
            f"Feature '{feature}' finished{sent_back_str}{model_info} "
            f"in {duration:.0f} minutes"
        )

    def get_commits_by_period(self, period: str = "day") -> dict[str, int]:
        """Get commit counts grouped by hour, day, or week."""
        if period == "hour":
            return self._commits_by_hour()
        elif period == "day":
            return self._commits_by_day()
        elif period == "week":
            return self._commits_by_week()
        return {}

    def _commits_by_hour(self) -> dict[str, int]:
        """Group commits by hour."""
        counts: dict[str, int] = defaultdict(int)
        for entry in self.entries:
            if entry.started_at:
                hour_key = entry.started_at.strftime("%Y-%m-%dT%H")
                counts[hour_key] += entry.commits
        return dict(counts)

    def _commits_by_day(self) -> dict[str, int]:
        """Group commits by day."""
        counts: dict[str, int] = defaultdict(int)
        for entry in self.entries:
            if entry.started_at:
                day_key = entry.started_at.strftime("%Y-%m-%d")
                counts[day_key] += entry.commits
        return dict(counts)

    def _commits_by_week(self) -> dict[str, int]:
        """Group commits by week."""
        counts: dict[str, int] = defaultdict(int)
        for entry in self.entries:
            if entry.started_at:
                week_key = self._monday_of_week(entry.started_at)
                counts[week_key] += entry.commits
        return dict(counts)


def record_feature_finished(
    feature: str,
    description: str,
    started_at: datetime,
    finished_at: datetime,
    commits: int = 0,
    lines_changed: int = 0,
    model: str | None = None,
    sent_back: bool = False,
    notes: str = "",
    tally: Tally | None = None,
) -> WorkEntry:
    """Create a finished-feature WorkEntry and optionally record it in a tally.

    Args:
        feature: The feature name/identifier
        description: Description of the feature
        started_at: When work started
        finished_at: When work finished
        commits: Number of git commits associated with this feature
        lines_changed: Number of lines changed
        model: The model that did the work
        sent_back: Whether the work was sent back for revisions
        notes: Additional notes
        tally: Optional Tally instance to record the entry into

    Returns:
        The created WorkEntry
    """
    entry = WorkEntry(
        feature=feature,
        description=description,
        started_at=started_at,
        finished_at=finished_at,
        commits=commits,
        lines_changed=lines_changed,
        model=model,
        sent_back=sent_back,
        notes=notes,
    )
    if tally is not None:
        tally.add_entry(entry)
    return entry
