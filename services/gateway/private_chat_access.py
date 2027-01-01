"""Private couple-chat access policy built on the shared chat library.

This module is the private-chat-side binding. It defines the private chat scope
and a policy that limits access to the two participants of a chat. The shared
library itself knows nothing about private chat or Beloved.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.common.chat_lib import AccessDecision, Actor, BoundChat, Permission, Policy, Scope

# Private chat owns these namespaces. They are intentionally different from the
# family chat scope.
PRIVATE_CHAT_SCOPE = Scope(
    name="private-chat",
    storage_namespace="gateway:private_chat_store",
    key_namespace="gateway:private_chat_e2ee",
)

ALLOWED_ROLES = frozenset({"father", "mother"})


class PrivateChatPolicy(Policy):
    """Permission policy for an end-to-end encrypted two-person chat.

    The resource may carry ``participants`` (a collection of subject ids). When
    present, the actor must be one of them.
    """

    def allows(
        self,
        actor: Actor,
        permission: Permission,
        *,
        scope: Scope,
        resource: Mapping[str, Any] | None = None,
    ) -> AccessDecision:
        if scope != PRIVATE_CHAT_SCOPE:
            return AccessDecision.deny(permission, reason="wrong scope")

        role = str(actor.attributes.get("family_role") or "").strip().lower()
        if role not in ALLOWED_ROLES:
            return AccessDecision.deny(permission, reason="not a participant role")

        resource = resource or {}
        participants = resource.get("participants")
        if participants is None:
            return AccessDecision.deny(permission, reason="participants required")
        allowed = {str(p).strip().lower() for p in participants if str(p).strip()}
        if actor.subject_id.strip().lower() not in allowed:
            return AccessDecision.deny(permission, reason="not a participant")

        if permission in (
            Permission.READ_MESSAGES,
            Permission.SEND_MESSAGE,
            Permission.CREATE_CONVERSATION,
        ):
            return AccessDecision.allow(permission)

        if permission in (Permission.EDIT_OWN_MESSAGE, Permission.DELETE_OWN_MESSAGE):
            sender = str(resource.get("sender") or "").strip().lower()
            if not sender or sender != actor.subject_id.strip().lower():
                return AccessDecision.deny(permission, reason="not the sender")
            return AccessDecision.allow(permission)

        if permission == Permission.DELETE_ANY_MESSAGE:
            # Private chat has no room-admin concept; only own-message deletion.
            return AccessDecision.deny(permission, reason="only own messages")

        if permission == Permission.MANAGE_MEMBERS:
            return AccessDecision.deny(permission, reason="fixed participants")

        # Calls/drop-in are future capabilities on the same scope.
        if permission in (Permission.START_CALL, Permission.JOIN_CALL, Permission.END_CALL,
                          Permission.OFFER_DROP_IN, Permission.ACCEPT_DROP_IN):
            return AccessDecision.allow(permission)

        return AccessDecision.deny(permission, reason="not available in this scope")


def bound_private_chat(*, storage: Any, key_store: Any = None) -> BoundChat[Any, Any]:
    """Return a BoundChat wired to the private chat scope."""
    return BoundChat(
        scope=PRIVATE_CHAT_SCOPE,
        policy=PrivateChatPolicy(),
        storage=storage,
        key_store=key_store,
    )
