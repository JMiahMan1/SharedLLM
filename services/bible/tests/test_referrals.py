"""Tests for the counselor/pastor referral directory (privacy-respecting)."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from services.bible import referrals


def test_referrals_module_loads_curated_directory():
    referrals.reload_directory()
    data = referrals.describe_directory()
    assert data["disclaimer"]
    assert data["crisis_note"]
    assert data["privacy"]["no_user_tracking"] is True
    assert data["privacy"]["no_query_logging"] is True
    assert data["privacy"]["no_personal_data_stored"] is True
    assert data["count"] > 0
    assert any(c["id"] == "crisis" for c in data["categories"])
    # crisis resources are surfaced first
    first = data["entries"][0]
    assert first["is_crisis"] is True


def test_referrals_filter_by_category():
    referrals.reload_directory()
    data = referrals.describe_directory(category="pastoral_care")
    assert data["count"] >= 1
    assert all(e["category"] == "pastoral_care" for e in data["entries"])


def test_referrals_search_is_local_and_case_insensitive():
    referrals.reload_directory()
    data = referrals.describe_directory(q="PASTOR")
    ids = {e["id"] for e in data["entries"]}
    assert "local-pastor" in ids
    # search does not mutate or require user identity; just returns matches
    assert data["filters"] == {"q": "PASTOR", "category": ""}


def test_referrals_get_entry():
    referrals.reload_directory()
    entry = referrals.get_entry("988-lifeline")
    assert entry is not None
    assert entry["name"] == "988 Suicide & Crisis Lifeline (US)"
    assert entry["is_crisis"] is True
    assert entry["category_name"] == "Crisis & Immediate Help"
    assert referrals.get_entry("nope") is None
    assert referrals.get_entry("") is None


def test_referrals_api_list(loaded_client: TestClient):
    resp = loaded_client.get("/referrals")
    assert resp.status_code == 200
    data = resp.json()
    assert data["privacy"]["no_user_tracking"] is True
    assert "disclaimer" in data
    assert data["count"] > 0
    assert isinstance(data["entries"], list)
    # No user-identifying echo fields.
    assert "username" not in data
    assert "user" not in data


def test_referrals_api_filters(loaded_client: TestClient):
    resp = loaded_client.get("/referrals", params={"category": "crisis", "q": "988"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["filters"]["category"] == "crisis"
    assert data["filters"]["q"] == "988"
    assert any(e["id"] == "988-lifeline" for e in data["entries"])
    assert all(e["category"] == "crisis" for e in data["entries"])


def test_referrals_api_get_entry(loaded_client: TestClient):
    resp = loaded_client.get("/referrals/local-pastor")
    assert resp.status_code == 200
    data = resp.json()
    assert data["entry"]["id"] == "local-pastor"
    assert data["privacy"]["no_personal_data_stored"] is True
    assert "disclaimer" in data


def test_referrals_api_get_missing(loaded_client: TestClient):
    resp = loaded_client.get("/referrals/does-not-exist")
    assert resp.status_code == 404


def test_referrals_missing_data_file_raises(tmp_path, monkeypatch):
    # Point module at a missing file and ensure a clean error (no silent fallback).
    missing = tmp_path / "nope.json"
    monkeypatch.setattr(referrals, "DATA_FILE", missing)
    referrals.reload_directory()
    try:
        try:
            referrals.describe_directory()
            raised = False
        except referrals.ReferralError as exc:
            raised = True
            assert "missing" in str(exc).lower()
        assert raised
    finally:
        referrals.reload_directory()


def test_referrals_invalid_data_file_raises(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"categories": "nope", "entries": []}), encoding="utf-8")
    monkeypatch.setattr(referrals, "DATA_FILE", bad)
    referrals.reload_directory()
    try:
        try:
            referrals.describe_directory()
            raised = False
        except referrals.ReferralError as exc:
            raised = True
            assert "categories" in str(exc).lower() or "entries" in str(exc).lower()
        assert raised
    finally:
        referrals.reload_directory()
