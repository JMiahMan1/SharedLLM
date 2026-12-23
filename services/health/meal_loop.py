"""The nutrition loop: a cookbook recipe, the member's targets, the cook nights.

Three things already exist apart from each other:

* the family cookbook -- recipes are starred and ticked off in ``/recipes/*``,
  and a recipe states (or lets the USDA seed estimate) its ingredients;
* the member's own nutrition targets -- ``/nutrition/day`` shows the calorie
  range and macros that ``scoring.calorie_target`` builds from the profile;
* ``cook_nights`` -- the weekly challenge that counts days a dinner came from
  a family recipe (``challenges.py``).

This module is the arithmetic that joins them. It stays pure -- no database,
no clock, no network -- so the ranking can be tested on its own:

* ``per_serving`` turns a recipe's whole numbers into one plate;
* ``fit`` says whether one plate of a recipe suits one meal against the
  member's target, and why not when it does not;
* ``rank`` puts the recipes that fit first and is honest when a target or a
  recipe's nutrition is unknown.

Nothing is guessed. A recipe with no nutrition of its own is ``unknown``,
never ``fits``, and a member with no target gets their recipes unranked
instead of an invented range. A minor's result never carries calorie numbers
(``scoring`` already refuses a deficit for them); the status word is what a
child's page shows.
"""
from __future__ import annotations

__all__ = [
    "MAX_CANDIDATES",
    "fit",
    "meal_share",
    "per_serving",
    "rank",
]

#: How much of a day's calorie range one meal is expected to be. These are
#: guidance proportions (a normal dinner is the day's biggest plate), not
#: prescriptions; a meal outside its own band is "light" or "heavy", and the
#: member still decides.
MEAL_SHARE: dict[str, float] = {
    "breakfast": 0.25,
    "lunch": 0.30,
    "dinner": 0.35,
    "snack": 0.10,
}
#: A meal the plan does not name is compared like a dinner.
DEFAULT_MEAL_SHARE = 0.35

#: Recipes one request will rank; a huge cookbook is capped rather than walked
#: in full, and the cap is reported by the caller.
MAX_CANDIDATES = 60

#: Status words, best first; ``unknown`` is last because nothing is known.
_STATUS_ORDER = {"fits": 0, "light": 1, "heavy": 1, "unknown": 2}


def meal_share(meal: str) -> float:
    """The part of the day's range one meal is allowed to be."""
    return MEAL_SHARE.get((meal or "").strip().lower(), DEFAULT_MEAL_SHARE)


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def per_serving(
    calories=None,
    protein_g=None,
    carbs_g=None,
    fat_g=None,
    servings=None,
) -> dict | None:
    """One serving of a recipe, or ``None`` when it states no calories.

    ``servings`` is how many plates the recipe makes; a missing or non-positive
    count means the numbers already describe one plate. The result is a plate,
    never a guess at what a serving is.
    """
    total = _number(calories)
    if total is None or total <= 0:
        return None
    count = _number(servings)
    divisor = count if count and count > 0 else 1.0
    out = {"calories": round(total / divisor, 1)}
    for field, value in (("protein_g", protein_g), ("carbs_g", carbs_g), ("fat_g", fat_g)):
        number = _number(value)
        out[field] = None if number is None else round(number / divisor, 1)
    return out


def _target_bounds(target: dict | None, share: float) -> tuple[float, float] | None:
    """The calorie window one meal may fall in, or ``None`` without a target."""
    if not target or target.get("kind") == "unavailable":
        return None
    low, high = _number(target.get("min")), _number(target.get("max"))
    if low is None or high is None or low <= 0 or high < low:
        return None
    return low * share, high * share


def fit(nutrition: dict | None, target: dict | None, *, meal: str = "dinner") -> dict:
    """Whether one plate suits ``meal`` against the member's target.

    ``status`` is ``fits`` when the plate lands inside the meal's share of the
    calorie range, ``light`` below it, ``heavy`` above it, and ``unknown`` when
    the recipe or the target does not say enough to compare. ``window`` and
    ``delta_kcal`` are only present when both sides are known, so a caller
    never renders a number that came from nowhere.
    """
    share = meal_share(meal)
    if nutrition is None or nutrition.get("calories") is None:
        return {
            "status": "unknown",
            "meal": meal,
            "reason": "This recipe states no nutrition yet, so it cannot be compared with a target.",
        }
    bounds = _target_bounds(target, share)
    if bounds is None:
        return {
            "status": "unknown",
            "meal": meal,
            "reason": "Add the missing profile details to compare recipes with your target.",
        }
    low, high = bounds
    calories = float(nutrition["calories"])
    if calories < low:
        status = "light"
        delta = round(calories - low, 1)
    elif calories > high:
        status = "heavy"
        delta = round(calories - high, 1)
    else:
        status = "fits"
        delta = 0.0
    return {
        "status": status,
        "meal": meal,
        "share": round(share, 2),
        "window": {"min": round(low), "max": round(high)},
        "delta_kcal": delta,
    }


def _distance(entry: dict, target: dict | None, share: float) -> float:
    """How far a plate is from the middle of its meal window (relative)."""
    nutrition = entry.get("per_serving") or {}
    calories = _number(nutrition.get("calories"))
    bounds = _target_bounds(target, share)
    if calories is None or bounds is None:
        return 0.0
    low, high = bounds
    middle = (low + high) / 2 or 1.0
    return abs(calories - middle) / middle


def rank(
    candidates: list[dict],
    target: dict | None,
    *,
    meal: str = "dinner",
    limit: int | None = None,
) -> list[dict]:
    """Recipes ordered for ``meal``: those that fit first, then the near misses.

    Each candidate carries the recipe's own numbers (``recipe``, ``calories``,
    ``protein_g``, ``carbs_g``, ``fat_g``, ``servings``) and may carry
    ``rating``/``made`` for the page. The result adds ``per_serving`` and
    ``fit``. Ordering is stable and explainable: status, then how far the plate
    sits from the middle of the window, then the recipe path -- so two recipes
    that fit equally well still come back in a fixed order.
    """
    share = meal_share(meal)
    scored: list[dict] = []
    for candidate in (candidates or [])[:MAX_CANDIDATES]:
        if not candidate.get("recipe"):
            continue
        nutrition = per_serving(
            candidate.get("calories"),
            candidate.get("protein_g"),
            candidate.get("carbs_g"),
            candidate.get("fat_g"),
            candidate.get("servings"),
        )
        entry = {**candidate, "per_serving": nutrition, "fit": fit(nutrition, target, meal=meal)}
        entry["_order"] = _STATUS_ORDER.get(entry["fit"]["status"], 2)
        entry["_distance"] = _distance(entry, target, share)
        scored.append(entry)
    scored.sort(key=lambda item: (item["_order"], item["_distance"], item.get("recipe") or ""))
    for entry in scored:
        entry.pop("_order", None)
        entry.pop("_distance", None)
    return scored[:limit] if limit else scored
