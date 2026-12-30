"""The household's MailCow connection, and mailboxes linked through it.

One connection for the whole household, saved by an admin or a parent. Its
secret (API key or admin password) is encrypted in the settings table, masked
like every other secret there, and given in the clear only to the mail service
over the internal route. The admin secret never opens a mailbox: a person links
one with that mailbox's own password, checked by the mail service first.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from services.identity.crypto import decrypt, encrypt
from services.identity.models import GlobalSetting, User, UserMailAccount

URL_KEY = "mailcow_url"
AUTH_KEY = "mailcow_auth"
USER_KEY = "mailcow_admin_user"
SECRET_KEY = "mailcow_secret_enc"
CERT_KEY = "mailcow_own_certificate"
IMPORT_KEY = "mailcow_allow_import"
CREATE_KEY = "mailcow_allow_create"
IMPORT_USER_PREFIX = "mailcow_import_allow_user_"
CREATE_USER_PREFIX = "mailcow_create_allow_user_"
IMPORT_ROLE_PREFIX = "mailcow_import_allow_role_"
CREATE_ROLE_PREFIX = "mailcow_create_allow_role_"
KEYS = (URL_KEY, AUTH_KEY, USER_KEY, SECRET_KEY, CERT_KEY, IMPORT_KEY, CREATE_KEY)
PARENT_ROLES = frozenset({"father", "mother"})


class MailcowConnectionWrite(BaseModel):
    """What the admin page saves. A blank secret keeps the one that is stored."""

    url: str = Field(max_length=300)
    auth: str = Field(default="key", pattern="^(key|password)$")
    admin_user: str = Field(default="", max_length=200)
    secret: str = Field(default="", max_length=500)
    own_certificate: bool = False
    import_allow: bool = False
    create_allow: bool = False


class LinkedMailboxWrite(BaseModel):
    """A mailbox whose password the mail service has just proved."""

    label: str = Field(default="", max_length=200)
    from_address: str = Field(max_length=254)
    imap_host: str = Field(max_length=253)
    imap_port: int
    imap_tls: bool
    imap_user: str = Field(max_length=254)
    imap_pass: str = Field(max_length=500)
    smtp_host: str = Field(max_length=253)
    smtp_port: int
    smtp_tls: bool
    dav_url: str = Field(default="", max_length=500)


def _read(session: Session) -> dict[str, str]:
    rows = session.exec(select(GlobalSetting).where(GlobalSetting.key.in_(KEYS))).all()  # type: ignore[attr-defined]
    return {row.key: row.value or "" for row in rows}


def _read_all(session: Session) -> dict[str, str]:
    """Read all GlobalSetting rows, including per-user and per-role keys."""
    rows = session.exec(select(GlobalSetting)).all()  # type: ignore[attr-defined]
    return {row.key: row.value or "" for row in rows}


def _may_import(user: User, session: Session) -> bool:
    """Check if this user may import a mailbox from MailCow.
    
    Checks in order: per-user setting, per-role setting, then global setting.
    """
    all_values = _read_all(session)
    user_key = IMPORT_USER_PREFIX + user.username
    role = getattr(user, "family_role", "") or ""
    role_key = IMPORT_ROLE_PREFIX + role if role else ""
    
    if user_key in all_values:
        return all_values[user_key] == "true"
    if role_key and role_key in all_values:
        return all_values[role_key] == "true"
    return all_values.get(IMPORT_KEY) == "true"


def _may_create(user: User, session: Session) -> bool:
    """Check if this user may create a new mailbox in MailCow.
    
    Checks in order: per-user setting, per-role setting, then global setting.
    """
    all_values = _read_all(session)
    user_key = CREATE_USER_PREFIX + user.username
    role = getattr(user, "family_role", "") or ""
    role_key = CREATE_ROLE_PREFIX + role if role else ""
    
    if user_key in all_values:
        return all_values[user_key] == "true"
    if role_key and role_key in all_values:
        return all_values[role_key] == "true"
    return all_values.get(CREATE_KEY) == "true"


def _same_server(one: str, other: str) -> bool:
    def place(url: str) -> tuple[str, int]:
        parts = urlsplit(url)
        return (parts.hostname or "").lower(), parts.port or 443

    return bool(one and other) and place(one) == place(other)


def stored_connection(session: Session) -> dict[str, Any] | None:
    """The saved connection with its secret in the clear, or None."""
    values = _read(session)
    if not values.get(URL_KEY) or not values.get(SECRET_KEY):
        return None
    return {
        "url": values[URL_KEY],
        "auth": values.get(AUTH_KEY) or "key",
        "admin_user": values.get(USER_KEY, ""),
        "secret": decrypt(values[SECRET_KEY]),
        "own_certificate": values.get(CERT_KEY) == "true",
    }


def _public(session: Session) -> dict[str, Any]:
    """What a browser may see: everything but the secret."""
    values = _read(session)
    return {
        "configured": bool(values.get(URL_KEY) and values.get(SECRET_KEY)),
        "url": values.get(URL_KEY, ""),
        "auth": values.get(AUTH_KEY) or "key",
        "admin_user": values.get(USER_KEY, ""),
        "own_certificate": values.get(CERT_KEY) == "true",
        "has_secret": bool(values.get(SECRET_KEY)),
        "import_allow": values.get(IMPORT_KEY) == "true",
        "create_allow": values.get(CREATE_KEY) == "true",
    }


def _manager(user: User) -> None:
    if (getattr(user, "account_scope", "family") or "family") != "family" or not (user.is_admin or user.family_role in PARENT_ROLES):
        raise HTTPException(status_code=403, detail="Only an admin or a parent can set up MailCow")


def build_router(
    get_session: Callable[..., Any],
    require_api_key: Callable[..., Any],
    require_internal: Callable[..., Any],
    audit: Callable[..., None],
) -> APIRouter:
    router = APIRouter()

    def person(session: Session, username: str) -> User:
        user = session.exec(select(User).where(User.username == username.lower().strip())).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        return user

    @router.get("/api/mail/mailcow/connection")
    def read_connection(session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        return _public(session)

    @router.put("/api/mail/mailcow/connection")
    def save_connection(
        body: MailcowConnectionWrite, request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)
    ) -> dict[str, Any]:
        _manager(user)
        url = body.url.strip().rstrip("/")
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise HTTPException(status_code=422, detail="The MailCow address must start with https://")
        if body.auth == "password" and not body.admin_user.strip():
            raise HTTPException(status_code=422, detail="Enter the name of the MailCow admin")
        before = _read(session)
        secret = body.secret.strip() if body.auth == "key" else body.secret
        if secret:
            sealed = encrypt(secret)
        elif before.get(SECRET_KEY) and _same_server(before.get(URL_KEY, ""), url) and before.get(AUTH_KEY, "key") == body.auth:
            sealed = before[SECRET_KEY]
        else:
            raise HTTPException(status_code=422, detail="Enter the API key or the password")
        values = {
            URL_KEY: url,
            AUTH_KEY: body.auth,
            USER_KEY: body.admin_user.strip() if body.auth == "password" else "",
            SECRET_KEY: sealed,
            CERT_KEY: "true" if body.own_certificate else "false",
            IMPORT_KEY: "true" if body.import_allow else "false",
            CREATE_KEY: "true" if body.create_allow else "false",
        }
        for key, value in values.items():
            row = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first() or GlobalSetting(key=key, value=value)
            row.value = value
            session.add(row)
        session.commit()
        audit(
            request, session, "mailcow.connection.save", "mailcow", actor=user,
            changes=[{"field": key, "change": "changed"} for key in KEYS if before.get(key, "") != values[key]],
        )
        return _public(session)

    @router.delete("/api/mail/mailcow/connection")
    def remove_connection(request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        for row in session.exec(select(GlobalSetting).where(GlobalSetting.key.in_(KEYS))).all():  # type: ignore[attr-defined]
            session.delete(row)
        session.commit()
        audit(request, session, "mailcow.connection.remove", "mailcow", actor=user, before={}, after={})
        return _public(session)

    @router.get("/internal/mail/mailcow/{username}")
    def internal_connection(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)) -> dict[str, Any]:
        """The connection, and what the mail service must know about this person."""
        user = person(session, username)
        family = (getattr(user, "account_scope", "family") or "family") == "family"
        manager = family and bool(user.is_admin or user.family_role in PARENT_ROLES)
        return {
            "connection": stored_connection(session),
            "may_link": family,
            "may_manage": manager,
            "may_import": _may_import(user, session) if family else False,
            "may_create": _may_create(user, session) if family else False,
            "mailcow_address": user.mailcow_address or "",
            "mail_user": user.mail_user or "",
        }

    @router.post("/internal/mail/mailcow/{username}/link")
    def internal_link(
        username: str, body: LinkedMailboxWrite, request: Request, session: Session = Depends(get_session), _: None = Depends(require_internal)
    ) -> dict[str, Any]:
        """Save a proved mailbox. The same mailbox again only gets the new password."""
        user = person(session, username)
        if (getattr(user, "account_scope", "family") or "family") != "family":
            raise HTTPException(status_code=403, detail="This account cannot use the household's MailCow")
        address = body.imap_user.strip().lower()
        rows = session.exec(
            select(UserMailAccount).where(UserMailAccount.username == user.username, UserMailAccount.provider == "mailcow")
        ).all()
        row = next((r for r in rows if (r.imap_user or "").lower() == address), None)
        created = row is None
        row = row or UserMailAccount(username=user.username, provider="mailcow")
        row.label = body.label.strip() or row.label or "MailCow"
        row.from_address = body.from_address.strip()
        row.imap_host, row.imap_port, row.imap_tls = body.imap_host, body.imap_port, body.imap_tls
        row.imap_user = address
        row.smtp_host, row.smtp_port, row.smtp_tls = body.smtp_host, body.smtp_port, body.smtp_tls
        row.smtp_user = address
        row.imap_pass_enc = encrypt(body.imap_pass)
        row.smtp_pass_enc = None  # the mailbox's one password serves both
        row.dav_url = body.dav_url.strip()
        session.add(row)
        session.commit()
        session.refresh(row)
        audit(
            request, session, "mail_account.create" if created else "mail_account.update", user.username, actor=user,
            before={}, after={"id": row.id, "label": row.label, "imap_host": row.imap_host},
        )
        return {"id": str(row.id), "label": row.label, "provider": "mailcow", "from_address": row.from_address, "created": created}

    return router
