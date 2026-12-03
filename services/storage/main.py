# services/storage/main.py
import asyncio
import base64
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Any

import aiohttp
from fastapi import BackgroundTasks, Body, Depends, FastAPI, Header, HTTPException, Query, Response

from services.common.http import get_client
from services.common.secrets import secret_matches
from services.config import INTERNAL_SECRET, RAG_SVC_URL, resolve_runtime_config
from services.shared.info_endpoint import info_router
from services.storage import artifacts as artifact_store
from services.storage.artifacts_api import router as artifacts_router
from services.storage.indexer import (
    CheckpointManager,
    build_content_index,
    crawl_begin,
    crawl_end,
    crawl_phase,
    crawl_snapshot,
    extract_and_chunk_contents,
    is_indexer_paused,
    set_indexer_pause,
)
from services.storage.library_api import router as library_router
from services.storage.models import (
    IndexScanRequest,
    ProviderConfig,
    ProviderFetchRequest,
    ProviderListRequest,
    ProviderMirrorRequest,
    ProviderWriteRequest,
)
from services.storage.providers import build_provider

log = logging.getLogger("storage")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("storage")
# force: an import above already logged through the root logger, which configured it
# at WARNING, so without it every INFO line here (crawl progress, "Indexed files 1-8")
# was dropped and a crawl left nothing in the log but uvicorn's access lines.
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s", force=True)


async def _artifact_purge_loop() -> None:
    """Hard-delete artifacts whose 24-hour undo window has expired."""
    while True:
        await asyncio.sleep(artifact_store.PURGE_INTERVAL_SECONDS)
        try:
            removed = await asyncio.to_thread(artifact_store.purge_expired)
            if removed:
                log.info("Purged %s expired artifact(s)", removed)
        except Exception as exc:
            log.warning("Artifact purge failed: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await resolve_runtime_config()
    try:
        artifact_store.init_db()
    except OSError as exc:
        # The service still serves indexing/health when the artifacts volume is
        # not mounted; artifact endpoints will report the real failure.
        log.warning("Artifact storage is unavailable: %s", exc)
    purge_task = asyncio.create_task(_artifact_purge_loop())
    catalogue_task = asyncio.create_task(_calibre_catalogue_loop())
    try:
        yield
    finally:
        purge_task.cancel()
        catalogue_task.cancel()


from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="Librarian Storage Service", lifespan=lifespan)

app.include_router(info_router)
app.include_router(artifacts_router)
app.include_router(library_router)

RAG_SVC = RAG_SVC_URL

START_TIME = time.time()

_CHECKPOINT_WARNED = False


def _checkpoint_path() -> str | None:
    """Resolve where index checkpoints persist between crawls, from config.

    Reads ``STORAGE_CHECKPOINT_PATH`` (compose sets it to the mounted
    ``/data/index_checkpoint.json``). Deliberately no code default: a relative
    default would resolve inside the container's working directory and vanish
    on recreate, which is the bug this exists to prevent. Unset means
    checkpoints are not persisted and the crawl restarts from the first file
    after a recreate -- a legitimate dev state, so it warns once by name
    instead of failing.
    """
    global _CHECKPOINT_WARNED
    path = (os.getenv("STORAGE_CHECKPOINT_PATH") or "").strip()
    if path:
        return path
    if not _CHECKPOINT_WARNED:
        _CHECKPOINT_WARNED = True
        log.warning(
            "STORAGE_CHECKPOINT_PATH is not set: index checkpoints are not "
            "persisted, so a container recreate restarts the crawl from the "
            "first file. Set it (compose mounts /data for storage) to resume."
        )
    return None

@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "storage",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "start_time": START_TIME
    }


def _require_internal_secret(
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
) -> None:
    """Every data-bearing endpoint requires the shared internal secret.

    This service can list/write/mirror arbitrary provider content and is
    exposed on a host port; without this gate any LAN caller could read
    files or exfiltrate directories to their own WebDAV server.
    """
    expected = os.getenv("INTERNAL_SECRET", INTERNAL_SECRET)
    if not x_internal_secret or not (
        (expected and secret_matches(x_internal_secret, expected))
        or (INTERNAL_SECRET and secret_matches(x_internal_secret, INTERNAL_SECRET))
    ):
        raise HTTPException(status_code=403, detail="Forbidden")


