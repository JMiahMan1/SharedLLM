"""Tests for the User Panel device registry endpoints.

The behaviours pinned here are the ones that make the registry safe rather than
merely functional:

* a phone is a phone -- ``kind`` is not client-controlled beyond the mobile
  form factor the app may declare, and an existing assistant/light cannot be
  silently reclassified by whoever holds its key;
* the caller's address is read from the request, never accepted from the body,
  so nobody can write an arbitrary IP into someone else's device row;
* assignment is admin-side, because a device able to claim an owner would let
  anyone reassign the family's assistant;
* telemetry fails closed on the ``NO_OPT_IN_EVENTS`` allowlist, so content
  cannot be smuggled in under a plausible-sounding name.
"""
import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.common import notify
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import CapabilityInventory, Device, DeviceEvent, User

REGISTER = "/api/user-panel/devices/register"


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _make_user(session: Session, username: str, *, is_admin: bool = False) -> User:
    user = User(username=username, display_name=username.title(), is_admin=is_admin)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def login(session: Session, username: str) -> TestClient:
    """Authenticate as `username` from here on.

    The override is global to the app, so switching caller mid-test is the
    honest way to express "the same route, a different user" -- which is
    exactly what the admin-only rules need to be checked against.
    """
    user = session.exec(select(User).where(User.username == username)).first()
    assert user is not None, f"no such user: {username}"
    app.dependency_overrides[require_api_key] = lambda: user
    return TestClient(app)


def _client(session: Session, caller: str = "sam") -> TestClient:
    main.engine = session.bind
    SQLModel.metadata.create_all(main.engine)
    for name, admin in (("alex", True), ("sam", False), ("kate", False)):
        if session.exec(select(User).where(User.username == name)).first() is None:
            _make_user(session, name, is_admin=admin)
    session.commit()
    app.dependency_overrides[require_internal] = lambda: True
    return login(session, caller)


@pytest.fixture
def client(session: Session):
    yield _client(session, "sam")
    app.dependency_overrides = {}



def _phone_payload(**over):
    body = {
        "device_key": "phone-abc12345",
        "model": "Pixel 7",
        "manufacturer": "Google",
        "os_version": "14",
        "app_version": "1.5.0",
        "app_build": "24",
    }
    body.update(over)
    return body


