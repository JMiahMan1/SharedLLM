"""``?level=warning,error`` returns only problems, from the whole buffer.

The log is almost entirely gateway request lines at INFO, so the dashboard's
"Recent problems" panel needs the service to filter rather than page through
the newest few hundred lines.
"""
import asyncio
import json

from services.logging import main as logging_main


class _Redis:
    def __init__(self, entries):
        self.entries = entries
        self.num = None
        self.key = None

    async def zrevrangebyscore(self, key, hi, lo, start=0, num=None):
        self.num = num
        self.key = key
        return [json.dumps(e) for e in self.entries][:num]


def _run(monkeypatch, entries, **kw):
    fake = _Redis(entries)

    async def _get():
        return fake

    monkeypatch.setattr(logging_main, "get_redis", _get)
    return asyncio.run(logging_main._fetch_logs(**kw)), fake


def test_level_filter_keeps_only_matching_levels(monkeypatch):
    entries = [{"level": "INFO", "message": f"GET /x {i}"} for i in range(600)]
    entries += [{"level": "WARNING", "message": "RESPONSE GET /a -> 401"}, {"level": "ERROR", "message": "RESPONSE GET /b -> 502"}]
    out, fake = _run(monkeypatch, entries, user_id="admin", limit=10, levels="warning,error")
    assert [e["level"] for e in out] == ["WARNING", "ERROR"]
    # A warning filter reads the protected index, not the INFO-filled main set.
    assert fake.key == logging_main.IMPORTANT_KEY


def test_warn_alias_and_no_filter(monkeypatch):
    entries = [{"level": "WARN", "message": "a"}, {"level": "INFO", "message": "b"}]
    out, _ = _run(monkeypatch, entries, user_id="admin", limit=10, levels="warning")
    assert [e["message"] for e in out] == ["a"]
    out, fake = _run(monkeypatch, entries, user_id="admin", limit=10)
    assert len(out) == 2 and fake.num == 100
    assert fake.key == logging_main.ENTRIES_KEY


def test_stored_entries_are_masked_again_on_the_way_out(monkeypatch):
    # Written before a pattern existed: the viewer must still not show it. Made-up values.
    entries = [{"level": "INFO", "message": "GET /hook?token=abcdef123456",
                "context": {"note": "X-Internal-Secret: made-up-secret-value"}}]
    out, _ = _run(monkeypatch, entries, user_id="admin", limit=10)
    assert "abcdef123456" not in out[0]["message"]
    assert "made-up-secret-value" not in json.dumps(out[0]["context"])
