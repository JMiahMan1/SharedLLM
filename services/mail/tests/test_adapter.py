"""The IMAP adapter against scripted imaplib responses, never a real server."""

from __future__ import annotations

from typing import Any

import pytest

from services.mail import adapter
from services.mail.adapter import (
    ImapConfig,
    MailCowImapAdapter,
    MailError,
    _snippet,
)


@pytest.fixture()
def config() -> ImapConfig:
    return ImapConfig(host="imap.mail.invalid", port=993, tls=True, user="casey@mail.invalid", password="not-a-real-password")


class FakeIMAP:
    """Scripted answers for the exact commands the adapter issues."""

    def __init__(self, script: dict[str, Any]) -> None:
        self.script = script
        self.commands: list[tuple] = []

    def login(self, user: str, password: str) -> tuple[str, list]:
        if self.script.get("login_fail"):
            raise adapter.imaplib.IMAP4.error("bad credentials")
        return "OK", [b"Logged in"]

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list]:
        result = self.script.get("select", ("OK", [b"1"]))
        if result[0] != "OK":
            raise adapter.imaplib.IMAP4.error("no such mailbox")
        return result

    def uid(self, command: str, *args: Any) -> tuple[str, list]:
        self.commands.append((command, *args))
        key = command + " " + " ".join(str(arg) for arg in args if isinstance(arg, str))
        for prefix, answer in self.script.get("uid", {}).items():
            if key.startswith(prefix):
                status, data = answer
                if status != "OK":
                    raise adapter.imaplib.IMAP4.error("command failed")
                return status, data
        return "OK", [b""]

    def list(self) -> tuple[str, list]:
        return self.script.get("list", ("OK", []))

    def logout(self) -> tuple[str, list]:
        return "BYE", [b""]


@pytest.fixture()
def scripted(monkeypatch: pytest.MonkeyPatch, config: ImapConfig):
    """Swap imaplib construction for a scripted FakeIMAP."""
    holder: dict[str, Any] = {}

    def _factory(host: str, port: int, **_kwargs: Any) -> FakeIMAP:
        holder["host"] = host
        holder["port"] = port
        return holder["conn"]

    monkeypatch.setattr(adapter.imaplib, "IMAP4_SSL", _factory)
    monkeypatch.setattr(adapter.imaplib, "IMAP4", _factory)
    holder["conn"] = FakeIMAP({})
    holder["config"] = config
    return holder


def _adapter(scripted) -> MailCowImapAdapter:
    return MailCowImapAdapter(scripted["config"])


_HEADERS = b"Subject: Dinner plans\r\nFrom: Robin <robin@mail.invalid>\r\nDate: Mon, 20 Dec 2026 18:04:00 +0000\r\n\r\n"


def _fetch_row(uid: int, flags: str, size: int, headers: bytes) -> tuple[bytes, bytes]:
    meta = (
        f"{uid} (UID {uid} FLAGS ({flags}) RFC822.SIZE {size} "
        f'INTERNALDATE "20-Dec-2026 18:04:00 +0000" '
        f"BODY[HEADER.FIELDS (SUBJECT FROM DATE)] {{{len(headers)}}}"
    ).encode()
    return (meta, headers)


def test_list_folders_parses_names_and_special_use(scripted):
    scripted["conn"].script["list"] = (
        "OK",
        [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Sent) "/" "Sent"', b'(\\HasNoChildren) "." Sent-Items'],
    )
    folders = _adapter(scripted).list_folders()
    names = [folder["name"] for folder in folders]
    assert names == ["INBOX", "Sent", "Sent-Items"]
    assert folders[1]["special_use"] == "sent"
    assert folders[0]["special_use"] == ""


def test_list_messages_pages_newest_first(scripted):
    scripted["conn"].script["uid"] = {
        "SEARCH ALL": ("OK", [b"1 2 3 4 5"]),
        "FETCH": ("OK", [_fetch_row(4, "\\Seen", 1042, _HEADERS), _fetch_row(3, "", 88210, _HEADERS)]),
    }
    result = _adapter(scripted).list_messages("INBOX", page=1, page_size=2)
    assert result["total"] == 5 and result["page"] == 1
    uids = [row["uid"] for row in result["messages"]]
    assert uids == sorted(uids, reverse=True) == [4, 3]
    assert result["messages"][0]["subject"] == "Dinner plans"
    assert result["messages"][0]["seen"] is True
    assert result["messages"][0]["size"] == 1042


def test_list_messages_page_beyond_end_is_empty(scripted):
    scripted["conn"].script["uid"] = {"SEARCH ALL": ("OK", [b"1 2"])}
    result = _adapter(scripted).list_messages("INBOX", page=3, page_size=25)
    assert result["messages"] == [] and result["total"] == 2


