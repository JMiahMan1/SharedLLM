"""Weekly family challenges: measured from logged data only, adults start them."""

from __future__ import annotations

from datetime import date

import pytest

from services.health import challenges

ADULT = {"X-User-Is-Minor": "false"}
# 2026-10-19 is a Monday; the challenge week runs to Sunday 2026-10-25.
WEEK_DAY = "2026-10-21"


def _as(user: str, **extra: str) -> dict:
    return {"X-User-Id": user, **extra}


class TestPure:
    def test_week_starts_on_monday(self):
        assert challenges.week_start(date(2026, 10, 21)) == date(2026, 10, 19)
        assert challenges.week_start(date(2026, 10, 19)) == date(2026, 10, 19)
        assert challenges.week_start(date(2026, 10, 25)) == date(2026, 10, 19)
        assert challenges.week_days(date(2026, 10, 19))[-1] == "2026-10-25"

    def test_missing_days_never_count(self):
        days = [
            {"day": "d1", "water_ml": 2100, "sleep_minutes": None, "recipe_dinner": False},
            {"day": "d2", "water_ml": None, "sleep_minutes": 500, "recipe_dinner": True},
            {"day": "d3", "water_ml": 1500, "sleep_minutes": 400, "recipe_dinner": False},
        ]
        goals = {"water_goal_ml": 2000, "sleep_need_minutes": 480}
        assert challenges.progress("water_days", days, **goals) == {"count": 1, "days": ["d1"]}
        assert challenges.progress("sleep_nights", days, **goals) == {"count": 1, "days": ["d2"]}
        assert challenges.progress("cook_nights", days, **goals) == {"count": 1, "days": ["d2"]}

    def test_step_days_count_against_the_members_own_goal(self):
        days = [
            {"day": "d1", "steps": 8000},
            {"day": "d2", "steps": 12000},
            {"day": "d3", "steps": None},
            {"day": "d4", "steps": 0},
        ]
        assert challenges.progress("step_days", days, step_goal=8000) == {"count": 2, "days": ["d1", "d2"]}
        assert challenges.progress("step_days", days, step_goal=10000) == {"count": 1, "days": ["d2"]}
        # Without a known goal no day counts.
        assert challenges.progress("step_days", days) == {"count": 0, "days": []}

    def test_step_progress_reads_only_the_week_and_missing_is_not_zero(self):
        start = date(2026, 10, 19)
        history = {
            "2026-10-18": 20000,  # the Sunday before: not this week
            "2026-10-19": 10500,
            "2026-10-21": 9999,
            "2026-10-25": 10000,
            "2026-10-26": 30000,  # next Monday
        }
        assert challenges.step_progress(start, history, 10000) == {"count": 2, "days": ["2026-10-19", "2026-10-25"]}
        assert challenges.step_progress(start, {}, 10000) == {"count": 0, "days": []}

    def test_steps_are_a_geo_kind_not_a_store_kind(self):
        assert "step_days" in challenges.KINDS and "step_days" in challenges.GEO_KINDS
        assert "step_days" not in challenges.STORE_KINDS
        assert set(challenges.STORE_KINDS) == {"water_days", "sleep_nights", "cook_nights", "veg_servings"}

    def test_unknown_kind_is_an_error(self):
        with pytest.raises(ValueError):
            challenges.day_counts("calories", {"day": "d1"}, water_goal_ml=1, sleep_need_minutes=1)

    def test_leaderboard_ranks_by_count_then_name(self):
        board = challenges.leaderboard(
            [{"user_id": "zoe", "count": 2}, {"user_id": "abe", "count": 2}, {"user_id": "mia", "count": 5}],
            target_days=5,
        )
        assert [row["user_id"] for row in board] == ["mia", "abe", "zoe"]
        assert [row["reached"] for row in board] == [True, False, False]

    def test_no_kind_is_about_calories_or_weight(self):
        text = " ".join(f"{kind} {meta['title']} {meta['detail']}" for kind, meta in challenges.KINDS.items()).lower()
        assert "calor" not in text and "weight" not in text and "kcal" not in text

    def test_veg_servings_counts_days_with_vegetable_servings(self):
        days = [
            {"day": "d1", "veg_servings": 2.5},
            {"day": "d2", "veg_servings": None},
            {"day": "d3", "veg_servings": 0.5},
            {"day": "d4", "veg_servings": 0},
        ]
        assert challenges.progress("veg_servings", days) == {"count": 2, "days": ["d1", "d3"]}
        # Missing or zero veg_servings never counts.
        assert challenges.progress("veg_servings", [{"day": "d5"}]) == {"count": 0, "days": []}

    def test_veg_category_comparison_is_normalized(self):
        assert challenges.is_veg_category("Vegetables and Vegetable Products")
        assert challenges.is_veg_category("  vegetables   and vegetable products ")
        # FNDDS survey foods: names as they are in the USDA data.
        for name in ("Carrots", "Broccoli", "Other dark green vegetables", "Vegetable dishes", "Tomatoes"):
            assert challenges.is_veg_category(name), name
        for name in ("Salad dressings and vegetable oils", "Tomato-based condiments", "Vegetable sandwiches/burgers"):
            assert not challenges.is_veg_category(name), name
        assert not challenges.is_veg_category("Poultry Products")
        assert not challenges.is_veg_category("")
        assert not challenges.is_veg_category(None)


