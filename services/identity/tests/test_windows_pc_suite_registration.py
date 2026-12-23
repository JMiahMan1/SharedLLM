"""One managed ``windows-pc`` record carries the whole suite (plan R17).

The installer/agent reports the Guard and desktop-client builds plus the
Windows profile it was enrolled under; identity keeps them on the device row,
refuses them from phones/tablets, and refuses a profile SID a second active PC
claims (a copied image, not a second family computer).
"""
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity.main import app, require_api_key
from services.identity.models import Device, User

SID_KID = "S-1-5-21-3623811015-3361044348-3030064113-1001"
SID_SIB = "S-1-5-21-3623811015-3361044348-3030064113-1002"


@pytest.fixture
def family():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    main.engine = engine
    with Session(engine) as session:
        session.add(User(username="dad", family_role="father"))
        session.add(User(username="kid", family_role="child", display_name="Kid"))
        session.commit()
    app.dependency_overrides[require_api_key] = lambda: session.exec(
        select(User).where(User.username == "dad")
    ).first()
    yield TestClient(app)
    app.dependency_overrides = {}


def _register(family, key, **fields):
    body = {"device_key": key, "kind": "windows-pc", **fields}
    return family.post("/api/user-panel/devices/register", json=body)


def test_a_pc_registers_with_its_suite_and_profile(family):
    r = _register(
        family,
        "kid-pc-key",
        guard_version="0.2.0",
        desktop_client_version="0.3.0",
        windows_profile_user="kid-pc",
        windows_profile_sid=SID_KID,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "windows-pc"
    assert (body["guard_version"], body["desktop_client_version"]) == ("0.2.0", "0.3.0")
    assert (body["windows_profile_user"], body["windows_profile_sid"]) == ("kid-pc", SID_KID)


def test_a_re_registration_updates_the_versions_in_place(family):
    assert _register(family, "kid-pc-key", guard_version="0.2.0").status_code == 200
    r = _register(family, "kid-pc-key", guard_version="0.3.0", desktop_client_version="0.4.0")
    assert r.status_code == 200
    with Session(main.engine) as session:
        row = session.exec(select(Device).where(Device.device_key == "kid-pc-key")).one()
        assert (row.guard_version, row.desktop_client_version) == ("0.3.0", "0.4.0")
    assert family.post("/api/user-panel/devices/register", json={"device_key": "kid-pc-key", "kind": "windows-pc"}).json()[
        "guard_version"
    ] == "0.3.0"


def test_a_phone_may_not_report_suite_or_profile_fields(family):
    r = family.post(
        "/api/user-panel/devices/register",
        json={"device_key": "phone-key", "form_factor": "phone", "windows_profile_sid": SID_KID},
    )
    assert r.status_code == 422 and "managed PC" in r.json()["detail"]


def test_a_profile_sid_must_look_like_a_windows_sid(family):
    r = _register(family, "kid-pc-key", windows_profile_sid="not-a-sid")
    assert r.status_code == 422 and "SID" in r.json()["detail"]


def test_a_second_pc_cannot_claim_the_same_windows_profile(family):
    assert _register(family, "kid-pc-key", windows_profile_user="kid-pc", windows_profile_sid=SID_KID).status_code == 200
    r = _register(family, "clone-pc-key", windows_profile_sid=SID_KID)
    assert r.status_code == 409 and "kid-pc-key" in r.json()["detail"]
    # ...while a sibling's profile enrolls freely.
    assert _register(family, "sib-pc-key", windows_profile_sid=SID_SIB).status_code == 200


def test_a_revoked_pc_frees_its_profile_binding(family):
    assert _register(family, "kid-pc-key", windows_profile_sid=SID_KID).status_code == 200
    with Session(main.engine) as session:
        row = session.exec(select(Device).where(Device.device_key == "kid-pc-key")).one()
        row.revoked = True
        session.add(row)
        session.commit()
    assert _register(family, "new-pc-key", windows_profile_sid=SID_KID).status_code == 200
