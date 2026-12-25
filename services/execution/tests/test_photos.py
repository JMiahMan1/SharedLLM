"""The Memories page's photos: which accounts a person sees, dates, paging, and what is never handed out."""
from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from typing import ClassVar

import pytest

from services.execution import photos

HEAD = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"'
        ' xmlns:nc="http://nextcloud.org/ns">')


def _node(number: int, path: str, taken: str = "", modified: str = "Sun, 11 Sep 2011 10:10:04 GMT") -> str:
    when = f"<nc:metadata-photos-original_date_time>{taken}</nc:metadata-photos-original_date_time>" if taken else ""
    return (f"<d:response><d:href>/remote.php/dav/files/{path}</d:href><d:propstat><d:prop><oc:fileid>{number}</oc:fileid>"
            f"<d:getlastmodified>{modified}</d:getlastmodified>{when}"
            "<nc:metadata-photos-size><width>400</width><height>300</height></nc:metadata-photos-size>"
            "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")


# 2014-07-04 14:30, 2019-12-25 08:00 and 2023-01-02 09:00 on the camera's clock.
JULY, CHRISTMAS, JANUARY = "1404484200", "1577260800", "1672650000"


class Cloud:
    """A made-up Nextcloud with two accounts, counting what it is asked."""

    def __init__(self) -> None:
        self.files = {
            "house": [_node(1, "house/Photos/a.jpg", JULY), _node(2, "house/Photos/b%20c.jpg", CHRISTMAS)],
            "sam": [_node(3, "sam/Photos/own.jpg", JANUARY), _node(2, "sam/Photos/Shared/b%20c.jpg", CHRISTMAS)],
        }
        self.etag, self.lists, self.down = "one", 0, False

    async def request(self, method, url, *, auth, data=None, **_kwargs):
        if self.down:
            raise ConnectionError("refused")
        if method == "PROPFIND":
            if not url.endswith("/Photos"):
                return {"status_code": 404, "ok": False, "text": ""}
            return {"status_code": 207, "ok": False, "text": f"<d:getetag>{self.etag}</d:getetag>"}
        assert method == "SEARCH" and f"/files/{auth[0]}/Photos" in data
        self.lists += 1
        return {"status_code": 207, "ok": False, "text": HEAD + "".join(self.files[auth[0]]) + "</d:multistatus>"}


class Store:
    kept: ClassVar[dict[str, str]] = {}

    async def get(self, key):
        return self.kept.get(key)

    async def set(self, key, value, ex=None):
        self.kept[key] = value

    async def aclose(self):
        return None


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    made = Cloud()
    Store.kept = {}
    photos._indexes.clear()

    async def redis():
        return Store()

    monkeypatch.setattr(photos, "request", made.request)
    monkeypatch.setattr(photos, "_redis", redis)
    monkeypatch.setattr(photos, "THUMBS_DIR", tmp_path)
    monkeypatch.setattr(photos, "_start_warming", lambda *_: None)
    photos._lanes.clear()
    monkeypatch.setattr(photos.config, "NEXTCLOUD_URL", "https://cloud.example")
    monkeypatch.setattr(photos.config, "NEXTCLOUD_USER", "house")
    monkeypatch.setattr(photos.config, "NEXTCLOUD_PASS", "made-up")
    monkeypatch.setattr(photos.config, "MEMORIES_PHOTO_FOLDERS", "")
    yield made
    photos._indexes.clear()


def _person(name="sam", login="sam"):
    return SimpleNamespace(user=name, nextcloud_url="https://cloud.example", nextcloud_user=login, nextcloud_pass="made-up")


async def test_family_and_own_photos_together_newest_first_and_a_shared_one_once(cloud):
    page = await photos.list_photos(_person())
    assert [(p["id"], p["source"]) for p in page["photos"]] == [(3, "mine"), (2, "family"), (1, "family")]
    assert page["months"] == [{"month": "2023-01", "count": 1}, {"month": "2019-12", "count": 1}, {"month": "2014-07", "count": 1}]
    assert page["photos"][1]["name"] == "b c.jpg"
    assert all("path" not in p for p in page["photos"])


async def test_who_uses_the_shared_login_sees_it_once_and_without_a_login_only_the_family(cloud):
    assert set((await photos.list_photos(_person(login="house")))["sources"]) == {"family"}
    assert set((await photos.list_photos(_person(login=None)))["sources"]) == {"family"}


async def test_another_persons_own_photo_is_never_handed_out(cloud, monkeypatch):
    async def preview(self, file_id, size, lane=0):
        return 200, "image/jpeg", b"\xff\xd8picture"

    monkeypatch.setattr(photos.NextcloudPersonalDataProvider, "preview", preview)
    ask = {"size": 400, "original": False}
    assert (await photos.photo_bytes(_person(), source="mine", file_id=3, **ask))[0] == 200
    cloud.files["kim"] = []
    assert (await photos.photo_bytes(_person("kim", "kim"), source="mine", file_id=3, **ask))[0] == 404
    # 99 exists in the shared account but is no photo in the list: a document, say.
    assert (await photos.photo_bytes(_person(), source="family", file_id=99, **ask))[0] == 404


async def test_a_page_a_month_and_the_rest(cloud):
    page = await photos.list_photos(_person(), limit=2)
    assert page["next_offset"] == 2
    assert [p["id"] for p in (await photos.list_photos(_person(), offset=2, limit=2))["photos"]] == [1]
    jumped = await photos.list_photos(_person(), month="2016-05")
    assert [p["id"] for p in jumped["photos"]] == [1]
    assert jumped["offset"] == 2


