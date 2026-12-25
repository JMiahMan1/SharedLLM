"""Videos between the photos: listed, played in pieces, and shared without being held in memory."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from test_photo_uploads import TAKEN, cloud, person  # noqa: F401 - the pretend Nextcloud
from test_photos import HEAD, _node

from services.execution import main, photo_uploads, photos

FILM = bytes(range(256)) * 4000


def _typed(node: str, kind: str) -> str:
    return node.replace("<oc:fileid>", f"<d:getcontenttype>{kind}</d:getcontenttype><oc:fileid>")


def test_the_list_says_what_is_a_video():
    text = (HEAD + _typed(_node(1, "house/Photos/a.mp4"), "video/mp4") + _typed(_node(2, "house/Photos/b.jpg"), "image/jpeg")
            + _typed(_node(3, "house/Photos/Beloved/c.mp4"), "video/mp4") + "</d:multistatus>")
    assert [(p["id"], p.get("video")) for p in photos.parse_pictures(text)] == [(1, True), (2, None)]
    assert "video/mp4" in photos._search_body("house", "Photos")


@pytest.fixture
def film(cloud):  # noqa: F811
    cloud.files["sam/Photos/film.mp4"] = FILM
    cloud.files["sam/Photos/own.jpg"] = b"\xff\xd8x"
    item = {"size": 1, "taken": TAKEN, "version": "v"}
    cloud.listed["sam"] = [{**item, "id": 5, "name": "film.mp4", "path": "Photos/film.mp4", "video": True},
                           {**item, "id": 6, "name": "own.jpg", "path": "Photos/own.jpg"}]
    return cloud


async def test_a_player_gets_the_part_it_asks_for(film):
    who = {"user": "sam", "nextcloud_url": film.url, "nextcloud_user": "sam", "nextcloud_pass": "x"}
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://x", headers={"X-Internal-Secret": main.INTERNAL_SECRET}) as client:
        async def get(number=5, user=who, **headers):
            return await client.post("/execute/photos/video", json={"user_context": user, "source": "mine", "file_id": number}, headers=headers)

        whole = await get()
        assert (whole.status_code, whole.content) == (200, FILM)
        part = await get(Range="bytes=100-299")
        assert (part.status_code, part.content, part.headers["content-range"]) == (206, FILM[100:300], f"bytes 100-299/{len(FILM)}")
        assert (await get(Range=f"bytes={len(FILM)}-")).status_code == 416
        assert (await get(6)).status_code == 404  # a picture
        assert (await get(user={**who, "user": "kim", "nextcloud_user": "kim"})).status_code == 404
        assert (await get(number=5, user={**who, "nextcloud_user": "house"})).status_code == 404
    assert (await photos.photo_bytes(person(film), source="mine", file_id=5, size=512, original=True))[0] == 404


async def test_the_family_gets_a_copy_of_a_video(film):
    assert await photo_uploads.share(person(film), 5) == (True, 1234)
    assert film.files["house/Photos/From the family/2024/07/film.mp4"] == FILM
