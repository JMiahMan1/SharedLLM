"""A bound chat context: scope + policy + storage + keys as one unit.

The point is structural separation. A product builds one bound context per
scope and routes all operations through it. The library refuses to authorize or
address a resource that belongs to a different scope.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from services.common.chat_lib.chat import ConversationRef
from services.common.chat_lib.permissions import AccessDecision, Actor, Permission, Policy
from services.common.chat_lib.scope import Scope, assert_same_scope

StorageT = TypeVar("StorageT")
KeyStoreT = TypeVar("KeyStoreT")


@dataclass(frozen=True)
class BoundChat(Generic[StorageT, KeyStoreT]):
    """One isolated chat/call/drop-in context.

    ``storage`` and ``key_store`` are opaque handles owned by the product (a DB
    session factory, a file-store root, a key manager...). They are kept
    together with the scope so callers cannot accidentally pair a policy from
    one scope with storage or keys from another.
    """

    scope: Scope
    policy: Policy
    storage: StorageT
    key_store: KeyStoreT

    def authorize(
        self,
        actor: Actor,
        permission: Permission,
        *,
        resource: Mapping[str, Any] | None = None,
        resource_scope: Scope | None = None,
    ) -> AccessDecision:
        if resource_scope is not None:
            assert_same_scope(self.scope, resource_scope, operation=f"authorize {permission.value}")
        return self.policy.allows(actor, permission, scope=self.scope, resource=resource)

    def ensure_conversation(self, conversation: ConversationRef) -> None:
        conversation.assert_scope(self.scope, operation="conversation access")

    def describe(self) -> dict[str, Any]:
        """Non-secret description for diagnostics/tests."""
        return {
            "scope": self.scope.name,
            "storage_namespace": self.scope.storage_namespace,
            "key_namespace": self.scope.key_namespace,
        }
