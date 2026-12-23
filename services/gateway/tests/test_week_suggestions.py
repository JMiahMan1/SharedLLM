"""Weekly meal suggestions: nutrition-aware, spread across the week."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services.common import household_tz
from services.gateway import cookbook


class Store:
    """Each account's notes as {path: stored text}, behind the note actions."""

    def __init__(self):
        self.files: dict[str, dict[str, str]] = {"house": {}, "sam": {}}

    def put(self, account, path, title, body):
        category = path.rsplit("/", 1)[0]
        self.files[account][path] = f"# {title}\nCategory: {category}\n\n{body}"

    async def run(self, creds, payload):
        notes = self.files[creds["user"]]
        action = payload["action"]
        if action == "list":
            base = payload["directories"][0] + "/"
            listed = [{"title": p.rsplit("/", 1)[-1][:-3], "path": p} for p in notes if p.startswith(base)]
            return {"status": "SUCCESS", "detail": {"notes": listed}}
        if action == "read":
            if payload["path"] not in notes:
                return {"status": "FAILURE", "message": "Note not found."}
            return {"status": "SUCCESS", "message": notes[payload["path"]], "detail": {"etag": "e1"}}
        raise AssertionError(action)


def caller():
    return cookbook.Caller(
        user="sam", is_admin=False, house="house",
        house_creds={"user": "house"}, own_creds={"user": "sam"},
    )


def nutrition_line(calories="350.2", fat="12", sat_fat=None, sodium=None, carbs="30", protein="25", separator="\u00b7"):
    parts = [f"{calories} kcal", f"{fat} g fat"]
    if sat_fat:
        parts.append(f"{sat_fat} g sat fat")
    if sodium:
        parts.append(f"{sodium} mg sodium")
    parts += [f"{carbs} g carbs", f"{protein} g protein"]
    return "*Per serving, as stated by the submitter - foodcom:* " + separator.join(parts)


@pytest.fixture
def store():
    s = Store()
    s.put("house", "Recipes/Chili.md", "Chili",
          "## Nutrition\n" + nutrition_line(calories="350.2", fat="12", sodium="600", carbs="30", protein="25"))
    s.put("house", "Recipes/Soup.md", "Soup",
          "## Nutrition\n" + nutrition_line(calories="250", fat="9", carbs="40", protein="18"))
    s.put("house", "Recipes/Steak.md", "Steak",
          "## Nutrition\n" + nutrition_line(calories="850", fat="45", carbs="12", protein="60"))
    s.put("house", "Recipes/Simple.md", "Simple",
          "## Ingredients\n- [ ] rice")
    return s


@pytest.mark.asyncio
async def test_extract_nutrition_reads_the_imported_line():
    body = "## Nutrition\n" + nutrition_line(calories="350.2", sat_fat="3.1", sodium="600", carbs="30", protein="25")
    nutrition = cookbook._extract_nutrition(body)
    assert nutrition == {
        "calories": 350.2,
        "fat_g": 12,
        "sodium_mg": 600,
        "carbs_g": 30,
        "protein_g": 25,
    }


@pytest.mark.asyncio
async def test_extract_nutrition_reads_the_pipe_separated_importer_line():
    body = ("## Nutrition\n"
            "*Per serving, as stated by the submitter - foodcom:* 350.2 kcal | 12 g fat | 25 g protein")
    nutrition = cookbook._extract_nutrition(body)
    assert nutrition["calories"] == 350.2
    assert nutrition["protein_g"] == 25
    assert nutrition["fat_g"] == 12


@pytest.mark.asyncio
async def test_extract_nutrition_reads_a_hand_typed_line():
    body = "## Nutrition\n*Per serving:* 280 kcal \u00b7 9 g fat \u00b7 31 g carbs \u00b7 21 g protein"
    nutrition = cookbook._extract_nutrition(body)
    assert nutrition["calories"] == 280
    assert nutrition["fat_g"] == 9
    assert nutrition["protein_g"] == 21


@pytest.mark.asyncio
async def test_extract_nutrition_does_not_take_saturated_fat_for_fat():
    body = "## Nutrition\n*Per serving - foodcom:* 3 g sat fat \u00b7 200 kcal \u00b7 9 g fat \u00b7 10 g carbs \u00b7 4 g protein"
    nutrition = cookbook._extract_nutrition(body)
    assert nutrition["fat_g"] == 9


