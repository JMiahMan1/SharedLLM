"""A code question that names a GitHub repo searches GitHub before the web.

The web engines answer "music-assistant server 2.10.9 universal player" with
YouTube and Wikipedia. When the query names a repo, code search (with a token) or
repository search plus the repo tree (without one) is the useful answer and must
lead the result list.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from services.execution.handlers import browser
from services.execution.schemas import ExecutionResult, UserContext, WebSearchRequest

QUERY = "music-assistant/server 2.10.9 universal player available protocol player"
REPO_FULL = "music-assistant/server"
TREE = {
    "tree": [
        {"type": "blob", "path": "music_assistant/server/controllers/players.py"},
        {"type": "blob", "path": "music_assistant/server/controllers/groups.py"},
        {"type": "blob", "path": "music_assistant/server/controllers/config.py"},
    ]
}


def _req(query: str = QUERY, *, token: str | None = None) -> WebSearchRequest:
    return WebSearchRequest(
        user_context=UserContext(user="tester", github_token=token),
        query=query,
    )


@pytest.fixture(autouse=True)
def _no_ambient_github(monkeypatch):
    """Only a token the caller passes may reach the mocked GitHub calls."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    browser._github_tree_cache.clear()


class _FakeGithub:
    def __init__(self, *, code_hits: list[dict] | None = None) -> None:
        self.code_hits = code_hits or []
        self.calls: list[tuple[str, str, str | None]] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append((method, url, token))
        if "/search/code" in url:
            return 200, json.dumps({"items": self.code_hits}).encode()
        if "/search/repositories" in url:
            return 200, json.dumps({"items": [{
                "full_name": REPO_FULL,
                "html_url": f"https://github.com/{REPO_FULL}",
                "description": "Music Assistant server",
            }]}).encode()
        if url.rstrip("/").endswith(f"/repos/{REPO_FULL}"):
            return 200, json.dumps({"default_branch": "main"}).encode()
        if "/git/trees/" in url:
            return 200, json.dumps(TREE).encode()
        return 404, b""


def test_a_repo_can_be_named_by_slug_or_url() -> None:
    assert browser.github_repo_from_query(QUERY) == ("music-assistant", "server")
    assert browser.github_repo_from_query(
        "https://github.com/music-assistant/server/blob/v2.10.9/src/x.py"
    ) == ("music-assistant", "server")
    assert browser.github_repo_from_query("how do protocol players work") is None


def test_query_words_drop_versions_repo_names_and_filler() -> None:
    words = browser.github_query_words(QUERY)

    assert "player" in words
    assert "universal" in words
    assert "2" not in words
    assert "10" not in words
    assert "music-assistant" not in words
    assert "server" not in words
    assert all(not any(ch.isdigit() for ch in word) for word in words)


async def test_a_token_enables_code_search_in_the_named_repo(monkeypatch) -> None:
    hit = {
        "path": "music_assistant/server/controllers/players.py",
        "html_url": (
            "https://github.com/music-assistant/server/blob/main/"
            "music_assistant/server/controllers/players.py"
        ),
        "repository": {"full_name": REPO_FULL},
    }
    fake = _FakeGithub(code_hits=[hit])
    monkeypatch.setattr(browser, "_github_http", fake)

    results = await browser._github_results_for_search(_req(token="caller-token"))

    assert results[0]["url"] == hit["html_url"]
    assert results[0]["engine"] == "github"
    code_calls = [call for call in fake.calls if "/search/code" in call[1]]
    assert code_calls
    assert code_calls[0][2] == "caller-token"
    assert f"repo:{REPO_FULL}" in code_calls[0][1]


async def test_without_a_token_repository_and_tree_results_lead(monkeypatch) -> None:
    browser._github_tree_cache.clear()
    fake = _FakeGithub()
    monkeypatch.setattr(browser, "_github_http", fake)

    results = await browser._github_results_for_search(_req())

    assert not [call for call in fake.calls if "/search/code" in call[1]]
    urls = [item["url"] for item in results]
    assert urls[0] == f"https://github.com/{REPO_FULL}"
    assert (
        f"https://github.com/{REPO_FULL}/blob/main/music_assistant/server/controllers/players.py"
        in urls
    )
    assert not any("groups.py" in url for url in urls)


async def test_a_github_lookup_failure_leaves_web_search_alone(monkeypatch) -> None:
    async def broken(method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        raise OSError("github is down")

    monkeypatch.setattr(browser, "_github_http", broken)
    asked = _req()
    assert await browser._github_results_for_search(asked) == []

    web = ExecutionResult(
        status="SUCCESS",
        message="normal web answer",
        service="web_search",
        detail={"results": [{"title": "Music", "url": "https://en.wikipedia.org/wiki/Music"}]},
    )
    monkeypatch.setattr(browser, "_searxng_json_search", AsyncMock(return_value=web))

    result = await browser.handle_web_search(asked)

    assert result.status == "SUCCESS"
    assert [item["url"] for item in result.detail["results"]] == [
        "https://en.wikipedia.org/wiki/Music"
    ]


async def test_github_results_come_before_web_results(monkeypatch) -> None:
    github = [
        {
            "title": "players.py — music-assistant/server",
            "url": "https://github.com/music-assistant/server/blob/main/players.py",
            "snippet": "code",
            "engine": "github",
        }
    ]
    monkeypatch.setattr(
        browser, "_github_results_for_search", AsyncMock(return_value=github)
    )
    web = ExecutionResult(
        status="SUCCESS",
        message="normal web answer",
        service="web_search",
        detail={
            "results": [{"title": "YouTube Music", "url": "https://music.youtube.com/"}],
            "formatted_content": "- YouTube Music: https://music.youtube.com/",
        },
    )
    monkeypatch.setattr(browser, "_searxng_json_search", AsyncMock(return_value=web))

    result = await browser.handle_web_search(_req())

    assert [item["url"] for item in result.detail["results"]] == [
        github[0]["url"],
        "https://music.youtube.com/",
    ]
    assert result.message.index(github[0]["url"]) < result.message.index("https://music.youtube.com/")
    assert result.detail["github_results"] == 1