class TestSelfRegistration:
    def test_a_phone_registers_itself_on_login(self, client: TestClient, session: Session):
        resp = client.post(REGISTER, json=_phone_payload())
        assert resp.status_code == 200
        body = resp.json()
        assert body["kind"] == "phone"
        assert body["owner_username"] == "sam"
        assert body["registered_by"] == "self"
        assert body["model"] == "Pixel 7"
        assert body["app_build"] == "24"

    def test_logging_in_twice_does_not_create_a_second_device(self, client: TestClient, session: Session):
        client.post(REGISTER, json=_phone_payload())
        client.post(REGISTER, json=_phone_payload(app_build="25"))
        rows = session.exec(select(Device)).all()
        assert len(rows) == 1
        # ...and it is updated rather than left stale.
        assert rows[0].app_build == "25"

    def test_the_address_comes_from_the_request_not_the_body(self, client: TestClient, session: Session):
        """A client-supplied IP would let a caller plant an address on someone
        else's device row, which the panel then shows as fact."""
        resp = client.post(
            REGISTER,
            json=_phone_payload(last_ip_address="1.2.3.4"),
            headers={"x-forwarded-for": "203.0.113.9, 10.0.0.1", "x-internal-secret": main.INTERNAL_SECRET},
        )
        assert resp.status_code == 200
        # 1.2.3.4 was never a field on the schema, and the trusted header wins.
        assert resp.json()["last_ip_address"] == "203.0.113.9"

    def test_an_untrusted_forwarded_address_is_ignored(self, client: TestClient):
        """Only our gateway may say where a caller came from: a phone cannot
        spoof X-Forwarded-For to plant someone else's address."""
        resp = client.post(
            REGISTER,
            json=_phone_payload(last_ip_address="1.2.3.4"),
            headers={"x-forwarded-for": "203.0.113.9", "x-real-ip": "203.0.113.9"},
        )
        assert resp.status_code == 200
        assert resp.json()["last_ip_address"] != "203.0.113.9"

    def test_kind_is_not_client_controlled(self, client: TestClient):
        """The client may not smuggle in any non-mobile kind (an assistant/light
        would move itself out of the advanced panel). The only PC-shaped
        kind the client may name is `windows-pc`."""
        resp = client.post(REGISTER, json=_phone_payload(kind="light"))
        assert resp.status_code == 422
        ok = client.post(REGISTER, json=_phone_payload(device_key="d-winabcdefghijkl", kind="windows-pc"))
        assert ok.status_code == 200
        assert ok.json()["kind"] == "windows-pc"
        # ...but not both a kind and a form factor.
        both = client.post(REGISTER, json=_phone_payload(device_key="d-winabcdefghijkm", kind="windows-pc", form_factor="phone"))
        assert both.status_code == 422

    def test_a_tablet_registers_as_a_tablet(self, client: TestClient):
        resp = client.post(REGISTER, json=_phone_payload(form_factor="tablet"))
        assert resp.status_code == 200
        assert resp.json()["kind"] == "tablet"

    def test_a_phone_form_factor_is_honoured(self, client: TestClient):
        assert client.post(REGISTER, json=_phone_payload(form_factor="phone")).json()["kind"] == "phone"

    @pytest.mark.parametrize("kind", ["watch", "assistant", "light", "toaster", "Phone"])
    def test_a_non_mobile_form_factor_is_rejected(self, client: TestClient, session: Session, kind: str):
        """The client may name only phone/tablet. Anything else (including a
        companion kind, or the wrong case) is a 422 and registers nothing."""
        resp = client.post(REGISTER, json=_phone_payload(form_factor=kind))
        assert resp.status_code == 422
        assert session.exec(select(Device)).all() == []

    def test_a_short_key_is_rejected(self, client: TestClient):
        assert client.post(REGISTER, json={"device_key": "abc"}).status_code == 422

    def test_last_seen_is_recorded(self, client: TestClient):
        assert client.post(REGISTER, json=_phone_payload()).json()["last_seen_at"]


class TestDeviceReclassification:
    def test_a_phone_cannot_take_over_an_admin_registered_assistant(self, client: TestClient, session: Session):
        assert login(session, "alex").post(
            "/api/user-panel/devices",
            json={"device_key": "assistant-1", "kind": "assistant", "label": "Kitchen"},
        ).status_code == 200

        resp = client.post(REGISTER, json=_phone_payload(device_key="assistant-1"))
        assert resp.status_code == 409
        assert "another kind" in resp.json()["detail"]

    def test_the_assistant_is_left_intact_afterwards(self, client: TestClient, session: Session):
        login(session, "alex").post("/api/user-panel/devices", json={"device_key": "assistant-1", "kind": "assistant"})
        client.post(REGISTER, json=_phone_payload(device_key="assistant-1"))

        device = session.exec(select(Device)).first()
        assert device.kind == "assistant"
        assert device.registered_by == "admin"
        assert device.owner_username is None

    def test_a_self_registered_phone_can_be_corrected_to_a_tablet(self, client: TestClient, session: Session):
        client.post(REGISTER, json=_phone_payload())
        resp = client.post(REGISTER, json=_phone_payload(form_factor="tablet"))
        assert resp.status_code == 200
        assert resp.json()["kind"] == "tablet"
        assert session.exec(select(Device)).one().kind == "tablet"

    def test_a_self_registered_tablet_can_be_corrected_to_a_phone(self, client: TestClient):
        client.post(REGISTER, json=_phone_payload(form_factor="tablet"))
        assert client.post(REGISTER, json=_phone_payload(form_factor="phone")).json()["kind"] == "phone"

    def test_an_absent_form_factor_leaves_the_existing_kind_alone(self, client: TestClient):
        """An older client that never learned to send a form factor must not
        turn a corrected tablet back into a phone."""
        client.post(REGISTER, json=_phone_payload(form_factor="tablet"))
        assert client.post(REGISTER, json=_phone_payload()).json()["kind"] == "tablet"

    def test_a_known_tablet_model_without_form_factor_infers_tablet(self, client: TestClient, session: Session):
        """Older app builds (e.g. build 447 on Samsung Galaxy Tab S6 Lite SM-P620)
        omitted form_factor; known tablet models are classified as tablets."""
        resp = client.post(
            REGISTER,
            json=_phone_payload(device_key="tab-s6-lite-01", model="SM-P620", manufacturer="samsung"),
        )
        assert resp.status_code == 200
        assert resp.json()["kind"] == "tablet"
        assert session.exec(select(Device).where(Device.device_key == "tab-s6-lite-01")).one().kind == "tablet"

    def test_migrate_device_kinds_reclassifies_existing_tablet_models(self, session: Session):
        _client(session)
        dev = Device(
            device_key="legacy-tab-0001",
            kind="phone",
            model="SM-P620",
            manufacturer="samsung",
            registered_by="self",
            owner_username="sam",
        )
        session.add(dev)
        session.commit()
        main._migrate_device_kinds(session)
        session.refresh(dev)
        assert dev.kind == "tablet"


