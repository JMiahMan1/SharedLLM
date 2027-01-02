"""Shared validation for model settings.

The Identity settings table is the single source of truth for *which* model a
feature uses. This module never picks a model: it reports whether each setting
is empty, names a model the model server can serve, or names one it cannot.
It also provides the runtime guard that turns an uninstalled text model into a
warned-once fallback to ``assistant_model`` instead of a silent 404.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from typing import Any

import aiohttp

log = logging.getLogger("model-settings")

# kind is one of text | vision | image_edit | local. "local" models (embedding,
# rerank, STT) are loaded by their owning service and checked by that service's
# health endpoint; they are not served by the chat model proxy.
MODEL_SETTINGS: tuple[dict[str, str], ...] = (
    {"key": "default_model", "kind": "text"},
    {"key": "assistant_model", "kind": "text"},
    {"key": "coding_model", "kind": "text"},
    {"key": "librarian_model", "kind": "text"},
    {"key": "telemetry_model", "kind": "text"},
    {"key": "guardian_monitor_model", "kind": "text"},
    {"key": "trainer_model", "kind": "text"},
    {"key": "vision_ocr_model", "kind": "vision"},
    {"key": "image_edit_model", "kind": "image_edit"},
    {"key": "family_drawing_edit_model", "kind": "image_edit"},
    {"key": "embedding_model", "kind": "local"},
    {"key": "rerank_model", "kind": "local"},
    {"key": "stt_model", "kind": "local"},
)

LOCAL_CHECKED_BY = {
    "embedding_model": "rag",
    "rerank_model": "rag",
    "stt_model": "execution",
}

_V1_MODELS_TIMEOUT = aiohttp.ClientTimeout(total=10.0)
_INSTALLED_CACHE_TTL = 60.0
_installed_cache: dict[str, tuple[float, set[str]]] = {}
_warned: set[tuple[str, str]] = set()


def _clean(value: Any) -> str:
    return str(value or "").strip()


def setting_kind(key: str) -> str:
    """The declared kind of a model setting, or "text" when it is unknown."""
    for row in MODEL_SETTINGS:
        if row["key"] == key:
            return row["kind"]
    return "text"


def _warn_once(tag: str, message: str) -> None:
    token = (tag, message)
    if token in _warned:
        return
    _warned.add(token)
    log.warning("[ModelSettings] %s", message)


def warn_once(tag: str, message: str) -> None:
    """Public alias so other modules can log the same once-per-pair warning."""
    _warn_once(tag, message)


def reset_state() -> None:
    """Forget cached model lists and warning markers (tests and config reloads)."""
    _installed_cache.clear()
    _warned.clear()


def cache_installed_models(url: str, models: set[str] | None) -> None:
    """Publish an installed-model set for later runtime validation."""
    key = _clean(url).rstrip("/")
    if not key:
        return
    if models is None:
        _installed_cache.pop(key, None)
    else:
        _installed_cache[key] = (time.monotonic() + _INSTALLED_CACHE_TTL, set(models))


def cached_installed_models(url: str) -> set[str] | None:
    """The cached installed set for a URL, or None when absent/expired."""
    entry = _installed_cache.get(_clean(url).rstrip("/"))
    if not entry:
        return None
    expires, models = entry
    if expires < time.monotonic():
        _installed_cache.pop(_clean(url).rstrip("/"), None)
        return None
    return set(models)


async def fetch_installed_models(session: Any, base_url: str) -> set[str] | None:
    """Model ids advertised by ``GET {base_url}/v1/models``.

    ``/api/tags`` is deliberately not used: router-only models (for example a
    vision model exposed through a proxy) are missing there. A missing URL, a
    non-200 answer or an unreachable host returns None so callers can skip the
    check *and say why* instead of guessing a model.
    """
    base = _clean(base_url).rstrip("/")
    if not base:
        return None
    cached = cached_installed_models(base)
    if cached is not None:
        return cached
    try:
        resp = await session.get(f"{base}/v1/models", timeout=_V1_MODELS_TIMEOUT)
        if resp.status != 200:
            _warn_once(base, f"model server {base} answered HTTP {resp.status} on /v1/models")
            return None
        payload = await resp.json()
        models = {
            name
            for item in (payload.get("data") or [])
            if isinstance(item, dict)
            and (name := _clean(item.get("id") or item.get("name")))
        }
    except Exception as exc:
        _warn_once(base, f"model server {base} could not be checked on /v1/models: {exc}")
        return None
    cache_installed_models(base, models)
    return models


def check_setting_model(setting_key: str, model: str, installed: set[str] | None) -> str | None:
    """A clear error when a configured model is not installed, else None.

    ``installed=None`` means the server could not be checked; callers should
    skip validation rather than invent a failure.
    """
    model = _clean(model)
    if not model:
        return f"{setting_key} is not set"
    if installed is None:
        return None
    if model in installed:
        return None
    sample = ", ".join(sorted(installed)[:8]) or "none"
    return f"{setting_key} names model {model!r}, which is not installed (available: {sample})"


def check_model_settings(
    settings: dict[str, Any], installed: set[str] | None
) -> list[dict[str, Any]]:
    """One status row per known model setting.

    Status is ``empty``, ``not_installed`` or ``ok``. Rows for text settings
    also carry ``effective_model``: the assistant model when the text setting is
    blank, which is the documented fallback. Local kinds are reported with
    ``checked_by`` so the admin check does not pretend to probe Whisper or a
    Hugging Face model through the chat proxy.
    """
    assistant = _clean(settings.get("assistant_model"))
    rows: list[dict[str, Any]] = []
    for spec in MODEL_SETTINGS:
        key, kind = spec["key"], spec["kind"]
        value = _clean(settings.get(key))
        row: dict[str, Any] = {
            "key": key,
            "value": value,
            "kind": kind,
            "status": "ok",
        }
        if key == "trainer_model" and not value:
            # Documented fallback (Identity > AI & Compute, docs/JARVIS_TRAINER.md):
            # an empty trainer_model falls back to coding_model, then assistant_model.
            # That is a valid configuration, not a warning: report the fallback as
            # effective_model, and only flag it when there is no fallback at all or
            # the fallback model itself is not installed.
            fallback = _clean(settings.get("coding_model")) or _clean(settings.get("assistant_model"))
            row["effective_model"] = fallback
            if not fallback:
                row["status"] = "empty"
            elif installed is not None and fallback not in installed:
                row["status"] = "not_installed"
        elif not value:
            row["status"] = "empty"
            row["effective_model"] = value or assistant if kind == "text" else value
        elif kind == "local":
            # Value presence only; the owning service's health check validates it.
            row["checked_by"] = LOCAL_CHECKED_BY.get(key, "owner")
            row["effective_model"] = value
        elif installed is not None and value not in installed:
            row["status"] = "not_installed"
            row["effective_model"] = value or assistant if kind == "text" else value
        else:
            if kind == "text":
                row["effective_model"] = value or assistant
            else:
                row["effective_model"] = value
        rows.append(row)
    return rows


def recheck_row(row: dict[str, Any], installed: set[str] | None) -> dict[str, Any]:
    """Recompute one row's status against a different model server."""
    updated = dict(row)
    value = _clean(updated.get("value"))
    if not value or installed is None or updated.get("kind") == "local":
        return updated
    updated["status"] = "ok" if value in installed else "not_installed"
    return updated


