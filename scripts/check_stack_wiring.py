#!/usr/bin/env python3
"""Check that the stack's services can still find each other.

Run on the server, from the checkout, after the containers are up:

    python3 scripts/check_stack_wiring.py            # exit 1 on a stale address
    python3 scripts/check_stack_wiring.py --strict   # also exit 1 on a warning

scripts/deploy_remote.sh runs it after every deploy, because a deploy is when
the Docker network gets rebuilt. On 2026-12-10 the bridge moved from
172.26.0.0/16 to 172.27.0.0/16 and two copies of old addresses were left
behind, neither of which the deploy could see:

* Identity's stored ``host_telemetry_svc_url`` named telemetry's old container
  IP, so every call and text the phones sent was dropped for 30 hours.
* The server-only ``data/execution-resolv.conf`` named the DNS container's old
  IP, so execution could not resolve ``host.docker.internal`` (Home Assistant)
  or the ``.local`` hosts.

Checks, each printed as one ``[OK]``, ``[WARN]`` or ``[FAIL]`` line:

1. Stale addresses (FAIL). Any Docker-range address (172.16.0.0/12) in
   Identity's settings, ``.env`` or a resolver file on disk, that is not on
   the current network, or that belongs to a container with no fixed address
   (those change whenever the container is recreated).
2. Resolvers (FAIL). Each host-network container's ``/etc/resolv.conf`` must
   name the DNS container's current address, if it names one at all.
3. Reachability (WARN). From each host-network container, every service
   address it uses must accept a connection. A warning, not a failure, so a
   service that is down for its own reasons does not fail every deploy.

Standard library only: it runs with the server's system python3.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NETWORK = "sharedllm_net"
DOCKER_RANGE = ipaddress.ip_network("172.16.0.0/12")
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")

#: What each host-network service reaches, by its compose service name. These
#: are the services/config.py names the service's own code uses; a name it does
#: not use would only add noise. Keep in step when a service starts calling
#: another one.
PROBES: dict[str, list[str]] = {
    "execution": [
        "IDENTITY_SVC_URL", "TELEMETRY_SVC_URL", "STORAGE_SVC_URL", "LOGGING_SVC_URL",
        "RAG_SVC_URL", "WORKSPACE_RUNTIME_SVC_URL", "GEO_SVC_URL", "BIBLE_SVC_URL",
        "HOMEHUB_URL", "GARDEN_SVC_URL", "CHAT_SVC_URL", "CONTROL_PLANE_URL", "GATEWAY_INTERNAL_URL",
        "ALPACA_WEB_URL",
    ],
    "homehub": ["IDENTITY_SVC_URL", "EXECUTION_SVC_URL", "GEO_SVC_URL", "ALPACA_WEB_URL"],
}

#: Run inside a container: load the runtime config the way the service does at
#: startup (Identity's settings over .env), then try a TCP connection to each
#: named address. Prints one JSON list.
PROBE_CODE = r"""
import asyncio, json, socket, sys, urllib.parse
sys.path.insert(0, "/app")
from services import config as c
try:
    asyncio.run(c.resolve_runtime_config())
except Exception:
    pass
out = []
for name in sys.argv[1:]:
    url = str(getattr(c, name, "") or "").split(",")[0].strip()
    if not url:
        out.append([name, "", "unset"]); continue
    u = urllib.parse.urlparse(url)
    port = u.port or {"https": 443, "redis": 6379}.get(u.scheme, 80)
    try:
        socket.create_connection((u.hostname, port), timeout=3).close()
        out.append([name, url, "ok"])
    except Exception as e:
        out.append([name, url, f"{type(e).__name__}: {e}"[:160]])
print(json.dumps(out))
"""


# ---- pure checks (unit tested) ---------------------------------------------

def docker_ips(text: str) -> list[str]:
    """The Docker-range IPv4 addresses in ``text``, in order, without repeats."""
    seen: list[str] = []
    for m in IPV4.finditer(text or ""):
        try:
            ip = ipaddress.ip_address(m.group(1))
        except ValueError:
            continue
        if ip in DOCKER_RANGE and m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def stale_reason(ip: str, subnet: str, fixed: set[str]) -> str | None:
    """Why a stored Docker address will not keep working, or None if it will.

    ``fixed`` holds the addresses that survive a recreate: compose's
    ``ipv4_address`` pins and the network's gateway.
    """
    net = ipaddress.ip_network(subnet)
    if ipaddress.ip_address(ip) not in net:
        return f"not on the current network {subnet}"
    if ip not in fixed:
        return "a container address that changes when the container is recreated"
    return None


def nameservers(resolv_text: str) -> list[str]:
    return [line.split()[1] for line in (resolv_text or "").splitlines()
            if line.strip().startswith("nameserver") and len(line.split()) > 1]


def stale_nameservers(resolv_text: str, dns_ip: str) -> list[str]:
    """Docker-range nameservers that are not the DNS container's address."""
    return [ns for ns in nameservers(resolv_text)
            if ns in docker_ips(ns) and ns != dns_ip]