class TestVisibility:
    def test_a_normal_user_sees_only_their_own(self, client: TestClient, session: Session):
        client.post(REGISTER, json=_phone_payload())
        keys = {d["device_key"] for d in client.get("/api/user-panel/devices").json()}
        assert keys == {"phone-abc12345"}

        login(session, "kate").post(REGISTER, json=_phone_payload(device_key="phone-kate99"))
        assert len(client.get("/api/user-panel/devices").json()) == 1

    def test_an_admin_sees_every_device(self, session: Session):
        _client(session)
        login(session, "sam").post(REGISTER, json=_phone_payload())
        login(session, "kate").post(REGISTER, json=_phone_payload(device_key="phone-kate99"))

        keys = {d["device_key"] for d in login(session, "alex").get("/api/user-panel/devices").json()}
        assert keys == {"phone-abc12345", "phone-kate99"}


class TestAdminRegistration:
    def test_phones_may_not_be_created_by_an_admin(self, client: TestClient, session: Session):
        """A phone registers itself; an admin creating one would bypass the
        idempotency and let a stale duplicate exist."""
        resp = login(session, "alex").post("/api/user-panel/devices", json={"device_key": "p1", "kind": "phone"})
        assert resp.status_code == 422
        assert "themselves" in resp.json()["detail"]

    def test_tablets_may_not_be_created_by_an_admin(self, session: Session):
        """A tablet self-registers the same way a phone does."""
        _client(session)
        resp = login(session, "alex").post("/api/user-panel/devices", json={"device_key": "t1", "kind": "tablet"})
        assert resp.status_code == 422
        assert "themselves" in resp.json()["detail"]

    def test_an_unknown_kind_is_rejected(self, session: Session):
        _client(session)
        resp = login(session, "alex").post("/api/user-panel/devices", json={"device_key": "x1", "kind": "toaster"})
        assert resp.status_code == 422

    def test_a_normal_user_may_not_register_a_light(self, client: TestClient):
        assert client.post("/api/user-panel/devices", json={"device_key": "l1", "kind": "light"}).status_code == 403

    def test_a_light_needs_no_account_of_its_own(self, session: Session):
        _client(session)
        resp = login(session, "alex").post(
            "/api/user-panel/devices",
            json={"device_key": "light-1", "kind": "light", "label": "Porch", "capabilities": {"dimmable": True}},
        )
        assert resp.status_code == 200
        assert resp.json()["owner_username"] is None
        assert resp.json()["capabilities"] == {"dimmable": True}

    def test_a_duplicate_key_is_refused(self, session: Session):
        _client(session)
        login(session, "alex").post("/api/user-panel/devices", json={"device_key": "light-1", "kind": "light"})
        assert login(session, "alex").post("/api/user-panel/devices", json={"device_key": "light-1", "kind": "light"}).status_code == 409

    def test_assigning_to_a_user_that_does_not_exist_is_refused(self, session: Session):
        _client(session)
        resp = login(session, "alex").post(
            "/api/user-panel/devices",
            json={"device_key": "light-2", "kind": "light", "owner_username": "nobody"},
        )
        assert resp.status_code == 404


