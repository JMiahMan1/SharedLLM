# services/common/alarm.py
"""Alarm defaults shared by Identity (the settings API) and Execution (alarm handling).

The user's default snooze duration lives in Identity (per-user alarm settings,
``GET/PUT /api/alarm/settings``). These constants are the product defaults and the
validation bounds both services apply, so the settings API, the phone notice
buttons, the kiosk and the voice path all agree on one range and one fallback.
"""
from __future__ import annotations

#: Snooze length used when the person has not configured one (minutes).
SNOOZE_DEFAULT_MINUTES = 9
#: Bounds for any snooze duration (minutes): a snooze shorter than a minute is
#: not a snooze; past two hours it is a new alarm, not a nap.
SNOOZE_MIN_MINUTES = 1
SNOOZE_MAX_MINUTES = 120


def validate_snooze_minutes(value: object) -> int:
    """Coerce/validate a snooze duration in minutes; raises ValueError when unusable."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"Snooze minutes must be a number from {SNOOZE_MIN_MINUTES} to {SNOOZE_MAX_MINUTES}.")
    try:
        # round() returns a float, so the int() cast is required (RUF046 cannot see it).
        minutes = int(round(float(value)))  # noqa: RUF046
    except (TypeError, ValueError):
        raise ValueError(f"Snooze minutes must be a number from {SNOOZE_MIN_MINUTES} to {SNOOZE_MAX_MINUTES}.") from None
    if minutes < SNOOZE_MIN_MINUTES or minutes > SNOOZE_MAX_MINUTES:
        raise ValueError(f"Snooze minutes must be from {SNOOZE_MIN_MINUTES} to {SNOOZE_MAX_MINUTES} (got {minutes}).")
    return minutes


def default_alarm_settings() -> dict:
    """The alarm settings every user starts with (Identity seeds/returns these)."""
    return {"default_snooze_minutes": SNOOZE_DEFAULT_MINUTES, "music": {}}
