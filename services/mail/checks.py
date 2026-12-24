"""A real connection test for mail settings, one protocol at a time.

Every check answers with the steps it took (name, reach, encryption, sign-in
and what it could read), each with a plain sentence and, when it failed, what
to do. The words are ours: a server's own text is only looked at to choose
between them, and a password never appears in an answer or a log line.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import imaplib
import poplib
import re
import smtplib
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

from services.mail import netguard, webfetch
from services.mail.netguard import CheckFailed, Endpoint

#: One protocol may take this long; the others do not wait for it.
PROTOCOL_LIMIT_S = 10.0
_IO_TIMEOUT_S = 6.0
_GREETING_TIMEOUT_S = 4.0

_APP_PASSWORD = re.compile(r"app(lication)?[- ]?(specific )?password|two.?factor|2fa|\btfa\b|5\.7\.9", re.IGNORECASE)
_SWITCHED_OFF = re.compile(
    r"not enabled|disabled|switched off|not allowed|access denied|not permitted|SmtpClientAuthentication", re.IGNORECASE
)

NAMES = {
    "imap": "Incoming mail (IMAP)",
    "smtp": "Outgoing mail (SMTP)",
    "pop3": "Incoming mail (POP3)",
    "sieve": "Mail filters (ManageSieve)",
    "dav": "Calendar and contacts (CalDAV)",
}


@dataclass(frozen=True)
class Login:
    """Where and how one protocol signs in. ``direct_tls``: encrypted from the first byte."""

    host: str
    port: int
    direct_tls: bool
    user: str
    password: str = field(repr=False)


@dataclass
class Steps:
    """The steps of one check, kept outside the thread so a time limit loses none."""

    rows: list[dict[str, Any]] = field(default_factory=list)

    def good(self, step: str, message: str) -> None:
        self.rows.append({"step": step, "ok": True, "message": message, "hint": ""})

    def bad(self, error: CheckFailed) -> None:
        self.rows.append({"step": error.step, "ok": False, "message": error.message, "hint": error.hint, "code": error.code})


def _answer(protocol: str, steps: Steps, ok: bool) -> dict[str, Any]:
    return {"protocol": protocol, "name": NAMES[protocol], "ok": ok, "steps": list(steps.rows)}


def _sign_in_failure(text: str) -> CheckFailed:
    """Choose our own words for a refused sign-in from what the server said."""
    if _APP_PASSWORD.search(text):
        return CheckFailed(
            "sign_in",
            "This mailbox needs an app password",
            "Two-step sign-in is on. Make an app password in the mailbox's settings and use it here.",
            "app_password",
        )
    if _SWITCHED_OFF.search(text):
        return CheckFailed(
            "sign_in",
            "This kind of access is switched off for the mailbox",
            "Switch it on in the mailbox's settings, or ask the person who runs the mail server.",
            "switched_off",
        )
    return CheckFailed(
        "sign_in",
        "The user name or password was not accepted",
        "Check both. If the mailbox uses two-step sign-in, it needs an app password.",
        "password",
    )


def _wrong_encryption(endpoint: Endpoint, direct_tls: bool, direct_port: int, upgrade_port: int) -> CheckFailed:
    if direct_tls:
        return CheckFailed(
            "encryption",
            f"Port {endpoint.port} does not start with encryption",
            f"Choose STARTTLS for this port, or use port {direct_port} with SSL/TLS (STARTTLS usually uses {upgrade_port}).",
            "encryption_kind",
        )
    return CheckFailed(
        "encryption",
        f"Port {endpoint.port} expects encryption from the start",
        f"Choose SSL/TLS for this port, or use port {upgrade_port} with STARTTLS (SSL/TLS usually uses {direct_port}).",
        "encryption_kind",
    )


def _no_encryption(port: int) -> CheckFailed:
    return CheckFailed(
        "encryption",
        f"The server offers no encryption on port {port}",
        "Your password was not sent. Use a port with encryption.",
        "no_encryption",
    )


def _open(login: Login, steps: Steps, ports: tuple[int, int]) -> tuple[Endpoint, socket.socket]:
    """Name, reach and, for SSL/TLS, the handshake. ``ports``: (SSL/TLS, STARTTLS)."""
    endpoint = netguard.resolve(login.host, login.port)
    steps.good("name", f"{endpoint.host} was found")
    sock = netguard.connect(endpoint)
    steps.good("reach", f"Port {endpoint.port} answers")
    if not login.direct_tls:
        sock.settimeout(_GREETING_TIMEOUT_S)
        return endpoint, sock
    sock.settimeout(_IO_TIMEOUT_S)
    try:
        secure = netguard.verifying_context().wrap_socket(sock, server_hostname=endpoint.host)
    except ssl.SSLCertVerificationError as err:
        sock.close()
        raise netguard.certificate_problem(endpoint.host, err) from None
    except (ssl.SSLError, OSError):
        sock.close()
        raise _wrong_encryption(endpoint, True, *ports) from None
    steps.good("encryption", netguard.describe_certificate(secure))
    return endpoint, secure


def _no_greeting(endpoint: Endpoint, login: Login, ports: tuple[int, int]) -> CheckFailed:
    """A server that stays silent, or hangs up, before its greeting."""
    if not login.direct_tls and netguard.speaks_tls(endpoint):
        return _wrong_encryption(endpoint, False, *ports)
    return CheckFailed("reach", "The server did not answer as a mail server", "Check the port number.")


def _upgrade(endpoint: Endpoint, start: Callable[[ssl.SSLContext], Any]) -> None:
    """STARTTLS, with certificate problems told apart from other failures."""
    try:
        start(netguard.verifying_context())
    except ssl.SSLCertVerificationError as err:
        raise netguard.certificate_problem(endpoint.host, err) from None


# --- IMAP -------------------------------------------------------------------


class _Imap(imaplib.IMAP4):
    """imaplib over a socket that is already open to a checked address."""

    def __init__(self, endpoint: Endpoint, sock: socket.socket) -> None:
        self._given = sock
        super().__init__(endpoint.host, endpoint.port)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return self._given


def _count(pattern: str, text: str) -> int | None:
    match = re.search(pattern, text)
    return int(match.group(1)) if match else None


def check_imap(login: Login, steps: Steps) -> None:
    ports = (993, 143)
    endpoint, sock = _open(login, steps, ports)
    try:
        conn = _Imap(endpoint, sock)
    except (imaplib.IMAP4.error, OSError, EOFError):
        sock.close()
        raise _no_greeting(endpoint, login, ports) from None
    try:
        conn.sock.settimeout(_IO_TIMEOUT_S)
        if not login.direct_tls:
            if "STARTTLS" not in conn.capabilities:
                raise _no_encryption(endpoint.port)
            _upgrade(endpoint, lambda context: conn.starttls(ssl_context=context))
            steps.good("encryption", netguard.describe_certificate(conn.sock))  # type: ignore[arg-type]
        if "LOGINDISABLED" in conn.capabilities:
            raise _sign_in_failure("disabled")
        try:
            conn.login(login.user, login.password)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as err:
            raise _sign_in_failure(str(err)) from None
        steps.good("sign_in", "Signed in")
        status, folders = conn.list()
        total = len([row for row in folders if row]) if status == "OK" else 0
        if not total:
            raise CheckFailed("read", "Signed in, but no folders were found", "Check the mailbox on the mail server.")
        status, rows = conn.status("INBOX", "(MESSAGES UNSEEN)")
        text = " ".join(row.decode("ascii", "replace") for row in rows if isinstance(row, bytes)) if status == "OK" else ""
        unread = _count(r"UNSEEN (\d+)", text)
        words = f"{total} folder{'' if total == 1 else 's'}"
        steps.good("read", words if unread is None else f"{words}, {unread} unread in the inbox")
    except (imaplib.IMAP4.error, OSError, EOFError):
        raise CheckFailed("reach", "The connection was lost during the check", "Try again in a moment.") from None
    finally:
        with contextlib.suppress(Exception):
            conn.logout()


# --- SMTP -------------------------------------------------------------------


class _Smtp(smtplib.SMTP):
    """smtplib over a socket that is already open to a checked address."""

    def __init__(self, endpoint: Endpoint, sock: socket.socket) -> None:
        self._given = sock
        own = sock.getsockname()[0]
        super().__init__(endpoint.host, endpoint.port, local_hostname=f"[IPv6:{own}]" if ":" in own else f"[{own}]")

    def _get_socket(self, host: str, port: int, timeout: Any) -> socket.socket:
        return self._given


@contextlib.contextmanager
def _smtp_session(login: Login, steps: Steps):
    ports = (465, 587)
    endpoint, sock = _open(login, steps, ports)
    try:
        smtp = _Smtp(endpoint, sock)
    except (smtplib.SMTPException, OSError):
        sock.close()
        raise _no_greeting(endpoint, login, ports) from None
    try:
        sock.settimeout(_IO_TIMEOUT_S)
        smtp.ehlo()
        if not login.direct_tls:
            if not smtp.has_extn("starttls"):
                raise _no_encryption(endpoint.port)
            _upgrade(endpoint, lambda context: smtp.starttls(context=context))
            steps.good("encryption", netguard.describe_certificate(smtp.sock))
            smtp.ehlo()
        try:
            smtp.login(login.user, login.password)
        except smtplib.SMTPNotSupportedError:
            raise CheckFailed(
                "sign_in", "This port does not accept sign-ins", "Use port 465 or 587; port 25 is for servers.", "switched_off"
            ) from None
        except smtplib.SMTPAuthenticationError as err:
            said = err.smtp_error.decode("utf-8", "replace") if isinstance(err.smtp_error, bytes) else str(err.smtp_error)
            raise _sign_in_failure(said) from None
        steps.good("sign_in", "Signed in")
        yield smtp
    except (smtplib.SMTPException, OSError):
        raise CheckFailed("reach", "The connection was lost during the check", "Try again in a moment.") from None
    finally:
        with contextlib.suppress(Exception):
            smtp.quit()


def _sender_refused() -> CheckFailed:
    return CheckFailed(
        "sender", "The server does not accept this sender address", "Use the address that belongs to this mailbox.", "sender"
    )


def check_smtp(login: Login, sender: str, steps: Steps) -> None:
    """Sign in and offer the sender address. Nothing is sent."""
    with _smtp_session(login, steps) as smtp:
        code, _text = smtp.mail(sender)
        smtp.rset()
        if code != 250:
            raise _sender_refused()
        steps.good("sender", f"{sender} may send")


def send_test_mail(login: Login, own_address: str, steps: Steps) -> None:
    """One short mail from the account's own address to that same address."""
    message = EmailMessage()
    message["From"] = own_address
    message["To"] = own_address
    message["Subject"] = "Test mail from Jarvis"
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=own_address.rpartition("@")[2] or None)
    message.set_content("This mail account can send mail. You asked for this test on the Mail page.\n")
    with _smtp_session(login, steps) as smtp:
        try:
            smtp.send_message(message)
        except smtplib.SMTPSenderRefused:
            raise _sender_refused() from None
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError):
            raise CheckFailed("sent", "The server did not accept the test mail", "Check the address of this account.", "sender") from None
        steps.good("sent", f"The test mail is on its way to {own_address}")


