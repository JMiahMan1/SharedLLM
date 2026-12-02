"""Per-metric on/off switches on the health profile."""
from __future__ import annotations

from datetime import date

from services.health import preferences


def test_every_switch_has_a_default_and_fasting_starts_off():
    resolved = preferences.resolve({}, minor=False)
    assert set(resolved) == set(preferences.SWITCHES)
    assert resolved["fasting"] is False
    assert all(value for key, value in resolved.items() if key != "fasting")


def test_adults_only_switches_stay_off_for_a_minor_whatever_is_stored():
    assert preferences.resolve({"fasting": True}, minor=True)["fasting"] is False
    assert "fasting" not in {row["key"] for row in preferences.catalog(minor=True)}


def test_a_new_profile_reports_the_defaults(client):
    body = client.get("/profile").json()
    assert body["metrics"]["sleep"] is True
    assert body["metrics"]["fasting"] is False
    assert body["metric_catalog"][0] == {"key": "readiness", "label": "Readiness score", "default": True}


def test_switches_save_partially_and_keep_earlier_choices(client):
    assert client.put("/profile", json={"metrics": {"water": False}}).status_code == 200
    body = client.put("/profile", json={"metrics": {"fasting": True}}).json()
    assert body["metrics"]["water"] is False
    assert body["metrics"]["fasting"] is True
    assert client.get("/profile").json()["metrics"]["water"] is False
    # A profile save without switches leaves them alone.
    assert client.put("/profile", json={"display_name": "J"}).json()["metrics"]["water"] is False


def test_unknown_or_non_boolean_switches_are_refused(client):
    assert client.put("/profile", json={"metrics": {"weight_loss": True}}).status_code == 422
    assert client.put("/profile", json={"metrics": {"water": "yes"}}).status_code == 422


def test_a_minor_cannot_turn_fasting_on(client):
    response = client.put("/profile", json={"kid_mode": True, "metrics": {"fasting": True}})
    assert response.status_code == 422
    assert "adults only" in response.json()["detail"]
    teen = client.put(
        "/profile",
        json={"birth_year": date.today().year - 15, "metrics": {"fasting": True}},
        headers={"X-User-Id": "teen"},
    )
    assert teen.status_code == 422


def test_turning_kid_mode_on_switches_fasting_off(client):
    client.put("/profile", json={"metrics": {"fasting": True}})
    body = client.put("/profile", json={"kid_mode": True}).json()
    assert body["metrics"]["fasting"] is False


def test_a_new_profile_gets_the_default_dashboard_in_catalog_order(client):
    body = client.get("/profile").json()
    keys = [card["key"] for card in body["dashboard"]]
    assert keys[:2] == ["readiness", "rings"]
    assert keys == list(preferences.DASHBOARD_CARDS)
    assert body["dashboard_catalog"][0] == {"key": "readiness", "label": "Readiness", "default": True}
    assert all(card["size"] == "medium" for card in body["dashboard"])
    hidden = {card["key"] for card in body["dashboard"] if card["hidden"]}
    assert "coach" in hidden
    assert "rings" not in hidden


def test_dashboard_order_size_and_visibility_save_and_keep_every_card(client):
    layout = [
        {"key": "steps", "hidden": False, "size": "large"},
        {"key": "rings", "hidden": True, "size": "small"},
    ]
    response = client.put("/profile", json={"dashboard": layout})
    assert response.status_code == 200
    cards = {card["key"]: card for card in response.json()["dashboard"]}
    assert cards["steps"]["size"] == "large"
    assert cards["rings"]["hidden"] is True
    assert cards["rings"]["size"] == "small"
    # Every known card is still present, in the stored order first.
    assert len(cards) == len(preferences.DASHBOARD_CARDS)
    keys = [card["key"] for card in response.json()["dashboard"]]
    assert keys[:2] == ["steps", "rings"]
    assert client.get("/profile").json()["dashboard"][0]["key"] == "steps"
    # A profile save without a layout leaves the layout alone.
    assert client.put("/profile", json={"display_name": "J"}).json()["dashboard"][0]["key"] == "steps"


def test_unknown_or_malformed_dashboard_cards_are_refused(client):
    assert client.put("/profile", json={"dashboard": [{"key": "weight_loss", "hidden": False, "size": "medium"}]}).status_code == 422
    assert client.put("/profile", json={"dashboard": [{"key": "steps", "hidden": False, "size": "huge"}]}).status_code == 422
    assert client.put("/profile", json={"dashboard": [{"key": "steps", "hidden": "yes", "size": "medium"}]}).status_code == 422
    duplicate = [
        {"key": "steps", "hidden": False, "size": "medium"},
        {"key": "steps", "hidden": True, "size": "small"},
    ]
    assert client.put("/profile", json={"dashboard": duplicate}).status_code == 422
