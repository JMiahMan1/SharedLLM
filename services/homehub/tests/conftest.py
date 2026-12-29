"""Shared fixtures: a hub with one config entry and the entities a test names."""
from __future__ import annotations

# aiohttp 3.14 (the homehub pins aiohttp>=3.14.5) gave ClientResponse a required
# `stream_writer` kwarg, so a mocked response (respx, in test_tts.py) cannot be
# constructed: the tests fail inside the mock harness, reading like an audio
# server that "did not answer". Applied ONLY when the installed aiohttp actually
# takes that kwarg, detected by signature rather than version number, so an
# aiohttp that drops the parameter needs no change here - the same shim the
# gateway (services/gateway/tests/conftest_media.py) and execution
# (services/execution/tests/test_abs_client_paths.py) suites already carry.
import inspect

import aiohttp

import pytest

from services.homehub.core import Area, ConfigEntry, DeviceEntry, EntityEntry, Hub

_NEEDS_STREAM_WRITER = "stream_writer" in inspect.signature(aiohttp.ClientResponse.__init__).parameters

if _NEEDS_STREAM_WRITER and not getattr(aiohttp.ClientResponse.__init__, "_stream_writer_shim", False):

    class _StreamWriterStub:
        output_size = 0

    _orig_client_response_init = aiohttp.ClientResponse.__init__

    def _client_response_init(self, *args, **kwargs):
        kwargs.setdefault("stream_writer", _StreamWriterStub())
        return _orig_client_response_init(self, *args, **kwargs)

    _client_response_init._stream_writer_shim = True
    aiohttp.ClientResponse.__init__ = _client_response_init


def make_hub(domain: str = "test", data: dict | None = None, entities: list[dict] | None = None,
             options: dict | None = None, entry_id: str = "entry1") -> tuple[Hub, ConfigEntry]:
    """``entities`` items are EntityEntry kwargs; ``config_entry_id``/``platform`` default to the entry."""
    hub = Hub(time_zone="Etc/GMT+7", location={"latitude": 39.9725, "longitude": -105.3257, "elevation": 360})
    entry = ConfigEntry(entry_id=entry_id, domain=domain, title=f"{domain} test", data=data or {},
                        options=options or {})
    hub.config_entries[entry.entry_id] = entry
    hub.areas["office"] = Area("office", "Office")
    hub.devices["dev1"] = DeviceEntry(id="dev1", name="Test Device", area_id="office",
                                      config_entries=[entry.entry_id])
    for spec in entities or []:
        spec = dict(spec)
        spec.setdefault("platform", domain)
        spec.setdefault("config_entry_id", entry.entry_id)
        spec.setdefault("device_id", "dev1")
        ent = EntityEntry(**spec)
        hub.entities[ent.entity_id] = ent
    return hub, entry


@pytest.fixture
def hub_factory():
    return make_hub


@pytest.fixture(autouse=True)
def _no_http_fingerprints(monkeypatch):
    """Discovery fingerprints the neighbour table's hosts over HTTP; no test may reach a real LAN that way.

    A test that wants replies sets ``mgr.http_probe`` on its own manager.
    """
    from services.homehub.discovery import DiscoveryManager

    async def nothing(self, host, session=None):
        return None

    monkeypatch.setattr(DiscoveryManager, "http_probe", nothing)
