"""Explicit preview + confirm publish gate.

No social content is published without an explicit confirmation step. The flow:
1. create_preview(...) -> returns a PREVIEW record (status=preview) with a
   signed confirmation token bound to the payload hash. Nothing is published.
2. confirm_publish(..., confirmation="PUBLISH", token=...) -> verifies the
   token + explicit confirmation, then calls the injected publisher.

This keeps the gate testable and ensures no live external call happens unless
confirm_publish is invoked with a valid preview token and explicit confirmation.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

CONFIRM_WORD = "PUBLISH"
PREVIEW_TTL_SECONDS = 15 * 60


class PublishGateError(ValueError):
    """Raised when the publish gate rejects an action."""


def _payload_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sign(secret: str, message: str) -> str:
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


@dataclass
class PreviewRecord:
    preview_id: str
    actor: str
    platform: str
    payload: dict[str, Any]
    payload_hash: str
    created_at: float
    expires_at: float
    status: str = "preview"  # preview | published | expired
    published_id: str | None = None
    confirm_token: str = ""


class SocialPublishGate:
    def __init__(self, *, secret: str, now: Callable[[], float] | None = None, ttl_seconds: int = PREVIEW_TTL_SECONDS):
        if not secret or not str(secret).strip():
            raise ValueError("publish gate secret is required")
        self.secret = str(secret)
        self.now = now or time.time
        self.ttl_seconds = ttl_seconds
        self._records: dict[str, PreviewRecord] = {}

    def _token(self, rec: PreviewRecord) -> str:
        msg = f"{rec.preview_id}:{rec.payload_hash}:{rec.expires_at:.0f}"
        return _sign(self.secret, msg)

    def create_preview(self, *, actor: str, platform: str, payload: dict[str, Any]) -> PreviewRecord:
        if not actor or not str(actor).strip():
            raise PublishGateError("actor is required")
        if not platform or not str(platform).strip():
            raise PublishGateError("platform is required")
        if not isinstance(payload, dict) or not payload:
            raise PublishGateError("payload is required")
        created = float(self.now())
        rec = PreviewRecord(
            preview_id=secrets.token_urlsafe(18),
            actor=str(actor).strip(),
            platform=str(platform).strip().lower(),
            payload=dict(payload),
            payload_hash=_payload_hash(payload),
            created_at=created,
            expires_at=created + self.ttl_seconds,
            status="preview",
        )
        rec.confirm_token = self._token(rec)
        self._records[rec.preview_id] = rec
        return rec

    def get_preview(self, preview_id: str) -> PreviewRecord:
        rec = self._records.get(preview_id)
        if not rec:
            raise PublishGateError("preview not found")
        if rec.status == "preview" and self.now() > rec.expires_at:
            rec.status = "expired"
        return rec

    async def confirm_publish(
        self,
        *,
        preview_id: str,
        confirm_token: str,
        confirmation: str,
        actor: str,
        publisher: Callable[[PreviewRecord], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        rec = self.get_preview(preview_id)
        if rec.actor != str(actor).strip():
            raise PublishGateError("preview does not belong to this actor")
        if rec.status == "published":
            raise PublishGateError("preview already published")
        if rec.status != "preview":
            raise PublishGateError(f"preview is not publishable (status={rec.status})")
        if confirmation != CONFIRM_WORD:
            raise PublishGateError(f"explicit confirmation required: type {CONFIRM_WORD}")
        expected = self._token(rec)
        if not confirm_token or not hmac.compare_digest(confirm_token, expected):
            raise PublishGateError("invalid confirmation token")
        # Gate passed: only now call the publisher (which may do a live network call).
        result = await publisher(rec)
        rec.status = "published"
        rec.published_id = str((result or {}).get("published_id") or (result or {}).get("id") or "")
        return {
            "status": "published",
            "preview_id": rec.preview_id,
            "platform": rec.platform,
            "payload_hash": rec.payload_hash,
            "published_id": rec.published_id,
            "result": result,
        }
