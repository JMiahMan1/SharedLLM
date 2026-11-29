"""A dead URL is resolved by walking its path, not by guessing the best route.

The live case (#336/#337) is ``music-assistant/server`` at a ref that does not
exist: ``v2.10.9`` instead of ``2.10.9``, with ``src/music_assistant/server/
managers/player_ctrl.py`` requested while the code lives at ``music_assistant/
controllers/players/controller.py``. The walk fixes the ref, skips the extra
``src``/``server`` levels, maps ``managers`` to ``controllers``, and finally
finds the file inside the closest directory.
"""

from __future__ import annotations

import json
import re
import time
from urllib.parse import unquote

import pytest

from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebReadRequest

OWNER = "music-assistant"
REPO = "server"
REQUESTED_REF = "v2.10.9"
REF = "2.10.9"
REQUESTED = f"https://github.com/{OWNER}/{REPO}/blob/{REQUESTED_REF}/src/music_assistant/server/managers/player_ctrl.py"
CONTROLLER = "music_assistant/controllers/players/controller.py"
CONTROLLER_RAW = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/{REF}/{CONTROLLER}"
BODY = "\n".join(f"line {number}" for number in range(1, 21))
LIVE_TRAIL = (
    "ref v2.10.9 not found -> 2.10.9; "
    "'src' not found at repo root -> skipped; "
    "'server' not in music_assistant/ -> skipped; "
    "'managers' -> closest 'controllers'; "
    "'player_ctrl.py' -> 'players/controller.py'"
)


def _req(url: str = REQUESTED, github_token: str | None = None) -> WebReadRequest:
    return WebReadRequest(
        user_context=UserContext(user="tester", github_token=github_token),
        url=url,
    )


def _entries(*names: str) -> list[dict]:
    entries = []
    for name in names:
        kind = "dir" if "." not in name else "file"
        entries.append({"name": name, "type": kind, "path": name})
    return entries


@pytest.fixture(autouse=True)
def _clean_caches(monkeypatch):
    browser._github_suggestion_cache.clear()
    browser._github_tree_cache.clear()
    browser._github_branch_cache.clear()
    browser._github_ref_cache.clear()
    browser._github_contents_cache.clear()
    browser._github_ref_names_cache.clear()
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)


class _Github:
    """Canned contents/tags/tree API; every path answers what the test lists."""

    def __init__(
        self,
        *,
        contents: dict[tuple[str, str], object] | None = None,
        tags: list[str] | None = None,
        tree: list[str] | None = None,
        default_branch: str = "main",
    ) -> None:
        self.contents = contents or {}
        self.tags = tags or []
        self.tree = tree or []
        self.default_branch = default_branch
        self.calls: list[tuple[str, str]] = []
        self.tokens: list[str | None] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append((method, url))
        self.tokens.append(token)
        if "/git/trees/" in url:
            return 200, json.dumps({"tree": [{"type": "blob", "path": path} for path in self.tree]}).encode()
        if re.search(r"/tags(?:\?|$)", url):
            return 200, json.dumps([{"name": name} for name in self.tags]).encode()
        if re.search(r"/branches(?:\?|$)", url):
            return 200, json.dumps([{"name": self.default_branch}]).encode()
        if "/contents" in url:
            match = re.search(r"/repos/([^/]+)/([^/]+)/contents(?:/(.*?))?\?ref=(.*)$", url)
            if not match:
                return 404, b"{}"
            path = unquote(match.group(3) or "").strip("/")
            ref = unquote(match.group(4))
            answer = self.contents.get((ref, path), 404)
            if isinstance(answer, int):
                return answer, b"{}"
            return 200, json.dumps(answer).encode()
        if url.rstrip("/").endswith(f"/repos/{OWNER}/{REPO}"):
            return 200, json.dumps({"default_branch": self.default_branch}).encode()
        return 404, b"{}"


def _patch_fetch(
    monkeypatch,
    files: dict[str, str] | None = None,
    pages: dict[str, str] | None = None,
) -> list[str]:
    files = files or {}
    pages = pages or {}
    calls: list[str] = []

    async def fake_fetch(url: str, *, cookies=None):
        calls.append(url)
        if url in files:
            return browser.FetchedDocument(url, 200, "text/plain; charset=utf-8", files[url].encode(), url.rsplit("/", 1)[-1])
        if url in pages:
            return browser.FetchedDocument(url, 200, "text/html; charset=utf-8", pages[url].encode(), "page")
        return browser.FetchedDocument(url, 404, "text/plain", b"404: Not Found", None)

    monkeypatch.setattr(browser, "_fetch_document", fake_fetch)
    return calls


