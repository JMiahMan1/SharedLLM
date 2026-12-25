"""scripts/check_stack_wiring.py: the deploy's check for addresses a network rebuild left stale.

On 2026-12-10 the Docker bridge moved from 172.26.0.0/16 to 172.27.0.0/16.
Identity kept telemetry's old container address (every phone text and call
dropped for 30 hours) and the server-only data/execution-resolv.conf kept the
DNS container's old address (Home Assistant unreachable from execution). These
pin the rules that would have failed that deploy, and that the deploy runs it.
"""
from __future__ import annotations

import importlib.util
import re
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


def test_the_deploy_keeps_the_daily_check_scheduled():
    deploy = (ROOT / "scripts" / "deploy_remote.sh").read_text()
    line = next(ln for ln in deploy.splitlines() if "python3 scripts/check_stack_wiring.py" in ln)
    assert "scripts/wiring_check_daily.sh --install" in line
    assert line.rstrip().endswith("then") and "exit \\$rc" in line, "the check's own result must decide the deploy"


def test_daily_check_replaces_its_cron_line_and_tells_admins():
    daily = (ROOT / "scripts" / "wiring_check_daily.sh").read_text()
    assert 'grep -vF "scripts/wiring_check_daily.sh"' in daily
    assert "scripts/notify_admins.sh" in daily and "admin:wiring" in daily


def _service_block(compose: str, name: str) -> str:
    start = compose.index(f"\n  {name}:\n")
    nxt = re.search(r"\n  [a-z_-]+:\n", compose[start + 1:])
    return compose[start: start + 1 + nxt.start()] if nxt else compose[start:]


def test_host_network_services_reach_docker_names_without_container_addresses():
    compose = (ROOT / "docker-compose.yml").read_text()
    execution = _service_block(compose, "execution")
    for name in ("gateway", "control_plane", "garden"):
        assert f'"{name}:127.0.0.1"' in execution
    assert '"127.0.0.1:8012:8012"' in _service_block(compose, "caddy")
    assert "reverse_proxy garden:8012" in (ROOT / "Caddyfile").read_text()
    homehub = _service_block(compose, "homehub")
    assert "EXECUTION_RESOLV_CONF" in homehub and ":/etc/resolv.conf:ro" in homehub


def test_execution_reaches_the_family_chat():
    """On 2026-12-25 the switch to our own chat failed: on the host network nothing answers to "chat"."""
    compose = (ROOT / "docker-compose.yml").read_text()
    assert '"chat:127.0.0.1"' in _service_block(compose, "execution")
    assert '"127.0.0.1:8014:8014"' in _service_block(compose, "caddy")
    assert "reverse_proxy chat:8014" in (ROOT / "Caddyfile").read_text()


def test_every_service_execution_calls_by_name_is_probed_after_a_deploy():
    called: set[str] = set()
    for path in (ROOT / "services" / "execution").rglob("*.py"):
        if "tests" not in path.parts:
            called |= set(re.findall(r"\bconfig\.([A-Z_]+_SVC_URL)\b", path.read_text()))
    assert "CHAT_SVC_URL" in called
    assert called <= set(wiring.PROBES["execution"])
