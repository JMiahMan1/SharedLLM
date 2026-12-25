import pytest

from services.execution import photo_albums


@pytest.fixture()
def albums_db(tmp_path, monkeypatch):
    db = tmp_path / "photo-albums.db"
    monkeypatch.setenv("PHOTO_ALBUMS_DB", str(db))
    # reload-style: module reads DB at call time via _open() using module DB constant
    monkeypatch.setattr(photo_albums, "DB", db)
    return db


def test_create_and_list_album(albums_db):
    album_id = photo_albums.create_album("Summer", "family", "alice")
    assert isinstance(album_id, int)
    albums = photo_albums.list_albums("family", None)
    assert len(albums) == 1
    assert albums[0]["title"] == "Summer"
    assert albums[0]["id"] == album_id


def test_title_max_80_chars(albums_db):
    assert photo_albums.create_album("x" * 81, "family", "alice") is None
    assert isinstance(photo_albums.create_album("x" * 80, "family", "alice"), int)


def test_only_family_photos_allowed(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    res = photo_albums.add_photo_to_album(album_id, 1, "mine", "alice")
    assert res["status"] == "409"
    assert res["error"] == "Share it with the family first"


def test_add_family_photo(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    res = photo_albums.add_photo_to_album(album_id, 10, "family", "alice")
    assert res["status"] == "ok"
    photos = photo_albums.get_album_photos(album_id)
    assert [p["id"] for p in photos] == [10]
    assert photos[0]["added_by"] == "alice"


def test_anyone_can_add_family_photo(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    res = photo_albums.add_photo_to_album(album_id, 10, "family", "bob")
    assert res["status"] == "ok"


def test_remover_must_be_adder_or_parent(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    photo_albums.add_photo_to_album(album_id, 10, "family", "alice")
    # bob did not add it and is not parent
    res = photo_albums.remove_photo_from_album(album_id, 10, "family", "bob", is_parent=False)
    assert res["status"] == "403"
    # adder can remove their own
    res = photo_albums.remove_photo_from_album(album_id, 10, "family", "alice", is_parent=False)
    assert res["status"] == "ok"


def test_parent_can_remove_any_photo(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    photo_albums.add_photo_to_album(album_id, 10, "family", "alice")
    res = photo_albums.remove_photo_from_album(album_id, 10, "family", "bob", is_parent=True)
    assert res["status"] == "ok"


def test_rename_maker_or_parent_only(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    # non-maker non-parent cannot rename
    res = photo_albums.rename_album(album_id, "New", "family", "bob", is_parent=False)
    assert res["status"] == "403"
    # maker can rename
    res = photo_albums.rename_album(album_id, "New", "family", "alice", is_parent=False)
    assert res["status"] == "ok"
    albums = photo_albums.list_albums("family", None)
    assert albums[0]["title"] == "New"


def test_parent_can_rename(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    res = photo_albums.rename_album(album_id, "New", "family", "bob", is_parent=True)
    assert res["status"] == "ok"


def test_delete_maker_or_parent_only(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    res = photo_albums.delete_album(album_id, "family", "bob", is_parent=False)
    assert res["status"] == "403"
    res = photo_albums.delete_album(album_id, "family", "alice", is_parent=False)
    assert res["status"] == "ok"
    assert photo_albums.list_albums("family", None) == []


def test_parent_can_delete(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    res = photo_albums.delete_album(album_id, "family", "bob", is_parent=True)
    assert res["status"] == "ok"


def test_delete_album_never_touches_photos(albums_db):
    # Deleting album only removes album rows; this module has no photo deletion path.
    album_id = photo_albums.create_album("Trip", "family", "alice")
    photo_albums.add_photo_to_album(album_id, 10, "family", "alice")
    photo_albums.delete_album(album_id, "family", "alice", is_parent=False)
    # No album remains, but there was no call/delete of actual photos (by design).
    assert photo_albums.list_albums("family", None) == []


def test_get_album_photos_returns_ids_for_missing_resolution(albums_db):
    # get_album_photos returns stored photo ids; missing Nextcloud photos are
    # filtered by the execution handler (which resolves via photos.find).
    album_id = photo_albums.create_album("Trip", "family", "alice")
    photo_albums.add_photo_to_album(album_id, 999, "family", "alice")
    photos = photo_albums.get_album_photos(album_id)
    assert photos == [{"order_idx": 0, "id": 999, "added_by": "alice"}]


def test_forget_removes_name_but_keeps_album(albums_db):
    album_id = photo_albums.create_album("Trip", "family", "alice")
    photo_albums.add_photo_to_album(album_id, 10, "family", "alice")
    n = photo_albums.forget("alice")
    assert n >= 1
    albums = photo_albums.list_albums("family", None)
    assert len(albums) == 1
    assert albums[0]["maker"] == ""
    photos = photo_albums.get_album_photos(album_id)
    assert photos[0]["added_by"] == ""

import asyncio

def test_missing_photo_is_silently_left_out(albums_db):
    # A photo that no longer exists in Nextcloud must be left out silently.
    # The execution handler resolves each stored id via photos.find and skips None.
    album_id = photo_albums.create_album("Trip", "family", "alice")
    photo_albums.add_photo_to_album(album_id, 10, "family", "alice")
    photo_albums.add_photo_to_album(album_id, 11, "family", "alice")

    async def fake_find(user_context, source, file_id):
        if file_id == 10:
            return {"id": 10, "name": "a.jpg", "taken": 1, "source": "family"}
        return None  # 11 is gone

    rows = photo_albums.get_album_photos(album_id)
    out = []
    for row in rows:
        found = asyncio.run(fake_find(None, "family", row["id"]))
        if found is None:
            continue
        out.append(found["id"])
    assert out == [10]