def _live_contents() -> dict[tuple[str, str], object]:
    return {
        (REQUESTED_REF, ""): 404,
        (REF, ""): _entries("music_assistant", "README.md"),
        (REF, "src/music_assistant/server/managers"): 404,
        (REF, "music_assistant"): _entries("controllers", "cli", "__init__.py"),
        (REF, "music_assistant/controllers"): _entries("players", "groups.py"),
    }


async def test_the_live_case_walks_to_the_controller_file(monkeypatch):
    calls = _patch_fetch(monkeypatch, {CONTROLLER_RAW: BODY})
    github = _Github(
        contents=_live_contents(),
        tags=[REF, "2.10.8"],
        tree=[
            CONTROLLER,
            "music_assistant/controllers/players/protocol_linking.py",
            "music_assistant/controllers/groups.py",
        ],
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req())

    assert result.status == "SUCCESS"
    assert result.detail["requested_url"] == REQUESTED
    assert result.detail["resolved_url"] == CONTROLLER_RAW
    assert result.detail["resolution"] == LIVE_TRAIL
    assert result.detail["extraction"] == "github_raw_autoresolve"
    assert "5| line 5" in result.detail["content"]
    assert LIVE_TRAIL in result.message
    assert CONTROLLER_RAW in calls
    # The whole walk stays inside its request budget.
    assert len(github.calls) + len(calls) <= browser._PATH_WALK_MAX_REQUESTS


async def test_a_file_inside_the_same_named_directory_is_read(monkeypatch):
    owner_repo = "Sendspin-Protocol/aiosendspin"
    requested = f"https://github.com/{owner_repo}/blob/main/src/aiosendspin/server.py"
    raw = f"https://raw.githubusercontent.com/{owner_repo}/main/aiosendspin/server/server.py"
    calls = _patch_fetch(monkeypatch, {raw: BODY})
    github = _Github(
        contents={
            ("main", ""): _entries("aiosendspin", "README.md"),
            ("main", "aiosendspin"): _entries("server", "client.py"),
        },
        tree=[
            "aiosendspin/server/server.py",
            "aiosendspin/client.py",
            "tests/server/test_multi_server.py",
        ],
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested))

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == raw
    assert result.detail["resolution"] == ("'src' not found at repo root -> skipped; 'server.py' -> 'server/server.py'")
    assert "5| line 5" in result.detail["content"]
    assert raw in calls


async def test_a_valid_path_at_the_fixed_ref_is_read_directly(monkeypatch):
    requested_path = "music_assistant/controllers/players/player.py"
    requested = f"https://github.com/{OWNER}/{REPO}/blob/{REQUESTED_REF}/{requested_path}"
    raw = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/{REF}/{requested_path}"
    _patch_fetch(monkeypatch, {raw: BODY})
    github = _Github(
        contents={
            (REQUESTED_REF, ""): 404,
            (REF, ""): _entries("music_assistant", "README.md"),
        },
        tags=[REF],
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested))

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == raw
    assert result.detail["resolution"] == "ref v2.10.9 not found -> 2.10.9"


async def test_an_extra_segment_is_skipped(monkeypatch):
    requested = f"https://github.com/{OWNER}/{REPO}/blob/main/src/pkg/controller.py"
    raw = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main/pkg/controller.py"
    calls = _patch_fetch(monkeypatch, {raw: BODY})
    github = _Github(
        contents={
            ("main", ""): _entries("pkg", "README.md"),
            ("main", "src/pkg"): 404,
            ("main", "pkg"): _entries("controller.py"),
        }
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested))

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == raw
    assert result.detail["resolution"] == "'src' not found at repo root -> skipped"
    assert raw in calls


async def test_an_abbreviation_matches_the_full_name(monkeypatch):
    requested = f"https://github.com/{OWNER}/{REPO}/blob/main/pkg/ctrl.py"
    raw = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main/pkg/controller.py"
    _patch_fetch(monkeypatch, {raw: BODY})
    github = _Github(
        contents={
            ("main", ""): _entries("pkg", "README.md"),
            ("main", "pkg"): _entries("controller.py"),
        }
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested))

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == raw
    assert result.detail["resolution"] == "'ctrl.py' -> closest 'controller.py'"


