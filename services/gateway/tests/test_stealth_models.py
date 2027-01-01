"""Stealth models: read from the provider's own description, use for dev work only.

Everything checked here is fixture data: catalog entries are shaped like a
provider's /models rows (id, name, description, pricing), and the model names
are made up. Nothing is inferred that the entry does not say: an unclear entry
stays "unknown", a stated limit without a date leaves the end unknown, and a
model whose price is not zero is never free however the old text reads.
"""
from __future__ import annotations

from datetime import UTC, datetime

import fakeredis
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.gateway import cache as gateway_cache
from services.gateway import stealth_model_routes as routes
from services.gateway import stealth_models as sm


@pytest.fixture()
def store(monkeypatch: pytest.MonkeyPatch):
    fake = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: fake)
    return fake


def _entry(model_id: str, **kw) -> dict:
    entry = {"id": model_id}
    entry.update(kw)
    return entry


class TestClassification:
    def test_stealth_marked_in_description_is_stealth(self):
        found = sm.classify(
            _entry(
                "vendor/stealth-x",
                name="vendor/stealth-x",
                description="A stealth model being evaluated for a limited time.",
                pricing={"prompt": "0", "completion": "0"},
            ),
            provider="openrouter",
        )
        assert found["verdict"] == sm.VERDICT_STEALTH
        assert found["free"] is True
        assert found["provider"] == "openrouter"
        assert found["evidence"]["stealth_marker"].lower() == "stealth"

    def test_codename_display_name_is_stealth(self):
        found = sm.classify(_entry("vendor/cloak-7", name="cloak-7"), provider="openrouter")
        assert found["verdict"] == sm.VERDICT_STEALTH

    def test_named_free_model_is_free_but_not_stealth(self):
        found = sm.classify(
            _entry("vendor/free-model", name="Free Model", pricing={"prompt": "0", "completion": "0"}),
            provider="openrouter",
        )
        assert found["verdict"] == sm.VERDICT_FREE
        assert found["free"] is True

    def test_priced_model_is_ordinary_not_free(self):
        found = sm.classify(
            _entry(
                "vendor/paid",
                name="Paid Model",
                description="Was free in preview for a limited time.",
                pricing={"prompt": "0.000001", "completion": "0.000002"},
            ),
            provider="openrouter",
        )
        assert found["verdict"] == sm.VERDICT_ORDINARY
        assert found["free"] is False
        assert found["free_until"] is None

    def test_nonzero_pricing_in_other_key_means_not_free(self):
        # Any explicit non-zero price wins (even if prompt/completion are zero).
        found = sm.classify(
            _entry(
                "vendor/mixed",
                name="Mixed price",
                description="stealth free model",
                pricing={"prompt": "0", "completion": "0", "image": "0.01"},
            ),
            provider="openrouter",
        )
        assert found["free"] is False
        assert found["verdict"] == sm.VERDICT_ORDINARY

    def test_entry_with_nothing_to_read_is_unknown(self):
        found = sm.classify({"id": "vendor/mystery"}, provider="openrouter")
        assert found["verdict"] == sm.VERDICT_UNKNOWN
        assert found["free"] is False

    def test_missing_id_is_refused(self):
        with pytest.raises(sm.StealthModelError):
            sm.classify({"name": "no id here"}, provider="openrouter")

    def test_overlong_id_is_refused(self):
        with pytest.raises(sm.StealthModelError):
            sm.classify({"id": "x" * (sm.MAX_MODEL_ID + 1)}, provider="openrouter")

    def test_is_stealth_helper(self):
        assert sm.is_stealth(_entry("vendor/stealth-y", description="unreleased model")) is True
        assert sm.is_stealth(_entry("vendor/plain", name="Plain")) is False


