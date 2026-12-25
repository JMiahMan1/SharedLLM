"""The stories the family's pictures tell, and the hearts, words and hiding that go with them."""

from __future__ import annotations

import calendar
from datetime import date
from types import SimpleNamespace

import pytest

from services.execution import photo_marks, photo_stories, photos
from services.execution.photo_stories import choose, easter, stories

CHRISTMAS_EVE = date(2026, 12, 24)


def shot(number: int, day: str, minute: int = 0, name: str = "") -> tuple[dict, str]:
    y, m, d = map(int, day.split("-"))
    return {"id": number, "name": name or f"IMG_{number}.jpg", "path": f"Photos/{number}.jpg", "version": "v",
            "taken": calendar.timegm((y, m, d, 10 + minute // 60, minute % 60, 0))}, "family"


def some(first: int, day: str, count: int) -> list:
    return [shot(first + n, day, n * 5) for n in range(count)]


def told(pairs, today=CHRISTMAS_EVE):
    return {story["id"]: story for story in stories(pairs, today)}


def test_nothing_to_tell_means_no_stories():
    assert stories([], CHRISTMAS_EVE) == []
    assert stories(some(1, "2025-06-01", 3), CHRISTMAS_EVE) == []


def test_christmas_eve_with_a_few_years_of_pictures():
    pairs = [*some(100, "2023-12-24", 3), *some(200, "2021-12-25", 3), *some(300, "2024-12-22", 5), *some(400, "2026-11-10", 9), *some(500, "2026-07-04", 30)]
    found = told(pairs)
    assert list(found) == ["day", "holiday-christmas", "week-2024", "month-2026-11", "year-2026"]
    assert found["day"]["subtitle"] == "2023"
    assert (found["holiday-christmas"]["title"], found["holiday-christmas"]["subtitle"]) == ("Christmas through the years", "2023, 2021")
    assert (found["week-2024"]["title"], found["week-2024"]["subtitle"]) == ("This week", "2 years ago")
    assert (found["month-2026-11"]["title"], found["year-2026"]["title"]) == ("November", "Our 2026")
    # Oldest first, so that it is told in order.
    taken = [item["taken"] for item, _ in found["holiday-christmas"]["pictures"]]
    assert taken == sorted(taken)


def test_one_year_of_a_holiday_is_not_through_the_years():
    assert "holiday-christmas" not in told(some(1, "2023-12-25", 5))


def test_new_year_reaches_over_midnight():
    pairs = [*some(1, "2022-12-31", 2), *some(10, "2023-01-01", 2), *some(20, "2020-12-31", 2)]
    for today in (date(2026, 12, 30), date(2027, 1, 2)):
        assert len(told(pairs, today)["holiday-new-year"]["pictures"]) == 6


def test_moving_holidays():
    assert [easter(y) for y in (2024, 2025, 2026, 2027)] == [date(2024, 3, 31), date(2025, 4, 20), date(2026, 4, 5), date(2027, 3, 28)]
    assert [photo_stories._thanksgiving(y).day for y in (2024, 2025, 2026)] == [28, 27, 26]
    assert photo_stories._nth_sunday(2026, 5, 2) == date(2026, 5, 10) and photo_stories._nth_sunday(2026, 6, 3) == date(2026, 6, 21)


def test_every_day_of_a_leap_year_works():
    pairs = [pair for year in (2016, 2020, 2023) for month in range(1, 13) for pair in some(year * 100 + month * 10, f"{year}-{month:02d}-28", 4)]
    for number in range(366):
        for story in stories(pairs, date.fromordinal(date(2028, 1, 1).toordinal() + number)):
            assert story["pictures"] and story["title"] and story["subtitle"]


def test_one_of_a_burst_no_screenshots_and_the_loved_ones_are_in():
    burst = [({**shot(n, "2024-05-01")[0], "taken": 1_700_000_000 + n}, "family") for n in range(5)]
    loved = {3: 2, 77: 1}
    shown = choose([*burst, shot(9, "2024-05-02", name="Screenshot_2024.png")], 10, lambda p: loved.get(p[0]["id"], 0))
    assert [item["id"] for item, _ in shown] == [3]
    many = some(1, "2024-05-01", 200)
    shown = choose(many, 24, lambda p: loved.get(p[0]["id"], 0))
    assert len(shown) == 24 and 77 in {item["id"] for item, _ in shown}
    assert shown[0][0]["id"] < 10 and shown[-1][0]["id"] > 185


# --- With accounts -----------------------------------------------------------


def person(name="sam", **more):
    return SimpleNamespace(user=name, is_admin=False, family_role="child", **more)


@pytest.fixture
def album(monkeypatch, tmp_path):
    """Two accounts: the family's, and one of each person's own."""
    monkeypatch.setattr(photo_marks, "DB", tmp_path / "marks" / "marks.db")
    lists = {"family": [shot(n, "2023-12-24", n * 5)[0] for n in range(1, 4)], "sam": [shot(50, "2022-12-24")[0]], "dad": [shot(60, "2022-12-24")[0]]}

    def index(who):
        made = photos._Index()
        made.put(sorted(lists[who], key=lambda i: -i["taken"]), "x")
        return made

    async def index_for(account, _wait):
        return index(account)

    monkeypatch.setattr(photos, "sources", lambda who: {"family": "family", "mine": who.user.lower()})
    monkeypatch.setattr(photos, "_index_for", index_for)
    monkeypatch.setattr(photos, "_start_warming", lambda *_: None)
    return lists


async def ids(who, story="day"):
    found = {s["id"]: s for s in (await photos.list_stories(who, today=CHRISTMAS_EVE))["stories"]}
    return {(p["source"], p["id"]) for p in found[story]["pictures"]} if story in found else set()


async def test_hearts_and_words_are_shared_on_family_pictures_only(album):
    sam, dad = person(), person("Dad")
    await photos.mark(sam, source="family", file_id=1, action="heart")
    await photos.mark(sam, source="family", file_id=1, action="heart")
    seen = await photos.mark(dad, source="family", file_id=1, action="write", text="Look how small!")
    assert seen["hearts"] == ["sam"] and [(w["person"], w["text"]) for w in seen["words"]] == [("dad", "Look how small!")]
    page = await photos.list_photos(dad)
    first = next(p for p in page["photos"] if p["id"] == 1)
    assert (first["hearts"], first["hearted"], first["words"]) == (1, False, 1)
    assert "path" not in first
    # One's own pictures stay one's own, marks included.
    await photos.mark(sam, source="mine", file_id=50, action="write", text="only mine")
    assert await photos.mark(dad, source="mine", file_id=50, action="look") is None
    assert await photos.mark(sam, source="family", file_id=999, action="heart") is None
    assert "only mine" not in str(await photos.mark(dad, source="mine", file_id=60, action="look"))
    assert (await photos.mark(sam, source="family", file_id=1, action="heart", on=False))["hearts"] == []


async def test_only_the_writer_or_a_parent_takes_words_back(album):
    sam, eva, dad = person(), person("eva"), person("dad")
    dad.family_role = "father"
    album["eva"] = []
    number = (await photos.mark(sam, source="family", file_id=1, action="write", text="hi"))["words"][0]["id"]
    assert await photos.mark(eva, source="family", file_id=1, action="erase", number=number) is None
    assert await photos.mark(eva, source="family", file_id=2, action="erase", number=number) is None
    assert (await photos.mark(dad, source="family", file_id=1, action="erase", number=number))["words"] == []


async def test_hiding_is_for_oneself_and_for_everybody_only_from_a_parent(album):
    sam, dad = person(), person("dad")
    dad.family_role = "father"
    await photos.mark(sam, source="family", file_id=1, action="hide_photo", everyone=True)
    assert ("family", 1) not in await ids(sam) and ("family", 1) in await ids(dad)
    await photos.mark(dad, source="family", file_id=2, action="hide_day", everyone=True)
    assert await ids(sam) == {("mine", 50)} and await ids(dad) == {("mine", 60)}
    # The pictures themselves are still there, and it can be taken back.
    assert {p["id"] for p in (await photos.list_photos(sam))["photos"]} == {1, 2, 3, 50}
    assert {(h["kind"], h["what"], h["everyone"]) for h in (await photos.list_stories(sam))["hidden"]} == {
        ("photo", "family:1", False), ("day", "2023-12-24", True)}
    photo_marks.hide("day", "2023-12-24", "sam", False)
    assert await ids(sam) == {("mine", 50)}
    photo_marks.hide("day", "2023-12-24", "dad", False, everyone=True)
    assert await ids(sam) == {("family", 2), ("family", 3), ("mine", 50)}


async def test_a_deleted_person_leaves_nothing_here(album):
    sam = person()
    for action in ("heart", "write", "hide_photo"):
        await photos.mark(sam, source="family", file_id=1, action=action, text="x")
        await photos.mark(sam, source="mine", file_id=50, action=action, text="x")
    photo_marks.forget("sam")
    assert photo_marks.summary("sam") == {} and photo_marks.hidden("sam") == (set(), set())


async def test_the_pictures_are_there_even_when_the_marks_are_not(album, monkeypatch, tmp_path):
    (tmp_path / "file").write_text("in the way")
    monkeypatch.setattr(photo_marks, "DB", tmp_path / "file" / "marks.db")
    assert len((await photos.list_photos(person()))["photos"]) == 4
    assert await ids(person()) == {("family", 1), ("family", 2), ("family", 3), ("mine", 50)}