# --- POP3 -------------------------------------------------------------------


class _Pop3(poplib.POP3):
    """poplib over a socket that is already open to a checked address."""

    def __init__(self, endpoint: Endpoint, sock: socket.socket) -> None:
        self._given = sock
        super().__init__(endpoint.host, endpoint.port)

    def _create_socket(self, timeout: Any) -> socket.socket:
        return self._given


def check_pop3(login: Login, steps: Steps) -> None:
    ports = (995, 110)
    endpoint, sock = _open(login, steps, ports)
    try:
        conn = _Pop3(endpoint, sock)
    except (poplib.error_proto, OSError, EOFError):
        sock.close()
        raise _no_greeting(endpoint, login, ports) from None
    try:
        conn.sock.settimeout(_IO_TIMEOUT_S)
        if not login.direct_tls:
            try:
                _upgrade(endpoint, lambda context: conn.stls(context=context))
            except poplib.error_proto:
                raise _no_encryption(endpoint.port) from None
            steps.good("encryption", netguard.describe_certificate(conn.sock))
        try:
            conn.user(login.user)
            conn.pass_(login.password)
        except poplib.error_proto as err:
            raise _sign_in_failure(str(err)) from None
        steps.good("sign_in", "Signed in")
        messages, _size = conn.stat()
        steps.good("read", f"{messages} message{'' if messages == 1 else 's'} waiting")
    except (poplib.error_proto, OSError, EOFError):
        raise CheckFailed("reach", "The connection was lost during the check", "Try again in a moment.") from None
    finally:
        with contextlib.suppress(Exception):
            conn.quit()