class TestAssignment:
    def test_assignment_is_admin_only(self, client: TestClient, session: Session):
        login(session, "alex").post("/api/user-panel/devices", json={"device_key": "light-1", "kind": "light"})
        login(session, "sam")
        resp = client.patch("/api/user-panel/devices/light-1", json={"owner_username": "sam"})
        assert resp.status_code == 403

    def test_an_admin_can_assign(self, session: Session):
        _client(session)
        login(session, "alex").post("/api/user-panel/devices", json={"device_key": "light-1", "kind": "light"})
        resp = login(session, "alex").patch("/api/user-panel/devices/light-1", json={"owner_username": "sam"})
        assert resp.status_code == 200
        assert resp.json()["owner_username"] == "sam"

    def test_an_admin_can_unassign(self, session: Session):
        _client(session)
        admin = login(session, "alex")
        admin.post("/api/user-panel/devices", json={"device_key": "light-1", "kind": "light", "owner_username": "alex"})
        resp = admin.patch("/api/user-panel/devices/light-1", json={"owner_username": ""})
        assert resp.status_code == 200
        assert resp.json()["owner_username"] is None

    def test_an_unknown_device_is_404(self, session: Session):
        _client(session)
        assert login(session, "alex").patch("/api/user-panel/devices/ghost", json={"owner_username": "sam"}).status_code == 404

    def test_an_admin_can_reclassify_kind_and_label(self, client: TestClient, session: Session):
        client.post(REGISTER, json=_phone_payload(device_key="mobile-reclass-1"))
        admin = login(session, "alex")
        resp = admin.patch(
            "/api/user-panel/devices/mobile-reclass-1",
            json={"kind": "tablet", "label": "Family Tablet"},
        )
        assert resp.status_code == 200
        assert resp.json()["kind"] == "tablet"
        assert resp.json()["label"] == "Family Tablet"
        bad = admin.patch("/api/user-panel/devices/mobile-reclass-1", json={"kind": "spaceship"})
        assert bad.status_code == 422


