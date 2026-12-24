"""The household account: who acts when nobody was recognised (a voice satellite, a kiosk).

A real row under Admin > Users & Devices, seeded at start, with a role of its own ("Household").
It holds copies of the default user's *shared* logins and nothing else: no admin rights, no
password or key to sign in with, no source code, mail server or router logins. What it may do
with the shared logins is limited in by its role (``services/common/task_permissions.py``): look things up,
play, switch and add, but never delete or change the system.

The copies are made once and then follow the default user: a login changed there changes here too,
unless an admin gave the household a different one, or took it away, which then stays.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy import event, inspect
from sqlmodel import Session, select

from services.common.task_permissions import HOUSEHOLD
from services.identity.crypto import decrypt
from services.identity.models import Role, User, UserRole
from services.identity.roles import AUTO_MEMBER_BUILTINS, HOUSEHOLD_PERMISSIONS

log = logging.getLogger("identity.household")

#: What is shared with whoever is at home. Everything else of the default user stays with them.
SHARED_COLUMNS = (
    "nextcloud_url", "nextcloud_user", "nextcloud_pass_enc",
    "ha_url", "ha_token_enc",
    "audiobookshelf_url", "audiobookshelf_user", "audiobookshelf_pass_enc", "audiobookshelf_api_key_enc",
    "mass_url", "mass_token_enc", "mass_user_id",
    "skylight_url", "skylight_email", "skylight_pass_enc",
)


def is_household(user: Any) -> bool:
    return str(getattr(user, "username", "") or "").lower() == HOUSEHOLD


def account(session: Session) -> User | None:
    return session.exec(select(User).where(User.username == HOUSEHOLD)).first()


def _same(column: str, one: Any, other: Any) -> bool:
    if one == other or not (one or other):
        return True
    if not (one and other and column.endswith("_enc")):
        return False
    try:  # the same secret, encrypted at another moment
        return decrypt(one) == decrypt(other)
    except Exception:
        return False


def ensure(session: Session, default_user: User | None) -> User:
    """The account; made with copies of the default user's shared logins when it is missing."""
    user = account(session)
    if user is None:
        user = User(username=HOUSEHOLD, display_name="Household", is_admin=False, family_role="other")
        session.add(user)
        session.flush()
        copied = []
        for column in SHARED_COLUMNS if default_user is not None else ():
            if getattr(default_user, column):
                setattr(user, column, getattr(default_user, column))
                copied.append(column.removesuffix("_enc"))
        log.info("the household account was made, with the shared %s", ", ".join(copied) or "logins still to come")
    # Whatever happened to the row: it never signs in and never administers.
    user.is_admin = user.is_system_default = False
    user.password_hash = user.api_key = user.api_key_enc = user.api_key_hash = None
    role = session.exec(select(Role).where(Role.builtin == HOUSEHOLD)).first()
    if role is not None:
        everyones = {r.id for r in session.exec(select(Role).where(Role.builtin.in_(AUTO_MEMBER_BUILTINS))).all()}  # type: ignore[union-attr]
        for held in session.exec(select(UserRole).where(UserRole.user_id == user.id)).all():
            if held.role_id != role.id and held.role_id not in everyones:
                session.delete(held)
        if session.exec(select(UserRole).where(UserRole.user_id == user.id, UserRole.role_id == role.id)).first() is None:
            session.add(UserRole(user_id=user.id, role_id=role.id))
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@event.listens_for(Session, "before_flush")
def _follow_the_default_user(session: Session, _context: Any, _instances: Any) -> None:
    """A shared login that changes on the default user changes in the household's copy as well."""
    for user in list(session.dirty):
        if not isinstance(user, User) or not (user.is_system_default or user.username == "default"):
            continue
        changed = [c for c in SHARED_COLUMNS if inspect(user).attrs[c].history.has_changes()]
        if not changed:
            continue
        with session.no_autoflush:
            copy = account(session)
            # What was saved until now: the object itself no longer knows once it was committed before.
            table = User.__table__  # type: ignore[attr-defined]
            before = session.connection().execute(
                table.select().with_only_columns(*(table.c[c] for c in changed)).where(table.c.id == user.id)).first()
        if copy is None or before is None:
            continue
        for column, old in zip(changed, before, strict=True):
            if _same(column, getattr(copy, column), old):
                setattr(copy, column, getattr(user, column))


def refuse_sign_in(user: Any) -> None:
    if is_household(user):
        raise HTTPException(status_code=403, detail="The household account cannot be signed in to")


def refuse_changes(user: Any, update: dict[str, Any]) -> None:
    """Logins and the display name may be edited; what would make it a person or an admin may not."""
    if not is_household(user):
        return
    allowed = {c.removesuffix("_enc") for c in SHARED_COLUMNS} | {"display_name", "full_name", "username", "avatar", "clear_fields"}
    refused = sorted(k for k, v in update.items()
                     if k not in allowed and v not in (None, "", False, [], "other", "family"))
    if refused:
        raise HTTPException(status_code=422, detail=(
            f"The household account cannot have {', '.join(refused)}: it only holds the shared logins"))


def refuse_role(builtin: str | None, permissions: list[str]) -> None:
    """The household's role can be made smaller, never larger than what is safe for anyone at home."""
    if builtin != HOUSEHOLD:
        return
    refused = sorted(set(permissions) - set(HOUSEHOLD_PERMISSIONS))
    if refused:
        raise HTTPException(status_code=422, detail=(
            "The Household role cannot have " + ", ".join(refused) + ": anyone at home could use it"))
