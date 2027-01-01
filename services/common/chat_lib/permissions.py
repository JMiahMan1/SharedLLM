"""Neutral permission model for chat, calls and drop-in.

The library defines capabilities and the decision shape. Each product supplies
its own policy that decides what an actor may do in its scope. The library
never encodes product roles or identities.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from services.common.chat_lib.scope import Scope


class Permission(StrEnum):
    """A capability the library can ask a policy about.

    Chat comes first. Call and drop-in permissions are named now so the same
    policy surface covers the full library without redesign.
    """

    # Chat
    READ_MESSAGES = "chat.read_messages"
    SEND_MESSAGE = "chat.send_message"
    EDIT_OWN_MESSAGE = "chat.edit_own_message"
    DELETE_OWN_MESSAGE = "chat.delete_own_message"
    DELETE_ANY_MESSAGE = "chat.delete_any_message"
    MANAGE_MEMBERS = "chat.manage_members"
    CREATE_CONVERSATION = "chat.create_conversation"

    # Calls (voice / video) - built on top of the same scope+policy model.
    START_CALL = "calls.start"
    JOIN_CALL = "calls.join"
    END_CALL = "calls.end"

    # Drop-in - explicit, separately granted capability.
    OFFER_DROP_IN = "dropin.offer"
    ACCEPT_DROP_IN = "dropin.accept"


@dataclass(frozen=True)
class Actor:
    """Who is asking to do something.

    ``subject_id`` is an opaque stable identifier (a username, device id, ...).
    ``attributes`` carry product-defined facts (roles, age band, device trust)
    that only the product's policy understands.
    """

    subject_id: str
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        subject = str(self.subject_id or "").strip()
        if not subject:
            raise ValueError("actor subject_id must not be empty")
        object.__setattr__(self, "subject_id", subject)
        object.__setattr__(self, "attributes", dict(self.attributes))


@dataclass(frozen=True)
class AccessDecision:
    """The result of a permission check."""

    allowed: bool
    permission: Permission
    reason: str = ""

    @classmethod
    def allow(cls, permission: Permission, reason: str = "allowed") -> AccessDecision:
        return cls(allowed=True, permission=permission, reason=reason)

    @classmethod
    def deny(cls, permission: Permission, reason: str = "denied") -> AccessDecision:
        return cls(allowed=False, permission=permission, reason=reason)


@runtime_checkable
class Policy(Protocol):
    """A product-supplied permission policy.

    Implementations decide based on their own rules and storage. They must not
    consult or mutate any other scope.
    """

    def allows(
        self,
        actor: Actor,
        permission: Permission,
        *,
        scope: Scope,
        resource: Mapping[str, Any] | None = None,
    ) -> AccessDecision:
        ...