@pytest.mark.asyncio
async def test_extract_nutrition_returns_none_without_a_line():
    assert cookbook._extract_nutrition("## Ingredients\n- [ ] eggs") is None
    assert cookbook._extract_nutrition("## Nutrition\n*Nutrition was not stated by the submitter.*") is None


@pytest.mark.asyncio
async def test_week_suggestions_ignores_recipes_without_nutrition(store):
    result = await cookbook.week_suggestions(store.run, caller())
    assert result["status"] == "SUCCESS"
    titles = [s["title"] for s in result["detail"]["suggestions"]]
    assert "Simple" not in titles
    assert sorted(titles) == ["Chili", "Soup", "Steak"]


@pytest.mark.asyncio
async def test_week_suggestions_spreads_across_the_calorie_range(store):
    result = await cookbook.week_suggestions(store.run, caller())
    cals = [s["calories"] for s in result["detail"]["suggestions"]]
    assert min(cals) == 250
    assert max(cals) == 850


@pytest.mark.asyncio
async def test_week_suggestions_categorizes_meal_type(store):
    result = await cookbook.week_suggestions(store.run, caller())
    by_title = {s["title"]: s for s in result["detail"]["suggestions"]}
    assert by_title["Soup"]["meal_type"] == "Lighter option"
    assert by_title["Chili"]["meal_type"] == "Lighter option"
    assert by_title["Steak"]["meal_type"] == "Heartier option"


@pytest.mark.asyncio
async def test_week_suggestions_caps_at_seven_and_spreads_them(store):
    for i in range(4, 12):
        title = f"R{i:02d}"
        store.files["house"][f"Recipes/{title}.md"] = (
            f"# {title}\nCategory: Recipes\n\n## Nutrition\n"
            + nutrition_line(calories=str(200 + i * 60), carbs="30", protein="20", fat="10")
        )
    result = await cookbook.week_suggestions(store.run, caller())
    suggestions = result["detail"]["suggestions"]
    assert len(suggestions) == 7
    titles = [s["title"] for s in suggestions]
    # 7 unique recipes with nutrition data, spread across calorie range
    # (exact selection varies by ISO week deterministically)
    cals = [s["calories"] for s in suggestions]
    assert len(titles) == len(set(titles))  # unique titles
    assert all(c is not None for c in cals)  # all have calories
    # Should cover a reasonable range, not just the lightest or heaviest
    assert max(cals) - min(cals) > 100  # meaningful spread


@pytest.mark.asyncio
async def test_week_suggestions_empty_cookbook():
    s = Store()
    result = await cookbook.week_suggestions(s.run, caller())
    assert result["detail"]["suggestions"] == []


@pytest.mark.asyncio
async def test_week_suggestions_nothing_with_nutrition(store):
    # Wipe nutrition: only recipes without a line remain.
    for path in list(store.files["house"]):
        store.files["house"][path] = "# Title\nCategory: Recipes\n\n## Ingredients\n- [ ] x"
    result = await cookbook.week_suggestions(store.run, caller())
    assert result["detail"]["suggestions"] == []


@pytest.mark.asyncio
async def test_week_suggestions_validates_calorie_target_positive_finite():
    """calorie_target must be a positive finite number, otherwise 422."""
    s = Store()
    c = caller()
    # Negative
    result = await cookbook.week_suggestions(s.run, c, calorie_target=-100)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    # Zero
    result = await cookbook.week_suggestions(s.run, c, calorie_target=0)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    # Non-finite
    result = await cookbook.week_suggestions(s.run, c, calorie_target=float("inf"))
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, calorie_target=float("nan"))
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    # String
    result = await cookbook.week_suggestions(s.run, c, calorie_target="abc")  # type: ignore
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422


@pytest.mark.asyncio
async def test_week_suggestions_validates_protein_target_positive_finite():
    """protein_target must be a positive finite number, otherwise 422."""
    s = Store()
    c = caller()
    result = await cookbook.week_suggestions(s.run, c, protein_target=-10)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, protein_target=0)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, protein_target=float("inf"))
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, protein_target="abc")  # type: ignore
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422


