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
        self.selects: list[str] = []
        self.events: list[str] = []
        # What a real imaplib.IMAP4 would report after its CAPABILITY fetch.
        self.capabilities: tuple[str, ...] = ()
        self.starttls_called = False

    def login(self, user: str, password: str) -> tuple[str, list]:
        self.events.append("login")
        if self.script.get("login_fail"):
            raise adapter.imaplib.IMAP4.error("bad credentials")
        return "OK", [b"Logged in"]

    def starttls(self, ssl_context: Any = None) -> tuple[str, list]:
        self.events.append("starttls")
        self.starttls_called = True
        self.ssl_context = ssl_context
        return "OK", [b"Begin TLS"]

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list]:
        self.selects.append(folder)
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


def test_folder_with_spaces_is_quoted_for_select(scripted):
    scripted["conn"].script["uid"] = {"SEARCH ALL": ("OK", [b""])}
    _adapter(scripted).list_messages("Sent Items", 1, 25)
    # An unquoted "Sent Items" reaches the server as two tokens; quoting is
    # what makes it one mailbox name.
    assert scripted["conn"].selects == ['"Sent Items"']


def test_control_characters_in_folder_names_are_refused(scripted):
    for folder in ["INBOX\r\nSELECT Trash", "INBOX\nLOGIN", "bad\x00name", "bad\x7fname"]:
        scripted["conn"].selects.clear()
        with pytest.raises(MailError):
            _adapter(scripted).list_messages(folder, 1, 25)
        assert scripted["conn"].selects == [], "no SELECT may reach the server"


def test_search_strips_control_characters(scripted):
    scripted["conn"].script["uid"] = {
        "SEARCH CHARSET": ("OK", [b"7"]),
        "FETCH": ("OK", [_fetch_row(7, "", 512, _HEADERS)]),
    }
    rows = _adapter(scripted).search_messages("INBOX", "din\r\nner\x00")
    assert len(rows) == 1
    search_args = [arg for cmd in scripted["conn"].commands if cmd[0] == "SEARCH" for arg in cmd]
    # The needle arrives as one quoted token with the CR, LF and NUL gone.
    assert '"dinner"' in search_args
    assert not any("\r" in arg or "\n" in arg for arg in search_args if isinstance(arg, str))


def _plain_connection(monkeypatch: pytest.MonkeyPatch, capabilities: tuple[str, ...]) -> FakeIMAP:
    """A plain (non-TLS) connection whose CAPABILITY answer is scripted."""
    conn = FakeIMAP({"list": ("OK", [b'(\\HasNoChildren) "/" "INBOX"'])})
    conn.capabilities = capabilities

    def _factory(host: str, port: int, **_kwargs: Any) -> FakeIMAP:
        return conn

    monkeypatch.setattr(adapter.imaplib, "IMAP4", _factory)
    plain = ImapConfig(host="imap.mail.invalid", port=143, tls=False, user="casey@mail.invalid", password="pw")
    MailCowImapAdapter(plain).list_folders()
    return conn


def test_plain_connection_upgrades_with_starttls_before_login(monkeypatch: pytest.MonkeyPatch):
    conn = _plain_connection(monkeypatch, ("IMAP4rev1", "STARTTLS"))
    assert conn.events == ["starttls", "login"], "TLS must wrap the socket before the password is sent"
    assert conn.starttls_called is True


def test_plain_connection_without_starttls_capability_logs_in_directly(monkeypatch: pytest.MonkeyPatch):
    conn = _plain_connection(monkeypatch, ("IMAP4rev1",))
    assert conn.events == ["login"]
    assert conn.starttls_called is False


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

    cfg = SmtpConfig(host="smtp.mail.invalid", port=465, tls=True, user="casey@mail.invalid", password="not-a-real-password")

    class BoomSMTP:
        def __init__(self, host: str, port: int, **_kwargs: Any) -> None:
            raise OSError("refused")

    monkeypatch.setattr(adapter.smtplib, "SMTP", BoomSMTP)
    monkeypatch.setattr(adapter.smtplib, "SMTP_SSL", BoomSMTP)
    answer = test_smtp_connection(cfg)
    assert answer["ok"] is False
    assert "not-a-real-password" not in (answer["error"] or "")


