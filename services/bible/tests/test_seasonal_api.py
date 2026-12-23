"""Tests for the seasonal rhythms API endpoints."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.bible import main as bible_main
from services.bible import plans


@pytest.fixture(autouse=True)
def _patch_award_stars(monkeypatch):
    async def fake_award(username, grants):
        return {"granted": 0, "status": "ok"}

    monkeypatch.setattr(bible_main, "_award_stars", fake_award)


def test_season_endpoint_advent(loaded_client: TestClient):
    """Test /season endpoint during Advent."""
    # Advent 2024 starts Dec 1
    resp = loaded_client.get("/season", params={"day": "2024-12-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2024-12-15"
    assert data["season"] == "advent"
    assert data["season_name"] == "Advent"
    assert data["seasonal_plan"] == "advent-28"
    assert data["day_of_season"] == 15
    assert data["plan"] is not None
    assert data["plan"]["id"] == "advent-28"
    # Dec 15, 2024 is a Sunday
    assert data["is_lords_day"] is True


def test_season_endpoint_christmas(loaded_client: TestClient):
    """Test /season endpoint during Christmas."""
    resp = loaded_client.get("/season", params={"day": "2024-12-25"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2024-12-25"
    assert data["season"] == "christmas"
    assert data["season_name"] == "Christmas"
    assert data["seasonal_plan"] is None
    assert data["plan"] is None
    assert data["day_of_season"] is None


def test_season_endpoint_lent(loaded_client: TestClient):
    """Test /season endpoint during Lent."""
    resp = loaded_client.get("/season", params={"day": "2025-03-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2025-03-15"
    assert data["season"] == "lent"
    assert data["season_name"] == "Lent"
    assert data["seasonal_plan"] == "lent-46"
    assert data["day_of_season"] == 11  # Mar 15 is day 11 of Lent 2025 (starts Mar 5)
    assert data["plan"] is not None
    assert data["plan"]["id"] == "lent-46"


def test_season_endpoint_easter(loaded_client: TestClient):
    """Test /season endpoint during Easter."""
    resp = loaded_client.get("/season", params={"day": "2025-05-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2025-05-15"
    assert data["season"] == "easter"
    assert data["seasonal_plan"] is None


def test_season_endpoint_ordinary_time(loaded_client: TestClient):
    """Test /season endpoint during Ordinary Time."""
    resp = loaded_client.get("/season", params={"day": "2025-07-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2025-07-15"
    assert data["season"] == "ordinary_time"
    assert data["season_name"] == "Ordinary Time"
    assert data["seasonal_plan"] is None


def test_season_endpoint_lords_day_suggestion(loaded_client: TestClient):
    """Test /season endpoint includes Lord's Day suggestion on Sundays."""
    # Dec 15, 2024 is a Sunday
    resp = loaded_client.get("/season", params={"day": "2024-12-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_lords_day"] is True
    assert data["lords_day_suggestion"] is not None
    assert data["lords_day_suggestion"]["title"] == "Lord's Day Quiet Hours"
    assert "quiet_windows" in data["lords_day_suggestion"]
    assert "scripture_focus" in data["lords_day_suggestion"]

    # Dec 16, 2024 is a Monday
    resp = loaded_client.get("/season", params={"day": "2024-12-16"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_lords_day"] is False
    assert data["lords_day_suggestion"] is None


def test_season_endpoint_announcements(loaded_client: TestClient):
    """Test /season endpoint includes seasonal announcements on transition days."""
    # Advent begins
    resp = loaded_client.get("/season", params={"day": "2024-12-01"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["announcement"] is not None
    assert data["announcement"]["key"] == "advent_begins"
    assert data["announcement"]["plan_id"] == "advent-28"

    # Christmas Day
    resp = loaded_client.get("/season", params={"day": "2024-12-25"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["announcement"] is not None
    assert data["announcement"]["key"] == "christmas_day"

    # Ash Wednesday
    resp = loaded_client.get("/season", params={"day": "2025-03-05"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["announcement"] is not None
    assert data["announcement"]["key"] == "lent_begins"
    assert data["announcement"]["plan_id"] == "lent-46"

    # Easter Sunday
    resp = loaded_client.get("/season", params={"day": "2025-04-20"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["announcement"] is not None
    assert data["announcement"]["key"] == "easter_sunday"

    # Pentecost
    resp = loaded_client.get("/season", params={"day": "2025-06-08"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["announcement"] is not None
    assert data["announcement"]["key"] == "pentecost"

    # Ordinary day - no announcement
    resp = loaded_client.get("/season", params={"day": "2025-07-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["announcement"] is None


def test_season_plan_endpoint_advent(loaded_client: TestClient):
    """Test /season/plan endpoint during Advent."""
    resp = loaded_client.get("/season/plan", params={"day": "2024-12-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["plan_id"] == "advent-28"
    assert data["plan_name"] == "Advent in 28 Days"
    assert data["day"] == 15
    assert data["total_days"] == 28
    assert "readings" in data
    assert len(data["readings"]) > 0


def test_season_plan_endpoint_lent(loaded_client: TestClient):
    """Test /season/plan endpoint during Lent."""
    resp = loaded_client.get("/season/plan", params={"day": "2025-03-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["plan_id"] == "lent-46"
    assert data["plan_name"] == "Lent in 46 Days"
    assert data["day"] == 11
    assert data["total_days"] == 46


def test_season_plan_endpoint_not_in_season(loaded_client: TestClient):
    """Test /season/plan endpoint returns 404 outside seasonal periods."""
    # Christmas
    resp = loaded_client.get("/season/plan", params={"day": "2024-12-25"})
    assert resp.status_code == 404

    # Easter
    resp = loaded_client.get("/season/plan", params={"day": "2025-05-15"})
    assert resp.status_code == 404

    # Ordinary Time
    resp = loaded_client.get("/season/plan", params={"day": "2025-07-15"})
    assert resp.status_code == 404


def test_lords_day_endpoint_sunday(loaded_client: TestClient):
    """Test /lords-day endpoint on a Sunday."""
    resp = loaded_client.get("/lords-day", params={"day": "2024-12-15"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["day"] == "2024-12-15"
    assert data["title"] == "Lord's Day Quiet Hours"
    assert "quiet_windows" in data
    assert len(data["quiet_windows"]) == 2
    assert data["scripture_focus"].startswith("Psalm 92")


def test_lords_day_endpoint_not_sunday(loaded_client: TestClient):
    """Test /lords-day endpoint returns 404 on non-Sunday."""
    resp = loaded_client.get("/lords-day", params={"day": "2024-12-16"})
    assert resp.status_code == 404
    assert "Not a Lord's Day" in resp.json()["detail"]


def test_advent_plan_reads_correct_books(loaded_client: TestClient):
    """Verify Advent plan covers Isaiah, Matthew-Luke, John."""
    plan = plans.find("advent-28")
    tracks = plan["tracks"]
    assert len(tracks) == 3
    # Track 1: Isaiah
    assert tracks[0]["from"] == "Isa" and tracks[0]["to"] == "Isa"
    # Track 2: Matthew through Luke
    assert tracks[1]["from"] == "Matt" and tracks[1]["to"] == "Luke"
    # Track 3: John
    assert tracks[2]["from"] == "John" and tracks[2]["to"] == "John"


def test_lent_plan_reads_correct_books(loaded_client: TestClient):
    """Verify Lent plan covers Psalms, Isaiah, Matthew-John."""
    plan = plans.find("lent-46")
    tracks = plan["tracks"]
    assert len(tracks) == 3
    # Track 1: Psalms
    assert tracks[0]["from"] == "Ps" and tracks[0]["to"] == "Ps"
    # Track 2: Isaiah
    assert tracks[1]["from"] == "Isa" and tracks[1]["to"] == "Isa"
    # Track 3: Matthew through John
    assert tracks[2]["from"] == "Matt" and tracks[2]["to"] == "John"


def test_season_endpoint_invalid_date(loaded_client: TestClient):
    """Test /season endpoint with invalid date format."""
    resp = loaded_client.get("/season", params={"day": "not-a-date"})
    assert resp.status_code == 400


def test_lords_day_endpoint_invalid_date(loaded_client: TestClient):
    """Test /lords-day endpoint with invalid date format."""
    resp = loaded_client.get("/lords-day", params={"day": "not-a-date"})
    assert resp.status_code == 400