def summary(rows: Iterable[dict[str, Any]]) -> str:
    """A one-line health/diagnostics summary."""
    counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    parts = [f"{count} {status}" for status, count in sorted(counts.items())]
    return ", ".join(parts) if parts else "no model settings"


def resolve_text_model(
    settings: dict[str, Any], key: str, installed: set[str] | None = None
) -> str:
    """Return a configured text model, or assistant_model with a warned fallback.

    A model name that the server does not advertise is never sent downstream:
    that produces a 404 which looks like a broken feature instead of a bad
    setting. The warning is emitted once per (setting, model) pair.
    """
    value = _clean(settings.get(key))
    if not value:
        return ""
    if installed is None:
        base = _clean(settings.get("llm_local_url"))
        installed = cached_installed_models(base) if base else None
    if installed is not None and value not in installed:
        _warn_once(
            key,
            f"{key} names uninstalled model {value!r}; using assistant_model instead "
            f"to avoid a model 404. Set {key} to a model returned by /v1/models.",
        )
        if key == "assistant_model":
            return ""
        value = _clean(settings.get("assistant_model"))
        if not value:
            return ""
        if installed is not None and value not in installed:
            _warn_once(
                "assistant_model",
                f"assistant_model names uninstalled model {value!r}; no fallback is available",
            )
            return ""
    return value
