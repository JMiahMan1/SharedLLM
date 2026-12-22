"""Beloved's data-driven content catalog.

All Beloved notification copy, daily devotion metadata, and feature tips live in
``services/gateway/data/beloved_content.json`` (or a path pointed to by
``BELOVED_CONTENT_PATH``) so operators can customize or extend them without
touching Python code. Only Scripture *references* and titles are stored; the
actual Scripture text is always fetched live from ``services/bible`` in the
household's translation.
"""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

_DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "beloved_content.json"
_EPOCH = date(1970, 1, 1)


def catalog_path(path: str | Path | None = None) -> Path:
    """The catalog file to read: explicit path, env override, or the bundled default."""
    if path is not None:
        return Path(path)
    override = (os.getenv("BELOVED_CONTENT_PATH") or "").strip()
    if override:
        return Path(override)
    return _DEFAULT_PATH


def load_catalog(path: str | Path | None = None) -> dict[str, Any]:
    """Load and minimally validate the Beloved content catalog."""
    source = catalog_path(path)
    with source.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Beloved catalog must be a JSON object: {source}")
    for key in ("devotions", "feature_tips", "encouragements", "notices", "updated_notices"):
        if key not in data:
            raise ValueError(f"Beloved catalog missing {key!r}: {source}")
    if not isinstance(data["devotions"], list) or not data["devotions"]:
        raise ValueError(f"Beloved catalog devotions must be a non-empty list: {source}")
    if not isinstance(data["feature_tips"], list) or not data["feature_tips"]:
        raise ValueError(f"Beloved catalog feature_tips must be a non-empty list: {source}")
    for map_key in ("encouragements", "notices", "updated_notices"):
        if not isinstance(data[map_key], dict):
            raise ValueError(f"Beloved catalog {map_key!r} must be an object: {source}")
    # conflict_repair_prompts is optional for backward compat with custom catalogs.
    prompts = data.get("conflict_repair_prompts")
    if prompts is not None and not isinstance(prompts, list):
        raise ValueError(f"Beloved catalog conflict_repair_prompts must be a list: {source}")
    return data


def _catalog(path: str | Path | None = None) -> dict[str, Any]:
    # Always read through load_catalog so BELOVED_CONTENT_PATH and explicit paths
    # are honored. The file is small and read on background worker passes / tests.
    return load_catalog(path)


def day_number(day: date) -> int:
    """Days since 1970-01-01, matching services/ui/src/lib/beloved/dates.ts."""
    return (day - _EPOCH).days


def devotion_for_day(day: date, path: str | Path | None = None) -> dict[str, str]:
    """The devotion for a calendar day, same rotation as Beloved's Today tab."""
    catalog = _catalog(path)
    devotions = catalog["devotions"]
    entry = devotions[day_number(day) % len(devotions)]
    if not isinstance(entry, dict):
        raise ValueError("Beloved devotion entry must be an object")
    return {
        "id": str(entry.get("id") or ""),
        "ref": str(entry.get("ref") or ""),
        "title": str(entry.get("title") or ""),
    }


def feature_tips(path: str | Path | None = None) -> list[str]:
    return [str(t) for t in _catalog(path)["feature_tips"]]


def feature_tip_section(tip: str, path: str | Path | None = None) -> str:
    """Beloved section a feature tip opens on tap; defaults to home."""
    sections = _catalog(path).get("feature_tip_sections")
    if isinstance(sections, dict):
        sec = str(sections.get(tip) or "").strip()
        if sec:
            return sec
    return "home"


def encouragement_template(key: str, path: str | Path | None = None) -> str:
    templates = _catalog(path)["encouragements"]
    value = templates.get(key)
    if not isinstance(value, str) or not value:
        raise KeyError(f"Unknown Beloved encouragement template: {key!r}")
    return value


def notice_templates(path: str | Path | None = None) -> dict[str, str]:
    return {str(k): str(v) for k, v in _catalog(path)["notices"].items()}


def updated_notice_templates(path: str | Path | None = None) -> dict[str, str]:
    return {str(k): str(v) for k, v in _catalog(path)["updated_notices"].items()}


def conflict_repair_prompts(path: str | Path | None = None) -> list[dict[str, str]]:
    """Curated conflict-repair prompts for the couple (generic, never personal data).

    Served only behind the couple-only Beloved route so the sealed boundary stays
    absolute (admin/outsiders never reach it).
    """
    raw = _catalog(path).get("conflict_repair_prompts") or []
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            continue
        out.append({
            "id": str(item.get("id") or ""),
            "title": str(item.get("title") or "").strip(),
            "prompt": prompt,
        })
    return out


def conflict_repair_prompt_for_day(day: date, path: str | Path | None = None) -> dict[str, str] | None:
    """Deterministic daily conflict-repair prompt (same rotation style as devotions)."""
    prompts = conflict_repair_prompts(path)
    if not prompts:
        return None
    return prompts[day_number(day) % len(prompts)]


def prayer_pair_prompts(path: str | Path | None = None) -> list[dict[str, str]]:
    """Curated prayer pair prompts for the couple (generic, never personal data)."""
    raw = _catalog(path).get("prayer_pair_prompts") or []
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            continue
        out.append({
            "id": str(item.get("id") or "").strip(),
            "title": str(item.get("title") or "").strip(),
            "prompt": prompt,
        })
    return out


def milestone_types(path: str | Path | None = None) -> dict[str, str]:
    """Human-readable labels for milestone types."""
    return {str(k): str(v) for k, v in _catalog(path).get("milestone_types", {}).items()}
