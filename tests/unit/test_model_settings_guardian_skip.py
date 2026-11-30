"""Guardian never invents a vision model when no vision setting is configured."""
import logging

import pytest

from services.telemetry import guardian


@pytest.fixture
def no_vision_settings(monkeypatch):
    async def settings(_session):
        return {
            "llm_local_url": "http://model-host:11434",
            "vision_ocr_model": "",
            "guardian_monitor_model": "",
        }

    monkeypatch.setattr(guardian, "_model_settings", settings)

    async def forbidden(*args, **kwargs):
        raise AssertionError("a vision check must not call the model server")

    monkeypatch.setattr(guardian.llm, "local_chat_content", forbidden)


@pytest.mark.asyncio
async def test_media_scan_skips_without_a_model(no_vision_settings, caplog):
    with caplog.at_level(logging.INFO, logger="telemetry.guardian"):
        result = await guardian.scan_media_item(
            None, {"username": "child", "monitoring": "on"}, "image", "photo.jpg", "AAAA"
        )
    assert result is None
    assert "vision_ocr_model is not set" in caplog.text


@pytest.mark.asyncio
async def test_second_check_returns_the_reason(no_vision_settings):
    result = await guardian.verify_media_frame(None, "affectionate", "AAAA")
    assert result["confirmed"] is False
    assert "vision_ocr_model is not set" in result["reason"]
    assert result["model"] == ""