def test_get_message_parses_bodies_and_attachment_metadata(scripted):
    body = (
        b"From: Robin <robin@mail.invalid>\r\nSubject: Dinner plans\r\n"
        b"Content-Type: multipart/mixed; boundary=xx\r\n\r\n"
        b"--xx\r\nContent-Type: text/plain\r\n\r\nPasta tonight?\r\n"
        b"--xx\r\nContent-Type: application/pdf; name=menu.pdf\r\n"
        b"Content-Disposition: attachment; filename=menu.pdf\r\n\r\nJVBERi0=\r\n--xx--\r\n"
    )
    meta = f"12 (UID 12 FLAGS (\\Seen) RFC822.SIZE {len(body)} BODY[] {{{len(body)}}}".encode()
    scripted["conn"].script["uid"] = {"FETCH": ("OK", [(meta, body), b")"])}
    detail = _adapter(scripted).get_message("INBOX", 12)
    assert detail.subject == "Dinner plans"
    assert "Pasta tonight?" in detail.text_body
    assert detail.attachments[0]["filename"] == "menu.pdf"
    assert detail.attachments[0]["content_type"] == "application/pdf"
    assert detail.attachments[0]["size"] >= 1
    assert detail.seen is True


def test_search_escapes_the_query(scripted):
    scripted["conn"].script["uid"] = {
        "SEARCH CHARSET": ("OK", [b"7"]),
        "FETCH": ("OK", [_fetch_row(7, "", 512, _HEADERS)]),
    }
    rows = _adapter(scripted).search_messages("INBOX", 'dinner"; \\x')
    assert len(rows) == 1
    search_commands = [cmd for cmd in scripted["conn"].commands if cmd[0] == "SEARCH"]
    assert search_commands, "the adapter must have searched"
    joined = str(search_commands)
    assert '"dinner; x"' in joined
    assert "dinner" in joined


def test_search_without_hits_is_empty(scripted):
    scripted["conn"].script["uid"] = {"SEARCH CHARSET": ("OK", [b""])}
    assert _adapter(scripted).search_messages("INBOX", "nothing") == []


def test_bad_login_raises_a_safe_error(scripted):
    scripted["conn"].script["login_fail"] = True
    with pytest.raises(MailError) as err:
        _adapter(scripted).list_folders()
    assert "not-a-real-password" not in str(err.value)
    assert "imap.mail.invalid" not in str(err.value)


def test_connection_failure_raises_a_safe_error(monkeypatch: pytest.MonkeyPatch, config: ImapConfig):
    def _boom(host: str, port: int, **_kwargs: Any) -> None:
        raise OSError("connection refused to imap.mail.invalid:993")

    monkeypatch.setattr(adapter.imaplib, "IMAP4_SSL", _boom)
    with pytest.raises(MailError) as err:
        MailCowImapAdapter(config).list_folders()
    assert "connection refused" not in str(err.value)
    assert "imap.mail.invalid" not in str(err.value)


def test_select_failure_is_a_mail_error(scripted):
    scripted["conn"].script["select"] = ("NO", [b"nope"])
    with pytest.raises(MailError):
        _adapter(scripted).list_messages("INBOX", 1, 25)


def test_test_connection_reports_failure_without_the_secret(scripted):
    scripted["conn"].script["login_fail"] = True
    answer = _adapter(scripted).test_connection()
    assert answer["ok"] is False
    assert "not-a-real-password" not in (answer["error"] or "")


def test_folder_names_round_trip_modified_utf7():
    name = "Sent/Folders"
    encoded = adapter._encode_folder_name(name)
    assert adapter._decode_folder_name(encoded) == name
    assert adapter._decode_folder_name('"&-INBOX"') == "&INBOX"


def test_snippet_from_multipart_text_fragment():
    fragment = (
        b"--BND\r\nContent-Type: text/plain; charset=utf-8\r\n"
        b"Content-Transfer-Encoding: quoted-printable\r\n\r\n"
        b"Dinner at six=2C bring a snack=2E\r\n--BND\r\n"
    )
    assert _snippet(fragment) == "Dinner at six, bring a snack."


def test_snippet_of_html_yields_clean_text():
    html_fragment = b"<html><body><p>Hello <b>there</b></p></body></html>"
    assert "Hello there" in _snippet(html_fragment)
    assert _snippet(b"") == ""


def test_smtp_test_reports_refusal_safely(monkeypatch: pytest.MonkeyPatch):
    from services.mail.adapter import SmtpConfig, test_smtp_connection

    cfg = SmtpConfig(host="smtp.mail.invalid", port=587, tls=True, user="casey@mail.invalid", password="not-a-real-password")

    class BoomSMTP:
        def __init__(self, host: str, port: int, timeout: int) -> None:
            raise OSError("refused")

    monkeypatch.setattr(adapter.smtplib, "SMTP", BoomSMTP)
    answer = test_smtp_connection(cfg)
    assert answer["ok"] is False
    assert "not-a-real-password" not in (answer["error"] or "")


def test_smtp_test_success(monkeypatch: pytest.MonkeyPatch):
    from services.mail.adapter import SmtpConfig, test_smtp_connection

    cfg = SmtpConfig(host="smtp.mail.invalid", port=587, tls=True, user="casey@mail.invalid", password="pw")

    class OkSMTP:
        def __init__(self, host: str, port: int, timeout: int) -> None:
            self.started = False

        def __enter__(self) -> OkSMTP:
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

        def starttls(self, context: Any) -> tuple:
            self.started = True
            return (220, [b"ready"])

        def login(self, user: str, password: str) -> tuple:
            return (235, [b"accepted"])

    monkeypatch.setattr(adapter.smtplib, "SMTP", OkSMTP)
    answer = test_smtp_connection(cfg)
    assert answer == {"ok": True, "error": None}
