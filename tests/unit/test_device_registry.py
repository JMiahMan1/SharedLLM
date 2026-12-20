from services.common.device_registry import (
    CANONICAL_FIELDS,
    canonical_fields,
    canonical_record,
    merged_view,
    normalize_mac,
    preference_fields,
)


def test_normalize_mac_accepts_common_forms():
    assert normalize_mac("AA:BB:CC:DD:EE:FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("aa-bb-cc-dd-ee-ff") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("aabb.ccdd.eeff") == "aa:bb:cc:dd:ee:ff"


def test_normalize_mac_rejects_garbage():
    for bad in ("", "nope", "aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee:ff:00", "gg:hh:ii:jj:kk:ll"):
        try:
            normalize_mac(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad!r}")


def test_canonical_fields_maps_hub_spellings():
    # HomeHub preference store uses name/user_id/device_type; canonical uses alias/owner/kind.
    rec = {
        "mac": "AA-BB-CC-00-11-22",
        "name": "Kitchen sensor",
        "user_id": "person-a",
        "device_type": "iot",
        "last_seen": 123.0,
    }
    out = canonical_fields(rec)
    assert out["mac"] == "aa:bb:cc:00:11:22"
    assert out["alias"] == "Kitchen sensor"
    assert out["owner"] == "person-a"
    assert out["kind"] == "iot"
    assert out["last_seen"] == 123.0


def test_preference_fields_defaults_match_contract():
    assert preference_fields({}) == {
        "notify_on_arrival": True,
        "notify_on_departure": True,
        "email_on_arrival": False,
        "email_on_departure": True,
    }
    assert preference_fields({"notify_on_arrival": False, "email_on_departure": False}) == {
        "notify_on_arrival": False,
        "notify_on_departure": True,
        "email_on_arrival": False,
        "email_on_departure": False,
    }


def test_merged_view_prefers_canonical_identity_but_keeps_prefs():
    canonical = {
        "mac": "aa:bb:cc:00:11:22",
        "alias": "Router name",
        "kind": "laptop",
        "owner": "owner-1",
        "make": "ExampleCo",
        "model": "Model X",
        "os": "OS",
        "first_seen": 10.0,
        "last_seen": 20.0,
        "private_mac": False,
    }
    prefs = {
        "mac": "aa:bb:cc:00:11:22",
        "name": "Friendly label",
        "user_id": "person-b",
        "device_type": "phone",
        "notify_on_arrival": False,
        "notify_on_departure": True,
        "email_on_arrival": True,
        "email_on_departure": False,
    }
    view = merged_view(canonical, prefs)
    # Canonical identity wins.
    assert view["mac"] == "aa:bb:cc:00:11:22"
    assert view["device_id"] == "aa:bb:cc:00:11:22"
    assert view["alias"] == "Router name"
    assert view["kind"] == "laptop"
    assert view["owner"] == "owner-1"
    # Compatibility labels exposed for existing consumers.
    assert view["name"] == "Router name"
    assert view["user_id"] == "owner-1"
    assert view["device_type"] == "laptop"
    # Preferences preserved.
    assert view["notify_on_arrival"] is False
    assert view["email_on_arrival"] is True
    assert view["email_on_departure"] is False


def test_merged_view_falls_back_to_pref_labels_when_canonical_missing():
    view = merged_view(
        {"mac": "aa:bb:cc:00:11:22"},
        {"name": "My phone", "user_id": "u1", "device_type": "phone"},
    )
    assert view["name"] == "My phone"
    assert view["user_id"] == "u1"
    assert view["device_type"] == "phone"


def test_canonical_record_drops_preference_only_fields():
    rec = {
        "mac": "aa:bb:cc:00:11:22",
        "alias": "Device",
        "owner": "u1",
        "kind": "phone",
        "notify_on_arrival": False,
        "email_on_departure": True,
        "name": "should not leak as canonical name field",
    }
    out = canonical_record(rec)
    assert set(out).issubset(set(CANONICAL_FIELDS))
    assert "notify_on_arrival" not in out
    assert "email_on_departure" not in out
    assert out["alias"] == "Device"
