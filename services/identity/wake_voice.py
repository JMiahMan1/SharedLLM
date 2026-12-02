"""Settings > Voice > Help Jarvis hear me: whether a person's voice turns are kept.

The audio itself is never kept here. This module owns only the per-person
switch and its parent gating; the gateway owns the clips on its own volume
(``services/gateway/wake_voice.py``). Off by default. A grown member sets
their own; a minor's parents set theirs, the same people who manage their
screen time and nearby settings. A child reads the switch but cannot change it.

Why the gateway keeps the clips: it already handles voice audio
(``/api/voice/listen``, ``/api/stt/transcribe``), it has the household data
volume (``./data``), and it is where the admin/parent routes and the
account-deletion fan-out live. Nothing here is ever sent to an online model,
indexed for RAG, logged, or put in a feed.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlmodel import Session, select

from services.identity import roles
from services.identity.models import User, UserWakeVoiceSetting

#: The one switch. Present for symmetry with the other settings modules.
PARTS = ("enabled",)
DEFAULTS = {"enabled": False}


def is_minor(user: User) -> bool:
    return (user.family_role or "other") in roles.MINOR_FAMILY_ROLES


def stored(session: Session, username: str) -> dict[str, bool]:
    row = session.get(UserWakeVoiceSetting, username)
    try:
        data = json.loads(row.data) if row and row.data else {}
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"enabled": data.get("enabled") is True}


def clean(body: object) -> dict[str, bool]:
    """``{"enabled": bool}`` only; anything else is a 422."""
    changes = body.get("settings") if isinstance(body, dict) and isinstance(body.get("settings"), dict) else body
    if not isinstance(changes, dict):
        raise HTTPException(status_code=422, detail="settings must be an object")
    out: dict[str, bool] = {}
    for key, value in changes.items():
        if key not in PARTS:
            raise HTTPException(status_code=422, detail=f"Unknown setting: {key}")
        if not isinstance(value, bool):
            raise HTTPException(status_code=422, detail=f"{key} must be true or false")
        out[key] = value
    return out


def save(session: Session, username: str, changes: dict[str, bool], by: str) -> None:
    data = stored(session, username)
    data.update(changes)
    row = session.get(UserWakeVoiceSetting, username) or UserWakeVoiceSetting(username=username)
    row.data = json.dumps(data, sort_keys=True)
    row.updated_by = by
    row.updated_at = datetime.now(UTC).isoformat()
    session.add(row)
    session.commit()


def view(session: Session, subject: User, caller: User, may_manage: Callable[[User, User], bool]) -> dict:
    minor = is_minor(subject)
    return {
        "username": subject.username,
        "settings": stored(session, subject.username),
        "chosen": session.get(UserWakeVoiceSetting, subject.username) is not None,
        "managed_by_parent": minor,
        "can_change": (caller.username == subject.username and not minor)
        or (minor and caller.username != subject.username and may_manage(caller, subject)),
    }


def forget_user(session: Session, username: str) -> None:
    for row in session.exec(select(UserWakeVoiceSetting).where(UserWakeVoiceSetting.username == username)).all():
        session.delete(row)
    session.commit()


def build_router(
    get_session: Callable,
    require_api_key: Callable,
    require_internal: Callable,
    may_manage: Callable[[User, User], bool],
) -> APIRouter:
    router = APIRouter()

    def _subject(session: Session, username: str) -> User:
        name = (username or "").strip().lower()
        user = session.exec(select(User).where(User.username == name)).first()
        if user is None:
            raise HTTPException(status_code=404, detail="No such member")
        return user

    def _may_read(caller: User, subject: User) -> bool:
        return caller.username == subject.username or (is_minor(subject) and may_manage(caller, subject))

    @router.get("/api/users/me/wake-voice")
    def get_mine(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
        """The caller's own opt-in (read-only for a minor)."""
        return view(session, user, user, may_manage)

    @router.put("/api/users/me/wake-voice")
    def put_mine(
        body: dict = Body(...),
        session: Session = Depends(get_session),
        user: User = Depends(require_api_key),
    ):
        """Turn the caller's own opt-in on or off; a minor's parents set theirs."""
        changes = clean(body)
        if is_minor(user):
            raise HTTPException(status_code=403, detail="A parent manages this for a child")
        save(session, user.username, changes, user.username)
        return view(session, user, user, may_manage)

    @router.get("/api/users/{username}/wake-voice")
    def get_member(
        username: str,
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ):
        """A member's opt-in: their own, or a minor's for that minor's parents."""
        subject = _subject(session, username)
        if not _may_read(caller, subject):
            raise HTTPException(status_code=403, detail="Only this member or their parents can see this")
        return view(session, subject, caller, may_manage)

    @router.put("/api/users/{username}/wake-voice")
    def put_member(
        username: str,
        body: dict = Body(...),
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ):
        """A grown member sets their own; a minor's parents set the minor's."""
        subject = _subject(session, username)
        changes = clean(body)
        if is_minor(subject):
            if caller.username == subject.username or not may_manage(caller, subject):
                raise HTTPException(status_code=403, detail="Only this child's parents can change this")
        elif caller.username != subject.username:
            raise HTTPException(status_code=403, detail="Grown members set this themselves")
        save(session, subject.username, changes, caller.username)
        return view(session, subject, caller, may_manage)

    @router.get("/api/internal/wake-voice/{username}")
    def internal_get(
        username: str,
        session: Session = Depends(get_session),
        _: None = Depends(require_internal),
    ):
        """For the gateway and the hub: is this person's opt-in on, and are they a minor?"""
        subject = _subject(session, username)
        return {
            "username": subject.username,
            "enabled": stored(session, subject.username)["enabled"],
            "is_minor": is_minor(subject),
        }

    return router