@app.get("/status", dependencies=[Depends(_require_internal_secret)])
async def get_storage_status():
    """Retrieves the current indexing status and file counts."""
    indexer_state = "PAUSED" if is_indexer_paused() else "IDLE"

    rag_stats = {}
    try:
        async with get_client() as client:
            resp = await client.get(
                f"{RAG_SVC}/rag/stats",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10),
            )
            if resp.status == 200:
                rag_data = await resp.json()
                rag_stats = {
                    "total_chunks": rag_data.get("total_chunks", 0),
                    "total_documents": rag_data.get("total_documents", 0),
                    "last_indexed": rag_data.get("last_indexed"),
                    "breakdown": rag_data.get("breakdown", {}),
                }
    except Exception as e:
        log.warning(f"Failed to fetch RAG stats for storage status: {e}")

    checkpoint_count = 0
    try:
        cp = CheckpointManager(_checkpoint_path() or "")
        checkpoint_count = len(cp.data)
    except Exception:
        pass

    return {
        "status": "SUCCESS",
        "indexer": indexer_state,
        "crawl": crawl_snapshot(),
        "checkpointed_files": checkpoint_count,
        "rag_index": rag_stats,
        "message": "Storage system healthy. Ready for discovery." if indexer_state == "IDLE" else "Indexing paused."
    }

@app.post("/index/full", status_code=202, dependencies=[Depends(_require_internal_secret)])
async def sync_folder_to_rag(req: IndexScanRequest, background_tasks: BackgroundTasks):
    """Scan structure, extract content, chunk, and sync to RAG in the background."""
    background_tasks.add_task(_run_full_index_task, req)
    return {
        "status": "ACCEPTED",
        "message": "Indexing started in background."
    }

#: The RAG owner of the family's Calibre library. The library is one shelf for the
#: whole household (one ``calibre_library_path`` setting), and ``/rag/search``
#: returns a person's own rows plus ``default``'s. Filing the books under whoever
#: crawled them hid them from everyone else: a crawl from the Knowledge Hub filed
#: them under that person's Nextcloud login, and the scoped crawl after "Add book"
#: (``library_api._index_folder``, no login in its settings) under ``admin``, so a
#: household member's library held only the one book added through the page.
SHARED_LIBRARY_OWNER = "default"

#: Files extracted and synced together. Extracting a whole Calibre library before
#: syncing any of it held every book's text in memory at once (thousands of books)
#: and lost all of it to a single failure or restart; a group at a time keeps
#: memory flat and every finished group stays indexed.
_INDEX_GROUP_FILES = 8
_SYNC_BATCH_CHUNKS = 25


def _index_owner(req: IndexScanRequest) -> str:
    if req.provider.kind == "calibre":
        return SHARED_LIBRARY_OWNER
    return (req.user_id or req.provider.settings.get("username") or "admin").lower()


def _whole_library_scan(req: IndexScanRequest) -> bool:
    """A Calibre scan of the library root (not one author folder after Add book)."""
    scope = "/" + str(req.path or "/").strip("/")
    library = "/" + str(req.provider.settings.get("library_path") or "").strip("/")
    return req.recursive and scope in ("/", library)


async def _drop_private_library_copies(client, collection_name: str) -> None:
    """Remove copies of the shared library filed under one person's account.

    Only after a complete whole-library crawl into ``SHARED_LIBRARY_OWNER``: until
    then those copies are the only index some people have. A failed lookup leaves
    them (a duplicate is recoverable, a missing library is not).
    """
    try:
        listed = await client.get(
            f"{RAG_SVC}/rag/owners",
            params={"collection_name": collection_name},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=30.0, connect=5.0),
        )
        if listed.status != 200:
            log.warning("Owner lookup for %s returned %s; private copies left", collection_name, listed.status)
            return
        owners = (await listed.json() or {}).get("owners") or {}
    except Exception as e:
        log.warning("Owner lookup for %s failed (%s); private copies left", collection_name, e)
        return
    for owner in sorted(o for o in owners if o != SHARED_LIBRARY_OWNER):
        try:
            resp = await client.post(
                f"{RAG_SVC}/rag/purge/{collection_name}",
                json={"user_id": owner, "filter": {}},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=60.0, connect=5.0),
            )
            log.info("Dropped %s's private copy of %s (%s rows): HTTP %s",
                     owner, collection_name, owners.get(owner), resp.status)
        except Exception as e:
            log.warning("Dropping %s's private copy of %s failed: %s", owner, collection_name, e)


