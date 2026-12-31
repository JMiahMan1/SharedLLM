# Tests for work done tally

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from services.work_done.tally import (
    DailySummary,
    Tally,
    WeeklySummary,
    WorkEntry,
    record_feature_finished,
)

__all__ = [
    "DailySummary",
    "Tally",
    "WeeklySummary",
    "WorkEntry",
    "record_feature_finished",
]


def test_work_entry_creation():
    """Test that a WorkEntry can be created with all fields."""
    started = datetime.now(UTC)
    finished = started + timedelta(minutes=30)
    entry = WorkEntry(
        feature="test_feature",
        description="A test feature",
        started_at=started,
        finished_at=finished,
        commits=3,
        lines_changed=150,
        model="test-model",
        sent_back=False,
        notes="Test notes",
    )
    assert entry.feature == "test_feature"
    assert entry.description == "A test feature"
    assert entry.commits == 3
    assert entry.lines_changed == 150
    assert entry.model == "test-model"
    assert entry.sent_back is False
    assert entry.notes == "Test notes"
    assert entry.duration_minutes == 30.0


def test_work_entry_no_finished():
    """Test WorkEntry without finished_at."""
    started = datetime.now(UTC)
    entry = WorkEntry(
        feature="ongoing_feature",
        description="An ongoing feature",
        started_at=started,
        model=None,
    )
    assert entry.finished_at is None
    assert entry.duration_minutes is None


def test_daily_summary_creation():
    """Test DailySummary creation and calculations."""
    # Use a specific date: 2026-12-30 (Thursday)
    day_start = datetime(2026, 12, 30, 10, 0, 0, tzinfo=UTC)
    day_finished = day_start + timedelta(minutes=30)

    entry1 = WorkEntry(
        feature="feat1",
        description="First feature",
        started_at=day_start,
        finished_at=day_finished,
        commits=2,
        lines_changed=100,
        model="model-a",
    )
    entry2 = WorkEntry(
        feature="feat2",
        description="Second feature",
        started_at=day_start + timedelta(minutes=15),
        finished_at=day_finished + timedelta(minutes=15),
        commits=1,
        lines_changed=50,
        model="model-b",
        sent_back=True,
    )

    summary = DailySummary(
        date="2026-12-30",
        entries=[entry1, entry2],
    )
    assert summary.date == "2026-12-30"
    assert summary.total_minutes == 60.0
    assert summary.total_commits == 3
    assert summary.total_lines == 150
    assert summary.features_finished == 2
    assert summary.average_minutes_per_feature == 30.0


def test_daily_summary_sums_varying_durations():
    """DailySummary totals minutes across entries with different durations."""
    day_start = datetime(2026, 12, 30, 9, 0, 0, tzinfo=UTC)

    entry1 = WorkEntry(
        feature="feat_short",
        description="Short feature",
        started_at=day_start,
        finished_at=day_start + timedelta(minutes=30),
        commits=1,
        lines_changed=10,
    )
    entry2 = WorkEntry(
        feature="feat_long",
        description="Long feature",
        started_at=day_start + timedelta(hours=1),
        finished_at=day_start + timedelta(hours=1, minutes=45),
        commits=2,
        lines_changed=20,
    )

    summary = DailySummary(date="2026-12-30", entries=[entry1, entry2])

    assert summary.total_minutes == 75.0
    assert summary.features_finished == 2
    assert summary.average_minutes_per_feature == 37.5


def test_daily_summary_no_features():
    """Test DailySummary with no finished features."""
    started = datetime.now(UTC)
    entry = WorkEntry(
        feature="ongoing",
        description="Ongoing work",
        started_at=started,
        finished_at=None,
    )

    summary = DailySummary(
        date="2026-12-30",
        entries=[entry],
    )
    assert summary.features_finished == 0
    assert summary.average_minutes_per_feature == 0.0


def test_weekly_summary_creation():
    """Test WeeklySummary creation and calculations."""
    # Week starting Monday 2026-12-28
    monday = datetime(2026, 12, 28, 0, 0, 0, tzinfo=UTC)
    friday = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)

    entry1 = WorkEntry(
        feature="weekly_feat1",
        description="Weekly feature 1",
        started_at=monday,
        finished_at=friday,
        commits=5,
        lines_changed=200,
        model="model-a",
    )
    entry2 = WorkEntry(
        feature="weekly_feat2",
        description="Weekly feature 2",
        started_at=monday + timedelta(days=2),
        finished_at=friday - timedelta(minutes=15),
        commits=3,
        lines_changed=100,
        model="model-b",
    )

    summary = WeeklySummary(
        week_start="2026-12-28",
        entries=[entry1, entry2],
    )
    assert summary.week_start == "2026-12-28"
    assert summary.total_minutes > 0
    assert summary.total_commits == 8
    assert summary.total_lines == 300
    assert summary.features_finished == 2
    assert "model-a" in summary.models_used
    assert "model-b" in summary.models_used
    assert summary.average_minutes_per_feature > 0


