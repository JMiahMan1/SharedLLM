"""Model seed rows are unconfigured; .env fills them, not service code."""
from pathlib import Path

from services.identity.models import DEFAULT_GLOBAL_SETTINGS

ROOT = Path(__file__).resolve().parents[2]


def test_family_drawing_and_local_models_seed_empty():
    defaults = {row["key"]: row["value"] for row in DEFAULT_GLOBAL_SETTINGS}
    for key in (
        "family_drawing_edit_model", "embedding_model", "rerank_model",
        "stt_model", "vision_ocr_model", "image_edit_model",
    ):
        assert key in defaults, f"{key} is not seeded"
        assert defaults[key] == "", f"{key} must be seeded from .env, not code"


def test_no_image_edit_model_literal_in_the_seed_source():
    source = (ROOT / "services" / "identity" / "models.py").read_text(encoding="utf-8")
    assert "qwen-image-edit-2511" not in source