async def test_an_ordinary_site_walks_its_own_links(monkeypatch):
    requested = "https://example.test/docs/guides/intro"
    listing = "https://example.test/docs/guides/"
    guide = "https://example.test/docs/guides/intro-guide"
    long_text = "This guide explains the path walk in detail. " * 20
    _patch_fetch(
        monkeypatch,
        pages={
            listing: (
                "<html><head><title>Guides</title></head><body>"
                '<a href="/docs/guides/intro-guide">Intro</a>'
                '<a href="/docs/guides/unrelated">Unrelated</a>'
                f"<p>{long_text}</p></body></html>"
            ),
            guide: (f"<html><head><title>Intro guide</title></head><body><p>{long_text}</p></body></html>"),
        },
    )

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == guide
    assert result.detail["resolution"] == "'intro' -> closest 'intro-guide'"
    assert result.detail["title"] == "Intro guide"


async def test_budget_exhaustion_returns_an_error_with_walk_candidates(monkeypatch):
    requested = f"https://github.com/{OWNER}/{REPO}/blob/main/pkg/player_ctrl.py"
    _patch_fetch(monkeypatch, {})  # every raw fetch is a 404
    github = _Github(
        contents={
            ("main", ""): _entries("pkg", "README.md"),
            ("main", "pkg"): _entries(
                "player_controller.py",
                "player.py",
                "players.py",
            ),
        },
        tree=[
            "pkg/player_controller.py",
            "pkg/player.py",
            "pkg/players.py",
        ],
    )
    monkeypatch.setattr(browser, "_github_http", github)
    # Three calls are enough to prove the walk stops when its budget is gone.
    monkeypatch.setattr(browser, "_PATH_WALK_MAX_REQUESTS", 3)

    result = await browser._http_status_result(_req(requested), 404)

    assert result.status == "ERROR"
    assert result.detail["dead_page"] is True
    assert 1 <= len(result.detail["suggestions"]) <= 3
    assert "Did you mean:" in result.message


async def test_the_walk_sends_the_users_github_token(monkeypatch):
    requested = f"https://github.com/{OWNER}/{REPO}/blob/main/pkg/ctrl.py"
    raw = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main/pkg/controller.py"
    _patch_fetch(monkeypatch, {raw: BODY})
    github = _Github(
        contents={
            ("main", ""): _entries("pkg"),
            ("main", "pkg"): _entries("controller.py"),
        }
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested, github_token="user-secret"))

    assert result.status == "SUCCESS"
    assert result.detail["resolution"] == "'ctrl.py' -> closest 'controller.py'"
    assert github.tokens
    assert all(token == "user-secret" for token in github.tokens)


class _RateLimitedGithub:
    """GitHub answers every API call with an exhausted rate limit."""

    def __init__(self, reset: int = 1893456000) -> None:
        self.reset = reset
        self.calls: list[str] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append(url)
        headers = {
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": str(self.reset),
        }
        return 403, b'{"message":"API rate limit exceeded for 203.0.113.7."}', headers


async def test_a_rate_limited_walk_tries_the_raw_fallbacks(monkeypatch):
    requested = f"https://github.com/{OWNER}/{REPO}/blob/v1.2.3/src/pkg/file.py"
    raw = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main/src/pkg/file.py"
    calls = _patch_fetch(monkeypatch, {raw: BODY})
    github = _RateLimitedGithub()
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested))

    assert result.status == "SUCCESS"
    assert result.detail["resolved_url"] == raw
    assert result.detail["resolution"] == "ref v1.2.3 not found -> main"
    assert raw in calls
    assert len(github.calls) + len(calls) <= browser._PATH_WALK_MAX_REQUESTS


async def test_a_rate_limited_walk_says_when_github_resets(monkeypatch):
    requested = f"https://github.com/{OWNER}/{REPO}/blob/v1.2.3/src/pkg/file.py"
    _patch_fetch(monkeypatch, {})  # every raw fallback is a 404
    github = _RateLimitedGithub()
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req(requested))

    assert result.status == "ERROR"
    assert "URL not found" in result.message
    assert "rate-limited until 2030-01-01 00:00 UTC" in result.message
    assert "deeper path walk could not run" in result.message
    assert result.detail["rate_limited"] is True


async def test_a_rate_limited_response_is_not_cached_as_missing(monkeypatch):
    responses = [
        (
            403,
            b'{"message":"API rate limit exceeded"}',
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1893456000"},
        ),
        (200, json.dumps(_entries("pkg")).encode(), {}),
    ]
    calls: list[str] = []

    async def fake(method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(browser, "_github_http", fake)
    budget = browser._WalkBudget(time.monotonic() + 5)

    with pytest.raises(browser._GithubRateLimited):
        await browser._github_contents(OWNER, REPO, "main", "", None, budget)

    key = (OWNER, REPO, "main", "")
    assert key not in browser._github_contents_cache

    status, data = await browser._github_contents(OWNER, REPO, "main", "", None, budget)
    assert status == 200
    assert data == _entries("pkg")
    assert len(calls) == 2
