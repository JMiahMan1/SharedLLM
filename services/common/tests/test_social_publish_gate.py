"""Explicit preview + confirm publish gate tests.

Verifies the gate's core safety property: nothing is published without an
explicit confirmation and a valid preview token. No live network calls.
"""
import pytest

from services.common.social.publish_gate import (
    CONFIRM_WORD,
    PublishGateError,
    SocialPublishGate,
)


def _gate(now=1000.0):
    return SocialPublishGate(secret="test-secret", now=lambda: now)


@pytest.mark.asyncio
async def test_preview_does_not_publish():
    gate = _gate()
    called = {"count": 0}

    async def publisher(_rec):
        called["count"] += 1
        return {"id": "x"}

    preview = gate.create_preview(actor="alex", platform="instagram", payload={
        "kind": "image",
        "image_url": "https://cdn.example.com/p.jpg",
        "caption": "hello",
    })

    assert preview.status == "preview"
    assert preview.confirm_token
    assert preview.preview_id
    assert preview.platform == "instagram"
    assert preview.payload_hash
    assert called["count"] == 0  # preview alone never publishes


@pytest.mark.asyncio
async def test_confirm_publishes_only_with_explicit_confirmation():
    gate = _gate()
    calls = []

    async def publisher(rec):
        calls.append(rec.payload)
        return {"published_id": "media-123"}

    preview = gate.create_preview(actor="alex", platform="instagram", payload={
        "kind": "image", "image_url": "https://cdn.example.com/p.jpg", "caption": "hi",
    })

    # Wrong confirmation word is rejected and does NOT publish.
    with pytest.raises(PublishGateError):
        await gate.confirm_publish(
            preview_id=preview.preview_id,
            confirm_token=preview.confirm_token,
            confirmation="yes",
            actor="alex",
            publisher=publisher,
        )
    assert calls == []
    assert gate.get_preview(preview.preview_id).status == "preview"

    # Correct explicit confirmation publishes exactly once.
    out = await gate.confirm_publish(
        preview_id=preview.preview_id,
        confirm_token=preview.confirm_token,
        confirmation=CONFIRM_WORD,
        actor="alex",
        publisher=publisher,
    )
    assert out["status"] == "published"
    assert out["published_id"] == "media-123"
    assert len(calls) == 1
    assert gate.get_preview(preview.preview_id).status == "published"


@pytest.mark.asyncio
async def test_confirm_rejects_wrong_token():
    gate = _gate()

    async def publisher(_rec):
        raise AssertionError("publisher must not be called on bad token")

    preview = gate.create_preview(actor="alex", platform="instagram", payload={"kind": "image", "image_url": "u", "caption": "c"})
    with pytest.raises(PublishGateError):
        await gate.confirm_publish(
            preview_id=preview.preview_id,
            confirm_token="bad-token",
            confirmation=CONFIRM_WORD,
            actor="alex",
            publisher=publisher,
        )
    assert gate.get_preview(preview.preview_id).status == "preview"


@pytest.mark.asyncio
async def test_confirm_rejects_wrong_actor():
    gate = _gate()

    async def publisher(_rec):
        raise AssertionError("publisher must not be called for wrong actor")

    preview = gate.create_preview(actor="alex", platform="instagram", payload={"kind": "image", "image_url": "u", "caption": "c"})
    with pytest.raises(PublishGateError):
        await gate.confirm_publish(
            preview_id=preview.preview_id,
            confirm_token=preview.confirm_token,
            confirmation=CONFIRM_WORD,
            actor="mallory",
            publisher=publisher,
        )


@pytest.mark.asyncio
async def test_preview_expires():
    gate = _gate(now=1000.0)

    async def publisher(_rec):
        raise AssertionError("publisher must not be called for expired preview")

    preview = gate.create_preview(actor="alex", platform="instagram", payload={"kind": "image", "image_url": "u", "caption": "c"})
    # advance time past TTL
    gate.now = lambda: 1000.0 + 16 * 60
    with pytest.raises(PublishGateError):
        await gate.confirm_publish(
            preview_id=preview.preview_id,
            confirm_token=preview.confirm_token,
            confirmation=CONFIRM_WORD,
            actor="alex",
            publisher=publisher,
        )
    assert gate.get_preview(preview.preview_id).status == "expired"


@pytest.mark.asyncio
async def test_cannot_publish_twice():
    gate = _gate()

    async def publisher(_rec):
        return {"published_id": "media-123"}

    preview = gate.create_preview(actor="alex", platform="instagram", payload={"kind": "image", "image_url": "u", "caption": "c"})
    await gate.confirm_publish(preview_id=preview.preview_id, confirm_token=preview.confirm_token, confirmation=CONFIRM_WORD, actor="alex", publisher=publisher)
    with pytest.raises(PublishGateError):
        await gate.confirm_publish(preview_id=preview.preview_id, confirm_token=preview.confirm_token, confirmation=CONFIRM_WORD, actor="alex", publisher=publisher)
