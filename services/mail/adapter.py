"""The provider-neutral mail adapter and its MailCow/SOGo IMAP implementation.

Phase 1 is read-only: folders, messages, search, attachment metadata and a
connection test. The adapter talks the IMAP/SMTP that MailCow (and SOGo, and
any standards-compliant server) speaks, so later phases can add a provider
without the service routes changing.

Credentials reach this module already resolved; they are never logged, echoed
in errors, or stored. Every failure becomes a :class:`MailError` whose message
names the problem, not the secret.
"""

from __future__ import annotations

import base64
import contextlib
import email
import email.header
import email.message
import email.utils
import imaplib
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import Message
from typing import Any, Protocol

from services.mail.sanitize import html_to_text

log = logging.getLogger("mail.adapter")

_IMAP_TIMEOUT_S = 15
_SMTP_TIMEOUT_S = 10
_SNIPPET_FETCH = "<0.2048>"  # first bytes of the body text for list previews
_SNIPPET_MAX = 200
_PAGE_SIZE_MAX = 50
_SPECIAL_USE = ("sent", "drafts", "trash", "junk", "spam", "archive", "flagged", "all")
_LIST_RE = re.compile(r"^\((?P<flags>[^)]*)\)\s+(?P<delim>\"[^\"]*\"|NIL)\s+(?P<name>.*)$")
# CR, LF and every other control character: none may travel inside an IMAP
# command, where a newline would start a second command.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


class MailError(Exception):
    """A mail-server problem, phrased so it may travel to a browser."""


@dataclass(frozen=True)
class ImapConfig:
    """A resolved IMAP sign-in. Values come from Identity at request time."""

    host: str
    port: int
    tls: bool
    user: str
    password: str


@dataclass(frozen=True)
class SmtpConfig:
    """A resolved SMTP sign-in, when the household configured one."""

    host: str
    port: int
    tls: bool
    user: str
    password: str


@dataclass(frozen=True)
class MailAccountConfig:
    """Everything a provider adapter needs for one person's mailbox."""

    username: str
    address: str
    provider: str
    imap: ImapConfig
    smtp: SmtpConfig | None = None
    account_id: str = "primary"


@dataclass(frozen=True)
class MessageSummary:
    """One line of a folder listing."""

    uid: int
    subject: str
    sender: str
    date: str
    seen: bool
    flagged: bool
    snippet: str
    size: int


@dataclass(frozen=True)
class MessageDetail:
    """One message, with the raw HTML that the sanitizer still has to clean."""

    uid: int
    subject: str
    sender: str
    date: str
    seen: bool
    flagged: bool
    size: int
    text_body: str
    html_body: str
    attachments: list[dict[str, Any]] = field(default_factory=list)


class MailProviderAdapter(Protocol):
    """What any mail backend must offer. Routes never see the concrete class."""

    def list_folders(self) -> list[dict[str, Any]]: ...

    def list_messages(self, folder: str, page: int, page_size: int) -> dict[str, Any]: ...

    def get_message(self, folder: str, uid: int) -> MessageDetail: ...

    def search_messages(self, folder: str, query: str) -> list[MessageSummary]: ...

    def test_connection(self) -> dict[str, Any]: ...


# --- header and body decoding ----------------------------------------------


def _decode_header_value(raw: Any) -> str:
    """RFC 2047 headers (``=?utf-8?...?=``) read as plain text."""
    if not raw:
        return ""
    try:
        parts = email.header.decode_header(str(raw))
    except Exception:
        return str(raw)
    out = []
    for value, charset in parts:
        if isinstance(value, bytes):
            try:
                out.append(value.decode(charset or "utf-8", "replace"))
            except LookupError:
                out.append(value.decode("utf-8", "replace"))
        else:
            out.append(value)
    return "".join(out)


