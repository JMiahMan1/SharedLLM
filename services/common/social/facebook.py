"""Facebook Page publishing adapter scaffold.

Adapter-ready (not fully wired end-to-end in this change): mirrors the
Instagram client contract (transport-injected, explicit errors) so the same
preview/confirm publish gate can target a Facebook Page.
"""
from __future__ import annotations

from typing import Any

from .instagram import GraphTransport, InstagramAPIError

GRAPH_API_BASE = "https://graph.facebook.com/v20.0"


class FacebookPageClient:
    def __init__(self, access_token: str, page_id: str, *, transport: GraphTransport, base_url: str = GRAPH_API_BASE):
        if not access_token or not str(access_token).strip():
            raise ValueError("facebook access_token is required")
        if not page_id or not str(page_id).strip():
            raise ValueError("facebook page_id is required")
        self.access_token = str(access_token).strip()
        self.page_id = str(page_id).strip()
        self.transport = transport
        self.base_url = base_url.rstrip("/")

    async def _json(self, resp) -> dict[str, Any]:
        data = await resp.json()
        if not isinstance(data, dict):
            raise InstagramAPIError("Graph API returned a non-object JSON payload", status=getattr(resp, "status", None), payload=data)
        status = getattr(resp, "status", 200)
        if status >= 400 or "error" in data:
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            msg = err.get("message") or f"Graph API error (HTTP {status})"
            raise InstagramAPIError(msg, status=status, payload=data)
        return data

    async def publish_text(self, *, message: str) -> dict[str, Any]:
        if not message:
            raise ValueError("message is required")
        resp = await self.transport.post(
            f"{self.base_url}/{self.page_id}/feed",
            data={"message": message, "access_token": self.access_token},
        )
        return await self._json(resp)

    async def publish_photo(self, *, image_url: str, caption: str = "") -> dict[str, Any]:
        if not image_url:
            raise ValueError("image_url is required")
        resp = await self.transport.post(
            f"{self.base_url}/{self.page_id}/photos",
            data={"url": image_url, "caption": caption, "access_token": self.access_token},
        )
        return await self._json(resp)