# --- ManageSieve (RFC 5804) ---------------------------------------------------


def _sieve_reply(reader: Any) -> tuple[bool, list[str]]:
    """Lines up to the final OK, NO or BYE."""
    lines: list[str] = []
    for _ in range(200):
        raw = reader.readline(8192)
        if not raw:
            raise EOFError
        line = raw.decode("utf-8", "replace").strip()
        word = line.split(" ", 1)[0].upper()
        if word in ("OK", "NO", "BYE"):
            lines.append(line)
            return word == "OK", lines
        lines.append(line)
    raise EOFError


def check_sieve(login: Login, steps: Steps) -> None:
    endpoint, sock = _open(login, steps, (4190, 4190))
    try:
        reader = sock.makefile("rb")
        try:
            ready, said = _sieve_reply(reader)
        except (OSError, EOFError):
            ready, said = False, []
        if not ready:
            raise CheckFailed("reach", "The server did not answer as a filter server", "Mail filters usually use port 4190.")
        sock.settimeout(_IO_TIMEOUT_S)
        if not login.direct_tls:
            if not any(line.upper().startswith('"STARTTLS"') for line in said):
                raise _no_encryption(endpoint.port)
            sock.sendall(b"STARTTLS\r\n")
            accepted, _said = _sieve_reply(reader)
            if not accepted:
                raise _no_encryption(endpoint.port)
            try:
                sock = netguard.verifying_context().wrap_socket(sock, server_hostname=endpoint.host)
            except ssl.SSLCertVerificationError as err:
                raise netguard.certificate_problem(endpoint.host, err) from None
            reader = sock.makefile("rb")
            _sieve_reply(reader)
            steps.good("encryption", netguard.describe_certificate(sock))
        token = base64.b64encode(f"\0{login.user}\0{login.password}".encode()).decode("ascii")
        sock.sendall(f'AUTHENTICATE "PLAIN" "{token}"\r\n'.encode("ascii"))
        accepted, said = _sieve_reply(reader)
        if not accepted:
            raise _sign_in_failure(" ".join(said))
        steps.good("sign_in", "Signed in")
        sock.sendall(b"LISTSCRIPTS\r\n")
        accepted, said = _sieve_reply(reader)
        scripts = len(said) - 1 if accepted else 0
        steps.good("read", f"{scripts} filter{'' if scripts == 1 else 's'}")
    except (OSError, EOFError):
        raise CheckFailed("reach", "The connection was lost during the check", "Try again in a moment.") from None
    finally:
        with contextlib.suppress(OSError):
            sock.close()