def _decode_payload(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


def _is_attachment(part: Message) -> bool:
    return (part.get_content_disposition() == "attachment") or bool(part.get_filename())


def _snippet(fragment: bytes) -> str:
    """A short preview from the first bytes of a fetched TEXT section.

    MailCow's mail is usually multipart: TEXT begins with the boundary and the
    first part's headers (typically text/plain). Whatever the shape, this
    degrades to empty rather than showing base64 mush.
    """
    if not fragment:
        return ""
    head = fragment[:4096]
    try:
        if head.lstrip().startswith(b"--"):
            boundary_end = head.find(b"\n") + 1  # the boundary line itself
            split = head.find(b"\r\n\r\n", boundary_end)
            offset = split + 4
            if split == -1:
                split = head.find(b"\n\n", boundary_end)
                offset = split + 2
            if split == -1:
                return ""
            part = email.message_from_bytes(head[boundary_end:split])
            if part.get_content_type() != "text/plain":
                return ""
            body = head[offset:]
            terminator = body.find(b"\n--")
            if terminator != -1:
                body = body[:terminator]
            text = _decode_payload_from(part, body.replace(b"\r\n", b"\n"))
        else:
            text = head.decode("utf-8", "replace")
            if text.lstrip().lower().startswith("<"):
                text = html_to_text(text)
    except Exception:
        return ""
    return _collapse(text)


def _decode_payload_from(part: Message, body: bytes) -> str:
    """Decode a fragment as the part's charset, honouring Content-Transfer-Encoding."""
    encoding = (part.get("Content-Transfer-Encoding") or "").strip().lower()
    payload = body
    if encoding == "base64":
        payload = base64.b64decode(body + b"===", validate=False)
    elif encoding == "quoted-printable":
        import quopri

        payload = quopri.decodestring(body)
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


def _collapse(text: str) -> str:
    flat = " ".join(text.split())
    return flat[:_SNIPPET_MAX].strip()


def _extract_bodies(msg: Message) -> tuple[str, str, list[dict[str, Any]]]:
    """First text body, first html body, and attachment metadata of a message."""
    text_body = ""
    html_body = ""
    attachments: list[dict[str, Any]] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        payload = part.get_payload(decode=True)
        if _is_attachment(part):
            attachments.append(
                {
                    "filename": _decode_header_value(part.get_filename()) or "attachment",
                    "content_type": content_type,
                    "size": len(payload) if payload is not None else 0,
                }
            )
            continue
        if content_type == "text/plain" and not text_body:
            text_body = _decode_payload(part)
        elif content_type == "text/html" and not html_body:
            html_body = _decode_payload(part)
    return text_body, html_body, attachments


def _summary_from(msg: Message, uid: int, flags_text: str, size: int, snippet: str) -> MessageSummary:
    flags = flags_text.lower()
    date = _decode_header_value(msg.get("Date")) or _decode_header_value(msg.get("Delivery-Date"))
    sender = email.utils.parseaddr(_decode_header_value(msg.get("From")))[1]
    sender_name = _decode_header_value(email.utils.parseaddr(_decode_header_value(msg.get("From")))[0])
    display_from = f"{sender_name} <{sender}>" if sender_name else sender
    return MessageSummary(
        uid=uid,
        subject=_decode_header_value(msg.get("Subject")),
        sender=display_from,
        date=date,
        seen="\\seen" in flags,
        flagged="\\flagged" in flags,
        snippet=snippet,
        size=size,
    )


def _decode_folder_name(raw: Any) -> str:
    """IMAP folder names arrive as modified UTF-7 (RFC 3501); read as text."""
    if not raw:
        return ""
    name = raw.decode("ascii", "replace") if isinstance(raw, bytes) else str(raw)
    name = name.strip()
    if len(name) >= 2 and name.startswith('"') and name.endswith('"'):
        name = name[1:-1]
    if "&" not in name:
        return name
    out: list[str] = []
    index = 0
    while index < len(name):
        if name[index] != "&":
            out.append(name[index])
            index += 1
            continue
        end = name.find("-", index)
        token = name[index + 1 : end] if end != -1 else name[index + 1 :]
        consumed = (end + 1) if end != -1 else len(name)
        if not token:
            out.append("&")
            index = consumed
            continue
        padded = token.replace(",", "/") + "=" * ((4 - len(token) % 4) % 4)
        try:
            out.append(base64.b64decode(padded).decode("utf-16-be"))
        except Exception:
            out.append(token)
        index = consumed
    return "".join(out)


def _encode_folder_name(name: str) -> str:
    """Back to modified UTF-7 so ``select`` accepts every folder name."""
    if all("\x20" <= ch <= "\x7e" for ch in name):
        return name.replace("&", "&-")
    out: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if not pending:
            return
        encoded = base64.b64encode("".join(pending).encode("utf-16-be")).decode("ascii")
        out.append("&" + encoded.rstrip("=").replace("/", ",") + "-")
        pending.clear()

    for ch in name:
        if "\x20" <= ch <= "\x7e":
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            pending.append(ch)
    flush()
    return "".join(out)


def _sanitize_needle(query: str) -> str:
    """A search term safe to embed in a quoted IMAP SEARCH string.

    Quotes and backslashes would escape the quoting; CR and LF (and every
    other control character) would end the command and start an injected one.
    """
    return _CONTROL_CHARS_RE.sub("", query.replace('"', "").replace("\\", "")).strip()


def _parse_fetch_int(text: str, key: str) -> int:
    match = re.search(rf"{key} (\d+)", text)
    return int(match.group(1)) if match else 0


def _parse_fetch_flags(text: str) -> str:
    match = re.search(r"FLAGS \(([^)]*)\)", text)
    return match.group(1) if match else ""


def _parse_fetch_date(text: str) -> str:
    match = re.search(r'INTERNALDATE "([^"]*)"', text)
    if not match:
        return ""
    try:
        parsed = imaplib.Time2Internaldate(imaplib.Internaldate2tuple(match.group(1).encode()))
    except Exception:
        return match.group(1)
    return parsed


# --- the adapter ------------------------------------------------------------


class MailCowImapAdapter:
    """Read-only IMAP/SMTP adapter for MailCow, SOGo or any IMAP server."""

    def __init__(self, config: ImapConfig) -> None:
        self._config = config

    # -- plumbing ------------------------------------------------------------

    @contextlib.contextmanager
    def _connection(self):
        cfg = self._config
        timeout = {"timeout": _IMAP_TIMEOUT_S}
        try:
            if cfg.tls:
                context = ssl.create_default_context()
                conn = imaplib.IMAP4_SSL(cfg.host, cfg.port, ssl_context=context, **timeout)
            else:
                conn = imaplib.IMAP4(cfg.host, cfg.port, **timeout)
        except Exception as err:
            log.warning("mail IMAP connect failed host=%s: %s", cfg.host, err)
            raise MailError("The mail server did not answer") from err
        try:
            try:
                # A plain connection to a server that offers STARTTLS must be
                # upgraded before the password crosses the wire in the clear.
                if not cfg.tls and "STARTTLS" in getattr(conn, "capabilities", ()):
                    conn.starttls(ssl_context=ssl.create_default_context())
                conn.login(cfg.user, cfg.password)
            except imaplib.IMAP4.error as err:
                log.warning("mail IMAP login refused host=%s: %s", cfg.host, err)
                raise MailError("The mail server refused the sign in") from err
            yield conn
        except MailError:
            raise
        except Exception as err:
            log.warning("mail IMAP error host=%s: %s", cfg.host, err)
            raise MailError("The mail server did not answer as expected") from err
        finally:
            with contextlib.suppress(Exception):
                conn.logout()

    def _select(self, conn: imaplib.IMAP4, folder: str) -> None:
        # A folder name reaches SELECT verbatim; a CR or LF inside it would
        # end the command and start an injected one, so refuse those outright.
        if _CONTROL_CHARS_RE.search(folder):
            raise MailError("The mail folder name is not valid")
        # Names with spaces ("Sent Items") only parse as one mailbox when the
        # IMAP string is quoted, with backslashes and quotes escaped inside.
        encoded = _encode_folder_name(folder).replace("\\", "\\\\").replace('"', '\\"')
        try:
            status, _data = conn.select(f'"{encoded}"', readonly=True)
        except imaplib.IMAP4.error as err:
            log.warning("mail IMAP select failed folder=%s: %s", folder, err)
            raise MailError("The mail folder could not be opened") from err
        if status != "OK":
            raise MailError("The mail folder could not be opened")

    # -- adapter interface ---------------------------------------------------

    def list_folders(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            status, lines = conn.list()
        if status != "OK" or not lines:
            raise MailError("The mail server did not report its folders")
        folders: list[dict[str, Any]] = []
        for line in lines:
            if not isinstance(line, bytes):
                continue
            match = _LIST_RE.match(line.decode("ascii", "replace").rstrip())
            if not match:
                continue
            flags = [flag.lstrip("\\") for flag in match.group("flags").split() if flag]
            folders.append(
                {
                    "name": _decode_folder_name(match.group("name")),
                    "flags": flags,
                    "special_use": next((flag.lower() for flag in flags if flag.lower() in _SPECIAL_USE), ""),
                }
            )
        return folders

    def list_messages(self, folder: str, page: int, page_size: int) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, _PAGE_SIZE_MAX))
        with self._connection() as conn:
            self._select(conn, folder)
            status, data = conn.uid("SEARCH", None, "ALL")
            if status != "OK" or not data or not data[0]:
                return self._page(folder, page, page_size, total=0, rows=[])
            # UIDs arrive in arrival order; the newest message is last.
            uids = [int(uid) for uid in data[0].split()]
            uids.reverse()
            window = uids[(page - 1) * page_size : page * page_size]
            if not window:
                return self._page(folder, page, page_size, total=len(uids), rows=[])
            uid_set = ",".join(str(uid) for uid in window)
            status, fetched = conn.uid(
                "FETCH",
                uid_set,
                "(FLAGS RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS (SUBJECT FROM TO DATE)])",
            )
            if status != "OK" or not fetched:
                raise MailError("The mail server did not answer as expected")
            status, previews = conn.uid("FETCH", uid_set, f"(BODY.PEEK[TEXT]{_SNIPPET_FETCH})")
            if status != "OK":
                previews = []
            previews_by_uid = self._previews_by_uid(previews)
            rows = [self._summary_row(item, previews_by_uid) for item in fetched if isinstance(item, tuple)]
            rows.sort(key=lambda row: -row["uid"])
            return self._page(folder, page, page_size, total=len(uids), rows=rows)

    def get_message(self, folder: str, uid: int) -> MessageDetail:
        with self._connection() as conn:
            self._select(conn, folder)
            status, fetched = conn.uid(
                "FETCH",
                str(int(uid)),
                "(FLAGS RFC822.SIZE INTERNALDATE BODY.PEEK[])",
            )
        if status != "OK" or not fetched:
            raise MailError("The message could not be read")
        raw: bytes | None = None
        meta = ""
        for item in fetched:
            if isinstance(item, tuple) and len(item) == 2 and item[1]:
                meta = item[0].decode("ascii", "replace")
                raw = item[1]
                break
        if raw is None:
            raise MailError("The message could not be read")
        msg = email.message_from_bytes(raw)
        text_body, html_body, attachments = _extract_bodies(msg)
        summary = _summary_from(msg, int(uid), _parse_fetch_flags(meta), _parse_fetch_int(meta, "RFC822.SIZE"), "")
        return MessageDetail(
            uid=summary.uid,
            subject=summary.subject,
            sender=summary.sender,
            date=_parse_fetch_date(meta) or summary.date,
            seen=summary.seen,
            flagged=summary.flagged,
            size=summary.size,
            text_body=text_body or (html_to_text(html_body) if html_body else ""),
            html_body=html_body,
            attachments=attachments,
        )

    def search_messages(self, folder: str, query: str) -> list[MessageSummary]:
        needle = _sanitize_needle(query)
        if not needle:
            return []
        needle = needle[:200]
        with self._connection() as conn:
            self._select(conn, folder)
            uids = self._search_uids(conn, needle)
            if not uids:
                return []
            uid_set = ",".join(str(uid) for uid in uids[:_PAGE_SIZE_MAX])
            status, fetched = conn.uid(
                "FETCH",
                uid_set,
                "(FLAGS RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])",
            )
            previews: list[Any] = []
            if uids[:_PAGE_SIZE_MAX]:
                status_previews, previews = conn.uid(
                    "FETCH",
                    uid_set,
                    f"(BODY.PEEK[TEXT]{_SNIPPET_FETCH})",
                )
                if status_previews != "OK":
                    previews = []
        if status != "OK" or not fetched:
            raise MailError("The mail server did not answer as expected")
        previews_by_uid = self._previews_by_uid(previews)
        rows = [self._summary_row(item, previews_by_uid) for item in fetched if isinstance(item, tuple)]
        rows.sort(key=lambda row: -row["uid"])
        return [
            MessageSummary(
                uid=row["uid"],
                subject=row["subject"],
                sender=row["sender"],
                date=row["date"],
                seen=row["seen"],
                flagged=row["flagged"],
                snippet=row["snippet"],
                size=row["size"],
            )
            for row in rows
        ]

    def test_connection(self) -> dict[str, Any]:
        try:
            with self._connection() as conn:
                status, _data = conn.select("INBOX", readonly=True)
                if status != "OK":
                    raise MailError("The mail folder could not be opened")
        except MailError as err:
            return {"ok": False, "error": str(err)}
        return {"ok": True, "error": None}

    # -- helpers -------------------------------------------------------------

    def _search_uids(self, conn: imaplib.IMAP4, needle: str) -> list[int]:
        # The needle is wrapped in quotes for the server; quotes, backslashes
        # and CR/LF inside it would break out of that string, so they never
        # reach the command (defensively, even though search_messages strips).
        needle = _sanitize_needle(needle)
        if not needle:
            return []
        try:
            status, data = conn.uid("SEARCH", "CHARSET", "UTF-8", "TEXT", f'"{needle}"')
            if status != "OK":
                status, data = conn.uid("SEARCH", "TEXT", f'"{needle}"')
        except imaplib.IMAP4.error as err:
            log.warning("mail IMAP search failed: %s", err)
            raise MailError("The mail server rejected the search") from err
        if status != "OK" or not data or not data[0]:
            return []
        uids = [int(uid) for uid in data[0].split()]
        uids.reverse()
        return uids

    def _summary_row(self, item: tuple[bytes, bytes], previews_by_uid: dict[int, str]) -> dict[str, Any]:
        meta = item[0].decode("ascii", "replace")
        uid = _parse_fetch_int(meta, "UID") or _parse_fetch_int(meta, "FETCH")
        msg = email.message_from_bytes(item[1])
        size = _parse_fetch_int(meta, "RFC822.SIZE")
        summary = _summary_from(msg, uid, _parse_fetch_flags(meta), size, "")
        snippet = previews_by_uid.get(uid, "")
        return {
            "uid": uid,
            "subject": summary.subject,
            "sender": summary.sender,
            "date": _parse_fetch_date(meta) or summary.date,
            "seen": summary.seen,
            "flagged": summary.flagged,
            "snippet": snippet,
            "size": size,
        }

    def _previews_by_uid(self, previews: list[Any]) -> dict[int, str]:
        out: dict[int, str] = {}
        for item in previews or []:
            if not isinstance(item, tuple) or len(item) != 2 or not item[1]:
                continue
            meta = item[0].decode("ascii", "replace")
            uid = _parse_fetch_int(meta, "UID")
            if uid:
                out[uid] = _snippet(item[1])
        return out

    def _page(self, folder: str, page: int, page_size: int, total: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"folder": folder, "page": page, "page_size": page_size, "total": total, "messages": rows}



    def get_attachment(self, folder: str, uid: int, index: int) -> dict[str, Any]:
        """Return one attachment's bytes and metadata (by walk order index)."""
        with self._connection() as conn:
            self._select(conn, folder)
            status, fetched = conn.uid("FETCH", str(int(uid)), "(BODY.PEEK[])")
        if status != "OK" or not fetched:
            raise MailError("The message could not be read")
        raw: bytes | None = None
        for item in fetched:
            if isinstance(item, tuple) and len(item) == 2 and item[1]:
                raw = item[1]
                break
        if raw is None:
            raise MailError("The message could not be read")
        msg = email.message_from_bytes(raw)
        i = 0
        for part in msg.walk():
            if part.is_multipart():
                continue
            if not _is_attachment(part):
                continue
            if i == index:
                payload = part.get_payload(decode=True) or b""
                return {
                    "filename": _decode_header_value(part.get_filename()) or "attachment",
                    "content_type": part.get_content_type() or "application/octet-stream",
                    "size": len(payload),
                    "data": payload,
                }
            i += 1
        raise MailError("The attachment was not found")

    def append_draft(self, folder: str, message_bytes: bytes, flags: str = "\\Draft \\Seen") -> dict[str, Any]:
        """Append a message (draft or sent copy) to a folder."""
        with self._connection() as conn:
            # select not required for APPEND, but ensure folder name is safe
            if _CONTROL_CHARS_RE.search(folder):
                raise MailError("The mail folder name is not valid")
            encoded = _encode_folder_name(folder).replace("\\", "\\\\").replace('"', '\\"')
            try:
                status, _data = conn.append(f'"{encoded}"', flags, None, message_bytes)
            except imaplib.IMAP4.error as err:
                log.warning("mail IMAP append failed folder=%s: %s", folder, err)
                raise MailError("The draft could not be saved") from err
        if status != "OK":
            raise MailError("The draft could not be saved")
        return {"ok": True}