async def test_on_this_day_only_from_earlier_years(cloud):
    page = await photos.list_photos(_person(), today=date(2026, 12, 25))
    assert [p["id"] for p in page["on_this_day"]] == [2]
    assert (await photos.list_photos(_person(), today=date(2019, 12, 25)))["on_this_day"] == []


async def test_listed_again_only_when_a_folder_changed_and_kept_over_a_restart(cloud, monkeypatch):
    monkeypatch.setattr(photos, "CHECK_EVERY_S", 0.0)
    await photos.list_photos(_person(login="house"))
    photos._indexes.clear()  # the service restarted
    await photos.list_photos(_person(login="house"))
    assert cloud.lists == 1
    cloud.etag = "two"
    cloud.files["house"].append(_node(7, "house/Photos/new.jpg", JANUARY))
    await photos.list_photos(_person(login="house"))
    await asyncio.gather(*(i.task for i in photos._indexes.values() if i.task))
    assert cloud.lists == 2
    assert (await photos.list_photos(_person(login="house")))["total"] == 3


async def test_nextcloud_away_says_so_and_keeps_showing_what_is_known(cloud, monkeypatch):
    cloud.down = True
    page = await photos.list_photos(_person())
    assert page["sources"]["family"]["state"] == "unavailable"
    assert "could not be reached" in page["sources"]["family"]["message"]
    cloud.down = False
    monkeypatch.setattr(photos, "CHECK_EVERY_S", 0.0)
    assert (await photos.list_photos(_person()))["total"] == 3
    cloud.down = True
    page = await photos.list_photos(_person())
    assert (page["total"], page["sources"]["family"]["state"]) == (3, "ready")


async def test_family_thumbnails_are_kept_own_ones_never_and_a_changed_picture_gets_a_new_one(cloud, monkeypatch, tmp_path):
    asked = []

    async def preview(self, file_id, size, lane=0):
        asked.append(file_id)
        return 200, "image/jpeg", b"\xff\xd8" + str(len(asked)).encode()

    monkeypatch.setattr(photos.NextcloudPersonalDataProvider, "preview", preview)
    for _ in range(2):
        for source, number in (("family", 1), ("mine", 3)):
            await photos.photo_bytes(_person(), source=source, file_id=number, size=photos.TILE, original=False)
    assert asked == [1, 3, 3]
    assert [f.name.split("-")[0] for f in tmp_path.rglob("*") if f.is_file()] == ["1"]
    account = photos.sources(_person())["family"]
    changed = [{"id": 1, "version": "other"}, {"id": 2, "version": "x"}]
    assert photos._tidy(account, changed) == {1, 2}
    assert not [f for f in tmp_path.rglob("*") if f.is_file()]


async def test_making_them_in_advance_stops_when_nextcloud_keeps_failing(cloud, monkeypatch):
    asked = []

    async def preview(self, file_id, size, lane=0):
        asked.append(lane)
        raise ConnectionError("refused")

    monkeypatch.setattr(photos.NextcloudPersonalDataProvider, "preview", preview)
    monkeypatch.setattr(photos, "WARM_PAUSE_S", 0)
    account = photos.sources(_person())["family"]
    await photos._warm(account, [{"id": n, "version": "x"} for n in range(1, 50)])
    assert asked == [photos.LANES + 1] * photos.WARM_GIVES_UP_AFTER


def test_date_from_the_name_then_from_the_file():
    text = HEAD + _node(1, "house/Photos/IMG_20180704_211509.jpg") + _node(2, "house/Photos/scan.png") + "</d:multistatus>"
    named, plain = photos.parse_pictures(text)
    assert photos._month(named) == "2018-07"
    assert photos._month(plain) == "2011-09"


def test_the_day_a_file_was_copied_is_no_date_from_the_camera():
    """Nextcloud gives the file's own time when the camera left none: 686 videos lay in the month they were copied."""
    copied = int(photos.parse_pictures(HEAD + _node(1, "house/Photos/scan.png") + "</d:multistatus>")[0]["taken"])
    camera = 1262304000
    text = (HEAD + _node(1, "house/Photos/20220814_101500.MP4", copied) + _node(2, "house/Photos/scan.png", copied + 7200)
            + _node(3, "house/Photos/20220814_101500.jpg", camera) + "</d:multistatus>")
    video, scan, photo = photos.parse_pictures(text)
    assert photos._month(video) == "2022-08"
    assert scan["taken"] == copied + 7200
    assert photo["taken"] == camera


def test_folders_are_a_setting(monkeypatch):
    monkeypatch.setattr(photos.config, "MEMORIES_PHOTO_FOLDERS", " Pictures/Family/ ,, ../Secret, Pictures/Family")
    assert photos.photo_folders() == ["Pictures/Family"]
    monkeypatch.setattr(photos.config, "MEMORIES_PHOTO_FOLDERS", "")
    assert photos.photo_folders()[0] == "Photos"


def test_a_folder_of_beloved_pictures_is_left_out():
    text = (HEAD + _node(1, "house/Photos/Beloved/IMG_1.jpg") + _node(2, "house/Photos/2024/Our%20beloved%20album/IMG_2.jpg")
            + _node(3, "house/Photos/beloved-dog.jpg") + _node(4, "house/Photos/2024/IMG_4.jpg") + "</d:multistatus>")
    assert [item["id"] for item in photos.parse_pictures(text)] == [3, 4]
