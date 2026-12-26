"""A small, read-only MailCow client.

Two ways in. An API key travels in the ``X-API-Key`` header. An admin name and
password use the same form as MailCow's own admin page, and the session cookie
then opens the API for reading. MailCow counts every refused sign-in towards
blocking the sender's address, so a refused secret is never tried again here.

MailCow reports many failures as HTTP 200 with a ``type``, so that is always
looked at too.
"""

from __future__ import annotations

import json
import re
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from services.mail import netguard, webfetch
from services.mail.netguard import CheckFailed

KEY_HINT = "In MailCow: System, Configuration, Access, Administrators, API."


@dataclass(frozen=True)
class MailcowConnection:
    """The household's MailCow. ``secret`` is the API key or the admin's password."""

    url: str
    auth: str  # "key" | "password"
    secret: str = field(repr=False)
    admin_user: str = ""
    own_certificate: bool = False


def clean_url(value: object) -> str:
    """https://name[:port] without path, user or query, or a CheckFailed."""
    text = str(value or "").strip()
    if text and "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise CheckFailed("name", "The MailCow address must start with https://", "For example https://mail.example.com.")
    try:
        port = parts.port
    except ValueError:
        raise CheckFailed("name", "The port in the MailCow address is not valid", "Check the address.") from None
    host = netguard.clean_host(parts.hostname)
    shown = f"[{host}]" if ":" in host else host
    return f"https://{shown}" + (f":{port}" if port and port != 443 else "")


