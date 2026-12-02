"""Gateway test suite conftest.

Media fixtures live in conftest_media.py (named per the media overhaul plan);
re-export them here so pytest auto-discovers them.

No test may ever do a real DNS lookup: the gateway's response-logging
background task (services/gateway/main.py ``secure_logging_middleware`` ->
``emit_log``) resolves the logging service's hostname on every non-routine
response, and on a slow network that lookup can hang for minutes - long enough
to freeze the whole suite (the asyncio default executor stuck in
``socket.getaddrinfo`` while the TestClient's loop shuts down). Loopback and
mocked hosts are allowed; anything else fails the test at once, naming the host.
"""
import ipaddress
import socket
import types

import anyio.from_thread
import pytest
from conftest_media import client, fake_identity, upstream  # noqa: F401

WORKSPACE_CALLER = {"user": "alice", "is_admin": False}

#: Hostnames that are local by name, not by address: allowed through the guard.
_LOCAL_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})


def _is_ip_literal(host: object) -> bool:
    """Whether ``host`` is an IP literal (127.0.0.1, ::1, 172.16.2.205, ...).

    An IP literal never leaves the machine to be resolved, so a test may probe
    any of them (the recipe tests deliberately check private and link-local
    addresses) without a real lookup.
    """
    name = str(host or "")
    if not name:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _is_loopback(host: object) -> bool:
    """Whether ``host`` is safe to let through without a real DNS lookup.

    True for loopback (127.0.0.1, ::1, ...) and local names (localhost, ...);
    also True for any IP literal, because an address written as a literal never
    leaves the machine to be resolved in the first place - probing private or
    link-local addresses (the recipe tests check 172.16.2.205 / 169.254.169.254)
    is not a DNS lookup, so it must not be refused.
    """
    name = str(host or "")
    if not name:
        return True
    if _is_ip_literal(name):
        return True
    return name.lower() in _LOCAL_HOSTNAMES


@pytest.fixture(autouse=True)
def _no_real_dns(monkeypatch):
    """Refuse any real DNS lookup for a host that is not loopback in gateway tests.

    Loopback (localhost / 127.0.0.1 / ::1) is allowed; hosts a test has mocked
    (respx / httpx / aiohttp fakes) never reach ``socket.getaddrinfo`` at all.
    Anything else fails immediately with a clear error naming the host, so a real
    lookup can neither hang the suite nor phone home from a test.
    """
    real_getaddrinfo = socket.getaddrinfo

    def guarded(host, port, family=0, type=socket.SOCK_STREAM, proto=0, flags=0):
        host_str = str(host)
        if not _is_loopback(host_str):
            raise RuntimeError(
                f"[gateway-tests] Refused a real DNS lookup for host {host_str!r} (port {port}): "
                "tests must not resolve real hostnames. Point the service at a fake URL or mock it."
            )
        return real_getaddrinfo(host, port, family, type, proto, flags)

    monkeypatch.setattr(socket, "getaddrinfo", guarded)


@pytest.fixture(autouse=True)
def _tool_cache_store():
    """Every test gets its own empty in-memory Redis for the tool cache (tool_cache.py),
    so no test reaches a real Redis and no cached result leaks from one test to the next."""
    import fakeredis

    from services.gateway import tool_cache

    store = fakeredis.FakeRedis(decode_responses=True)
    tool_cache.set_client(store)
    yield store
    tool_cache.set_client(None)


@pytest.fixture
def one_loop_client():
    """A TestClient whose requests and websockets all run on one event loop.

    A bare ``TestClient(app)`` gives every websocket its own loop, so two
    people on one call or drawing board meet on different loops, and an
    ``asyncio.Lock`` they share can strand a waiter forever. Production runs one
    loop; this makes the tests do the same.
    """
    from fastapi.testclient import TestClient

    from services.gateway.main import app

    test_client = TestClient(app)
    with anyio.from_thread.start_blocking_portal(**test_client.async_backend) as portal:
        test_client.portal = portal
        try:
            yield test_client
        finally:
            test_client.portal = None


@pytest.fixture
def runtime_upstream(monkeypatch):
    """Fake workspace runtime: records the gateway's call; the caller is WORKSPACE_CALLER."""
    from services.gateway import main as gateway_main

    captured: dict = {"caller": WORKSPACE_CALLER}

    class _Client:
        async def post(self, url, **kwargs):
            # The gateway also ships request logs through this client; only
            # record the workspace runtime call under test.
            if not url.startswith(gateway_main.WORKSPACE_RUNTIME_SVC):
                return types.SimpleNamespace(status=200, _json={})
            captured["url"] = url
            captured["method"] = "POST"
            captured["headers"] = kwargs.get("headers") or {}
            captured["json"] = kwargs.get("json")
            data = kwargs.get("data")
            if data is not None:
                body = b""
                async for chunk in data:
                    body += chunk
                captured["body"] = body
            async def _read():
                return b"{}"

            return types.SimpleNamespace(
                status=200, _json={"status": "SUCCESS"}, read=_read, headers={"content-type": "application/json"}
            )

        async def request(self, method, url, **kwargs):
            resp = await self.post(url, **kwargs)
            captured["method"] = method
            return resp

        async def get(self, url, **kwargs):
            resp = await self.post(url, **kwargs)
            captured["method"] = "GET"
            return resp

        async def put(self, url, **kwargs):
            resp = await self.post(url, **kwargs)
            captured["method"] = "PUT"
            return resp

    async def _resolve(request, body):
        body.pop("user_context", None)
        return dict(WORKSPACE_CALLER)

    async def _proxy_json_response(resp):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=resp.status, content=resp._json)

    monkeypatch.setattr(gateway_main, "get_http_client", lambda: _Client())
    monkeypatch.setattr(gateway_main, "_resolve_user_context", _resolve)
    monkeypatch.setattr(gateway_main, "_proxy_json_response", _proxy_json_response)
    return captured
