"""Meal plan parser mirroring services/ui/src/lib/mealPlan.ts.

The plan uses one checklist line per day: "- [ ] Mon \u00b7 Chicken Chili"
This mirrors the parser in the UI to ensure consistency.
"""

import re
from typing import Any

PLAN_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

DAY_LINE = re.compile(r"^-\s*\[([ xX])\]\s*(Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:\s*\u00b7\s*(.+?))?\s*$", re.IGNORECASE)


def parse_meal_plan(body: str) -> dict[str, dict[str, Any]]:
    """Read the seven day lines out of a stored note; anything else is ignored.

    Returns a dict mapping day -> {"title": str | None, "cooked": bool}
    """
    plan: dict[str, dict[str, Any]] = {day: {"title": None, "cooked": False} for day in PLAN_DAYS}
    for raw in body.split("\n"):
        match = DAY_LINE.match(raw)
        if not match:
            continue
        day = PLAN_DAYS[
            next((i for i, d in enumerate(PLAN_DAYS) if d.lower() == match[2].lower()), 0)
        ]
        plan[day] = {"cooked": match[1].lower() == "x", "title": match[3].strip() if match[3] else None}
    return plan