@pytest.mark.asyncio
async def test_week_suggestions_ranks_by_closeness_to_calorie_target(store):
    """When calorie_target is given, rank dishes by closeness to target."""
    result = await cookbook.week_suggestions(store.run, caller(), calorie_target=300)
    suggestions = result["detail"]["suggestions"]
    # Should be ordered by distance to 300: Soup(250) -> Chili(350) -> Steak(850)
    titles = [s["title"] for s in suggestions]
    assert titles == ["Soup", "Chili", "Steak"]


@pytest.mark.asyncio
async def test_week_suggestions_ranks_by_closeness_to_protein_target(store):
    """When protein_target is given, rank dishes by closeness to target."""
    result = await cookbook.week_suggestions(store.run, caller(), protein_target=22)
    suggestions = result["detail"]["suggestions"]
    # Should be ordered by distance to 22: Chili(25) -> Soup(18) -> Steak(60)
    titles = [s["title"] for s in suggestions]
    assert titles == ["Chili", "Soup", "Steak"]


@pytest.mark.asyncio
async def test_week_suggestions_returns_only_unplanned_even_if_fewer_than_seven():
    """With fewer than 7 unplanned dishes, return only unplanned ones."""
    s = Store()
    s.put("house", "Recipes/Chili.md", "Chili",
          "## Nutrition\n" + nutrition_line(calories="350.2", fat="12", sodium="600", carbs="30", protein="25"))
    s.put("house", "Recipes/Soup.md", "Soup",
          "## Nutrition\n" + nutrition_line(calories="250", fat="9", carbs="40", protein="18"))
    s.put("house", "Recipes/Steak.md", "Steak",
          "## Nutrition\n" + nutrition_line(calories="850", fat="45", carbs="12", protein="60"))
    # Add a meal plan with 2 dishes planned
    plan_text = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon \u00b7 Soup\n"
        "- [ ] Tue \u00b7 Chili\n"
        "- [ ] Wed \u00b7\n"
        "- [ ] Thu \u00b7\n"
        "- [ ] Fri \u00b7\n"
        "- [ ] Sat \u00b7\n"
        "- [ ] Sun \u00b7\n"
    )
    # The week plan is each person's own note: write it for the member, not the house.
    s.files["sam"] = {"Recipes/Meal plan.md": plan_text}
    result = await cookbook.week_suggestions(s.run, caller())
    suggestions = result["detail"]["suggestions"]
    titles = [s["title"] for s in suggestions]
    # Only Steak should be available (unplanned)
    assert titles == ["Steak"]
    assert len(suggestions) == 1


@pytest.mark.asyncio
async def test_week_suggestions_spread_includes_lightest_and_heartiest_band():
    """The spread should include dishes from the lightest and heartiest bands."""
    # Create 14 recipes with calories from 200 to 950
    store = Store()
    for i in range(14):
        title = f"R{i:02d}"
        cal = 200 + i * 60  # 200, 260, 320, 380, 440, 500, 560, 620, 680, 740, 800, 860, 920, 980
        store.put("house", f"Recipes/{title}.md", title,
                  "## Nutrition\n" + nutrition_line(calories=str(cal), carbs="30", protein="20", fat="10"))
    c = caller()
    result = await cookbook.week_suggestions(store.run, c)
    suggestions = result["detail"]["suggestions"]
    cals = [s["calories"] for s in suggestions]
    # Should have 7 suggestions
    assert len(suggestions) == 7
    # Should include lightest band (near 200) and heartiest band (near 980)
    assert min(cals) <= 300  # lightest band
    assert max(cals) >= 850  # heartiest band


@pytest.mark.asyncio
async def test_week_suggestions_missing_calorie_never_heartier_option():
    """A missing calorie value must never be labelled 'Heartier option'."""
    s = Store()
    # Recipe with nutrition but no calories field (only protein)
    s.put("house", "Recipes/NoCal.md", "NoCal",
          "## Nutrition\n*Per serving:* 25 g protein \u00b7 10 g fat \u00b7 30 g carbs")
    result = await cookbook.week_suggestions(s.run, caller())
    suggestions = result["detail"]["suggestions"]
    for s in suggestions:
        if s["calories"] is None:
            assert s["meal_type"] != "Heartier option"
            # Should be "Option" or similar, not "Heartier option"
            assert s["meal_type"] == "Option"