#: RAG embeds a batch on the CPU; a batch of long book chunks can take minutes, and one
#: slow batch used to stop a 4,000-book crawl at the 60 s limit (TimeoutError, 2026-11-23).
_SYNC_TIMEOUT_S = 180.0
_SYNC_ATTEMPTS = 3
_SYNC_RETRY_WAIT_S = (5.0, 30.0)


async def _sync_batch(client: Any, batch: list[dict[str, Any]], user_id: str, collection_name: str) -> Any:
    """POST one batch to RAG, retrying a timeout or a dropped connection before giving up."""
    for attempt in range(_SYNC_ATTEMPTS):
        try:
            return await client.post(
                f"{RAG_SVC}/rag/sync/files",
                json={"chunks": batch, "user_id": user_id, "collection_name": collection_name},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=_SYNC_TIMEOUT_S, connect=5.0),
            )
        except (TimeoutError, aiohttp.ClientConnectionError) as exc:
            if attempt == _SYNC_ATTEMPTS - 1:
                raise
            wait = _SYNC_RETRY_WAIT_S[min(attempt, len(_SYNC_RETRY_WAIT_S) - 1)]
            log.warning("RAG sync of %d chunks failed (%s); retrying in %.0f s", len(batch), type(exc).__name__, wait)
            await asyncio.sleep(wait)
    raise RuntimeError("unreachable")


async def _run_full_index_task(req: IndexScanRequest):
    """Internal task for background indexing."""
    crawl_begin(req.provider.kind, req.path)
    try:
        log.info(f"Background indexing started for user: {req.provider.settings.get('username')} at {req.provider.settings.get('url')}")
        try:
            provider = build_provider(req.provider)
        except (KeyError, ValueError) as exc:
            log.error(f"Failed to build provider: {exc}")
            crawl_end(error=f"Failed to build provider: {exc}")
            return

        # 1. Scan structure
        log.info(f"Starting background scan for path: {req.path}")
        crawl_phase("listing")
        entries = await provider.list_entries(path=req.path, recursive=req.recursive)
        log.info(f"Scan complete. Found {len(entries)} raw entries.")
        items = build_content_index(entries)

        # force reads every file again, but still records what it indexed.
        record = CheckpointManager(_checkpoint_path() or "")
        checkpoint = None if req.force else record
        user_id = _index_owner(req)
        session_id = str(int(time.time()))
        indexed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        collection_name = f"{req.provider.kind}_files"
        total_synced = 0
        total_chunks = 0
        # Every listed path counts as present, including files the checkpoint
        # skipped because they are unchanged and so produced no chunks.
        scanned_paths = {item.path for item in items}

        failure: str | None = None
        async with get_client() as client:
            try:
                await _purge_stale_paths(
                    client, collection_name, user_id, scanned_paths,
                    scope=req.path, recursive=req.recursive,
                )

                # 2. Extract, chunk and sync a group of files at a time.
                crawl_phase("extracting", 0, len(items))
                for g in range(0, len(items), _INDEX_GROUP_FILES):
                    group = items[g:g + _INDEX_GROUP_FILES]
                    marks: list[tuple[str, str]] = []
                    chunks = await extract_and_chunk_contents(
                        provider, group, checkpoint=checkpoint, pending_marks=marks,
                    )
                    crawl_phase("extracting", min(g + _INDEX_GROUP_FILES, len(items)), len(items))
                    for c in chunks:
                        c["metadata"]["session_id"] = session_id
                        c["metadata"]["indexed_at"] = indexed_at
                    total_chunks += len(chunks)
                    for i in range(0, len(chunks), _SYNC_BATCH_CHUNKS):
                        batch = chunks[i:i + _SYNC_BATCH_CHUNKS]
                        resp = await _sync_batch(client, batch, user_id, collection_name)
                        if resp.status != 200:
                            raise RuntimeError(
                                f"RAG sync failed (files {g + 1}-{g + len(group)} of {len(items)}): {resp.status}"
                            )
                        total_synced += len(batch)
                        crawl_phase("syncing", total_synced, total_chunks)
                    # Only now are this group's files in the index: a crawl stopped
                    # before this point reads them again next time.
                    if marks:
                        for path, stamp in marks:
                            record.mark_indexed(path, stamp)
                        record.save()
                    crawl_phase("indexing", min(g + _INDEX_GROUP_FILES, len(items)), len(items))
                    log.info(f"Indexed files {g + 1}-{g + len(group)} of {len(items)}: {len(chunks)} chunks")

                log.info(f"Background index complete for {user_id}. Synced {total_synced}/{total_chunks} chunks.")
                if req.provider.kind == "calibre" and _whole_library_scan(req):
                    await _drop_private_library_copies(client, collection_name)
            except aiohttp.ClientResponseError as e:
                failure = f"RAG sync failed: HTTP {e.status} - {e.message}"
                log.error(f"Failed to sync background index to RAG: HTTP {e.status} - {e.message}")
            except Exception as e:
                failure = f"Index failed: {type(e).__name__}: {e}"
                log.error(f"Background index stopped: {type(e).__name__}: {e}")

        crawl_end(
            files=len(items),
            chunks=total_chunks,
            synced=total_synced,
            **({"error": failure} if failure else {}),
        )
    except Exception as e:
        log.error(f"Background index task failed: {e}")
        import traceback
        log.error(traceback.format_exc())
        crawl_end(error=f"{type(e).__name__}: {e}")

