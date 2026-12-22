"""Waypoint checkpoints for Raven missions.

A waypoint captures the mission loop state plus a workspace revision so a
mission can roll back to a known-good point. The workspace snapshot itself is
created/restored by workspace_runtime (git-based); this module owns the
in-memory/serialized waypoint record and selection logic.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_WAYPOINTS = 20


@dataclass
class Waypoint:
    id: str
    iteration: int
    reason: str
    workspace_revision: str | None = None
    created_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "iteration": self.iteration,
            "reason": self.reason,
            "workspace_revision": self.workspace_revision,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Waypoint:
        return cls(
            id=str(data.get("id") or ""),
            iteration=int(data.get("iteration") or 0),
            reason=str(data.get("reason") or ""),
            workspace_revision=(str(data["workspace_revision"]) if data.get("workspace_revision") else None),
            created_at=float(data.get("created_at") or 0.0),
            metadata=dict(data.get("metadata") or {}),
        )


def _next_waypoint_id(existing: list[Waypoint]) -> str:
    n = len(existing) + 1
    existing_ids = {w.id for w in existing}
    while f"wp-{n}" in existing_ids:
        n += 1
    return f"wp-{n}"


def create_waypoint(
    waypoints: list[Waypoint],
    *,
    iteration: int,
    reason: str,
    workspace_revision: str | None = None,
    created_at: float = 0.0,
    metadata: dict[str, Any] | None = None,
    max_waypoints: int = MAX_WAYPOINTS,
) -> tuple[Waypoint, list[Waypoint]]:
    """Append a waypoint and return (new_waypoint, updated_list)."""
    wp = Waypoint(
        id=_next_waypoint_id(waypoints),
        iteration=iteration,
        reason=reason,
        workspace_revision=workspace_revision,
        created_at=created_at,
        metadata=dict(metadata or {}),
    )
    updated = [*waypoints, wp]
    if len(updated) > max_waypoints:
        updated = updated[-max_waypoints:]
    return wp, updated


def select_rollback_target(
    waypoints: list[Waypoint],
    *,
    waypoint_id: str | None = None,
    before_iteration: int | None = None,
) -> Waypoint | None:
    """Pick the waypoint to roll back to.

    - explicit waypoint_id wins
    - else the latest waypoint strictly before before_iteration
    - else the latest waypoint
    """
    if not waypoints:
        return None
    if waypoint_id:
        for wp in reversed(waypoints):
            if wp.id == waypoint_id:
                return wp
        return None
    if before_iteration is not None:
        candidates = [wp for wp in waypoints if wp.iteration < before_iteration]
        if candidates:
            return candidates[-1]
        return None
    return waypoints[-1]


def waypoints_to_checkpoint(waypoints: list[Waypoint]) -> list[dict[str, Any]]:
    return [wp.to_dict() for wp in waypoints]


def waypoints_from_checkpoint(data: Any) -> list[Waypoint]:
    if not isinstance(data, list):
        return []
    out: list[Waypoint] = []
    for item in data:
        if isinstance(item, dict) and item.get("id"):
            try:
                out.append(Waypoint.from_dict(item))
            except Exception:
                continue
    return out