class TestTelemetryIngest:
    def _registered(self, client: TestClient) -> str:
        client.post(REGISTER, json=_phone_payload())
        return "phone-abc12345"

    def test_a_usage_event_is_recorded(self, client: TestClient, session: Session):
        key = self._registered(client)
        resp = client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": key, "events": [{"event": "app_open", "extra": {"from": "widget"}}]},
        )
        assert resp.status_code == 200
        assert resp.json() == {"written": 1, "rejected": []}
        stored = session.exec(select(DeviceEvent)).all()
        assert len(stored) == 1
        assert json.loads(stored[0].extra) == {"from": "widget"}
        assert stored[0].username == "sam"

    def test_a_battery_reading_is_logged(self, client: TestClient, session: Session):
        """A watch logs its charge each sync, so the discharge curve can be
        tuned from real readings."""
        key = self._registered(client)
        reading = {"cell_v": 3.71, "sense_v": 3.69, "pct": 27.0, "usb": False, "uptime_s": 41}
        resp = client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": key, "events": [{"event": "battery", "extra": reading}]},
        )
        assert resp.json() == {"written": 1, "rejected": []}
        assert json.loads(session.exec(select(DeviceEvent)).one().extra) == reading

    def test_a_low_watch_battery_notifies_the_family(self, client: TestClient, session: Session, monkeypatch):
        login(session, "alex").post(
            "/api/user-panel/devices",
            json={"device_key": "esphome:watch", "kind": "watch", "label": "Jarvis Watch",
                  "owner_username": "sam"},
        )
        sent = []

        async def send(payload, **kw):
            sent.append(payload)
            return True

        monkeypatch.setattr(notify, "send", send)
        resp = login(session, "sam").post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": "esphome:watch",
                  "events": [{"event": "battery", "extra": {"pct": 14, "usb": False}}]},
        )
        assert resp.status_code == 200
        assert sorted(n["user"] for n in sent) == ["alex", "kate"]
        notice = sent[0]
        assert notice["title"] == "Jarvis Watch is at 14%"
        assert notice["tag"] == "watch_battery:esphome:watch"
        assert notice["data"]["device_key"] == "esphome:watch"
        assert notice["data"]["url"] == "/devices#family"

        login(session, "sam").post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": "esphome:watch",
                  "events": [{"event": "battery", "extra": {"pct": 12, "usb": False}}]},
        )
        assert len(sent) == 2, "the same discharge only announces once"

    @pytest.mark.parametrize(
        "event", ["transcript", "message_sent", "location_update", "steps", "health_sync"]
    )
    def test_content_events_are_rejected(self, client: TestClient, session: Session, event: str):
        key = self._registered(client)
        resp = client.post("/api/user-panel/devices/telemetry", json={"device_key": key, "events": [{"event": event}]})
        assert resp.json() == {"written": 0, "rejected": [event]}
        assert session.exec(select(DeviceEvent)).all() == []

    def test_a_mix_reports_only_the_rejected_ones(self, client: TestClient):
        key = self._registered(client)
        resp = client.post(
            "/api/user-panel/devices/telemetry",
            json={
                "device_key": key,
                "events": [{"event": "app_open"}, {"event": "transcript"}, {"event": "feature_use"}],
            },
        )
        assert resp.json() == {"written": 2, "rejected": ["transcript"]}

    def test_an_oversized_extra_is_refused(self, client: TestClient):
        key = self._registered(client)
        resp = client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": key, "events": [{"event": "app_open", "extra": {"blob": "x" * 3000}}]},
        )
        assert resp.json()["written"] == 0
        assert "too large" in resp.json()["rejected"][0]

    def test_an_unregistered_device_is_refused(self, client: TestClient):
        resp = client.post(
            "/api/user-panel/devices/telemetry", json={"device_key": "never-seen", "events": [{"event": "app_open"}]}
        )
        assert resp.status_code == 404

    def test_you_cannot_write_to_someone_elses_device(self, session: Session):
        _client(session)
        login(session, "sam").post(REGISTER, json=_phone_payload())
        kate = login(session, "kate")
        resp = kate.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": "phone-abc12345", "events": [{"event": "app_open"}]},
        )
        assert resp.status_code == 403

    def test_the_event_count_is_capped(self, client: TestClient, session: Session):
        key = self._registered(client)
        client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": key, "events": [{"event": "app_open"}] * 500},
        )
        assert len(session.exec(select(DeviceEvent)).all()) == 200