def test_tally_add_entry():
    """Test Tally adding entries and producing summaries."""
    tally = Tally()

    started = datetime.now(UTC)
    finished = started + timedelta(minutes=30)

    entry1 = WorkEntry(
        feature="feat1",
        description="First feature",
        started_at=started,
        finished_at=finished,
        commits=2,
        lines_changed=100,
        model="model-a",
    )
    entry2 = WorkEntry(
        feature="feat2",
        description="Second feature",
        started_at=started + timedelta(hours=1),
        finished_at=finished + timedelta(hours=1),
        commits=1,
        lines_changed=50,
        model="model-b",
        sent_back=True,
    )

    tally.add_entry(entry1)
    tally.add_entry(entry2)

    daily = tally.daily_summary()
    assert daily.total_minutes == 60.0
    assert daily.total_commits == 3
    assert daily.total_lines == 150
    assert daily.features_finished == 2

    weekly = tally.weekly_summary()
    assert weekly.total_minutes == 60.0
    assert weekly.total_commits == 3
    assert weekly.total_lines == 150
    assert weekly.features_finished == 2
    assert "model-a" in weekly.models_used
    assert "model-b" in weekly.models_used


def test_tally_feature_finished_notice():
    """Test feature finished notice generation."""
    tally = Tally()

    started = datetime.now(UTC)
    finished = started + timedelta(minutes=45)

    entry = WorkEntry(
        feature="gallery_collage",
        description="Gallery collage editor",
        started_at=started,
        finished_at=finished,
        commits=4,
        lines_changed=300,
        model="test-model",
        sent_back=False,
    )
    tally.add_entry(entry)

    notice = tally.feature_finished_notice("gallery_collage")
    assert "gallery_collage" in notice
    assert "45 minutes" in notice or "45 min" in notice


def test_tally_feature_not_found_notice():
    """Test feature finished notice when feature not found."""
    tally = Tally()

    notice = tally.feature_finished_notice("nonexistent_feature")
    assert "not found" in notice


def test_record_feature_finished():
    """Test the record_feature_finished convenience function."""
    started = datetime.now(UTC)
    finished = started + timedelta(minutes=20)

    entry = record_feature_finished(
        feature="test_feature",
        description="A test feature",
        started_at=started,
        finished_at=finished,
        commits=2,
        lines_changed=100,
        model="test-model",
        sent_back=False,
        notes="Test note",
    )
    assert entry.feature == "test_feature"
    assert entry.commits == 2
    assert entry.lines_changed == 100
    assert entry.model == "test-model"
    assert entry.sent_back is False
    assert entry.notes == "Test note"


def test_tally_commits_by_period():
    """Test commit counts by different periods."""
    tally = Tally()

    # Create entries on different days
    day1 = datetime(2026, 12, 30, 10, 0, 0)  # Friday
    day2 = datetime(2026, 12, 30, 14, 0, 0)  # Friday afternoon
    day3 = datetime(2026, 12, 31, 9, 0, 0)  # Saturday

    entry1 = WorkEntry(
        feature="feat1",
        description="Feature 1",
        started_at=day1,
        finished_at=day1 + timedelta(minutes=30),
        commits=2,
        lines_changed=100,
        model="model-a",
    )
    entry2 = WorkEntry(
        feature="feat2",
        description="Feature 2",
        started_at=day2,
        finished_at=day2 + timedelta(minutes=30),
        commits=1,
        lines_changed=50,
        model="model-b",
    )
    entry3 = WorkEntry(
        feature="feat3",
        description="Feature 3",
        started_at=day3,
        finished_at=day3 + timedelta(minutes=30),
        commits=3,
        lines_changed=150,
        model="model-a",
    )

    tally.add_entry(entry1)
    tally.add_entry(entry2)
    tally.add_entry(entry3)

    day_counts = tally.get_commits_by_period("day")
    assert "2026-12-30" in day_counts
    assert "2026-12-31" in day_counts
    assert day_counts["2026-12-30"] == 3  # 2 + 1
    assert day_counts["2026-12-31"] == 3

    hour_counts = tally.get_commits_by_period("hour")
    # Should have entries for different hours
    assert len(hour_counts) > 0

    week_counts = tally.get_commits_by_period("week")
    assert len(week_counts) > 0


if __name__ == "__main__":
    test_work_entry_creation()
    test_work_entry_no_finished()
    test_daily_summary_creation()
    test_daily_summary_no_features()
    test_weekly_summary_creation()
    test_tally_add_entry()
    test_tally_feature_finished_notice()
    test_tally_feature_not_found_notice()
    test_record_feature_finished()
    test_tally_commits_by_period()
    print("All tests passed!")