class MailcowClient:
    """One connection to MailCow; make a new one for each request."""

    def __init__(self, connection: MailcowConnection) -> None:
        self._connection = connection
        self._base = clean_url(connection.url)
        self._cookies: dict[str, str] = {}
        self._signed_in = False
        self._renewed = False

    def _context(self) -> ssl.SSLContext:
        context = netguard.verifying_context()
        if self._connection.own_certificate:
            # The admin chose this for this one address: its certificate is self-made.
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        return context

    def _send(self, method: str, path: str, *, form: dict[str, str] | None = None) -> webfetch.WebAnswer:
        headers = {"Accept": "application/json, text/html"}
        body = None
        if self._connection.auth == "key":
            headers["X-API-Key"] = self._connection.secret
        elif self._cookies:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in self._cookies.items())
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(form).encode("utf-8")
        answer = webfetch.fetch(method, f"{self._base}{path}", headers=headers, body=body, context=self._context(), any_port=True)
        if self._connection.auth != "key":
            self._cookies.update(answer.cookies)
        return answer

    def _sign_in(self) -> None:
        page = self._send("GET", "/admin")
        if page.status == 404:
            raise CheckFailed("sign_in", "This MailCow is too old for sign-in by name", f"Use an API key. {KEY_HINT}", "need_key")
        form = {"login_user": self._connection.admin_user, "pass_user": self._connection.secret}
        text = page.body.decode("utf-8", "replace")
        token = re.search(r"csrf_token[\"']?\s*(?:value=|[:=])\s*[\"']([0-9a-f]{16,})[\"']", text)
        if token:
            form["csrf_token"] = token.group(1)
        answer = self._send("POST", "/admin", form=form)
        target = urlsplit(answer.location).path.rstrip("/")
        if answer.status in (301, 302, 303) and target.startswith("/admin/"):
            self._signed_in = True
            return
        if answer.status in (301, 302, 303) and target == "/admin":
            raise CheckFailed(
                "sign_in", "MailCow wants a new password or a second step for this admin first", f"Finish that in MailCow, or use an API key. {KEY_HINT}", "need_key"
            )
        said = answer.body.decode("utf-8", "replace")
        if re.search(r"Modal\(document\.getElementById\([\"']ConfirmTFAModal", said):
            raise CheckFailed("sign_in", "This MailCow admin uses two-step sign-in", f"Use an API key instead. {KEY_HINT}", "need_key")
        raise CheckFailed("sign_in", "MailCow did not accept the admin name or password", "Check both. An API key works too.", "password")

    def get(self, path: str) -> Any:
        """GET /api/v1/get/<path>, as parsed JSON."""
        by_password = self._connection.auth != "key"
        if by_password and not self._signed_in:
            self._sign_in()
        answer = self._send("GET", f"/api/v1/get/{path}")
        try:
            data = json.loads(answer.body) if answer.body.strip() else None
        except ValueError:
            data = None
        failed = isinstance(data, dict) and str(data.get("type") or "") in ("error", "danger")
        if answer.status == 200 and data is not None and not failed:
            return data
        said = str(data.get("msg") or "") if isinstance(data, dict) else ""
        if not by_password and "api access denied" in said:
            raise CheckFailed(
                "sign_in", "MailCow does not allow this server to use the API key", f"Add this server's address to the key's allowed addresses. {KEY_HINT}", "key_address"
            )
        if not by_password and answer.status in (401, 403):
            raise CheckFailed("sign_in", "MailCow did not accept the API key", f"Check that the key is complete and switched on. {KEY_HINT}", "key")
        if by_password and not self._renewed and (answer.status in (401, 403) or data is None):
            # The session ended. The password was accepted before, so one new sign-in is safe.
            self._renewed, self._signed_in = True, False
            self._cookies.clear()
            return self.get(path)
        raise CheckFailed("read", "MailCow did not answer as expected", "Check that the address belongs to a MailCow server.", "answer")

    def version(self) -> str:
        data = self.get("status/version")
        version = data.get("version") if isinstance(data, dict) else None
        if not version:
            raise CheckFailed("read", "This address does not answer like MailCow", "Check the address.", "answer")
        return str(version)

    def mailboxes(self) -> list[dict[str, Any]]:
        data = self.get("mailbox/all")
        if data == {}:
            return []  # MailCow's answer when it has no domains yet
        if not isinstance(data, list):
            raise CheckFailed("read", "MailCow did not send a list of mailboxes", "Check that the key or the admin may read mailboxes.", "answer")
        return [row for row in data if isinstance(row, dict) and row.get("username")]

    def mailbox(self, address: str) -> dict[str, Any] | None:
        data = self.get(f"mailbox/{quote(address, safe='@')}")
        return data if isinstance(data, dict) and data.get("username") else None

    def domains(self) -> list[dict[str, Any]]:
        data = self.get("domain/all")
        if data == {}:
            return []
        if not isinstance(data, list):
            raise CheckFailed("read", "MailCow did not send a list of domains", "Check that the key or the admin may read domains.", "answer")
        return [row for row in data if isinstance(row, dict) and row.get("domain")]

    def mail_queue(self) -> list[dict[str, Any]]:
        data = self.get("mailq/all")
        if not isinstance(data, list):
            raise CheckFailed("read", "MailCow did not send its mail queue", "Check that the key or the admin may read the queue.", "answer")
        return [row for row in data if isinstance(row, dict)]

    def quarantine(self) -> list[dict[str, Any]]:
        """The quarantined mails as rows. Only how many there are is ever sent on."""
        data = self.get("quarantine/all")
        if not isinstance(data, list):
            raise CheckFailed("read", "MailCow did not send its quarantine list", "Check that the key or the admin may read the quarantine.", "answer")
        return [row for row in data if isinstance(row, dict)]

    def containers(self) -> dict[str, dict[str, Any]]:
        data = self.get("status/containers")
        if not isinstance(data, dict) or not data:
            raise CheckFailed("read", "MailCow did not send its service states", "Check that the key or the admin may read the services.", "answer")
        return {str(name): row for name, row in data.items() if isinstance(row, dict) and row.get("state")}

    def vmail(self) -> dict[str, Any]:
        """The disk that holds the mail, in the words of ``df``: "11G" of "40G", "28%"."""
        data = self.get("status/vmail")
        wanted = {key: data[key] for key in ("disk", "used", "total", "used_percent") if isinstance(data, dict) and key in data}
        if not any(key in wanted for key in ("used", "total", "used_percent")):
            raise CheckFailed("read", "MailCow did not send its disk usage", "Check that the key or the admin may read the disk usage.", "answer")
        return wanted

    def logs(self, kind: str, limit: int = 200) -> list[dict[str, str]]:
        """The newest log lines of one kind, made safe for an admin to read."""
        if kind not in LOG_KINDS:
            raise CheckFailed("read", "This log part is not known", "Choose one of the offered log parts.", "answer")
        count = max(1, min(int(limit or LOG_LIMIT), LOG_LIMIT))
        data = self.get(f"logs/{kind}/{count}")
        if data == {}:
            return []
        if not isinstance(data, list):
            raise CheckFailed("read", "MailCow did not send log lines", "Check that the key or the admin may read the logs.", "answer")
        return normalize_logs(kind, data, count)


def last_sign_in(row: dict[str, Any]) -> int:
    """When somebody last used this mailbox, by a mail app or on the web; 0 when never."""
    times = [0]
    for way in ("last_imap_login", "last_pop3_login", "last_sso_login"):
        try:
            times.append(int(float(row.get(way) or 0)))
        except (TypeError, ValueError):
            continue
    return max(times)


def is_active(row: dict[str, Any]) -> bool:
    return str(row.get("active", "")) in ("1", "True", "true")


# --- Logs ----------------------------------------------------------------------
# MailCow returns log entries as lists (or {} when empty). Each kind has its own
# shape; we keep only time, a level and a plain text, and we never expose a
# message subject or body. Mail addresses inside the text are shortened.

LOG_KINDS = ("postfix", "dovecot", "rspamd-history", "netfilter")
LOG_LIMIT = 200

_EMAIL_RE = re.compile(r"([A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")


def _shorten_email(match: re.Match[str]) -> str:
    local, domain = match.group(1), match.group(2)
    keep = local[:1] if local else "?"
    return f"{keep}***@{domain}"


