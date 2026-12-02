"""Which Health hub cards a person wants: the switches and the dashboard layout.

Every metric can be turned off ("Opt-in and quiet" in docs/HEALTH_HUB.md).
Turning a card off hides it on the person's own screens and keeps the chat
coach from bringing it up; it never deletes data and never changes what a
family member was granted. Fasting is the one card that starts off, and it is
adults-only: a profile in kid mode or under 18 never gets it.

The dashboard layout is a separate choice: the same cards, in the person's own
order, with a size and a hidden flag each. Every known card is always in the
resolved layout, so a card added by a later release appears without rewriting
what the person already arranged.
"""
from __future__ import annotations

from typing import Any

#: key -> (label, on by default, adults only). Order is the settings order.
SWITCHES: dict[str, tuple[str, bool, bool]] = {
    "readiness": ("Readiness score", True, False),
    "checkin": ("Morning check-in", True, False),
    "sleep": ("Sleep", True, False),
    "nutrition": ("Food", True, False),
    "water": ("Water", True, False),
    "steps": ("Steps", True, False),
    "active_minutes": ("Active minutes", True, False),
    "streaks": ("Streaks", True, False),
    "weekly_digest": ("Weekly digest", True, False),
    "family_challenge": ("Family challenge", True, False),
    "cheers": ("Cheers", True, False),
    "lessons": ("Lessons", True, False),
    "coach": ("Coach and reminders", True, False),
    "jarvis_use": ("What you do in Jarvis", True, False),
    "fasting": ("Fasting window", False, True),
}

#: Card size choices on the dashboard. Small is one grid cell, medium two and
#: large the full row on a wide screen; a phone stacks every card.
DASHBOARD_SIZES = ("small", "medium", "large")

#: key -> (label, shown by default). Order is the order of a fresh dashboard.
#: Cards the doc puts behind a first tap or a later phase start hidden, so a
#: new dashboard is a calm set of the numbers a person checks daily.
DASHBOARD_CARDS: dict[str, tuple[str, bool]] = {
    "readiness": ("Readiness", True),
    "rings": ("Rings", True),
    "steps": ("Steps", True),
    "active_minutes": ("Active Minutes", True),
    "sleep": ("Sleep", True),
    "nutrition": ("Food", True),
    "water": ("Water", True),
    "fasting": ("Fasting", False),
    "cycle": ("Cycle", False),
    "screen_time": ("Screen Time", False),
    "family_challenge": ("Family Challenge", True),
    "shared_with_you": ("Shared with you", True),
    "digital_wellbeing": ("Screen use", True),
    "cheers": ("Cheers", False),
    "coach": ("Coach", False),
    "lessons": ("Micro Lesson", False),
    "weekly_digest": ("Weekly Digest", False),
    "jarvis_use": ("What you do in Jarvis", False),
    "streaks": ("Streaks", True),
}

DEFAULT_SIZE = "medium"


def catalog(*, minor: bool) -> list[dict[str, Any]]:
    """The switches a person may change, for the settings screen."""
    return [
        {"key": key, "label": label, "default": default}
        for key, (label, default, adults_only) in SWITCHES.items()
        if not (adults_only and minor)
    ]


def resolve(stored: dict[str, Any] | None, *, minor: bool) -> dict[str, bool]:
    """Every switch with the person's choice, else its default.

    Adults-only switches are always off for a minor, whatever is stored.
    """
    stored = stored or {}
    out: dict[str, bool] = {}
    for key, (_label, default, adults_only) in SWITCHES.items():
        value = stored.get(key)
        out[key] = False if adults_only and minor else (value if isinstance(value, bool) else default)
    return out


def validate(changes: dict[str, Any], *, minor: bool) -> dict[str, bool]:
    """Check a partial update; raises ``ValueError`` with a plain reason."""
    unknown = sorted(set(changes) - set(SWITCHES))
    if unknown:
        raise ValueError(f"unknown metrics: {', '.join(unknown)}; valid metrics: {', '.join(SWITCHES)}")
    clean: dict[str, bool] = {}
    for key, value in changes.items():
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        if value and minor and SWITCHES[key][2]:
            raise ValueError(f"{SWITCHES[key][0]} is for adults only")
        clean[key] = value
    return clean


def dashboard_catalog() -> list[dict[str, Any]]:
    """Every card the dashboard knows, in the order a fresh one uses."""
    return [
        {"key": key, "label": label, "default": default}
        for key, (label, default) in DASHBOARD_CARDS.items()
    ]


def resolve_dashboard(stored: Any) -> list[dict[str, Any]]:
    """The person's layout, with every known card present exactly once.

    A stored layout only records cards the person changed. Unknown keys and
    malformed entries are ignored rather than breaking the profile: the column
    may have been written by an older or newer release. New cards are appended
    in catalog order with their default visibility, so a release that adds one
    never disturbs an existing arrangement.
    """
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(stored, list):
        for entry in stored:
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            if key not in DASHBOARD_CARDS or key in seen:
                continue
            hidden = entry.get("hidden")
            size = entry.get("size")
            resolved.append(
                {
                    "key": key,
                    "label": DASHBOARD_CARDS[key][0],
                    "hidden": hidden if isinstance(hidden, bool) else not DASHBOARD_CARDS[key][1],
                    "size": size if size in DASHBOARD_SIZES else DEFAULT_SIZE,
                }
            )
            seen.add(key)
    for key, (label, shown) in DASHBOARD_CARDS.items():
        if key not in seen:
            resolved.append(
                {
                    "key": key,
                    "label": label,
                    "hidden": not shown,
                    "size": DEFAULT_SIZE,
                }
            )
    return resolved


def validate_dashboard(items: Any) -> list[dict[str, Any]]:
    """Check a full layout; raises ``ValueError`` with a plain reason.

    Every entry must be a known card, at most once, with a boolean hidden flag
    and one of the three sizes. A partial layout is allowed; ``resolve_dashboard``
    fills the rest on the way out.
    """
    if not isinstance(items, list):
        raise ValueError("dashboard must be a list of cards")
    clean: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            raise ValueError("each dashboard card must be an object")
        key = entry.get("key")
        if key not in DASHBOARD_CARDS:
            raise ValueError(f"unknown dashboard card: {key}; valid cards: {', '.join(DASHBOARD_CARDS)}")
        if key in seen:
            raise ValueError(f"{key} appears more than once")
        hidden = entry.get("hidden")
        if not isinstance(hidden, bool):
            raise ValueError(f"{key} must say whether it is hidden")
        size = entry.get("size")
        if size not in DASHBOARD_SIZES:
            raise ValueError(f"{key} size must be one of {', '.join(DASHBOARD_SIZES)}")
        clean.append({"key": key, "hidden": hidden, "size": size})
        seen.add(key)
    return clean
