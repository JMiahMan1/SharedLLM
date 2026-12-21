"""A MAC shared by several addresses (a range extender) is no device's id; loopback never goes stale.

A Wi-Fi extender answers ARP for every device behind it with its own MAC. Taken
as an identity, that one MAC merged a camera hub, a vacuum and a TV into "the TV
moved". Every id, address and MAC here is made up (RFC 5737, 02:00:00 MACs).
"""
from __future__ import annotations

import sys

import pytest

from services.homehub import discovery
from services.homehub.core import ConfigEntry, DeviceEntry, EntityEntry
from services.homehub.tests.test_hardware import env  # noqa: F401  (the shared fixture)

EXTENDER = "02:00:00:aa:bb:cc"
ARP = f"""IP address       HW type     Flags       HW address            Mask     Device
192.0.2.30       0x1         0x2         {EXTENDER}     *        eth0
192.0.2.31       0x1         0x2         {EXTENDER}     *        eth0
192.0.2.66       0x1         0x2         {EXTENDER}     *        eth0
192.0.2.70       0x1         0x2         02:00:00:00:00:70     *        eth0
"""


def test_a_mac_at_several_addresses_is_shared():
    neighbours = discovery.parse_arp(ARP)
    assert discovery.shared_macs(neighbours) == {"020000aabbcc"}


async def test_an_extender_mac_makes_no_finding_and_fills_no_mac(env, monkeypatch):  # noqa: F811
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    # A finding an earlier scan made from the extender's MAC, and one that got it filled in.
    mgr.record({"id": "roborock:020000aabbcc", "integration": "roborock", "host": "192.0.2.31",
                "mac": "020000aabbcc", "ids": ["020000aabbcc"], "source": "dhcp", "props": {}})
    mgr.record({"id": "roku:x00000000001", "integration": "roku", "host": "192.0.2.66", "mac": "020000aabbcc",
                "ids": ["X00000000001", "020000aabbcc"], "source": "ssdp", "props": {}})
    monkeypatch.setattr(mgr, "read_arp", lambda: ARP)

    async def names(host):
        return {"192.0.2.31": "roborock-vacuum-a1.lan"}.get(host)

    monkeypatch.setattr(mgr, "reverse_name", names)
    await mgr._scan_dhcp()
    assert "roborock:020000aabbcc" not in mgr.findings
    roku = mgr.findings["roku:x00000000001"]
    assert roku["mac"] is None and roku["ids"] == ["X00000000001"]


def test_a_service_on_the_hub_reached_by_loopback_has_not_moved(env):  # noqa: F811
    hub, _store, rt, _sent = env
    entry = ConfigEntry("ma1", "music_assistant", "Music Assistant", {"url": "http://127.0.0.1:8095"},
                        unique_id="0123abcd")
    entry.state = "loaded"
    hub.config_entries["ma1"] = entry
    f = discovery.parse_mdns("_mass._tcp.local.", "abc._mass._tcp.local.", "192.0.2.5", 8095,
                             {b"server_id": b"0123abcd", b"base_url": b"http://192.0.2.5:8095",
                              b"server_version": b"2.6.0"})
    rt.discovery.record(f)
    pub = rt.discovery.public(f)
    assert pub["known"] is True and pub["moved"] is None


async def test_discovery_auto_follow_works_behind_a_range_extender(env, monkeypatch):  # noqa: F811
    hub, store, rt, sent = env
    entry = ConfigEntry("w2", "wiz", "Hall light", {"host": "192.0.2.30"}, unique_id="020000000030")
    entry.state = "loaded"
    hub.config_entries["w2"] = entry
    store.save_config_entry(entry)
    hub.devices["d-w2"] = DeviceEntry("d-w2", name="Hall light", config_entries=["w2"],
                                      connections=[["mac", "02:00:00:00:00:30"]])
    store.save_device(hub.devices["d-w2"])
    hub.entities["light.hall"] = EntityEntry("light.hall", "wiz", "020000000030", "w2", "d-w2")
    store.save_entity(hub.entities["light.hall"])
    hub.publish("light.hall", "on", {})
    mgr = rt.discovery
    # The extender owns the ARP table entry for the bulb's IP (shared MAC) - ARP follow cannot help.
    monkeypatch.setattr(mgr, "read_arp", lambda: ARP)
    mgr.record({"id": "wiz:020000000030", "integration": "wiz", "host": "192.0.2.31", "mac": "020000000030",
                "ids": ["020000000030"], "source": "wiz", "props": {}})
    await mgr.flush_notices()
    assert hub.config_entries["w2"].data["host"] == "192.0.2.31"
    assert "w2" in rt.stopped and "w2" in rt.started
    assert any("nothing needs doing" in str(p.get("body", "")) for p in sent)
    assert not any("Update it on the Devices page" in str(p.get("body", "")) for p in sent)


