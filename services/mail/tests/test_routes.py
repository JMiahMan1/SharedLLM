"""Contract tests for the mail service routes, gateway-style headers included."""

from __future__ import annotations

import pytest


@pytest.fixture()
def unlinked(monkeypatch: pytest.MonkeyPatch):
    """Identity answers, but the account has no mailbox linked."""
    from services.mail import mailbox

    async def not_linked(username: str):
        raise mailbox.MailboxNotLinked()

    monkeypatch.setattr(mailbox, "load_account", not_linked)


def test_health_is_open(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body.pop("uptime_s") >= 0
    assert body == {"service": "mail", "status": "ok"}


def test_missing_internal_secret_is_forbidden(client, fake_adapter):
    assert client.get("/folders").status_code == 403


def test_wrong_internal_secret_is_forbidden(client, fake_adapter):
    client.headers.update({"X-Internal-Secret": "wrong"})
    assert client.get("/folders").status_code == 403


def test_missing_user_header_is_unauthorized(client, fake_adapter):
    client.headers.update({"X-Internal-Secret": "test-secret"})
    assert client.get("/folders").status_code == 401


def test_account_reports_a_linked_mailbox(owner_client, fake_adapter):
    resp = owner_client.get("/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["linked"] is True
    assert body["provider"] == "mailcow"
    assert body["address"] == "casey@mail.invalid"
    # Credentials and server addresses never appear for a browser.
    assert "password" not in body and "host" not in body and "url" not in body


def test_account_reports_no_mailbox_linked(owner_client, unlinked):
    resp = owner_client.get("/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["linked"] is False
    assert body["address"] is None
    assert body["provider"] is None


def test_folders_are_owner_scoped(owner_client, fake_adapter):
    resp = owner_client.get("/folders")
    assert resp.status_code == 200
    names = [folder["name"] for folder in resp.json()["folders"]]
    assert "INBOX" in names


def test_messages_are_paged(owner_client, fake_adapter):
    resp = owner_client.get("/messages", params={"folder": "INBOX", "page": 1, "page_size": 1})
    body = resp.json()
    assert resp.status_code == 200
    assert body["page_size"] == 1 and body["total"] == 2
    assert len(body["messages"]) == 1
    assert body["messages"][0]["uid"] == 4


def test_messages_paging_is_clamped(owner_client, fake_adapter):
    resp = owner_client.get("/messages", params={"page": -2, "page_size": 9999})
    body = resp.json()
    assert body["page"] == 1 and body["page_size"] == 50


def test_message_detail_is_sanitized(owner_client, fake_adapter):
    resp = owner_client.get("/messages/4", params={"folder": "INBOX"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["subject"] == "Dinner plans"
    assert body["text_body"] == "Should we do pasta or curry tonight?"
    assert "<script" not in body["html_body"]
    assert body["html_body"].count("<b>") == 1


def test_unknown_message_is_not_found(owner_client, fake_adapter):
    resp = owner_client.get("/messages/999", params={"folder": "INBOX"})
    assert resp.status_code == 502


def test_search_returns_owner_matches(owner_client, fake_adapter):
    resp = owner_client.get("/search", params={"q": "dinner"})
    body = resp.json()
    assert resp.status_code == 200
    assert body["total"] == 1
    assert body["messages"][0]["uid"] == 4


def test_search_requires_a_query(owner_client, fake_adapter):
    assert owner_client.get("/search").status_code == 422


def test_connection_test_reports_imap_and_missing_smtp(owner_client, fake_adapter):
    resp = owner_client.post("/connection/test")
    body = resp.json()
    assert resp.status_code == 200
    assert body["imap"]["ok"] is True
    assert body["smtp"]["configured"] is False


def test_unlinked_mailbox_is_a_clear_409(owner_client, unlinked):
    resp = owner_client.get("/folders")
    assert resp.status_code == 409
    assert resp.json()["detail"] == "No mailbox is linked to this account yet"


def test_settings_gap_names_the_setting(owner_client, monkeypatch: pytest.MonkeyPatch):
    from services.mail import mailbox

    async def incomplete(username: str):
        raise mailbox.SettingsIncomplete("mail_imap_port", "The mail setting mail_imap_port is not set.")

    monkeypatch.setattr(mailbox, "load_account", incomplete)
    resp = owner_client.get("/folders")
    assert resp.status_code == 503
    body = resp.json()
    assert body["setting"] == "mail_imap_port"


def test_mail_server_errors_are_safe(owner_client, fake_adapter):
    from services.mail.adapter import MailError

    def boom():
        raise MailError("The mail server did not answer")

    fake_adapter.list_folders = boom
    resp = owner_client.get("/folders")
    assert resp.status_code == 502
    assert resp.json()["detail"] == "The mail server did not answer"


def test_admin_headers_are_ignored(owner_client, fake_adapter):
    """A parent or admin gets exactly their own mailbox, never someone else's."""
    resp = owner_client.get("/account", headers={"X-User-Is-Admin": "true"})
    body = resp.json()
    assert body["address"] == "casey@mail.invalid"
    assert "is_admin" not in body


def test_purge_endpoint_answers_the_family_contract(client):
    client.headers.update({"X-Internal-Secret": "test-secret"})
    resp = client.post("/internal/users/Casey/purge")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"service": "mail", "username": "casey", "removed": {}}


def test_orphans_endpoint_answers_the_family_contract(client):
    client.headers.update({"X-Internal-Secret": "test-secret"})
    resp = client.post("/internal/orphans", json={"usernames": ["ghost"], "clean": True})
    assert resp.status_code == 200
    assert resp.json() == {"service": "mail", "orphans": {}, "cleaned": 0}
