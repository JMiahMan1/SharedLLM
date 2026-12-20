"""The Build & Push Images concurrency must let a newer run supersede a stale one.

A stale in-progress build on an older commit held the concurrency group while the
newest commit's build sat pending (observed on a push to the shared branch, where
only pull_request events used to cancel). The group stays scoped to the ref so
different branches or tags never cancel each other, and scheduled runs are never
cancelled.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/build-images.yml"


def _concurrency() -> dict:
    doc = yaml.safe_load(WORKFLOW.read_text())
    return doc["concurrency"]


def test_concurrency_group_is_scoped_to_the_ref():
    """Branches and tags must not cancel each other's builds."""
    assert _concurrency()["group"] == "build-images-${{ github.ref }}"


def test_newer_runs_supersede_stale_ones_for_every_event():
    """Pushes, pull requests and manual runs cancel the stale run ahead of them.

    The superseding run builds everything changed since the last successful
    build, so the cancelled run's commits are still built (see the workflow's
    "Determine base commit" step)."""
    assert _concurrency()["cancel-in-progress"] == "${{ github.event_name != 'schedule' }}"


def test_scheduled_runs_are_never_cancelled():
    """If a schedule trigger is ever added, its runs must not be cancelled by
    the next run of the same group. (YAML parses the `on:` key as the boolean
    True, so the raw text is checked instead.)"""
    import re

    text = WORKFLOW.read_text()
    triggers = text.split("\non:\n", 1)[1].split("\nconcurrency:", 1)[0]
    cancel = _concurrency()["cancel-in-progress"]
    if re.search(r"^  schedule:", triggers, re.M):
        assert cancel == "${{ github.event_name != 'schedule' }}"
