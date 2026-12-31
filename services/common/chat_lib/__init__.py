"""Shared library for chat, calls and drop-in.

This package holds the domain-neutral building blocks that any chat-like
feature can use. It knows nothing about any product surface: callers supply
their own scope, storage, keys and permission policy.

Chat comes first; calls and drop-in share the same scope/permission model so
they can grow on top without learning about each other.
"""

from services.common.chat_lib.bound import BoundChat
from services.common.chat_lib.calls import CallKind
from services.common.chat_lib.chat import ConversationKind, ConversationRef, MessageDraft, MessageKind
from services.common.chat_lib.dropin import DropInKind
from services.common.chat_lib.permissions import AccessDecision, Actor, Permission, Policy
from services.common.chat_lib.scope import (
    Scope,
    ScopeBindingError,
    assert_same_scope,
    assert_separate_scopes,
)

__all__ = [
    "AccessDecision",
    "Actor",
    "BoundChat",
    "CallKind",
    "ConversationKind",
    "ConversationRef",
    "DropInKind",
    "MessageDraft",
    "MessageKind",
    "Permission",
    "Policy",
    "Scope",
    "ScopeBindingError",
    "assert_same_scope",
    "assert_separate_scopes",
]
