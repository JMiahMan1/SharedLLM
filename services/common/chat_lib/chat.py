"""Neutral chat primitives.

These types describe chat concepts without naming any product. They are small on
purpose: real storage and transport stay in the product that owns the scope.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from services.common.chat_lib.scope import Scope, assert_same_scope


class ConversationKind(StrEnum):
    DIRECT = "direct"
    GROUP = "group"


class MessageKind(StrEnum):
    TEXT = "text"
    SYSTEM = "system"
    IMAGE = "image"
    FILE = "file"
    VOICE = "voice"
    CARD = "card"


@dataclass(frozen=True)
class ConversationRef:
    """A conversation identifier bound to a scope."""

    scope: Scope
    conversation_id: str

    def __post_init__(self) -> None:
        cid = str(self.conversation_id or "").strip()
        if not cid:
            raise ValueError("conversation_id must not be empty")
        object.__setattr__(self, "conversation_id", cid)

    def assert_scope(self, scope: Scope, *, operation: str) -> None:
        assert_same_scope(scope, self.scope, operation=operation)


@dataclass(frozen=True)
class MessageDraft:
    """A message to be sent, scoped before it reaches storage."""

    conversation: ConversationRef
    sender_id: str
    kind: MessageKind = MessageKind.TEXT
    body: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        sender = str(self.sender_id or "").strip()
        if not sender:
            raise ValueError("sender_id must not be empty")
        object.__setattr__(self, "sender_id", sender)
        object.__setattr__(self, "metadata", dict(self.metadata))
