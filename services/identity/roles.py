"""Roles: named sets of permissions an admin gives to users.

The permissions are a fixed list, each one checked somewhere in the code; a
role only bundles them. Admins hold every permission without a role. A user
can hold several roles and gets everything they add up to.
"""
import json
import logging

from sqlmodel import Session, select

from services.common import task_permissions
from services.common.entity_scopes import scopes_for_permissions
from services.identity.models import Role, User, UserRole

log = logging.getLogger("identity.roles")

# Permission key -> what it lets someone do, as the admin page shows it.
PERMISSIONS: dict[str, str] = {
    "devices.use_all": "Control every device that is not locked",
    "devices.use_locked": "Control locked devices too",
    "devices.assign": "Choose who can use each device",
    "devices.lock": "Lock and unlock devices, and choose who may use a locked one",
    "family.manage": "Manage family roles, mother/child links and household sharing",
    "entities.weather": "View and use weather, sunrise, sunset and solar entities",
    # Delegated per-service permissions (resolved once per identity and enforced by
    # the gateway so every service applies the same rules). A role that grants NO
    # services.* key is treated as unrestricted for backward compat; adding any
    # services.* key makes the role an explicit allowlist.
    "services.chat": "Use chat and the AI assistant",
    "services.guardian": "Use Guardian safety and guidance features",
    "services.beloved": "Use Beloved relationship features",
    "services.mail": "Use mail",
    "services.studio": "Use Studio and workspaces",
    "services.media": "Use music, video and media",
    "services.arcade": "Use arcade and games",
    "services.home": "Use HomeHub and home controls",
    # What someone may have done (services/common/task_permissions.py). Like services.*: a role that
    # names no task limits nobody, and naming one makes the tasks named the only ones.
    **task_permissions.TASKS,
}

#: The most the household's role can be given: it never deletes, rewrites or changes the system.
HOUSEHOLD_PERMISSIONS: tuple[str, ...] = tuple(
    k for k in PERMISSIONS
    if k.startswith(("services.", "entities.")) or k in task_permissions.HOUSEHOLD_TASKS
)

#: Service-scope permission keys (the delegated per-service bundle).
SERVICE_PERMISSIONS: tuple[str, ...] = tuple(k for k in PERMISSIONS if k.startswith("services."))

#: Full service access, used by default household roles.
ALL_SERVICE_PERMISSIONS: list[str] = list(SERVICE_PERMISSIONS)

#: The family roles Identity understands. These are relationships whose
#: permissions come from the matching built-in role below, so the household
#: roles live in the same table the admin Roles panel edits.
FAMILY_ROLES: tuple[str, ...] = ("father", "mother", "child", "teen", "adult_child", "other")
MINOR_FAMILY_ROLES = {"child", "teen"}

#: Relationship -> built-in role key. Each family role below is a real role in
#: the Roles table, seeded on start and assigned when the relationship is set.
FAMILY_ROLE_BUILTIN: dict[str, str] = {
    "father": "father",
    "mother": "mother",
    "teen": "teen",
    "adult_child": "adult_child",
    "child": "child",
}

#: Every built-in key that represents a family relationship. Used by
#: ``sync_family_role`` to replace at most one of them per person.
FAMILY_BUILTINS = set(FAMILY_ROLE_BUILTIN.values())

#: Built-in roles that every account holds automatically. Membership is
#: enforced by ``sync_auto_roles``; admins edit the role's permissions, not
#: who has it.
AUTO_MEMBER_BUILTINS: frozenset[str] = frozenset({"weather"})