def build_message(
    *,
    from_address: str,
    to: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: str = "",
    body_text: str = "",
    body_html: str = "",
    attachments: list[dict[str, Any]] | None = None,
    in_reply_to: str = "",
    references: str = "",
) -> bytes:
    """Build a MIME message. Attachments items: {filename, content_type, data(bytes)}."""
    from email.message import EmailMessage
    from email.utils import formatdate, make_msgid

    msg = EmailMessage()
    msg["From"] = from_address
    msg["To"] = ", ".join([a for a in to if a])
    if cc:
        msg["Cc"] = ", ".join([a for a in cc if a])
    msg["Subject"] = subject or ""
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(from_address.split("@")[-1] if "@" in from_address else "localhost"))
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    # Body
    if body_html:
        # multipart/alternative
        msg.set_content(body_text or html_to_text(body_html) or "")
        msg.add_alternative(body_html, subtype="html")
    else:
        msg.set_content(body_text or "")
    # Attachments
    for att in (attachments or []):
        data = att.get("data") or b""
        if isinstance(data, str):
            data = data.encode("utf-8")
        filename = str(att.get("filename") or "attachment")
        ctype = str(att.get("content_type") or "application/octet-stream")
        maintype, _, subtype = ctype.partition("/")
        if not subtype:
            maintype, subtype = "application", "octet-stream"
        try:
            msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
        except Exception:
            msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=filename)
    # Note: BCC recipients are not added as headers (correct) but must be passed to SMTP send
    return msg.as_bytes()