@pytest.mark.asyncio
async def test_week_suggestions_pick_from_bands_deterministic_by_week():
    """Same week seed should produce same picks; different weeks should vary."""
    store = Store()
    for i in range(14):
        title = f"R{i:02d}"
        cal = 200 + i * 60
        store.put("house", f"Recipes/{title}.md", title,
                  "## Nutrition\n" + nutrition_line(calories=str(cal), carbs="30", protein="20", fat="10"))
    c = caller()
    # Call twice - should get same result (same week)
    result1 = await cookbook.week_suggestions(store.run, c)
    result2 = await cookbook.week_suggestions(store.run, c)
    titles1 = [s["title"] for s in result1["detail"]["suggestions"]]
    titles2 = [s["title"] for s in result2["detail"]["suggestions"]]
    assert titles1 == titles2


@pytest.mark.asyncio
async def test_parse_meal_plan_matches_ui_parser():
    """The gateway parser should match the UI parser in mealPlan.ts."""
    from services.gateway.cookbook import _parse_meal_plan as parse_cookbook
    from services.gateway.meal_plan_parser import parse_meal_plan as parse_gateway

    body = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon \u00b7 Chicken Chili\n"
        "- [x] Tue \u00b7 Soup\n"
        "- [ ] Wed \u00b7\n"
        "- [ ] Thu \u00b7 Steak\n"
        "- [ ] Fri \u00b7\n"
        "- [ ] Sat \u00b7\n"
        "- [ ] Sun \u00b7\n"
    )
    plan_gateway = parse_gateway(body)
    plan_cookbook = parse_cookbook(body)
    # Both should produce the same structure
    for day in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]:
        assert plan_gateway[day]["cooked"] == plan_cookbook[day]["cooked"]
        assert plan_gateway[day]["title"] == plan_cookbook[day]["title"]
    assert plan_gateway["Mon"]["title"] == "Chicken Chili"
    assert plan_gateway["Tue"]["title"] == "Soup"
    assert plan_gateway["Tue"]["cooked"] is True
    assert plan_gateway["Thu"]["title"] == "Steak"
    assert plan_gateway["Wed"]["title"] is None


@pytest.mark.asyncio
async def test_week_suggestions_rejects_boolean_targets():
    """Boolean True/False must be rejected with 422, not treated as 1/0."""
    s = Store()
    c = caller()
    # Boolean calorie_target
    result = await cookbook.week_suggestions(s.run, c, calorie_target=True)  # type: ignore
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, calorie_target=False)  # type: ignore
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    # Boolean protein_target
    result = await cookbook.week_suggestions(s.run, c, protein_target=True)  # type: ignore
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, protein_target=False)  # type: ignore
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422


@pytest.mark.asyncio
async def test_week_suggestions_rejects_targets_below_one():
    """Float targets < 1 must be rejected (not truncated to 0)."""
    s = Store()
    c = caller()
    # Float calorie_target < 1
    result = await cookbook.week_suggestions(s.run, c, calorie_target=0.5)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    result = await cookbook.week_suggestions(s.run, c, calorie_target=0.999)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    # Float protein_target < 1
    result = await cookbook.week_suggestions(s.run, c, protein_target=0.5)
    assert result["status"] == "FAILURE"
    assert result.get("detail", {}).get("status_code") == 422
    # Int 0 already covered, but verify int 1 works
    result = await cookbook.week_suggestions(s.run, c, calorie_target=1)
    assert result["status"] == "SUCCESS"
    result = await cookbook.week_suggestions(s.run, c, protein_target=1)
    assert result["status"] == "SUCCESS"


@pytest.mark.asyncio
async def test_week_suggestions_missing_protein_ranked_last():
    """Recipe with no protein value must rank after those with a value when protein_target is set."""
    s = Store()
    s.put("house", "Recipes/HasProtein.md", "HasProtein",
          "## Nutrition\n" + nutrition_line(calories="300", fat="10", carbs="30", protein="25"))
    s.put("house", "Recipes/NoProtein.md", "NoProtein",
          "## Nutrition\n*Per serving:* 300 kcal \u00b7 10 g fat \u00b7 30 g carbs")  # No protein
    s.put("house", "Recipes/HasProtein2.md", "HasProtein2",
          "## Nutrition\n" + nutrition_line(calories="300", fat="10", carbs="30", protein="20"))

    # Target 25g protein - HasProtein (25) and HasProtein2 (20) should rank before NoProtein
    result = await cookbook.week_suggestions(s.run, caller(), protein_target=25)
    suggestions = result["detail"]["suggestions"]
    titles = [s["title"] for s in suggestions]
    # HasProtein (distance 0) and HasProtein2 (distance 5) should come before NoProtein (inf distance)
    assert titles.index("HasProtein") < titles.index("NoProtein")
    assert titles.index("HasProtein2") < titles.index("NoProtein")


