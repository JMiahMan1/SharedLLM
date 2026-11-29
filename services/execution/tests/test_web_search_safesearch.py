"""Web search is family-safe by default: strict, never off, strict for a child.

A technical query used to come back with adult sites because the SearXNG
default was ``0``. These tests pin the value actually sent to SearXNG, including
when a caller asks for something weaker and when the household level is relaxed.
"""
from __future__ import annotations

from typing import ClassVar
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import pytest

from services.execution import video_safety
from services.execution.handlers import browser
from services.execution.schemas import UserContext, WebSearchRequest

SEARXNG = "http://searxng.test"


def _safesearch_in(url: str) -> int:
    return int(parse_qs(urlparse(url).query)["safesearch"][0])


def _req(**kwargs) -> WebSearchRequest:
    kwargs.setdefault("user_context", UserContext(user="tester"))
    kwargs.setdefault("query", "technical documentation")
    return WebSearchRequest(**kwargs)


class _Response:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    async def json(self) -> dict:
        return self._payload

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False


class FakeSession:
    payloads: ClassVar[list[dict]] = []
    urls: ClassVar[list[str]] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    def get(self, url: str) -> _Response:
        FakeSession.urls.append(url)
        return _Response(FakeSession.payloads.pop(0))


@pytest.fixture(autouse=True)
def _household_setting(monkeypatch):
    """No Identity round trip: the household level is unset unless a test says otherwise."""
    monkeypatch.setattr(video_safety, "_setting", AsyncMock(return_value=""))


def _install(monkeypatch) -> None:
    FakeSession.payloads = [{"results": [{"title": "docs", "url": "http://d.test", "content": "x"}]}]
    FakeSession.urls = []
    monkeypatch.setattr(browser.aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(browser, "_get_searxng_url", AsyncMock(return_value=SEARXNG))


def test_the_old_misspelled_constant_is_gone_and_the_new_one_is_strict():
    assert browser.DEFAULT_SAFESEARCH == 2
    assert not hasattr(browser, "DEFAULT_SAFESAFERCH")


def test_an_explicit_zero_is_raised_to_moderate_in_the_request():
    assert _req(safesearch=0).safesearch == 1


@pytest.mark.asyncio
async def test_default_params_send_strict_safesearch(monkeypatch):
    _install(monkeypatch)

    await browser._searxng_json_search(_req())

    assert _safesearch_in(FakeSession.urls[0]) == browser.DEFAULT_SAFESEARCH == 2


@pytest.mark.asyncio
async def test_an_explicit_zero_is_sent_as_moderate(monkeypatch):
    _install(monkeypatch)

    await browser._searxng_json_search(_req(safesearch=0))

    assert _safesearch_in(FakeSession.urls[0]) == 1


@pytest.mark.asyncio
async def test_an_explicit_strict_request_is_kept(monkeypatch):
    _install(monkeypatch)

    await browser._searxng_json_search(_req(safesearch=2))

    assert _safesearch_in(FakeSession.urls[0]) == 2


@pytest.mark.asyncio
async def test_a_relaxed_household_level_is_used_for_a_recognised_adult(monkeypatch):
    monkeypatch.setattr(video_safety, "_setting", AsyncMock(return_value="moderate"))
    _install(monkeypatch)

    await browser._searxng_json_search(_req())

    assert _safesearch_in(FakeSession.urls[0]) == 1


@pytest.mark.asyncio
async def test_a_household_level_of_off_is_still_moderate_on_the_web(monkeypatch):
    monkeypatch.setattr(video_safety, "_setting", AsyncMock(return_value="off"))
    _install(monkeypatch)

    await browser._searxng_json_search(_req())

    assert _safesearch_in(FakeSession.urls[0]) == 1


@pytest.mark.asyncio
async def test_a_child_is_always_strict_even_with_a_relaxed_level_or_request(monkeypatch):
    monkeypatch.setattr(video_safety, "_setting", AsyncMock(return_value="off"))
    child = UserContext(user="kid", is_minor=True)
    _install(monkeypatch)

    await browser._searxng_json_search(_req(user_context=child, safesearch=1))

    assert _safesearch_in(FakeSession.urls[0]) == 2