def send_smtp_message(config: SmtpConfig, from_address: str, to: list[str], message_bytes: bytes) -> dict[str, Any]:
    """Send a message via SMTP. `to` must be a non-empty list of recipients."""
    if not to:
        raise MailError("No recipients were provided")
    try:
        if config.tls:
            with smtplib.SMTP_SSL(config.host, config.port, context=ssl.create_default_context(), timeout=_SMTP_TIMEOUT_S) as smtp:
                smtp.login(config.user, config.password)
                smtp.sendmail(from_address, to, message_bytes)
        else:
            with smtplib.SMTP(config.host, config.port, timeout=_SMTP_TIMEOUT_S) as smtp:
                smtp.ehlo()
                if smtp.has_extn("starttls"):
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                smtp.login(config.user, config.password)
                smtp.sendmail(from_address, to, message_bytes)
    except MailError:
        raise
    except Exception as err:
        log.warning("mail SMTP send failed host=%s: %s", config.host, err)
        raise MailError("The message could not be sent") from err
    return {"ok": True}


def test_smtp_connection(config: SmtpConfig) -> dict[str, Any]:
    """Sign in to the outgoing server; Phase 1 never sends anything.

    ``tls`` follows the mail world's two modes: True is implicit TLS (the
    socket is TLS from the first byte, usually port 465), False is a plain
    socket upgraded with STARTTLS when the server offers it (usually 587).
    """
    try:
        if config.tls:
            with smtplib.SMTP_SSL(config.host, config.port, context=ssl.create_default_context(), timeout=_SMTP_TIMEOUT_S) as smtp:
                smtp.login(config.user, config.password)
        else:
            with smtplib.SMTP(config.host, config.port, timeout=_SMTP_TIMEOUT_S) as smtp:
                smtp.ehlo()
                if smtp.has_extn("starttls"):
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                smtp.login(config.user, config.password)
    except Exception as err:
        log.warning("mail SMTP test failed host=%s: %s", config.host, err)
        return {"ok": False, "error": "The outgoing mail server refused the connection"}
    return {"ok": True, "error": None}
