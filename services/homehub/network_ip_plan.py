"""Deterministic IP assignment planning for home/lab networks.

This module builds stable, non-random IP bands by device class/role from a
configurable base subnet (for example a /23). It contains no household-specific
addresses, MACs, or host names; callers supply the base CIDR and any overrides.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address, IPv4Network

# Generic device classes. Order defines deterministic band placement.
DEFAULT_ROLE_ORDER: tuple[str, ...] = (
    "infrastructure",
    "servers",
    "cameras_hubs",
    "switches_lights",
    "mobile_workstations",
    "guest_rv",
)

# Default host slots per role sized to fit comfortably inside a /23 (510 usable
# hosts) while leaving explicit headroom. These are counts, not addresses.
DEFAULT_ROLE_HOST_COUNTS: dict[str, int] = {
    "infrastructure": 32,
    "servers": 64,
    "cameras_hubs": 64,
    "switches_lights": 96,
    "mobile_workstations": 128,
    "guest_rv": 64,
}


class IPPlanError(ValueError):
    """Raised when an IP plan cannot be built safely."""


@dataclass(frozen=True)
class RoleBand:
    role: str
    start: str
    end: str
    total_addresses: int
    usable_hosts: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class IPPlan:
    base_cidr: str
    network_address: str
    broadcast_address: str
    prefixlen: int
    total_addresses: int
    usable_addresses: int
    gateway_reserved: str
    bands: list[RoleBand]
    headroom_addresses: int
    headroom_start: str | None
    headroom_end: str | None

    def to_dict(self) -> dict:
        data = asdict(self)
        data["bands"] = [b.to_dict() for b in self.bands]
        return data

    def band_for_role(self, role: str) -> RoleBand:
        normalized = _normalize_role(role)
        for band in self.bands:
            if band.role == normalized:
                return band
        raise IPPlanError(f"unknown role: {role!r}")


def _normalize_role(name: str) -> str:
    normalized = "_".join(name.strip().lower().replace("-", " ").replace("/", " ").split())
    if not normalized:
        raise IPPlanError("role name must not be empty")
    return normalized


def _next_power_of_two(n: int) -> int:
    if n < 1:
        return 1
    p = 1
    while p < n:
        p *= 2
    return p


def _band_block_size(host_count: int) -> int:
    """Deterministic block size for a band.

    Uses the next power-of-two >= host_count, with a minimum of 4 so a band has
    room beyond network/broadcast addresses when interpreted as a subnet.
    """
    if host_count < 1:
        raise IPPlanError("host_count must be >= 1")
    return max(4, _next_power_of_two(host_count))


def build_ip_plan(
    base_cidr: str,
    *,
    role_order: Sequence[str] = DEFAULT_ROLE_ORDER,
    role_host_counts: Mapping[str, int] | None = None,
    reserve_gateway: bool = True,
) -> IPPlan:
    """Build a deterministic IP plan for ``base_cidr``.

    Bands are allocated contiguously in ``role_order``. Each band gets a
    power-of-two block sized for its requested host count. The layout is
    deterministic: same inputs always yield the same bands.

    No addresses are assigned randomly and no household-specific data is used.
    """
    try:
        network = IPv4Network(base_cidr, strict=False)
    except Exception as e:
        raise IPPlanError(f"invalid IPv4 CIDR {base_cidr!r}: {e}") from e

    if network.prefixlen > 30:
        raise IPPlanError("base subnet is too small for role bands")

    order = [_normalize_role(r) for r in role_order]
    if not order:
        raise IPPlanError("role_order must not be empty")
    if len(set(order)) != len(order):
        raise IPPlanError("role_order contains duplicate roles")

    raw_counts = role_host_counts or DEFAULT_ROLE_HOST_COUNTS
    counts: dict[str, int] = {_normalize_role(k): int(v) for k, v in raw_counts.items()}
    for role in order:
        if role not in counts:
            raise IPPlanError(f"missing host count for role {role!r}")
        if counts[role] < 1:
            raise IPPlanError(f"host count for role {role!r} must be >= 1")

    total = network.num_addresses
    base_int = int(network.network_address)
    gateway_ip = str(IPv4Address(base_int + 1)) if reserve_gateway and total >= 4 else ""

    # Allocate aligned power-of-two blocks. If alignment would overflow the base
    # subnet, fall back to tight contiguous packing (still deterministic).
    bands = _allocate_bands(network, order, counts, aligned=True)
    if bands is None:
        bands = _allocate_bands(network, order, counts, aligned=False)
    if bands is None:
        raise IPPlanError(f"base subnet {network} is too small for requested role bands")

    last_end = int(IPv4Address(bands[-1].end))
    cursor = (last_end - base_int) + 1
    headroom = total - cursor
    headroom_start = str(IPv4Address(base_int + cursor)) if headroom > 0 else None
    headroom_end = str(network.broadcast_address) if headroom > 0 else None

    plan = IPPlan(
        base_cidr=str(network),
        network_address=str(network.network_address),
        broadcast_address=str(network.broadcast_address),
        prefixlen=network.prefixlen,
        total_addresses=total,
        usable_addresses=max(total - 2, 0),
        gateway_reserved=gateway_ip,
        bands=bands,
        headroom_addresses=headroom,
        headroom_start=headroom_start,
        headroom_end=headroom_end,
    )
    _validate_no_overlap(plan)
    return plan


def _allocate_bands(
    network: IPv4Network,
    order: list[str],
    counts: dict[str, int],
    *,
    aligned: bool,
) -> list[RoleBand] | None:
    base_int = int(network.network_address)
    total = network.num_addresses
    cursor = 0
    bands: list[RoleBand] = []
    for role in order:
        block = _band_block_size(counts[role])
        if aligned and cursor % block != 0:
            cursor = ((cursor // block) + 1) * block
        if cursor + block > total:
            return None
        start = base_int + cursor
        end = start + block - 1
        # usable hosts exclude the block's first/last address; also the base
        # network/broadcast and reserved gateway are excluded by allocator.
        usable = max(block - 2, 0)
        bands.append(
            RoleBand(
                role=role,
                start=str(IPv4Address(start)),
                end=str(IPv4Address(end)),
                total_addresses=block,
                usable_hosts=usable,
            )
        )
        cursor += block
    return bands


def _validate_no_overlap(plan: IPPlan) -> None:
    network = IPv4Network(plan.base_cidr, strict=False)
    ranges: list[tuple[int, int, str]] = []
    for band in plan.bands:
        s = int(IPv4Address(band.start))
        e = int(IPv4Address(band.end))
        if s < int(network.network_address) or e > int(network.broadcast_address):
            raise IPPlanError(f"band {band.role!r} falls outside base subnet {plan.base_cidr}")
        if s > e:
            raise IPPlanError(f"band {band.role!r} has invalid range")
        for s2, e2, r2 in ranges:
            if not (e < s2 or e2 < s):
                raise IPPlanError(f"bands overlap: {band.role!r} and {r2!r}")
        ranges.append((s, e, band.role))
    # headroom must not overlap bands
    if plan.headroom_start and plan.headroom_end:
        hs = int(IPv4Address(plan.headroom_start))
        he = int(IPv4Address(plan.headroom_end))
        for s, e, r in ranges:
            if not (e < hs or he < s):
                raise IPPlanError(f"headroom overlaps band {r!r}")


def validate_plan(plan: IPPlan) -> None:
    """Public validation helper; raises IPPlanError on inconsistency."""
    _validate_no_overlap(plan)
    seen: set[str] = set()
    for band in plan.bands:
        if band.role in seen:
            raise IPPlanError(f"duplicate role in plan: {band.role!r}")
        seen.add(band.role)
    if plan.headroom_addresses < 0:
        raise IPPlanError("headroom_addresses must not be negative")


def reserved_addresses(plan: IPPlan) -> set[str]:
    """Addresses that must never be auto-allocated (network, broadcast, gateway)."""
    network = IPv4Network(plan.base_cidr, strict=False)
    reserved = {str(network.network_address), str(network.broadcast_address)}
    if plan.gateway_reserved:
        reserved.add(plan.gateway_reserved)
    return reserved


def allocate_ip_for_device(
    plan: IPPlan,
    role: str,
    device_key: str,
    *,
    salt: str = "",
) -> str:
    """Deterministically allocate an IP within ``role`` for ``device_key``.

    The same (plan, role, device_key, salt) always yields the same IP. No
    randomness is used. ``device_key`` should be a stable identifier supplied by
    the caller (e.g. an inventory ID or MAC); this module does not embed any.
    """
    band = plan.band_for_role(role)
    key = str(device_key).strip()
    if not key:
        raise IPPlanError("device_key must not be empty")

    blocked = {IPv4Address(a) for a in reserved_addresses(plan)}
    start = IPv4Address(band.start)
    end = IPv4Address(band.end)
    candidates = [IPv4Address(int(start) + i) for i in range(int(end) - int(start) + 1)]
    candidates = [ip for ip in candidates if ip not in blocked]
    if not candidates:
        raise IPPlanError(f"no allocatable addresses in role {band.role!r}")

    digest = hashlib.sha256(
        f"{plan.base_cidr}|{band.role}|{key}|{salt}".encode()
    ).hexdigest()
    idx = int(digest, 16) % len(candidates)
    return str(candidates[idx])


def format_plan(plan: IPPlan) -> str:
    """Human-readable deterministic plan summary (no household data)."""
    lines = [
        f"Base subnet: {plan.base_cidr} ({plan.network_address} - {plan.broadcast_address})",
        f"Gateway reserved: {plan.gateway_reserved or '(none)'}",
        f"Usable addresses: {plan.usable_addresses}  Headroom: {plan.headroom_addresses}",
    ]
    for b in plan.bands:
        lines.append(
            f"- {b.role}: {b.start} - {b.end} ({b.total_addresses} addrs, {b.usable_hosts} usable slots)"
        )
    if plan.headroom_start and plan.headroom_end:
        lines.append(f"- headroom: {plan.headroom_start} - {plan.headroom_end}")
    return "\n".join(lines)
