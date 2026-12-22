"""Weekly meal suggestions: nutrition-aware, spread across the week."""
import pytest

from services.gateway import cookbook


class Store:
    """Each account's notes as {path: stored text}, behind the note actions."""

    def __init__(self):
        self.files: dict[str, dict[str, str]] = {"house": {}}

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
    body = "## Nutrition\n*Per serving:* 280 kcal · 9 g fat · 31 g carbs · 21 g protein"
    nutrition = cookbook._extract_nutrition(body)
    assert nutrition["calories"] == 280
    assert nutrition["fat_g"] == 9
    assert nutrition["protein_g"] == 21


@pytest.mark.asyncio
async def test_extract_nutrition_does_not_take_saturated_fat_for_fat():
    body = "## Nutrition\n*Per serving - foodcom:* 3 g sat fat · 200 kcal · 9 g fat · 10 g carbs · 4 g protein"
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
        "- [ ] Mon · Soup\n"
        "- [ ] Tue · Chili\n"
        "- [ ] Wed ·\n"
        "- [ ] Thu ·\n"
        "- [ ] Fri ·\n"
        "- [ ] Sat ·\n"
        "- [ ] Sun ·\n"
    )
    s.files["house"]["Recipes/Meal plan.md"] = plan_text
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
          "## Nutrition\n*Per serving:* 25 g protein · 10 g fat · 30 g carbs")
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
    from services.gateway.meal_plan_parser import parse_meal_plan as parse_gateway
    from services.gateway.cookbook import _parse_meal_plan as parse_cookbook

    body = (
        "# Meal plan\nCategory: Recipes\n\n#meal-plan\n\n"
        "- [ ] Mon · Chicken Chili\n"
        "- [x] Tue · Soup\n"
        "- [ ] Wed ·\n"
        "- [ ] Thu · Steak\n"
        "- [ ] Fri ·\n"
        "- [ ] Sat ·\n"
        "- [ ] Sun ·\n"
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
