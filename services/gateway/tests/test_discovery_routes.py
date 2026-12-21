"""Devices > New devices: admins only, the hub reached with the internal secret, its answers passed through."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services import config
from services.gateway import discovery_routes
from services.gateway import main as gateway_main
from services.gateway.main import app

ADMIN = {"Authorization": "Bearer admin-key"}
KID = {"Authorization": "Bearer kid-key"}

FINDING = {"id": "esphome:aabbccddee01", "integration": "esphome", "label": "ESPHome", "name": "Porch Bulb",
           "host": "192.0.2.34", "new": True, "adoptable": True, "needs": [{"key": "noise_psk"}]}


@pytest.fixture
def hub(monkeypatch):
    seen = []
    answers = {}

    async def admin(request):
        auth = request.headers.get("Authorization")
        if auth == "Bearer admin-key":
            return "parent"
        raise HTTPException(status_code=403 if auth else 401, detail="Admin only")

    async def call(method, path, *, params=None, json=None, timeout=None, request=None):
        seen.append((method, path, params, json))
        return answers.get(path, (200, {"devices": [FINDING], "last_scan": {}}))

    monkeypatch.setattr(gateway_main, "_require_admin", admin)
    monkeypatch.setattr(discovery_routes, "_hub", call)
    return seen, answers


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("verb,path", [
    ("get", "/api/homehub/discovered"), ("post", "/api/homehub/discovered/scan"),
    ("post", "/api/homehub/discovered/esphome:aabbccddee01/adopt"),
    ("post", "/api/homehub/discovered/esphome:aabbccddee01/ignore"),
    ("post", "/api/homehub/matter/commission"),
    ("get", "/api/homehub/matter/settings"), ("put", "/api/homehub/matter/wifi"), ("delete", "/api/homehub/matter/wifi"),
])
def test_only_admins_reach_discovery(client, hub, verb, path):
    seen, _ = hub
    assert getattr(client, verb)(path, headers=KID).status_code == 403
    assert getattr(client, verb)(path).status_code == 401
    assert seen == []


def test_listing_and_new_only(client, hub):
    seen, _ = hub
    assert client.get("/api/homehub/discovered", headers=ADMIN).json()["devices"][0]["id"] == FINDING["id"]
    client.get("/api/homehub/discovered?new=true", headers=ADMIN)
    assert seen[0][2] is None and seen[1][2] == {"new": "1"}


def test_adopt_passes_input_and_the_needs_input_answer(client, hub):
    seen, answers = hub
    answers["/hub/discovered/esphome:aabbccddee01/adopt"] = (
        200, {"status": "needs_input", "message": "enter its key", "needs": [{"key": "noise_psk"}]})
    body = {"name": "Porch", "input": {"noise_psk": "made-up"}}
    resp = client.post("/api/homehub/discovered/esphome:aabbccddee01/adopt", headers=ADMIN, json=body)
    assert resp.status_code == 200 and resp.json()["status"] == "needs_input"
    assert seen[-1] == ("POST", "/hub/discovered/esphome:aabbccddee01/adopt", None, body)


def test_hub_refusals_keep_their_status_and_words(client, hub):
    _, answers = hub
    answers["/hub/discovered/samsungtv:x1/adopt"] = (501, {"status": "unsupported",
                                                           "message": "Needs accepting on the TV"})
    resp = client.post("/api/homehub/discovered/samsungtv:x1/adopt", headers=ADMIN, json={})
    assert resp.status_code == 501 and resp.json()["detail"] == "Needs accepting on the TV"
    answers["/hub/discovered/scan"] = (500, None)
    assert client.post("/api/homehub/discovered/scan", headers=ADMIN).status_code == 502


def test_ignore_and_commission(client, hub):
    seen, _ = hub
    client.post("/api/homehub/discovered/esphome:aabbccddee01/ignore", headers=ADMIN, json={"ignored": False})
    assert seen[-1][3] == {"ignored": False}
    assert client.post("/api/homehub/matter/commission", headers=ADMIN, json={"code": " "}).status_code == 400
    client.post("/api/homehub/matter/commission", headers=ADMIN, json={"code": "34970112332", "name": "Lamp"})
    assert seen[-1] == ("POST", "/hub/matter/commission", None, {"code": "34970112332", "name": "Lamp"})


def test_bluetooth_commissioning_and_the_household_wifi_pass_through(client, hub):
    seen, answers = hub
    body = {"code": "34970112332", "method": "ble", "session": "s1", "wifi_ssid": "ExampleNet",
            "wifi_password": "made-up-passphrase"}
    answers["/hub/matter/commission"] = (200, {"status": "pending", "session": "s1", "step": "matter_ble_commission"})
    assert client.post("/api/homehub/matter/commission", headers=ADMIN, json=body).json()["status"] == "pending"
    assert seen[-1][3] == body
    # Unknown keys are refused (never silently dropped).
    assert client.post("/api/homehub/matter/commission", headers=ADMIN, json={**body, "extra": "dropped"}).status_code == 400
    answers["/hub/matter/commission"] = (409, {"status": "error", "message": "No household Wi-Fi is set"})
    resp = client.post("/api/homehub/matter/commission", headers=ADMIN, json=body)
    assert resp.status_code == 409 and resp.json()["detail"] == "No household Wi-Fi is set"

    answers["/hub/matter/settings"] = (200, {"bluetooth": {"enabled": True}, "wifi": {"configured": False}})
    assert client.get("/api/homehub/matter/settings", headers=ADMIN).json()["bluetooth"]["enabled"] is True
    assert client.put("/api/homehub/matter/wifi", headers=ADMIN,
                      json={"ssid": "ExampleNet", "password": "made-up-passphrase", "other": 1}).status_code == 400
    client.put("/api/homehub/matter/wifi", headers=ADMIN, json={"ssid": "ExampleNet", "password": "made-up-passphrase"})
    assert seen[-1] == ("PUT", "/hub/matter/wifi", None, {"ssid": "ExampleNet", "password": "made-up-passphrase"})
    client.delete("/api/homehub/matter/wifi", headers=ADMIN)
    assert seen[-1][:2] == ("DELETE", "/hub/matter/wifi")


def test_odd_ids_never_reach_the_hub(client, hub):
    seen, _ = hub
    assert client.post("/api/homehub/discovered/BAD%20ID/adopt", headers=ADMIN, json={}).status_code == 404
    assert seen == []


async def test_the_hub_is_called_with_the_internal_secret(monkeypatch):
    sent = {}

    class Resp:
        status = 200

        async def json(self, content_type=None):
            return {"devices": []}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Client:
        def request(self, method, url, **kw):
            sent.update(method=method, url=url, **kw)
            return Resp()

    class Shared:
        async def __aenter__(self):
            return Client()

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: Shared())
    monkeypatch.setattr(discovery_routes, "INTERNAL_SECRET", "made-up-secret")
    status, body = await discovery_routes._hub("GET", "/hub/discovered")
    assert status == 200 and body == {"devices": []}
    assert sent["url"] == f"{config.HOMEHUB_URL}/hub/discovered"
    assert sent["headers"]["Authorization"] == "Bearer made-up-secret"
    assert "X-Jarvis-Origin" in sent["headers"]


@pytest.mark.parametrize("verb,path", [
    ("get", "/api/homehub/entries"), ("patch", "/api/homehub/entries/e1"), ("delete", "/api/homehub/entries/e1"),
    ("patch", "/api/homehub/devices/d1"), ("delete", "/api/homehub/devices/d1"), ("get", "/api/homehub/flows"),
    ("post", "/api/homehub/flows/samsungtv"), ("get", "/api/homehub/esphome-builder"),
])
def test_only_admins_manage_integrations(client, hub, verb, path):
    seen, _ = hub
    assert getattr(client, verb)(path, headers=KID).status_code == 403
    assert seen == []


def test_integration_management_is_passed_through(client, hub):
    seen, answers = hub
    answers["/hub/entries/e1"] = (502, {"status": "error", "message": "Could not unpair it"})
    resp = client.delete("/api/homehub/entries/e1", headers=ADMIN)
    assert resp.status_code == 502 and resp.json()["detail"] == "Could not unpair it"
    answers["/hub/entries/e1"] = (200, {"status": "removed"})
    client.delete("/api/homehub/entries/e1?force=true", headers=ADMIN)
    assert seen[-1] == ("DELETE", "/hub/entries/e1", {"force": "1"}, None)
    client.patch("/api/homehub/devices/d1", headers=ADMIN, json={"name_by_user": "Den TV", "area_id": "den"})
    assert seen[-1] == ("PATCH", "/hub/devices/d1", None, {"name_by_user": "Den TV", "area_id": "den"})
    client.patch("/api/homehub/entries/e1", headers=ADMIN, json={"data": {"host": "192.0.2.5"}})
    assert seen[-1][3] == {"data": {"host": "192.0.2.5"}}
    assert client.delete("/api/homehub/devices/bad%20id", headers=ADMIN).status_code == 404


def test_pairing_sessions_pass_through(client, hub):
    seen, answers = hub
    answers["/hub/flows/samsungtv"] = (200, {"status": "pending", "session": "s1", "message": "Accept on the TV",
                                             "step": "accept_on_tv", "poll_ms": 2000})
    resp = client.post("/api/homehub/flows/samsungtv", headers=ADMIN,
                       json={"host": "192.0.2.70", "input": {"session": "s1"}})
    assert resp.json()["status"] == "pending"
    assert seen[-1] == ("POST", "/hub/flows/samsungtv", None, {"host": "192.0.2.70", "input": {"session": "s1"}})
    answers["/hub/flows/samsungtv"] = (410, {"status": "error", "message": "That pairing has expired"})
    assert client.post("/api/homehub/flows/samsungtv", headers=ADMIN, json={}).status_code == 410
    assert client.post("/api/homehub/flows/Bad-Domain", headers=ADMIN, json={}).status_code == 404


def test_the_builder_link_never_carries_its_login(client, hub):
    _, answers = hub
    answers["/hub/esphome-builder"] = (200, {"configured": True, "url": "http://192.0.2.5:6052/", "state": "loaded",
                                             "password": "leak"})
    body = client.get("/api/homehub/esphome-builder", headers=ADMIN).json()
    assert body == {"configured": True, "url": "http://192.0.2.5:6052/", "state": "loaded"}


# -- the hardware list and the capability index -------------------------------------------------

@pytest.mark.parametrize("verb,path", [
    ("get", "/api/homehub/integrations"), ("get", "/api/homehub/hardware"), ("get", "/api/homehub/hardware/dev1"),
    ("post", "/api/homehub/hardware/dev1/disable"), ("patch", "/api/homehub/entities/light.porch"),
    ("post", "/api/homehub/entries/e1/disable"), ("post", "/api/homehub/entries/e1/reload"),
    ("post", "/api/homehub/entries/e1/sync"), ("post", "/api/homehub/discovered/roku:x1/update-address"),
    ("get", "/api/homehub/capabilities"),
])
def test_only_admins_reach_the_hardware_list(client, hub, verb, path):
    seen, _ = hub
    assert getattr(client, verb)(path, headers=KID).status_code == 403
    assert seen == []


def test_hardware_calls_reach_the_hub(client, hub):
    seen, answers = hub
    answers["/hub/hardware"] = (200, {"devices": [{"id": "dev1"}], "areas": []})
    assert client.get("/api/homehub/hardware", headers=ADMIN).json()["devices"] == [{"id": "dev1"}]
    client.patch("/api/homehub/entities/light.porch", headers=ADMIN, json={"name": "Lamp"})
    assert seen[-1] == ("PATCH", "/hub/entities/light.porch", None, {"name": "Lamp"})
    # A key the route cannot carry is refused by name, never dropped on the floor.
    resp = client.patch("/api/homehub/entities/light.porch", headers=ADMIN, json={"name": "Lamp", "secret": "x"})
    assert resp.status_code == 400 and "secret" in resp.json()["detail"]
    assert seen[-1] == ("PATCH", "/hub/entities/light.porch", None, {"name": "Lamp"})
    client.patch("/api/homehub/entities/camera.yard", headers=ADMIN, json={"rotation": 90})
    assert seen[-1] == ("PATCH", "/hub/entities/camera.yard", None, {"rotation": 90})
    assert client.patch("/api/homehub/entities/not-an-id", headers=ADMIN, json={}).status_code == 404
    assert client.post("/api/homehub/entries/e1/disable", headers=ADMIN, json={"disabled": "yes"}).status_code == 400
    client.post("/api/homehub/entries/e1/disable", headers=ADMIN, json={"disabled": True})
    assert seen[-1] == ("POST", "/hub/entries/e1/disable", None, {"disabled": True})
    client.post("/api/homehub/discovered/roku:x1/update-address", headers=ADMIN)
    assert seen[-1][1] == "/hub/discovered/roku:x1/update-address"
    answers["/hub/entries/e1/sync"] = (409, {"status": "error", "message": "It is not connected"})
    resp = client.post("/api/homehub/entries/e1/sync", headers=ADMIN)
    assert resp.status_code == 409 and resp.json()["detail"] == "It is not connected"


def test_voice_exposure_reaches_the_hub(client, hub):
    seen, _ = hub
    entity_id = "select.echo_test_wake_word_sensitivity"
    client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json={"voice": True})
    assert seen[-1] == ("PATCH", f"/hub/entities/{entity_id}", None, {"voice": True})
    client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json={"voice": False})
    assert seen[-1][3] == {"voice": False}
    client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json={"voice": None})
    assert seen[-1][3] == {"voice": None}


def test_entity_updates_carry_every_known_field(client, hub):
    seen, answers = hub
    entity_id = "select.echo_test_wake_word_sensitivity"
    body = {"voice": True, "name": "Wake word", "area_id": "kitchen", "hidden": False, "labels": ["test"],
            "disabled": False, "rotation": 0, "aliases": ["Echo"]}
    answers[f"/hub/entities/{entity_id}"] = (200, {"entity_id": entity_id, "name": "Wake word",
                                                   "area_id": "kitchen", "hidden_by": None, "disabled_by": None,
                                                   "labels": ["test"], "aliases": ["Echo"], "rotation": 0,
                                                   "voice": {"exposed": True, "default": True, "chosen": True}})
    assert client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json=body).status_code == 200
    assert seen[-1] == ("PATCH", f"/hub/entities/{entity_id}", None, body)


def test_a_setting_the_route_cannot_carry_is_refused(client, hub):
    seen, _ = hub
    entity_id = "select.echo_test_wake_word_sensitivity"
    resp = client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json={"secret": "x"})
    assert resp.status_code == 400 and "secret" in resp.json()["detail"]
    assert client.patch("/api/homehub/devices/d1", headers=ADMIN, json={"evil": 1}).status_code == 400
    assert client.patch("/api/homehub/entries/e1", headers=ADMIN, json={"evil": 1}).status_code == 400
    assert client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json={}).status_code == 400
    assert seen == []


def test_a_setting_the_hub_did_not_keep_is_never_a_plain_success(client, hub):
    _, answers = hub
    entity_id = "select.echo_test_wake_word_sensitivity"
    # The hub answered, but its readback still shows the old exposure: the change did not happen.
    answers[f"/hub/entities/{entity_id}"] = (200, {"entity_id": entity_id,
                                                   "voice": {"exposed": False, "default": False, "chosen": False}})
    resp = client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json={"voice": True})
    assert resp.status_code == 409
    assert resp.json()["not_kept"] == ["voice"]
    assert resp.json()["readback"]["voice"]["exposed"] is False
    # Half of a bulk change kept: the answer says which key did not stick, and still carries the readback.
    answers[f"/hub/entities/{entity_id}"] = (200, {"entity_id": entity_id, "name": "Wake word",
                                                   "voice": {"exposed": False}})
    body = {"name": "Wake word", "voice": True}
    resp = client.patch(f"/api/homehub/entities/{entity_id}", headers=ADMIN, json=body)
    assert resp.status_code == 200
    assert resp.json()["not_kept"] == ["voice"] and resp.json()["name"] == "Wake word"


def test_entry_options_have_their_own_gateway_route(client, hub):
    seen, answers = hub
    answers["/hub/entries/e1/options"] = (200, {"entry_id": "e1", "options": {"echo_wake_models": ["okay_nabu"]},
                                                "state": "reloading"})
    resp = client.patch("/api/homehub/entries/e1/options", headers=ADMIN,
                        json={"echo_wake_models": ["okay_nabu"]})
    assert resp.status_code == 200 and resp.json()["options"] == {"echo_wake_models": ["okay_nabu"]}
    assert seen[-1] == ("PATCH", "/hub/entries/e1/options", None, {"echo_wake_models": ["okay_nabu"]})
    # An option the entry does not hold afterwards is reported, not swallowed.
    answers["/hub/entries/e1/options"] = (200, {"entry_id": "e1", "options": {}, "state": "reloading"})
    resp = client.patch("/api/homehub/entries/e1/options", headers=ADMIN,
                        json={"echo_wake_models": ["okay_nabu"]})
    assert resp.status_code == 409 and resp.json()["not_kept"] == ["echo_wake_models"]
    # The hub's own refusal keeps its status and words.
    answers["/hub/entries/e1/options"] = (400, {"status": "error", "message": "ESPHome has no option bogus"})
    resp = client.patch("/api/homehub/entries/e1/options", headers=ADMIN, json={"bogus": 1})
    assert resp.status_code == 400 and resp.json()["detail"] == "ESPHome has no option bogus"
    assert client.patch("/api/homehub/entries/e1/options", headers=ADMIN, json={}).status_code == 400


def test_capability_queries_pass_only_known_filters(client, hub):
    seen, _ = hub
    client.get("/api/homehub/capabilities?ability=announce&ability=volume&area=Den&token=x", headers=ADMIN)
    assert seen[-1][1] == "/api/homehub/capabilities"
    assert seen[-1][2] == [("ability", "announce"), ("ability", "volume"), ("area", "Den")]


def test_device_restarts_reach_the_hub_for_admins_only(client, hub):
    seen, answers = hub
    assert client.get("/api/homehub/devices/dev1/restarts", headers=KID).status_code == 403
    assert client.patch("/api/homehub/devices/dev1/restarts", headers=KID, json={}).status_code == 403
    assert seen == []
    answers["/hub/devices/dev1/restarts"] = (200, {"supported": True, "events": []})
    assert client.get("/api/homehub/devices/dev1/restarts", headers=ADMIN).json()["supported"] is True
    client.patch("/api/homehub/devices/dev1/restarts", headers=ADMIN, json={"log_level": "debug"})
    assert seen[-1] == ("PATCH", "/hub/devices/dev1/restarts", None, {"log_level": "debug"})
    # A key this route cannot carry is named, not dropped on the floor.
    resp = client.patch("/api/homehub/devices/dev1/restarts", headers=ADMIN, json={"log_level": "debug", "extra": 1})
    assert resp.status_code == 400 and "extra" in resp.json()["detail"]
    assert client.patch("/api/homehub/devices/dev1/restarts", headers=ADMIN, json={}).status_code == 400
    assert client.get("/api/homehub/devices/bad%20id/restarts", headers=ADMIN).status_code == 404


def test_other_settings_routes_reject_unknown_keys(client, hub):
    seen, answers = hub
    # Matter Wi-Fi, archive settings, disable, duplicates, manual add, tasmota: no silent drops.
    cases = [
        ("PUT", "/api/homehub/matter/wifi", {"ssid": "x", "password": "y", "evil": 1}),
        ("PUT", "/api/homehub/archive/settings", {"enabled": True, "evil": 1}),
        ("POST", "/api/homehub/hardware/dev1/disable", {"disabled": True, "evil": 1}),
        ("POST", "/api/homehub/entries/e1/disable", {"disabled": True, "evil": 1}),
        ("POST", "/api/homehub/devices/duplicates/hide", {"hide_domain": "esphome", "evil": 1}),
        ("POST", "/api/homehub/devices/duplicates/unhide", {"domain": "esphome", "evil": 1}),
        ("POST", "/api/homehub/devices/duplicates/combine", {"main": "a", "fallback": "b", "evil": 1}),
        ("POST", "/api/homehub/flows/esphome", {"host": "192.0.2.1", "evil": 1}),
        ("POST", "/api/homehub/tasmota/e1/template", {"catalog_id": "x", "confirm": True, "evil": 1}),
        ("POST", "/api/homehub/tasmota/e1/template/restore", {"confirm": True, "evil": 1}),
        ("POST", "/api/homehub/tasmota/e1/pinfinder/start", {"confirm": True, "evil": 1}),
        ("POST", "/api/homehub/tasmota/e1/measured", {"manufacturer": "Acme", "model": "Bulb", "evil": 1}),
        ("POST", "/api/homehub/tasmota/measured", {"entry_id": "e1", "device_name": "Bulb", "manufacturer": "Acme",
                                                    "model": "Bulb", "kind": "bulb", "chip": "esp", "template": "{}",
                                                    "commands": [], "how": "manual", "notes": "", "measured_at": "now",
                                                    "evil": 1}),
        ("POST", "/api/homehub/discovered/x/ignore", {"ignored": True, "evil": 1}),
        ("POST", "/api/homehub/matter/commission", {"code": "1234", "evil": 1}),
    ]
    for method, url, body in cases:
        resp = client.request(method, url, headers=ADMIN, json=body)
        assert resp.status_code == 400, (method, url, resp.text)
        assert "evil" in resp.json()["detail"], (method, url, resp.text)
    # Nothing was forwarded to the hub.
    assert seen == []
    # Valid bodies still pass through.
    answers["/hub/matter/wifi"] = (200, {"ssid": "Home"})
    resp = client.put("/api/homehub/matter/wifi", headers=ADMIN, json={"ssid": "Home", "password": "pw"})
    assert resp.status_code == 200
    assert seen[-1] == ("PUT", "/hub/matter/wifi", None, {"ssid": "Home", "password": "pw"})


def test_tasmota_templates_reach_the_hub_for_admins_only(client, hub):
    seen, answers = hub
    for verb, path in (("get", "/api/homehub/tasmota/templates"), ("get", "/api/homehub/tasmota/t1/template"),
                       ("post", "/api/homehub/tasmota/t1/template"),
                       ("post", "/api/homehub/tasmota/t1/template/restore")):
        assert getattr(client, verb)(path, headers=KID).status_code == 403
        assert getattr(client, verb)(path).status_code == 401
    assert seen == []
    answers["/hub/tasmota/templates"] = (200, {"kinds": ["bulb"], "templates": []})
    client.get("/api/homehub/tasmota/templates?kind=bulb&q=kauf", headers=ADMIN)
    assert seen[-1] == ("GET", "/hub/tasmota/templates", {"kind": "bulb", "q": "kauf"}, None)
    assert client.get("/api/homehub/tasmota/templates?kind=DROP%20TABLE", headers=ADMIN).status_code == 400
    answers["/hub/tasmota/t1/template"] = (200, {"status": "applied", "verified": True})
    # Unknown keys are refused, never silently dropped.
    assert client.post("/api/homehub/tasmota/t1/template", headers=ADMIN,
                       json={"catalog_id": "kauf-blf15", "confirm": True, "extra": 1}).status_code == 400
    assert client.post("/api/homehub/tasmota/t1/template", headers=ADMIN,
                       json={"catalog_id": "kauf-blf15", "confirm": True}).json()["verified"] is True
    assert seen[-1] == ("POST", "/hub/tasmota/t1/template", None, {"catalog_id": "kauf-blf15", "confirm": True})
    answers["/hub/tasmota/t1/template/restore"] = (409, {"message": "There is no previous template"})
    resp = client.post("/api/homehub/tasmota/t1/template/restore", headers=ADMIN, json={"confirm": True})
    assert resp.status_code == 409 and resp.json()["detail"] == "There is no previous template"
    assert seen[-1] == ("POST", "/hub/tasmota/t1/template/restore", None, {"confirm": True})
    assert client.get("/api/homehub/tasmota/bad%20id/template", headers=ADMIN).status_code == 404


def test_the_tasmota_pin_finder_and_measured_templates_reach_the_hub_for_admins_only(client, hub):
    seen, answers = hub
    for verb, path in (("get", "/api/homehub/tasmota/t1/pinfinder"), ("post", "/api/homehub/tasmota/t1/pinfinder/start"),
                       ("post", "/api/homehub/tasmota/t1/pinfinder/answer"),
                       ("post", "/api/homehub/tasmota/t1/pinfinder/cancel"),
                       ("post", "/api/homehub/tasmota/t1/measured"), ("post", "/api/homehub/tasmota/measured"),
                       ("delete", "/api/homehub/tasmota/measured/measured-made-up-ab12")):
        assert getattr(client, verb)(path, headers=KID).status_code == 403
        assert getattr(client, verb)(path).status_code == 401
    assert seen == []
    answers["/hub/tasmota/t1/pinfinder"] = (200, {"status": "idle"})
    assert client.get("/api/homehub/tasmota/t1/pinfinder", headers=ADMIN).json()["status"] == "idle"
    answers["/hub/tasmota/t1/pinfinder/start"] = (200, {"status": "asking"})
    # Unknown keys are refused, never silently dropped.
    assert client.post("/api/homehub/tasmota/t1/pinfinder/start", headers=ADMIN,
                       json={"confirm": True, "model": "A1", "kind": "bulb", "extra": 1}).status_code == 400
    client.post("/api/homehub/tasmota/t1/pinfinder/start", headers=ADMIN,
                json={"confirm": True, "model": "A1", "kind": "bulb"})
    assert seen[-1] == ("POST", "/hub/tasmota/t1/pinfinder/start", None, {"confirm": True, "model": "A1", "kind": "bulb"})
    answers["/hub/tasmota/t1/pinfinder/answer"] = (409, {"message": "That answer was for an earlier question."})
    # "confirm" is not a field for the answer action; unknown keys are refused.
    assert client.post("/api/homehub/tasmota/t1/pinfinder/answer", headers=ADMIN,
                       json={"step": 3, "answer": "dark", "confirm": True}).status_code == 400
    resp = client.post("/api/homehub/tasmota/t1/pinfinder/answer", headers=ADMIN,
                       json={"step": 3, "answer": "dark"})
    assert resp.status_code == 409 and seen[-1][3] == {"step": 3, "answer": "dark"}
    assert client.post("/api/homehub/tasmota/t1/pinfinder/reboot", headers=ADMIN, json={}).status_code == 404
    answers["/hub/tasmota/t1/measured"] = (200, {"status": "saved"})
    # Unknown keys are refused (template is not a per-entry measured field).
    assert client.post("/api/homehub/tasmota/t1/measured", headers=ADMIN,
                       json={"model": "A1", "template": "{}"}).status_code == 400
    client.post("/api/homehub/tasmota/t1/measured", headers=ADMIN, json={"model": "A1"})
    assert seen[-1] == ("POST", "/hub/tasmota/t1/measured", None, {"model": "A1"})
    answers["/hub/tasmota/measured"] = (200, {"status": "saved"})
    assert client.post("/api/homehub/tasmota/measured", headers=ADMIN,
                       json={"device_name": "Den lamp", "model": "A1", "template": "{}", "secret": "x"}).status_code == 400
    client.post("/api/homehub/tasmota/measured", headers=ADMIN,
                json={"device_name": "Den lamp", "model": "A1", "template": "{}"})
    assert seen[-1] == ("POST", "/hub/tasmota/measured", None, {"device_name": "Den lamp", "model": "A1",
                                                                "template": "{}"})
    answers["/hub/tasmota/measured/measured-made-up-ab12"] = (200, {"status": "deleted"})
    assert client.delete("/api/homehub/tasmota/measured/measured-made-up-ab12", headers=ADMIN).status_code == 200
    assert client.delete("/api/homehub/tasmota/measured/..%2Fetc", headers=ADMIN).status_code == 404
    answers["/hub/tasmota/t1/template"] = (200, {"status": "applied"})
    client.post("/api/homehub/tasmota/t1/template", headers=ADMIN, json={"measured_id": "measured-a-1", "confirm": True})
    assert seen[-1][3] == {"measured_id": "measured-a-1", "confirm": True}


def test_device_logs_reach_the_hub_for_admins_only(client, hub):
    seen, answers = hub
    for verb, path in (("get", "/api/homehub/devices/dev1/logs"), ("get", "/api/homehub/devices/dev1/logs/stream"),
                       ("post", "/api/homehub/devices/dev1/logs/dump_config")):
        assert getattr(client, verb)(path, headers=KID).status_code == 403
        assert getattr(client, verb)(path).status_code == 401
    assert seen == []
    answers["/hub/devices/dev1/logs"] = (200, {"supported": True, "lines": []})
    resp = client.get("/api/homehub/devices/dev1/logs?since=4&level=debug&limit=99999", headers=ADMIN)
    assert resp.json()["supported"] is True
    assert seen[-1] == ("GET", "/hub/devices/dev1/logs", {"since": "4", "level": "debug", "limit": "2000"}, None)
    assert client.get("/api/homehub/devices/dev1/logs?level=DROP%20TABLE", headers=ADMIN).status_code == 400
    answers["/hub/devices/dev1/logs/dump_config"] = (409, {"detail": "The device is not connected"})
    resp = client.post("/api/homehub/devices/dev1/logs/dump_config", headers=ADMIN)
    assert resp.status_code == 409 and resp.json()["detail"] == "The device is not connected"


def test_the_device_log_stream_is_relayed_line_by_line(client, hub, monkeypatch):
    calls = []

    async def lines(path, params):
        calls.append((path, params))
        if "refused" in path:
            raise HTTPException(status_code=409, detail="This device is not an ESPHome node")
        yield b'{"type": "hello", "seq": 2}\n'
        yield b'{"type": "line", "seq": 3, "message": "hi"}\n'

    monkeypatch.setattr(discovery_routes, "_hub_lines", lines)
    resp = client.get("/api/homehub/devices/dev1/logs/stream?level=verbose&since=2", headers=ADMIN)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/x-ndjson")
    assert resp.headers["x-accel-buffering"] == "no"
    assert resp.text.splitlines() == ['{"type": "hello", "seq": 2}', '{"type": "line", "seq": 3, "message": "hi"}']
    assert calls[-1] == ("/hub/devices/dev1/logs/stream", {"since": "2", "level": "verbose"})
    refused = client.get("/api/homehub/devices/refused/logs/stream", headers=ADMIN)
    assert refused.status_code == 409 and refused.json()["detail"] == "This device is not an ESPHome node"
