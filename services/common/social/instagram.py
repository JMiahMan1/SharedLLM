"""Instagram Graph API client/wrapper (hermetic, testable).

Covers the publishing primitives the social workspace needs:
- single image container -> publish
- carousel container (children + parent) -> publish
- Reel (video) container -> poll status -> publish
- explicit error handling (Graph API error payloads / HTTP errors)

The client is transport-injected so unit/contract tests run without any live
network. Production callers pass an aiohttp ClientSession (or any object with
`post`/`get` returning an async response with `.json()` / `.status`).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

GRAPH_API_BASE = "https://graph.facebook.com/v20.0"


class GraphTransport(Protocol):
    async def post(self, url: str, *, data: Any = None, json: Any = None, params: Any = None, timeout: Any = None): ...
    async def get(self, url: str, *, params: Any = None, timeout: Any = None): ...


class GraphAPIError(RuntimeError):
    """Base class for Graph API errors from any platform."""

    def __init__(self, message: str, *, status: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.payload = payload


class InstagramAPIError(GraphAPIError):
    """Raised when the Graph API returns an error or an unexpected response."""
    pass


@dataclass
class PublishResult:
    container_id: str
    published_id: str
    kind: str


class InstagramClient:
    def __init__(self, access_token: str, ig_user_id: str, *, transport: GraphTransport, base_url: str = GRAPH_API_BASE):
        if not access_token or not str(access_token).strip():
            raise ValueError("instagram access_token is required")
        if not ig_user_id or not str(ig_user_id).strip():
            raise ValueError("instagram ig_user_id is required")
        self.access_token = str(access_token).strip()
        self.ig_user_id = str(ig_user_id).strip()
        self.transport = transport
        self.base_url = base_url.rstrip("/")

    def _url(self, path: str) -> str:
        path = path.lstrip("/")
        return f"{self.base_url}/{path}"

    async def _json(self, resp) -> dict[str, Any]:
        data = await resp.json()
        if not isinstance(data, dict):
            raise InstagramAPIError("Graph API returned a non-object JSON payload", status=getattr(resp, "status", None), payload=data)
        return data

    async def _request_json(self, method: str, path: str, *, data: dict | None = None, params: dict | None = None) -> dict[str, Any]:
        fn = getattr(self.transport, method)
        kwargs: dict[str, Any] = {}
        if data is not None:
            kwargs["data"] = data
        if params is not None:
            kwargs["params"] = params
        resp = await fn(self._url(path), **kwargs)
        payload = await self._json(resp)
        status = getattr(resp, "status", 200)
        # Graph API surfaces errors either via HTTP status or an "error" object.
        if status >= 400 or "error" in payload:
            err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            msg = err.get("message") or f"Graph API error (HTTP {status})"
            code = err.get("code")
            if code is not None:
                msg = f"{msg} (code {code})"
            raise InstagramAPIError(msg, status=status, payload=payload)
        return payload

    async def create_image_container(self, *, image_url: str, caption: str = "") -> str:
        if not image_url:
            raise ValueError("image_url is required")
        payload = await self._request_json("post", f"{self.ig_user_id}/media", data={
            "image_url": image_url,
            "caption": caption,
            "access_token": self.access_token,
        })
        container_id = payload.get("id")
        if not container_id:
            raise InstagramAPIError("Graph API did not return a container id", payload=payload)
        return str(container_id)

    async def create_carousel_item_container(self, *, image_url: str) -> str:
        if not image_url:
            raise ValueError("image_url is required")
        payload = await self._request_json("post", f"{self.ig_user_id}/media", data={
            "image_url": image_url,
            "is_carousel_item": "true",
            "access_token": self.access_token,
        })
        container_id = payload.get("id")
        if not container_id:
            raise InstagramAPIError("Graph API did not return a carousel item container id", payload=payload)
        return str(container_id)

    async def create_carousel_container(self, *, children: list[str], caption: str = "") -> str:
        if not children:
            raise ValueError("carousel requires at least one child container id")
        payload = await self._request_json("post", f"{self.ig_user_id}/media", data={
            "media_type": "CAROUSEL",
            "children": ",".join(children),
            "caption": caption,
            "access_token": self.access_token,
        })
        container_id = payload.get("id")
        if not container_id:
            raise InstagramAPIError("Graph API did not return a carousel container id", payload=payload)
        return str(container_id)

    async def create_reel_container(self, *, video_url: str, caption: str = "", share_to_feed: bool = True) -> str:
        if not video_url:
            raise ValueError("video_url is required")
        payload = await self._request_json("post", f"{self.ig_user_id}/media", data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true" if share_to_feed else "false",
            "access_token": self.access_token,
        })
        container_id = payload.get("id")
        if not container_id:
            raise InstagramAPIError("Graph API did not return a reel container id", payload=payload)
        return str(container_id)

    async def get_container_status(self, container_id: str) -> dict[str, Any]:
        if not container_id:
            raise ValueError("container_id is required")
        return await self._request_json("get", str(container_id), params={
            "fields": "status_code,status",
            "access_token": self.access_token,
        })

    async def publish_container(self, container_id: str) -> str:
        if not container_id:
            raise ValueError("container_id is required")
        payload = await self._request_json("post", f"{self.ig_user_id}/media_publish", data={
            "creation_id": container_id,
            "access_token": self.access_token,
        })
        published_id = payload.get("id")
        if not published_id:
            raise InstagramAPIError("Graph API did not return a published media id", payload=payload)
        return str(published_id)

    async def publish_image(self, *, image_url: str, caption: str = "") -> PublishResult:
        container = await self.create_image_container(image_url=image_url, caption=caption)
        published = await self.publish_container(container)
        return PublishResult(container_id=container, published_id=published, kind="image")

    async def publish_carousel(self, *, image_urls: list[str], caption: str = "") -> PublishResult:
        if not image_urls:
            raise ValueError("carousel requires at least one image_url")
        children = [await self.create_carousel_item_container(image_url=url) for url in image_urls]
        container = await self.create_carousel_container(children=children, caption=caption)
        published = await self.publish_container(container)
        return PublishResult(container_id=container, published_id=published, kind="carousel")

    async def publish_reel(self, *, video_url: str, caption: str = "", share_to_feed: bool = True,
                           poll: Callable[[InstagramClient, str], Awaitable[dict[str, Any]]] | None = None) -> PublishResult:
        """Create a Reel container, optionally poll until ready, then publish.

        `poll` is an async callable (client, container_id) -> status dict. The
        caller controls waiting/backoff so tests remain hermetic.
        """
        container = await self.create_reel_container(video_url=video_url, caption=caption, share_to_feed=share_to_feed)
        if poll is not None:
            status = await poll(self, container)
            code = (status or {}).get("status_code")
            if code and code != "FINISHED":
                raise InstagramAPIError(f"Reel container not ready (status_code={code})", payload=status)
        published = await self.publish_container(container)
        return PublishResult(container_id=container, published_id=published, kind="reel")
