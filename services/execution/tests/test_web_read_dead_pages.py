"""WebReadRequest must tell the model when a page is dead, and read raw GitHub.

A 404 page used to come back as ``SUCCESS`` ("Successfully read page: File not
found | GitHub"), so a mission kept re-fetching a dead URL and citing the 404
boilerplate. GitHub blob URLs are now read from raw.githubusercontent.com with
line numbers so a report can cite exact lines.
"""

from __future__ import annotations

import json

import pytest

from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebReadRequest

BLOB_URL = "https://github.com/Sendspin/aiosendspin/blob/main/src/sendspin/server.py"
RAW_URL = "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/server.py"


def _req(url: str) -> WebReadRequest:
    return WebReadRequest(user_context=UserContext(user="tester"), url=url)


class _Response:
    def __init__(self, status: int):
        self.status = status


class _Page:
    def __init__(self, *, html: str = "", title: str = "", status: int = 200):
        self._html, self._title, self._status = html, title, status
        self.context = self

    async def add_cookies(self, cookies):
        return None

    async def goto(self, url, **kw):
        return _Response(self._status)

    async def content(self):
        return self._html

    async def title(self):
        return self._title


class _Playwright:
    def __init__(self, page: _Page):
        self.page = page
        self.chromium = self

    async def launch(self, **kw):
        return self

    async def new_page(self):
        return self.page

    async def close(self):
        return None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _patch_page(monkeypatch, page: _Page) -> None:
    fake = _Playwright(page)
    monkeypatch.setattr(browser, "async_playwright", lambda: fake)


def _patch_fetch(monkeypatch, doc: browser.FetchedDocument, seen: list[str] | None = None):
    async def fake_fetch(url: str, *, cookies=None):
        if seen is not None:
            seen.append(url)
        return browser.FetchedDocument(url, doc.status, doc.content_type, doc.data, doc.filename)

    monkeypatch.setattr(browser, "_fetch_document", fake_fetch)


EXPECTED = (
    "URL not found (404): {url}. Do not retry it; find the correct path "
    "(e.g. search the repo, or use raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>)."
)


@pytest.fixture(autouse=True)
def _offline_github(monkeypatch):
    """Never let the dead-page suggestion lookup reach the network in tests."""
    browser._github_suggestion_cache.clear()
    browser._github_contents_cache.clear()
    browser._github_ref_names_cache.clear()

    async def offline(method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        raise RuntimeError("github lookup disabled in tests")

    monkeypatch.setattr(browser, "_github_http", offline)


async def test_origin_http_404_is_an_error_not_a_success(monkeypatch):
    url = "https://example.test/paper.pdf"
    _patch_fetch(monkeypatch, browser.FetchedDocument(url, 404, "text/html", b"missing", "paper.pdf"))

    result = await browser.handle_web_read(_req(url))

    assert result.status == "ERROR"
    assert result.message == EXPECTED.format(url=url)
    assert result.detail["dead_page"] is True


async def test_origin_http_410_is_a_dead_error(monkeypatch):
    url = "https://example.test/gone.pdf"
    _patch_fetch(monkeypatch, browser.FetchedDocument(url, 410, "text/html", b"gone", "gone.pdf"))

    result = await browser.handle_web_read(_req(url))

    assert result.status == "ERROR"
    assert result.message == EXPECTED.format(url=url).replace("(404)", "(410)")
    assert result.detail["http_status"] == 410
    assert result.detail["dead_page"] is True


async def test_origin_http_403_is_access_denied_not_dead(monkeypatch):
    url = "https://example.test/private.pdf"
    _patch_fetch(monkeypatch, browser.FetchedDocument(url, 403, "text/html", b"denied", "private.pdf"))

    result = await browser.handle_web_read(_req(url))

    assert result.status == "ERROR"
    assert result.message == f"Access denied (HTTP 403) for {url}"
    assert result.detail["dead_page"] is False
    assert "Do not retry" not in result.message


async def test_origin_http_429_is_a_temporary_failure(monkeypatch):
    url = "https://example.test/throttled.pdf"
    _patch_fetch(monkeypatch, browser.FetchedDocument(url, 429, "text/html", b"slow down", "throttled.pdf"))

    result = await browser.handle_web_read(_req(url))

    assert result.status == "FAILURE"
    assert result.message == "Temporary error (HTTP 429); you may retry later."
    assert result.detail["dead_page"] is False


async def test_origin_http_503_is_a_temporary_failure(monkeypatch):
    url = "https://example.test/unavailable.pdf"
    _patch_fetch(monkeypatch, browser.FetchedDocument(url, 503, "text/html", b"later", "unavailable.pdf"))

    result = await browser.handle_web_read(_req(url))

    assert result.status == "FAILURE"
    assert result.message == "Temporary error (HTTP 503); you may retry later."
    assert result.detail["dead_page"] is False


async def test_short_raw_python_file_containing_not_found_is_a_success(monkeypatch):
    body = (
        b'def load(path):\n'
        b'    raise FileNotFoundError("not found")\n'
        b"# a short source file, not an error page\n" * 6
    )
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(RAW_URL, 200, "text/plain; charset=utf-8", body, "server.py"),
    )

    result = await browser.handle_web_read(_req(BLOB_URL))

    assert result.status == "SUCCESS"
    assert result.detail["content"].startswith("    1| def load(path):")
    assert 'FileNotFoundError("not found")' in result.detail["content"]


