"""Mail service tests: sanitizing, the IMAP adapter, account resolution, routes.

Everything is synthetic: fake identities, fake IMAP responses and fake
hosts like ``mail.invalid``. No test ever contacts a real server.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _internal_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """The middleware reads the secret per call, so tests can set it."""
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")


@pytest.fixture(autouse=True)
def _no_dev_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's real mail settings out of these runs."""
    monkeypatch.setenv("IDENTITY_SVC_URL", "http://identity.invalid:8001")


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    """The service under test, called as the gateway would."""
    from fastapi.testclient import TestClient

    from services.mail import main as mail_main

    with TestClient(mail_main.app) as test_client:
        yield test_client


@pytest.fixture()
def owner_client(client, monkeypatch: pytest.MonkeyPatch):
    """The client with owner headers attached to every request."""
    headers = {"X-Internal-Secret": "test-secret", "X-User-Id": "Casey"}
    client.headers.update(headers)
    return client


@pytest.fixture()
def fake_adapter():
    """An in-memory adapter double, injected so no IMAP server is touched."""
    from services.mail import main as mail_main
    from services.mail.tests.fixtures import FakeAdapter, FakeConfig

    adapter = FakeAdapter()
    mail_main.app.state.adapter = adapter
    mail_main.app.state.account = FakeConfig()
    yield adapter
    mail_main.app.state.adapter = None
    mail_main.app.state.account = None
