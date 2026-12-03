"""The hub's device history says who asked for a change (docs/WEATHER.md)."""
from __future__ import annotations


async def test_a_service_call_is_journalled_with_its_origin(hub_factory):
    hub, _entry = hub_factory("light", entities=[{"entity_id": "light.desk_lamp"}])

    async def ping(_hub, _call):
        return "ok"

    hub.services[("test", "ping")] = ping
    await hub.call_service("test", "ping", {"entity_id": "light.desk_lamp"},
                           origin="weather rule Close the garage")
    entry = hub.journal[-1]
    assert entry["origin"] == "weather rule Close the garage"
    assert entry["domain"] == "test" and entry["service"] == "ping"
    assert entry["entity_ids"] == ["light.desk_lamp"]
    assert entry["ts"]


async def test_the_hubs_own_calls_carry_no_origin_and_the_journal_is_capped(hub_factory):
    from services.homehub.core import JOURNAL_MAX

    hub, _entry = hub_factory("light")

    async def ping(_hub, _call):
        return "ok"

    hub.services[("test", "ping")] = ping
    await hub.call_service("test", "ping", {})
    assert hub.journal[-1]["origin"] is None
    for _ in range(JOURNAL_MAX + 5):
        await hub.call_service("test", "ping", {})
    assert len(hub.journal) == JOURNAL_MAX
