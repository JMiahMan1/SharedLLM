"""Discover and choose video add-ons from the proxy's live catalog.

No add-on names live in SharedLLM. The Alpaca proxy owns the installed LoRAs
and their metadata; this module reads that catalog, filters it to usable video
add-ons, and matches metadata against what the person asked for and the
Beloved finish setting.
"""

from __future__ import annotations

import json
import logging
import math
import re
from typing import Any
from urllib.parse import urlencode

import aiohttp

log = logging.getLogger("gateway.video_loras")

VIDEO_FINISHES = ("standard", "smooth", "tender")
DEFAULT_VIDEO_FINISH = "standard"
VIDEO_QUALITIES = ("draft", "high")
DEFAULT_VIDEO_QUALITY = "high"
FACE_SWAP_LORA = "studio_face_swap_ltx"
MAX_SELECTED_LORAS = 3

_FINISH_PROMPT_HINTS: dict[str, str] = {
    "standard": "Keep default motion; choose an add-on only when its metadata clearly matches the requested scene.",
    "smooth": "Prefer add-ons whose metadata mentions smoothing or natural body, hand, arm, or posture motion.",
    "tender": "Prefer add-ons whose metadata mentions tender closeness, gentle kissing, embrace, or soft motion.",
}

_FINISH_KEYWORDS: dict[str, dict[str, float]] = {
    "standard": {},
    "smooth": {
        "smooth": 1.3,
        "smoother": 1.4,
        "motion": 1.2,
        "movement": 1.2,
        "natural": 0.6,
        "hand": 0.6,
        "hands": 0.6,
        "arm": 0.5,
        "arms": 0.5,
        "posture": 0.7,
        "body": 0.3,
        "fullbody": 0.5,
    },
    "tender": {
        "tender": 1.4,
        "gentle": 1.4,
        "soft": 0.9,
        "close": 1.0,
        "kiss": 1.4,
        "kissing": 1.4,
        "embrace": 1.4,
        "romantic": 1.0,
        "affection": 1.0,
        "affectionate": 1.0,
        "motion": 0.4,
        "movement": 0.4,
    },
}

_FACE_KEYWORDS: dict[str, float] = {
    "face": 0.9,
    "faces": 0.9,
    "facial": 0.9,
    "identity": 1.1,
    "consistency": 1.1,
    "consistent": 1.0,
    "likeness": 1.0,
}

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "its", "of", "on", "or", "that", "the", "their", "them", "they",
    "this", "to", "with", "video", "clip", "scene", "ltx", "add", "addon", "addons",
    "studio", "image", "photo", "photos", "one", "two", "exactly", "couple", "wife",
    "husband", "woman", "man", "people", "person", "photorealistic", "realistic",
    "keep", "make", "use", "using", "used", "please", "available", "lora", "loras",
    "feature", "features", "full", "view", "views",
})


def normalize_video_finish(value: Any, *, strict: bool = False) -> str:
    """Return a supported Beloved finish setting (defaulting safely)."""
    raw = str(value or "").strip().lower()
    if not raw:
        return DEFAULT_VIDEO_FINISH
    if raw in VIDEO_FINISHES:
        return raw
    if strict:
        raise ValueError("finish must be 'standard', 'smooth', or 'tender'.")
    return DEFAULT_VIDEO_FINISH


def normalize_video_quality(value: Any, *, strict: bool = False) -> str:
    """Return a supported render quality; Beloved defaults to the DGL path."""
    raw = str(value or "").strip().lower()
    if not raw:
        return DEFAULT_VIDEO_QUALITY
    if raw in VIDEO_QUALITIES:
        return raw
    if strict:
        raise ValueError("quality must be 'draft' or 'high'.")
    return DEFAULT_VIDEO_QUALITY


def finish_prompt_hint(finish: Any) -> str:
    return _FINISH_PROMPT_HINTS[normalize_video_finish(finish)]


def _clean_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    name = value.strip().replace("\\", "/").rsplit("/", 1)[-1].strip()
    if name.lower().endswith(".safetensors"):
        name = name[: -len(".safetensors")]
    return name.strip()