# Seeded on start when missing (matched by key, so a renamed one stays).
DEFAULT_ROLES: list[dict] = [
    {
        "builtin": "father",
        "name": "Father (admin)",
        "description": "The admin account. The admin flag does the work; this role only labels the relationship.",
        "permissions": [],
    },
    {
        "builtin": "mother",
        "name": "Mother",
        "description": "Runs the household: every device, family links and family sharing. No account or server settings.",
        "permissions": [
            "devices.use_all", "devices.use_locked", "devices.assign", "devices.lock", "family.manage",
            *ALL_SERVICE_PERMISSIONS,
        ],
    },
    {
        "builtin": "adult_child",
        "name": "Adult child",
        "description": "An adult in the household: every device that is not locked, with their own sharing choices.",
        "permissions": ["devices.use_all", *ALL_SERVICE_PERMISSIONS],
    },
    {
        "builtin": "teen",
        "name": "Teen",
        "description": "A minor in the household: every device that is not locked. Family circle sharing stays on.",
        "permissions": ["devices.use_all", *ALL_SERVICE_PERMISSIONS],
    },
    {
        "builtin": "child",
        "name": "Child",
        "description": "A minor in the household: only the devices assigned to them.",
        "permissions": [*ALL_SERVICE_PERMISSIONS],
    },
    {
        "builtin": "home_manager",
        "name": "Home manager",
        "description": "Runs the house: every device, who uses which, family roles and locks. No say over accounts or server settings.",
        "permissions": [
            "devices.use_all", "devices.use_locked", "devices.assign", "devices.lock", "family.manage",
            *ALL_SERVICE_PERMISSIONS,
        ],
    },
    {
        "builtin": "family_member",
        "name": "Family member",
        "description": "Every device that is not locked.",
        "permissions": ["devices.use_all", *ALL_SERVICE_PERMISSIONS],
    },
    {
        "builtin": "guest",
        "name": "Guest",
        "description": "Chat only, plus the devices assigned to them. No other household services.",
        "permissions": ["services.chat"],
    },
    {
        "builtin": "chat_only",
        "name": "Chat only",
        "description": "Chat and the AI assistant only. No home controls or other household services.",
        "permissions": ["services.chat"],
    },
    {
        "builtin": "guardian_only",
        "name": "Guardian only",
        "description": "Guardian safety and guidance only. No chat, home controls, or other household services.",
        "permissions": ["services.guardian"],
    },
    {
        "builtin": "household",
        "name": "Household",
        "description": "Whoever is at home and was not recognised. Uses the shared logins to look up, play, switch "
                       "and add; never deletes or changes the system.",
        "permissions": [k for k in PERMISSIONS if k in task_permissions.HOUSEHOLD_TASKS],
    },
    {
        "builtin": "weather",
        "name": "Weather",
        "description": "Weather, sunrise, sunset and solar information, automatically available to everyone.",
        "permissions": ["entities.weather"],
    },
]


def role_permissions(role: Role) -> list[str]:
    """A role's permissions; unknown or corrupt entries grant nothing."""
    try:
        keys = json.loads(role.permissions or "[]")
    except ValueError:
        log.error("Role %s has unreadable permissions; treating as none", role.name)
        return []
    return [k for k in keys if k in PERMISSIONS] if isinstance(keys, list) else []


def clean_permissions(keys: list[str]) -> list[str]:
    """Validate a permission list from a request, in catalog order."""
    unknown = sorted(set(keys) - PERMISSIONS.keys())
    if unknown:
        raise ValueError(f"Unknown permission: {', '.join(unknown)}")
    return [k for k in PERMISSIONS if k in keys]


def user_role_ids(session: Session, user: User) -> list[int]:
    rows = session.exec(select(UserRole.role_id).where(UserRole.user_id == (user.id or 0))).all()
    return sorted(rows)


def user_permissions(session: Session, user: User) -> set[str]:
    """Everything this user may do; an admin may do all of it.

    Family relationships are ordinary roles in the table (Father, Mother,
    Teen, Adult child, Child) and are kept in sync by ``sync_family_role``, so
    there is one place permissions come from instead of a parallel system.
    """
    if user.is_admin:
        return set(PERMISSIONS)
    granted: set[str] = set()
    ids = user_role_ids(session, user)
    if ids:
        held = session.exec(select(Role).where(Role.id.in_(ids))).all()  # type: ignore[union-attr]
        granted |= {key for role in held for key in role_permissions(role)}
    return granted


def sync_family_role(session: Session, user: User) -> bool:
    """Point this person's family built-in role at their relationship.

    Called when a user is created, when a family role changes and once at
    startup so existing households are reconciled. Explicit roles a person
    holds are never touched. Returns True when a row changed.
    """
    wanted = FAMILY_ROLE_BUILTIN.get(user.family_role or "other")
    builtins = {
        role.builtin: role
        for role in session.exec(select(Role).where(Role.builtin.in_(tuple(FAMILY_BUILTINS)))).all()  # type: ignore[union-attr]
    }
    if not builtins:
        return False
    held = set(user_role_ids(session, user))
    changed = False
    for key, role in builtins.items():
        if role.id is None:
            continue
        should_hold = key == wanted
        holds = role.id in held
        if should_hold and not holds:
            session.add(UserRole(user_id=user.id or 0, role_id=role.id))
            changed = True
        elif not should_hold and holds:
            row = session.exec(
                select(UserRole).where(
                    UserRole.user_id == (user.id or 0),
                    UserRole.role_id == role.id,
                )
            ).first()
            if row is not None:
                session.delete(row)
                changed = True
    return changed


