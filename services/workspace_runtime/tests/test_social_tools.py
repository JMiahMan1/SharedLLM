import os

import pytest
from fastapi.testclient import TestClient

from services.workspace_runtime.social_tools import (
    SocialToolError,
    build_preview_payload,
    compose_reel,
    make_text_card,
    run_studio_tool,
    verify_devotional,
)


def test_make_text_card_creates_readable_svg(tmp_path):
    out = tmp_path / "card.svg"
    res = make_text_card(text="Be kind\nLove one another", out_path=str(out), width=1080, height=1080)
    assert res["kind"] == "text_card"
    text = out.read_text(encoding="utf-8")
    assert "<svg" in text
    assert "Be kind" in text
    assert "Love one another" in text
    # Readable large type for 100%/130% zoom.
    assert 'font-size="56"' in text


def test_verify_devotional_requires_bible_reference_and_verification():
    with pytest.raises(SocialToolError):
        verify_devotional(text="Trust God.", scripture_reference="", bible_lookup=lambda r: {"ok": True, "text": "x"})

    def ok_lookup(ref):
        assert ref == "John 3:16"
        return {"ok": True, "text": "For God so loved the world..."}

    res = verify_devotional(text="A short devotional.", scripture_reference="John 3:16", bible_lookup=ok_lookup)
    assert res["verified"] is True
    assert res["scripture_reference"] == "John 3:16"
    assert "loved the world" in res["scripture_text"]


def test_verify_devotional_rejects_unverified_reference():
    with pytest.raises(SocialToolError):
        verify_devotional(text="A short devotional.", scripture_reference="Nope 1:1", bible_lookup=lambda r: {"ok": False})


def test_run_studio_tool_uses_local_studio_command(monkeypatch):
    calls = {}

    class Proc:
        returncode = 0
        stdout = "out.png"
        stderr = ""

    def runner(cmd, cwd=None):
        calls["cmd"] = cmd
        calls["cwd"] = cwd
        return Proc()

    res = run_studio_tool(studio_script="/app/curator/curator-studio.sh", args=["picture", "A sunrise"], runner=runner, cwd="/tmp/work")
    assert res["ok"] is True
    assert calls["cmd"][:3] == ["bash", "/app/curator/curator-studio.sh", "picture"]
    assert calls["cmd"][3] == "A sunrise"


def test_compose_reel_builds_ffmpeg_command(tmp_path):
    calls = {}

    class Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    def runner(cmd):
        calls["cmd"] = cmd
        return Proc()

    out = tmp_path / "reel.mp4"
    res = compose_reel(image_or_video="card.svg", audio_path="voice.mp3", out_path=str(out), runner=runner)
    assert res["kind"] == "reel"
    cmd = calls["cmd"]
    assert cmd[0] == "ffmpeg"
    assert "card.svg" in cmd
    assert "voice.mp3" in cmd
    assert str(out) == cmd[-1]


def test_compose_reel_failure_surfaces():
    class Proc:
        returncode = 1
        stdout = ""
        stderr = "bad"

    with pytest.raises(SocialToolError):
        compose_reel(image_or_video="card.svg", audio_path=None, out_path="out.mp4", runner=lambda cmd: Proc())


def test_preview_confirm_gate_endpoint_no_publish_without_confirm(monkeypatch):
    monkeypatch.setenv("SOCIAL_PUBLISH_GATE_SECRET", "test-secret")
    # reset cached gate
    from services.workspace_runtime import social_router
    if hasattr(social_router._gate, "_instance"):
        delattr(social_router._gate, "_instance")

    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(social_router.router)
    client = TestClient(app)
    preview = client.post("/social/preview", json={
        "actor": "alex",
        "platform": "instagram",
        "kind": "image",
        "caption": "hello",
        "asset_path": "/workspace/card.svg",
    })
    assert preview.status_code == 200
    body = preview.json()
    assert body["status"] == "preview"
    assert body["confirmation_required"] == "PUBLISH"

    # wrong confirmation => no publish
    bad = client.post("/social/confirm", json={
        "actor": "alex",
        "preview_id": body["preview_id"],
        "confirm_token": body["confirm_token"],
        "confirmation": "yes",
    })
    assert bad.status_code == 400
    assert "explicit confirmation" in bad.json()["detail"].lower() or "PUBLISH" in bad.json()["detail"]

    # explicit confirm publishes (dryrun publisher, no live network)
    ok = client.post("/social/confirm", json={
        "actor": "alex",
        "preview_id": body["preview_id"],
        "confirm_token": body["confirm_token"],
        "confirmation": "PUBLISH",
    })
    assert ok.status_code == 200
    out = ok.json()
    assert out["status"] == "published"
    assert out["preview_id"] == body["preview_id"]
    assert out["published_id"].startswith("dryrun-")