def _catalog_entries(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        raw = payload
    elif isinstance(payload, dict):
        raw = []
        for key in ("loras", "data", "models"):
            if isinstance(payload.get(key), list):
                raw = payload[key]
                break
    else:
        return []
    return [entry for entry in raw if isinstance(entry, dict)]


def _entry_words(entry: dict[str, Any]) -> str:
    return " ".join(str(entry.get("words") or "").split())


def _entry_strength(entry: dict[str, Any]) -> float | None:
    value = entry.get("strength")
    if value in (None, ""):
        return None
    try:
        strength = float(value)
    except (TypeError, ValueError):
        return None
    return strength if math.isfinite(strength) else None


def normalize_lora_catalog(payload: Any, *, video_only: bool = True) -> list[dict[str, Any]]:
    """Read the proxy's catalog into plain dictionaries, newest metadata intact."""
    catalog: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in _catalog_entries(payload):
        name = _clean_name(entry.get("name") or entry.get("file") or entry.get("path") or "")
        if not name:
            continue
        lowered = name.lower()
        if lowered in seen:
            continue
        if video_only and not bool(entry.get("video")):
            continue
        if entry.get("fits") is False:
            continue
        raw_with = entry.get("with")
        companions = [str(item).strip() for item in raw_with if isinstance(item, str) and item.strip()] if isinstance(raw_with, list) else []
        catalog.append({
            "name": name,
            "label": str(entry.get("label") or name.replace("_", " ")),
            "about": " ".join(str(entry.get("about") or "").split()),
            "models": [str(model) for model in entry.get("models") or [] if str(model)],
            "strength": _entry_strength(entry),
            "words": _entry_words(entry),
            "video": bool(entry.get("video", False)),
            "beloved_only": bool(entry.get("beloved_only", False)),
            "fits": entry.get("fits"),
            "with": companions,
            "change": str(entry.get("change") or ""),
        })
        seen.add(lowered)
    return catalog


def format_catalog_for_prompt(catalog: list[dict[str, Any]] | None) -> str:
    """One metadata line per available add-on for the prompt-writing model."""
    lines: list[str] = []
    for entry in catalog or []:
        if not isinstance(entry, dict):
            continue
        name = _clean_name(entry.get("name") or "")
        if not name:
            continue
        label = str(entry.get("label") or name.replace("_", " ")).strip()
        about = " ".join(str(entry.get("about") or "").split())[:300]
        line = f"- {name}: {label}" + (f" - {about}" if about else "")
        meta: list[str] = []
        strength = _entry_strength(entry)
        if strength is not None:
            meta.append(f"default strength {strength:g}")
        words = _entry_words(entry)
        if words:
            meta.append(f'trigger phrase "{words}"')
        if meta:
            line += " [" + "; ".join(meta) + "]"
        lines.append(line)
    return "\n".join(lines)


def _stem(token: str) -> str:
    word = token.lower()
    if len(word) <= 3:
        return word
    for suffix in ("ing", "ed", "es"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            word = word[: -len(suffix)]
            break
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


def _tokens(text: str) -> list[str]:
    return [token for token in _WORD_RE.findall((text or "").lower()) if len(token) > 2 and token not in _STOP_WORDS]


def _token_stems(text: str) -> set[str]:
    return {_stem(token) for token in _tokens(text)}


def _normalize_phrase(text: str) -> str:
    return " ".join(_WORD_RE.findall((text or "").lower()))


def _hint_stems(hints: dict[str, float]) -> dict[str, float]:
    result: dict[str, float] = {}
    for word, weight in hints.items():
        stem = _stem(word)
        if stem and weight > result.get(stem, 0.0):
            result[stem] = weight
    return result


def _entry_text(entry: dict[str, Any]) -> str:
    return " ".join((
        str(entry.get("name") or "").replace("_", " ").replace("-", " "),
        str(entry.get("label") or ""),
        str(entry.get("about") or ""),
        str(entry.get("words") or ""),
    ))


def _phrase_requested(prompt_phrase: str, phrase: str) -> bool:
    cleaned = _normalize_phrase(phrase)
    if len(cleaned) < 3:
        return False
    return f" {cleaned} " in prompt_phrase


def _entry_score(
    entry: dict[str, Any],
    prompt_stems: set[str],
    prompt_phrase: str,
    finish_stems: dict[str, float],
    face_stems: dict[str, float],
) -> float:
    meta_stems = _token_stems(_entry_text(entry))
    score = 2.4 * len(prompt_stems & meta_stems)
    for phrase in (
        str(entry.get("name") or "").replace("_", " ").replace("-", " "),
        str(entry.get("label") or ""),
        str(entry.get("words") or ""),
    ):
        if _phrase_requested(prompt_phrase, phrase):
            score += 6.0
            break
    for stem, weight in finish_stems.items():
        if stem in meta_stems:
            score += weight
            if stem in prompt_stems:
                score += weight * 0.35
    for stem, weight in face_stems.items():
        if stem in meta_stems:
            score += weight
    return score


def choose_video_loras(
    catalog: list[dict[str, Any]] | None,
    prompt: str,
    *,
    finish: Any = DEFAULT_VIDEO_FINISH,
    with_faces: bool = False,
    limit: int = MAX_SELECTED_LORAS,
) -> list[str]:
    """Pick zero-to-limit add-ons whose live metadata matches prompt and settings."""
    entries = [entry for entry in (catalog or []) if isinstance(entry, dict) and _clean_name(entry.get("name"))]
    if not entries:
        return []
    max_items = max(0, min(int(limit), MAX_SELECTED_LORAS))
    if max_items == 0:
        return []
    prompt_stems = _token_stems(prompt)
    prompt_phrase = f" {_normalize_phrase(prompt)} "
    finish_value = normalize_video_finish(finish)
    finish_stems = _hint_stems(_FINISH_KEYWORDS.get(finish_value, {}))
    face_stems = _hint_stems(_FACE_KEYWORDS) if with_faces else {}
    ranked: list[tuple[float, str]] = []
    for entry in entries:
        score = _entry_score(entry, prompt_stems, prompt_phrase, finish_stems, face_stems)
        if score > 0:
            ranked.append((score, _clean_name(entry.get("name"))))
    if not ranked:
        return []
    ranked.sort(key=lambda item: (-item[0], item[1]))
    top = ranked[0][0] if ranked else 0.0
    cutoff = max(1.5, top * 0.6)
    # Face-swap identity lock is mandatory whenever both spouse face profiles
    # travel with a job; it reserves one of the three slots ahead of ranking.
    chosen: list[str] = []
    if with_faces:
        for entry in entries:
            name = _clean_name(entry.get("name"))
            if name.lower() == FACE_SWAP_LORA:
                chosen.append(name)
                break
    for score, name in ranked:
        if score < cutoff:
            break
        if name not in chosen:
            chosen.append(name)
        if len(chosen) >= max_items:
            break
    return chosen[:max_items]


def _selected_name(value: Any) -> str:
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "[{":
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, (list, dict)):
                return _selected_name(parsed)
        return _clean_name(text.partition(":")[0])
    if isinstance(value, dict):
        return _clean_name(value.get("name") or value.get("file") or value.get("path") or "")
    return ""


def _parse_selection_item(value: Any) -> tuple[str, float | None]:
    """Return (requested name, optional explicit strength) for one selection."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "[{":
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, (list, dict)):
                return _parse_selection_item(parsed)
        name_part, sep, strength_part = text.partition(":")
        if sep:
            try:
                strength = float(strength_part.strip())
            except ValueError:
                strength = None
            if strength is not None and not math.isfinite(strength):
                strength = None
            return _clean_name(name_part), strength
        return _clean_name(text), None
    if isinstance(value, dict):
        name = _clean_name(value.get("name") or value.get("file") or value.get("path") or "")
        raw_strength = value.get("strength")
        if raw_strength in (None, ""):
            return name, None
        try:
            strength = float(raw_strength)
        except (TypeError, ValueError):
            return name, None
        return name, strength if math.isfinite(strength) else None
    return "", None


def _catalog_detail(entry: dict[str, Any]) -> dict[str, Any]:
    name = _clean_name(entry.get("name"))
    return {
        "name": name,
        "label": str(entry.get("label") or name.replace("_", " ")),
        "about": " ".join(str(entry.get("about") or "").split()),
        "strength": _entry_strength(entry),
        "words": _entry_words(entry),
    }


def lora_details_for_names(catalog: list[dict[str, Any]] | None, names: list[str]) -> list[dict[str, Any]]:
    """Live metadata for already-validated canonical add-on names."""
    by_name = {
        _clean_name(entry.get("name")).lower(): entry
        for entry in (catalog or [])
        if isinstance(entry, dict) and _clean_name(entry.get("name"))
    }
    details: list[dict[str, Any]] = []
    for name in names:
        entry = by_name.get(_clean_name(name).lower())
        if entry is not None:
            details.append(_catalog_detail(entry))
    return details


def validate_lora_selection(value: Any, catalog: list[dict[str, Any]] | None, *, limit: int = MAX_SELECTED_LORAS) -> dict[str, Any]:
    """Validate requested names against the live catalog and explain rejections.

    Returns canonical names, wire-ready items (preserving explicit strengths),
    live metadata details, and human-readable warnings for unavailable names or
    selections beyond the per-clip limit.
    """
    if value is None:
        return {"names": [], "items": [], "details": [], "warnings": []}
    if isinstance(value, str) and value.strip()[:1] not in "[{":
        raw_items: list[Any] = [part for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    elif isinstance(value, dict):
        raw_items = [value]
    elif isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return {"names": [], "items": [], "details": [], "warnings": []}
        raw_items = parsed if isinstance(parsed, list) else [parsed]
    else:
        return {"names": [], "items": [], "details": [], "warnings": []}

    max_items = max(0, min(int(limit), MAX_SELECTED_LORAS))
    by_name = {
        _clean_name(entry.get("name")).lower(): entry
        for entry in (catalog or [])
        if isinstance(entry, dict) and _clean_name(entry.get("name"))
    }
    names: list[str] = []
    items: list[Any] = []
    details: list[dict[str, Any]] = []
    warnings: list[str] = []
    skipped_for_limit: list[str] = []
    seen: set[str] = set()
    for raw_item in raw_items:
        requested, strength = _parse_selection_item(raw_item)
        if not requested:
            continue
        entry = by_name.get(requested.lower())
        if entry is None:
            warnings.append(f'Requested add-on "{requested}" is not available for this video model and was skipped.')
            continue
        canonical = _clean_name(entry.get("name"))
        lowered = canonical.lower()
        if lowered in seen:
            continue
        if len(names) >= max_items:
            skipped_for_limit.append(canonical)
            continue
        seen.add(lowered)
        names.append(canonical)
        if strength is not None:
            items.append({"name": canonical, "strength": strength})
        else:
            items.append(canonical)
        details.append(_catalog_detail(entry))
    if skipped_for_limit:
        extra = ", ".join(skipped_for_limit)
        warnings.append(f"Only {max_items} add-ons can be used per clip; skipped: {extra}.")
    return {"names": names, "items": items, "details": details, "warnings": warnings}


def validate_selected_loras(value: Any, catalog: list[dict[str, Any]] | None, *, limit: int = MAX_SELECTED_LORAS) -> list[str]:
    """Keep only names the prompt writer actually selected from the live catalog."""
    return validate_lora_selection(value, catalog, limit=limit)["names"]


async def _get_json(client: aiohttp.ClientSession, url: str) -> Any:
    request = client.get(url, timeout=aiohttp.ClientTimeout(total=5.0))
    if hasattr(request, "__aenter__"):
        async with request as resp:
            if getattr(resp, "status", 0) != 200:
                raise RuntimeError(f"catalog answered HTTP {getattr(resp, 'status', 0)}")
            try:
                return await resp.json(content_type=None)
            except TypeError:
                return await resp.json()
    resp = await request
    if getattr(resp, "status", 0) != 200:
        raise RuntimeError(f"catalog answered HTTP {getattr(resp, 'status', 0)}")
    try:
        return await resp.json(content_type=None)
    except TypeError:
        return await resp.json()


def _current_model_from_payload(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    # The proxy's ``model`` field can hold the runtime weights hash; the
    # selectable video model name lives in ``data[0].id`` (or model.id/name).
    data = payload.get("data")
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            name = str(first.get("id") or first.get("name") or "").strip()
            if name:
                return name
        if isinstance(first, str) and first.strip():
            return first.strip()
    model = payload.get("model")
    if isinstance(model, str):
        return model.strip()
    if isinstance(model, dict):
        for key in ("id", "name"):
            name = str(model.get(key) or "").strip()
            if name and not name.startswith("sha256-"):
                return name
    return ""


async def fetch_video_lora_catalog(
    client: aiohttp.ClientSession,
    base_url: str,
    *,
    model: str = "",
) -> list[dict[str, Any]]:
    """Read installed video LoRAs from the proxy, keeping failures harmless."""
    base = str(base_url or "").rstrip("/")
    if not base:
        return []
    model_name = str(model or "").strip()
    if not model_name:
        try:
            models_payload = await _get_json(client, f"{base}/v1/videos/models")
            model_name = _current_model_from_payload(models_payload)
        except Exception as exc:
            log.warning("[video_lora] video model lookup failed: %s", exc.__class__.__name__)
    query = f"?{urlencode({'model': model_name})}" if model_name else ""
    try:
        payload = await _get_json(client, f"{base}/v1/images/loras{query}")
    except Exception as exc:
        log.warning("[video_lora] catalog lookup failed: %s", exc.__class__.__name__)
        return []
    return normalize_lora_catalog(payload, video_only=True)