def _catalogue_interval_s() -> float:
    from services import config

    return float(config.CALIBRE_INDEX_INTERVAL_S)


#: Seconds after startup before the first catalogue check: Identity's settings
#: (the library path among them) are resolved by then, and startup stays quick.
_CATALOGUE_FIRST_CHECK_S = 60.0
_CATALOGUE_PATH_WARNED = False


async def _calibre_catalogue_tick(last_digest: str | None) -> str | None:
    """Index the library's catalogue when ``metadata.db`` changed since ``last_digest``.

    Returns the digest the index now matches (``last_digest`` when nothing ran or
    the crawl failed, so the next tick tries again). A changed catalogue means a
    book was added, removed or edited; the crawl's checkpoint skips every book
    whose ``last_modified`` is unchanged, so only those books are read, and the
    stale-path purge removes the cards of books that are gone. Nobody has to ask
    for a reindex.
    """
    global _CATALOGUE_PATH_WARNED
    from services import config

    library = str(config.CALIBRE_LIBRARY_PATH or "").strip()
    if not library:
        if not _CATALOGUE_PATH_WARNED:
            _CATALOGUE_PATH_WARNED = True
            log.warning("calibre_library_path is not set: the library catalogue is not indexed "
                        "automatically. Set it in Admin > LLM & Settings.")
        return last_digest
    if crawl_snapshot().get("active"):
        return last_digest
    req = IndexScanRequest(
        provider=ProviderConfig(kind="calibre", settings={"library_path": library}),
        path="/" + library.strip("/"), recursive=True,
    )
    provider = build_provider(req.provider)
    await provider._load_catalog(refresh=True)  # type: ignore[attr-defined]
    digest = getattr(provider, "_catalog_digest", None)
    if digest is not None and digest == last_digest:
        return last_digest
    log.info("Library catalogue %s: indexing what changed", "is new" if last_digest is None else "changed")
    await _run_full_index_task(req)
    if crawl_snapshot().get("error"):
        return last_digest
    return digest


async def _calibre_catalogue_loop() -> None:
    """Keep the library's catalogue cards in the index: at startup, then on every change."""
    interval = _catalogue_interval_s()
    if interval <= 0:
        log.info("CALIBRE_INDEX_INTERVAL_S is 0: the library catalogue is indexed only on request")
        return
    await asyncio.sleep(_CATALOGUE_FIRST_CHECK_S)
    digest: str | None = None
    while True:
        try:
            digest = await _calibre_catalogue_tick(digest)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Library catalogue check failed: %s: %s", type(exc).__name__, exc)
        await asyncio.sleep(interval)


def _within_scope(path: str, scope: str, recursive: bool) -> bool:
    """Whether ``path`` is one a scan of ``scope`` would have listed.

    A scan of a sub-folder only says what is (or is not) inside that folder;
    paths elsewhere in the index were never looked at and must not be treated
    as gone.
    """
    root = "/" + scope.strip("/")
    target = "/" + path.strip("/")
    if root == "/":
        inside = target != "/"
        rest = target[1:]
    else:
        inside = target.startswith(root + "/")
        rest = target[len(root) + 1:]
    if not inside:
        return False
    return recursive or "/" not in rest


