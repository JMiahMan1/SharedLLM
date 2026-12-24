"""Resolve one person's mailbox from Identity at request time.

Nothing about the household's mail setup is written here: the IMAP host,
ports and TLS choices come from Identity's global settings (seeded from the
environment), and the mailbox credentials come from Identity's per-user
resolve. When a needed setting is absent the failure names exactly which
setting to set, rather than guessing a default host or port.

Phase 2: also resolves per-user generic IMAP/SMTP external accounts stored in
Identity (encrypted). The built-in MailCow mailbox is the "primary" account.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import urllib.parse

import aiohttp

from services.config import IDENTITY_SVC_URL
from services.mail import netguard
from services.mail.adapter import (
    ImapConfig,
    MailAccountConfig,
    MailCowImapAdapter,
    SmtpConfig,
)

log = logging.getLogger("mail.mailbox")

_IDENTITY_TIMEOUT_S = 10
_SHOWN_SETTINGS = (
    "imap_host", "imap_port", "imap_tls", "imap_user", "smtp_host", "smtp_port", "smtp_tls", "smtp_user", "dav_url",
)
#: Ports that begin in the clear and are then upgraded with STARTTLS.
_UPGRADE_PORTS = frozenset({25, 143, 587, 2525})
_TLS_VALUES = {"true": True, "false": False, "1": True, "0": False, "yes": True, "no": False}


class MailboxNotLinked(Exception):
    """The user has no mailbox linked (identity answered, nothing to read)."""


class SettingsIncomplete(Exception):
    """A mail setting the service refuses to guess is missing or invalid."""

    def __init__(self, setting: str, problem: str) -> None:
        super().__init__(problem)
        self.setting = setting
        self.problem = problem


class IdentityUnavailable(Exception):
    """Identity could not be asked; the mail state is simply unknown."""


async def _identity_request(method: str, path: str, body: dict | None) -> tuple[int, dict]:
    import os

    headers = {"X-Internal-Secret": os.getenv("INTERNAL_SECRET", "")}
    url = f"{IDENTITY_SVC_URL.rstrip('/')}{path}"
    try:
        async with (
            aiohttp.ClientSession(headers=headers) as session,
            session.request(
                method,
                url,
                json=body,
                timeout=aiohttp.ClientTimeout(total=_IDENTITY_TIMEOUT_S),
            ) as resp,
        ):
            if resp.status != 200:
                # Try to read body for 404/other handling
                try:
                    answer = await resp.json(content_type=None)
                except Exception:
                    answer = {}
                return resp.status, answer if isinstance(answer, dict) else {}
            answer = await resp.json(content_type=None)
    except Exception as err:
        log.warning("mail could not reach identity: %s", err)
        raise IdentityUnavailable("The identity service did not answer") from err
    return 200, answer if isinstance(answer, dict) else {}


async def _identity_resolve(username: str) -> dict:
    status, answer = await _identity_request("POST", "/api/resolve", {"rag_user": username})
    if status in (401, 404):
        raise MailboxNotLinked()
    if status != 200:
        log.warning("identity resolve answered HTTP %s for a mailbox lookup", status)
        raise IdentityUnavailable("The identity service did not answer as expected")
    return answer


async def _identity_settings() -> dict[str, str]:
    status, answer = await _identity_request("GET", "/api/settings", None)
    if status != 200:
        log.warning("identity settings answered HTTP %s for a mailbox lookup", status)
        raise IdentityUnavailable("The identity service did not answer as expected")
    if isinstance(answer, list):
        answer = {row.get("key", ""): row.get("value", "") for row in answer if isinstance(row, dict)}
    return {key: (value if isinstance(value, str) else "") for key, value in answer.items()}


def _hostname(url: str | None) -> str:
    if not url:
        return ""
    try:
        host = urllib.parse.urlsplit(url.strip()).hostname
    except ValueError:
        return ""
    return host or ""


def _required_int(settings: dict[str, str], key: str) -> int:
    value = (settings.get(key) or "").strip()
    if not value:
        raise SettingsIncomplete(key, f"The mail setting {key} is not set. Set it in Identity settings (or {key.upper()} in .env).")
    try:
        return int(value)
    except ValueError as err:
        raise SettingsIncomplete(
            key,
            f"The mail setting {key} is not a port number. Set {key.upper()} to the server's port.",
        ) from err


def _required_tls(settings: dict[str, str], key: str) -> bool:
    value = (settings.get(key) or "").strip().lower()
    if value not in _TLS_VALUES:
        raise SettingsIncomplete(
            key,
            f"The mail setting {key} is not set. Set it to true or false in Identity settings (or {key.upper()} in .env).",
        )
    return _TLS_VALUES[value]


async def list_accounts(username: str) -> list[dict[str, str]]:
    """List all mail accounts for the user (primary MailCow + external)."""
    status, answer = await _identity_request("GET", f"/internal/mail/accounts/{urllib.parse.quote(username, safe='')}", None)
    if status == 404:
        # Fall back to legacy primary-only view
        return await _legacy_accounts(username)
    if status != 200:
        # Identity may not have the new endpoint yet; fall back gracefully.
        return await _legacy_accounts(username)
    accounts = answer.get("accounts")
    if not isinstance(accounts, list):
        return await _legacy_accounts(username)
    out = []
    for a in accounts:
        if not isinstance(a, dict):
            continue
        out.append({
            "id": str(a.get("id") or ""),
            "label": str(a.get("label") or ""),
            "provider": str(a.get("provider") or ""),
            "from_address": str(a.get("from_address") or ""),
            # The owner's own settings, so the edit form can show them. Never a password.
            **{key: a[key] for key in _SHOWN_SETTINGS if key in a},
        })
    if out:
        return out
    return await _legacy_accounts(username)


async def _legacy_accounts(username: str) -> list[dict[str, str]]:
    try:
        resolved = await _identity_resolve(username)
    except MailboxNotLinked:
        return []
    mail_user = (resolved.get("mail_user") or "").strip()
    mail_pass = resolved.get("mail_pass") or ""
    if not mail_user or not mail_pass:
        return []
    return [{
        "id": "primary",
        "label": "MailCow",
        "provider": "mailcow",
        "from_address": mail_user,
    }]


async def load_account(username: str, account_id: str | None = None) -> MailAccountConfig:
    """The mailbox configuration for this user and account, or a precise failure.

    account_id None/"primary" preserves the legacy MailCow path.
    """
    if not account_id or account_id == "primary":
        return await _load_legacy_primary(username)

    # External/specific account
    status, answer = await _identity_request(
        "GET",
        f"/internal/mail/accounts/{urllib.parse.quote(username, safe='')}/{urllib.parse.quote(str(account_id), safe='')}",
        None,
    )
    if status == 404:
        raise MailboxNotLinked()
    if status != 200:
        raise IdentityUnavailable("The identity service did not answer as expected")
    return await _config_from_resolved(answer, username)


def _points_inside(host: str) -> bool:
    """True when every address of a typed server name is one we never contact."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False  # not found: the connection itself reports that
    return all(netguard.address_blocked(str(info[4][0])) for info in infos)


