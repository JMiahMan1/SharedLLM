"""Flavor & Health integration for Garden (Phase 9).

Connects cultivar flavor tags, family taste ratings, and nutrient highlights
(fdc-seed.db) with Health Hub (meal_loop, veg_servings, cook_nights) and
garden_recipes.py (flavor-aware harvest recipe suggestions + meal-plan demand
feedback for next season's seed list).
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

from services.garden.plant_seed import PlantSeed
from services.health.food_seed import FoodSeed

log = logging.getLogger("garden.flavor_health")

# Nutrient highlights mapping: crop family / species -> key nutrients
# Based on USDA FoodData Central categories
NUTRIENT_HIGHLIGHTS: dict[str, list[str]] = {
    "Solanaceae": ["vitamin_c", "lycopene", "potassium", "folate"],
    "Cucurbitaceae": ["vitamin_c", "vitamin_a", "potassium", "fiber"],
    "Brassicaceae": ["vitamin_c", "vitamin_k", "folate", "fiber", "calcium"],
    "Fabaceae": ["protein", "fiber", "iron", "folate", "potassium"],
    "Amaryllidaceae": ["vitamin_c", "vitamin_b6", "manganese", "quercetin"],
    "Apiaceae": ["vitamin_k", "vitamin_c", "potassium", "folate"],
    "Asteraceae": ["vitamin_a", "vitamin_k", "folate", "fiber"],
    "Rosaceae": ["vitamin_c", "fiber", "potassium", "antioxidants"],
    "Vitaceae": ["vitamin_c", "vitamin_k", "resveratrol", "antioxidants"],
    "Lamiaceae": ["vitamin_k", "iron", "calcium", "antioxidants"],
    "Poaceae": ["fiber", "thiamin", "niacin", "magnesium"],
    "Convolvulaceae": ["vitamin_a", "vitamin_c", "fiber", "potassium"],
    "Chenopodiaceae": ["vitamin_k", "vitamin_a", "iron", "magnesium"],
    "Amaranthaceae": ["vitamin_k", "vitamin_a", "iron", "magnesium", "folate"],
}

# Flavor compatibility for recipe matching
FLAVOR_PAIRINGS: dict[str, list[str]] = {
    "sweet": ["tangy", "spicy", "earthy", "smoky", "nutty"],
    "tangy": ["sweet", "spicy", "herbaceous", "umami"],
    "smoky": ["sweet", "spicy", "earthy", "umami"],
    "earthy": ["tangy", "citrusy", "herbaceous", "umami", "nutty"],
    "spicy": ["sweet", "tangy", "cool", "creamy", "citrusy"],
    "mild": ["herbaceous", "citrusy", "garlic", "umami"],
    "herbaceous": ["citrusy", "tangy", "earthy", "garlic", "nutty"],
    "citrusy": ["herbaceous", "spicy", "sweet", "floral"],
    "crisp": ["tangy", "creamy", "nutty", "spicy"],
    "floral": ["citrusy", "sweet", "honey", "tea"],
    "umami": ["sweet", "tangy", "earthy", "smoky", "nutty"],
    "nutty": ["sweet", "earthy", "smoky", "umami", "buttery"],
    "buttery": ["savory", "herbaceous", "garlic", "nutty"],
    "rich": ["tangy", "spicy", "acidic", "bitter"],
    "fruity": ["spicy", "tangy", "floral", "sweet"],
    "peppery": ["creamy", "sweet", "citrusy", "nutty"],
    "pungent": ["sweet", "acidic", "creamy", "fatty"],
    "minty": ["chocolate", "citrusy", "sweet", "fruit"],
    "anise": ["citrusy", "sweet", "savory"],
    "licorice": ["citrusy", "sweet", "anise"],
    "savory": ["buttery", "nutty", "earthy", "umami"],
    "bitter": ["sweet", "fatty", "salty", "sour"],
    "fresh": ["tangy", "herbaceous", "citrusy", "spicy"],
    "juicy": ["tangy", "sweet", "spicy", "salty"],
    "musky": ["sweet", "citrusy", "floral"],
    "honey": ["floral", "nutty", "spicy", "tea"],
    "jammy": ["nutty", "buttery", "savory", "cheese"],
    "piney": ["citrusy", "savory", "garlic", "roasted"],
    "woody": ["savory", "earthy", "smoky", "roasted"],
    "onion": ["umami", "savory", "sweet", "herbaceous"],
    "grassy": ["citrusy", "tangy", "herbaceous", "nutty"],
    "clean": ["citrusy", "herbaceous", "tangy"],
    "bright": ["earthy", "savory", "umami", "nutty"],
    "clove": ["sweet", "citrusy", "spicy", "baking"],
    "less_pungent": ["mild", "sweet", "creamy"],
    "stringy": ["sauce", "soup", "stew", "casserole"],
    "milky": ["sweet", "buttery", "grilling", "roasting"],
    "foxy": ["sweet", "jam", "jelly", "wine"],
    "tart": ["sweet", "buttery", "pastry", "savory"],
}


def parse_json_list(raw: Any) -> list[str]:
    """Parse a JSON list field from plant seed data, degrading to [] on bad input."""
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if x is not None]
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in parsed if x is not None] if isinstance(parsed, list) else []


def get_nutrient_highlights(species_ref: str | None, crop_family: str | None = None) -> list[str]:
    """Get key nutrient highlights for a species/crop family."""
    if crop_family:
        cf_lower = crop_family.strip().lower()
        for family, nutrients in NUTRIENT_HIGHLIGHTS.items():
            if family.lower() == cf_lower:
                return nutrients
    ref_lower = (species_ref or "").lower()
    if ref_lower:
        for family, nutrients in NUTRIENT_HIGHLIGHTS.items():
            if family.lower() in ref_lower:
                return nutrients
    return ["vitamins", "minerals", "fiber"]


def get_flavor_pairings(flavor_tags: list[str]) -> list[str]:
    """Get complementary flavor tags for recipe matching."""
    pairings = set()
    for tag in flavor_tags:
        if tag in FLAVOR_PAIRINGS:
            pairings.update(FLAVOR_PAIRINGS[tag])
    return list(pairings)


def calculate_flavor_match_score(
    harvest_flavors: list[str],
    recipe_flavors: list[str] | None = None,
    recipe_ingredients: list[str] | None = None,
) -> float:
    """Calculate flavor compatibility score between harvest and recipe.

    Returns a score 0-100 based on flavor tag overlap and complementary pairings.
    """
    if not harvest_flavors:
        return 0.0

    score = 0.0
    harvest_set = set(harvest_flavors)

    # Direct flavor overlap (exact match)
    if recipe_flavors:
        recipe_set = set(recipe_flavors)
        overlap = harvest_set & recipe_set
        score += len(overlap) * 15  # 15 points per matching flavor

    # Complementary pairings via ingredients
    if recipe_ingredients:
        # This would need ingredient->flavor mapping, simplified here
        for ingredient in recipe_ingredients:
            ingredient_lower = ingredient.lower()
            for flavor in harvest_flavors:
                if flavor in ingredient_lower:
                    score += 10

    # Complementary flavor pairings
    for flavor in harvest_flavors:
        pairings = FLAVOR_PAIRINGS.get(flavor, [])
        if recipe_flavors:
            recipe_set = set(recipe_flavors)
            complementary = set(pairings) & recipe_set
            score += len(complementary) * 8  # 8 points per complementary flavor

    return min(score, 100.0)


def get_family_taste_rating_avg(harvest_logs: list[dict]) -> float | None:
    """Calculate average family taste rating from harvest logs."""
    ratings = [log.get("taste_rating") for log in harvest_logs if log.get("taste_rating")]
    if not ratings:
        return None
    return sum(ratings) / len(ratings)


def get_most_liked_cultivars(harvest_logs: list[dict], min_harvests: int = 2) -> list[dict]:
    """Get cultivars with highest average taste ratings."""
    cultivar_ratings: dict[str, list[int]] = {}
    for log in harvest_logs:
        species_ref = log.get("species_ref")
        rating = log.get("taste_rating")
        if species_ref and rating:
            cultivar_ratings.setdefault(species_ref, []).append(rating)

    results = []
    for species_ref, ratings in cultivar_ratings.items():
        if len(ratings) >= min_harvests:
            avg = sum(ratings) / len(ratings)
            results.append({
                "species_ref": species_ref,
                "avg_rating": round(avg, 1),
                "harvest_count": len(ratings),
                "ratings": ratings,
            })

    results.sort(key=lambda x: (-x["avg_rating"], -x["harvest_count"]))
    return results


_UNIT_TO_GRAMS: dict[str, float] = {
    "g": 1.0,
    "gram": 1.0,
    "grams": 1.0,
    "kg": 1000.0,
    "oz": 28.35,
    "lb": 453.592,
    "lbs": 453.592,
    "pint": 340.0,
    "quart": 680.0,
    "bunch": 60.0,
    "leaf": 5.0,
}


def map_harvest_to_nutrients(
    harvest_logs: list[dict],
    plant_seed: PlantSeed,
    food_seed: FoodSeed | None = None,
) -> list[dict]:
    """Map harvest logs to nutrient contributions using fdc-seed.db."""
    results = []
    for log_item in harvest_logs:
        species_ref = log_item.get("species_ref")
        quantity = float(log_item.get("quantity") or 0)
        unit = str(log_item.get("unit") or "lb").strip().lower()

        grams = quantity * _UNIT_TO_GRAMS.get(unit, 100.0)

        # Get species info from plant seed
        species = plant_seed.get(species_ref) if species_ref else None
        crop_family = species.get("crop_family") if species else None
        nutrient_highlights = get_nutrient_highlights(species_ref, crop_family)

        # Try to get more precise data from FDC seed
        fdc_nutrients = {}
        if food_seed and food_seed.present and species:
            common_name = species.get("common_name", "")
            fdc_results = food_seed.search(common_name, limit=1)
            if fdc_results:
                fdc = fdc_results[0]
                per_100g = fdc.get("per_100g", {})
                # Scale to actual harvest quantity
                factor = grams / 100.0
                fdc_nutrients = {k: round(v * factor, 1) for k, v in per_100g.items() if v is not None}

        results.append({
            "harvest_id": log_item.get("id"),
            "species_ref": species_ref,
            "common_name": species.get("common_name") if species else None,
            "quantity_grams": round(grams, 1),
            "nutrient_highlights": nutrient_highlights,
            "fdc_nutrients": fdc_nutrients,
        })

    return results


def get_meal_plan_demand_feedback(
    meal_loop_results: list[dict],
    garden_plans: list[dict],
    plant_seed: PlantSeed,
) -> dict:
    """Analyze meal plan to provide seed planning feedback for next season.

    Returns demand insights like:
    - Most used crop families/species in meal plan
    - Nutrient gaps that could be filled by garden crops
    - Suggested seeds for next season based on cooking habits
    """
    # Count crop usage in meal plan recipes
    crop_usage: Counter = Counter()

    for meal in meal_loop_results:
        recipe = meal.get("recipe", {})
        # Extract ingredients from recipe
        ingredients = recipe.get("ingredients", [])
        for ingredient in ingredients:
            # Try to match ingredient to crop family/species
            ingredient_lower = ingredient.lower()
            for crop_name in ["tomato", "pepper", "basil", "onion", "garlic", "carrot",
                              "lettuce", "spinach", "kale", "broccoli", "cucumber",
                              "zucchini", "eggplant", "bean", "pea", "corn", "potato",
                              "sweet potato", "squash", "pumpkin", "melon", "strawberry",
                              "blueberry", "raspberry", "blackberry", "apple", "peach",
                              "plum", "cherry", "grape", "fig", "herb"]:
                if crop_name in ingredient_lower:
                    crop_usage[crop_name] += 1

    # Get top crops from meal plan
    top_crops = [{"crop": crop, "count": count} for crop, count in crop_usage.most_common(10)]

    # Map to seed suggestions
    seed_suggestions = []
    for crop_data in top_crops:
        crop = crop_data["crop"]
        # Find matching species in plant seed
        search_results = plant_seed.search(crop, limit=3, category="vegetable")
        if not search_results:
            search_results = plant_seed.search(crop, limit=3, category="fruit")
        if not search_results:
            search_results = plant_seed.search(crop, limit=3, category="herb")

        for species in search_results:
            seed_suggestions.append({
                "species_ref": species.get("key"),
                "common_name": species.get("common_name"),
                "crop_family": species.get("crop_family"),
                "reason": f"Used {crop_data['count']} times in meal plan",
                "flavor_profile": parse_json_list(species.get("flavor_profile_json")),
                "culinary_uses": parse_json_list(species.get("culinary_uses_json")),
                "nutrient_highlights": get_nutrient_highlights(species.get("key"), species.get("crop_family")),
                "days_to_maturity": species.get("days_to_maturity"),
                "usda_zone_min": species.get("usda_zone_min"),
                "usda_zone_max": species.get("usda_zone_max"),
            })

    return {
        "top_crops_in_meal_plan": top_crops,
        "seed_suggestions": seed_suggestions[:10],  # Top 10 suggestions
        "nutrient_focus_areas": ["vitamin_c", "fiber", "potassium", "folate"],  # Default focus
    }


def enhance_recipe_matches_with_flavor(
    ready_ingredients: list[dict],
    recipe_matches: list[dict],
    plant_seed: PlantSeed,
) -> list[dict]:
    """Enhance recipe matches with flavor-aware scoring.

    Adds flavor_match_score and flavor_notes to each recipe match.
    """
    enhanced = []
    for recipe in recipe_matches:
        # Get flavor tags from matched ingredients
        matched_ingredients = recipe.get("matched_ingredients", [])
        all_harvest_flavors = []
        flavor_notes = []
        for ri in ready_ingredients:
            for alias in ri.get("culinary_aliases", []):
                if alias in matched_ingredients:
                    species = plant_seed.get(ri.get("species_ref", ""))
                    if species:
                        flavors = parse_json_list(species.get("flavor_profile_json"))
                        all_harvest_flavors.extend(flavors)
                        if flavors:
                            flavor_notes.append(f"{alias}: {', '.join(flavors)}")

        # Calculate flavor match score
        flavor_score = calculate_flavor_match_score(
            harvest_flavors=list(set(all_harvest_flavors)),
            recipe_flavors=None,
            recipe_ingredients=matched_ingredients,
        )

        enhanced.append({
            **recipe,
            "flavor_match_score": round(flavor_score, 1),
            "flavor_notes": flavor_notes,
            "matched_ingredients_detail": matched_ingredients,
        })

    # Re-sort by flavor match score (secondary to match_count)
    enhanced.sort(key=lambda m: (-m.get("match_count", 0), -m.get("flavor_match_score", 0)))
    return enhanced