def sync_auto_roles(session: Session, user: User) -> bool:
    """Ensure this account holds every built-in role that belongs to all users.

    Called at startup, user creation, and role/family edits so the all-users
    role is present even if an admin submits a role list without it. Other
    roles the account holds are left alone. Returns True when a row changed.
    """
    roles_by_key = {
        role.builtin: role
        for role in session.exec(select(Role).where(Role.builtin.in_(tuple(AUTO_MEMBER_BUILTINS)))).all()  # type: ignore[union-attr]
    }
    if not roles_by_key:
        return False
    held = set(user_role_ids(session, user))
    changed = False
    for role in roles_by_key.values():
        if role.id is None:
            continue
        if role.id not in held:
            session.add(UserRole(user_id=user.id or 0, role_id=role.id))
            changed = True
    return changed


def entity_scopes(session: Session, user: User) -> list[str]:
    """Entity scopes granted by this account's roles (admins inherit all)."""
    return scopes_for_permissions(user_permissions(session, user))


def has_permission(session: Session, user: User, permission: str) -> bool:
    return permission in user_permissions(session, user)


def service_access(session: Session, user: User) -> list[str] | None:
    """Delegated per-service permission bundle for this account.

    Returns a sorted list of granted ``services.*`` permission keys when the
    account has an explicit service allowlist (any ``services.*`` permission is
    present). Returns ``None`` when no service permissions are configured,
    meaning unrestricted for backward compatibility with legacy roles that
    predate service bundles. Admins always receive the full service set.
    """
    if user.is_admin:
        return list(SERVICE_PERMISSIONS)
    perms = user_permissions(session, user)
    svc = sorted(perms & set(SERVICE_PERMISSIONS))
    if not svc:
        return None
    return svc


def has_service_access(session: Session, user: User, service: str) -> bool:
    """Whether this account may use a delegated service scope.

    ``service`` is a ``services.*`` permission key. Unrestricted (legacy) accounts
    and admins are allowed. Unknown service keys fail closed.
    """
    if service not in SERVICE_PERMISSIONS:
        return False
    allowed = service_access(session, user)
    if allowed is None:
        return True
    return service in allowed


# Previous factory permission sets for built-in roles (before service-permission
# bundles). Used only to upgrade untouched roles safely; a role whose permissions
# were customized by an admin never matches and is left alone.
_LEGACY_BUILTIN_PERMISSIONS: dict[str, list[str]] = {
    "father": [],
    "mother": ["devices.use_all", "devices.use_locked", "devices.assign", "devices.lock", "family.manage"],
    "adult_child": ["devices.use_all"],
    "teen": ["devices.use_all"],
    "child": [],
    "home_manager": ["devices.use_all", "devices.use_locked", "devices.assign", "devices.lock", "family.manage"],
    "family_member": ["devices.use_all"],
    "guest": [],
    "weather": ["entities.weather"],
}


def reconcile_builtin_role_permissions(session: Session) -> None:
    """Upgrade untouched built-in roles to the current default permission set.

    Only roles whose stored permissions exactly match a known legacy factory
    default are updated. Customized roles are never changed. This lets new
    delegated service-permission bundles land on existing installs without
    overriding admin intent.
    """
    defaults = {spec["builtin"]: spec for spec in DEFAULT_ROLES}
    changed = False
    for role in session.exec(select(Role).where(Role.builtin.is_not(None))).all():
        spec = defaults.get(role.builtin or "")
        if not spec:
            continue
        current = role_permissions(role)
        target = list(spec["permissions"])
        if current == target:
            continue
        legacy = _LEGACY_BUILTIN_PERMISSIONS.get(role.builtin or "")
        if current != legacy:
            # Customized by an admin (or an unknown prior state): leave it alone.
            continue
        role.permissions = json.dumps(target)
        if role.description == spec.get("description", role.description) or not (role.description or "").strip():
            role.description = spec["description"]
        # Keep the Guest name/description upgrade when untouched.
        if role.builtin == "guest" and role.name == "Guest":
            role.description = spec["description"]
        session.add(role)
        changed = True
    if changed:
        session.commit()


def seed_default_roles(session: Session) -> None:
    """Add any built-in role that is missing. Never changes an existing one."""
    have = set(session.exec(select(Role.builtin).where(Role.builtin.is_not(None))).all())  # type: ignore[union-attr]
    taken = set(session.exec(select(Role.name)).all())
    added = False
    for spec in DEFAULT_ROLES:
        if spec["builtin"] in have:
            continue
        name = spec["name"]
        if name in taken:  # an admin already made a role by that name
            name = f"{name} (default)"
        session.add(Role(
            name=name,
            description=spec["description"],
            permissions=json.dumps(spec["permissions"]),
            builtin=spec["builtin"],
        ))
        added = True
    if added:
        session.commit()
    reconcile_builtin_role_permissions(session)
