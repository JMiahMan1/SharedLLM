"""A 404 inside the right GitHub repo suggests the file that actually exists.

The old "did you mean" lookup only fixed a wrong owner: it searched for another
repository with the same name. When the owner and repo were right but the path had
moved (music-assistant/server v2.10.9 has no ``managers/player_ctrl.py``), the
model got a bare 404 and kept re-requesting it. The public repo tree is enough to
name similar existing files, with no token and never at the cost of the read.
"""

from __future__ import annotations

import json

from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebReadRequest

OWNER = "music-assistant"
REPO = "server"
REF = "v2.10.9"
DEAD_URL = (
    f"https://github.com/{OWNER}/{REPO}/blob/{REF}/"
    "src/music_assistant/server/managers/player_ctrl.py"
)
RAW_PREFIX = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/{REF}/"
TREE = [
    {"type": "tree", "path": "src/music_assistant/server/controllers"},
    {"type": "blob", "path": "src/music_assistant/server/controllers/players.py"},
    {"type": "blob", "path": "src/music_assistant/server/controllers/player_controller.py"},
    {"type": "blob", "path": "src/music_assistant/server/controllers/groups.py"},
    {"type": "blob", "path": "tests/test_players.py"},
]


def _req(*, token: str | None = None) -> WebReadRequest:
    return WebReadRequest(
        user_context=UserContext(user="tester", github_token=token),
        url=DEAD_URL,
    )


class _FakeGithub:
    """Canned GitHub HTTP: no repo-name matches, one repo tree."""

    def __init__(self, tree: list[dict] | None = None, *, fail: bool = False) -> None:
        self.tree = TREE if tree is None else tree
        self.fail = fail
        self.calls: list[tuple[str, str, str | None]] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append((method, url, token))
        if self.fail:
            raise OSError("github is down")
        if "/search/repositories" in url:
            return 200, json.dumps({"items": []}).encode()
        if "/git/trees/" in url:
            return 200, json.dumps({"tree": self.tree}).encode()
        return 404, b""


def _install(monkeypatch, fake: _FakeGithub) -> _FakeGithub:
    browser._github_suggestion_cache.clear()
    browser._github_tree_cache.clear()
    browser._github_ref_cache.clear()
    browser._github_contents_cache.clear()
    browser._github_ref_names_cache.clear()
    monkeypatch.setattr(browser, "_github_http", fake)
    return fake


def test_moved_filename_in_the_right_repo_is_suggested() -> None:
    paths = browser.rank_moved_paths(
        "src/music_assistant/server/managers/player_ctrl.py",
        [item["path"] for item in TREE],
    )

    assert paths[0] == "src/music_assistant/server/controllers/players.py"
    assert "src/music_assistant/server/controllers/player_controller.py" in paths
    assert "src/music_assistant/server/controllers/groups.py" not in paths


def test_an_identical_filename_wins_over_a_similar_one() -> None:
    paths = browser.rank_moved_paths(
        "src/a/widgets.py",
        [
            "src/b/widget_controller.py",
            "src/c/widgets.py",
            "totally/unrelated.py",
        ],
    )

    assert paths[0] == "src/c/widgets.py"


async def test_dead_path_in_the_right_repo_returns_raw_urls_at_the_same_ref(monkeypatch) -> None:
    _install(monkeypatch, _FakeGithub())

    suggestions = await browser._github_suggestions_for_url(DEAD_URL, _req())

    urls = [item["url"] for item in suggestions]
    assert urls[0] == RAW_PREFIX + "src/music_assistant/server/controllers/players.py"
    assert RAW_PREFIX + "src/music_assistant/server/controllers/player_controller.py" in urls
    assert all(url.startswith(RAW_PREFIX) for url in urls)
    assert len(urls) <= 3


async def test_suggestions_are_rendered_as_did_you_mean(monkeypatch) -> None:
    _install(monkeypatch, _FakeGithub())
    suggestions = await browser._github_suggestions_for_url(DEAD_URL, _req())

    result = browser._dead_page_result(_req(), 404, suggestions)

    assert result.status == "ERROR"
    assert result.detail["suggestions"] == suggestions
    assert "Did you mean: " + RAW_PREFIX + "src/music_assistant/server/controllers/players.py" in (
        result.message
    )


async def test_tree_lookup_failure_keeps_the_plain_404(monkeypatch) -> None:
    _install(monkeypatch, _FakeGithub(fail=True))

    result = await browser._http_status_result(_req(), 404)

    assert result.status == "ERROR"
    assert "URL not found (404)" in result.message
    assert "Did you mean" not in result.message
    assert "suggestions" not in result.detail


async def test_repo_tree_is_cached_per_owner_repo_ref(monkeypatch) -> None:
    fake = _install(monkeypatch, _FakeGithub())

    first = await browser._github_repo_tree(OWNER, REPO, REF, None)
    second = await browser._github_repo_tree(OWNER, REPO, REF, None)

    assert first == second
    assert len(first) == 4
    tree_calls = [url for _, url, _ in fake.calls if "/git/trees/" in url]
    assert len(tree_calls) == 1


async def test_the_callers_github_token_is_used_for_the_tree(monkeypatch) -> None:
    fake = _install(monkeypatch, _FakeGithub())

    await browser._github_suggestions_for_url(DEAD_URL, _req(token="caller-token"))

    assert any(token == "caller-token" for _, url, token in fake.calls if "/git/trees/" in url)