class TestFreeUntil:
    def test_iso_date_with_utc(self):
        stamp, dated = sm.parse_free_until("Free until 2027-01-15T00:00:00Z")
        assert dated is True
        assert stamp == datetime(2027, 1, 15, tzinfo=UTC).timestamp()

    def test_month_name_first(self):
        stamp, dated = sm.parse_free_until("Available free through August 31, 2026 23:59 UTC")
        assert dated is True
        assert stamp == datetime(2026, 8, 31, 23, 59, tzinfo=UTC).timestamp()

    def test_day_first(self):
        stamp, dated = sm.parse_free_until("free until 15 Mar 2027")
        assert dated is True
        assert stamp == datetime(2027, 3, 15, tzinfo=UTC).timestamp()

    def test_time_zone_offset_is_honoured(self):
        stamp, dated = sm.parse_free_until("free until 2026-12-31 18:00 -05:00")
        assert dated is True
        parsed = datetime.fromtimestamp(stamp, tz=UTC)
        assert parsed == datetime(2026, 12, 31, 23, 0, tzinfo=UTC)

    def test_date_without_free_limit_phrasing_is_not_used(self):
        # A date that is not in free/limit phrasing must not be treated as the
        # free-period end (no guessing).
        stamp, dated = sm.parse_free_until("Released 2027-01-15, great model")
        assert (stamp, dated) == (None, False)

    def test_no_date_states_no_end(self):
        stamp, dated = sm.parse_free_until("free for a limited time")
        assert (stamp, dated) == (None, False)

    def test_stated_limit_without_date_leaves_end_unknown(self):
        found = sm.classify(
            _entry(
                "vendor/stealth-z",
                description="Stealth model, free this week only.",
                pricing={"prompt": "0", "completion": "0"},
            ),
            provider="openrouter",
        )
        assert found["verdict"] == sm.VERDICT_STEALTH
        assert found["free"] is True
        assert found["free_until"] is None
        assert found["free_until_known"] is False

    def test_endless_free_model_has_no_date_but_is_known_open(self):
        found = sm.classify(
            _entry("vendor/free-forever", name="Free Model", pricing={"prompt": "0", "completion": "0"}),
            provider="openrouter",
        )
        assert found["free"] is True
        assert found["free_until"] is None
        assert found["free_until_known"] is False  # no stated end date; per no-guessing rule

    def test_classified_end_is_used(self):
        found = sm.classify(
            _entry(
                "vendor/stealth-w",
                description="Stealth preview, free until 2027-02-01T00:00:00Z",
                pricing={"prompt": "0", "completion": "0"},
            ),
            provider="openrouter",
        )
        assert found["free_until"] == datetime(2027, 2, 1, tzinfo=UTC).timestamp()
        assert found["free_until_known"] is True


