"""A timeout burst must not fill the log with full tracebacks.

The middleware logs one line for TimeoutError (a slow dependency, or a
client that gave up mid-flight) instead of a traceback, returns 504 with
Retry-After, and keeps exc_info for real faults -- so a single slow minute no
longer produces hundreds of ERROR tracebacks and a 500 that reads as a crash.
"""

import json
import logging
import sys
import types
from unittest.mock import AsyncMock

# Stub the optional ESPHome module so the import chain resolves (mirrors
# test_gateway_update_timeout.py; the gateway ships it only in deployments).
if "aioesphomeapi" not in sys.modules:
    sys.modules["aioesphomeapi"] = types.ModuleType("aioesphomeapi")

from starlette.requests import Request

from services.gateway import main as gateway_main


def _request(path: str = "/api/geo/steps") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": b"",
        "headers": [(b"authorization", b"Bearer secret")],
        "server": ("test", 80),
        "scheme": "http",
        "client": ("127.0.0.1", 1234),
    }
    return Request(scope)


async def test_timeout_gets_one_line_and_a_504_without_traceback(monkeypatch, caplog):
    monkeypatch.setattr(gateway_main, "emit_log", AsyncMock())

    async def boom(request):
        raise TimeoutError()

    with caplog.at_level(logging.INFO, logger="gateway"):
        resp = await gateway_main.secure_logging_middleware(_request(), boom)

    assert resp.status_code == 504
    body = json.loads(resp.body)
    assert body["status"] == "ERROR"
    assert body["message"]
    assert body["error_id"]
    assert resp.headers["x-error-id"]
    assert resp.headers["retry-after"]
    timeouts = [r for r in caplog.records if "Upstream timeout" in r.getMessage()]
    errors = [r for r in caplog.records if "Middleware error" in r.getMessage()]
    assert len(timeouts) == 1
    assert errors == []
    assert timeouts[0].exc_info is None
    # no traceback-style ERROR lines for expected upstream slowness
    assert not any(r.levelno >= logging.ERROR for r in caplog.records
                   if "Upstream timeout" in r.getMessage())


async def test_a_real_fault_keeps_its_traceback(monkeypatch, caplog):
    monkeypatch.setattr(gateway_main, "emit_log", AsyncMock())

    async def boom(request):
        raise ValueError("nope")

    with caplog.at_level(logging.ERROR, logger="gateway"):
        resp = await gateway_main.secure_logging_middleware(_request(), boom)

    assert resp.status_code == 500
    faults = [r for r in caplog.records if "Middleware error" in r.getMessage()]
    assert len(faults) == 1
    assert faults[0].exc_info is not None
