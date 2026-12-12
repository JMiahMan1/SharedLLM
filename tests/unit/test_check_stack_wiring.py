"""scripts/check_stack_wiring.py: the deploy's check for addresses a network rebuild left stale.

On 2026-12-10 the Docker bridge moved from 172.26.0.0/16 to 172.27.0.0/16.
Identity kept telemetry's old container address (every phone text and call
dropped for 30 hours) and the server-only data/execution-resolv.conf kept the
DNS container's old address (Home Assistant unreachable from execution). These
pin the rules that would have failed that deploy, and that the deploy runs it.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_stack_wiring", ROOT / "scripts" / "check_stack_wiring.py")
wiring = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wiring)

SUBNET = "172.27.0.0/16"
FIXED = {"172.27.0.1", "172.27.0.252", "172.27.0.253", "172.27.0.254"}


def test_finds_only_docker_range_addresses():
    text = "http://172.26.0.12:11438 http://192.168.2.43:5000 10.0.0.1 172.27.0.254 172.32.0.1 172.26.0.12"
    assert wiring.docker_ips(text) == ["172.26.0.12", "172.27.0.254"]


def test_ignores_numbers_that_are_not_addresses():
    assert wiring.docker_ips("version 1.172.20.0.5 and 999.172.16.0.1") == []


def test_an_address_from_the_old_network_is_stale():
    assert "not on the current network" in wiring.stale_reason("172.26.0.12", SUBNET, FIXED)


def test_a_container_address_without_a_pin_is_stale():
    assert "recreated" in wiring.stale_reason("172.27.0.12", SUBNET, FIXED)


def test_pinned_addresses_and_the_gateway_are_fine():
    for ip in FIXED:
        assert wiring.stale_reason(ip, SUBNET, FIXED) is None


def test_resolver_naming_the_old_dns_address_is_stale():
    old = "# comment\nnameserver 172.26.0.254\nnameserver 192.168.2.1\noptions timeout:2\n"
    assert wiring.stale_nameservers(old, "172.27.0.254") == ["172.26.0.254"]


def test_resolver_naming_the_current_dns_or_only_lan_servers_is_fine():
    assert wiring.stale_nameservers("nameserver 172.27.0.254\nnameserver 192.168.2.1\n", "172.27.0.254") == []
    assert wiring.stale_nameservers("nameserver 127.0.0.53\n", "172.27.0.254") == []


def test_every_host_network_service_has_probes_that_config_defines():
    config_src = (ROOT / "services" / "config.py").read_text()
    for service, names in wiring.PROBES.items():
        assert names, service
        for name in names:
            assert name in config_src, f"{service}: {name} is not a services/config.py name"


def test_the_deploy_runs_the_check_and_fails_on_it():
    deploy = (ROOT / "scripts" / "deploy_remote.sh").read_text()
    assert "python3 scripts/check_stack_wiring.py" in deploy
    line = next(ln for ln in deploy.splitlines() if "python3 scripts/check_stack_wiring.py" in ln)
    assert line.strip().startswith("if ! ssh"), "a failing check must stop the deploy"
    assert "[WARN] wiring:" in deploy, "warnings should reach the admins' deploy notice"