class TestRecords:
    async def test_observe_sets_first_and_last_seen(self, store):
        entry = _entry("vendor/stealth-a", description="stealth preview", pricing={"prompt": "0", "completion": "0"})
        await sm.observe([entry], provider="openrouter", now=1000.0)
        first = await sm.get_record("openrouter", "vendor/stealth-a")
        assert first is not None
        assert first["first_seen"] == 1000.0
        assert first["last_seen"] == 1000.0

        await sm.observe([entry], provider="openrouter", now=2000.0)
        again = await sm.get_record("openrouter", "vendor/stealth-a")
        assert again["first_seen"] == 1000.0
        assert again["last_seen"] == 2000.0

    async def test_observe_skips_ordinary_and_unknown(self, store):
        entries = [
            _entry("vendor/paid", name="Paid", pricing={"prompt": "0.1", "completion": "0.2"}),
            {"id": "vendor/nothing"},
        ]
        records = await sm.observe(entries, provider="openrouter", now=10.0)
        assert records == []
        assert await sm.list_records() == []

    async def test_observe_ignores_broken_entries(self, store):
        records = await sm.observe([{"no": "id"}], provider="openrouter", now=10.0)
        assert records == []

    async def test_provider_comes_from_argument_not_entry(self, store):
        entries = [_entry("vendor/stealth-b", description="stealth", provider="other")]
        records = await sm.observe(entries, provider="openrouter", now=10.0)
        assert records[0]["provider"] == "openrouter"

    async def test_result_ledger_records_development_use(self, store):
        await sm.observe(
            [_entry("vendor/stealth-c", description="stealth preview", pricing={"prompt": "0", "completion": "0"})],
            provider="openrouter",
            now=1000.0,
        )
        record = await sm.record_result(
            "openrouter",
            "vendor/stealth-c",
            work_kind=sm.WORK_DEVELOPMENT,
            result=sm.RESULT_WORKED,
            job_id="job-1",
            note="tests passed",
            now=1100.0,
        )
        assert record["results"][-1]["result"] == sm.RESULT_WORKED
        assert record["results"][-1]["job_id"] == "job-1"
        assert record["last_seen"] == 1100.0

    async def test_result_refused_for_household_work(self, store):
        await sm.observe([_entry("vendor/stealth-d", description="stealth")], provider="openrouter", now=1.0)
        with pytest.raises(sm.StealthModelRefused):
            await sm.record_result(
                "openrouter", "vendor/stealth-d", work_kind=sm.WORK_HOUSEHOLD, result=sm.RESULT_TRIED
            )

    async def test_result_refused_when_kind_unstated(self, store):
        await sm.observe([_entry("vendor/stealth-e", description="stealth")], provider="openrouter", now=1.0)
        with pytest.raises(sm.StealthModelRefused):
            await sm.record_result("openrouter", "vendor/stealth-e", work_kind="", result=sm.RESULT_TRIED)

    async def test_result_refused_for_unobserved_model(self, store):
        with pytest.raises(sm.StealthModelRefused):
            await sm.record_result(
                "openrouter", "vendor/unseen", work_kind=sm.WORK_DEVELOPMENT, result=sm.RESULT_TRIED
            )

    async def test_result_refused_after_free_period_ends(self, store):
        await sm.observe(
            [
                _entry(
                    "vendor/stealth-f",
                    description="stealth, free until 2027-01-01T00:00:00Z",
                    pricing={"prompt": "0", "completion": "0"},
                )
            ],
            provider="openrouter",
            now=1000.0,
        )
        ended = datetime(2027, 1, 1, tzinfo=UTC).timestamp() + 1
        with pytest.raises(sm.StealthModelRefused):
            await sm.record_result(
                "openrouter", "vendor/stealth-f", work_kind=sm.WORK_DEVELOPMENT, result=sm.RESULT_TRIED, now=ended
            )
        # Still allowed one second before it ends.
        record = await sm.record_result(
            "openrouter",
            "vendor/stealth-f",
            work_kind=sm.WORK_DEVELOPMENT,
            result=sm.RESULT_TRIED,
            now=ended - 2,
        )
        assert record["results"][-1]["result"] == sm.RESULT_TRIED

    async def test_unknown_result_is_refused(self, store):
        await sm.observe([_entry("vendor/stealth-g", description="stealth")], provider="openrouter", now=1.0)
        with pytest.raises(sm.StealthModelError):
            await sm.record_result(
                "openrouter", "vendor/stealth-g", work_kind=sm.WORK_DEVELOPMENT, result="maybe"
            )

    async def test_identify_records_real_model(self, store):
        await sm.observe([_entry("vendor/stealth-h", description="stealth")], provider="openrouter", now=1.0)
        record = await sm.identify("openrouter", "vendor/stealth-h", real_model="vendor/real-model", now=50.0)
        assert record["identified_as"] == "vendor/real-model"
        assert record["identified_at"] == 50.0

    async def test_identify_requires_real_model_and_a_record(self, store):
        with pytest.raises(sm.StealthModelError):
            await sm.identify("openrouter", "vendor/stealth-i", real_model="")
        with pytest.raises(sm.StealthModelError):
            await sm.identify("openrouter", "vendor/stealth-i", real_model="vendor/real-model")

    async def test_summary_counts_open_ended_identified(self, store):
        await sm.observe(
            [
                _entry(
                    "vendor/stealth-open",
                    description="stealth preview",
                    pricing={"prompt": "0", "completion": "0"},
                ),
                _entry(
                    "vendor/stealth-closed",
                    description="stealth, free until 2027-01-01T00:00:00Z",
                    pricing={"prompt": "0", "completion": "0"},
                ),
            ],
            provider="openrouter",
            now=1000.0,
        )
        await sm.identify("openrouter", "vendor/stealth-open", real_model="vendor/real", now=1001.0)
        records = await sm.list_records()
        stats = sm.summary(records, now=1000.0)
        assert stats["total"] == 2
        assert stats["stealth"] == 2
        assert stats["identified"] == 1
        after = datetime(2027, 1, 2, tzinfo=UTC).timestamp()
        later = sm.summary(records, now=after)
        assert later["ended"] == 1


