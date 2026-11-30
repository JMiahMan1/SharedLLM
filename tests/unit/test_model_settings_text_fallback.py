"""An uninstalled text model falls back to assistant_model, visibly."""
import logging

from services.common import model_settings


def test_uninstalled_text_model_warns_once_and_uses_assistant(caplog):
    model_settings.reset_state()
    settings = {"assistant_model": "assistant:q4", "coding_model": "gone:q4"}
    installed = {"assistant:q4"}

    with caplog.at_level(logging.WARNING):
        first = model_settings.resolve_text_model(settings, "coding_model", installed)
        second = model_settings.resolve_text_model(settings, "coding_model", installed)

    assert first == second == "assistant:q4"
    assert "coding_model names uninstalled model 'gone:q4'" in caplog.text
    assert len([r for r in caplog.records if "coding_model names uninstalled" in r.message]) == 1


def test_vision_error_names_the_setting_and_model():
    error = model_settings.check_setting_model(
        "vision_ocr_model", "router-vision:7b", {"assistant:q4"}
    )
    assert error and "vision_ocr_model" in error and "router-vision:7b" in error
