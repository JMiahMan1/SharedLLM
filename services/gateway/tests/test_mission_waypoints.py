"""Waypoint checkpoint records and rollback selection."""
from __future__ import annotations

from services.gateway.mission_waypoints import (
    create_waypoint,
    select_rollback_target,
    waypoints_from_checkpoint,
    waypoints_to_checkpoint,
)


def test_create_waypoint_appends_and_caps():
    wps = []
    for i in range(3):
        _wp, wps = create_waypoint(wps, iteration=i + 1, reason=f"iter-{i+1}", workspace_revision=f"sha{i+1}", created_at=float(i))
    assert [w.id for w in wps] == ["wp-1", "wp-2", "wp-3"]
    assert wps[-1].workspace_revision == "sha3"

    # cap
    wps2 = []
    for i in range(25):
        _, wps2 = create_waypoint(wps2, iteration=i, reason="x", max_waypoints=20)
    assert len(wps2) == 20
    assert wps2[0].iteration == 5
    assert wps2[-1].iteration == 24


def test_select_rollback_target():
    wps = []
    for i in (1, 5, 9):
        _, wps = create_waypoint(wps, iteration=i, reason=f"i{i}", workspace_revision=f"s{i}")
    assert select_rollback_target(wps).id == "wp-3"
    assert select_rollback_target(wps, waypoint_id="wp-2").id == "wp-2"
    assert select_rollback_target(wps, waypoint_id="missing") is None
    assert select_rollback_target(wps, before_iteration=9).id == "wp-2"
    assert select_rollback_target(wps, before_iteration=1) is None
    assert select_rollback_target([]) is None


def test_checkpoint_round_trip():
    wps = []
    _, wps = create_waypoint(wps, iteration=2, reason="checkpoint", workspace_revision="abc", created_at=1.5, metadata={"workspace_id": "w1"})
    payload = waypoints_to_checkpoint(wps)
    restored = waypoints_from_checkpoint(payload)
    assert len(restored) == 1
    assert restored[0].id == "wp-1"
    assert restored[0].workspace_revision == "abc"
    assert restored[0].metadata["workspace_id"] == "w1"
    assert waypoints_from_checkpoint("not-a-list") == []
    assert waypoints_from_checkpoint([{"no": "id"}]) == []
