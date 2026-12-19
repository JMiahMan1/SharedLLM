"""Tests for publish module."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from services.wake_word.publish import (
    PublishConfig,
    PublishResult,
    _verify_upload,
    delete_model,
    list_models,
    publish_model,
)


class TestPublishConfig:
    """Tests for PublishConfig."""

    def test_default_config(self):
        """Test default configuration values."""
        cfg = PublishConfig(
            export_dir="/tmp/export",
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
        )
        assert cfg.model_id == "hey_jarvis_family"
        assert cfg.verify is True
        assert cfg.dry_run is False


class TestPublishModel:
    """Tests for publish_model function."""

    def create_valid_export(self, tmpdir: Path, model_id: str = "hey_jarvis_family") -> Path:
        """Create a valid export directory."""
        export_dir = tmpdir / "export"
        export_dir.mkdir()

        model_path = export_dir / f"{model_id}.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 1000)

        manifest = {
            "type": "micro",
            "wake_word": "Hey Jarvis",
            "model": f"{model_id}.tflite",
            "micro": {
                "probability_cutoff": 0.97,
                "feature_step_size": 10,
                "sliding_window_size": 5,
            },
        }
        manifest_path = export_dir / f"{model_id}.json"
        manifest_path.write_text(json.dumps(manifest))

        return export_dir

    def test_publish_model_dry_run(self, tmp_path: Path):
        """Test publish in dry-run mode."""
        export_dir = self.create_valid_export(tmp_path)

        cfg = PublishConfig(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
            dry_run=True,
        )

        result = publish_model(cfg)

        assert isinstance(result, PublishResult)
        assert result.status == "dry_run"
        assert result.model_id == "hey_jarvis_family"
        assert result.homehub_url == "http://homehub:8123"
        assert "Dry run" in result.upload_response.get("message", "")

    def test_publish_model_missing_export_dir(self, tmp_path: Path):
        """Test publish fails with missing export directory."""
        cfg = PublishConfig(
            export_dir=str(tmp_path / "nonexistent"),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
        )

        result = publish_model(cfg)

        assert result.status == "failed"
        assert "Export directory not found" in result.error

    def test_publish_model_missing_manifest(self, tmp_path: Path):
        """Test publish fails with missing manifest."""
        export_dir = tmp_path / "export"
        export_dir.mkdir()
        model_path = export_dir / "hey_jarvis_family.tflite"
        model_path.write_bytes(b"\x00\x00\x00\x00TFL3" + b"\x00" * 100)

        cfg = PublishConfig(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
        )

        result = publish_model(cfg)

        assert result.status == "failed"
        assert "Manifest not found" in result.error

    def test_publish_model_missing_model(self, tmp_path: Path):
        """Test publish fails with missing model."""
        export_dir = tmp_path / "export"
        export_dir.mkdir()
        manifest_path = export_dir / "hey_jarvis_family.json"
        manifest_path.write_text(json.dumps({"type": "micro"}))

        cfg = PublishConfig(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
        )

        result = publish_model(cfg)

        assert result.status == "failed"
        assert "Model not found" in result.error

    @patch("services.wake_word.publish.httpx.Client")
    def test_publish_model_upload_success(self, mock_client_class, tmp_path: Path):
        """Test successful upload."""
        export_dir = self.create_valid_export(tmp_path)

        # Mock HTTP client
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.headers = {"content-type": "application/json"}
        mock_response.json.return_value = {"status": "success", "model_id": "hey_jarvis_family"}
        mock_client.post.return_value = mock_response

        cfg = PublishConfig(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
            verify=False,  # Skip verification for this test
        )

        result = publish_model(cfg)

        assert result.status == "success"
        assert result.upload_response == {"status": "success", "model_id": "hey_jarvis_family"}
        mock_client.post.assert_called_once()

        # Verify request details
        call_args = mock_client.post.call_args
        assert call_args[0][0] == "http://homehub:8123/hub/wake_models/upload"
        assert call_args[1]["headers"]["X-Internal-Secret"] == "secret123"
        assert "files" in call_args[1]

    @patch("services.wake_word.publish.httpx.Client")
    def test_publish_model_upload_failure(self, mock_client_class, tmp_path: Path):
        """Test upload failure handling."""
        export_dir = self.create_valid_export(tmp_path)

        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.headers = {"content-type": "application/json"}
        mock_response.json.return_value = {"detail": "Model already exists"}
        mock_client.post.return_value = mock_response

        cfg = PublishConfig(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
            verify=False,
        )

        result = publish_model(cfg)

        assert result.status == "failed"
        assert "Model already exists" in result.error

    @patch("services.wake_word.publish.httpx.Client")
    def test_publish_model_network_error(self, mock_client_class, tmp_path: Path):
        """Test network error handling."""
        export_dir = self.create_valid_export(tmp_path)

        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client
        mock_client.post.side_effect = Exception("Connection refused")

        cfg = PublishConfig(
            export_dir=str(export_dir),
            homehub_url="http://homehub:8123",
            internal_secret="secret123",
            verify=False,
        )

        result = publish_model(cfg)

        assert result.status == "failed"
        assert "Connection refused" in result.error


class TestVerifyUpload:
    """Tests for _verify_upload function."""

    @patch("services.wake_word.publish.httpx.Client")
    def test_verify_upload_success(self, mock_client_class):
        """Test successful verification."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        # List models response
        list_response = MagicMock()
        list_response.status_code = 200
        list_response.json.return_value = {
            "models": [
                {"id": "hey_jarvis", "label": "Official"},
                {"id": "hey_jarvis_family", "label": "Household"},
            ]
        }

        # Satellite URL response
        sat_response = MagicMock()
        sat_response.status_code = 200
        sat_response.json.return_value = {
            "url": "http://192.168.1.10:8123/api/wake_models/token/hey_jarvis_family.json"
        }

        # Manifest fetch response
        manifest_response = MagicMock()
        manifest_response.status_code = 200
        manifest_response.json.return_value = {
            "model": "hey_jarvis_family.tflite",
            "micro": {"probability_cutoff": 0.97},
        }

        mock_client.get.side_effect = [list_response, sat_response, manifest_response]

        result = _verify_upload("http://homehub:8123", "secret123", "hey_jarvis_family")

        assert result["verified"] is True
        assert result["model"]["id"] == "hey_jarvis_family"
        assert result["model"]["label"] == "Household"

    @patch("services.wake_word.publish.httpx.Client")
    def test_verify_upload_model_not_found(self, mock_client_class):
        """Test verification fails when model not in list."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        list_response = MagicMock()
        list_response.status_code = 200
        list_response.json.return_value = {"models": [{"id": "hey_jarvis", "label": "Official"}]}

        mock_client.get.return_value = list_response

        result = _verify_upload("http://homehub:8123", "secret123", "hey_jarvis_family")

        assert result["verified"] is False
        assert "not found in list" in result["error"]

    @patch("services.wake_word.publish.httpx.Client")
    def test_verify_upload_wrong_label(self, mock_client_class):
        """Test verification fails when model has wrong label."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        list_response = MagicMock()
        list_response.status_code = 200
        list_response.json.return_value = {"models": [{"id": "hey_jarvis_family", "label": "Official"}]}

        mock_client.get.return_value = list_response

        result = _verify_upload("http://homehub:8123", "secret123", "hey_jarvis_family")

        assert result["verified"] is False
        assert "wrong label" in result["error"]

    @patch("services.wake_word.publish.httpx.Client")
    def test_verify_upload_satellite_url_fails(self, mock_client_class):
        """Test verification fails when satellite URL fetch fails."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        list_response = MagicMock()
        list_response.status_code = 200
        list_response.json.return_value = {"models": [{"id": "hey_jarvis_family", "label": "Household"}]}

        sat_response = MagicMock()
        sat_response.status_code = 404

        mock_client.get.side_effect = [list_response, sat_response]

        result = _verify_upload("http://homehub:8123", "secret123", "hey_jarvis_family")

        assert result["verified"] is False
        assert "Satellite URL failed" in result["error"]


class TestDeleteModel:
    """Tests for delete_model function."""

    @patch("services.wake_word.publish.httpx.Client")
    def test_delete_model_success(self, mock_client_class):
        """Test successful deletion."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"status": "deleted"}
        mock_client.delete.return_value = mock_response

        result = delete_model("http://homehub:8123", "secret123", "hey_jarvis_family")

        assert result["success"] is True
        mock_client.delete.assert_called_once_with(
            "http://homehub:8123/hub/wake_models/hey_jarvis_family",
            headers={"X-Internal-Secret": "secret123"},
        )

    @patch("services.wake_word.publish.httpx.Client")
    def test_delete_model_failure(self, mock_client_class):
        """Test deletion failure."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_response.headers = {"content-type": "application/json"}
        mock_response.json.return_value = {"detail": "Not found"}
        mock_client.delete.return_value = mock_response

        result = delete_model("http://homehub:8123", "secret123", "hey_jarvis_family")

        assert result["success"] is False
        assert "Not found" in result["error"]


class TestListModels:
    """Tests for list_models function."""

    @patch("services.wake_word.publish.httpx.Client")
    def test_list_models_success(self, mock_client_class):
        """Test successful listing."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "models": [
                {"id": "hey_jarvis", "label": "Official"},
                {"id": "hey_jarvis_family", "label": "Household"},
            ]
        }
        mock_client.get.return_value = mock_response

        result = list_models("http://homehub:8123", "secret123")

        assert result["success"] is True
        assert len(result["models"]) == 2
        assert result["models"][1]["label"] == "Household"

    @patch("services.wake_word.publish.httpx.Client")
    def test_list_models_failure(self, mock_client_class):
        """Test listing failure."""
        mock_client = MagicMock()
        mock_client_class.return_value.__enter__.return_value = mock_client

        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_client.get.return_value = mock_response

        result = list_models("http://homehub:8123", "secret123")

        assert result["success"] is False
        assert "List failed" in result["error"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
