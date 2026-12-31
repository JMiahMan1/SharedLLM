"""Neutral drop-in primitives.

Drop-in is a distinct capability from a normal call. It uses the same scope and
permission model but is modeled separately so products can grant it explicitly.
"""

from __future__ import annotations

from enum import StrEnum


class DropInKind(StrEnum):
    AUDIO = "audio"
    VIDEO = "video"
