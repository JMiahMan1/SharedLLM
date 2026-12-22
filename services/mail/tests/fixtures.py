"""Synthetic doubles for the mail service tests. No real server is contacted."""

from __future__ import annotations

from typing import Any

from services.mail.adapter import ImapConfig, MailError, MessageDetail


class FakeConfig:
    """A resolved account double: none of these values are real."""

    username = "casey"
    address = "casey@mail.invalid"
    provider = "mailcow"
    imap = ImapConfig(
        host="imap.mail.invalid",
        port=993,
        tls=True,
        user="casey@mail.invalid",
        password="not-a-real-password",
    )
    smtp = None

    account_id = "primary"


class FakeSmtpConfig:
    host = "smtp.mail.invalid"
    port = 587
    tls = False
    user = "casey@mail.invalid"
    password = "not-a-real-password"


class FakeConfigWithSmtp(FakeConfig):
    smtp = FakeSmtpConfig()


class FakeAdapter:
    """The provider adapter double, backed by canned lists."""

    def __init__(self) -> None:
        self.folders: list[dict[str, Any]] = [
            {"name": "INBOX", "flags": ["HasNoChildren"], "special_use": ""},
            {"name": "Sent", "flags": ["HasNoChildren", "Sent"], "special_use": "sent"},
        ]
        self.messages: dict[str, list[dict[str, Any]]] = {
            "INBOX": [
                {
                    "uid": 4,
                    "subject": "Dinner plans",
                    "sender": "Robin <robin@mail.invalid>",
                    "date": "Mon, 20 Dec 2026 18:04:00 +0000",
                    "seen": False,
                    "flagged": False,
                    "snippet": "Should we do pasta or curry tonight?",
                    "size": 1042,
                },
                {
                    "uid": 3,
                    "subject": "Newsletter",
                    "sender": "bulletin@mail.invalid",
                    "date": "Sun, 19 Dec 2026 09:00:00 +0000",
                    "seen": True,
                    "flagged": False,
                    "snippet": "",
                    "size": 88210,
                },
            ],
        }
        detail = {
            "uid": 4,
            "subject": "Dinner plans",
            "sender": "Robin <robin@mail.invalid>",
            "date": "Mon, 20 Dec 2026 18:04:00 +0000",
            "seen": False,
            "flagged": False,
            "size": 1042,
            "text_body": "Should we do pasta or curry tonight?",
            "html_body": "<p>Should we do <b>pasta</b> or curry?</p>",
            "attachments": [],
        }
        self.details: dict[int, dict[str, Any]] = {detail["uid"]: detail}

    def list_folders(self) -> list[dict[str, Any]]:
        return [dict(folder) for folder in self.folders]

    def list_messages(self, folder: str, page: int, page_size: int) -> dict[str, Any]:
        rows = self.messages.get(folder, [])
        total = len(rows)
        start = (page - 1) * page_size
        return {
            "folder": folder,
            "page": page,
            "page_size": page_size,
            "total": total,
            "messages": rows[start : start + page_size],
        }

    def get_message(self, folder: str, uid: int) -> MessageDetail:
        if uid not in self.details:
            raise MailError("The message could not be read")
        row = dict(self.details[uid])
        return MessageDetail(
            uid=row["uid"],
            subject=row["subject"],
            sender=row["sender"],
            date=row["date"],
            seen=row["seen"],
            flagged=row["flagged"],
            size=row["size"],
            text_body=row["text_body"],
            html_body=row["html_body"],
            attachments=list(row["attachments"]),
        )

    def search_messages(self, folder: str, query: str) -> list[dict[str, Any]]:
        needle = query.lower()
        return [dict(row) for row in self.messages.get(folder, []) if needle in row["subject"].lower() or needle in row["snippet"].lower()]

    def test_connection(self) -> dict[str, Any]:
        return {"ok": True, "error": None}

    def get_attachment(self, folder: str, uid: int, index: int) -> dict[str, Any]:
        if uid != 4 or index != 0:
            raise MailError("The attachment was not found")
        return {
            "filename": "menu.txt",
            "content_type": "text/plain",
            "size": 12,
            "data": b"pasta\ncurry\n",
        }

    def append_draft(self, folder: str, message_bytes: bytes) -> dict[str, Any]:
        self.last_appended = {"folder": folder, "size": len(message_bytes), "bytes": message_bytes}
        return {"ok": True}
