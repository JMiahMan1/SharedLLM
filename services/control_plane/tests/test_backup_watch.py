"""The backup watch: the newest archive the container can see, checked with a
set clock in a temporary folder; admins are told once per problem and again
only when it was fine in between."""

import os

import pytest

from services.control_plane import backup_watch

NOW = 1_800_000_000.0  # a fixed clock, far from "now" so mtimes are set explicitly


def make_archive(directory, name, age_s, size=1000):
    path = os.path.join(directory, name)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    os.utime(path, (NOW - age_s, NOW - age_s))
    return path


@pytest.fixture
def folder(tmp_path):
    return str(tmp_path / "backups")


class TestProblems:
    def test_no_folder_cannot_be_seen(self, tmp_path):
        assert backup_watch.problems(str(tmp_path / "nope"), NOW) == [("missing", "cannot be seen")]

    def test_empty_folder_cannot_be_seen(self, folder):
        os.makedirs(folder)
        assert backup_watch.problems(folder, NOW) == [("missing", "cannot be seen")]

    def test_fresh_archive_is_fine(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-a.tar.gz", age_s=3600)
        assert backup_watch.problems(folder, NOW) == []

    def test_archive_older_than_26_hours(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-a.tar.gz", age_s=26 * 3600 + 60)
        assert backup_watch.problems(folder, NOW) == [("stale", "older than 26 hours")]

    def test_archive_just_under_26_hours_is_fine(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-a.tar.gz", age_s=26 * 3600 - 60)
        assert backup_watch.problems(folder, NOW) == []

    def test_archive_less_than_half_the_previous_one(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-old.tar.gz", age_s=90_000, size=10_000)
        make_archive(folder, "sharedllm-new.tar.gz", age_s=60, size=4_000)
        assert backup_watch.problems(folder, NOW) == [("small", "less than half as big as the one before")]

    def test_half_the_previous_one_is_fine(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-old.tar.gz", age_s=90_000, size=10_000)
        make_archive(folder, "sharedllm-new.tar.gz", age_s=60, size=5_000)
        assert backup_watch.problems(folder, NOW) == []

    def test_newest_is_chosen_by_mtime_not_name(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-z.tar.gz", age_s=60, size=10_000)
        make_archive(folder, "sharedllm-a.tar.gz", age_s=90_000, size=1_000)
        assert backup_watch.problems(folder, NOW) == []


class TestTransitions:
    def test_a_problem_is_told_once(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-a.tar.gz", age_s=27 * 3600)
        alerted: set[str] = set()
        first = backup_watch.transitions(alerted, folder, NOW)
        assert [n["tag"] for n in first] == ["admin:backup:stale"]
        assert first[0]["priority"] == 4
        # The next check, still stale: told again never.
        assert backup_watch.transitions(alerted, folder, NOW + 3600) == []

    def test_told_again_only_after_it_was_fine_in_between(self, folder):
        os.makedirs(folder)
        stale = make_archive(folder, "sharedllm-a.tar.gz", age_s=27 * 3600)
        alerted: set[str] = set()
        assert len(backup_watch.transitions(alerted, folder, NOW)) == 1
        # A fine archive in between clears the problem...
        os.remove(stale)
        make_archive(folder, "sharedllm-b.tar.gz", age_s=60)
        recovered = backup_watch.transitions(alerted, folder, NOW + 3600)
        assert [n["tag"] for n in recovered] == ["admin:backup:stale"]
        assert recovered[0]["priority"] == 2  # the "fine again" notice
        # ...and a new stale archive is told again.
        os.remove(os.path.join(folder, "sharedllm-b.tar.gz"))
        make_archive(folder, "sharedllm-c.tar.gz", age_s=30 * 3600)
        again = backup_watch.transitions(alerted, folder, NOW + 7200)
        assert [n["tag"] for n in again] == ["admin:backup:stale"]

    def test_missing_folder_is_told(self, tmp_path):
        alerted: set[str] = set()
        notices = backup_watch.transitions(alerted, str(tmp_path / "nope"), NOW)
        assert [n["tag"] for n in notices] == ["admin:backup:missing"]

    def test_two_problems_at_once_are_both_told(self, folder):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-old.tar.gz", age_s=30 * 3600, size=10_000)
        make_archive(folder, "sharedllm-new.tar.gz", age_s=27 * 3600, size=1_000)
        alerted: set[str] = set()
        notices = backup_watch.transitions(alerted, folder, NOW)
        assert {n["tag"] for n in notices} == {"admin:backup:stale", "admin:backup:small"}


class TestTick:
    def test_tick_sends_only_accepted_notices(self, folder, monkeypatch):
        os.makedirs(folder)
        make_archive(folder, "sharedllm-a.tar.gz", age_s=27 * 3600)
        sent: list[dict] = []
        monkeypatch.setattr(backup_watch, "notify_admins", lambda n: sent.append(n) or True)
        alerted: set[str] = set()
        assert backup_watch.tick(alerted, folder, NOW) == 1
        assert len(sent) == 1 and alerted == {"admin:backup:stale"}
        # Telemetry refuses: the problem is not recorded as told, so it retries.
        alerted.clear()
        sent.clear()
        monkeypatch.setattr(backup_watch, "notify_admins", lambda n: False)
        assert backup_watch.tick(alerted, folder, NOW) == 0
        assert alerted == set()

    def test_watch_loop_intervals_are_configured(self):
        assert backup_watch.CHECK_SECONDS == 86400
        assert backup_watch.FIRST_CHECK_SECONDS == 300
        assert backup_watch.MAX_AGE_SECONDS == 26 * 3600