async def _config_from_resolved(answer: dict, username: str) -> MailAccountConfig:
    provider = str(answer.get("provider") or "generic_imap")
    imap_user = str(answer.get("imap_user") or "").strip()
    imap_pass = str(answer.get("imap_pass") or "")
    if not imap_user or not imap_pass:
        raise MailboxNotLinked()

    use_global = bool(answer.get("use_global_settings"))
    settings = await _identity_settings() if use_global else {}

    host = str(answer.get("imap_host") or "").strip()
    if not host and use_global:
        # legacy mailcow host resolution
        resolved = await _identity_resolve(username)
        host = (settings.get("mail_imap_host") or "").strip()
        if not host:
            host = _hostname(resolved.get("mailcow_url")) or _hostname(settings.get("mail_url"))
    if not host:
        if use_global:
            raise SettingsIncomplete(
                "mail_imap_host",
                "The mail server's address is not configured. Set mail_imap_host in Identity settings (or MAIL_IMAP_HOST in .env).",
            )
        raise SettingsIncomplete("imap_host", "The external mail account is missing an IMAP host. Edit the account configuration.")

    if use_global:
        port = _required_int(settings, "mail_imap_port")
        tls = _required_tls(settings, "mail_imap_tls")
    else:
        port = int(answer.get("imap_port") or 993)
        # Accounts saved with "TLS" on a STARTTLS port could never connect.
        tls = bool(answer.get("imap_tls", True)) and port not in _UPGRADE_PORTS

    if not use_global:
        # A person typed these names: they may not point at the platform itself.
        for name in {host, str(answer.get("smtp_host") or "").strip()} - {""}:
            if await asyncio.to_thread(_points_inside, name):
                raise SettingsIncomplete("imap_host", "This mail account points to an address that cannot be used. Edit the account.")
    imap = ImapConfig(host=host, port=port, tls=tls, user=imap_user, password=imap_pass)

    smtp: SmtpConfig | None = None
    if use_global:
        smtp_host = (settings.get("mail_smtp_host") or "").strip()
        smtp_port_raw = (settings.get("mail_smtp_port") or "").strip()
        if smtp_host and smtp_port_raw:
            try:
                smtp_port_value = int(smtp_port_raw)
            except ValueError as err:
                raise SettingsIncomplete(
                    "mail_smtp_port",
                    "The mail setting mail_smtp_port is not a port number. Set MAIL_SMTP_PORT to the server's port.",
                ) from err
            smtp = SmtpConfig(
                host=smtp_host,
                port=smtp_port_value,
                tls=_required_tls(settings, "mail_smtp_tls"),
                user=imap_user,
                password=imap_pass,
            )
    else:
        smtp_host = str(answer.get("smtp_host") or "").strip()
        smtp_port = int(answer.get("smtp_port") or 0)
        if smtp_host and smtp_port:
            smtp_user = str(answer.get("smtp_user") or "").strip() or imap_user
            smtp_pass = str(answer.get("smtp_pass") or "") or imap_pass
            smtp = SmtpConfig(
                host=smtp_host,
                port=smtp_port,
                tls=bool(answer.get("smtp_tls", False)) and smtp_port not in _UPGRADE_PORTS,
                user=smtp_user,
                password=smtp_pass,
            )

    from_address = str(answer.get("from_address") or imap_user).strip() or imap_user
    return MailAccountConfig(
        username=username,
        address=from_address,
        provider=provider,
        imap=imap,
        smtp=smtp,
        account_id=str(answer.get("id") or "primary"),
    )