def test_cross_domain_finding_does_not_mark_other_domain_entry_moved(env):  # noqa: F811
    hub, _store, rt, _sent = env
    # wiz1 is at 192.0.2.21 (from fixture). A matter finding with the same MAC must not move it.
    f = rt.discovery.record({"id": "matter:020000000021", "integration": "matter", "host": "192.0.2.99",
                             "mac": "020000000021", "ids": ["020000000021"], "source": "mdns",
                             "props": {"commissioning_open": True}})
    pub = rt.discovery.public(f)
    assert pub["moved"] is None
    assert hub.config_entries["wiz1"].data["host"] == "192.0.2.21"


async def test_cross_domain_finding_does_not_mutate_or_notify_other_domain(env):  # noqa: F811
    hub, _store, rt, sent = env
    rt.discovery.record({"id": "matter:020000000021", "integration": "matter", "host": "192.0.2.99",
                         "mac": "020000000021", "ids": ["020000000021"], "source": "mdns",
                         "props": {"commissioning_open": True}})
    await rt.discovery.flush_notices()
    assert hub.config_entries["wiz1"].data["host"] == "192.0.2.21"
    assert not any("nothing needs doing" in str(p.get("body", "")) for p in sent)
    assert not any("Update it on the Devices page" in str(p.get("body", "")) for p in sent)


# -- subnet sweep ---------------------------------------------------------------------

def test_homehub_scan_subnet_23_sweeps_the_whole_subnet(env, monkeypatch):  # noqa: F811
    """A /23 env var sweeps all 510 hosts, not just one /24 (RFC 5737 subnet)."""
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    monkeypatch.setenv("HOMEHUB_SCAN_SUBNET", "198.51.100.5/23")
    hosts = mgr.subnet_hosts()
    assert len(hosts) == 510
    assert hosts[0] == "198.51.100.1" and hosts[-1] == "198.51.101.254"


def test_homehub_scan_subnet_24_sweeps_one_24(env, monkeypatch):  # noqa: F811
    """A /24 env var sweeps all 254 hosts (RFC 5737 subnet)."""
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    monkeypatch.setenv("HOMEHUB_SCAN_SUBNET", "192.0.2.5/24")
    hosts = mgr.subnet_hosts()
    assert len(hosts) == 254
    assert hosts[-1] == "192.0.2.254"


def test_homehub_scan_subnet_16_is_capped(env, monkeypatch):  # noqa: F811
    """A /16 env var never sweeps more than MAX_SWEEP_HOSTS addresses."""
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    monkeypatch.setenv("HOMEHUB_SCAN_SUBNET", "192.0.2.5/16")
    hosts = mgr.subnet_hosts()
    assert len(hosts) == discovery.MAX_SWEEP_HOSTS


def test_auto_detect_uses_interface_prefix_length(env, monkeypatch):  # noqa: F811
    """Without an env var, the sweep uses the interface's real prefix, not /24."""
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    monkeypatch.delenv("HOMEHUB_SCAN_SUBNET", raising=False)
    monkeypatch.delenv("SCAN_SUBNET", raising=False)
    monkeypatch.setattr(discovery, "_read_prefix_len", lambda local: 23)
    hosts = mgr.subnet_hosts()
    assert len(hosts) == 510  # a /23, not the old hardcoded /24 (254)


def test_auto_detect_unreadable_prefix_falls_back_to_24(env, monkeypatch):  # noqa: F811
    """When the interface prefix cannot be read, the sweep falls back to /24."""
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    monkeypatch.delenv("HOMEHUB_SCAN_SUBNET", raising=False)
    monkeypatch.delenv("SCAN_SUBNET", raising=False)
    monkeypatch.setattr(discovery, "_read_prefix_len", lambda local: None)
    hosts = mgr.subnet_hosts()
    assert len(hosts) == 254


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="SIOCGIFADDR/SIOCGIFNETMASK are Linux-only")
def test_read_prefix_len_reads_the_real_interface():
    """The loopback always carries a /8: read it straight from the kernel, no mocks.

    socket.if_nameindex() yields (index, ifname); unpacking it the other way round made
    ifname an int and blew up in .encode(). This calls the real thing end to end.
    """
    assert discovery._read_prefix_len("127.0.0.1") == 8


def test_auto_detect_wide_prefix_floors_at_min_auto_prefix(env, monkeypatch):  # noqa: F811
    """An auto-detected /8 floors at MIN_AUTO_PREFIX (21) and the sweep is capped at MAX_SWEEP_HOSTS."""
    _hub, _store, rt, _sent = env
    mgr = rt.discovery
    monkeypatch.delenv("HOMEHUB_SCAN_SUBNET", raising=False)
    monkeypatch.delenv("SCAN_SUBNET", raising=False)
    assert discovery.MIN_AUTO_PREFIX == 21
    monkeypatch.setattr(discovery, "_read_prefix_len", lambda local: 8)
    net = mgr._local_network()
    assert net.prefixlen == discovery.MIN_AUTO_PREFIX  # the /8 never reaches the network
    hosts = mgr.subnet_hosts()
    assert len(hosts) == discovery.MAX_SWEEP_HOSTS  # a /21 has 2046 hosts; the cap binds
