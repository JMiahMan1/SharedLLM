"""A dead GitHub read resolves the ref before it searches for the moved file.

Live case (merged in #336): the requested ``v2.10.9`` tag did not exist, while
``2.10.9`` did, and the player code lived under ``controllers/players`` rather
than ``managers``. The old resolver tried the ``v``-toggle with the same wrong
path, then did the tree lookup only at the requested (missing) ref, so the two
fixes never met. The ref is now resolved first and every later step uses it.
"""

from __future__ import annotations

import json
from urllib.parse import unquote

import pytest

from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebReadRequest

OWNER = "music-assistant"
REPO = "server"
REQUESTED = (
    f"https://github.com/{OWNER}/{REPO}/blob/v2.10.9/"
    "src/music_assistant/server/managers/player_ctrl.py"
)
MOVED_PATH = "music_assistant/controllers/players/player.py"
MOVED_RAW = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/2.10.9/{MOVED_PATH}"
BODY = "\n".join(f"line {number}" for number in range(1, 21))


class _FakeGithub:
    """Canned GitHub HTTP: only the refs found in ``refs`` exist."""

    def __init__(self, refs: set[str], trees: dict[str, list[str]]) -> None:
        self.refs = refs
        self.trees = trees
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append((method, url))
        if "/commits/" in url:
            ref = unquote(url.rsplit("/commits/", 1)[1])
            if ref in self.refs:
                return 200, json.dumps({"sha": "0" * 40}).encode()
            return 404, b"{}"
        if "/git/trees/" in url:
            ref = unquote(url.split("/git/trees/", 1)[1].split("?", 1)[0])
            tree = self.trees.get(ref)
            if tree is not None:
                return 200, json.dumps(
                    {"tree": [{"type": "blob", "path": path} for path in tree]}
                ).encode()
            return 404, b"{}"
        if "/search/repositories" in url:
            return 200, json.dumps({"items": []}).encode()
        if url.rstrip("/").endswith(f"/repos/{OWNER}/{REPO}"):
            return 200, json.dumps({"default_branch": "main"}).encode()
        return 404, b"{}"


def _req() -> WebReadRequest:
    return WebReadRequest(user_context=UserContext(user="tester"), url=REQUESTED)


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
            return browser.FetchedDocument(
                url, 200, "text/plain; charset=utf-8", contents[url].encode(), "player.py"
            )
        return browser.FetchedDocument(url, 404, "text/plain", b"404: Not Found", "player.py")

    monkeypatch.setattr(browser, "_fetch_document", fake_fetch)
    return calls


async def test_missing_v_ref_is_fixed_before_the_moved_file_is_searched(monkeypatch):
    calls = _patch_fetch(monkeypatch, {MOVED_RAW: BODY})
    github = _FakeGithub(
        refs={"2.10.9", "main"},
        trees={
            "2.10.9": [
                MOVED_PATH,
                "music_assistant/controllers/players/player_controller.py",
                "music_assistant/controllers/groups.py",
            ]
        },
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser.handle_web_read(_req())

    assert result.status == "SUCCESS"
    assert result.detail["requested_url"] == REQUESTED
    assert result.detail["resolved_url"] == MOVED_RAW
    # Both fixes are reported: the tag changed and the file moved.
    assert "ref v2.10.9 not found -> 2.10.9" in result.message
    assert f"file moved to {MOVED_PATH}" in result.message
    assert "5| line 5" in result.detail["content"]
    assert result.detail["extraction"] == "github_raw_autoresolve"
    # The tree was searched at the real ref, never at the missing tag.
    tree_calls = [url for _, url in github.calls if "/git/trees/" in url]
    assert tree_calls == [
        f"{browser._GITHUB_API}/repos/{OWNER}/{REPO}/git/trees/2.10.9?recursive=1"
    ]
    assert MOVED_RAW in calls


async def test_a_weak_tree_match_is_only_a_suggestion_and_is_not_read(monkeypatch):
    calls = _patch_fetch(monkeypatch, {})
    github = _FakeGithub(
        refs={"2.10.9", "main"},
        trees={
            "2.10.9": [
                "tests/test_players.py",
                "docs/player_guide.md",
                "music_assistant/controllers/groups.py",
            ]
        },
    )
    monkeypatch.setattr(browser, "_github_http", github)

    result = await browser._http_status_result(_req(), 404)

    assert result.status == "ERROR"
    assert result.detail["dead_page"] is True
    assert "Did you mean:" in result.message
    suggested = [item["url"] for item in result.detail["suggestions"]]
    assert suggested == [
        f"https://raw.githubusercontent.com/{OWNER}/{REPO}/2.10.9/tests/test_players.py",
        f"https://raw.githubusercontent.com/{OWNER}/{REPO}/2.10.9/docs/player_guide.md",
    ]
    # Weak matches are named, not fetched: only the raw path variants were tried.
    assert not any("test_players.py" in url or "player_guide.md" in url for url in calls)
    # Suggestions use the ref that exists, not the dead v-prefixed one.
    assert all("/2.10.9/" in url for url in suggested)
