"""Persist fetched sources inside a mission workspace.

The citation gate and SourceQuoteRequest used to rely only on an in-memory
``{url: text}`` map. That map vanishes on a gateway restart or a resumed
mission, so the model could no longer re-open and quote text it had fetched.
This module keeps the same fetched text as ordinary workspace files under
``.sources/`` with stable line numbers:

* ``.sources/<short-hash>-<slug>.txt`` -- the raw fetched text, no prefixes.
* ``.sources/index.json`` -- URL -> file metadata (aliases, line count, ...).
* ``.sources/.gitignore`` -- keeps every source file out of git.

The files are deliberately ordinary text: any file-reading or search tool can
quote them with the same line numbers the citation gate uses.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from services.gateway.citations import MAX_SOURCE_BYTES

SOURCE_DIR = ".sources"
INDEX_PATH = f"{SOURCE_DIR}/index.json"
GITIGNORE_PATH = f"{SOURCE_DIR}/.gitignore"
GITIGNORE_LINE = ".sources/"

#: A ``*`` inside ``.sources`` ignores every source file, including the index
#: and this ignore file itself, so ``git add .`` can never stage fetched text.
SOURCE_GITIGNORE = "*\n"


def _clean_relative(path: object) -> str:
    cleaned = str(path or "").replace("\\", "/").strip().strip("`\"'")
    return re.sub(r"^(?:\./|/)+", "", cleaned)


def is_source_path(path: object) -> bool:
    """True for ``.sources`` and anything inside it (relative or absolute)."""
    cleaned = _clean_relative(path)
    if not cleaned:
        return False
    return cleaned == SOURCE_DIR or cleaned.startswith(f"{SOURCE_DIR}/") or f"/{SOURCE_DIR}/" in f"/{cleaned}"


def is_source_entry(entry: object) -> bool:
    """True when a ``/files/list`` entry (dict or string) is a source file."""
    if isinstance(entry, dict):
        return is_source_path(entry.get("path") or entry.get("name"))
    return is_source_path(entry)


def source_slug(source: str) -> str:
    """A short human-readable slug for a source key, safe for a filename."""
    raw = str(source or "").strip()
    if raw.lower().startswith("mission://"):
        return "mission-query"
    try:
        parts = urlsplit(raw)
    except ValueError:
        parts = None
    pieces: list[str] = []
    if parts is not None and parts.netloc:
        pieces.append(parts.netloc)
    if parts is not None and parts.path:
        pieces.extend(segment for segment in parts.path.split("/") if segment)
    elif not pieces:
        pieces.append(raw)
    slug = "-".join(pieces[-2:]) if len(pieces) > 1 else (pieces[0] if pieces else "")
    slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
    return (slug or "source")[:40].strip("-") or "source"


def source_file(source: str) -> str:
    """Stable filename for a source key: ``<sha1-prefix>-<slug>.txt``."""
    digest = hashlib.sha1(str(source or "").encode("utf-8", "ignore")).hexdigest()[:10]
    return f"{digest}-{source_slug(source)}.txt"


def source_path(source: str) -> str:
    return f"{SOURCE_DIR}/{source_file(source)}"


def _cap_text(text: object) -> str:
    payload = str(text or "")
    encoded = payload.encode("utf-8", "ignore")
    if len(encoded) <= MAX_SOURCE_BYTES:
        return payload
    return encoded[:MAX_SOURCE_BYTES].decode("utf-8", "ignore")


def source_record(
    source: str,
    text: object,
    *,
    resolved_url: str = "",
    aliases: object = (),
    fetched_at: str | None = None,
    complete: bool = True,
    full_chars: int | None = None,
) -> dict:
    """The index entry and cap-limited raw text for one fetched source.

    ``complete`` is False when the fetcher only had a capped slice of the text;
    ``full_chars`` is the fetched size when the fetcher reported it, else None.
    """
    key = str(source or "").strip()
    original = str(text or "")
    payload = _cap_text(text)
    # Never call a file complete when the store itself had to cut it.
    complete = bool(complete) and payload == original
    if complete and full_chars is None:
        full_chars = len(original)
    if full_chars is not None:
        try:
            full_chars = int(full_chars)
        except (TypeError, ValueError):
            full_chars = None
    alias_list = [
        str(alias)
        for alias in (aliases or ())
        if str(alias or "").strip() and str(alias).strip() != key
    ]
    return {
        "url": key,
        "resolved_url": str(resolved_url or key),
        "aliases": list(dict.fromkeys(alias_list)),
        "file": source_path(key),
        "fetched_at": fetched_at or datetime.now(UTC).isoformat(timespec="seconds"),
        "chars": len(payload),
        "lines": len(payload.splitlines()),
        "complete": bool(complete),
        "full_chars": full_chars,
        "text": payload,
    }


def load_index(raw: object) -> dict[str, dict]:
    """Parse ``index.json`` into ``{canonical_url: record}`` (never raises)."""
    data: object = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw) if raw.strip() else {}
        except (TypeError, ValueError):
            return {}
    if not isinstance(data, dict):
        return {}
    sources = data.get("sources", data)
    if isinstance(sources, list):
        records = sources
    elif isinstance(sources, dict):
        records = []
        for key, value in sources.items():
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("url", key)
                records.append(item)
    else:
        return {}
    index: dict[str, dict] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        key = str(record.get("url") or "").strip()
        if not key:
            continue
        item = dict(record)
        item["url"] = key
        item.setdefault("file", source_path(key))
        item.setdefault("aliases", [])
        item.setdefault("resolved_url", key)
        index[key] = item
    return index


def upsert_index(index: dict[str, dict], record: dict) -> dict[str, dict]:
    """Insert/update a record, preserving aliases learned from earlier fetches."""
    key = str(record.get("url") or "").strip()
    if not key:
        return index
    item = {k: v for k, v in record.items() if k != "text"}
    previous = index.get(key)
    if isinstance(previous, dict):
        aliases = list(previous.get("aliases") or []) + list(item.get("aliases") or [])
        item["aliases"] = list(dict.fromkeys(str(alias) for alias in aliases if alias))
    index[key] = item
    return index


def index_text(index: dict[str, dict]) -> str:
    """Serialize the index with stable ordering and no fetched text inside."""
    clean = {
        str(key): {k: v for k, v in record.items() if k != "text"}
        for key, record in sorted(index.items())
        if isinstance(record, dict)
    }
    return json.dumps({"sources": clean}, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def ensure_gitignore(text: object) -> str:
    """Append the ``.sources/`` ignore line unless a .gitignore already has it."""
    existing = str(text or "")
    if re.search(r"(?m)^\s*\.sources/?\s*$", existing):
        return existing
    if existing and not existing.endswith("\n"):
        existing += "\n"
    if existing and not existing.endswith("\n\n"):
        existing += "\n"
    return f"{existing}# Raven fetched sources (internal citation evidence)\n{GITIGNORE_LINE}\n"


def fetch_time() -> str:
    """Current UTC timestamp used by the index."""
    return datetime.now(UTC).isoformat(timespec="seconds")