class TestIsOpen:
    def test_non_free_record_is_not_open(self):
        assert sm.is_open({"free": False, "free_until": None}) is False

    def test_free_record_with_unknown_end_is_open(self):
        assert sm.is_open({"free": True, "free_until": None}) is True

    def test_free_record_past_end_is_not_open(self):
        assert sm.is_open({"free": True, "free_until": 100.0}, now=200.0) is False


class TestProviderCatalog:
    async def test_unknown_provider_is_refused(self, store):
        with pytest.raises(sm.StealthModelError) as exc:
            await sm.infer_from_provider({}, "made-up-provider")
        assert "provider must be one of" in str(exc.value)

    async def test_provider_without_key_is_refused(self, store):
        with pytest.raises(sm.StealthModelError) as exc:
            await sm.infer_from_provider({}, "openrouter")
        assert "no API key" in str(exc.value)


class TestRoutes:
    async def _admin(self, monkeypatch):
        async def _ok(request):
            return "admin"

        monkeypatch.setattr(routes, "_admin", _ok)

    async def test_list_returns_records_and_summary(self, store, monkeypatch):
        await self._admin(monkeypatch)
        await sm.observe([_entry("vendor/stealth-r", description="stealth")], provider="openrouter", now=1.0)
        result = await routes.list_stealth_models(_Req(), verdict="", provider="")
        assert len(result["records"]) == 1
        assert result["records"][0]["model_id"] == "vendor/stealth-r"
        assert result["summary"]["stealth"] == 1

    async def test_get_404_for_unknown_model(self, store, monkeypatch):
        await self._admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.get_stealth_model(_Req(), "openrouter", "vendor/none")
        assert exc.value.status_code == 404

    async def test_observe_route_takes_entries(self, store, monkeypatch):
        await self._admin(monkeypatch)
        req = _Req(
            {
                "provider": "openrouter",
                "entries": [_entry("vendor/stealth-s", description="stealth preview")],
            }
        )
        result = await routes.observe_stealth_models(req)
        assert result["tracked"] == 1
        assert result["records"][0]["model_id"] == "vendor/stealth-s"

    async def test_observe_route_requires_provider(self, store, monkeypatch):
        await self._admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.observe_stealth_models(_Req({"entries": []}))
        assert exc.value.status_code == 400

    async def test_observe_route_refuses_non_list_entries(self, store, monkeypatch):
        await self._admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.observe_stealth_models(_Req({"provider": "openrouter", "entries": "nope"}))
        assert exc.value.status_code == 400

    async def test_observe_route_refuses_unknown_provider(self, store, monkeypatch):
        await self._admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.observe_stealth_models(_Req({"provider": "made-up-provider"}))
        assert exc.value.status_code == 400

    async def test_result_route_maps_refusal_to_403(self, store, monkeypatch):
        await self._admin(monkeypatch)
        await sm.observe([_entry("vendor/stealth-t", description="stealth")], provider="openrouter", now=1.0)
        with pytest.raises(HTTPException) as exc:
            await routes.record_stealth_model_result(
                _Req({"work_kind": sm.WORK_HOUSEHOLD, "result": "tried"}), "openrouter", "vendor/stealth-t"
            )
        assert exc.value.status_code == 403
        ok = await routes.record_stealth_model_result(
            _Req({"work_kind": sm.WORK_DEVELOPMENT, "result": "tried"}), "openrouter", "vendor/stealth-t"
        )
        assert ok["record"]["results"][-1]["result"] == "tried"

    async def test_identify_route(self, store, monkeypatch):
        await self._admin(monkeypatch)
        await sm.observe([_entry("vendor/stealth-u", description="stealth")], provider="openrouter", now=1.0)
        result = await routes.identify_stealth_model(
            _Req({"real_model": "vendor/real"}), "openrouter", "vendor/stealth-u"
        )
        assert result["record"]["identified_as"] == "vendor/real"


