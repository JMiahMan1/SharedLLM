"""Assistant persona/character mode management.

Each person can select an assistant persona from the built-in Biblical character
presets (same IDs as avatarPresets.ts). A grown member sets their own; a
minor's (child/teen) parents set theirs, following the same parent-management
pattern as screen time, wake voice, and nearby settings.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlmodel import Session, select

from services.identity import roles
from services.identity.models import User

# Valid avatar/persona IDs from avatarPresets.ts (must match frontend)
_AVATAR_PRESET_IDS = {
    "balaams-donkey", "jonahs-whale", "noahs-ark", "daniels-lion",
    "davids-slingshot", "goliath", "zacchaeus", "burning-bush",
    "samsons-hair", "josephs-coat", "loaves-fishes", "peters-rooster",
    "lost-sheep", "frog-plague", "locusts", "jericho", "jacobs-ladder",
    "elijahs-chariot", "manna", "mustard-seed", "red-sea",
    "star-bethlehem", "water-wine", "walking-water", "gideons-fleece",
    "ravens-delivery",
}
_AVATAR_PRESET = re.compile(r"^[a-z0-9-]{1,40}$")


def is_minor(user: User) -> bool:
    return (user.family_role or "other") in roles.MINOR_FAMILY_ROLES


def _subject(session: Session, username: str) -> User:
    name = (username or "").strip().lower()
    user = session.exec(select(User).where(User.username == name)).first()
    if user is None:
        raise HTTPException(status_code=404, detail="No such member")
    return user


def _may_manage_persona(viewer: User | None, subject: User | None) -> bool:
    """Parents of minors may manage their persona (same rule as screen time)."""
    return (
        subject is not None
        and (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES
        and _may_view_raw_data(viewer, subject)
    )


def _may_manage_reading_level(viewer: User | None, subject: User | None) -> bool:
    """Parents of minors may manage their reading level (same rule as screen time)."""
    return (
        subject is not None
        and (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES
        and _may_view_raw_data(viewer, subject)
    )


def _may_view_raw_data(viewer: User | None, subject: User | None) -> bool:
    """Whether viewer may see subject's raw data (mother/father of subject, or admin)."""
    if viewer is None or subject is None:
        return False
    if viewer.is_admin:
        return True
    if subject.mother_username and viewer.username == subject.mother_username:
        return True
    return bool(viewer.family_role == "father" and (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES)


def _may_read(caller: User, subject: User) -> bool:
    return caller.username == subject.username or (is_minor(subject) and _may_manage_persona(caller, subject))


def build_router(
    get_session,
    require_api_key,
    require_internal,
    _audit,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/users/me/persona")
    def get_mine(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
        """The caller's own persona (read-only for a minor)."""
        return {
            "username": user.username,
            "persona": user.persona,
            "managed_by_parent": is_minor(user),
            "can_change": not is_minor(user) or _may_manage_persona(user, user),
        }

    @router.get("/api/users/{username}/persona")
    def get_member(
        username: str,
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ):
        """A member's persona: their own, or a minor's for that minor's parents."""
        subject = _subject(session, username)
        if not _may_read(caller, subject):
            raise HTTPException(status_code=403, detail="Only this member or their parents can see this")
        return {
            "username": subject.username,
            "persona": subject.persona,
            "managed_by_parent": is_minor(subject),
            "can_change": (caller.username == subject.username and not is_minor(subject))
            or (is_minor(subject) and _may_manage_persona(caller, subject)),
        }

    @router.put("/api/users/me/persona")
    def put_mine(
        body: dict = Body(...),
        session: Session = Depends(get_session),
        user: User = Depends(require_api_key),
    ):
        """The caller sets their own persona; a minor cannot set their own."""
        if is_minor(user):
            raise HTTPException(status_code=403, detail="A parent manages this for a child")
        persona = body.get("persona")
        if persona is None:
            raise HTTPException(status_code=422, detail="persona is required")
        if persona and persona not in _AVATAR_PRESET_IDS:
            raise HTTPException(status_code=422, detail="Unknown persona.")
        user.persona = persona if persona else None
        session.add(user)
        session.commit()
        session.refresh(user)
        _audit(None, session, "user.persona", user.username, actor=user, note=f"persona {persona or 'default'}")
        return {
            "username": user.username,
            "persona": user.persona,
            "managed_by_parent": is_minor(user),
            "can_change": not is_minor(user),
        }

    @router.put("/api/users/{username}/persona")
    def put_member(
        username: str,
        body: dict = Body(...),
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ):
        """A grown member sets their own; a minor's parents set the minor's."""
        subject = _subject(session, username)
        persona = body.get("persona")
        if persona is None:
            raise HTTPException(status_code=422, detail="persona is required")
        if persona and persona not in _AVATAR_PRESET_IDS:
            raise HTTPException(status_code=422, detail="Unknown persona.")

        if is_minor(subject):
            if caller.username == subject.username or not _may_manage_persona(caller, subject):
                raise HTTPException(status_code=403, detail="Only this child's parents can change this")
        elif caller.username != subject.username:
            raise HTTPException(status_code=403, detail="Grown members set this themselves")

        subject.persona = persona if persona else None
        session.add(subject)
        session.commit()
        session.refresh(subject)
        _audit(None, session, "user.persona", subject.username, actor=caller, note=f"persona {persona or 'default'}")
        return {
            "username": subject.username,
            "persona": subject.persona,
            "managed_by_parent": is_minor(subject),
            "can_change": (caller.username == subject.username and not is_minor(subject))
            or (is_minor(subject) and _may_manage_persona(caller, subject)),
        }

    @router.get("/api/internal/persona/{username}")
    def internal_get(
        username: str,
        session: Session = Depends(get_session),
        _: None = Depends(require_internal),
    ):
        """For the gateway: the person's selected persona (or None)."""
        subject = _subject(session, username)
        return {
            "username": subject.username,
            "persona": subject.persona,
            "is_minor": is_minor(subject),
        }

    # ------------------------------------------------------------------ reading level


    def _is_minor(user: User) -> bool:
        return (user.family_role or "other") in roles.MINOR_FAMILY_ROLES


    @router.get("/api/users/me/reading-level")
    def get_mine_reading_level(session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, str]:
        """The caller's own reading level."""
        return {"username": user.username, "reading_level": user.reading_level}


    @router.get("/api/users/{username}/reading-level")
    def get_member_reading_level(
        username: str,
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ) -> dict[str, str]:
        """A member's reading level: their own, or a minor's for that minor's parents."""
        subject = _subject(session, username)
        if not _may_read(caller, subject):
            raise HTTPException(status_code=403, detail="Only this member or their parents can see this")
        return {"username": subject.username, "reading_level": subject.reading_level}


    @router.put("/api/users/me/reading-level")
    def put_mine_reading_level(
        body: dict = Body(...),
        session: Session = Depends(get_session),
        user: User = Depends(require_api_key),
    ) -> dict[str, str]:
        """The caller sets their own reading level; a minor cannot set their own."""
        if _is_minor(user):
            raise HTTPException(status_code=403, detail="A parent manages this for a child")
        reading_level = body.get("reading_level")
        if reading_level and reading_level not in ("child", "teen", "adult"):
            raise HTTPException(status_code=422, detail="Unknown reading level.")
        user.reading_level = reading_level if reading_level else "adult"
        session.add(user)
        session.commit()
        session.refresh(user)
        _audit(None, session, "user.reading_level", user.username, actor=user, note=f"reading_level {user.reading_level}")
        return {"username": user.username, "reading_level": user.reading_level}


    @router.put("/api/users/{username}/reading-level")
    def put_member_reading_level(
        username: str,
        body: dict = Body(...),
        session: Session = Depends(get_session),
        caller: User = Depends(require_api_key),
    ) -> dict[str, str]:
        """A grown member sets their own; a minor's parents set the minor's reading level."""
        subject = _subject(session, username)
        if _is_minor(subject):
            if not _may_manage_reading_level(caller, subject):
                raise HTTPException(status_code=403, detail="Only this child's parents can change this reading level")
        elif caller.username != subject.username:
            raise HTTPException(status_code=403, detail="Grown members set this themselves")

        reading_level = body.get("reading_level")
        if reading_level and reading_level not in ("child", "teen", "adult"):
            raise HTTPException(status_code=422, detail="Unknown reading level.")
        subject.reading_level = reading_level if reading_level else "adult"
        session.add(subject)
        session.commit()
        session.refresh(subject)
        _audit(None, session, "user.reading_level", subject.username, actor=caller, note=f"reading_level {subject.reading_level}")
        return {"username": subject.username, "reading_level": subject.reading_level}


    @router.get("/api/internal/reading-level/{username}")
    def internal_reading_level(
        username: str,
        session: Session = Depends(get_session),
        _: None = Depends(require_internal),
    ):
        """For the gateway: the person's selected reading level (or default)."""
        subject = _subject(session, username)
        return {
            "username": subject.username,
            "reading_level": subject.reading_level,
            "is_minor": _is_minor(subject),
        }

    @router.get("/api/internal/persona/{username}")
    def internal_persona(
        username: str,
        session: Session = Depends(get_session),
        _: None = Depends(require_internal),
    ):
        """For the gateway: the person's selected persona (or None)."""
        subject = _subject(session, username)
        return {
            "username": subject.username,
            "persona": subject.persona,
            "is_minor": _is_minor(subject),
        }

    return router
