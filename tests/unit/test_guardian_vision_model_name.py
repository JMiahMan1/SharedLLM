"""Guardian sends the proxy's advertised vision model name and a queue budget.

Regression for the December 2026 ``qwen2.5-vl:7b`` outage: the safe-settings
name arrives with double dashes (``qwen2.5-vl--7b``) while the proxy only
advertises the colon form (``qwen2.5-vl:7b``), so every media scan was skipped
without a request; and the queued scans carried no queue budget, so a busy GPU
box parked them until the client's whole 150 s timeout while the photo backlog
waited on one semaphore.
"""

import pytest

from services.telemetry import guardian

INSTALLED = {"qwen2.5-vl:7b", "Qwen4-35B-A3B-UD-Q4_K_XL--latest"}


@pytest.fixture
def vision_settings(monkeypatch):
    async def settings(_session):
        return {
            "llm_local_url": "http://model-host:11434",
            "vision_ocr_model": "qwen2.5-vl--7b",
            "guardian_monitor_model": "",
        }

    monkeypatch.setattr(guardian, "_model_settings", settings)

    async def installed(_session, _url):
        return INSTALLED

    monkeypatch.setattr(guardian._model_cfg, "fetch_installed_models", installed)


@pytest.fixture
def captured_calls(monkeypatch):
    calls: list[dict] = []

    async def local_chat_content(_session, url, payload, timeout_s, what="the model", **kwargs):
        calls.append({"url": url, "payload": payload, "timeout_s": timeout_s, **kwargs})
        return '{"concern": false}'

    monkeypatch.setattr(guardian.llm, "local_chat_content", local_chat_content)
    return calls


@pytest.mark.asyncio
async def test_vision_choice_translates_double_dash_to_colon(vision_settings):
    model, url, reason = await guardian._vision_choice(None, await guardian._model_settings(None))
    assert reason == ""
    assert model == "qwen2.5-vl:7b"
    assert url == "http://model-host:11434"


@pytest.mark.asyncio
async def test_vision_choice_keeps_a_colon_name(vision_settings, monkeypatch):
    async def settings(_session):
        return {
            "llm_local_url": "http://model-host:11434",
            "vision_ocr_model": "qwen2.5-vl:7b",
            "guardian_monitor_model": "",
        }

    monkeypatch.setattr(guardian, "_model_settings", settings)
    model, _url, reason = await guardian._vision_choice(None, await guardian._model_settings(None))
    assert reason == ""
    assert model == "qwen2.5-vl:7b"


@pytest.mark.asyncio
async def test_media_scan_sends_translated_model_and_queue_budget(vision_settings, captured_calls):
    result = await guardian.scan_media_item(None, {"username": "child", "monitoring": "on"}, "image", "photo.jpg", "AAAA")
    assert result is None  # clean picture, not a skipped check
    assert len(captured_calls) == 1
    call = captured_calls[0]
    assert call["url"] == "http://model-host:11434/v1/chat/completions"
    assert call["payload"]["model"] == "qwen2.5-vl:7b"
    assert call["background"] is True
    assert call["queue_timeout"] == guardian.MEDIA_QUEUE_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_second_check_sends_queue_budget(vision_settings, captured_calls):
    result = await guardian.verify_media_frame(None, "affectionate", "AAAA")
    assert result["confirmed"] is False  # '{"concern": false}' is not a check verdict
    assert result["model"] == "qwen2.5-vl:7b"
    assert captured_calls[0]["payload"]["model"] == "qwen2.5-vl:7b"
    assert captured_calls[0]["queue_timeout"] == guardian.MEDIA_QUEUE_TIMEOUT_SECONDS
