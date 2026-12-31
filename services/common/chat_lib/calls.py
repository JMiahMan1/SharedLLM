"""Neutral call primitives (voice / video).

Chat is implemented first; this module defines the shared call vocabulary so the
same scope and permission model extends to calls without knowing about any
product.
"""

from __future__ import annotations

from enum import StrEnum


class CallKind(StrEnum):
    VOICE = "voice"
    VIDEO = "video"
