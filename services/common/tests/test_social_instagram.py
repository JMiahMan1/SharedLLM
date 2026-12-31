"""Hermetic unit/contract tests for the Instagram Graph client wrapper.

No live network: a fake transport records requests and returns canned responses.
Covers single image, carousel, Reel container creation/polling/publish, and
error handling, plus adapter scaffolding for Facebook and Threads.
"""

import pytest

from services.common.social.facebook import FacebookPageClient
from services.common.social.instagram import InstagramAPIError, InstagramClient
from services.common.social.threads import ThreadsClient


class FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def json(self):
        return self._payload


class FakeTransport:
    def __init__(self, responses):
        # responses is a list of (method, payload, status) or dicts to return in order
        self.responses = list(responses)
        self.calls = []

    async def post(self, url, *, data=None, json=None, params=None, timeout=None):
        self.calls.append({"method": "POST", "url": url, "data": data, "json": json, "params": params})
        return self._pop()

    async def get(self, url, *, params=None, timeout=None):
        self.calls.append({"method": "GET", "url": url, "params": params})
        return self._pop()

    def _pop(self):
        if not self.responses:
            raise AssertionError("FakeTransport ran out of responses")
        next_item = self.responses.pop(0)
        if isinstance(next_item, FakeResp):
            return next_item
        if isinstance(next_item, tuple):
            payload, status = next_item
            return FakeResp(payload, status)
        return FakeResp(next_item, 200)


@pytest.mark.asyncio
async def test_publish_single_image_contract():
    transport = FakeTransport([
        {"id": "container-1"},
        {"id": "media-1"},
    ])
    client = InstagramClient("token-abc", "ig-user-1", transport=transport)

    result = await client.publish_image(image_url="https://cdn.example.com/pic.jpg", caption="hello")

    assert result.kind == "image"
    assert result.container_id == "container-1"
    assert result.published_id == "media-1"
    assert len(transport.calls) == 2

    create, publish = transport.calls
    assert create["method"] == "POST"
    assert create["url"] == "https://graph.facebook.com/v20.0/ig-user-1/media"
    assert create["data"]["image_url"] == "https://cdn.example.com/pic.jpg"
    assert create["data"]["caption"] == "hello"
    assert create["data"]["access_token"] == "token-abc"
    assert "is_carousel_item" not in create["data"]

    assert publish["method"] == "POST"
    assert publish["url"] == "https://graph.facebook.com/v20.0/ig-user-1/media_publish"
    assert publish["data"]["creation_id"] == "container-1"
    assert publish["data"]["access_token"] == "token-abc"


@pytest.mark.asyncio
async def test_publish_carousel_contract():
    transport = FakeTransport([
        {"id": "child-1"},
        {"id": "child-2"},
        {"id": "carousel-1"},
        {"id": "media-99"},
    ])
    client = InstagramClient("token-abc", "ig-user-1", transport=transport)

    result = await client.publish_carousel(
        image_urls=["https://cdn.example.com/1.jpg", "https://cdn.example.com/2.jpg"],
        caption="album",
    )

    assert result.kind == "carousel"
    assert result.container_id == "carousel-1"
    assert result.published_id == "media-99"
    assert [c["data"].get("is_carousel_item") for c in transport.calls[:2]] == ["true", "true"]
    assert [c["data"]["image_url"] for c in transport.calls[:2]] == [
        "https://cdn.example.com/1.jpg",
        "https://cdn.example.com/2.jpg",
    ]
    # parent container
    parent = transport.calls[2]
    assert parent["data"]["media_type"] == "CAROUSEL"
    assert parent["data"]["children"] == "child-1,child-2"
    assert parent["data"]["caption"] == "album"
    # publish
    assert transport.calls[3]["data"]["creation_id"] == "carousel-1"


