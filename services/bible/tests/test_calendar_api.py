"""Tests for the liturgical calendar awareness API endpoint."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_calendar_endpoint_returns_season_and_upcoming(loaded_client: TestClient):
    resp = loaded_client.get("/calendar", params={"day": "2025-03-01", "days": 60, "limit": 5})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2025-03-01"
    assert data["season"] == "ordinary_time"
    assert data["season_name"] == "Ordinary Time"
    assert data["window_days"] == 60
    assert isinstance(data["upcoming"], list)
    assert 1 <= len(data["upcoming"]) <= 5
    first = data["upcoming"][0]
    assert first["key"] == "ash_wednesday"
    assert first["date"] == "2025-03-05"
    assert first["days_until"] == 4
    assert "name" in first
    assert "description" in first


def test_calendar_endpoint_defaults(loaded_client: TestClient):
    resp = loaded_client.get("/calendar", params={"day": "2025-12-20"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["date"] == "2025-12-20"
    assert "upcoming" in data
    # Christmas is within 30 days of Dec 20
    keys = [item["key"] for item in data["upcoming"]]
    assert "christmas_day" in keys


def test_calendar_endpoint_invalid_date(loaded_client: TestClient):
    resp = loaded_client.get("/calendar", params={"day": "nope"})
    assert resp.status_code == 400


def test_calendar_endpoint_limit_zero(loaded_client: TestClient):
    resp = loaded_client.get("/calendar", params={"day": "2025-03-01", "days": 30, "limit": 0})
    assert resp.status_code == 200
    data = resp.json()
    assert data["upcoming"] == []
