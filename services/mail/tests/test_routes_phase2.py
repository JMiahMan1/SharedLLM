"""Phase 2 mail service route tests (accounts, send, draft, attachment)."""

from __future__ import annotations

import pytest


def test_accounts_list_returns_identity_accounts(owner_client, fake_adapter, monkeypatch: pytest.MonkeyPatch):
    from services.mail import mailbox

    async def fake_list(username: str):
        assert username == "casey"
        return [
            {"id": "primary", "label": "MailCow", "provider": "mailcow", "from_address": "casey@mail.invalid"},
            {"id": "2", "label": "Gmail", "provider": "generic_imap", "from_address": "casey@gmail.invalid"},
        ]

    monkeypatch.setattr(mailbox, "list_accounts", fake_list)
    resp = owner_client.get("/accounts")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["accounts"]) == 2
    assert body["accounts"][1]["provider"] == "generic_imap"


def test_attachment_download(owner_client, fake_adapter):
    resp = owner_client.get("/messages/4/attachments/0", params={"folder": "INBOX"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert "attachment" in resp.headers.get("content-disposition", "").lower()
    assert b"pasta" in resp.content


def test_attachment_not_found(owner_client, fake_adapter):
    resp = owner_client.get("/messages/4/attachments/9", params={"folder": "INBOX"})
    assert resp.status_code == 502


def test_send_requires_smtp(owner_client, fake_adapter):
    resp = owner_client.post(
        "/messages/send",
        json={"to": ["a@example.invalid"], "subject": "Hi", "body_text": "Hello"},
    )
    assert resp.status_code == 409


def test_send_message_with_smtp(owner_client, fake_adapter, monkeypatch: pytest.MonkeyPatch):
    from services.mail import main as mail_main
    from services.mail.tests.fixtures import FakeConfigWithSmtp

    mail_main.app.state.account = FakeConfigWithSmtp()
    sent = {}

    def fake_send(config, from_address, recipients, msg_bytes):
        sent["from"] = from_address
        sent["recipients"] = recipients
        sent["bytes"] = msg_bytes
        return {"ok": True}

    monkeypatch.setattr("services.mail.main.send_smtp_message", fake_send)
    resp = owner_client.post(
        "/messages/send",
        json={
            "to": ["a@example.invalid"],
            "cc": "b@example.invalid",
            "subject": "Hi",
            "body_text": "Hello there",
            "from_address": "casey@mail.invalid",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert "a@example.invalid" in sent["recipients"]
    assert "b@example.invalid" in sent["recipients"]
    assert b"Subject: Hi" in sent["bytes"]


def test_save_draft(owner_client, fake_adapter):
    resp = owner_client.post(
        "/drafts",
        json={"to": ["a@example.invalid"], "subject": "Draft", "body_text": "WIP"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["folder"] == "Drafts"
    assert hasattr(fake_adapter, "last_appended")
    assert b"Subject: Draft" in fake_adapter.last_appended["bytes"]
