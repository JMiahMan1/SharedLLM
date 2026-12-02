"""Fetched-source reuse, compression ledger and per-host web health."""

from __future__ import annotations

import pytest

from services.gateway import agent_loop
from services.gateway.citations import normalize_url


class _FakeResp:
    status = 200

    def __init__(self, body):
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def text(self):
        return str(self._body)


class _FakeClient:
    def __init__(self, body=None):
        self.calls: list[dict] = []
        self._body = body or {
            "status": "SUCCESS",
            "message": "fetched text",
            "detail": {},
        }

    async def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return _FakeResp(self._body)


class _FakeCtx:
    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _member(combined):
    return combined["detail"][agent_loop._BATCH_RESULTS_KEY][0]


def test_compressed_context_keeps_the_sources_ledger():
    bible_key = normalize_url("bible://nkjv/isaiah-9-2-3")
    web_key = normalize_url("https://example.com/guide")
    sources = {
        bible_key: "The people who walked in darkness have seen a great light.",
        web_key: "A fetched guide.",
    }
    source_files = {
        bible_key: ".sources/abc-isaiah-9-2-3.txt",
        web_key: ".sources/def-guide.txt",
    }
    entries = [f"Step {i}: SomeRequest -> ok" for i in range(1, 30)]

    summary, recent = agent_loop.compress_action_log(
        entries,
        sources=sources,
        source_files=source_files,
        threshold=10,
        keep_recent=2,
    )

    assert "Sources already fetched" in summary
    assert f"{bible_key} -> .sources/abc-isaiah-9-2-3.txt" in summary
    assert f"{web_key} -> .sources/def-guide.txt" in summary
    assert len(recent.splitlines()) == 2


@pytest.mark.asyncio
async def test_repeat_bible_read_returns_the_saved_copy_without_a_network_call(monkeypatch):
    key = normalize_url("bible://nkjv/isaiah-9-2-3")
    sources = {key: "The people who walked in darkness have seen a great light."}
    source_files = {key: ".sources/abc-isaiah-9-2-3.txt"}
    client = _FakeClient()
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeCtx(client))

    combined = await agent_loop._execute_read_only_group(
        [
            {
                "action": "BibleRequest",
                "payload": {"action": "read", "ref": "Isaiah 9:2-3", "version": "NKJV"},
            }
        ],
        user_context={"user": "alice"},
        workspace_id=None,
        sources=sources,
        source_files=source_files,
        source_steps={key: 4},
    )
    result = _member(combined)

    assert client.calls == []
    assert result["status"] == "SUCCESS"
    assert "Already fetched at step 4" in result["message"]
    assert ".sources/abc-isaiah-9-2-3.txt" in result["message"]
    assert "walked in darkness" in result["message"]
    assert result["detail"]["reused_source"] is True


@pytest.mark.asyncio
async def test_repeat_web_read_returns_the_saved_copy_without_a_network_call(monkeypatch):
    url = "https://example.com/guide"
    key = normalize_url(url)
    sources = {key: "A fetched guide about the topic."}
    source_files = {key: ".sources/def-guide.txt"}
    client = _FakeClient()
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeCtx(client))

    combined = await agent_loop._execute_read_only_group(
        [{"action": "WebReadRequest", "payload": {"url": url}}],
        user_context={"user": "alice"},
        workspace_id=None,
        sources=sources,
        source_files=source_files,
    )
    result = _member(combined)

    assert client.calls == []
    assert result["detail"]["reused_source"] is True
    assert ".sources/def-guide.txt" in result["message"]
    assert "A fetched guide" in result["message"]


@pytest.mark.asyncio
async def test_a_different_reference_still_fetches(monkeypatch):
    key = normalize_url("bible://nkjv/isaiah-9-2-3")
    sources = {key: "Already fetched verse."}
    client = _FakeClient(
        {
            "status": "SUCCESS",
            "message": "For God so loved the world",
            "detail": {"ref": "John 3:16", "version": "NKJV"},
        }
    )
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeCtx(client))

    combined = await agent_loop._execute_read_only_group(
        [
            {
                "action": "BibleRequest",
                "payload": {"action": "read", "ref": "John 3:16", "version": "NKJV"},
            }
        ],
        user_context={"user": "alice"},
        workspace_id=None,
        sources=sources,
        source_files={key: ".sources/abc-isaiah-9-2-3.txt"},
    )
    result = _member(combined)

    assert len(client.calls) == 1
    assert client.calls[0]["url"].endswith("/execute/bible")
    assert "For God so loved the world" in result["message"]


def test_host_fails_fast_after_two_failures_and_success_resets():
    health = agent_loop.HostHealth()
    url = "https://slow.example/page"
    timeout = {
        "status": "ERROR",
        "message": "Web read failed: Page.goto: Timeout 30000ms exceeded.",
    }

    health.observe([url], timeout)
    assert health.failures("slow.example") == 1
    assert health.blocked_host([url]) is None

    health.observe([url], timeout)
    assert health.failures("slow.example") == 2
    assert health.blocked_host(["https://slow.example/other"]) == "slow.example"
    refusal = health.refusal("webreadrequest", "slow.example")
    assert "host slow.example failed twice this mission; use another source" in refusal["message"]
    assert refusal["detail"]["host_unhealthy"] is True

    other = agent_loop.HostHealth()
    other.observe([url], timeout)
    other.observe([url], {"status": "SUCCESS", "message": "ok"})
    assert other.failures("slow.example") == 0
    assert other.blocked_host([url]) is None


def test_internal_hosts_are_never_treated_as_dead():
    assert agent_loop.is_internal_host("localhost")
    assert agent_loop.is_internal_host("gateway")
    assert agent_loop.is_internal_host("homeassistant.local")
    assert agent_loop.is_internal_host("192.168.1.20")
    assert agent_loop.is_internal_host("127.0.0.1")
    assert not agent_loop.is_internal_host("example.com")

    health = agent_loop.HostHealth()
    failure = {"status": "ERROR", "message": "connection refused"}
    for _ in range(3):
        health.observe(["http://homeassistant:8123/api"], failure)
    assert health.blocked_host(["http://homeassistant:8123/api"]) is None


@pytest.mark.asyncio
async def test_blocked_host_batch_member_fails_fast_without_a_request(monkeypatch):
    health = agent_loop.HostHealth()
    timeout = {"status": "ERROR", "message": "Timed out"}
    health.observe(["https://slow.example/a"], timeout)
    health.observe(["https://slow.example/b"], timeout)

    client = _FakeClient()
    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: _FakeCtx(client))

    combined = await agent_loop._execute_read_only_group(
        [{"action": "WebReadRequest", "payload": {"url": "https://slow.example/c"}}],
        user_context={"user": "alice"},
        workspace_id=None,
        host_health=health,
    )
    result = _member(combined)

    assert client.calls == []
    assert "host slow.example failed twice this mission" in result["message"]
    assert result["detail"]["host_unhealthy"] is True
