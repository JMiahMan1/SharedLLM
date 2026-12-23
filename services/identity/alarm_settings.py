# services/identity/alarm_settings.py
"""Settings > Alarms: a person's default snooze duration and default wake music.

Every alarm surface asks the same question when someone snoozes: *how long?* The
answer lives here, once, so the phone notice button, the kiosk, the voice path and
the continuous rich-alarm loop all snooze for the same time. The constants and the
validation are shared with Execution (``services/common/alarm.py``); this module
only stores the person's choice.

The stored shape is ``{"default_snooze_minutes": int, "music": {playlist|artist|query}}``.
``music`` is the default wake source a ``music`` alarm-content item plays when the
alarm names no playlist/artist/query of its own.

Routes (``build_router``):

*   ``GET/PUT /api/alarm/settings`` - the caller's own settings.
*   ``GET /api/internal/alarm/settings?username=`` - service-to-service read for
    Execution when it rings an alarm (header ``X-Internal-Secret``).

A minor's parents may read and set theirs too (the same "may manage this minor"
check the other Settings routes use); a grown member sets their own.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session, select

from services.common.alarm import (
    SNOOZE_DEFAULT_MINUTES,
    SNOOZE_MAX_MINUTES,
    SNOOZE_MIN_MINUTES,
    validate_snooze_minutes,
)
from services.identity import roles
from services.identity.models import User, UserAlarmSetting

#: The Music Assistant query keys a default wake source may name.
MUSIC_KEYS = ("playlist", "artist", "query")
#: Longest accepted music/playlist/artist/query name (a search string, not a URI).
MAX_MUSIC_VALUE_LEN = 200


def is_minor(user: User) -> bool:
    return (user.family_role or "other") in roles.MINOR_FAMILY_ROLES


def defaults() -> dict:
    """What a person has before choosing anything."""
    return {"default_snooze_minutes": SNOOZE_DEFAULT_MINUTES, "music": {}}


def stored(session: Session, username: str) -> dict:
    """The person's settings, with the product defaults filled in."""
    row = session.get(UserAlarmSetting, username)
    try:
        data = json.loads(row.data) if row and row.data else {}
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    out = defaults()
    try:
        out["default_snooze_minutes"] = validate_snooze_minutes(
            data.get("default_snooze_minutes", SNOOZE_DEFAULT_MINUTES)
        )
    except ValueError:
        out["default_snooze_minutes"] = SNOOZE_DEFAULT_MINUTES
    music = data.get("music")
    if isinstance(music, dict):
        out["music"] = {
            key: str(music[key]).strip()[:MAX_MUSIC_VALUE_LEN]
            for key in MUSIC_KEYS
            if isinstance(music.get(key), str) and str(music[key]).strip()
        }
    return out


def clean(body: object) -> dict:
    """``{default_snooze_minutes?, music?}`` for known keys only; anything else is a 422."""
    changes = body.get("settings") if isinstance(body, dict) and isinstance(body.get("settings"), dict) else body
    if not isinstance(changes, dict):
        raise HTTPException(status_code=422, detail="settings must be an object")
    out: dict = {}
    unknown = set(changes) - {"default_snooze_minutes", "music"}
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown setting: {sorted(unknown)[0]}")
    if "default_snooze_minutes" in changes:
        try:
            out["default_snooze_minutes"] = validate_snooze_minutes(changes["default_snooze_minutes"])
        except ValueError as e:
            raise HTTPException(
                status_code=422,
                detail=f"default_snooze_minutes must be from {SNOOZE_MIN_MINUTES} to {SNOOZE_MAX_MINUTES}: {e}",
            ) from None
    if "music" in changes:
        music = changes["music"]
        if music is None:
            out["music"] = {}
        elif not isinstance(music, dict):
            raise HTTPException(status_code=422, detail="music must be an object naming playlist, artist or query")
        else:
            bad = set(music) - set(MUSIC_KEYS)
            if bad:
                raise HTTPException(status_code=422, detail=f"Unknown music key: {sorted(bad)[0]}")
            cleaned: dict = {}
            for key in MUSIC_KEYS:
                value = music.get(key)
                if value is None:
                    continue
                if not isinstance(value, str):
                    raise HTTPException(status_code=422, detail=f"music.{key} must be text")
                if len(value.strip()) > MAX_MUSIC_VALUE_LEN:
                    raise HTTPException(
                        status_code=422, detail=f"music.{key} is too long (max {MAX_MUSIC_VALUE_LEN} characters)"
                    )
                if value.strip():
                    cleaned[key] = value.strip()
            out["music"] = cleaned
    return out


