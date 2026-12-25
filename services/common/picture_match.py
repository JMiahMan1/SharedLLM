"""Is this the picture we have seen before? The same picture arrives again re-sent, resized or saved
at another quality, so its bytes differ while it looks the same.

A picture's "look" is a tiny colour copy of it. Two looks are the same picture only when every part
agrees: one changed word in a screenshot or one other face makes a part differ, and then it is another
picture. When in doubt the answer is no. A cropped or edited picture is another picture too.
"""
from __future__ import annotations

import base64
import binascii
import io

SIDE = 32
#: How far (of 255) the average colour may be off, over the whole picture and in its worst part.
MEAN_OFF = 3.0
WORST_OFF = 14
SHAPE_OFF = 0.02
MAX_PIXELS = 40_000_000


def look_of(image_b64: str) -> str | None:
    """The look of an encoded picture as text, or None when it cannot be read."""
    from PIL import Image, ImageOps

    try:
        data = base64.b64decode(image_b64.split(",", 1)[-1].strip(), validate=True)
        with Image.open(io.BytesIO(data)) as picture:
            if picture.width * picture.height > MAX_PIXELS:
                return None
            upright = ImageOps.exif_transpose(picture).convert("RGB")
            small = upright.resize((SIDE, SIDE), Image.Resampling.BOX)
            return f"{upright.width}x{upright.height}:{base64.b64encode(small.tobytes()).decode()}"
    except (binascii.Error, ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        return None


def same_picture(one: str, other: str) -> bool:
    """Whether two looks are the same picture."""
    try:
        (size_a, a), (size_b, b) = (look.split(":", 1) for look in (one, other))
        shape_a, shape_b = (int(w) / int(h) for w, h in (s.split("x") for s in (size_a, size_b)))
        cells_a, cells_b = base64.b64decode(a), base64.b64decode(b)
    except (ValueError, ZeroDivisionError):
        return False
    if len(cells_a) != len(cells_b) or not cells_a or abs(shape_a / shape_b - 1) > SHAPE_OFF:
        return False
    off = [abs(x - y) for x, y in zip(cells_a, cells_b, strict=True)]
    return max(off) <= WORST_OFF and sum(off) / len(off) <= MEAN_OFF