# Postfix header checks and Dovecot's mail log can be set up to write a subject.
_SUBJECT_RE = re.compile(r"(\bsubject\s*[:=]\s*).*", re.IGNORECASE | re.DOTALL)


def redact_text(value: object) -> str:
    """Plain text with every mail address shortened and a subject left out."""
    return _SUBJECT_RE.sub(r"\1(not shown)", _EMAIL_RE.sub(_shorten_email, str(value or "")))


def _pick_time(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value is None or value == "":
            continue
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            text = str(value).strip()
            if text:
                return text
            continue
        # unix seconds (MailCow uses seconds for most logs)
        if number > 10_000_000_000:  # milliseconds
            number = number // 1000
        if number > 0:
            try:
                return datetime.fromtimestamp(number, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except (OverflowError, OSError, ValueError):
                return str(number)
    return ""


def _normalize_level(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return "info"
    if any(word in text for word in ("err", "crit", "alert", "emerg", "fatal", "fail", "reject", "banned", "ban")):
        return "error"
    if any(word in text for word in ("warn",)):
        return "warning"
    if any(word in text for word in ("notice",)):
        return "notice"
    if any(word in text for word in ("debug",)):
        return "debug"
    return "info"


def _line(kind: str, row: dict[str, Any]) -> dict[str, str] | None:
    """One log row turned into {time, level, text}, or None when empty.

    Only fields that are safe to show are read. Subjects and message bodies are
    never included.
    """
    if not isinstance(row, dict):
        return None
    if kind == "rspamd-history":
        # Shape from MailCow API: unix_time, score, action, sender_smtp, rcpt_smtp,
        # rcpt_mime, sender_mime, subject, message-id, ip, user, size, symbols...
        # subject and message content must never leave the server.
        sender = redact_text(row.get("sender_smtp") or row.get("sender_mime") or "")
        rcpts = row.get("rcpt_smtp") or row.get("rcpt_mime") or []
        if isinstance(rcpts, list):
            rcpt_text = ", ".join(redact_text(r) for r in rcpts if r)
        else:
            rcpt_text = redact_text(rcpts)
        action = str(row.get("action") or "")
        score = row.get("score")
        score_text = "" if score is None else f" score {score}"
        parts = [p for p in (action, f"from {sender}" if sender else "", f"to {rcpt_text}" if rcpt_text else "") if p]
        text = "; ".join(parts) + score_text
        level = "warning" if action in ("reject", "soft reject", "greylist", "add header") else "info"
        if str(row.get("is_skipped")) == "True":
            level = "notice"
        return {"time": _pick_time(row, "unix_time", "time"), "level": _normalize_level(level), "text": redact_text(text.strip()) or "Spam filter entry"}
    # syslog-like: time, program, priority/message OR message/msg
    time = _pick_time(row, "time", "created")
    # netfilter uses priority like "crit"/"warn" and message; dovecot/postfix use priority+message
    priority = row.get("priority") or row.get("level") or ""
    # Some entries carry "program" + "message"
    program = str(row.get("program") or "").strip()
    message = row.get("message") if row.get("message") not in (None, "") else row.get("msg")
    if message is None:
        # fallback: join safe scalar fields except obvious subject/body keys
        safe = []
        for k, v in row.items():
            if k.lower() in {"subject", "header_subject", "content", "body", "html", "text_plain", "text_html"}:
                continue
            if isinstance(v, (str, int, float)) and str(v).strip():
                safe.append(f"{k}={v}")
        message = " ".join(safe)
    text = str(message or "").strip()
    if program and program.lower() not in text.lower():
        text = f"{program}: {text}" if text else program
    return {"time": time, "level": _normalize_level(priority), "text": redact_text(text) or "Log entry"}


def normalize_logs(kind: str, data: Any, limit: int = LOG_LIMIT) -> list[dict[str, str]]:
    """Turn a MailCow log answer into safe {time, level, text} rows."""
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for row in data[: max(0, min(limit, LOG_LIMIT))]:
        line = _line(kind, row if isinstance(row, dict) else {})
        if line and line.get("text"):
            out.append(line)
    return out


def household_choices(rows: list[dict[str, Any]], *, mailcow_address: str = "", mail_user: str = "", username: str = "") -> dict[str, Any]:
    """Active mailboxes as address and name only, and the one that fits this person."""
    boxes = sorted(
        ({"address": str(row["username"]).lower(), "name": str(row.get("name") or "")} for row in rows if is_active(row)),
        key=lambda box: box["address"],
    )
    known = {box["address"] for box in boxes}
    match = next((want for want in (mailcow_address.strip().lower(), mail_user.strip().lower()) if want in known), None)
    if match is None:
        same = [address for address in known if address.partition("@")[0] == username.strip().lower()]
        match = same[0] if len(same) == 1 else None
    return {"mailboxes": boxes, "suggested": match}