class TestCapabilities:
    def test_inventory_is_appended_not_overwritten(self, client: TestClient, session: Session):
        """A gap only means something against what the device could do *then*,
        so a later capability report must not erase the earlier one."""
        client.post(REGISTER, json=_phone_payload())
        for caps in ({"climate": False}, {"climate": True}):
            resp = client.post(
                "/api/user-panel/devices/{}/capabilities".format("phone-abc12345"),
                json={"capabilities": caps, "esphome_version": "2026.1"},
            )
            assert resp.status_code == 200

        rows = session.exec(select(CapabilityInventory)).all()
        assert len(rows) == 2
        assert json.loads(rows[0].capabilities) == {"climate": False}
        assert json.loads(rows[1].capabilities) == {"climate": True}

    def test_the_current_capabilities_land_on_the_device_row(self, client: TestClient):
        client.post(REGISTER, json=_phone_payload())
        client.post(
            "/api/user-panel/devices/phone-abc12345/capabilities", json={"capabilities": {"climate": True}}
        )
        device = client.get("/api/user-panel/devices").json()[0]
        assert device["capabilities"] == {"climate": True}

    def test_capabilities_must_be_an_object(self, client: TestClient):
        client.post(REGISTER, json=_phone_payload())
        resp = client.post("/api/user-panel/devices/phone-abc12345/capabilities", json={"capabilities": "lots"})
        assert resp.status_code == 422


CLAIM = "/api/internal/devices/claim"


def _claim(**over):
    body = {"device_key": "esphome:744dbd2c9728", "kind": "watch", "label": "Jarvis Watch",
            "owner_username": "sam", "verified": True, "esphome_version": "2026.9.0",
            "hardware": "esp32s3", "ip_address": "192.0.2.105"}
    body.update(over)
    return body


class TestCompanionClaim:
    """A user adds a companion device through Jarvis; execution calls claim."""

    def test_pairing_links_the_device_to_the_user_who_added_it(self, client: TestClient, session: Session):
        body = client.post(CLAIM, json=_claim()).json()
        assert body["kind"] == "watch"
        assert body["owner_username"] == "sam"
        assert body["registered_by"] == "paired"
        assert body["last_ip_address"] == "192.0.2.105"
        # ...and it shows up in that user's own device list.
        mine = client.get("/api/user-panel/devices").json()
        assert [d["device_key"] for d in mine] == ["esphome:744dbd2c9728"]

    def test_the_firmware_version_is_recorded(self, client: TestClient):
        assert client.post(CLAIM, json=_claim(app_version="1.2.0")).json()["app_version"] == "1.2.0"

    def test_a_screenless_device_is_adopted_not_paired(self, client: TestClient):
        body = client.post(CLAIM, json=_claim(device_key="esphome:aa", kind="assistant", verified=False)).json()
        assert body["registered_by"] == "adopted"

    def test_someone_elses_device_moves_only_with_the_code(self, client: TestClient):
        client.post(CLAIM, json=_claim(owner_username="kate"))
        refused = client.post(CLAIM, json=_claim(owner_username="sam", verified=False))
        assert refused.status_code == 409
        assert "kate" in refused.json()["detail"]
        moved = client.post(CLAIM, json=_claim(owner_username="sam", verified=True))
        assert moved.status_code == 200
        assert moved.json()["owner_username"] == "sam"

    def test_a_phone_cannot_be_claimed(self, client: TestClient):
        assert client.post(REGISTER, json=_phone_payload()).status_code == 200
        resp = client.post(CLAIM, json=_claim(device_key="phone-abc12345"))
        assert resp.status_code == 409

    def test_a_tablet_cannot_be_claimed(self, client: TestClient):
        assert client.post(REGISTER, json=_phone_payload(form_factor="tablet")).status_code == 200
        resp = client.post(CLAIM, json=_claim(device_key="phone-abc12345"))
        assert resp.status_code == 409
        assert resp.json()["detail"] == "This device key belongs to a tablet"  # its real kind

    @pytest.mark.parametrize("kind", ["phone", "tablet"])
    def test_a_mobile_kind_is_not_claimable(self, client: TestClient, kind: str):
        assert client.post(CLAIM, json=_claim(kind=kind)).status_code == 422

    def test_unknown_owner_is_an_error(self, client: TestClient):
        assert client.post(CLAIM, json=_claim(owner_username="nobody")).status_code == 404

    def test_claim_requires_the_internal_secret(self, session: Session):
        client = _client(session, "sam")
        app.dependency_overrides.pop(require_internal, None)
        try:
            resp = client.post(CLAIM, json=_claim())
            assert resp.status_code in (401, 403)
        finally:
            app.dependency_overrides = {}


