"""Copy-on-import transfers between workspaces, Nextcloud and notes."""

from __future__ import annotations

import contextlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException

from services.workspace_runtime.main import (
    WorkspaceRef,
    _require_internal_secret,
    _resolve_workspace,
    get_workspace_lock,
    resolve_safe_path,
)
from services.workspace_runtime.nextcloud_sync import NextcloudSyncError

transfer_router = APIRouter()

MAX_IMPORT_FILES = 2000
MAX_IMPORT_BYTES = 200 * 1024 * 1024


class NextcloudListRequest(WorkspaceRef):
    path: str = "/"


class NextcloudImportRequest(WorkspaceRef):
    remote_path: str
    dest_path: str | None = None
    overwrite_workspace: bool = False


class NextcloudExportRequest(WorkspaceRef):
    workspace_path: str
    remote_path: str
    overwrite: bool = False


class NextcloudDeleteSourceRequest(WorkspaceRef):
    remote_path: str | None = None
    workspace_path: str | None = None
    confirm: bool = False


class NoteImportRequest(WorkspaceRef):
    source_path: str | None = None
    dest_path: str | None = None
    content: str | None = None
    content_base64: str | None = None
    overwrite_workspace: bool = False


class OriginLookupRequest(WorkspaceRef):
    workspace_path: str | None = None


def _safe_remote_path(path: str | None) -> str:
    raw = (path or "/").strip()
    if not raw:
        raw = "/"
    if not raw.startswith("/"):
        raw = "/" + raw
    # Reject traversal attempts before normalization.
    for part in raw.replace("\\", "/").split("/"):
        if part in ("..",):
            raise HTTPException(status_code=400, detail="Forbidden: remote path traversal detected")
    norm = os.path.normpath(raw.replace("\\", "/"))
    if not norm.startswith("/"):
        norm = "/" + norm
    parts = [p for p in norm.split("/") if p]
    if any(p in ("..",) for p in parts):
        raise HTTPException(status_code=400, detail="Forbidden: remote path traversal detected")
    if norm == "/":
        return "/"
    return norm


def _identity(workspace):
    identity = workspace.get("resolved_identity") or {}
    if not identity:
        raise HTTPException(status_code=400, detail="A user identity is required")
    return identity


def _client(identity):
    from services.workspace_runtime.sync_ops import _nextcloud_client

    try:
        return _nextcloud_client(identity)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


def _sidecar(workspace_path: Path) -> Path:
    return workspace_path / ".jarvis_imports.json"


