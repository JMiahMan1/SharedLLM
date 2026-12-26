"""Which identity tables hold a person's rows, and which deliberately keep them.

Deleting an account used to rely on a hand-written list in ``delete_user``.
Every new table was one more thing to remember, and a forgotten one left the
deleted person's data behind (the 2026-11-17 test accounts did exactly that).
This module is the one place that knows the answer, and
``test_identity_orphan_registry`` proves it: every identity table with a
username-like column or a foreign key to ``user`` must be either in
:data:`USER_TABLES` (cleaned) or :data:`KEEP` (kept, with a reason).

"Identity table" means a SQLModel class defined under ``services.identity``.
The process-wide SQLModel metadata also holds other services' tables in a
combined test run, but those are purged by their own service's
``/internal/users/{username}/purge`` endpoint, not here.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, or_, select
from sqlmodel import Session

from services.identity.models import (
    APIKey,
    AssistantConversation,
    CapabilityGap,
    ChoreCheck,
    Device,
    DeviceAssignment,
    DeviceEvent,
    FeatureUsage,
    GuardianNote,
    GuardOfflineCode,
    GuardRequest,
    GuardUnlockRequest,
    HubDeviceAssignment,
    LinkedAccount,
    OAuthRefreshToken,
    RavenMission,
    RecommendationLanes,
    ScreenRules,
    ScreenTimeMetric,
    ScreenTimeRequest,
    UnifiedPushRegistration,
    User,
    UserActivitySharing,
    UserAlarmSetting,
    UserAvatarImage,
    UserCalendarSetting,
    UserCredentialShare,
    UserMailAccount,
    UserNearbySetting,
    UserNotificationPreference,
    UserProfileSharing,
    UserRole,
    UserThemeSetting,
    UserWakeVoiceSetting,
    UserWeatherSetting,
    UserWidget,
    UserWorkspaceSession,
    UserWritingVoice,
    VoiceCandidate,
    VoicePendingEnrolment,
    VoiceSignature,
    WorkspaceChat,
    WorkspaceChatMessage,
)

#: Column names that mean "this row belongs to a person". ``target`` is not
#: included on purpose: tables such as guard requests use it for an app id.
USER_COLUMNS = frozenset({
    "username", "owner_username", "child", "author", "member", "user",
    "user_id", "owner_id", "target_user",
})

#: Tables whose owner column is the numeric ``user.id`` rather than the username.
ID_OWNED_TABLES = frozenset({
    "deviceassignment", "userrole", "apikey", "ravenmission",
})

#: Tables that must survive an account deletion, and why. Anything not here
#: and not in :data:`USER_TABLES` fails the registry guard test.
KEEP: dict[str, str] = {
    "user": "the account row itself; delete_user removes it, it is not a leftover",
    "auditevent": "account history: who changed which account, and when; names and actions only, never values",
    "revokedcredential": "sign-in-reset revocation history must outlive the account, so a stale key is refused with the correct reason rather than accepted",
    "pendinguserpurge": "the retry queue for services that have not yet confirmed a deletion; it is removed as they answer",
}


@dataclass(frozen=True)
class OwnedTable:
    model: type
    columns: tuple[tuple[str, Literal["username", "id"]], ...]

    @property
    def table(self) -> str:
        return self.model.__tablename__  # type: ignore[attr-defined]

    def column_objects(self) -> list[tuple[object, str]]:
        return [(getattr(self.model, name), kind) for name, kind in self.columns]


def _username(model: type, *names: str) -> OwnedTable:
    return OwnedTable(model, tuple((name, "username") for name in names))


def _id(model: type, *names: str) -> OwnedTable:
    return OwnedTable(model, tuple((name, "id") for name in names))


#: Every table that must be cleaned when a person is deleted. One entry per
#: table, listing every per-person column it has.
USER_TABLES: tuple[OwnedTable, ...] = (
    _id(DeviceAssignment, "user_id"),
    _username(HubDeviceAssignment, "username"),
    _id(UserRole, "user_id"),
    _id(APIKey, "user_id"),
    _id(RavenMission, "user_id"),
    # A deleted person's refresh tokens must not stay redeemable; the rows are
    # hashes only (account_export.py never exports *_hash columns), so nothing
    # of the person survives their removal.
    _id(OAuthRefreshToken, "user_id"),
    _username(UserWidget, "username"),
    _username(UserCalendarSetting, "username"),
    _username(UserWorkspaceSession, "username"),
    _username(UserMailAccount, "username"),
    _username(UserThemeSetting, "username"),
    _username(UserWeatherSetting, "username"),
    _username(UserWritingVoice, "username"),
    _username(UserCredentialShare, "username"),
    _username(UserActivitySharing, "username"),
    _username(UserProfileSharing, "username"),
    _username(Device, "owner_username"),
    _username(DeviceEvent, "username"),
    _username(ScreenTimeMetric, "username"),
    _username(FeatureUsage, "username"),
    _username(CapabilityGap, "username"),
    _username(AssistantConversation, "username"),
    _username(WorkspaceChat, "username"),
    _username(VoiceSignature, "username"),
    _username(VoicePendingEnrolment, "username"),
    _username(VoiceCandidate, "username"),
    _username(UserAvatarImage, "username"),
    _username(UserNotificationPreference, "username"),
    _username(UserNearbySetting, "username"),
    _username(UserAlarmSetting, "username"),
    _username(UserWakeVoiceSetting, "username"),
    _username(UnifiedPushRegistration, "username"),
    _username(ScreenRules, "username"),
    _username(ChoreCheck, "username"),
    _username(ScreenTimeRequest, "username"),
    _username(GuardRequest, "username"),
    _username(GuardUnlockRequest, "username"),
    _username(LinkedAccount, "username"),
    _username(RecommendationLanes, "username"),
    _username(GuardOfflineCode, "username"),
    _username(GuardianNote, "author", "child"),
)

#: Tables reached through a parent rather than a person's own column.
CHILD_TABLES = (
    # Workspace chat messages have no username; they belong to their chat.
    (WorkspaceChatMessage, "chat_id", WorkspaceChat, "id", "username"),
)


def _owned_tables_by_name() -> dict[str, OwnedTable]:
    return {entry.table: entry for entry in USER_TABLES}


def _identity_tables() -> list:
    """Tables of the SQLModel classes this service defines, not every loaded one."""
    from sqlmodel import SQLModel

    tables: list = []
    seen: set[str] = set()
    for mapper in SQLModel._sa_registry.mappers:  # type: ignore[attr-defined]
        model = mapper.class_
        if not model.__module__.startswith("services.identity"):
            continue
        table = model.__table__  # type: ignore[attr-defined]
        if table.name in seen:
            continue
        seen.add(table.name)
        tables.append(table)
    return tables


def registry_gaps(tables: Iterable | None = None) -> list[str]:
    """Tables that would be left behind because nobody listed them.

    Used by the test and by the delete route's own log line. A table is relevant
    when it has one of :data:`USER_COLUMNS` or a foreign key to ``user.id`` /
    ``user.username``. With no explicit ``tables``, only identity's own tables
    are judged: other services share the process-wide metadata in a combined
    test run but purge their own rows.
    """
    owned = _owned_tables_by_name()
    gaps: list[str] = []
    for table in (tables if tables is not None else _identity_tables()):
        if table.name in owned or table.name in KEEP:
            continue
        relevant = [c.name for c in table.columns if c.name in USER_COLUMNS]
        for column in table.columns:
            for fk in column.foreign_keys:
                if fk.column.table.name == "user" and fk.column.name in ("id", "username"):
                    relevant.append(column.name)
        if relevant:
            gaps.append(f"{table.name} ({', '.join(sorted(set(relevant)))})")
    return gaps


def _delete_where(session: Session, model: type, *conditions) -> int:
    result = session.exec(delete(model).where(or_(*conditions)))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def cleanup_user(session: Session, user: User) -> dict[str, int]:
    """Delete every row belonging to ``user``, without committing.

    The caller commits once, so a failure part-way leaves the account intact
    rather than half-deleted. Audit history and revocation history stay.
    """
    username = user.username
    user_id = user.id or 0
    counts: dict[str, int] = {}

    # Children first: messages are reached through their chat.
    for child, child_column, parent, parent_column, parent_owner in CHILD_TABLES:
        parent_ids = [
            row[0] if hasattr(row, "_mapping") else row
            for row in session.exec(
                select(getattr(parent, parent_column)).where(getattr(parent, parent_owner) == username)
            ).all()
        ]
        if parent_ids:
            counts[child.__tablename__] = _delete_where(  # type: ignore[attr-defined]
                session, child, getattr(child, child_column).in_(parent_ids)
            )

    for entry in USER_TABLES:
        conditions = []
        for column, kind in entry.column_objects():
            conditions.append(column == (user_id if kind == "id" else username))
        removed = _delete_where(session, entry.model, *conditions)
        if removed:
            counts[entry.table] = counts.get(entry.table, 0) + removed

    session.delete(user)
    return counts


def collect_orphans(
    session: Session,
    existing_usernames: set[str],
    existing_ids: set[int],
    *,
    clean: bool = False,
) -> dict[str, list]:
    """Rows in cleaned tables whose owner no longer exists.

    KEEP tables (the audit trail, revocation history) are never reported or
    removed. ``clean`` deletes exactly the orphaned values found.
    """
    found: dict[str, list] = {}
    for entry in USER_TABLES:
        for column, kind in entry.column_objects():
            known = existing_ids if kind == "id" else existing_usernames
            values = [
                value[0] if hasattr(value, "_mapping") else value
                for value in session.exec(select(column).distinct()).all()
            ]
            values = [value for value in values if value is not None and value not in known]
            if not values:
                continue
            key = f"{entry.table}.{column.name}"
            found[key] = sorted(values)
            if clean:
                _delete_where(session, entry.model, column.in_(values))
    if clean and found:
        session.commit()
    return found