@pytest.mark.asyncio
async def test_reel_container_creation_polling_and_publish():
    transport = FakeTransport([
        {"id": "reel-container-1"},
        {"id": "reel-media-1"},
    ])
    client = InstagramClient("token-abc", "ig-user-1", transport=transport)

    polled = {}

    async def poll(c, container_id):
        polled["container_id"] = container_id
        polled["client"] = c
        # simulate status endpoint result
        return {"status_code": "FINISHED", "id": container_id}

    result = await client.publish_reel(
        video_url="https://cdn.example.com/reel.mp4",
        caption="my reel",
        share_to_feed=True,
        poll=poll,
    )

    assert result.kind == "reel"
    assert result.container_id == "reel-container-1"
    assert result.published_id == "reel-media-1"
    assert polled["container_id"] == "reel-container-1"
    assert polled["client"] is client

    create = transport.calls[0]
    assert create["url"] == "https://graph.facebook.com/v20.0/ig-user-1/media"
    assert create["data"]["media_type"] == "REELS"
    assert create["data"]["video_url"] == "https://cdn.example.com/reel.mp4"
    assert create["data"]["caption"] == "my reel"
    assert create["data"]["share_to_feed"] == "true"
    assert create["data"]["access_token"] == "token-abc"

    publish = transport.calls[1]
    assert publish["data"]["creation_id"] == "reel-container-1"


@pytest.mark.asyncio
async def test_reel_poll_error_surfaces():
    transport = FakeTransport([{"id": "reel-container-1"}])
    client = InstagramClient("token-abc", "ig-user-1", transport=transport)

    async def poll(_c, _id):
        return {"status_code": "ERROR", "status": "Video format invalid"}

    with pytest.raises(InstagramAPIError) as ei:
        await client.publish_reel(video_url="https://cdn.example.com/bad.mp4", poll=poll)
    assert "not ready" in str(ei.value)
    assert ei.value.payload["status_code"] == "ERROR"
    # publish must not have been attempted
    assert len(transport.calls) == 1


@pytest.mark.asyncio
async def test_graph_api_error_payload_raises():
    transport = FakeTransport([
        ({"error": {"message": "Invalid OAuth access token.", "code": 190}}, 400),
    ])
    client = InstagramClient("bad-token", "ig-user-1", transport=transport)

    with pytest.raises(InstagramAPIError) as ei:
        await client.create_image_container(image_url="https://cdn.example.com/pic.jpg")
    assert "Invalid OAuth access token" in str(ei.value)
    assert "190" in str(ei.value)
    assert ei.value.status == 400


@pytest.mark.asyncio
async def test_missing_container_id_raises():
    transport = FakeTransport([{"not_id": "oops"}])
    client = InstagramClient("token-abc", "ig-user-1", transport=transport)
    with pytest.raises(InstagramAPIError):
        await client.create_image_container(image_url="https://cdn.example.com/pic.jpg")


def test_requires_credentials():
    transport = FakeTransport([])
    with pytest.raises(ValueError):
        InstagramClient("", "ig-user-1", transport=transport)
    with pytest.raises(ValueError):
        InstagramClient("token", "", transport=transport)


@pytest.mark.asyncio
async def test_facebook_adapter_scaffold_contract():
    transport = FakeTransport([{"id": "fb-post-1"}])
    client = FacebookPageClient("fb-token", "page-1", transport=transport)
    out = await client.publish_photo(image_url="https://cdn.example.com/p.jpg", caption="hi")
    assert out["id"] == "fb-post-1"
    call = transport.calls[0]
    assert call["url"] == "https://graph.facebook.com/v20.0/page-1/photos"
    assert call["data"]["url"] == "https://cdn.example.com/p.jpg"
    assert call["data"]["access_token"] == "fb-token"


@pytest.mark.asyncio
async def test_threads_adapter_scaffold_contract():
    transport = FakeTransport([{"id": "th-container-1"}, {"id": "th-media-1"}])
    client = ThreadsClient("th-token", "threads-user-1", transport=transport)
    container = await client.create_text_container(text="hello threads")
    published = await client.publish_container(container)
    assert container == "th-container-1"
    assert published == "th-media-1"
    assert transport.calls[0]["url"] == "https://graph.threads.net/v1.0/threads-user-1/threads"
    assert transport.calls[0]["data"]["text"] == "hello threads"
    assert transport.calls[1]["data"]["creation_id"] == "th-container-1"
