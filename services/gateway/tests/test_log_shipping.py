"""Polling stays out of the central log; state changes and failures stay in."""
import asyncio
import types

from starlette.requests import Request
from starlette.responses import Response

from services.gateway import main as gateway_main
from services.gateway import route_volume


def _request(method: str, path: str, *, route: str | None = None, headers: dict[str, str] | None = None) -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()],
        "server": ("test", 80),
        "scheme": "http",
        "client": ("127.0.0.1", 1234),
    }
    if route:
        scope["route"] = types.SimpleNamespace(path=route)
    return Request(scope)


def test_successful_get_head_and_options_are_not_shipped():
    for method in ("GET", "HEAD", "OPTIONS"):
        assert not gateway_main._should_ship_response(method, _request(method, "/api/bible/daily"), 200)
        assert not gateway_main._should_ship_response(method, _request(method, "/api/bible/daily"), 304)


def test_state_changing_requests_are_shipped():
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert gateway_main._should_ship_response(method, _request(method, "/api/notes"), 200)


def test_read_only_polling_posts_are_not_shipped():
    for route in ("/api/communication/notes/read", "/api/telemetry/device_health", "/execute/entity/search"):
        request = _request("POST", route, route=route)
        assert not gateway_main._should_ship_response("POST", request, 200)
    assert gateway_main._should_ship_response("POST", _request("POST", "/api/notes"), 200)


def test_failures_are_always_shipped():
    assert gateway_main._should_ship_response("GET", _request("GET", "/api/bible/daily"), 401)
    assert gateway_main._should_ship_response("GET", _request("GET", "/api/bible/daily"), 500)


def test_client_kind_and_actor():
    phone = _request("GET", "/api/x", headers={"X-Device-Hint": "touch", "User-Agent": "Mozilla/5.0"})
    assert gateway_main._client_kind(phone) == "app"
    browser = _request("GET", "/api/x", headers={"User-Agent": "Mozilla/5.0 Safari"})
    assert gateway_main._client_kind(browser) == "browser"
    trusted = _request("GET", "/api/x", headers={
        "X-Internal-Secret": gateway_main.INTERNAL_SECRET,
        "X-User-Id": "alice",
    })
    assert gateway_main._request_actor(trusted) == "alice"
    untrusted = _request("GET", "/api/x", headers={"X-User-Id": "alice"})
    assert gateway_main._request_actor(untrusted) is None


async def _call(monkeypatch, method: str, path: str, status: int, *, route: str | None = None,
                headers: dict[str, str] | None = None):
    shipped = []

    async def fake_emit(level, message, context):
        shipped.append((level, message, context))

    async def call_next(request):
        return Response(status_code=status)

    monkeypatch.setattr(gateway_main, "emit_log", fake_emit)
    await gateway_main.secure_logging_middleware(
        _request(method, path, route=route, headers=headers), call_next
    )
    await asyncio.sleep(0.02)
    return shipped


def test_route_volume_reports_requests_and_errors_per_hour():
    route_volume.reset()
    now = 1_800_000_000.0
    route_volume.record("GET", "/api/bible/daily", 200, now=now)
    route_volume.record("GET", "/api/bible/daily", 200, now=now)
    route_volume.record("GET", "/api/bible/daily", 500, now=now)
    route_volume.record("POST", "/api/notes", 201, now=now)
    counts = route_volume.snapshot(now)
    assert counts["GET /api/bible/daily"] == {"requests": 3, "errors": 1}
    line = route_volume.summary(now)
    assert line is not None and "requests=4 errors=1" in line
    route_volume.reset()


def test_middleware_keeps_a_poll_out_but_counts_it(monkeypatch):
    route_volume.reset()
    shipped = asyncio.run(_call(monkeypatch, "GET", "/api/bible/daily", 200))
    assert shipped == []
    counts = route_volume.snapshot()
    assert counts["GET /api/bible/daily"]["requests"] == 1
    assert counts["GET /api/bible/daily"]["errors"] == 0


def test_middleware_ships_a_state_change_with_client_kind(monkeypatch):
    route_volume.reset()
    shipped = asyncio.run(_call(monkeypatch, "POST", "/api/notes", 201, headers={"X-Device-Hint": "touch"}))
    assert len(shipped) == 1
    level, message, context = shipped[0]
    assert level == "INFO"
    assert message == "RESPONSE POST /api/notes -> 201"
    assert context["client"] == "app"


def test_middleware_ships_an_error_and_counts_it(monkeypatch):
    route_volume.reset()
    shipped = asyncio.run(_call(monkeypatch, "GET", "/api/bible/daily", 503))
    assert shipped and shipped[0][0] == "ERROR"
    counts = route_volume.snapshot()
    assert counts["GET /api/bible/daily"]["errors"] == 1