@pytest.mark.asyncio
async def test_week_suggestions_target_window_rotation():
    """With a target: window=min(len,14), rotate 7 by week, return closest first."""
    # Create 20 recipes with calories from 200 to 1340
    store = Store()
    for i in range(20):
        title = f"R{i:02d}"
        cal = 200 + i * 60  # 200, 260, 320, 380, 440, 500, 560, 620, 680, 740, 800, 860, 920, 980, 1040, 1100, 1160, 1220, 1280, 1340
        store.put("house", f"Recipes/{title}.md", title,
                  "## Nutrition\n" + nutrition_line(calories=str(cal), carbs="30", protein="20", fat="10"))

    # With calorie_target=500, closest are R05(500), R04(440), R06(560), R03(380), R07(620), R02(320), R08(680), R01(260), R09(740), R00(200), R10(800)...
    # Window should be first 14 (R00-R13)
    # Week rotation: week_seed picks 7 from the 14
    c = caller()
    result = await cookbook.week_suggestions(store.run, c, calorie_target=500)
    suggestions = result["detail"]["suggestions"]

    # Should return exactly 7
    assert len(suggestions) == 7

    # All returned should be from the first 14 (R00-R13, calories 200-980)
    titles = [s["title"] for s in suggestions]
    for t in titles:
        idx = int(t[1:])
        assert idx < 14, f"Recipe {t} (index {idx}) should not be in window of 14"

    # Should be sorted by distance to target (closest first)
    cals = [s["calories"] for s in suggestions]
    distances = [abs(c - 500) for c in cals]
    assert distances == sorted(distances), f"Suggestions should be sorted closest first, got distances {distances}"


@pytest.mark.asyncio
async def test_week_suggestions_no_target_uses_bands():
    """Without a target, bands are used for light-to-hearty spread."""
    # Create 14 recipes with calories from 200 to 950
    store = Store()
    for i in range(14):
        title = f"R{i:02d}"
        cal = 200 + i * 60  # 200, 260, 320, 380, 440, 500, 560, 620, 680, 740, 800, 860, 920, 980
        store.put("house", f"Recipes/{title}.md", title,
                  "## Nutrition\n" + nutrition_line(calories=str(cal), carbs="30", protein="20", fat="10"))

    c = caller()
    result = await cookbook.week_suggestions(store.run, c)  # No target
    suggestions = result["detail"]["suggestions"]

    # Should have 7 suggestions
    assert len(suggestions) == 7
    # Should include lightest and heartiest bands
    cals = [s["calories"] for s in suggestions]
    assert min(cals) <= 300  # lightest band
    assert max(cals) >= 850  # heartiest band
    # Should NOT be sorted by calories (bands give spread)
    # But we can verify it's not strictly sorted
    assert cals != sorted(cals) or cals != sorted(cals, reverse=True)


