"""Admin device identity: merging duplicates, deleting a device, and suggestions.

The rules pinned here are the ones that make a destructive admin tool safe:
a merge keeps the chosen identity and moves every reference in one transaction,
a mismatch is refused rather than guessed at, a delete is explicit and keeps an
audit trail, and a suggestion never changes anything by itself.
"""
import asyncio
import json
from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, select

import services.identity.device_identity as device_identity
import services.identity.main as main
from services.identity.models import (
    AssistantConversation,
    AuditEvent,
    CapabilityInventory,
    Device,
    DeviceEvent,
    GuardUnlockRequest,
    UnifiedPushRegistration,
)
from services.identity.tests.test_user_panel_devices import _client
from services.identity.tests.test_user_panel_devices import session_fixture as session_fixture


def _device(session: Session, key: str, **over) -> Device:
    device = Device(
        device_key=key,
        kind=over.pop("kind", "phone"),
        label=over.pop("label", ""),
        owner_username=over.pop("owner_username", "sam"),
        registered_by="self",
        manufacturer=over.pop("manufacturer", "Google"),
        model=over.pop("model", "Pixel 7"),
        os_version=over.pop("os_version", "14"),
        capabilities=json.dumps(over.pop("capabilities", {})),
        entity_ids=json.dumps(over.pop("entity_ids", [])),
        **over,
    )
    session.add(device)
    session.commit()
    session.refresh(device)
    return device


def _event(session: Session, key: str, event: str = "app_open") -> DeviceEvent:
    row = DeviceEvent(device_key=key, username="sam", event=event, extra="{}")
    session.add(row)
    session.commit()
    return row


def _push(session: Session, key: str, topic: str) -> UnifiedPushRegistration:
    row = UnifiedPushRegistration(
        username="sam", device_id=key, app="jarvis", token=f"token-{topic}", topic=topic,
    )
    session.add(row)
    session.commit()
    return row