# ---- gathering ---------------------------------------------------------------

def sh(*args: str) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def network_facts(name: str) -> tuple[str, str, set[str], str | None, list[dict]]:
    """(subnet, project, fixed addresses, DNS container address, containers)."""
    net = json.loads(sh("docker", "network", "inspect", name))[0]
    ipam = (net.get("IPAM") or {}).get("Config") or [{}]
    subnet = ipam[0].get("Subnet", "")
    fixed = {ipam[0]["Gateway"]} if ipam[0].get("Gateway") else set()
    project = (net.get("Labels") or {}).get("com.docker.compose.project", "")
    ids = list((net.get("Containers") or {}).keys())
    containers = json.loads(sh("docker", "inspect", *ids)) if ids else []
    dns_ip = None
    for c in containers:
        n = (c["NetworkSettings"]["Networks"] or {}).get(name) or {}
        pinned = (n.get("IPAMConfig") or {}).get("IPv4Address")
        if pinned:
            fixed.add(pinned)
        if (c["Config"]["Labels"] or {}).get("com.docker.compose.service") == "dns":
            dns_ip = n.get("IPAddress") or None
    return subnet, project, fixed, dns_ip, containers


def host_network_containers(project: str) -> list[dict]:
    ids = sh("docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}").split()
    if not ids:
        return []
    return [c for c in json.loads(sh("docker", "inspect", *ids))
            if c["HostConfig"].get("NetworkMode") == "host"]


def identity_settings(env: dict[str, str]) -> dict[str, str] | None:
    base = (env.get("HOST_IDENTITY_SVC_URL") or "http://127.0.0.1:8001").rstrip("/")
    req = urllib.request.Request(f"{base}/api/settings",
                                 headers={"X-Internal-Secret": env.get("INTERNAL_SECRET", "")})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
    except Exception:
        return None
    if isinstance(data, dict):
        data = data.get("settings", data)
    if isinstance(data, dict):
        return {str(k): str(v or "") for k, v in data.items()}
    return {str(s.get("key")): str(s.get("value") or "") for s in data if isinstance(s, dict)}


# ---- main ----------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    ap.add_argument("--network", default=NETWORK)
    ap.add_argument("--root", type=Path, default=ROOT, help="the checkout (default: this script's)")
    args = ap.parse_args()
    root = args.root.resolve()

    fails: list[str] = []
    warns: list[str] = []
    subnet, project, fixed, dns_ip, _ = network_facts(args.network)
    print(f"[OK] wiring: network {args.network} is {subnet}; DNS container at {dns_ip or 'none'}")

    # 1. Stale addresses in stored settings, .env and resolver files on disk.
    env = read_env(root / ".env")
    sources: list[tuple[str, str]] = [(f".env {k}", v) for k, v in env.items()]
    settings = identity_settings(env)
    if settings is None:
        warns.append("could not read Identity's settings, so they were not checked")
    else:
        sources += [(f"Identity setting {k}", v) for k, v in settings.items()]
    for f in sorted((root / "data").glob("*resolv*.conf")) + sorted((root / "services").glob("*/resolv.conf")):
        sources.append((str(f.relative_to(root)), f.read_text()))
    for where, text in sources:
        for ip in docker_ips(text):
            why = stale_reason(ip, subnet, fixed)
            if why:
                fails.append(f"{where} names {ip}, {why}")

    # 2 and 3. Each host-network container: its resolver, then what it reaches.
    for c in host_network_containers(project):
        name = c["Name"].lstrip("/")
        service = (c["Config"]["Labels"] or {}).get("com.docker.compose.service", "")
        try:
            resolv = sh("docker", "exec", name, "cat", "/etc/resolv.conf")
        except subprocess.CalledProcessError:
            resolv = ""
        for ns in stale_nameservers(resolv, dns_ip or ""):
            fails.append(f"{name} asks DNS at {ns}, but the DNS container is at {dns_ip}")
        names = PROBES.get(service)
        if not names:
            continue
        try:
            out = sh("docker", "exec", "-w", "/app", name, "python", "-c", PROBE_CODE, *names)
            results = json.loads(out.strip().splitlines()[-1])
        except Exception as e:  # noqa: BLE001 - report, never crash the deploy
            warns.append(f"{name}: could not run the reachability check ({type(e).__name__})")
            continue
        bad = [r for r in results if r[2] not in ("ok", "unset")]
        for var, url, err in bad:
            warns.append(f"{name} cannot reach {var} {url} ({err})")
        if not bad:
            print(f"[OK] wiring: {name} reaches all {len(results)} addresses it uses")

    for w in warns:
        print(f"[WARN] wiring: {w}")
    for f in fails:
        print(f"[FAIL] wiring: {f}")
    if not fails:
        print("[OK] wiring: no stale Docker addresses")
    return 1 if fails or (args.strict and warns) else 0


if __name__ == "__main__":
    sys.exit(main())