async def test_plain_text_document_with_not_found_content_is_a_success():
    url = "https://example.test/notes.txt"
    doc = browser.FetchedDocument(
        url, 200, "text/plain; charset=utf-8", b'raise FileNotFoundError("not found")', "notes.txt"
    )

    result = await browser._document_result(_req(url), doc)

    assert result.status == "SUCCESS"
    assert 'FileNotFoundError("not found")' in result.detail["content"]


async def test_github_file_not_found_title_is_an_error(monkeypatch):
    url = BLOB_URL
    # A file on GitHub is asked for in its raw form first: never the real GitHub from a test.
    _patch_fetch(monkeypatch, browser.FetchedDocument(url, 404, "text/plain", b"404: Not Found", "server.py"))
    _patch_page(
        monkeypatch,
        _Page(
            html="<html><body>Not the page you are looking for.</body></html>",
            title="File not found \u00b7 GitHub",
        ),
    )

    result = await browser.handle_web_read(_req(url))

    assert result.status == "ERROR"
    assert result.message == EXPECTED.format(url=url)


async def test_short_page_saying_not_found_is_an_error(monkeypatch):
    url = "https://example.test/moved"
    _patch_page(
        monkeypatch,
        _Page(html="<html><body><p>Sorry, page not found.</p></body></html>", title="Example"),
    )

    result = await browser.handle_web_read(_req(url))

    assert result.status == "ERROR"
    assert "Do not retry it" in result.message


async def test_a_normal_short_page_is_still_a_success(monkeypatch):
    url = "https://example.test/hello"
    _patch_page(monkeypatch, _Page(html="<html><body><p>Hello world.</p></body></html>", title="Hello"))

    result = await browser.handle_web_read(_req(url))

    assert result.status == "SUCCESS"
    assert result.detail["title"] == "Hello"


async def test_playwright_http_404_is_an_error(monkeypatch):
    url = "https://example.test/gone"
    _patch_page(
        monkeypatch,
        _Page(html="<html><body><h1>404</h1></body></html>", title="404", status=404),
    )

    result = await browser.handle_web_read(_req(url))

    assert result.status == "ERROR"
    assert result.message == EXPECTED.format(url=url)


async def test_github_blob_is_fetched_raw_with_numbered_lines(monkeypatch):
    seen: list[str] = []
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(RAW_URL, 200, "text/plain", b"first = 1\nsecond = 2\n", "server.py"),
        seen,
    )

    result = await browser.handle_web_read(_req(BLOB_URL))

    assert seen == [RAW_URL]
    assert result.status == "SUCCESS"
    assert result.detail["url"] == BLOB_URL
    assert result.detail["raw_url"] == RAW_URL
    assert result.detail["content"] == "    1| first = 1\n    2| second = 2"
    assert result.detail["line_count"] == 2
    assert result.detail["extraction"] == "github_raw"


async def test_github_blob_raw_404_is_an_error(monkeypatch):
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(RAW_URL, 404, "text/plain", b"404: Not Found", "server.py"),
    )

    result = await browser.handle_web_read(_req(BLOB_URL))

    assert result.status == "ERROR"
    assert result.message == EXPECTED.format(url=BLOB_URL)


# --------------------------------------------- GitHub "did you mean" on 404