class TestMerge:
    def test_every_reference_moves_and_the_merge_row_is_gone(self, session: Session):
        _device(session, "keep-phone", capabilities={"guard": True}, entity_ids=["sensor.old"])
        _device(
            session, "merge-phone", kind="tablet", label="Fire tablet", room="Kitchen",
            owner_username="sam", hardware_id="mac:aa:bb:cc:dd:ee:ff",
            capabilities={"guard": False, "camera": True},
        )
        event = _event(session, "merge-phone")
        cap = CapabilityInventory(device_key="merge-phone", capabilities="{}")
        unlock = GuardUnlockRequest(
            username="sam", device_key="merge-phone", device_kind="tablet",
            minutes_asked=10, expires_at=(datetime.now() + timedelta(minutes=10)).isoformat(),
        )
        conversation = AssistantConversation(username="sam", device_key="merge-phone")
        session.add_all([cap, unlock, conversation])
        session.commit()

        client = _client(session, "alex")
        resp = client.post("/api/admin/devices/merge", json={"keep_key": "keep-phone", "merge_key": "merge-phone"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["device_key"] == "keep-phone"
        assert body["kind"] == "phone"
        assert body["label"] == "Fire tablet"
        assert body["room"] == "Kitchen"
        assert body["hardware_id"] == "mac:aa:bb:cc:dd:ee:ff"
        assert body["capabilities"] == {"guard": True, "camera": True}
        assert body["entity_ids"] == ["sensor.old"]

        session.expire_all()
        assert session.exec(select(Device).where(Device.device_key == "merge-phone")).first() is None
        assert session.get(DeviceEvent, event.id).device_key == "keep-phone"
        assert session.get(CapabilityInventory, cap.id).device_key == "keep-phone"
        assert session.get(GuardUnlockRequest, unlock.id).device_key == "keep-phone"
        assert session.get(AssistantConversation, conversation.id).device_key == "keep-phone"
        assert session.get(GuardUnlockRequest, unlock.id).device_kind == "phone"

        merged_event = session.exec(
            select(DeviceEvent).where(DeviceEvent.device_key == "keep-phone", DeviceEvent.event == "merged")
        ).first()
        assert merged_event is not None
        extra = json.loads(merged_event.extra)
        assert extra["merged_device_key"] == "merge-phone"
        assert extra["device"]["device_key"] == "merge-phone"
        assert "name" in extra["filled"]
        audit = session.exec(select(AuditEvent).where(AuditEvent.action == "device.merge")).first()
        assert audit is not None and audit.actor == "alex"

    def test_a_failure_mid_merge_rolls_everything_back(self, session: Session, monkeypatch):
        _device(session, "keep-phone")
        _device(session, "merge-phone")
        _event(session, "merge-phone")

        def boom(*_args, **_kwargs):
            raise RuntimeError("audit is down")

        monkeypatch.setattr(device_identity.audit, "record", boom)
        with pytest.raises(RuntimeError):
            device_identity.merge_devices(session, "keep-phone", "merge-phone", actor="alex")
        session.expire_all()
        assert session.exec(select(Device).where(Device.device_key == "keep-phone")).first() is not None
        assert session.exec(select(Device).where(Device.device_key == "merge-phone")).first() is not None
        assert session.exec(select(DeviceEvent).where(DeviceEvent.device_key == "merge-phone")).first() is not None

    def test_non_admin_is_refused(self, session: Session):
        _device(session, "keep-phone")
        _device(session, "merge-phone")
        resp = _client(session, "sam").post(
            "/api/admin/devices/merge", json={"keep_key": "keep-phone", "merge_key": "merge-phone"}
        )
        assert resp.status_code == 403

    def test_incompatible_kinds_are_refused(self, session: Session):
        _device(session, "keep-phone")
        _device(session, "merge-light", kind="light", owner_username=None)
        resp = _client(session, "alex").post(
            "/api/admin/devices/merge", json={"keep_key": "keep-phone", "merge_key": "merge-light"}
        )
        assert resp.status_code == 409
        assert session.exec(select(Device).where(Device.device_key == "merge-light")).first() is not None

    def test_phone_and_tablet_may_merge(self, session: Session):
        _device(session, "keep-phone")
        _device(session, "merge-tablet", kind="tablet")
        resp = _client(session, "alex").post(
            "/api/admin/devices/merge", json={"keep_key": "keep-phone", "merge_key": "merge-tablet"}
        )
        assert resp.status_code == 200

    def test_missing_device_is_refused(self, session: Session):
        _device(session, "keep-phone")
        resp = _client(session, "alex").post(
            "/api/admin/devices/merge", json={"keep_key": "keep-phone", "merge_key": "nope"}
        )
        assert resp.status_code == 404

    def test_the_merged_devices_push_registrations_are_removed(self, session: Session):
        keep = _device(session, "keep-phone")
        merge = _device(session, "merge-phone")
        kept_push = _push(session, "keep-phone", "upkeep")
        _push(session, "merge-phone", "upmerge")

        # The admin is told the dead endpoints go before they confirm.
        moves = device_identity._moves(session, keep, merge)
        assert "1 push registration removed" in moves

        resp = _client(session, "alex").post(
            "/api/admin/devices/merge", json={"keep_key": "keep-phone", "merge_key": "merge-phone"}
        )
        assert resp.status_code == 200, resp.text
        session.expire_all()
        remaining = session.exec(
            select(UnifiedPushRegistration).where(
                UnifiedPushRegistration.device_id.in_(["keep-phone", "merge-phone"])
            )
        ).all()
        assert [row.id for row in remaining] == [kept_push.id]


class TestDelete:
    def test_the_key_is_revoked_and_references_are_removed(self, session: Session):
        _device(session, "old-phone", agent_key_hash="hash", agent_key_created_at="then")
        _event(session, "old-phone")
        session.add(CapabilityInventory(device_key="old-phone", capabilities="{}"))
        session.add(GuardUnlockRequest(
            username="sam", device_key="old-phone", minutes_asked=5,
            expires_at=(datetime.now() + timedelta(minutes=5)).isoformat(),
        ))
        conversation = AssistantConversation(username="sam", device_key="old-phone")
        session.add(conversation)
        session.commit()

        resp = _client(session, "alex").delete("/api/admin/devices/old-phone?confirm=true")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "deleted"
        assert body["agent_key_revoked"] is True
        session.expire_all()
        assert session.exec(select(Device).where(Device.device_key == "old-phone")).first() is None
        assert session.exec(select(DeviceEvent).where(DeviceEvent.device_key == "old-phone")).all() == []
        assert session.exec(select(CapabilityInventory).where(CapabilityInventory.device_key == "old-phone")).all() == []
        assert session.exec(select(GuardUnlockRequest).where(GuardUnlockRequest.device_key == "old-phone")).all() == []
        assert session.get(AssistantConversation, conversation.id).device_key is None
        assert session.exec(select(AuditEvent).where(AuditEvent.action == "device.delete")).first() is not None

    def test_confirmation_is_required(self, session: Session):
        _device(session, "old-phone")
        resp = _client(session, "alex").delete("/api/admin/devices/old-phone")
        assert resp.status_code == 400
        assert session.exec(select(Device).where(Device.device_key == "old-phone")).first() is not None

    def test_non_admin_is_refused(self, session: Session):
        _device(session, "old-phone")
        resp = _client(session, "sam").delete("/api/admin/devices/old-phone?confirm=true")
        assert resp.status_code == 403
        assert session.exec(select(Device).where(Device.device_key == "old-phone")).first() is not None

    def test_an_archived_device_can_be_deleted_too(self, session: Session):
        _device(session, "archived-phone", archived_at="2025-01-01T00:00:00")
        resp = _client(session, "alex").delete("/api/admin/devices/archived-phone?confirm=true")
        assert resp.status_code == 200

    def test_its_push_registrations_are_removed_and_counted(self, session: Session):
        _device(session, "old-phone")
        _device(session, "other-phone")
        _push(session, "old-phone", "upold")
        other_push = _push(session, "other-phone", "upother")

        resp = _client(session, "alex").delete("/api/admin/devices/old-phone?confirm=true")
        assert resp.status_code == 200, resp.text
        assert resp.json()["push_registrations"] == 1
        session.expire_all()
        remaining = session.exec(select(UnifiedPushRegistration)).all()
        assert [row.id for row in remaining] == [other_push.id]


class TestDuplicates:
    def test_the_same_hardware_id_is_a_high_confidence_pair(self, session: Session):
        _device(session, "old", hardware_id="mac:aa:bb:cc:dd:ee:ff", last_seen_at="2026-01-01T00:00:00")
        _device(session, "new", hardware_id="mac:aa:bb:cc:dd:ee:ff", last_seen_at="2026-02-01T00:00:00")
        pairs = device_identity.duplicate_pairs(session)
        assert len(pairs) == 1
        assert pairs[0]["confidence"] == "high"
        assert pairs[0]["keep"].device_key == "new"
        assert pairs[0]["merge"].device_key == "old"

    def test_fireos_to_lineageos_is_suggested_even_with_a_truncated_manufacturer(self, session: Session):
        """The real #7/#23 case: same KFTRWI tablet, FireOS then LineageOS."""
        _device(
            session, "amazon-fire", kind="tablet", manufacturer="Amazon", model="KFTRWI",
            os_version="9", owner_username="sam", first_seen_at="2025-01-01T00:00:00",
            last_seen_at="2026-11-25T10:00:00",
        )
        _device(
            session, "lineage-fire", kind="tablet", manufacturer="AMAZO", model="KFTRWI",
            os_version="17", owner_username="sam", first_seen_at="2026-11-25T12:00:00",
            last_seen_at="2026-11-25T20:00:00",
        )
        pairs = device_identity.duplicate_pairs(session)
        assert len(pairs) == 1
        pair = pairs[0]
        assert pair["confidence"] == "medium"
        assert pair["keep"].device_key == "lineage-fire"
        assert pair["merge"].device_key == "amazon-fire"
        assert "AMAZO" in pair["reason"] or "same" in pair["reason"]

    def test_two_owners_with_the_same_model_are_not_a_pair(self, session: Session):
        _device(session, "sams-phone", owner_username="sam", model="Pixel 7", last_seen_at="2026-01-01T00:00:00")
        _device(session, "kates-phone", owner_username="kate", model="Pixel 7", first_seen_at="2026-01-01T03:00:00")
        assert device_identity.duplicate_pairs(session) == []

    def test_two_phones_seen_far_apart_are_not_a_pair(self, session: Session):
        _device(session, "one", last_seen_at="2025-01-01T00:00:00")
        _device(session, "two", first_seen_at="2026-01-01T00:00:00")
        assert device_identity.duplicate_pairs(session) == []

    def test_the_route_returns_suggestions(self, session: Session):
        _device(session, "one", hardware_id="mac:aa:bb:cc:dd:ee:ff")
        _device(session, "two", hardware_id="mac:aa:bb:cc:dd:ee:ff")
        resp = _client(session, "alex").get("/api/admin/devices/duplicates")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["pairs"]) == 1
        assert body["pairs"][0]["reason"]
        assert body["pairs"][0]["moves"]


class TestMacIdentity:
    def test_normalise_mac(self):
        assert device_identity.normalize_mac("AA-BB-CC-DD-EE-FF") == "mac:aa:bb:cc:dd:ee:ff"
        assert device_identity.normalize_mac("not a mac") is None
        assert device_identity.normalize_mac("00:00:00:00:00:00") is None

    @pytest.mark.parametrize("address", ["192.168.1.5", "10.0.0.9", "172.16.4.2", "fd00::1"])
    def test_private_lan_addresses(self, address):
        assert device_identity.is_private_lan_ip(address)

    @pytest.mark.parametrize("address", ["8.8.8.8", "127.0.0.1", None, "garbage"])
    def test_not_private_lan_addresses(self, address):
        assert not device_identity.is_private_lan_ip(address)

    def test_mac_is_found_from_a_device_tracker(self):
        states = [
            {"entity_id": "device_tracker.other", "attributes": {"ip": "192.168.1.9", "mac": "11:11:11:11:11:11"}},
            {"entity_id": "device_tracker.fire", "attributes": {"ip_address": "192.168.1.5", "mac": "AA:BB:CC:DD:EE:FF"}},
        ]
        assert device_identity.mac_for_ip(states, "192.168.1.5") == "mac:aa:bb:cc:dd:ee:ff"
        assert device_identity.mac_for_ip(states, "192.168.1.6") is None
        assert device_identity.mac_for_ip(None, "192.168.1.5") is None

    def test_hardware_id_lookup_is_skipped_without_ha(self, session: Session, monkeypatch):
        async def no_states(_session):
            return None

        monkeypatch.setattr(main, "_ha_states", no_states)
        assert asyncio.run(main._hardware_id_for_ip(session, "192.168.1.5")) is None

    def test_registration_stores_the_mac_when_ha_knows_the_ip(self, session: Session, monkeypatch):
        async def fake(_session, _ip):
            return "mac:aa:bb:cc:dd:ee:ff"

        monkeypatch.setattr(main, "_hardware_id_for_ip", fake)
        resp = _client(session, "sam").post(
            "/api/user-panel/devices/register",
            json={"device_key": "phone-mac00001", "model": "Pixel 7", "manufacturer": "Google"},
            headers={"x-forwarded-for": "192.168.1.5", "x-internal-secret": main.INTERNAL_SECRET},
        )
        assert resp.status_code == 200
        assert resp.json()["hardware_id"] == "mac:aa:bb:cc:dd:ee:ff"