async def _purge_stale_paths(
    client,
    collection_name: str,
    user_id: str,
    scanned_paths: set[str],
    scope: str = "/",
    recursive: bool = True,
) -> None:
    """Drop only chunks whose source path disappeared upstream.

    The previous implementation purged the whole collection before repopulating
    it, which meant any failure partway through a sync silently shrank the index
    and there was nothing to restore from. Syncing is already idempotent (the
    per-chunk id is derived from user+path+index), so the only thing a purge is
    actually needed for is removing chunks whose file is gone. A lookup failure
    here is logged and ignored: leaving a stale chunk is recoverable, deleting
    live chunks because a bookkeeping call failed is not.
    """
    try:
        listed = await client.get(
            f"{RAG_SVC}/rag/indexed-paths",
            params={"user_id": user_id, "collection_name": collection_name},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=30.0, connect=5.0),
        )
        if listed.status != 200:
            log.warning(
                "Stale-path lookup returned %s; leaving %s untouched for %s",
                listed.status, collection_name, user_id,
            )
            return
        known = set((await listed.json() or {}).get("paths") or [])
    except Exception as e:
        log.warning("Stale-path lookup failed (%s); leaving %s untouched for %s", e, collection_name, user_id)
        return

    stale = sorted(p for p in known - scanned_paths if _within_scope(p, scope, recursive))
    if not stale:
        return

    removed = 0
    for path in stale:
        try:
            resp = await client.post(
                f"{RAG_SVC}/rag/purge/{collection_name}",
                json={"user_id": user_id, "filter": {"path": path}},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=30.0, connect=5.0),
            )
            if resp.status == 200:
                removed += 1
            else:
                log.warning("Stale purge for %s returned %s", path, resp.status)
        except Exception as e:
            log.warning("Stale purge for %s failed: %s", path, e)
    log.info("Removed %s stale path(s) from %s for %s", removed, collection_name, user_id)


@app.post("/index/pause", dependencies=[Depends(_require_internal_secret)])
def pause_indexing():
    set_indexer_pause(True)
    return {"status": "PAUSED"}

@app.post("/index/resume", dependencies=[Depends(_require_internal_secret)])
def resume_indexing():
    set_indexer_pause(False)
    return {"status": "RESUMED"}


@app.post("/providers/calibre/files", dependencies=[Depends(_require_internal_secret)])
async def list_calibre_files(req: ProviderListRequest):
    """The book files of a Calibre library, read from its ``metadata.db``."""
    if req.provider.kind != "calibre":
        raise HTTPException(status_code=422, detail="A calibre provider is required")
    try:
        provider = build_provider(req.provider)
        entries = await provider.list_book_files()
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        log.warning("Calibre file list failed: %s", exc)
        raise HTTPException(status_code=502, detail="The Calibre library could not be read") from exc
    return {"status": "SUCCESS", "entries": [e.model_dump() for e in entries]}


@app.post("/providers/list", dependencies=[Depends(_require_internal_secret)])
async def list_provider_entries(req: IndexScanRequest):
    try:
        provider = build_provider(req.provider)
        entries = await provider.list_entries(path=req.path, recursive=req.recursive)

        # Cross-reference with RAG to set indexed status
        user_id = req.provider.settings.get("username", "admin")
        indexed_paths = set()

        async with get_client() as client:
            try:
                # Query RAG for all indexed paths for this user
                rag_resp = await client.get(
                    f"{RAG_SVC}/rag/indexed-paths?user_id={user_id}",
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if rag_resp.status == 200:
                    indexed_paths = set((await rag_resp.json()).get("paths", []))
            except Exception as e:
                log.warning(f"Failed to fetch indexed paths from RAG: {e}")

        # Map indexed status to entries
        result_entries = []
        for entry in entries:
            e_dict = entry.model_dump()
            e_dict["indexed"] = e_dict["path"] in indexed_paths
            result_entries.append(e_dict)

        return {"status": "SUCCESS", "count": len(result_entries), "entries": result_entries}
    except Exception as e:
        log.error(f"List failed: {e}")
        raise HTTPException(status_code=500, detail="Could not list that folder") from e

@app.post("/providers/fetch", dependencies=[Depends(_require_internal_secret)])
async def fetch_provider_file(req: ProviderFetchRequest):
    """Hand a document back as bytes to another service.

    The other side of this is an importer that has to parse the file itself --
    a Bible arriving as an EPUB or a PDF, for instance. Routing the bytes
    through this service rather than having the caller build its own WebDAV
    client is what keeps the Nextcloud credentials in one place; a second copy
    of that client is a second copy of the credentials to rotate.

    ``max_bytes`` is refused rather than truncated. A silently shortened EPUB
    looks to an importer like a complete one that happens to end early, and the
    failure surfaces much later as missing chapters.
    """
    try:
        provider = build_provider(req.provider)
        if req.max_bytes <= 0:
            raise HTTPException(
                status_code=422,
                detail="max_bytes has to be a positive number of bytes.",
            )

        payload = await provider.get_bytes(req.path)
        if payload is None:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"{req.provider.kind} could not read {req.path!r} as bytes. "
                    "Either the file is missing, the credentials are wrong, or "
                    "this provider cannot return binary content."
                ),
            )

        size = len(payload)
        if size > req.max_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"{req.path!r} is {size} bytes, over the {req.max_bytes} byte limit "
                    "for one fetch. Raise the limit if that file really is wanted."
                ),
            )

        return {
            "status": "SUCCESS",
            "path": req.path,
            "name": req.path.rsplit("/", 1)[-1],
            "size": size,
            "content_b64": base64.b64encode(payload).decode("ascii"),
        }
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Fetch failed for {req.path}: {e}")
        raise HTTPException(status_code=500, detail="Could not fetch that file") from e


