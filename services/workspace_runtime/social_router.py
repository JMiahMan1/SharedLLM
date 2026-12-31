"""Social workspace mode endpoints (preview + confirm publish gate).

This provides a real backend surface for the social workspace mode: create a
preview (no publish) and explicitly confirm publish (calls injected publisher).
Hermetic tests use the in-memory gate and a fake publisher; no live external
network calls.
"""
from __future__ import annotations

import os
import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from services.common.social.publish_gate import CONFIRM_WORD, PublishGateError, SocialPublishGate
from services.workspace_runtime.social_tools import SocialToolError, build_preview_payload, make_text_card

router = APIRouter(prefix="/social", tags=["social"])

# Module-level singleton with lock for thread-safe access
_gate_instance: SocialPublishGate | None = None
_gate_lock = threading.Lock()


def _gate() -> SocialPublishGate:
    # Secret must come from environment/config; fail fast if missing in real use.
    # Tests set SOCIAL_PUBLISH_GATE_SECRET explicitly.
    secret = (os.getenv("SOCIAL_PUBLISH_GATE_SECRET") or "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="SOCIAL_PUBLISH_GATE_SECRET is not configured")
    with _gate_lock:
        gate = _gate_instance
        if gate is None or getattr(gate, "secret", None) != secret:
            gate = SocialPublishGate(secret=secret)
            globals()["_gate_instance"] = gate
        return gate


class PreviewRequest(BaseModel):
    actor: str = Field(min_length=1)
    platform: str = Field(default="instagram")
    kind: str = Field(default="image")
    caption: str = ""
    asset_path: str = ""
    devotional: dict[str, Any] | None = None


class ConfirmRequest(BaseModel):
    actor: str = Field(min_length=1)
    preview_id: str = Field(min_length=1)
    confirm_token: str = Field(min_length=1)
    confirmation: str = ""


class CardRequest(BaseModel):
    text: str
    out_path: str
    width: int = 1080
    height: int = 1080
    bg: str = "#1f4d3a"
    fg: str = "#f7f3e8"


@router.post("/preview")
def create_preview(req: PreviewRequest):
    try:
        payload = build_preview_payload(kind=req.kind, caption=req.caption, asset_path=req.asset_path, devotional=req.devotional)
        rec = _gate().create_preview(actor=req.actor, platform=req.platform, payload=payload)
    except (PublishGateError, SocialToolError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "status": "preview",
        "preview_id": rec.preview_id,
        "confirm_token": rec.confirm_token,
        "payload_hash": rec.payload_hash,
        "expires_at": rec.expires_at,
        "platform": rec.platform,
        "payload": rec.payload,
        "confirmation_required": CONFIRM_WORD,
    }


@router.post("/confirm")
async def confirm_preview(req: ConfirmRequest):
    # Publisher is intentionally not wired to live external networks here.
    # Real publishing is performed by a caller-supplied integration worker; this
    # endpoint enforces the explicit confirmation gate and records the decision.
    async def publisher(rec):
        return {"published_id": f"dryrun-{rec.preview_id}", "mode": "dryrun", "platform": rec.platform}

    try:
        out = await _gate().confirm_publish(
            preview_id=req.preview_id,
            confirm_token=req.confirm_token,
            confirmation=req.confirmation,
            actor=req.actor,
            publisher=publisher,
        )
    except PublishGateError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return out


@router.post("/tools/text-card")
def create_text_card(req: CardRequest):
    try:
        return make_text_card(text=req.text, out_path=req.out_path, width=req.width, height=req.height, bg=req.bg, fg=req.fg)
    except SocialToolError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