# --- CalDAV and CardDAV -------------------------------------------------------


def check_dav(url: str, user: str, password: str, steps: Steps) -> None:
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    answer = webfetch.fetch(
        "PROPFIND",
        url,
        headers={"Authorization": f"Basic {token}", "Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
        body=b'<?xml version="1.0"?><propfind xmlns="DAV:"><prop><resourcetype/></prop></propfind>',
        redirects=3,
        max_body=1024 * 1024,
    )
    steps.good("reach", "The server answers")
    steps.good("encryption", answer.certificate or "Encrypted")
    if answer.status in (401, 403):
        raise _sign_in_failure("")
    if answer.status != 207:
        raise CheckFailed("read", "There is no calendar or contacts service at this address", "Check the address, including the part after the name.")
    steps.good("sign_in", "Signed in")
    steps.good("read", "Calendar and contacts can be read")


# --- running them -------------------------------------------------------------


async def run(protocol: str, check: Callable[[Steps], None]) -> dict[str, Any]:
    """One check with its own time limit; steps already done are kept."""
    steps = Steps()

    def work() -> bool:
        try:
            check(steps)
        except CheckFailed as err:
            steps.bad(err)
            return False
        return True

    try:
        ok = await asyncio.wait_for(asyncio.to_thread(work), PROTOCOL_LIMIT_S)
    except TimeoutError:
        kept = Steps(list(steps.rows))
        kept.bad(CheckFailed("reach", "The server did not answer in time", "Try again, or check the server name and the port.", "timeout"))
        return _answer(protocol, kept, False)
    return _answer(protocol, steps, ok)


async def run_all(checks: dict[str, Callable[[Steps], None]]) -> list[dict[str, Any]]:
    """All protocols side by side, answers in the order they were given."""
    return list(await asyncio.gather(*(run(name, check) for name, check in checks.items())))
