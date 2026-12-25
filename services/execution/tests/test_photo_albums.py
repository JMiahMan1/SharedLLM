"""The family's albums: who may do what, and that a picture is never touched."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from services.execution import photo_albums, photo_marks, photos
from services.execution.photo_uploads import Refused

SAM = SimpleNamespace(user="Sam", is_admin=False, family_role="son")
KIM = SimpleNamespace(user="kim", is_admin=False, family_role="daughter")
MUM = SimpleNamespace(user="pat", is_admin=False, family_role="mother")


def item(number, taken):
    return {"id": number, "name": f"{number}.jpg", "path": f"p/{number}.jpg", "taken": taken, "version": "v", "width": 4, "height": 3}


@pytest.fixture(autouse=True)
def family(monkeypatch, tmp_path):
    index = photos._Index()
    index.put([item(1, 300), item(2, 100), item(3, 200)], "x")
    state = {"index": index}

    async def index_for(_account, _wait):
        return state["index"]

    monkeypatch.setattr(photo_albums, "DB", tmp_path / "new" / "albums.db")
    monkeypatch.setattr(photo_marks, "DB", tmp_path / "marks.db")
    monkeypatch.setattr(photos, "sources", lambda _who: {photos.SHARED: object()})
    monkeypatch.setattr(photos, "_index_for", index_for)
    return state


async def do(who, action, album=0, *, title="", source="family", file_id=0):
    return await photo_albums.act(who, action=action, album=album, title=title, source=source, file_id=file_id)


async def refused(status, *args, **more):
    with pytest.raises(Refused) as no:
        await do(*args, **more)
    assert no.value.status == status


async def test_everybody_fills_an_album_and_sees_it_in_the_order_taken():
    number = (await do(SAM, "make", title="  Summer   at the lake "))["id"]
    assert await do(SAM, "add", number, file_id=1) == {"new": True}
    assert await do(KIM, "add", number, file_id=2) == {"new": True}
    assert await do(KIM, "add", number, file_id=2) == {"new": False}
    assert await photo_albums.list_all(KIM) == [
        {"id": number, "title": "Summer at the lake", "maker": "sam", "count": 2, "cover": 1, "may_change": False}]
    seen = await do(KIM, "look", number)
    assert [(p["id"], p["source"], p["may_remove"]) for p in seen["photos"]] == [(2, "family", True), (1, "family", False)]
    assert (await do(MUM, "look", number))["may_change"] is True


async def test_who_may_change_what():
    number = (await do(SAM, "make", title="Trip"))["id"]
    await do(SAM, "add", number, file_id=1)
    await refused(403, KIM, "rename", number, title="Mine")
    await refused(403, KIM, "delete", number)
    await refused(403, KIM, "remove", number, file_id=1)
    await do(SAM, "rename", number, title="Trip 2")
    await do(MUM, "remove", number, file_id=1)
    assert (await do(SAM, "look", number))["photos"] == []
    await do(MUM, "delete", number)
    assert await photo_albums.list_all(SAM) == []
    assert (await photos.find(SAM, "family", 1))["id"] == 1  # the picture itself stays
    for action in ("look", "rename", "delete", "add", "remove"):
        await refused(404, SAM, action, number, title="x", file_id=1)


async def test_a_name_is_needed_and_fits():
    for title in ("", "   ", "x" * 81):
        await refused(400, SAM, "make", title=title)
    number = (await do(SAM, "make", title="x" * 80))["id"]
    await refused(400, SAM, "rename", number, title=" ")


async def test_an_own_picture_goes_in_as_the_familys_copy(monkeypatch):
    number, shared = (await do(SAM, "make", title="Trip"))["id"], []

    async def share(_who, file_id):
        shared.append(file_id)
        return True, 3 if file_id == 50 else 0

    monkeypatch.setattr(photo_albums.photo_uploads, "share", share)
    await refused(404, SAM, "add", 99, source="mine", file_id=50)
    assert shared == []  # nothing is shared for an album that is not there
    await do(SAM, "add", number, source="mine", file_id=50)
    assert [p["id"] for p in (await do(SAM, "look", number))["photos"]] == [3]
    await refused(503, SAM, "add", number, source="mine", file_id=51)
    await refused(404, SAM, "add", number, file_id=77)


async def test_a_picture_deleted_in_nextcloud_is_left_out_but_nothing_is_lost_while_it_is_away(family):
    number = (await do(SAM, "make", title="Trip"))["id"]
    for photo in (1, 2):
        await do(SAM, "add", number, file_id=photo)
    full = family["index"]
    family["index"] = photos._Index()  # Nextcloud cannot be read
    assert (await photo_albums.list_all(SAM))[0]["count"] == 2
    await refused(503, SAM, "look", number)
    full.put([item(2, 100)], "y")
    family["index"] = full
    assert (await photo_albums.list_all(SAM))[0] | {"id": 0} == {
        "id": 0, "title": "Trip", "maker": "sam", "count": 1, "cover": 2, "may_change": True}


async def test_a_deleted_person_leaves_the_albums_to_the_family():
    number = (await do(SAM, "make", title="Trip"))["id"]
    await do(SAM, "add", number, file_id=1)
    assert photo_albums.forget("sam") == 2
    seen = await do(MUM, "look", number)
    assert (seen["maker"], len(seen["photos"])) == ("", 1)
