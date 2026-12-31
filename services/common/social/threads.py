"""Threads publishing adapter scaffold.

Adapter-ready: transport-injected client mirroring the Instagram wrapper's
contract, for the Threads Graph API.
"""
from __future__ import annotations

from typing import Any

from .instagram import GraphTransport, InstagramAPIError

THREADS_API_BASE = "https://graph.threads.net/v1.0"


class ThreadsClient:
    def __init__(self, access_token: str, user_id: str, *, transport: GraphTransport, base_url: str = THREADS_API_BASE):
        if not access_token or not str(access_token).strip():
            raise ValueError("threads access_token is required")
        if not user_id or not str(user_id).strip():
            raise ValueError("threads user_id is required")
        self.access_token = str(access_token).strip()
        self.user_id = str(user_id).strip()
        self.transport = transport
        self.base_url = base_url.rstrip("/")

    async def _json(self, resp) -> dict[str, Any]:
        data = await resp.json()
        if not isinstance(data, dict):
            raise InstagramAPIError("Threads API returned a non-object JSON payload", status=getattr(resp, "status", None), payload=data)
        status = getattr(resp, "status", 200)
        if status >= 400 or "error" in data:
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            msg = err.get("message") or f"Threads API error (HTTP {status})"
            raise InstagramAPIError(msg, status=status, payload=data)
        return data

    async def create_text_container(self, *, text: str) -> str:
        if not text:
            raise ValueError("text is required")
        resp = await self.transport.post(
            f"{self.base_url}/{self.user_id}/threads",
            data={"media_type": "TEXT", "text": text, "access_token": self.access_token},
        )
        payload = await self._json(resp)
        container_id = payload.get("id")
        if not container_id:
            raise InstagramAPIError("Threads API did not return a container id", payload=payload)
        return str(container_id)

    async def publish_container(self, container_id: str) -> str:
        if not container_id:
            raise ValueError("container_id is required")
        resp = await self.transport.post(
            f"{self.base_url}/{self.user_id}/threads_publish",
            data={"creation_id": container_id, "access_token": self.access_token},
        )
        payload = await self._json(resp)
        published_id = payload.get("id")
        if not published_id:
            raise InstagramAPIError("Threads API did not return a published id", payload=payload)
        return str(published_id)
