"""Delegated per-service permission bundles (unified SSO beyond linked accounts).

Identity resolves a person's effective permissions once. The bundle can limit a
guest to chat-only or a kid to Guardian-only while keeping one sign-in.
"""
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from services.identity import roles
from services.identity.models import Role, User, UserRole
from services.identity.tests.test_entity_protection import (  # noqa: F401 (fixtures)
    _as,
    client_fixture,
    session_fixture,
)


def _give_role(session: Session, user: User, builtin: str) -> None:
    roles.seed_default_roles(session)
    role = session.exec(select(Role).where(Role.builtin == builtin)).one()
    session.add(UserRole(user_id=user.id or 0, role_id=role.id or 0))
    roles.sync_family_role(session, user)
    roles.sync_auto_roles(session, user)
    session.commit()


def _set_family_role(session: Session, user: User, family_role: str) -> None:
    user.family_role = family_role
    session.add(user)
    session.commit()
    session.refresh(user)
    roles.sync_family_role(session, user)
    roles.sync_auto_roles(session, user)
    session.commit()


def test_service_permissions_are_in_catalog(client: TestClient):
    r = client.get("/api/users/roles")
    assert r.status_code == 200
    keys = {p["key"] for p in r.json()["permissions"]}
    for key in roles.SERVICE_PERMISSIONS:
        assert key in keys
    assert "services.chat" in keys
    assert "services.guardian" in keys


def test_guest_role_is_chat_only(client: TestClient, session: Session):
    roles.seed_default_roles(session)
    guest = session.exec(select(Role).where(Role.builtin == "guest")).one()
    perms = roles.role_permissions(guest)
    assert perms == ["services.chat"]


def test_guardian_only_role_is_guardian_limited(client: TestClient, session: Session):
    roles.seed_default_roles(session)
    role = session.exec(select(Role).where(Role.builtin == "guardian_only")).one()
    assert roles.role_permissions(role) == ["services.guardian"]


def test_chat_only_role_is_chat_limited(client: TestClient, session: Session):
    roles.seed_default_roles(session)
    role = session.exec(select(Role).where(Role.builtin == "chat_only")).one()
    assert roles.role_permissions(role) == ["services.chat"]


def test_service_access_legacy_role_without_service_perms_is_unrestricted(session: Session):
    roles.seed_default_roles(session)
    # A custom role with no services.* permissions represents a legacy/custom role.
    role = Role(name="Legacy", description="", permissions="[]", builtin=None)
    session.add(role)
    session.commit()
    session.refresh(role)
    user = session.exec(select(User).where(User.username == "alice")).one()
    # clear auto/family roles effect for this test by giving only the legacy role
    for row in session.exec(select(UserRole).where(UserRole.user_id == user.id)).all():
        session.delete(row)
    session.add(UserRole(user_id=user.id or 0, role_id=role.id or 0))
    session.commit()
    assert roles.service_access(session, user) is None
    assert roles.has_service_access(session, user, "services.chat") is True
    assert roles.has_service_access(session, user, "services.guardian") is True


def test_service_access_explicit_allowlist_is_restrictive(session: Session):
    roles.seed_default_roles(session)
    user = session.exec(select(User).where(User.username == "alice")).one()
    _set_family_role(session, user, "other")
    # give only guest (chat-only)
    for row in session.exec(select(UserRole).where(UserRole.user_id == user.id)).all():
        session.delete(row)
    _give_role(session, user, "guest")
    # remove auto weather role? no, weather is auto and has no services.*; it should not widen service access.
    assert roles.service_access(session, user) == ["services.chat"]
    assert roles.has_service_access(session, user, "services.chat") is True
    assert roles.has_service_access(session, user, "services.guardian") is False
    assert roles.has_service_access(session, user, "services.home") is False


def test_guardian_only_allowlist_blocks_chat(session: Session):
    roles.seed_default_roles(session)
    user = session.exec(select(User).where(User.username == "bob")).one()
    _set_family_role(session, user, "other")
    for row in session.exec(select(UserRole).where(UserRole.user_id == user.id)).all():
        session.delete(row)
    _give_role(session, user, "guardian_only")
    assert roles.service_access(session, user) == ["services.guardian"]
    assert roles.has_service_access(session, user, "services.guardian") is True
    assert roles.has_service_access(session, user, "services.chat") is False


def test_admin_has_full_service_access(session: Session):
    roles.seed_default_roles(session)
    admin = session.exec(select(User).where(User.username == "default")).one()
    assert admin.is_admin is True
    assert roles.service_access(session, admin) == list(roles.SERVICE_PERMISSIONS)


def test_resolve_returns_service_bundle(client: TestClient, session: Session):
    roles.seed_default_roles(session)
    user = session.exec(select(User).where(User.username == "alice")).one()
    _set_family_role(session, user, "other")
    for row in session.exec(select(UserRole).where(UserRole.user_id == user.id)).all():
        session.delete(row)
    _give_role(session, user, "guest")
    session.commit()

    # /api/resolve is internal; TestClient fixture overrides internal auth.
    r = client.post("/api/resolve", json={"rag_user": "alice"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"] == "alice"
    assert body["service_access"] == ["services.chat"]
    assert "services.chat" in body["permissions"]
    assert "services.home" not in body["permissions"]
    assert isinstance(body["role_ids"], list)
    assert body["role_ids"]


def test_resolve_admin_reports_full_service_bundle(client: TestClient, session: Session):
    roles.seed_default_roles(session)
    r = client.post("/api/resolve", json={"rag_user": "default"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_admin"] is True
    assert body["service_access"] == list(roles.SERVICE_PERMISSIONS)
    assert set(roles.SERVICE_PERMISSIONS).issubset(set(body["permissions"]))


def test_reconcile_upgrades_untouched_legacy_guest_role(session: Session):
    # Simulate an existing install: guest role has old empty permissions.
    session.add(Role(name="Guest", description="Only the devices assigned to them.", permissions="[]", builtin="guest"))
    session.commit()
    roles.reconcile_builtin_role_permissions(session)
    guest = session.exec(select(Role).where(Role.builtin == "guest")).one()
    assert roles.role_permissions(guest) == ["services.chat"]


def test_reconcile_does_not_override_customized_builtin_role(session: Session):
    # Admin customized guest role on purpose: leave it.
    session.add(Role(name="Guest", description="Custom", permissions='["devices.use_all"]', builtin="guest"))
    session.commit()
    roles.reconcile_builtin_role_permissions(session)
    guest = session.exec(select(Role).where(Role.builtin == "guest")).one()
    assert roles.role_permissions(guest) == ["devices.use_all"]


def test_reconcile_upgrades_legacy_full_access_roles(session: Session):
    session.add(Role(
        name="Mother",
        description="Runs the household: every device, family links and family sharing. No account or server settings.",
        permissions='["devices.use_all", "devices.use_locked", "devices.assign", "devices.lock", "family.manage"]',
        builtin="mother",
    ))
    session.commit()
    roles.reconcile_builtin_role_permissions(session)
    mother = session.exec(select(Role).where(Role.builtin == "mother")).one()
    perms = roles.role_permissions(mother)
    assert "devices.use_all" in perms
    assert "family.manage" in perms
    for svc in roles.SERVICE_PERMISSIONS:
        assert svc in perms