def test_smtp_implicit_tls_uses_an_ssl_socket(monkeypatch: pytest.MonkeyPatch):
    """tls=True means the socket is TLS from the first byte (port 465 style)."""
    from services.mail.adapter import SmtpConfig, test_smtp_connection

    cfg = SmtpConfig(host="smtp.mail.invalid", port=465, tls=True, user="casey@mail.invalid", password="pw")

    class OkSSL:
        def __init__(self, host: str, port: int, context: Any = None, timeout: Any = None) -> None:
            self.context = context
            self.events: list[str] = []

        def __enter__(self) -> OkSSL:
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

        def login(self, user: str, password: str) -> tuple:
            self.events.append("login")
            return (235, [b"accepted"])

    made: dict[str, Any] = {}

    def _factory(host: str, port: int, **kwargs: Any) -> OkSSL:
        made["smtp"] = OkSSL(host, port, **kwargs)
        return made["smtp"]

    def _no_plain_socket(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("implicit TLS must not fall back to a plain SMTP socket")

    monkeypatch.setattr(adapter.smtplib, "SMTP_SSL", _factory)
    monkeypatch.setattr(adapter.smtplib, "SMTP", _no_plain_socket)
    answer = test_smtp_connection(cfg)
    assert answer == {"ok": True, "error": None}
    assert made["smtp"].events == ["login"]
    context = made["smtp"].context
    assert context is not None and context.check_hostname is True, "a verifying default context, not an unverified one"


def test_smtp_starttls_when_the_server_offers_it(monkeypatch: pytest.MonkeyPatch):
    """tls=False on port 587 style: plain socket, upgraded before login."""
    from services.mail.adapter import SmtpConfig, test_smtp_connection

    cfg = SmtpConfig(host="smtp.mail.invalid", port=587, tls=False, user="casey@mail.invalid", password="pw")

    class OkStartTLS:
        def __init__(self, host: str, port: int, timeout: Any = None) -> None:
            self.events: list[str] = []
            self.context: Any = None
            self._ehlo_done = False

        def __enter__(self) -> OkStartTLS:
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

        def ehlo(self) -> tuple:
            self.events.append("ehlo")
            self._ehlo_done = True
            return (250, [b"ok"])

        def has_extn(self, name: str) -> bool:
            # On a real smtplib.SMTP connection, extensions are only known after EHLO.
            return self._ehlo_done and name == "starttls"

        def starttls(self, context: Any = None) -> tuple:
            self.events.append("starttls")
            self.context = context
            # After STARTTLS the server capabilities must be re-discovered via EHLO.
            self._ehlo_done = False
            return (220, [b"ready"])

        def login(self, user: str, password: str) -> tuple:
            self.events.append("login")
            return (235, [b"accepted"])

    made: dict[str, Any] = {}

    def _factory(host: str, port: int, **kwargs: Any) -> OkStartTLS:
        made["smtp"] = OkStartTLS(host, port, **kwargs)
        return made["smtp"]

    def _no_ssl_socket(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("STARTTLS mode must use the plain SMTP socket")

    monkeypatch.setattr(adapter.smtplib, "SMTP", _factory)
    monkeypatch.setattr(adapter.smtplib, "SMTP_SSL", _no_ssl_socket)
    answer = test_smtp_connection(cfg)
    assert answer == {"ok": True, "error": None}
    # EHLO must happen before the STARTTLS capability check, and again after STARTTLS
    # (real smtplib clears/esmtp_features until EHLO is re-issued).
    assert made["smtp"].events == ["ehlo", "starttls", "ehlo", "login"]
    assert made["smtp"].context is not None and made["smtp"].context.check_hostname is True


def test_smtp_login_without_starttls_when_not_offered(monkeypatch: pytest.MonkeyPatch):
    from services.mail.adapter import SmtpConfig, test_smtp_connection

    cfg = SmtpConfig(host="smtp.mail.invalid", port=25, tls=False, user="casey@mail.invalid", password="pw")

    class OkPlain:
        def __init__(self, host: str, port: int, timeout: Any = None) -> None:
            self.events: list[str] = []

        def __enter__(self) -> OkPlain:
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

        def ehlo(self) -> tuple:
            self.events.append("ehlo")
            return (250, [b"ok"])

        def has_extn(self, name: str) -> bool:
            return False

        def login(self, user: str, password: str) -> tuple:
            self.events.append("login")
            return (235, [b"accepted"])

    made: dict[str, Any] = {}

    def _factory(host: str, port: int, **kwargs: Any) -> OkPlain:
        made["smtp"] = OkPlain(host, port, **kwargs)
        return made["smtp"]

    monkeypatch.setattr(adapter.smtplib, "SMTP", _factory)
    answer = test_smtp_connection(cfg)
    assert answer == {"ok": True, "error": None}
    assert made["smtp"].events == ["ehlo", "login"]
