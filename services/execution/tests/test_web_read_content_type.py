"""WebReadRequest reads a non-HTML response as a whole document, whatever the host.

The response's content type decides the path. Playwright's rendered pages keep
their uncapped markdown as ``full_content`` so saved copies can quote any line.
"""

import pytest

from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebReadRequest

TEXT = "a" * 50_000
PAGE = "page line\n" * 4_000  # 40,000 chars


def _req(url: str) -> WebReadRequest:
    return WebReadRequest(user_context=UserContext(user="tester"), url=url)


class _Response:
    def __init__(self, content_type: str, status: int = 200):
        self.status = status
        self.headers = {"content-type": content_type}


class _Page:
    def __init__(self, content_type: str):
        self._content_type = content_type
        self.context = self

    async def add_cookies(self, cookies):
        return None

    async def goto(self, url, **kw):
        return _Response(self._content_type)

    async def content(self):
        return "<html><body>a web page</body></html>"

    async def title(self):
        return "A web page"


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


@pytest.fixture
def fake_playwright(monkeypatch):
    page = _Page("text/html")
    fake = _Playwright(page)
    monkeypatch.setattr(browser, "async_playwright", lambda: fake)
    return page


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "https://raw.githubusercontent.com/acme/repo/main/notes.txt",
        "https://example.org/src/file.py",
    ],
)
async def test_text_plain_response_uses_the_document_reader_on_any_host(
    monkeypatch, fake_playwright, url
):
    fake_playwright._content_type = "text/plain; charset=utf-8"
    seen: list[str] = []

    async def fake_fetch(fetch_url, *, cookies=None):
        seen.append(fetch_url)
        return browser.FetchedDocument(
            fetch_url, 200, "text/plain; charset=utf-8", TEXT.encode(), "file.txt"
        )

    monkeypatch.setattr(browser, "_fetch_document", fake_fetch)

    result = await browser.handle_web_read(_req(url))

    assert result.status == "SUCCESS", result.message
    assert seen == [url]
    assert result.detail["full_content"] == TEXT
    assert len(result.detail["full_content"]) == 50_000
    assert result.detail["truncated"] is True
    assert result.detail["content"].startswith(TEXT[: browser.WEB_READ_MAX_CHARS])
    assert len(result.detail["content"]) < len(TEXT)


@pytest.mark.asyncio
async def test_html_response_still_uses_the_page_path_and_keeps_full_markdown(
    monkeypatch, fake_playwright
):
    monkeypatch.setattr(
        browser, "_html_to_markdown", lambda html, url, title: (PAGE, "test extraction")
    )

    async def no_document_fetch(*args, **kwargs):
        raise AssertionError("an HTML page must not go through the document reader")

    monkeypatch.setattr(browser, "_fetch_document", no_document_fetch)

    result = await browser.handle_web_read(_req("https://example.org/page"))

    assert result.status == "SUCCESS", result.message
    assert result.detail["extraction"] == "test extraction"
    assert result.detail["full_content"] == PAGE
    assert len(result.detail["full_content"]) == 40_000
    assert result.detail["truncated"] is True
    assert result.detail["content"].startswith(PAGE[: browser.WEB_READ_MAX_CHARS])
    assert len(result.detail["content"]) < len(PAGE)