def _load_origins(workspace_path: Path) -> dict[str, Any]:
    p = _sidecar(workspace_path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_origin(workspace_path: Path, rel_path: str, meta: dict[str, Any]) -> None:
    origins = _load_origins(workspace_path)
    origins[rel_path] = meta
    _sidecar(workspace_path).write_text(json.dumps(origins, indent=2, sort_keys=True))


def _record_origin(workspace_path: Path, rel_path: str, source_kind: str, source_path: str) -> None:
    _save_origin(workspace_path, rel_path, {
        "source_kind": source_kind,
        "source_path": source_path,
        "imported_at": datetime.now(UTC).isoformat(),
    })


def _norm_rel(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def _dest_for(remote_path: str, dest_path: str | None, is_dir: bool) -> str:
    base = os.path.basename(remote_path.rstrip("/")) or "imported"
    dest = f"imported/{base}" if not dest_path or not str(dest_path).strip() else str(dest_path).strip()
    dest = dest.replace("\\", "/")
    if dest.endswith("/"):
        dest = dest + base
    return _norm_rel(dest)


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _remote_info(client, path):
    if hasattr(client, "info"):
        try:
            return client.info(path)
        except Exception:
            pass
    # FakeRemote / duck-typed fallback
    path = _safe_remote_path(path)
    if not client.exists(path):
        raise HTTPException(status_code=404, detail=f"Remote path not found: {path}")
    data = client.items.get(path, _MISSING)
    if data is _MISSING:
        # maybe folder not tracked; treat as dir if exists
        return {"is_dir": True, "size": 0, "modified": ""}
    return {"is_dir": data is None, "size": 0 if data is None else len(data), "modified": ""}


_MISSING = object()


def _remote_list_dir(client, path):
    if hasattr(client, "list_dir"):
        try:
            return client.list_dir(path)
        except Exception:
            pass
    # FakeRemote fallback
    path = _safe_remote_path(path)
    prefix = path.rstrip("/") + "/"
    out = []
    for p, data in getattr(client, "items", {}).items():
        if not p.startswith(prefix):
            continue
        rel = p[len(prefix):]
        if not rel or "/" in rel.strip("/"):
            continue
        out.append({
            "name": rel,
            "path": p,
            "is_dir": data is None,
            "size": 0 if data is None else len(data),
            "modified": "",
        })
    return out


def _list_remote_dir(client, remote_path: str) -> list[dict[str, Any]]:
    remote_path = _safe_remote_path(remote_path)
    if not client.exists(remote_path):
        raise HTTPException(status_code=404, detail=f"Remote path not found: {remote_path}")
    info = _remote_info(client, remote_path)
    if not info.get("is_dir"):
        return [{
            "name": os.path.basename(remote_path.rstrip("/")),
            "path": remote_path,
            "is_dir": False,
            "size": info.get("size", 0),
            "modified": info.get("modified", ""),
        }]
    entries = []
    try:
        raw = _remote_list_dir(client, remote_path)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    for e in raw:
        entries.append(e)
    return entries


# Extend WebDavClient dynamically? Methods added below via monkey? We'll call client.list_dir/info if exist else fallback.
# Actually we add methods to nextcloud_sync.WebDavClient at import time.

def _add_webdav_helpers():
    from services.workspace_runtime.nextcloud_sync import WebDavClient

    if getattr(WebDavClient, "_transfer_helpers", False):
        return

    def info(self, path):
        path = _safe_remote_path(path)
        # PROPFIND depth 0
        try:
            resp = self.session.request(
                "PROPFIND",
                self._url(path),
                timeout=self.timeout,
                data=_PROPFIND_BODY_GLOBAL,
                headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
            )
        except Exception as exc:
            raise NextcloudSyncError(f"Nextcloud PROPFIND {path} failed: {exc}") from exc
        if resp.status_code == 404:
            raise NextcloudSyncError(f"Not found: {path}")
        if resp.status_code != 207:
            raise NextcloudSyncError(f"Nextcloud PROPFIND {path} returned HTTP {resp.status_code}")
        # parse first response
        import xml.etree.ElementTree as ET
        root = ET.fromstring(resp.content)
        ns = {"d": "DAV:"}
        for response in root.findall("d:response", ns):
            prop = None
            for propstat in response.findall("d:propstat", ns):
                status = propstat.findtext("d:status", default="", namespaces=ns)
                if " 200 " in f"{status} ":
                    prop = propstat.find("d:prop", ns)
                    break
            if prop is None:
                continue
            is_dir = prop.find("d:resourcetype/d:collection", ns) is not None
            size_text = prop.findtext("d:getcontentlength", default="0", namespaces=ns) or "0"
            try:
                size = int(size_text)
            except ValueError:
                size = 0
            modified = prop.findtext("d:getlastmodified", default="", namespaces=ns) or ""
            return {"is_dir": is_dir, "size": size, "modified": modified}
        raise NextcloudSyncError(f"No properties for {path}")

    def list_dir(self, path):
        path = _safe_remote_path(path)
        try:
            raw = self._propfind(path, "1")
        except Exception as exc:
            raise NextcloudSyncError(str(exc)) from exc
        out = []
        for abs_path, entry in raw:
            # Convert the server's absolute DAV path into a clean user-relative
            # Nextcloud path (never containing base_path).
            user_path = abs_path
            if user_path.startswith(self.base_path):
                user_path = user_path[len(self.base_path):]
            if not user_path.startswith("/"):
                user_path = "/" + user_path
            user_path = user_path.rstrip("/") or "/"
            # Skip the folder being listed itself.
            if user_path.rstrip("/") == path.rstrip("/"):
                continue
            name = os.path.basename(user_path.rstrip("/"))
            if not name:
                continue
            out.append({
                "name": name,
                "path": user_path,
                "is_dir": entry.is_dir,
                "size": entry.size,
                "modified": getattr(entry, "modified", "") or "",
                "etag": entry.etag,
            })
        return out

    WebDavClient.info = info
    WebDavClient.list_dir = list_dir
    WebDavClient._transfer_helpers = True


_PROPFIND_BODY_GLOBAL = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:"><d:prop>'
    "<d:resourcetype/><d:getetag/><d:getcontentlength/><d:getlastmodified/>"
    "</d:prop></d:propfind>"
)

# patch nextcloud_sync module _PROPFIND_BODY? WebDavClient._propfind uses module-level _PROPFIND_BODY which already includes getlastmodified. Good.
# Ensure helpers use same body? info uses global. Fine.

_add_webdav_helpers()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@transfer_router.post("/nextcloud/list")
@transfer_router.post("/provider/nextcloud/list")
@transfer_router.post("/files/nextcloud/list")
def nextcloud_list(req: NextcloudListRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    identity = _identity(workspace)
    client = _client(identity)
    try:
        remote_path = _safe_remote_path(req.path)
        entries = _list_remote_dir(client, remote_path)
    finally:
        close = getattr(client, "close", None)
        if close:
            close()
    return {"status": "SUCCESS", "path": remote_path, "entries": entries}


@transfer_router.post("/nextcloud/import")
@transfer_router.post("/provider/nextcloud/import")
@transfer_router.post("/files/nextcloud/import")
def nextcloud_import(req: NextcloudImportRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    identity = _identity(workspace)
    client = _client(identity)
    workspace_path = Path(workspace["resolved_path"])
    lock = get_workspace_lock(workspace["id"])
    try:
        with lock:
            remote_path = _safe_remote_path(req.remote_path)
            if not client.exists(remote_path):
                raise HTTPException(status_code=404, detail=f"Remote path not found: {remote_path}")
            info = _remote_info(client, remote_path)
            is_dir = info.get("is_dir", False)
            dest_rel = _dest_for(remote_path, req.dest_path, is_dir)
            final_dest = resolve_safe_path(workspace_path, dest_rel, must_exist=False)

            # avoid overwrite
            if final_dest.exists() and not req.overwrite_workspace:
                raise HTTPException(status_code=409, detail=f"Destination already exists: {dest_rel}", )

            # safety: count/size
            files_to_download: list[tuple[str, str]] = []  # (remote_file, rel_dest)
            if is_dir:
                entries = client.walk(remote_path) if hasattr(client, "walk") else {}
                # client.walk exists from WebDavClient
                entries = client.walk(remote_path)
                for rel, e in entries.items():
                    if e.is_dir:
                        continue
                    src = remote_path.rstrip("/") + "/" + rel
                    dst = dest_rel + "/" + rel
                    files_to_download.append((src, dst))
                # create dirs
            else:
                files_to_download.append((remote_path, dest_rel))

            if len(files_to_download) > MAX_IMPORT_FILES:
                raise HTTPException(status_code=400, detail="Too many files to import")
            total = 0
            # precompute sizes? skip strict

            # perform
            if is_dir:
                final_dest.mkdir(parents=True, exist_ok=True)
            else:
                final_dest.parent.mkdir(parents=True, exist_ok=True)

            imported = []
            for src, dst in files_to_download:
                target = resolve_safe_path(workspace_path, dst, must_exist=False)
                target.parent.mkdir(parents=True, exist_ok=True)
                client.download(src, target)
                _record_origin(workspace_path, dst, "nextcloud", src)
                imported.append(dst)
                with contextlib.suppress(OSError):
                    total += target.stat().st_size
                if total > MAX_IMPORT_BYTES:
                    raise HTTPException(status_code=400, detail="Import too large")
            # record top-level origin for folder? already per file
    except HTTPException:
        raise
    except NextcloudSyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    finally:
        close = getattr(client, "close", None)
        if close:
            close()

    return {"status": "SUCCESS", "workspace_id": workspace["id"], "imported": imported, "dest_path": dest_rel}


@transfer_router.post("/nextcloud/export")
@transfer_router.post("/provider/nextcloud/export")
@transfer_router.post("/files/nextcloud/export")
def nextcloud_export(req: NextcloudExportRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    identity = _identity(workspace)
    client = _client(identity)
    workspace_path = Path(workspace["resolved_path"])
    lock = get_workspace_lock(workspace["id"])
    try:
        with lock:
            remote_dest = _safe_remote_path(req.remote_path)
            if remote_dest == "/":
                raise HTTPException(status_code=400, detail="Refusing to overwrite Nextcloud root")
            src_rel = _norm_rel(req.workspace_path)
            src = resolve_safe_path(workspace_path, src_rel, must_exist=True)

            # exists check
            if client.exists(remote_dest):
                if not req.overwrite:
                    from fastapi.responses import JSONResponse
                    return JSONResponse(status_code=409, content={"detail": "Destination already exists", "exists": True, "remote_path": remote_dest})
                # overwrite: delete remote dest first? upload overwrites files; for folder, delete to avoid stale
                if src.is_dir():
                    client.delete(remote_dest)
            else:
                pass

            if src.is_file():
                # ensure parent
                parent = os.path.dirname(remote_dest.rstrip("/"))
                if parent and parent != "/":
                    # mkdir parents
                    parts = parent.strip("/").split("/")
                    cur = ""
                    for part in parts:
                        cur = cur + "/" + part
                        client.mkdir(cur)
                client.upload(remote_dest, src)
                uploaded = [src_rel]
            else:
                # walk local files
                from services.workspace_runtime.nextcloud_sync import scan_local
                entries = scan_local(src, [])
                # entries keys relative to src
                files = [rel for rel, e in entries.items() if not e.is_dir]
                # create remote root
                client.mkdir(remote_dest) if not client.exists(remote_dest) else None
                # ensure parents
                uploaded = []
                for rel in files:
                    local_file = src / rel
                    remote_file = remote_dest.rstrip("/") + "/" + rel
                    parent = os.path.dirname(remote_file.rstrip("/"))
                    if parent and parent != "/":
                        parts = parent.strip("/").split("/")
                        cur = ""
                        for part in parts:
                            cur = cur + "/" + part
                            client.mkdir(cur)
                    client.upload(remote_file, local_file)
                    uploaded.append((src_rel + "/" + rel).lstrip("/"))
                if not uploaded:
                    # empty folder
                    client.mkdir(remote_dest)
    except HTTPException:
        raise
    except NextcloudSyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    finally:
        close = getattr(client, "close", None)
        if close:
            close()

    # Build response with exists flag? For 409 we raised. Include remote_path.
    return {"status": "SUCCESS", "workspace_id": workspace["id"], "remote_path": remote_dest, "uploaded": uploaded}


@transfer_router.post("/nextcloud/delete-source")
@transfer_router.post("/provider/nextcloud/delete-source")
@transfer_router.post("/files/nextcloud/delete-source")
def nextcloud_delete_source(req: NextcloudDeleteSourceRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    identity = _identity(workspace)
    client = _client(identity)
    workspace_path = Path(workspace["resolved_path"])
    try:
        with get_workspace_lock(workspace["id"]):
            remote_path = None
            if req.remote_path:
                remote_path = _safe_remote_path(req.remote_path)
            elif req.workspace_path:
                rel = _norm_rel(req.workspace_path)
                origins = _load_origins(workspace_path)
                meta = origins.get(rel)
                if meta:
                    remote_path = _safe_remote_path(meta.get("source_path"))
                else:
                    raise HTTPException(status_code=404, detail="No origin metadata for path")
            else:
                raise HTTPException(status_code=400, detail="remote_path or workspace_path required")
            if not remote_path or remote_path == "/":
                raise HTTPException(status_code=400, detail="Refusing to delete Nextcloud root")
            if not req.confirm:
                raise HTTPException(status_code=400, detail="confirm=true required")
            if not client.exists(remote_path):
                # idempotent
                pass
            else:
                client.delete(remote_path)
    except HTTPException:
        raise
    except NextcloudSyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    finally:
        close = getattr(client, "close", None)
        if close:
            close()

    # update sidecar: remove origin entry if workspace_path provided, or any
    # entry whose source_path matches the deleted remote path.
    try:
        origins = _load_origins(workspace_path)
        if req.workspace_path:
            origins.pop(_norm_rel(req.workspace_path), None)
        for rel, meta in list(origins.items()):
            if isinstance(meta, dict) and meta.get("source_path") == remote_path:
                origins.pop(rel, None)
        _sidecar(workspace_path).write_text(json.dumps(origins, indent=2, sort_keys=True))
    except Exception:
        pass

    return {"status": "SUCCESS", "deleted": remote_path}


@transfer_router.post("/notes/import")
@transfer_router.post("/nextcloud/import-note")
def notes_import(req: NoteImportRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    workspace_path = Path(workspace["resolved_path"])
    lock = get_workspace_lock(workspace["id"])
    with lock:
        if not req.dest_path and not req.source_path:
            dest_rel = "notes/imported.md"
        else:
            base = os.path.basename((req.source_path or "note").rstrip("/")) or "note"
            if not base.endswith(".md"):
                base = base + ".md"
            dest_rel = _dest_for_note(req.dest_path, base)
        final_dest = resolve_safe_path(workspace_path, dest_rel, must_exist=False)
        if final_dest.exists() and not req.overwrite_workspace:
            raise HTTPException(status_code=409, detail=f"Destination already exists: {dest_rel}")
        final_dest.parent.mkdir(parents=True, exist_ok=True)
        # write content
        import base64 as _b64
        if req.content_base64:
            data = _b64.b64decode(req.content_base64)
            final_dest.write_bytes(data)
        elif req.content is not None:
            final_dest.write_text(req.content, encoding="utf-8")
        else:
            final_dest.write_text("", encoding="utf-8")
        source_path = req.source_path or "note"
        _record_origin(workspace_path, dest_rel, "note", source_path)
    return {"status": "SUCCESS", "workspace_id": workspace["id"], "dest_path": dest_rel}


def _dest_for_note(dest_path, base):
    if not dest_path or not str(dest_path).strip():
        return _norm_rel(f"notes/{base}")
    dest = str(dest_path).strip().replace("\\", "/")
    if dest.endswith("/"):
        dest = dest + base
    # if dest is a dir existing? just use
    return _norm_rel(dest)


@transfer_router.post("/nextcloud/origins")
@transfer_router.post("/provider/nextcloud/origins")
@transfer_router.post("/files/nextcloud/origins")
def nextcloud_origins(req: OriginLookupRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    workspace = _resolve_workspace(req)
    workspace_path = Path(workspace["resolved_path"])
    origins = _load_origins(workspace_path)
    if req.workspace_path:
        rel = _norm_rel(req.workspace_path)
        return {"status": "SUCCESS", "origin": origins.get(rel)}
    return {"status": "SUCCESS", "origins": origins}
