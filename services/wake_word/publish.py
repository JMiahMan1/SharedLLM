"""Publish module for wake word models.

Uploads validated model files to HomeHub's custom wake model store via the
existing API, with verification and rollback support.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("wake_word.publish")


@dataclass
class PublishConfig:
    """Configuration for model publishing."""
    export_dir: str
    homehub_url: str
    internal_secret: str
    model_id: str = "hey_jarvis_family"
    verify: bool = True
    dry_run: bool = False


@dataclass
class PublishResult:
    """Result of model publishing."""
    status: str  # "success", "failed", "dry_run"
    model_id: str
    homehub_url: str
    upload_response: dict[str, Any] = field(default_factory=dict)
    verify_response: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def model_dump(self) -> dict[str, Any]:
        import dataclasses
        return dataclasses.asdict(self)


def publish_model(cfg: PublishConfig) -> PublishResult:
    """Publish model to HomeHub."""
    export_dir = Path(cfg.export_dir)
    if not export_dir.exists():
        return PublishResult(
            status="failed",
            model_id=cfg.model_id,
            homehub_url=cfg.homehub_url,
            error=f"Export directory not found: {export_dir}",
        )

    manifest_path = export_dir / f"{cfg.model_id}.json"
    model_path = export_dir / f"{cfg.model_id}.tflite"

    if not manifest_path.exists():
        return PublishResult(
            status="failed",
            model_id=cfg.model_id,
            homehub_url=cfg.homehub_url,
            error=f"Manifest not found: {manifest_path}",
        )

    if not model_path.exists():
        return PublishResult(
            status="failed",
            model_id=cfg.model_id,
            homehub_url=cfg.homehub_url,
            error=f"Model not found: {model_path}",
        )

    if cfg.dry_run:
        log.info("DRY RUN: Would publish %s to %s", cfg.model_id, cfg.homehub_url)
        return PublishResult(
            status="dry_run",
            model_id=cfg.model_id,
            homehub_url=cfg.homehub_url,
            upload_response={"message": "Dry run - no upload performed"},
        )

    # Upload to HomeHub
    url = f"{cfg.homehub_url.rstrip('/')}/hub/wake_models/upload"
    headers = {"X-Internal-Secret": cfg.internal_secret}

    try:
        with httpx.Client(timeout=60.0) as client, open(manifest_path, "rb") as mf, open(model_path, "rb") as m:
            files: dict[str, tuple[str | None, Any, str]] = {
                "manifest": (f"{cfg.model_id}.json", mf, "application/json"),
                "model": (f"{cfg.model_id}.tflite", m, "application/octet-stream"),
            }
            if cfg.model_id:
                # Form field without filename (None) and no content type
                files["model_id"] = (None, cfg.model_id, "text/plain")

            log.info("Uploading model to %s", url)
            resp = client.post(url, headers=headers, files=files)

        if resp.status_code >= 400:
            error_detail = resp.json().get("detail", resp.text) if resp.headers.get("content-type", "").startswith("application/json") else resp.text
            return PublishResult(
                status="failed",
                model_id=cfg.model_id,
                homehub_url=cfg.homehub_url,
                upload_response={"status_code": resp.status_code, "error": error_detail},
                error=f"Upload failed: {error_detail}",
            )

        upload_data = resp.json()
        log.info("Upload successful: %s", upload_data)

    except httpx.RequestError as e:
        return PublishResult(
            status="failed",
            model_id=cfg.model_id,
            homehub_url=cfg.homehub_url,
            error=f"Request failed: {e}",
        )
    except Exception as e:
        return PublishResult(
            status="failed",
            model_id=cfg.model_id,
            homehub_url=cfg.homehub_url,
            error=f"Unexpected error: {e}",
        )

    # Verify if requested
    verify_data = {}
    if cfg.verify:
        verify_data = _verify_upload(cfg.homehub_url, cfg.internal_secret, cfg.model_id)
        if not verify_data.get("verified", False):
            return PublishResult(
                status="failed",
                model_id=cfg.model_id,
                homehub_url=cfg.homehub_url,
                upload_response=upload_data,
                verify_response=verify_data,
                error=f"Verification failed: {verify_data.get('error', 'unknown')}",
            )

    return PublishResult(
        status="success",
        model_id=cfg.model_id,
        homehub_url=cfg.homehub_url,
        upload_response=upload_data,
        verify_response=verify_data,
    )


def _verify_upload(homehub_url: str, internal_secret: str, model_id: str) -> dict[str, Any]:
    """Verify model was uploaded and is valid."""
    url = f"{homehub_url.rstrip('/')}/hub/wake_models"
    headers = {"X-Internal-Secret": internal_secret}

    try:
        with httpx.Client(timeout=30.0) as client:
            # List models
            resp = client.get(url, headers=headers)
            if resp.status_code != 200:
                return {"verified": False, "error": f"List failed: {resp.status_code}"}

            models = resp.json().get("models", [])
            model = next((m for m in models if m.get("id") == model_id), None)

            if not model:
                return {"verified": False, "error": f"Model {model_id} not found in list"}

            if model.get("label") != "Household":
                return {"verified": False, "error": f"Model has wrong label: {model.get('label')}"}

            # Try to fetch manifest via satellite URL (validates token + file serving)
            sat_url_resp = client.get(f"{homehub_url.rstrip('/')}/hub/wake_models/{model_id}/satellite_url", headers=headers)
            if sat_url_resp.status_code != 200:
                return {"verified": False, "error": f"Satellite URL failed: {sat_url_resp.status_code}"}

            sat_data = sat_url_resp.json()
            manifest_url = sat_data.get("url")

            # Fetch manifest from satellite URL (no auth needed, uses token)
            manifest_resp = client.get(manifest_url)
            if manifest_resp.status_code != 200:
                return {"verified": False, "error": f"Satellite manifest fetch failed: {manifest_resp.status_code}"}

            manifest = manifest_resp.json()
            if manifest.get("model") != f"{model_id}.tflite":
                return {"verified": False, "error": "Manifest model field mismatch"}

            return {"verified": True, "model": model, "satellite_url": sat_data}

    except httpx.RequestError as e:
        return {"verified": False, "error": f"Verification request failed: {e}"}
    except Exception as e:
        return {"verified": False, "error": f"Verification error: {e}"}


def delete_model(homehub_url: str, internal_secret: str, model_id: str) -> dict[str, Any]:
    """Delete a household wake model from HomeHub."""
    url = f"{homehub_url.rstrip('/')}/hub/wake_models/{model_id}"
    headers = {"X-Internal-Secret": internal_secret}

    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.delete(url, headers=headers)

        if resp.status_code >= 400:
            error_detail = resp.json().get("detail", resp.text) if resp.headers.get("content-type", "").startswith("application/json") else resp.text
            return {"success": False, "error": error_detail}

        return {"success": True, "response": resp.json()}

    except httpx.RequestError as e:
        return {"success": False, "error": f"Request failed: {e}"}
    except Exception as e:
        return {"success": False, "error": f"Unexpected error: {e}"}


def list_models(homehub_url: str, internal_secret: str) -> dict[str, Any]:
    """List all available wake models on HomeHub."""
    url = f"{homehub_url.rstrip('/')}/hub/wake_models"
    headers = {"X-Internal-Secret": internal_secret}

    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(url, headers=headers)

        if resp.status_code >= 400:
            return {"success": False, "error": f"List failed: {resp.status_code}"}

        return {"success": True, "models": resp.json().get("models", [])}

    except httpx.RequestError as e:
        return {"success": False, "error": f"Request failed: {e}"}
    except Exception as e:
        return {"success": False, "error": f"Unexpected error: {e}"}


def set_echo_wake_models(homehub_url: str, internal_secret: str, echo_id: str, model_ids: list[str]) -> dict[str, Any]:
    """Set wake models for a specific Echo (admin action)."""
    # This would use the HomeHub device API to update echo_wake_models option
    # For now, return not implemented
    return {
        "success": False,
        "error": "Not implemented - use HomeHub device page or API directly",
    }


def rollback_to_official(homehub_url: str, internal_secret: str, echo_id: str) -> dict[str, Any]:
    """Rollback an Echo to official Hey Jarvis models only."""
    official_models = ["hey_jarvis", "okay_nabu", "hey_mycroft", "alexa"]
    return set_echo_wake_models(homehub_url, internal_secret, echo_id, official_models)
