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


def _trainer_row(settings, installed=None):
    model_settings.reset_state()
    rows = model_settings.check_model_settings(settings, installed)
    return {row["key"]: row for row in rows}


def test_trainer_empty_falls_back_to_coding_model():
    by_key = _trainer_row(
        {"trainer_model": "", "coding_model": "coder:q4", "assistant_model": "assistant:q4"},
        {"coder:q4", "assistant:q4"},
    )
    row = by_key["trainer_model"]
    assert row["status"] == "ok", row
    assert row["effective_model"] == "coder:q4"
    assert row["value"] == ""


def test_trainer_empty_falls_back_to_assistant_when_coding_is_empty():
    by_key = _trainer_row(
        {"trainer_model": "", "coding_model": "", "assistant_model": "assistant:q4"},
        {"assistant:q4"},
    )
    row = by_key["trainer_model"]
    assert row["status"] == "ok", row
    assert row["effective_model"] == "assistant:q4"


def test_trainer_all_empty_is_empty_with_no_fallback():
    by_key = _trainer_row(
        {"trainer_model": "", "coding_model": "", "assistant_model": ""},
        set(),
    )
    row = by_key["trainer_model"]
    assert row["status"] == "empty", row
    assert row["effective_model"] == ""


def test_trainer_set_uses_its_own_model():
    by_key = _trainer_row(
        {"trainer_model": "trainer:q4", "coding_model": "coder:q4", "assistant_model": "assistant:q4"},
        {"trainer:q4", "coder:q4", "assistant:q4"},
    )
    row = by_key["trainer_model"]
    assert row["status"] == "ok", row
    assert row["effective_model"] == "trainer:q4"


def test_trainer_names_uninstalled_model_is_not_installed():
    by_key = _trainer_row(
        {"trainer_model": "gone:q4", "coding_model": "coder:q4"},
        {"coder:q4"},
    )
    row = by_key["trainer_model"]
    assert row["status"] == "not_installed", row
    assert row["effective_model"] == "gone:q4"


def test_trainer_empty_whose_fallback_is_not_installed_is_not_installed():
    by_key = _trainer_row(
        {"trainer_model": "", "coding_model": "coder:q4", "assistant_model": "assistant:q4"},
        {"assistant:q4"},
    )
    row = by_key["trainer_model"]
    assert row["status"] == "not_installed", row
    assert row["effective_model"] == "coder:q4"


def test_trainer_empty_without_a_reachable_server_is_ok_not_not_installed():
    # The server could not be checked: don't invent a failure for a documented fallback.
    by_key = _trainer_row(
        {"trainer_model": "", "coding_model": "coder:q4", "assistant_model": "assistant:q4"},
        None,
    )
    row = by_key["trainer_model"]
    assert row["status"] == "ok", row
    assert row["effective_model"] == "coder:q4"


def test_other_text_settings_keep_their_empty_status():
    by_key = _trainer_row(
        {
            "trainer_model": "",
            "coding_model": "coder:q4",
            "assistant_model": "assistant:q4",
            "librarian_model": "",
            "telemetry_model": "",
        },
        {"coder:q4", "assistant:q4"},
    )
    # The documented trainer fallback is fine...
    assert by_key["trainer_model"]["status"] == "ok"
    # ...but every other empty text setting is still empty.
    assert by_key["librarian_model"]["status"] == "empty"
    assert by_key["librarian_model"]["effective_model"] == "assistant:q4"
    assert by_key["telemetry_model"]["status"] == "empty"
