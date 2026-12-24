"""The household account: made with copies of the default user's shared logins, limited by its role,
never a person, never signed in to, never larger than what is safe for whoever is at home."""
import json

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from services.common.task_permissions import HOUSEHOLD_TASKS
from services.identity import household_account, roles
from services.identity.crypto import decrypt, encrypt
from services.identity.main import INTERNAL_SECRET, _system_default_user
from services.identity.models import Role, User
from services.identity.tests.test_entity_protection import (  # noqa: F401 (fixtures)
    _as,
    client_fixture,
    session_fixture,
)

INTERNAL = {"X-Internal-Secret": INTERNAL_SECRET}


def _make(session: Session, **logins) -> User:
    default = _system_default_user(session)
    for key, value in logins.items():
        setattr(default, key, value)
    session.add(default)
    session.commit()
    roles.seed_default_roles(session)
    return household_account.ensure(session, default)


def _resolve(client: TestClient, **who) -> dict:
    resp = client.post("/api/resolve", json=who, headers=INTERNAL)
    assert resp.status_code == 200, resp.text
    return resp.json()


SHARED = {"nextcloud_url": "https://cloud.example.com", "nextcloud_user": "shared", "github_url": "https://git.example.com"}


def test_it_starts_with_the_shared_logins_and_not_the_personal_ones(client: TestClient, session: Session):
    house = _make(session, **SHARED, nextcloud_pass_enc=encrypt("one"), github_token_enc=encrypt("private"))
    assert (house.nextcloud_url, house.nextcloud_user) == ("https://cloud.example.com", "shared")
    assert decrypt(house.nextcloud_pass_enc) == "one"
    assert not house.github_url and not house.github_token_enc
    assert not (house.is_admin or house.is_system_default or house.password_hash or house.api_key_hash)

    acting = _resolve(client, household=True)
    assert acting["user"] == "household" and acting["is_admin"] is False
    assert acting["nextcloud_pass"] == "one" and not acting["github_token"]
    assert set(acting["permissions"]) >= HOUSEHOLD_TASKS and "tasks.system" not in acting["permissions"]
    assert acting["service_access"] is None  # as before: a wall display opens what it opened
    assert _resolve(client, rag_user="household")["user"] == "household"


def test_a_changed_shared_login_follows_and_an_own_one_stays(session: Session):
    _make(session, **SHARED, nextcloud_pass_enc=encrypt("one"))
    default = _system_default_user(session)
    default.nextcloud_pass_enc = encrypt("two")
    session.add(default)
    session.commit()
    house = household_account.account(session)
    assert decrypt(house.nextcloud_pass_enc) == "two"

    house.nextcloud_pass_enc = encrypt("of the house")
    house.nextcloud_user = None  # taken away by an admin
    session.add(house)
    session.commit()
    default.nextcloud_pass_enc = encrypt("three")
    default.nextcloud_user = "renamed"
    session.add(default)
    session.commit()
    house = household_account.ensure(session, default)  # and a restart does not bring it back
    assert decrypt(house.nextcloud_pass_enc) == "of the house" and house.nextcloud_user is None


def test_nobody_signs_in_as_it_deletes_it_or_makes_it_more(client: TestClient, session: Session):
    _make(session, **SHARED)
    _as(session, client, "default")
    assert client.delete("/api/users/household").status_code == 400
    assert client.post("/api/users/household/password", json={"new_password": "Long-enough-1"}).status_code == 403
    assert client.patch("/api/users/household", json={"is_admin": True}).status_code == 422
    assert client.put("/api/users/household/roles", json={"role_ids": []}).status_code == 422
    assert client.patch("/api/users/household", json={
        "display_name": "The house", "is_admin": False, "account_scope": "family", "allowed_apps": []}).status_code == 200
    assert household_account.account(session).display_name == "The house"


def test_it_is_shown_to_admins_and_is_nobodys_relative(client: TestClient, session: Session):
    _make(session, **SHARED)
    _as(session, client, "default")
    names = lambda path, **q: [u["username"] for u in client.get(path, params=q).json()]  # noqa: E731
    assert "household" not in names("/api/users")
    shown = client.get("/api/users", params={"include_test_accounts": True}).json()
    assert [u["is_household"] for u in shown if u["username"] == "household"] == [True]
    assert "household" not in names("/api/users/sharing-recipients")
    people = client.get("/api/internal/household-users", headers=INTERNAL).json()["users"]
    assert "household" not in [p["username"] for p in people]


def test_its_role_can_be_made_smaller_never_larger(client: TestClient, session: Session):
    _make(session, **SHARED)
    _as(session, client, "default")
    role = session.exec(select(Role).where(Role.builtin == "household")).one()
    body = {"name": role.name, "description": role.description}
    for wrong in ("tasks.lists_change", "tasks.system", "tasks.files", "devices.lock", "family.manage"):
        resp = client.patch(f"/api/users/roles/{role.id}", json={**body, "permissions": ["tasks.look_up", wrong]})
        assert resp.status_code == 422, wrong
    assert client.patch(f"/api/users/roles/{role.id}", json={**body, "permissions": ["tasks.look_up"]}).status_code == 200
    held = [p for p in _resolve(client, household=True)["permissions"] if p.startswith("tasks.")]
    assert held == ["tasks.look_up"]


def test_no_role_people_already_have_limits_their_tasks():
    limited = [r["builtin"] for r in roles.DEFAULT_ROLES if any(p.startswith("tasks.") for p in r["permissions"])]
    assert limited == ["household"]
    assert json.dumps(roles.PERMISSIONS)  # the page shows every task
