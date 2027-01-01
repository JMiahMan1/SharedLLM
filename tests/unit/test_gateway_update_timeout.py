"""Gateway update-check timeout handling (no live services)."""
import asyncio
import sys
import types
from types import SimpleNamespace


def _import_gateway_main():
    # gateway.main pulls execution deps that may not be installed in the test env;
    # stub the optional ESPHome module so the import chain can resolve.
    if "aioesphomeapi" not in sys.modules:
        sys.modules["aioesphomeapi"] = types.ModuleType("aioesphomeapi")
    from services.gateway import main as gw
    return gw


def test_check_service_updates_timeout_logs_type_and_reason(monkeypatch):
    import pytest
    try:
        gw = _import_gateway_main()
    except Exception as e:
        pytest.skip(f"gateway import unavailable in this env: {e}")

    async def fake_resolve(request):
        return {"is_admin": True}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            raise TimeoutError()

    monkeypatch.setattr(gw, "_resolve_identity_from_request", fake_resolve)
    monkeypatch.setattr(gw, "borrow_http_client", lambda: FakeClient())

    errors = []
    monkeypatch.setattr(gw.log, "error", lambda msg: errors.append(msg))

    resp = asyncio.run(gw.check_service_updates(SimpleNamespace()))
    assert resp.status_code == 504
    body = bytes(resp.body).decode("utf-8")
    assert "Control plane unreachable while checking for updates" in body
    assert any("TimeoutError" in m and "Control plane unreachable for service updates:" in m for m in errors)
    # reason must not be blank (TimeoutError string is empty)
    assert not any(m.rstrip().endswith(": ") or m.rstrip().endswith(":") for m in errors)