async def _load_legacy_primary(username: str) -> MailAccountConfig:
    """Legacy path: resolve primary MailCow account from /api/resolve + global settings."""
    resolved = await _identity_resolve(username)
    mail_user = (resolved.get("mail_user") or "").strip()
    mail_pass = resolved.get("mail_pass") or ""
    if not mail_user or not mail_pass:
        raise MailboxNotLinked()

    settings = await _identity_settings()
    host = (settings.get("mail_imap_host") or "").strip()
    if not host:
        host = _hostname(resolved.get("mailcow_url")) or _hostname(settings.get("mail_url"))
    if not host:
        raise SettingsIncomplete(
            "mail_imap_host",
            "The mail server's address is not configured. Set mail_imap_host in Identity settings (or MAIL_IMAP_HOST in .env).",
        )
    imap = ImapConfig(
        host=host,
        port=_required_int(settings, "mail_imap_port"),
        tls=_required_tls(settings, "mail_imap_tls"),
        user=mail_user,
        password=mail_pass,
    )

    smtp: SmtpConfig | None = None
    smtp_host = (settings.get("mail_smtp_host") or "").strip()
    smtp_port = (settings.get("mail_smtp_port") or "").strip()
    if smtp_host and smtp_port:
        try:
            smtp_port_value = int(smtp_port)
        except ValueError as err:
            raise SettingsIncomplete(
                "mail_smtp_port",
                "The mail setting mail_smtp_port is not a port number. Set MAIL_SMTP_PORT to the server's port.",
            ) from err
        smtp = SmtpConfig(
            host=smtp_host,
            port=smtp_port_value,
            tls=_required_tls(settings, "mail_smtp_tls"),
            user=mail_user,
            password=mail_pass,
        )
    return MailAccountConfig(
        username=username,
        address=mail_user,
        provider="mailcow",
        imap=imap,
        smtp=smtp,
        account_id="primary",
    )


def build_adapter(config: MailAccountConfig) -> MailCowImapAdapter:
    """Build the provider adapter for a resolved account."""
    return MailCowImapAdapter(config.imap)
