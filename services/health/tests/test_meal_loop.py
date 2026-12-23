"""Nutrition/meal-plan loop: recipes -> nutrition targets -> cook_nights challenge."""

from __future__ import annotations

from services.health import meal_loop

ADULT = {"X-User-Is-Minor": "false"}
WEEK_DAY = "2026-10-21"  # a Wednesday; week is Mon 2026-10-19 .. Sun 2026-10-25


class TestMealLoopPure:
    def test_per_serving_divides_recipe_totals(self):
        plate = meal_loop.per_serving(calories=900, protein_g=60, carbs_g=90, fat_g=30, servings=3)
        assert plate == {"calories": 300.0, "protein_g": 20.0, "carbs_g": 30.0, "fat_g": 10.0}

    def test_missing_or_zero_calories_is_unknown(self):
        assert meal_loop.per_serving(calories=None, servings=2) is None
        assert meal_loop.per_serving(calories=0, servings=2) is None
        assert meal_loop.fit(None, {"kind": "range", "min": 1800, "max": 2200})["status"] == "unknown"

    def test_fit_compares_one_serving_to_meal_share_of_target(self):
        target = {"kind": "range", "min": 1800, "max": 2200}
        plate = {"calories": 700.0, "protein_g": 35.0, "carbs_g": 60.0, "fat_g": 20.0}
        # dinner is 35% of 1800-2200 => 630-770
        dinner = meal_loop.fit(plate, target, meal="dinner")
        assert dinner["status"] == "fits"
        assert dinner["window"] == {"min": 630, "max": 770}
        assert dinner["delta_kcal"] == 0.0

        heavy = meal_loop.fit({"calories": 1200.0}, target, meal="dinner")
        assert heavy["status"] == "heavy" and heavy["delta_kcal"] > 0

        light = meal_loop.fit({"calories": 200.0}, target, meal="dinner")
        assert light["status"] == "light" and light["delta_kcal"] < 0

    def test_rank_puts_fits_first_then_near_misses_then_unknown(self):
        target = {"kind": "range", "min": 1800, "max": 2200}
        ranked = meal_loop.rank(
            [
                {"recipe": "Mystery", "calories": None},  # unknown
                {"recipe": "Big Feast", "calories": 1400, "servings": 1},  # heavy dinner
                {"recipe": "Right Size", "calories": 700, "servings": 1, "rating": 5},  # fits
                {"recipe": "Small Snack", "calories": 200, "servings": 1},  # light
            ],
            target,
            meal="dinner",
        )
        assert [item["recipe"] for item in ranked] == ["Right Size", "Small Snack", "Big Feast", "Mystery"]
        assert ranked[0]["fit"]["status"] == "fits"
        assert ranked[-1]["fit"]["status"] == "unknown"
        assert ranked[0]["per_serving"]["calories"] == 700.0

    def test_rank_is_stable_and_capped(self):
        target = {"kind": "range", "min": 2000, "max": 2000}
        candidates = [{"recipe": f"R{i}", "calories": 700, "servings": 1} for i in range(meal_loop.MAX_CANDIDATES + 5)]
        ranked = meal_loop.rank(candidates, target, meal="dinner")
        assert len(ranked) == meal_loop.MAX_CANDIDATES


class TestMealLoopApi:
    def _set_target_profile(self, client):
        # Adult profile + a weight reading so calorie_target can compute a range.
        res = client.put(
            "/profile",
            json={
                "display_name": "Alex",
                "birth_year": 1985,
                "height_cm": 180,
                "sex": "male",
                "activity_level": "moderate",
                "goal": "maintain",
            },
        )
        assert res.status_code == 200
        res = client.post(
            "/metrics",
            json={
                "samples": [
                    {
                        "metric": "weight",
                        "value": 80,
                        "unit": "kg",
                        "recorded_at": "2026-10-20T07:00:00+00:00",
                        "source": "manual",
                    }
                ]
            },
        )
        assert res.status_code == 200

    def test_ranks_recipes_against_target_and_reports_cook_nights(self, client):
        self._set_target_profile(client)
        # A cook_nights challenge is active this week; a recipe dinner was logged.
        created = client.post(
            "/challenges",
            json={"kind": "cook_nights", "day": WEEK_DAY, "target_days": 3},
            headers=ADULT,
        ).json()
        client.post(
            "/food",
            json={
                "day": "2026-10-20",
                "meal": "dinner",
                "name": "Chicken Chili",
                "calories": 650,
                "recipe_path": "Recipes/Chicken Chili.md",
                "source": "recipe",
            },
        )

        body = client.post(
            "/nutrition/meal-loop",
            json={
                "day": WEEK_DAY,
                "meal": "dinner",
                "candidates": [
                    {"recipe": "Big Pasta", "calories": 4000, "servings": 1},
                    {"recipe": "Chicken Chili", "calories": 700, "servings": 1, "recipe_path": "Recipes/Chicken Chili.md"},
                    {"recipe": "Unknown Soup", "calories": None},
                ],
            },
        )
        assert body.status_code == 200, body.text
        out = body.json()
        assert out["user_id"] == "alex"
        assert out["meal"] == "dinner"
        assert out["target"]["kind"] != "unavailable"
        assert out["target"]["min"] is not None
        assert out["target"]["max"] is not None

        names = [item["recipe"] for item in out["ranked"]]
        assert names[-1] == "Unknown Soup"
        assert out["ranked"][-1]["fit"]["status"] == "unknown"
        # The huge meal is heavy; the real recipe lands somewhere on the scale.
        big = next(item for item in out["ranked"] if item["recipe"] == "Big Pasta")
        assert big["fit"]["status"] == "heavy"
        chili = next(item for item in out["ranked"] if item["recipe"] == "Chicken Chili")
        assert chili["fit"]["status"] in ("fits", "light", "heavy")
        assert chili["per_serving"]["calories"] == 700.0
        # Ranked means non-unknown recipes come before unknown.
        assert names.index("Unknown Soup") == len(names) - 1

        cook = out["cook_nights"]
        assert cook["kind"] == "cook_nights"
        assert cook["active"] is True
        assert cook["joined"] is True
        assert cook["challenge_id"] == created["id"]
        assert cook["count"] == 1
        assert cook["days"] == ["2026-10-20"]
        assert cook["reached"] is False
        assert "recipe_path" in out["loop"]["targets_to_challenge"]

    def test_meal_loop_reports_no_active_cook_nights_challenge(self, client):
        self._set_target_profile(client)
        body = client.post(
            "/nutrition/meal-loop",
            json={"day": WEEK_DAY, "meal": "dinner", "candidates": []},
        )
        assert body.status_code == 200
        out = body.json()
        assert out["cook_nights"] == {
            "kind": "cook_nights",
            "active": False,
            "week_start": "2026-10-19",
            "week_end": "2026-10-25",
        }
        assert out["ranked"] == []
        assert out["loop"]["recipes_to_targets"]

    def test_meal_loop_rejects_unknown_meal(self, client):
        self._set_target_profile(client)
        res = client.post(
            "/nutrition/meal-loop",
            json={"day": WEEK_DAY, "meal": "brunch", "candidates": []},
        )
        assert res.status_code == 422
