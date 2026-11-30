"""Every model setting gets exactly one status row."""
from services.common import model_settings


def test_check_model_settings_reports_every_kind():
    model_settings.reset_state()
    settings = {
        "assistant_model": "assistant:q4",
        "coding_model": "not-installed:q4",
        "librarian_model": "",
        "vision_ocr_model": "router-vision:7b",
        "embedding_model": "local-embedding",
        "rerank_model": "local-rerank",
        "stt_model": "local-stt",
    }
    installed = {"assistant:q4", "router-vision:7b"}

    rows = model_settings.check_model_settings(settings, installed)
    by_key = {row["key"]: row for row in rows}

    assert set(by_key) == {spec["key"] for spec in model_settings.MODEL_SETTINGS}
    assert len(rows) == len(model_settings.MODEL_SETTINGS)
    assert by_key["assistant_model"]["status"] == "ok"
    assert by_key["coding_model"]["status"] == "not_installed"
    assert by_key["librarian_model"] == {
        "key": "librarian_model", "value": "", "kind": "text",
        "status": "empty", "effective_model": "assistant:q4",
    }
    assert by_key["vision_ocr_model"]["status"] == "ok"
    assert by_key["vision_ocr_model"]["kind"] == "vision"
    for key in ("embedding_model", "rerank_model", "stt_model"):
        assert by_key[key]["kind"] == "local"
        assert by_key[key]["status"] == "ok"
        assert by_key[key]["checked_by"] in {"rag", "execution"}


def test_an_uncheckable_server_does_not_claim_models_are_missing():
    rows = model_settings.check_model_settings({"assistant_model": "assistant:q4"}, None)
    assert rows[1]["status"] == "ok"
    assert model_settings.summary(rows).startswith("13 ok") or "empty" in model_settings.summary(rows)