@app.post("/providers/fetch/raw", dependencies=[Depends(_require_internal_secret)])
async def fetch_provider_file_raw(req: ProviderFetchRequest):
    """The same file as ``/providers/fetch``, as the bytes themselves.

    Base64 inside JSON costs a third again and has to be held whole by the
    caller; a 250 MB scanned concordance does not fit a small service that
    way. The caller writes this response to disk as it arrives.
    """
    provider = build_provider(req.provider)
    payload = await provider.get_bytes(req.path)
    if payload is None:
        raise HTTPException(status_code=502, detail=f"{req.provider.kind} could not read {req.path!r} as bytes.")
    if len(payload) > req.max_bytes:
        raise HTTPException(status_code=413, detail=f"{req.path!r} is {len(payload)} bytes, over the {req.max_bytes} byte limit.")
    return Response(content=payload, media_type="application/octet-stream")


@app.post("/providers/search", dependencies=[Depends(_require_internal_secret)])
async def search_provider(query: str = Query(...), req: IndexScanRequest = Body(...)):
    try:
        provider = build_provider(req.provider)
        # Scan root for shallow search (could be optimized)
        entries = await provider.list_entries(path=req.path, recursive=req.recursive)

        q_lower = query.lower()
        q_words = set(re.findall(r'\b\w+\b', q_lower))
        matches = []

        for e in entries:
            name_lower = e.name.lower()
            name_words = set(re.findall(r'\b\w+\b', name_lower))

            if q_lower in name_lower or (q_words & name_words):
                matches.append(e)
                if len(matches) >= 20:
                    break  # Limit

        return {"status": "SUCCESS", "matches": [e.model_dump() for e in matches]}
    except Exception as e:
        log.error(f"Provider search failed: {e}")
        return {"status": "ERROR", "matches": []}


@app.post("/providers/write", dependencies=[Depends(_require_internal_secret)])
async def write_provider_content(req: ProviderWriteRequest):
    try:
        import base64
        provider = build_provider(req.provider)

        content: str | bytes | None = req.content
        is_binary = False
        if req.content_b64:
            content = base64.b64decode(req.content_b64)
            is_binary = True

        if content is None:
            raise HTTPException(status_code=400, detail="Either content or content_b64 must be provided")

        result = await provider.write_content(
            req.path,
            content,
            create_parents=req.create_parents,
            verify=req.verify,
            is_binary=is_binary
        )
        return {"status": "SUCCESS", "result": result}
    except Exception as e:
        log.error(f"Provider write failed: {e}")
        raise HTTPException(status_code=500, detail="Could not write that file") from e


@app.post("/providers/mirror", dependencies=[Depends(_require_internal_secret)])
async def mirror_provider_directory(req: ProviderMirrorRequest):
    try:
        provider = build_provider(req.provider)
        upload_fn = getattr(provider, "upload_directory", None)
        if upload_fn is None:
            raise HTTPException(status_code=400, detail="Provider does not support directory mirroring")

        result = await upload_fn(req.remote_path, req.local_path, excludes=req.excludes)
        return {"status": "SUCCESS", "result": result}
    except Exception as e:
        log.error(f"Provider mirror failed: {e}")
        raise HTTPException(status_code=500, detail="Could not mirror those files") from e
