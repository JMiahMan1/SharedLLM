from __future__ import annotations

import pytest

from services.homehub.network_ip_plan import (
    DEFAULT_ROLE_ORDER,
    IPPlanError,
    allocate_ip_for_device,
    build_ip_plan,
    format_plan,
    validate_plan,
)


def test_build_ip_plan_slash23_deterministic():
    plan_a = build_ip_plan("10.0.0.0/23")
    plan_b = build_ip_plan("10.0.0.0/23")

    assert plan_a.to_dict() == plan_b.to_dict()
    assert plan_a.base_cidr == "10.0.0.0/23"
    assert plan_a.prefixlen == 23
    assert plan_a.total_addresses == 512
    assert [b.role for b in plan_a.bands] == list(DEFAULT_ROLE_ORDER)
    assert plan_a.headroom_addresses > 0
    # bands must not overlap and must stay inside base
    validate_plan(plan_a)


def test_build_ip_plan_custom_roles_and_subnet():
    plan = build_ip_plan(
        "192.0.2.0/24",
        role_order=("infrastructure", "servers", "guest_rv"),
        role_host_counts={"infrastructure": 16, "servers": 32, "guest_rv": 32},
    )
    assert [b.role for b in plan.bands] == ["infrastructure", "servers", "guest_rv"]
    assert plan.base_cidr == "192.0.2.0/24"
    assert plan.headroom_addresses >= 0
    validate_plan(plan)


def test_allocate_ip_is_deterministic_and_in_band():
    plan = build_ip_plan("10.10.0.0/23")
    ip1 = allocate_ip_for_device(plan, "servers", "device-key-001")
    ip2 = allocate_ip_for_device(plan, "servers", "device-key-001")
    ip3 = allocate_ip_for_device(plan, "servers", "device-key-002")

    assert ip1 == ip2
    assert ip1 != ip3  # different key should normally map to different slot

    band = plan.band_for_role("servers")
    start = tuple(int(x) for x in band.start.split("."))
    end = tuple(int(x) for x in band.end.split("."))
    ipt = tuple(int(x) for x in ip1.split("."))
    assert start <= ipt <= end
    assert ip1 not in {plan.network_address, plan.broadcast_address, plan.gateway_reserved}


def test_allocate_ip_different_roles_different_bands():
    plan = build_ip_plan("10.20.0.0/23")
    infra = allocate_ip_for_device(plan, "infrastructure", "same-device")
    guest = allocate_ip_for_device(plan, "guest_rv", "same-device")
    assert infra != guest
    infra_band = plan.band_for_role("infrastructure")
    guest_band = plan.band_for_role("guest_rv")
    assert infra_band.start != guest_band.start


def test_invalid_inputs_raise():
    with pytest.raises(IPPlanError):
        build_ip_plan("not-a-cidr")
    with pytest.raises(IPPlanError):
        build_ip_plan("10.0.0.0/23", role_order=("servers", "servers"), role_host_counts={"servers": 16})
    with pytest.raises(IPPlanError):
        build_ip_plan("10.0.0.0/29", role_order=("a", "b", "c", "d"), role_host_counts={"a": 64, "b": 64, "c": 64, "d": 64})
    plan = build_ip_plan("10.0.0.0/23")
    with pytest.raises(IPPlanError):
        allocate_ip_for_device(plan, "servers", "")
    with pytest.raises(IPPlanError):
        allocate_ip_for_device(plan, "nope", "device-key")


def test_format_plan_contains_roles_and_headroom():
    plan = build_ip_plan("10.0.0.0/23")
    text = format_plan(plan)
    assert "Base subnet: 10.0.0.0/23" in text
    assert "servers" in text
    assert "headroom" in text
