"""A dead WebRead URL is auto-resolved to a working alternative when one exists.

Mission #8 kept re-requesting a GitHub path that does not exist in the tag it
named. The read now tries cheap alternatives itself (raw view, ``v`` ref,
default branch, ``src/``, repo tree, real owner) and returns the first real
content instead of only suggesting it.
"""

from __future__ import annotations

import json

import pytest

from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebReadRequest

BLOB = "https://github.com/acme/repo/blob/v2.10.9/pkg/mod.py"
RAW = "https://raw.githubusercontent.com/acme/repo/v2.10.9/pkg/mod.py"
BODY = "\n".join(f"line {number}" for number in range(1, 21))


def _req(url: str) -> WebReadRequest:
    return WebReadRequest(user_context=UserContext(user="tester"), url=url)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    browser._github_suggestion_cache.clear()
    browser._github_tree_cache.clear()
    browser._github_branch_cache.clear()
    browser._github_ref_cache.clear()
    browser._github_contents_cache.clear()
    browser._github_ref_names_cache.clear()
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)


def _patch_fetch(monkeypatch, contents: dict[str, str]) -> list[str]:
    calls: list[str] = []

    async def fake_fetch(url: str, *, cookies=None):
        calls.append(url)
        if url in contents:
            text = contents[url]
            return browser.FetchedDocument(url, 200, "text/plain", text.encode(), "mod.py")
        return browser.FetchedDocument(url, 404, "text/plain", b"missing", "mod.py")

    monkeypatch.setattr(browser, "_fetch_document", fake_fetch)
    return calls


class _Github:
    def __init__(self, *, tree=None, repos=None, head_ok=()):
        self.tree = tree or []
        self.repos = repos or []
        self.head_ok = set(head_ok)
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append((method, url))
        if "/git/trees/" in url:
            return 200, json.dumps({"tree": self.tree}).encode()
        if "/search/repositories" in url:
            return 200, json.dumps({"items": self.repos}).encode()
        if method == "HEAD" and url in self.head_ok:
            return 200, b""
        if url.rstrip("/").endswith("/repos/acme/repo"):
            return 200, json.dumps({"default_branch": "main"}).encode()
        return 404, b"{}"


async def test_v_prefixed_ref_falls_back_to_the_unprefixed_tag(monkeypatch):
    fixed = "https://raw.githubusercontent.com/acme/repo/2.10.9/pkg/mod.py"
    calls = _patch_fetch(monkeypatch, {fixed: BODY})
    monkeypatch.setattr(browser, "_github_http", _Github())

    result = await browser.handle_web_read(_req(BLOB))

    assert result.status == "SUCCESS"
    assert result.detail["requested_url"] == BLOB
    assert result.detail["resolved_url"] == fixed
    assert "ref v2.10.9 not found -> 2.10.9" in result.message
    assert "Requested URL was not found; read" in result.message
    assert "5| line 5" in result.detail["content"]
    assert calls[0] == RAW and fixed in calls


async def test_a_leading_src_prefix_is_added_when_missing(monkeypatch):
    requested = "https://github.com/acme/repo/blob/v2.10.9/pkg/mod.py"
    fixed = "https://raw.githubusercontent.com/acme/repo/v2.10.9/src/pkg/mod.py"
    _patch_fetch(monkeypatch, {fixed: BODY})
    monkeypatch.setattr(browser, "_github_http", _Github())

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == fixed
    assert "path pkg/mod.py -> src/pkg/mod.py" in result.message


async def test_a_moved_file_is_found_in_the_repo_tree(monkeypatch):
    requested = (
        "https://github.com/acme/repo/blob/v2.10.9/"
        "src/managers/player_ctrl.py"
    )
    fixed = "https://raw.githubusercontent.com/acme/repo/v2.10.9/src/players.py"
    _patch_fetch(monkeypatch, {fixed: BODY})
    github = _Github(tree=[
        {"type": "blob", "path": "src/players.py"},
        {"type": "blob", "path": "src/groups.py"},
    ])
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == fixed
    assert "file moved to src/players.py" in result.message


async def test_a_wrong_owner_is_fixed_by_repository_search(monkeypatch):
    requested = "https://github.com/wrong/repo/blob/main/pkg/mod.py"
    fixed = "https://raw.githubusercontent.com/acme/repo/main/pkg/mod.py"
    _patch_fetch(monkeypatch, {fixed: BODY})
    github = _Github(
        repos=[{
            "full_name": "acme/repo",
            "name": "repo",
            "default_branch": "main",
            "stargazers_count": 10,
        }],
        head_ok={fixed},
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == fixed
    assert "same path in acme/repo" in result.message


async def test_nothing_works_keeps_the_error_and_suggestions(monkeypatch):
    requested = "https://github.com/acme/repo/blob/v2.10.9/src/managers/player_ctrl.py"
    _patch_fetch(monkeypatch, {})
    monkeypatch.setattr(browser, "_github_http", _Github(tree=[
        {"type": "blob", "path": "src/players.py"},
        {"type": "blob", "path": "src/groups.py"},
    ]))

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "ERROR"
    assert result.detail["dead_page"] is True
    assert result.detail["suggestions"]
    assert "Did you mean:" in result.message
    assert "players.py" in result.message


async def test_auto_resolve_stops_at_the_attempt_budget(monkeypatch):
    requested = "https://github.com/acme/repo/blob/v2.10.9/src/managers/player_ctrl.py"
    calls = _patch_fetch(monkeypatch, {})
    monkeypatch.setattr(browser, "_github_http", _Github(tree=[
        {"type": "blob", "path": f"src/players_{number}.py"} for number in range(20)
    ]))

    result = await browser._autoresolve_dead_url(_req(requested))

    assert result is None
    assert len(calls) <= browser._AUTO_RESOLVE_MAX_ATTEMPTS


async def test_an_ordinary_page_tries_a_trailing_slash_variant(monkeypatch):
    requested = "https://example.test/page/"
    fixed = "https://example.test/page"
    _patch_fetch(monkeypatch, {fixed: "the page body"})

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == fixed
    assert "removed the trailing slash" in result.message


async def test_an_ordinary_page_uses_at_most_two_extra_attempts(monkeypatch):
    requested = "https://example.test/page/"
    calls = _patch_fetch(monkeypatch, {})

    result = await browser._autoresolve_dead_url(_req(requested))

    assert result is None
    assert 1 <= len(calls) <= 2
