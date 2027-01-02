"""People named on the family's photos, and searching the album by person."""

from __future__ import annotations

import calendar
from types import SimpleNamespace

import pytest

from services.execution import photo_marks, photos


def shot(number: int, day: str, minute: int = 0, name: str = "") -> tuple[dict, str]:
    y, m, d = map(int, day.split("-"))
    return {"id": number, "name": name or f"IMG_{number}.jpg", "path": f"Photos/{number}.jpg", "version": "v",
            "taken": calendar.timegm((y, m, d, 10 + minute // 60, minute % 60, 0))}, "family"


def person(name="sam", **more):
    return SimpleNamespace(user=name, is_admin=False, family_role="child", **more)


@pytest.fixture
def album(monkeypatch, tmp_path):
    monkeypatch.setattr(photo_marks, "DB", tmp_path / "marks" / "marks.db")
    lists = {
        "family": [shot(n, "2023-12-24", n * 5)[0] for n in range(1, 4)],
        "sam": [shot(50, "2022-12-24")[0]],
    }

    def index_for(account, _wait):
        made = photos._Index()
        made.put(sorted(lists[account], key=lambda item: -item["taken"]), "x")
        return made

    async def index(account, wait):
        return index_for(account, wait)

    monkeypatch.setattr(photos, "sources", lambda who: {"family": "family", "mine": who.user.lower()})
    monkeypatch.setattr(photos, "_index_for", index)
    monkeypatch.setattr(photos, "_start_warming", lambda *_: None)
    return lists


def test_faces_can_be_named_renamed_removed_and_searched(monkeypatch, tmp_path):
    monkeypatch.setattr(photo_marks, "DB", tmp_path / "marks" / "marks.db")
    photo_marks.add_face("family", 9, "sam", "Molly")
    photo_marks.add_face("family", 9, "sam", " molly ")
    photo_marks.add_face("family", 10, "sam", "Molly")
    found = photo_marks.details("family", 9, "sam")
    assert [(face["name"], face["by"]) for face in found["faces"]] == [("Molly", "sam")]
    assert photo_marks.summary("sam")[("family", 9)]["faces"] == ["Molly"]
    assert photo_marks.face_profiles("sam") == [{"name": "Molly", "photos": 2, "faces": 2}]
    assert photo_marks.photos_with_face("sam", "MOLLY") == {("family", 9), ("family", 10)}

    number = found["faces"][0]["id"]
    assert photo_marks.rename_face("family", 9, "sam", number, "Mollie")
    assert photo_marks.details("family", 9, "sam")["faces"][0]["name"] == "Mollie"
    assert photo_marks.photos_with_face("sam", "Molly") == {("family", 10)}
    assert photo_marks.remove_face("family", 9, "sam", number)
    assert photo_marks.details("family", 9, "sam")["faces"] == []

    # A private album's label is not visible in the shared album's search.
    photo_marks.add_face("mine", 50, "sam", "Molly")
    assert photo_marks.photos_with_face("sam", "Molly", source="family") == {("family", 10)}
    assert photo_marks.photos_with_face("sam", "Molly", source="mine") == {("mine", 50)}


async def test_face_names_come_back_per_picture_as_the_caller_sees_them(album):
    sam = person()
    photo_marks.add_face("family", 11, "sam", "Kaleb")
    photo_marks.add_face("family", 11, "sam", "Kaleb")  # the same name twice is one person
    photo_marks.add_face("mine", 51, "sam", "Molly")

    assert photo_marks.faces_for("family", sam.user, [11, 12]) == {11: ["Kaleb"], 12: []}
    assert photo_marks.faces_for("mine", sam.user, [51]) == {51: ["Molly"]}
    assert photo_marks.faces_for("mine", "someone-else", [51]) == {51: []}


async def test_photos_can_be_filtered_and_marked_with_faces(album):
    sam = person()

    marked = await photos.mark(sam, source="family", file_id=1, action="face_add", text="Molly")
    assert [(face["name"], face["by"]) for face in marked["faces"]] == [("Molly", "sam")]
    await photos.mark(sam, source="family", file_id=2, action="face_add", text="Sam")

    filtered = await photos.list_photos(sam, face="molly", limit=10)
    assert [photo["id"] for photo in filtered["photos"]] == [1]
    assert filtered["total"] == 1
    assert [entry["count"] for entry in filtered["months"]] == [1]
    unfiltered = await photos.list_photos(sam, limit=10)
    assert unfiltered["total"] == 4

    number = marked["faces"][0]["id"]
    renamed = await photos.mark(sam, source="family", file_id=1, action="face_rename", number=number, text="Mollie")
    assert renamed["faces"][0]["name"] == "Mollie"
    assert (await photos.list_photos(sam, face="Molly", limit=10))["total"] == 0
    assert (await photos.list_photos(sam, face="Mollie", limit=10))["total"] == 1
    removed = await photos.mark(sam, source="family", file_id=1, action="face_remove", number=number)
    assert removed["faces"] == []

    with pytest.raises(ValueError):
        await photos.mark(sam, source="family", file_id=1, action="face_rename", number=999, text="Nobody")
