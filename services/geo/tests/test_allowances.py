import pytest
from fastapi.testclient import TestClient

import services.geo.main as geo_main
from services.geo.main import app


class _FakeRedis:
    def __init__(self):
        self.strings = {}
        self.lists = {}
        self.sets = {}

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, nx=False):
        if nx and key in self.strings:
            return False
        self.strings[key] = value
        return True

    async def delete(self, key):
        existed = key in self.strings
        self.strings.pop(key, None)
        return 1 if existed else 0

    async def lpush(self, key, value):
        self.lists.setdefault(key, []).insert(0, value)

    async def lrange(self, key, start, end):
        items = self.lists.get(key, [])
        if end == -1:
            return items[start:]
        return items[start:end + 1]

    async def sadd(self, key, value):
        self.sets.setdefault(key, set()).add(value)

    async def srem(self, key, value):
        self.sets.setdefault(key, set()).discard(value)

    async def smembers(self, key):
        return set(self.sets.get(key, set()))


@pytest.fixture(name="client")
def client_fixture(monkeypatch):
    redis = _FakeRedis()

    async def fake_redis():
        return redis

    monkeypatch.setattr(geo_main, "get_redis", fake_redis)
    # Internal-secret gate: make verification pass for tests.
    monkeypatch.setattr(geo_main, "_verify_internal_secret", lambda _s: True)
    return TestClient(app), redis


HEADERS = {"X-Internal-Secret": "test-secret"}


def test_create_list_update_delete_allowance_rule(client):
    test_client, _ = client

    created = test_client.post(
        "/api/geo/allowances",
        json={
            "user_id": "Sam",
            "stars": 5,
            "frequency": "weekly",
            "day_of_week": 5,
            "note": "Saturday allowance",
        },
        headers=HEADERS,
    )
    assert created.status_code == 200, created.text
    rule = created.json()["rule"]
    assert rule["user_id"] == "sam"
    assert rule["stars"] == 5
    assert rule["frequency"] == "weekly"
    assert rule["day_of_week"] == 5
    assert rule["enabled"] is True
    rule_id = rule["id"]

    listed = test_client.get("/api/geo/allowances", params={"user_id": "sam"}, headers=HEADERS)
    assert listed.status_code == 200
    rules = listed.json()["rules"]
    assert len(rules) == 1
    assert rules[0]["id"] == rule_id

    updated = test_client.put(
        f"/api/geo/allowances/{rule_id}",
        json={"stars": 7, "note": "Raised allowance"},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    assert updated.json()["rule"]["stars"] == 7
    assert updated.json()["rule"]["note"] == "Raised allowance"
    assert updated.json()["rule"]["day_of_week"] == 5

    deleted = test_client.delete(f"/api/geo/allowances/{rule_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    listed2 = test_client.get("/api/geo/allowances", params={"user_id": "sam"}, headers=HEADERS)
    assert listed2.json()["rules"] == []


def test_apply_due_weekly_allowance_is_idempotent_and_writes_ledger(client):
    test_client, _ = client
    # 2026-05-09 is a Saturday (weekday=5)
    rule = test_client.post(
        "/api/geo/allowances",
        json={"user_id": "sam", "stars": 3, "frequency": "weekly", "day_of_week": 5, "note": "Allowance"},
        headers=HEADERS,
    ).json()["rule"]

    applied = test_client.post(
        "/api/geo/allowances/apply-due",
        json={"date": "2026-05-09"},
        headers=HEADERS,
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["count"] == 1
    assert body["applied"][0]["rule_id"] == rule["id"]
    assert body["applied"][0]["user_id"] == "sam"
    assert body["applied"][0]["ledger"]["stars"] == 3
    assert body["applied"][0]["ledger"]["balance"] == 3
    assert body["applied"][0]["ledger"]["reason"] == "allowance"

    # Same day again: no double grant.
    again = test_client.post(
        "/api/geo/allowances/apply-due",
        json={"date": "2026-05-09"},
        headers=HEADERS,
    ).json()
    assert again["count"] == 0
    assert again["applied"] == []

    ledger = test_client.get("/api/geo/stars", params={"user_id": "sam"}, headers=HEADERS).json()
    assert ledger["stars"] == 3
    assert len(ledger["grants"]) == 1

    # Next week same weekday applies again.
    next_week = test_client.post(
        "/api/geo/allowances/apply-due",
        json={"date": "2026-05-16"},
        headers=HEADERS,
    ).json()
    assert next_week["count"] == 1
    ledger2 = test_client.get("/api/geo/stars", params={"user_id": "sam"}, headers=HEADERS).json()
    assert ledger2["stars"] == 6
    assert len(ledger2["grants"]) == 2


def test_apply_due_monthly_and_non_matching_day(client):
    test_client, _ = client
    test_client.post(
        "/api/geo/allowances",
        json={"user_id": "alex", "stars": 10, "frequency": "monthly", "day_of_month": 1, "note": "Monthly allowance"},
        headers=HEADERS,
    )

    # Not the 1st: no grant.
    not_due = test_client.post("/api/geo/allowances/apply-due", json={"date": "2026-05-02"}, headers=HEADERS).json()
    assert not_due["count"] == 0

    due = test_client.post("/api/geo/allowances/apply-due", json={"date": "2026-06-01"}, headers=HEADERS).json()
    assert due["count"] == 1
    assert due["applied"][0]["period"] == "2026-06"

    # Same month: no double grant.
    again = test_client.post("/api/geo/allowances/apply-due", json={"date": "2026-06-01"}, headers=HEADERS).json()
    assert again["count"] == 0


def test_allowance_validation(client):
    test_client, _ = client
    bad = test_client.post(
        "/api/geo/allowances",
        json={"user_id": "sam", "stars": 0, "frequency": "weekly", "day_of_week": 1},
        headers=HEADERS,
    )
    assert bad.status_code == 422

    bad_freq = test_client.post(
        "/api/geo/allowances",
        json={"user_id": "sam", "stars": 1, "frequency": "daily", "day_of_week": 1},
        headers=HEADERS,
    )
    assert bad_freq.status_code == 422

    bad_dom = test_client.post(
        "/api/geo/allowances",
        json={"user_id": "sam", "stars": 1, "frequency": "monthly", "day_of_month": 31},
        headers=HEADERS,
    )
    assert bad_dom.status_code == 422