GUESSED_URL = (
    "https://github.com/Sendspin-Protocol/aiosendspin/blob/main/src/aiosendspin/server.py"
)
REAL_URL = "https://github.com/Sendspin/aiosendspin/blob/main/src/aiosendspin/server.py"
REAL_RAW = (
    "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/aiosendspin/server.py"
)


class _FakeGithub:
    """Stand-in for ``browser._github_http`` with canned API answers."""

    def __init__(self, items, heads=None, code=None):
        self.items = items
        self.heads = heads or {}
        self.code = code or []
        self.calls: list[str] = []

    async def __call__(self, method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        self.calls.append(url)
        if url.startswith(f"{browser._GITHUB_API}/search/repositories"):
            body = {"items": self.items}
        elif url.startswith(f"{browser._GITHUB_API}/search/code"):
            body = {"items": self.code}
        elif method == "HEAD":
            return self.heads.get(url, 404), b""
        else:
            return 404, b""
        return 200, json.dumps(body).encode()


def _repo_item(full_name: str, *, default_branch: str = "main", stars: int = 5) -> dict:
    owner, name = full_name.split("/", 1)
    return {
        "name": name,
        "full_name": full_name,
        "default_branch": default_branch,
        "stargazers_count": stars,
        "owner": {"login": owner},
    }


async def test_guessed_org_suggests_the_real_owner_on_the_same_path(monkeypatch):
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(
            "https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/main/x",
            404,
            "text/plain",
            b"not found",
            None,
        ),
    )
    fake = _FakeGithub(
        [_repo_item("Sendspin/aiosendspin")],
        heads={REAL_RAW: 200},
    )
    monkeypatch.setattr(browser, "_github_http", fake)

    result = await browser.handle_web_read(_req(GUESSED_URL))

    assert result.status == "ERROR"
    assert result.detail["suggestions"] == [
        {"url": REAL_URL, "reason": "same path in Sendspin/aiosendspin"}
    ]
    assert result.message.startswith(EXPECTED.format(url=GUESSED_URL))
    assert f"Did you mean: {REAL_URL} (same path in Sendspin/aiosendspin)" in result.message


async def test_moved_path_suggests_the_default_branch(monkeypatch):
    moved = "https://github.com/Sendspin-Protocol/aiosendspin/blob/v9/src/sendspin/server.py"
    default_url = "https://github.com/Sendspin/aiosendspin/blob/main/src/sendspin/server.py"
    default_raw = (
        "https://raw.githubusercontent.com/Sendspin/aiosendspin/main/src/sendspin/server.py"
    )
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(
            "https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/v9/x",
            404,
            "text/plain",
            b"not found",
            None,
        ),
    )
    fake = _FakeGithub(
        [_repo_item("Sendspin/aiosendspin")],
        heads={default_raw: 200},  # same ref v9 is absent; default branch has it
    )
    monkeypatch.setattr(browser, "_github_http", fake)

    result = await browser.handle_web_read(_req(moved))

    assert result.detail["suggestions"] == [
        {
            "url": default_url,
            "reason": "Sendspin/aiosendspin has this path on its default branch (main)",
        }
    ]
    assert f"Did you mean: {default_url}" in result.message


async def test_github_api_failure_returns_the_plain_404_message(monkeypatch):
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(
            "https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/main/x",
            404,
            "text/plain",
            b"not found",
            None,
        ),
    )

    async def broken(method, url, token, *, timeout=browser._GITHUB_LOOKUP_TIMEOUT_S):
        raise OSError("github is down")

    monkeypatch.setattr(browser, "_github_http", broken)

    result = await browser.handle_web_read(_req(GUESSED_URL))

    assert result.status == "ERROR"
    assert result.message == EXPECTED.format(url=GUESSED_URL)
    assert "suggestions" not in result.detail


async def test_suggestion_lookups_are_cached(monkeypatch):
    _patch_fetch(
        monkeypatch,
        browser.FetchedDocument(
            "https://raw.githubusercontent.com/Sendspin-Protocol/aiosendspin/main/x",
            404,
            "text/plain",
            b"not found",
            None,
        ),
    )
    fake = _FakeGithub([_repo_item("Sendspin/aiosendspin")], heads={REAL_RAW: 200})
    monkeypatch.setattr(browser, "_github_http", fake)

    await browser.handle_web_read(_req(GUESSED_URL))
    calls_after_first = len(fake.calls)
    await browser.handle_web_read(_req(GUESSED_URL))

    assert calls_after_first > 0
    assert len(fake.calls) == calls_after_first