class TestRoutes:
    def test_adult_creates_and_is_joined(self, client):
        res = client.post("/challenges", json={"kind": "water_days", "day": WEEK_DAY, "target_days": 5}, headers=ADULT)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["week_start"] == "2026-10-19" and body["week_end"] == "2026-10-25"
        assert body["joined"] is True
        assert body["leaderboard"] == [
            {"user_id": "alex", "count": 0, "days": [], "guideline_goal": True, "reached": False}
        ]

    def test_minor_or_unknown_cannot_create(self, client):
        payload = {"kind": "water_days", "day": WEEK_DAY, "target_days": 3}
        assert client.post("/challenges", json=payload).status_code == 403
        assert client.post("/challenges", json=payload, headers={"X-User-Is-Minor": "true"}).status_code == 403
        listing = client.get("/challenges", params={"day": WEEK_DAY}).json()
        assert listing["can_create"] is False

    def test_kid_mode_profile_cannot_create_even_if_gateway_says_adult(self, client):
        client.put("/profile", json={"kid_mode": True})
        res = client.post("/challenges", json={"kind": "cook_nights", "day": WEEK_DAY, "target_days": 3}, headers=ADULT)
        assert res.status_code == 403

    def test_admin_may_create(self, client):
        res = client.post(
            "/challenges",
            json={"kind": "sleep_nights", "day": WEEK_DAY, "target_days": 4},
            headers={"X-User-Is-Admin": "true"},
        )
        assert res.status_code == 200

    def test_rejects_unmeasurable_kind_and_bad_target(self, client):
        assert client.post("/challenges", json={"kind": "steps", "day": WEEK_DAY, "target_days": 3}, headers=ADULT).status_code == 422
        assert client.post("/challenges", json={"kind": "water_days", "day": WEEK_DAY, "target_days": 8}, headers=ADULT).status_code == 422

    def test_one_per_kind_per_week(self, client):
        payload = {"kind": "cook_nights", "day": WEEK_DAY, "target_days": 3}
        assert client.post("/challenges", json=payload, headers=ADULT).status_code == 200
        again = client.post("/challenges", json={**payload, "day": "2026-10-25"}, headers=ADULT)
        assert again.status_code == 409
        listing = client.get("/challenges", params={"day": WEEK_DAY}).json()
        assert {k["kind"]: k["taken"] for k in listing["kinds"]} == {
            "water_days": False,
            "sleep_nights": False,
            "cook_nights": True,
            "step_days": False,
            "veg_servings": False,
        }
        # Next week is free again.
        assert client.post("/challenges", json={**payload, "day": "2026-10-26"}, headers=ADULT).status_code == 200

    def test_progress_comes_from_logged_data_only(self, client):
        created = client.post(
            "/challenges", json={"kind": "cook_nights", "day": WEEK_DAY, "target_days": 2}, headers=ADULT
        ).json()
        client.post(f"/challenges/{created['id']}/join", headers=_as("emma"))
        # A recipe dinner counts; a plain dinner, a recipe lunch and last week do not.
        recipe = {"meal": "dinner", "name": "Chili", "calories": 400, "recipe_path": "Recipes/Chili.md", "source": "recipe"}
        client.post("/food", json={**recipe, "day": "2026-10-19"})
        client.post("/food", json={**recipe, "day": "2026-10-19"})
        client.post("/food", json={**recipe, "day": "2026-10-20"})
        client.post("/food", json={**recipe, "day": "2026-10-18"})
        client.post("/food", json={"day": "2026-10-21", "meal": "dinner", "name": "Toast", "calories": 100})
        client.post("/food", json={**recipe, "day": "2026-10-21", "meal": "lunch"})
        client.post("/food", json={**recipe, "day": "2026-10-22"}, headers=_as("emma"))

        listing = client.get("/challenges", params={"day": WEEK_DAY}).json()
        board = listing["challenges"][0]["leaderboard"]
        assert board[0] == {
            "user_id": "alex",
            "count": 2,
            "days": ["2026-10-19", "2026-10-20"],
            "guideline_goal": False,
            "reached": True,
        }
        assert board[1]["user_id"] == "emma" and board[1]["count"] == 1 and board[1]["reached"] is False

    def test_a_step_challenge_is_listed_but_scored_by_the_gateway(self, client):
        created = client.post(
            "/challenges", json={"kind": "step_days", "day": WEEK_DAY, "target_days": 4}, headers=ADULT
        ).json()
        assert created["title"] == "Step goal days"
        client.post(f"/challenges/{created['id']}/join", headers=_as("emma"))
        board = client.get("/challenges", params={"day": WEEK_DAY}).json()["challenges"][0]["leaderboard"]
        # The health store holds no steps, so nobody is shown as having walked zero days.
        assert {row["user_id"] for row in board} == {"alex", "emma"}
        assert all(row["unavailable"] is True and row["count"] == 0 for row in board)

    def test_water_uses_the_members_own_goal(self, client):
        client.put("/profile", json={"water_goal_ml": 1000})
        created = client.post(
            "/challenges", json={"kind": "water_days", "day": WEEK_DAY, "target_days": 1}, headers=ADULT
        ).json()
        client.post(
            "/metrics",
            json={"samples": [
                {"metric": "water", "value": 600, "unit": "ml", "recorded_at": "2026-10-20T09:00:00+00:00"},
                {"metric": "water", "value": 500, "unit": "ml", "recorded_at": "2026-10-20T15:00:00+00:00"},
                {"metric": "water", "value": 900, "unit": "ml", "recorded_at": "2026-10-21T09:00:00+00:00"},
            ]},
        )
        row = client.get("/challenges", params={"day": WEEK_DAY}).json()["challenges"][0]
        assert row["id"] == created["id"]
        assert row["leaderboard"][0]["days"] == ["2026-10-20"]
        assert row["leaderboard"][0]["guideline_goal"] is False

    def test_join_is_idempotent_and_leave_works(self, client):
        created = client.post(
            "/challenges", json={"kind": "sleep_nights", "day": WEEK_DAY, "target_days": 3}, headers=ADULT
        ).json()
        path = f"/challenges/{created['id']}/join"
        client.post(path, headers=_as("emma"))
        joined = client.post(path, headers=_as("emma")).json()
        assert joined["joined"] is True
        assert [row["user_id"] for row in joined["leaderboard"]].count("emma") == 1
        left = client.delete(path, headers=_as("emma")).json()
        assert left["joined"] is False
        assert [row["user_id"] for row in left["leaderboard"]] == ["alex"]
        assert client.post("/challenges/9999/join").status_code == 404

    def test_only_the_creator_or_an_admin_ends_it(self, client):
        created = client.post(
            "/challenges", json={"kind": "water_days", "day": WEEK_DAY, "target_days": 3}, headers=ADULT
        ).json()
        assert client.delete(f"/challenges/{created['id']}", headers=_as("emma")).status_code == 403
        assert client.delete(f"/challenges/{created['id']}").json() == {"deleted": created["id"]}
        assert client.get("/challenges", params={"day": WEEK_DAY}).json()["challenges"] == []

    def test_export_lists_joined_challenges(self, client):
        created = client.post(
            "/challenges", json={"kind": "water_days", "day": WEEK_DAY, "target_days": 3}, headers=ADULT
        ).json()
        exported = client.get("/export").json()
        assert [row["challenge_id"] for row in exported["challenges_joined"]] == [created["id"]]

    def test_veg_servings_challenge_counts_vegetable_days(self, client, mini_seed_path, monkeypatch):
        monkeypatch.setenv("FDC_SEED_PATH", str(mini_seed_path))
        created = client.post(
            "/challenges", json={"kind": "veg_servings", "day": WEEK_DAY, "target_days": 3}, headers=ADULT
        )
        assert created.status_code == 200, created.text
        created = created.json()
        assert created["title"] == "Veg serving days"
        assert client.post(f"/challenges/{created['id']}/join", headers=_as("emma")).status_code == 200

        def log(day, *, name, seed_key=None, meal="lunch", servings=1, user=None, **extra):
            res = client.post(
                "/food",
                json={
                    "day": day,
                    "meal": meal,
                    "name": name,
                    "calories": 50,
                    "servings": servings,
                    "source": "usda_fdc",
                    "seed_key": seed_key,
                    **extra,
                },
                headers=_as(user) if user else None,
            )
            assert res.status_code == 200, res.text
            return res.json()

        # The category comes from the seeded USDA record, not from the caller.
        broccoli = log("2026-10-19", name="Broccoli, raw", seed_key="foundation:1111")
        assert broccoli["category"] == "Vegetables and Vegetable Products"
        # A second veg day, with two servings.
        log("2026-10-21", name="Broccoli, raw", seed_key="foundation:1111", servings=2)
        # A non-vegetable seed food is not a veg day.
        rice = log("2026-10-20", name="Rice, white, cooked", seed_key="sr_legacy:3333", meal="dinner")
        assert rice["category"] == "Cereal Grains and Pasta"
        # A caller claiming a category without a seed record is ignored.
        claimed = log("2026-10-22", name="Mystery", category="Vegetables and Vegetable Products")
        assert claimed["category"] is None
        # Logged by voice: another source, the same seed record.
        spoken = log("2026-10-21", name="Broccoli, raw", seed_key="foundation:1111", source="voice")
        assert spoken["category"] == "Vegetables and Vegetable Products"
        # Emma logs a vegetable too.
        log("2026-10-19", name="Broccoli, raw", seed_key="foundation:1111", user="emma")

        board = client.get("/challenges", params={"day": WEEK_DAY}).json()["challenges"][0]["leaderboard"]
        assert board[0] == {
            "user_id": "alex",
            "count": 2,
            "days": ["2026-10-19", "2026-10-21"],
            "guideline_goal": False,
            "reached": False,
        }
        assert board[1]["user_id"] == "emma" and board[1]["count"] == 1 and board[1]["reached"] is False

    def test_veg_days_ignore_foods_without_a_category(self, client, mini_seed_path, monkeypatch):
        """Food logged earlier, or typed by hand, carries no category: never a veg day."""
        monkeypatch.setenv("FDC_SEED_PATH", str(mini_seed_path))
        created = client.post(
            "/challenges", json={"kind": "veg_servings", "day": WEEK_DAY, "target_days": 2}, headers=ADULT
        )
        assert created.status_code == 200, created.text

        def log(**body):
            res = client.post("/food", json=body)
            assert res.status_code == 200, res.text
            return res.json()

        # Typed by hand: no category and no seed key. It must not count and
        # must not break the count for the rest of the week.
        manual = log(day="2026-10-19", meal="lunch", name="Sandwich", calories=300)
        assert manual["category"] is None
        # Logged earlier from another source: stored without a category.
        earlier = log(day="2026-10-20", meal="snack", name="Crackers", calories=120, source="openfoodfacts")
        assert earlier["category"] is None
        # A seed food still counts, next to those rows.
        veg = log(
            day="2026-10-21",
            meal="lunch",
            name="Broccoli, raw",
            calories=50,
            source="usda_fdc",
            seed_key="foundation:1111",
        )
        assert veg["category"] == "Vegetables and Vegetable Products"

        board = client.get("/challenges", params={"day": WEEK_DAY}).json()["challenges"][0]["leaderboard"]
        assert board[0]["count"] == 1 and board[0]["days"] == ["2026-10-21"]
        assert board[0]["reached"] is False