def save(session: Session, username: str, changes: dict, by: str) -> None:
    from datetime import UTC, datetime

    data = stored(session, username)
    data.update(changes)
    row = session.get(UserAlarmSetting, username) or UserAlarmSetting(username=username)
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
        "bounds": {"min_minutes": SNOOZE_MIN_MINUTES, "max_minutes": SNOOZE_MAX_MINUTES},
        "managed_by_parent": minor,
        "can_change": (caller.username == subject.username and not minor)
        or (minor and caller.username != subject.username and may_manage(caller, subject)),
    }


def forget_user(session: Session, username: str) -> None:
    """Account deletion: drop the person's alarm settings with the rest of their rows."""
    for row in session.exec(select(UserAlarmSetting).where(UserAlarmSetting.username == username)).all():
        session.delete(row)
    session.commit()


def build_router(
    get_session: Callable,
    require_api_key: Callable,
    require_internal: Callable,
    may_manage: Callable[[User, User], bool],
) -> APIRouter:
    router = APIRouter()

    def _subject(session: Session, username: str, caller: User) -> User:
        """The member in the address; ``me`` is the caller, as on the other member routes."""
        name = (username or "").strip().lower()
        if name == "me":
            name = caller.username
        user = session.exec(select(User).where(User.username == name)).first()
        if user is None:
            raise HTTPException(status_code=404, detail="No such member")
        return user

    @router.get("/api/alarm/settings")
    def get_mine(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
        """The caller's own alarm settings (default snooze, default wake music)."""
        return view(session, user, user, may_manage)

    @router.put("/api/alarm/settings")
    def put_mine(
        body: dict = Body(...),
        session: Session = Depends(get_session),
        user: User = Depends(require_api_key),
    ):
        """Change the caller's own alarm settings; a minor's parents set theirs."""
        changes = clean(body)
        if is_minor(user):
            raise HTTPException(status_code=403, detail="A parent manages these on a child's account")
        save(session, user.username, changes, user.username)
        return view(session, user, user, may_manage)

    @router.get("/api/users/{username}/alarm-settings")
    def get_member(
        username: str,
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ):
        """A member's alarm settings: their own, or a minor's for that minor's parents."""
        subject = _subject(session, username, caller)
        if not (caller.username == subject.username or (is_minor(subject) and may_manage(caller, subject))):
            raise HTTPException(status_code=403, detail="Only this member or their parents can see this")
        return view(session, subject, caller, may_manage)

    @router.put("/api/users/{username}/alarm-settings")
    def put_member(
        username: str,
        body: dict = Body(...),
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ):
        """A grown member sets their own; a minor's parents set theirs."""
        subject = _subject(session, username, caller)
        changes = clean(body)
        if is_minor(subject):
            if caller.username == subject.username or not may_manage(caller, subject):
                raise HTTPException(status_code=403, detail="Only this child's parents can change these")
        elif caller.username != subject.username:
            raise HTTPException(status_code=403, detail="Grown members set these themselves")
        save(session, subject.username, changes, caller.username)
        return view(session, subject, caller, may_manage)

    @router.get("/api/internal/alarm/settings")
    def internal_get(
        username: str = Query(..., description="whose alarm settings to read"),
        session: Session = Depends(get_session),
        _internal: None = Depends(require_internal),
    ):
        """Service-to-service read: Execution ringing an alarm needs the snooze length.

        Returns the defaults (never a 404) so a person who never opened Settings
        still snoozes, and the caller logs which source it used.
        """
        user = session.exec(select(User).where(User.username == (username or "").strip().lower())).first()
        if user is None:
            return {"username": username, "settings": defaults(), "known_user": False}
        return {"username": user.username, "settings": stored(session, user.username), "known_user": True}

    return router


class AlarmSettingsBody(BaseModel):
    """Documented shape of a PUT body (the routes take a plain dict for the 422 messages)."""

    default_snooze_minutes: int | None = None
    music: dict | None = None
