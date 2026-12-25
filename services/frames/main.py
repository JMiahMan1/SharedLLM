"""Frameo picture frame service.

A small internal service that pairs with Frameo digital frames and sends them
pictures through the ``unframeo`` CLI.  Every route requires the internal
secret (except /health).  The gateway is the only caller.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from services.common.secrets import secret_matches
from services.frames.images import MAX_BYTES, ImageValidationError, normalize_image_file, stream_upload_to_tempfile
from services.frames.store import QUEUE_MAX_AGE_S, QUEUE_RETRY_S, FrameStore
from services.frames.unframeo import (
    PAIR_TIMEOUT_S,
    SEND_TIMEOUT_S,
    forget_frame,
    is_code_refused,
    is_unreachable,
    pair_frame,
    send_picture,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
log = logging.getLogger("frames")

from services.common.central_log import install_central_logging  # noqa: E402

# This container is not given the stack's settings: it runs a foreign program and needs no encryption key.
install_central_logging(
    "frames", url=os.getenv("LOGGING_SVC_URL") or "http://logging:8006", secret=os.getenv("INTERNAL_SECRET"),
)

from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()

_START_TIME = time.time()
DATA_DIR = Path(os.getenv("FRAMES_DATA_DIR", "/data/frames"))
QUEUE_RETRY_SECONDS = int(os.getenv("FRAME_QUEUE_RETRY_S", str(QUEUE_RETRY_S)))
QUEUE_MAX_AGE_SECONDS = int(os.getenv("FRAME_QUEUE_MAX_AGE_S", str(QUEUE_MAX_AGE_S)))

store = FrameStore(DATA_DIR)
_worker_task: asyncio.Task | None = None


def _internal_secret() -> str:
    return os.getenv("INTERNAL_SECRET", "")


async def _queue_worker() -> None:
    """Retry queued pictures every few minutes until they are sent or expire."""
    # Small initial delay so startup doesn't race the network.
    await asyncio.sleep(5)
    while True:
        try:
            await _drain_queue_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("frames queue worker tick failed")
        await asyncio.sleep(max(30, QUEUE_RETRY_SECONDS))


async def _drain_queue_once() -> None:
    store.reap_expired(max_age_s=QUEUE_MAX_AGE_SECONDS)
    items = store.queue_due_items(max_age_s=QUEUE_MAX_AGE_SECONDS)
    # A frame that is off must not delay other frames in this round.
    unreachable_frames: set[str] = set()
    for item in items:
        if item.frame_id in unreachable_frames:
            continue
        frame = store.get_frame(item.frame_id)
        if frame is None:
            store.remove_queue_item(item.frame_id, item.id)
            continue
        cfg = store.config_path(item.frame_id)
        if not cfg.exists():
            # No key/config anymore; cannot send.
            store.record_result(item.frame_id, result="The frame is no longer paired.", error="not paired", confirmed=False)
            store.remove_queue_item(item.frame_id, item.id)
            continue
        image_path = Path(item.image_path)
        if not image_path.exists():
            store.remove_queue_item(item.frame_id, item.id)
            continue
        item.attempts += 1
        item.last_attempt_at = time.time()
        store.update_queue_item(item)
        result = await send_picture(
            config_path=cfg,
            frame_id=frame.id,
            image_path=image_path,
            caption=item.caption,
            timeout_s=SEND_TIMEOUT_S,
        )
        store.ensure_config_mode(item.frame_id)
        if result.ok:
            store.remove_queue_item(item.frame_id, item.id)
            store.record_result(
                item.frame_id,
                result="Picture delivered to the frame.",
                error="",
                confirmed=True,
                sent=True,
            )
            log.info("queued picture delivered frame_id=%s item_id=%s", item.frame_id, item.id)
        elif is_unreachable(result):
            item.last_error = "The frame could not be reached."
            store.update_queue_item(item)
            store.record_result(
                item.frame_id,
                result="Waiting for the frame to come online.",
                error=item.last_error,
                confirmed=False,
            )
            unreachable_frames.add(item.frame_id)
            log.info("queued picture still waiting frame_id=%s item_id=%s", item.frame_id, item.id)
        else:
            # A non-reachability failure (e.g. permission) is unlikely to heal by
            # waiting, but keep the message clear and stop retrying this item.
            item.last_error = "The frame did not accept this picture."
            store.update_queue_item(item)
            store.record_result(
                item.frame_id,
                result=item.last_error,
                error=item.last_error,
                confirmed=False,
            )
            store.remove_queue_item(item.frame_id, item.id)
            log.warning("queued picture failed permanently frame_id=%s item_id=%s rc=%s", item.frame_id, item.id, result.returncode)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker_task
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    store.reap_expired(max_age_s=QUEUE_MAX_AGE_SECONDS)
    _worker_task = asyncio.create_task(_queue_worker(), name="frames-queue-worker")
    log.info("frames service ready data_dir=%s", DATA_DIR)
    try:
        yield
    finally:
        if _worker_task is not None:
            _worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await _worker_task
            _worker_task = None


app = FastAPI(title="Jarvis Frames Service", lifespan=lifespan)


@app.middleware("http")
async def require_internal_secret_middleware(request: Request, call_next):
    if request.url.path.rstrip("/") in ("/health", ""):
        return await call_next(request)
    if not secret_matches(request.headers.get("X-Internal-Secret"), _internal_secret()):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    return await call_next(request)


@app.get("/health")
async def health():
    return {"service": "frames", "status": "ok", "uptime_s": round(time.time() - _START_TIME, 1)}


def _frame_or_404(frame_id: str):
    frame = store.get_frame(frame_id)
    if frame is None:
        raise HTTPException(status_code=404, detail="No such frame")
    return frame


@app.get("/frames")
async def list_frames():
    return {"frames": [f.public() for f in store.list_frames()]}


@app.post("/frames")
async def pair(request: Request):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="A name and the code shown on the frame are needed.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="A name and the code shown on the frame are needed.")
    name = str(payload.get("name") or "").strip()
    code = "".join(ch for ch in str(payload.get("code") or "") if ch not in " -")
    if not name:
        raise HTTPException(status_code=400, detail="A frame name is required.")
    if not (code.isdigit() and len(code) == 8):
        raise HTTPException(status_code=400, detail="The pairing code must be 8 digits (as shown on the frame).")

    try:
        rec = store.create_frame(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    cfg = store.config_path(rec.id)
    # -frame uses the stable frame id (never the display name) so renames do not break sends.
    result = await pair_frame(config_path=cfg, frame_id=rec.id, code=code, timeout_s=PAIR_TIMEOUT_S)
    store.ensure_config_mode(rec.id)

    if not result.ok:
        # Remove the half-created record/config so a bad code can be retried cleanly.
        with suppress(Exception):
            store.delete_frame(rec.id)
        if is_code_refused(result):
            raise HTTPException(status_code=400, detail="That code was not accepted. Check the code on the frame and try again.")
        if result.timed_out or is_unreachable(result):
            raise HTTPException(status_code=504, detail="The frame did not answer. Make sure it is on and showing the pairing code, then try again.")
        raise HTTPException(status_code=502, detail="The frame could not be paired right now. Please try again.")

    rec = store.mark_paired(rec.id)
    log.info("frame paired frame_id=%s", rec.id)
    return {"frame": rec.public()}


@app.patch("/frames/{frame_id}")
async def rename(frame_id: str, request: Request):
    _frame_or_404(frame_id)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="A new name is required.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="A new name is required.")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="A new name is required.")
    try:
        rec = store.rename_frame(frame_id, name)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such frame") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"frame": rec.public()}


@app.delete("/frames/{frame_id}")
async def forget(frame_id: str):
    frame = _frame_or_404(frame_id)
    # Best-effort: ask unframeo to forget (local config change). Ignore failure;
    # we still remove our own record and key file.
    cfg = store.config_path(frame_id)
    if cfg.exists():
        with suppress(Exception):
            await forget_frame(config_path=cfg, frame_id=frame.id)
    try:
        store.delete_frame(frame_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such frame") from None
    log.info("frame forgotten frame_id=%s", frame_id)
    return {"status": "deleted", "id": frame_id}


@app.get("/frames/{frame_id}/queue")
async def queue(frame_id: str):
    _frame_or_404(frame_id)
    items = store.list_queue(frame_id)
    return {"frame_id": frame_id, "items": [i.public() for i in items]}


def _caption_from_request(caption: str | None, form_caption: str | None) -> str:
    cap = (caption if caption is not None else form_caption) or ""
    cap = " ".join(str(cap).split()).strip()
    if len(cap) > 300:
        cap = cap[:300]
    return cap


async def _read_image_upload(request: Request) -> tuple[Path, str]:
    """Stream the upload to a temp file (max 30 MB).

    Accepts a raw image body (the gateway sends this).  Multipart uploads are
    rejected so the size cap is enforced while the bytes are received.
    Returns (temp_path, caption_from_form).
    """
    ctype = (request.headers.get("content-type") or "").lower()
    if ctype.startswith("multipart/form-data"):
        raise ImageValidationError("Send the picture as a raw image body (caption as a query parameter).")

    # Raw image body, streamed to a temp file with a hard size cap.
    return await stream_upload_to_tempfile(request.stream(), max_bytes=MAX_BYTES), ""


@app.post("/frames/{frame_id}/pictures")
async def send_frame_picture(
    frame_id: str,
    request: Request,
    caption: str | None = None,
):
    frame = _frame_or_404(frame_id)
    cfg = store.config_path(frame_id)
    if not cfg.exists() or frame.paired_at is None:
        raise HTTPException(status_code=409, detail="This frame is not paired yet.")

    raw_path: Path | None = None
    normalized = None
    form_caption = ""
    try:
        raw_path, form_caption = await _read_image_upload(request)
        normalized = await asyncio.to_thread(normalize_image_file, raw_path)
    except ImageValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    finally:
        if raw_path is not None:
            with suppress(Exception):
                raw_path.unlink()

    cap = _caption_from_request(caption, form_caption)
    assert normalized is not None
    try:
        result = await send_picture(
            config_path=cfg,
            frame_id=frame.id,
            image_path=normalized.path,
            caption=cap,
            timeout_s=SEND_TIMEOUT_S,
        )
        store.ensure_config_mode(frame_id)
    except Exception:
        with suppress(Exception):
            normalized.path.unlink()
        raise

    if result.ok:
        store.record_result(frame_id, result="Picture delivered to the frame.", error="", confirmed=True, sent=True)
        with suppress(Exception):
            normalized.path.unlink()
        return {
            "status": "sent",
            "confirmed": True,
            "message": "The frame confirmed the picture was received.",
            "frame_id": frame_id,
        }

    if is_unreachable(result):
        # Queue for retry. Move the normalized file into the queue store.
        image_bytes = normalized.path.read_bytes()
        with suppress(Exception):
            normalized.path.unlink()
        item = store.enqueue(frame_id, caption=cap, image_bytes=image_bytes, ext=normalized.extension)
        store.record_result(
            frame_id,
            result="Waiting for the frame to come online.",
            error="The frame could not be reached.",
            confirmed=False,
        )
        return JSONResponse(
            status_code=202,
            content={
                "status": "queued",
                "confirmed": False,
                "message": "The frame could not be reached right now. The picture was saved and will be sent again automatically for up to 3 days.",
                "frame_id": frame_id,
                "queue_item_id": item.id,
            },
        )

    # Not unreachable but failed (permission/protocol/etc.). Do not queue blindly.
    with suppress(Exception):
        normalized.path.unlink()
    store.record_result(frame_id, result="The frame did not accept this picture.", error="send failed", confirmed=False)
    raise HTTPException(status_code=502, detail="The frame did not accept this picture right now. Please try again.")