class TestBatteryReports:
    """Battery telemetry is shown back: the latest report on each device, a
    history, and the reported firmware version kept current."""

    def _watch(self, client: TestClient) -> str:
        client.post(REGISTER, json=_phone_payload())
        return "phone-abc12345"

    def _report(self, client, key, **extra):
        return client.post("/api/user-panel/devices/telemetry",
                           json={"device_key": key, "app_version": "1.4.1",
                                 "events": [{"event": "battery", "extra": extra}]})

    def test_the_device_list_carries_the_latest_battery(self, client: TestClient):
        key = self._watch(client)
        self._report(client, key, pct=80.0, usb=False, cell_v=3.4)
        self._report(client, key, pct=79.0, usb=False, cell_v=3.39)
        device = next(d for d in client.get("/api/user-panel/devices").json() if d["device_key"] == key)
        assert device["battery"]["pct"] == 79.0 and device["battery"]["usb"] is False
        assert device["app_version"] == "1.4.1"

    def test_charging_has_no_percentage(self, client: TestClient):
        key = self._watch(client)
        self._report(client, key, usb=True, sense_v=4.47)
        device = next(d for d in client.get("/api/user-panel/devices").json() if d["device_key"] == key)
        assert device["battery"]["usb"] is True and device["battery"]["pct"] is None

    def test_history_is_oldest_first_and_owner_only(self, client: TestClient, session: Session):
        key = self._watch(client)
        for pct in (90.0, 85.0, 80.0):
            self._report(client, key, pct=pct, usb=False)
        history = client.get(f"/api/user-panel/devices/{key}/battery?hours=24").json()
        assert [h["pct"] for h in history] == [90.0, 85.0, 80.0]
        assert login(session, "kate").get(f"/api/user-panel/devices/{key}/battery").status_code == 403
        assert login(session, "alex").get(f"/api/user-panel/devices/{key}/battery").status_code == 200

    def test_old_reports_are_pruned(self, client: TestClient, session: Session):
        key = self._watch(client)
        session.add(DeviceEvent(device_key=key, username="sam", event="battery", extra="{}",
                                at="2020-01-01T00:00:00"))
        session.commit()
        self._report(client, key, pct=50.0, usb=False)
        session.expire_all()
        left = session.exec(select(DeviceEvent).where(DeviceEvent.event == "battery")).all()
        assert len(left) == 1 and not left[0].at.startswith("2020")


def test_internal_owned_devices_lists_a_persons_phones_and_tablets(client: TestClient, session: Session):
    assert client.post(REGISTER, json=_phone_payload(device_key="phone-abc12345")).status_code == 200
    assert client.post(REGISTER, json=_phone_payload(device_key="tablet-xyz98765", form_factor="tablet")).status_code == 200
    session.add(Device(device_key="assistant-kitchen-1", kind="assistant", registered_by="admin", owner_username="sam"))
    session.commit()

    owned = client.get("/api/internal/owned-devices/sam").json()["devices"]
    assert sorted(owned) == ["phone-abc12345", "tablet-xyz98765"]
    assert client.get("/api/internal/owned-devices/kate").json()["devices"] == []


def test_internal_device_registered(client: TestClient, session: Session):
    client.post(REGISTER, json=_phone_payload(device_key="phone-abc12345"))
    assert client.get("/api/internal/device-registered/phone-abc12345").json() == {
        "registered": True,
        "owner": "sam",
        "build_channel": "stable",
        "kind": "phone",
    }
    assert client.get("/api/internal/device-registered/never-seen-key-01").json()["registered"] is False