class _Req:
    """Minimal Request stand-in: only ``json()`` is used by the routes."""

    def __init__(self, body: dict | None = None):
        self._body = body or {}

    async def json(self):
        return self._body


class TestAdminRefusal:
    """Non-admin callers are refused (admin-only endpoints).

    Each endpoint is exercised through the route handler with _admin patched to
    raise 403, matching the route-level refusal style used elsewhere.
    """

    async def _non_admin(self, monkeypatch):
        async def _raise_403(request):
            raise HTTPException(status_code=403, detail="Admin only")

        monkeypatch.setattr(routes, "_admin", _raise_403)

    async def test_list_requires_admin(self, store, monkeypatch):
        await self._non_admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.list_stealth_models(_Req(), verdict="", provider="")
        assert exc.value.status_code == 403

    async def test_get_requires_admin(self, store, monkeypatch):
        await self._non_admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.get_stealth_model(_Req(), "openrouter", "vendor/none")
        assert exc.value.status_code == 403

    async def test_observe_requires_admin(self, store, monkeypatch):
        await self._non_admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.observe_stealth_models(
                _Req({"provider": "openrouter", "entries": [{"id": "v/s", "description": "stealth"}]})
            )
        assert exc.value.status_code == 403

    async def test_result_requires_admin(self, store, monkeypatch):
        await self._non_admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.record_stealth_model_result(
                _Req({"work_kind": sm.WORK_DEVELOPMENT, "result": "tried"}),
                "openrouter",
                "vendor/stealth-x",
            )
        assert exc.value.status_code == 403

    async def test_identify_requires_admin(self, store, monkeypatch):
        await self._non_admin(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await routes.identify_stealth_model(
                _Req({"real_model": "vendor/real"}), "openrouter", "vendor/stealth-x"
            )
        assert exc.value.status_code == 403


class TestMountedSmoke:
    """Smoke request through the real mounted app (admin gate wired)."""

    def test_list_mounted_requires_admin(self, store, monkeypatch):
        # Import inside test so collection is cheap and isolated.
        from fastapi import FastAPI

        from services.gateway.stealth_model_routes import router as stealth_router

        app = FastAPI()
        # Mirror main.py mounting: include router, then enforce admin via dependency override
        # by patching the module-level _admin to refuse.
        async def _raise_403(request):
            raise HTTPException(status_code=403, detail="Admin only")

        monkeypatch.setattr(routes, "_admin", _raise_403)
        app.include_router(stealth_router)
        client = TestClient(app)
        resp = client.get("/api/stealth-models")
        assert resp.status_code == 403

    def test_list_mounted_admin_can_read(self, store, monkeypatch):
        from fastapi import FastAPI

        from services.gateway.stealth_model_routes import router as stealth_router

        async def _ok(request):
            return "admin"

        monkeypatch.setattr(routes, "_admin", _ok)
        app = FastAPI()
        app.include_router(stealth_router)
        client = TestClient(app)
        resp = client.get("/api/stealth-models")
        assert resp.status_code == 200
        body = resp.json()
        assert "records" in body
        assert "summary" in body