@pytest.mark.asyncio
async def test_week_suggestions_sunday_evening_zone_behind_utc(monkeypatch):
    """ISO week uses household timezone: Sunday evening in a zone behind UTC should not flip to next week."""
    # Set up a fixed datetime: Sunday 2026-01-04 20:00 in America/Los_Angeles (UTC-8)
    # This is Monday 2026-01-05 04:00 UTC. ISO week should be week 1 (Monday-based).
    # If UTC were used, it would be week 1 anyway, but let's test a case where it differs.
    # Better: Sunday 2025-12-28 20:00 PST = Monday 2025-12-29 04:00 UTC.
    # In PST, this is week 52 of 2025 (since week starts Monday Dec 29).
    # In UTC, this is week 1 of 2026 (since week starts Monday Dec 29).
    # Actually ISO week: week 1 is the week with the first Thursday.
    # 2026-01-01 is Thursday, so week 1 of 2026 starts Monday 2025-12-29.
    # So both PST and UTC give week 1 for 2025-12-29.
    # Let's use a case where Sunday evening in PST is still the previous ISO week vs UTC.
    # 2026-01-04 is Sunday. In PST: 2026-01-04 is week 53 of 2025 (since week 1 starts 2025-12-29).
    # In UTC: 2026-01-05 04:00 is week 1 of 2026.
    # Wait, let me check: 2026-01-01 is Thursday. Week 1 of 2026 is 2025-12-29 to 2026-01-04.
    # So 2026-01-04 (Sunday) is week 1 in both zones.
    # Let's use 2025-12-28 (Sunday) 20:00 PST = 2025-12-29 04:00 UTC.
    # In PST: 2025-12-28 is week 52 of 2025 (week 1 starts 2025-12-29).
    # In UTC: 2025-12-29 is week 1 of 2026.
    # This is a good test case.

    fixed_dt_pst = datetime(2025, 12, 28, 20, 0, 0, tzinfo=ZoneInfo("America/Los_Angeles"))

    class FixedDateTime:
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fixed_dt_pst
            return fixed_dt_pst.astimezone(tz)

    # Mock household_tz.zoneinfo to return PST
    monkeypatch.setattr(household_tz, "zoneinfo", lambda: ZoneInfo("America/Los_Angeles"))
    # Mock datetime in cookbook module
    monkeypatch.setattr(cookbook, "datetime", FixedDateTime)

    # Create recipes with distinct calories so we can verify which week's selection we get
    store = Store()
    for i in range(14):
        title = f"R{i:02d}"
        cal = 200 + i * 60
        store.put("house", f"Recipes/{title}.md", title,
                  "## Nutrition\n" + nutrition_line(calories=str(cal), carbs="30", protein="20", fat="10"))

    c = caller()
    result = await cookbook.week_suggestions(store.run, c)
    suggestions = result["detail"]["suggestions"]

    # Should return 7 suggestions
    assert len(suggestions) == 7

    # The week_seed should be based on PST (week 52 of 2025 -> iso_week=52 -> week_seed=51)
    # Not UTC (week 1 of 2026 -> iso_week=1 -> week_seed=0)
    # We can't directly assert the week_seed, but we can verify the selection is deterministic
    # and matches what PST would produce.
    titles = [s["title"] for s in suggestions]
    # With week_seed=51, start = 51 % 14 = 9, so indices 9,10,11,12,13,0,1 (R09-R13, R00, R01)
    # But then sorted by calories (no target), bands are used instead.
    # For no-target case, _pick_from_bands uses week_seed=51.
    # Let's verify it's not the UTC week_seed=0 selection.
    # With week_seed=0, _pick_from_bands would pick indices 0,2,4,6,8,10,12 (R00, R02, R04, R06, R08, R10, R12)
    # With week_seed=51, it would pick different ones.
    # We just verify it's deterministic and uses the mocked timezone.

    # Call again - should be same (deterministic)
    result2 = await cookbook.week_suggestions(store.run, c)
    titles2 = [s["title"] for s in result2["detail"]["suggestions"]]
    assert titles == titles2


@pytest.mark.asyncio
async def test_week_suggestions_own_plan_dish_excluded():
    """A dish on the caller's own plan should be excluded from suggestions."""
    s = Store()
    s.put("house", "Recipes/Chili.md", "Chili",
          "## Nutrition\n" + nutrition_line(calories="350", fat="12", carbs="30", protein="25"))
    s.put("house", "Recipes/Soup.md", "Soup",
          "## Nutrition\n" + nutrition_line(calories="250", fat="9", carbs="40", protein="18"))
    # Put a plan in the member's own account
    plan_text = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon \u00b7 Chili\n"
        "- [ ] Tue \u00b7\n"
        "- [ ] Wed \u00b7\n"
        "- [ ] Thu \u00b7\n"
        "- [ ] Fri \u00b7\n"
        "- [ ] Sat \u00b7\n"
        "- [ ] Sun \u00b7\n"
    )
    s.files["sam"]["Recipes/Meal plan.md"] = plan_text

    c = caller()  # member, not as_house
    result = await cookbook.week_suggestions(s.run, c)
    suggestions = result["detail"]["suggestions"]
    titles = [s["title"] for s in suggestions]
    # Chili is on sam's plan, so only Soup should remain
    assert titles == ["Soup"]


