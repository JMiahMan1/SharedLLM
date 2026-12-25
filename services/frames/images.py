"""Image validation and normalization for Frameo uploads.

Rules (from the task brief):
- stream the body to a temporary file
- at most 30 MB
- JPEG, PNG or WebP by content and not by name
- turned upright
- longest side at most 2048 px
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

MAX_BYTES = 30 * 1024 * 1024
MAX_SIDE = 2048

# (magic prefix, kind, extension, pillow_format)
_SIGNATURES: list[tuple[bytes, str, str, str]] = [
    (b"\xff\xd8\xff", "image/jpeg", "jpg", "JPEG"),
    (b"\x89PNG\r\n\x1a\n", "image/png", "png", "PNG"),
]


def _detect_kind(head: bytes) -> tuple[str, str, str] | None:
    for sig, kind, ext, fmt in _SIGNATURES:
        if head.startswith(sig):
            return kind, ext, fmt
    # WebP: RIFF....WEBP
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", "webp", "WEBP"
    return None


@dataclass
class NormalizedImage:
    path: Path
    content_type: str
    extension: str
    size_bytes: int


class ImageValidationError(ValueError):
    pass


def _sniff_file(path: Path) -> tuple[str, str, str]:
    with path.open("rb") as fh:
        head = fh.read(16)
    detected = _detect_kind(head)
    if not detected:
        raise ImageValidationError("Only JPEG, PNG and WebP pictures are accepted.")
    return detected


async def stream_upload_to_tempfile(stream, *, max_bytes: int = MAX_BYTES) -> Path:
    """Stream an async byte iterator/chunked upload to a temp file."""
    fd, name = tempfile.mkstemp(prefix="frameo-upload-", suffix=".bin")
    path = Path(name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            async for chunk in stream:
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ImageValidationError("This picture is too large. The limit is 30 MB.")
                fh.write(chunk)
        if total == 0:
            raise ImageValidationError("No picture was received.")
        return path
    except Exception:
        try:
            path.unlink()
        except Exception:
            pass
        raise


def normalize_image_file(src: Path, *, max_side: int = MAX_SIDE) -> NormalizedImage:
    """Validate by content, turn upright, cap the longest side, write a temp file."""
    content_type, ext, fmt = _sniff_file(src)
    try:
        with Image.open(src) as im:
            # Verify it's a real image of the detected family.
            im.verify()
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            # cap longest side
            w, h = im.size
            longest = max(w, h)
            if longest > max_side:
                scale = max_side / float(longest)
                new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
                im = im.resize(new_size, Image.LANCZOS)

            save_kwargs: dict = {}
            out_ext = ext
            out_fmt = fmt
            out_type = content_type
            if fmt == "JPEG":
                # JPEG can't store alpha/palette safely.
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                save_kwargs.update({"quality": 92, "optimize": True})
            elif fmt == "PNG":
                # preserve alpha if present
                if im.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    im = im.convert("RGBA")
                save_kwargs.update({"optimize": True})
            elif fmt == "WEBP":
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
                save_kwargs.update({"quality": 92, "method": 4})

            fd, name = tempfile.mkstemp(prefix="frameo-ready-", suffix=f".{out_ext}")
            out_path = Path(name)
            try:
                with os.fdopen(fd, "wb") as fh:
                    im.save(fh, format=out_fmt, **save_kwargs)
            except Exception:
                try:
                    out_path.unlink()
                except Exception:
                    pass
                raise
    except ImageValidationError:
        raise
    except Exception as exc:
        raise ImageValidationError("This picture could not be read. Please choose a JPEG, PNG or WebP image.") from exc

    size = out_path.stat().st_size
    if size <= 0:
        try:
            out_path.unlink()
        except Exception:
            pass
        raise ImageValidationError("This picture could not be prepared for the frame.")
    return NormalizedImage(path=out_path, content_type=out_type, extension=out_ext, size_bytes=size)
