from __future__ import annotations

import tarfile
from pathlib import Path

import pytest

from services.gateway.openwrt_config import (
    OpenWrtConfigStore,
    OpenWrtGuardError,
    diff_config_files,
    guard_proposed_changes,
    preview_proposed_changes,
    validate_config_files,
)


def _network(ip: str = "192.0.2.1", mask: str = "255.255.255.0", proto: str = "static") -> str:
    return f"""config interface 'loopback'
\toption device 'lo'
\toption proto 'static'
\toption ipaddr '127.0.0.1'
\toption netmask '255.0.0.0'

config interface 'lan'
\toption device 'br-lan'
\toption proto '{proto}'
\toption ipaddr '{ip}'
\toption netmask '{mask}'

config interface 'wan'
\toption device 'eth0'
\toption proto 'dhcp'
"""


def _dropbear(port: str = "22", enabled: bool = True) -> str:
    en = "1" if enabled else "0"
    return f"""config dropbear
\toption PasswordAuth 'on'
\toption Port '{port}'
\toption Interface 'lan'
\toption enable '{en}'
"""


def _firewall(lan_input: str = "ACCEPT") -> str:
    return f"""config defaults
\toption input 'REJECT'
\toption output 'ACCEPT'
\toption forward 'REJECT'

config zone
\toption name 'lan'
\toption network 'lan'
\toption input '{lan_input}'
\toption output 'ACCEPT'
\toption forward 'ACCEPT'

config zone
\toption name 'wan'
\toption network 'wan'
\toption input 'REJECT'
\toption output 'ACCEPT'
\toption forward 'REJECT'
"""


def test_validate_config_files_accepts_sane_config():
    report = validate_config_files({"network": _network(), "dropbear": _dropbear(), "firewall": _firewall()})
    assert report.ok, report.to_dict()


def test_guard_rejects_missing_lan_interface():
    bad = _network().replace("config interface 'lan'", "config interface 'guest'")
    report = validate_config_files({"network": bad, "dropbear": _dropbear()})
    assert not report.ok
    assert any(v.rule == "network.required_interface" for v in report.violations)


def test_guard_rejects_invalid_ip_and_gateway():
    bad_ip = _network(ip="999.0.0.1")
    report = validate_config_files({"network": bad_ip})
    assert not report.ok
    assert any(v.rule == "network.ipaddr" for v in report.violations)

    bad_gw = _network() + "\n\toption gateway 'not-an-ip'\n"
    # gateway line added after lan block would be parsed oddly; build explicitly
    bad_gw = """config interface 'lan'
\toption device 'br-lan'
\toption proto 'static'
\toption ipaddr '192.0.2.1'
\toption netmask '255.255.255.0'
\toption gateway 'not-an-ip'
"""
    report2 = validate_config_files({"network": bad_gw})
    assert not report2.ok
    assert any(v.rule == "network.gateway" for v in report2.violations)


def test_guard_rejects_unsafe_ssh_port_and_disabled_dropbear():
    report = validate_config_files({"network": _network(), "dropbear": _dropbear(port="0")})
    assert not report.ok
    assert any(v.rule == "ssh.port" for v in report.violations)

    report2 = validate_config_files({"network": _network(), "dropbear": _dropbear(enabled=False)})
    assert not report2.ok
    assert any(v.rule == "ssh.disabled" for v in report2.violations)


def test_guard_rejects_destructive_lan_removal_and_proto_change():
    current = {"network": _network(), "dropbear": _dropbear()}
    proposed_missing_lan = {"network": _network().replace("config interface 'lan'", "config interface 'guest'"), "dropbear": _dropbear()}
    report = guard_proposed_changes(current, proposed_missing_lan)
    assert not report.ok
    assert any(v.rule in {"network.required_interface", "network.removed_interface"} for v in report.violations)

    proposed_proto = {"network": _network(proto="dhcp"), "dropbear": _dropbear()}
    report2 = guard_proposed_changes(current, proposed_proto)
    assert not report2.ok
    assert any(v.rule == "network.proto_change" for v in report2.violations)


def test_preview_returns_diff_and_refuses_unsafe_change():
    current = {"network": _network(), "dropbear": _dropbear()}
    proposed = {"network": _network(ip="192.0.2.2"), "dropbear": _dropbear(port="2222")}
    preview = preview_proposed_changes(current, proposed, router_name="router-a")
    assert preview["ok"] is True
    assert "192.0.2.1" in preview["diff"]
    assert "192.0.2.2" in preview["diff"]
    assert "router-a" in preview["diff"]

    bad = preview_proposed_changes(current, {"network": _network(ip="bad"), "dropbear": _dropbear()}, router_name="router-a")
    assert bad["ok"] is False
    assert bad["violations"]


def test_diff_config_files_empty_when_identical():
    files = {"network": _network(), "dropbear": _dropbear()}
    assert diff_config_files(files, dict(files), router_name="r1") == ""


def test_snapshot_diff_and_rollback_bundle_multi_router(tmp_path: Path):
    store = OpenWrtConfigStore(tmp_path / "store")
    r1_v1 = {"network": _network(ip="192.0.2.1"), "dropbear": _dropbear(port="22")}
    r2_v1 = {"network": _network(ip="192.0.2.10"), "dropbear": _dropbear(port="22")}

    s1 = store.snapshot_router("router-a", r1_v1, message="r1 v1")
    s2 = store.snapshot_router("router-b", r2_v1, message="r2 v1")
    assert len(s1.commit) >= 7
    assert len(s2.commit) >= 7

    revs_a = store.list_revisions("router-a")
    assert len(revs_a) >= 1
    assert revs_a[0]["subject"] == "r1 v1"

    # second snapshot with change
    r1_v2 = {"network": _network(ip="192.0.2.2"), "dropbear": _dropbear(port="2222")}
    store.snapshot_router("router-a", r1_v2, message="r1 v2")

    diff = store.show_diff("router-a", revs_a[0]["commit"], "HEAD")
    assert "192.0.2.1" in diff
    assert "192.0.2.2" in diff
    assert "2222" in diff

    # rollback bundle across multiple routers
    bundle = store.prepare_rollback_bundle(["router-a", "router-b"], revision="HEAD", output_path=tmp_path / "rb.tar.gz")
    assert bundle.exists()
    with tarfile.open(bundle, "r:gz") as tar:
        names = tar.getnames()
    assert "MANIFEST.txt" in names
    assert "router-a/etc/config/network" in names
    assert "router-b/etc/config/network" in names

    # bundle for an old revision contains old content
    old_bundle = store.prepare_rollback_bundle(["router-a"], revision=revs_a[0]["commit"], output_path=tmp_path / "old.tar.gz")
    with tarfile.open(old_bundle, "r:gz") as tar:
        member = tar.extractfile("router-a/etc/config/network")
        assert member is not None
        content = member.read().decode("utf-8")
    assert "192.0.2.1" in content
    assert "192.0.2.2" not in content


def test_snapshot_refuses_unsafe_config_by_default(tmp_path: Path):
    store = OpenWrtConfigStore(tmp_path / "store")
    bad = {"network": _network(ip="999.0.0.1"), "dropbear": _dropbear()}
    with pytest.raises(OpenWrtGuardError):
        store.snapshot_router("router-a", bad)
    # no snapshot committed
    assert store.list_revisions("router-a") == []