def test_a_parent_signing_in_on_a_childs_tablet_does_not_take_it_over(client: TestClient, session: Session):
    for name, role in (("alex", "father"), ("kid", "child"), ("kate", "adult_child")):
        user = session.exec(select(User).where(User.username == name)).first() or _make_user(session, name)
        user.family_role = role
        session.add(user)
    session.commit()
    login(session, "kid").post(REGISTER, json=_phone_payload(device_key="kid-tablet-00000001", form_factor="tablet"))

    # The father signs in on it to set it up: it stays the child's.
    assert login(session, "alex").post(REGISTER, json=_phone_payload(device_key="kid-tablet-00000001", form_factor="tablet")).status_code == 200
    session.expire_all()
    assert session.exec(select(Device).where(Device.device_key == "kid-tablet-00000001")).first().owner_username == "kid"

    # Anyone who is not the child's parent still takes over a self-registered device, as before.
    login(session, "kate").post(REGISTER, json=_phone_payload(device_key="kid-tablet-00000001", form_factor="tablet"))
    session.expire_all()
    assert session.exec(select(Device).where(Device.device_key == "kid-tablet-00000001")).first().owner_username == "kate"
    app.dependency_overrides = {}


class TestDeviceManager:
    """The gateway hands out the family PC installer only to a device manager."""

    def test_an_admin_manages_devices(self, session):
        c = _client(session, "alex")
        try:
            assert c.get("/api/user-panel/device-manager").json() == {"can_manage": True}
        finally:
            app.dependency_overrides = {}

    def test_a_member_does_not(self, session):
        c = _client(session, "sam")
        try:
            assert c.get("/api/user-panel/device-manager").json() == {"can_manage": False}
        finally:
            app.dependency_overrides = {}

    def test_a_pcs_own_key_never_does(self, session):
        c = _client(session, "alex")
        try:
            raw = "wg_" + "a" * 48
            session.add(Device(device_key="windows-test-guid", kind="windows-pc", registered_by="self",
                               owner_username="alex", agent_key_hash=main.digest_secret(raw)))
            session.commit()
            r = c.get("/api/user-panel/device-manager", headers={"Authorization": f"Bearer {raw}"})
            assert r.json() == {"can_manage": False}
        finally:
            app.dependency_overrides = {}


class TestMintingAgentKeys:
    """Only a person's own credential mints a PC's agent key; a PC's key never does, whoever owns the PC."""

    def _parent_pc(self, session: Session) -> str:
        parent = session.exec(select(User).where(User.username == "kate")).first()
        parent.family_role = "father"
        session.add(parent)
        raw = "wg_" + "b" * 48
        session.add(Device(device_key="windows-parent-pc", kind="windows-pc", registered_by="self",
                           owner_username="kate", agent_key_hash=main.digest_secret(raw)))
        session.add(Device(device_key="windows-other-pc", kind="windows-pc", registered_by="self",
                           owner_username="sam"))
        session.commit()
        return raw

    def test_a_parents_pc_key_is_refused_with_a_clear_403(self, session):
        c = _client(session, "alex")
        try:
            raw = self._parent_pc(session)
            # The real auth path: the agent key authenticates as the PC's (parent) owner.
            app.dependency_overrides.pop(require_api_key, None)
            r = c.post("/api/user-panel/devices/windows-other-pc/agent-key", headers={"Authorization": f"Bearer {raw}"})
            assert r.status_code == 403
            assert "device agent key cannot mint" in r.json()["detail"]
            other = session.exec(select(Device).where(Device.device_key == "windows-other-pc")).first()
            session.refresh(other)
            assert not other.agent_key_hash
        finally:
            app.dependency_overrides = {}

    def test_the_parent_signed_in_as_themselves_may_mint(self, session):
        c = _client(session, "kate")
        try:
            self._parent_pc(session)
            r = c.post("/api/user-panel/devices/windows-other-pc/agent-key", headers={"Authorization": "Bearer user-key"})
            assert r.status_code == 200, r.text
            assert r.json()["agent_key"].startswith("wg_")
        finally:
            app.dependency_overrides = {}
