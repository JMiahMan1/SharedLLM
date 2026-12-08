"""Media routes authenticate URLs with the signed ``?mt=`` token only (Section 7.4).

The legacy ``?token=<api key>`` on media stream and image routes was retired in
Phase 9 once the web UI and the Android app had moved to ``mt``. Other routes
that genuinely cannot send headers (log stream, artifact downloads, the
Sendspin and MA JSON-RPC websockets) still read ``?token=``.
"""
import asyncio
import re

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from services.gateway import main
from services.gateway.tests.conftest_media import TEST_USER
from services.shared.media_token import sign

MA_IMAGE = re.compile(r"http://ma\.local:8095/imageproxy.*")


def _headerless(client) -> TestClient:
    """A client with no Authorization header; the ``client`` fixture's stubs stay active."""
    return TestClient(main.app)


def _request(path: str, query: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "query_string": query.encode(), "headers": []})


def test_imageproxy_accepts_a_signed_media_token(client, upstream):
    upstream.get(MA_IMAGE, payload="imgbytes")
    mt, _ = sign(TEST_USER)

    resp = _headerless(client).get(
        "/api/media/imageproxy",
        params={"path": "/imageproxy?path=art.jpg", "user": TEST_USER, "mt": mt},
    )

    assert resp.status_code == 200
    assert b"img" in resp.content


def test_imageproxy_rejects_a_tampered_media_token(client, upstream):
    upstream.get(MA_IMAGE, payload="imgbytes")
    mt, _ = sign("someone-else")

    resp = _headerless(client).get(
        "/api/media/imageproxy",
        params={"path": "/imageproxy?path=art.jpg", "user": TEST_USER, "mt": mt},
    )

    assert resp.status_code == 403


def test_imageproxy_refuses_the_api_key_in_the_query_string(client, upstream):
    upstream.get(MA_IMAGE, payload="imgbytes")

    resp = _headerless(client).get(
        "/api/media/imageproxy",
        params={"path": "/imageproxy?path=art.jpg", "token": "test-token"},
    )

    assert resp.status_code == 401


def test_ma_stream_refuses_the_api_key_in_the_query_string(client):
    resp = _headerless(client).get(
        "/api/media/stream/music-assistant",
        params={"uri": "library://track/1", "token": "test-token"},
    )

    assert resp.status_code == 401


def test_media_paths_ignore_query_token():
    assert main._query_api_key(_request("/api/media/imageproxy", "token=k")) == ""
    assert main._query_api_key(_request("/api/media/stream/music-assistant", "token=k")) == ""
    assert main._presented_api_key(_request("/api/media/events", "token=k")) == ""


def test_non_media_paths_still_read_query_token():
    assert main._query_api_key(_request("/api/logs/stream", "token=k")) == "k"
    assert main._presented_api_key(_request("/api/artifacts/a1/stream", "token=k")) == "k"


def _media_token_request(user: str = TEST_USER) -> Request:
    mt, _ = sign(user)
    return _request("/api/media/events", f"user={user}&mt={mt}")


def test_identity_5xx_on_a_media_token_is_503_not_401(monkeypatch):
    async def _restarting(who):
        raise HTTPException(status_code=503, detail="Identity is restarting")

    monkeypatch.setattr(main, "resolve_identity", _restarting)

    with pytest.raises(HTTPException) as err:
        asyncio.run(main._resolve_identity_from_media_token(_media_token_request()))

    assert err.value.status_code == 503


def test_identity_transport_timeout_on_a_media_token_is_503(monkeypatch):
    async def _timeout(who):
        raise TimeoutError("Identity did not answer")

    monkeypatch.setattr(main, "resolve_identity", _timeout)

    with pytest.raises(HTTPException) as err:
        asyncio.run(main._resolve_identity_from_media_token(_media_token_request()))

    assert err.value.status_code == 503


@pytest.mark.parametrize("status", [401, 404])
def test_identity_4xx_on_a_media_token_still_returns_401(monkeypatch, status):
    async def _refused(who):
        raise HTTPException(status_code=status, detail="no such user")

    monkeypatch.setattr(main, "resolve_identity", _refused)

    with pytest.raises(HTTPException) as err:
        asyncio.run(main._resolve_identity_from_media_token(_media_token_request()))

    assert err.value.status_code == 401


def test_cors_allows_https_localhost_origin():
    """Android Capacitor WebView sends Origin: https://localhost."""
    client = TestClient(main.app)
    resp = client.get("/health", headers={"Origin": "https://localhost"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://localhost"
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_cors_allows_capacitor_localhost_origin():
    """Capacitor iOS WebView sends Origin: capacitor://localhost."""
    client = TestClient(main.app)
    resp = client.get("/health", headers={"Origin": "capacitor://localhost"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "capacitor://localhost"
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_cors_allows_https_localhost_on_media_events_preflight():
    """OPTIONS preflight for /api/media/events with https://localhost origin."""
    client = TestClient(main.app)
    resp = client.options(
        "/api/media/events",
        headers={
            "Origin": "https://localhost",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://localhost"
    assert resp.headers.get("access-control-allow-credentials") == "true"
    assert "GET" in resp.headers.get("access-control-allow-methods", "")


def test_cors_allows_capacitor_localhost_on_media_events_preflight():
    """OPTIONS preflight for /api/media/events with capacitor://localhost origin."""
    client = TestClient(main.app)
    resp = client.options(
        "/api/media/events",
        headers={
            "Origin": "capacitor://localhost",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "capacitor://localhost"
    assert resp.headers.get("access-control-allow-credentials") == "true"
    assert "GET" in resp.headers.get("access-control-allow-methods", "")


def test_cors_rejects_untrusted_origin():
    """An untrusted origin must not receive Access-Control-Allow-Origin."""
    client = TestClient(main.app)
    resp = client.get("/health", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 200
    # No CORS header for untrusted origin
    assert "access-control-allow-origin" not in resp.headers