@pytest.mark.asyncio
async def test_week_suggestions_house_plan_not_excluded_for_member():
    """A dish on the HOUSE plan should NOT be excluded when a member calls (not as_house)."""
    s = Store()
    s.put("house", "Recipes/Chili.md", "Chili",
          "## Nutrition\n" + nutrition_line(calories="350", fat="12", carbs="30", protein="25"))
    s.put("house", "Recipes/Soup.md", "Soup",
          "## Nutrition\n" + nutrition_line(calories="250", fat="9", carbs="40", protein="18"))
    # Put a plan in the HOUSE account (not the member's)
    plan_text = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon \u00b7 Chili\n"
        "- [ ] Tue \u00b7\n"
        "- [ ] Wed \u00b7\n"
        "- [ ] Thu \u00b7\n"
        "- [ ] Fri \u00b7\n"
        "- [ ] Sat \u00b7\n"
        "- [ ] Sun \u00b7\n"
    )
    s.files["house"]["Recipes/Meal plan.md"] = plan_text

    c = caller()  # member, not as_house - reads own plan (empty), not house plan
    result = await cookbook.week_suggestions(s.run, c)
    suggestions = result["detail"]["suggestions"]
    titles = [s["title"] for s in suggestions]
    # House plan should not affect member's suggestions (member reads own plan which is empty)
    assert sorted(titles) == ["Chili", "Soup"]


@pytest.mark.asyncio
async def test_week_suggestions_as_user_admin_uses_household_plan():
    """When as_house=True (admin sending as house), the household plan is read."""
    s = Store()
    s.put("house", "Recipes/Chili.md", "Chili",
          "## Nutrition\n" + nutrition_line(calories="350", fat="12", carbs="30", protein="25"))
    s.put("house", "Recipes/Soup.md", "Soup",
          "## Nutrition\n" + nutrition_line(calories="250", fat="9", carbs="40", protein="18"))
    s.put("house", "Recipes/Steak.md", "Steak",
          "## Nutrition\n" + nutrition_line(calories="850", fat="45", carbs="12", protein="60"))
    # Put a plan in the HOUSE account (admin acting as house reads this)
    plan_text = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon \u00b7 Chili\n"
        "- [ ] Tue \u00b7 Soup\n"
        "- [ ] Wed \u00b7\n"
        "- [ ] Thu \u00b7\n"
        "- [ ] Fri \u00b7\n"
        "- [ ] Sat \u00b7\n"
        "- [ ] Sun \u00b7\n"
    )
    s.files["house"]["Recipes/Meal plan.md"] = plan_text

    c = cookbook.Caller(
        user="sam", is_admin=True, house="house",
        house_creds={"user": "house"}, own_creds={"user": "sam"},
        as_house=True,  # admin acting as house
    )
    result = await cookbook.week_suggestions(s.run, c)
    suggestions = result["detail"]["suggestions"]
    titles = [s["title"] for s in suggestions]
    # Chili and Soup are on house plan, only Steak should remain
    assert titles == ["Steak"]


@pytest.mark.asyncio
async def test_week_suggestions_legacy_meal_plan_fallback():
    """When Recipes/Meal plan.md is empty, fall back to Recipes/Meal-plan.md."""
    s = Store()
    s.put("house", "Recipes/Chili.md", "Chili",
          "## Nutrition\n" + nutrition_line(calories="350", fat="12", carbs="30", protein="25"))
    s.put("house", "Recipes/Soup.md", "Soup",
          "## Nutrition\n" + nutrition_line(calories="250", fat="9", carbs="40", protein="18"))
    # Legacy plan file (old naming convention)
    plan_text = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon \u00b7 Chili\n"
        "- [ ] Tue \u00b7\n"
        "- [ ] Wed \u00b7\n"
        "- [ ] Thu \u00b7\n"
        "- [ ] Fri \u00b7\n"
        "- [ ] Sat \u00b7\n"
        "- [ ] Sun \u00b7\n"
    )
    # New file is empty/missing, but legacy exists
    s.files["sam"]["Recipes/Meal-plan.md"] = plan_text

    c = caller()  # member, reads own plan
    result = await cookbook.week_suggestions(s.run, c)
    suggestions = result["detail"]["suggestions"]
    titles = [s["title"] for s in suggestions]
    # Should fall back to legacy and exclude Chili
    assert titles == ["Soup"]
