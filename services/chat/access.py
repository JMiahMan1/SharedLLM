"""Family chat access policy built on the shared chat library.

This module is the family-chat-side binding: it defines the family chat scope
and a policy that maps family roles to neutral chat capabilities. The shared
library itself knows nothing about family chat.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.common.chat_lib import AccessDecision, Actor, BoundChat, Permission, Policy, Scope

# Family chat owns these namespaces. They are intentionally different from any
# other chat scope (e.g. the private couple chat).
FAMILY_CHAT_SCOPE = Scope(
    name="family-chat",
    storage_namespace="chat-service:sqlite",
    key_namespace="chat-service:none",
)

# Family roles as they arrive from the gateway. Kept here (product side), not in
# the shared library.
PARENT_ROLES = frozenset({"father", "mother", "parent", "admin"})
CHILD_ROLES = frozenset({"child", "teen"})
GUEST_ROLES = frozenset({"guest"})


def _family_role(actor: Actor) -> str:
    return str(actor.attributes.get("family_role") or "").strip().lower()


def _is_parent(actor: Actor) -> bool:
    return _family_role(actor) in PARENT_ROLES


def _is_guest(actor: Actor) -> bool:
    return _family_role(actor) in GUEST_ROLES


def _membership_role(actor: Actor) -> str:
    return str(actor.attributes.get("membership_role") or "").strip().lower()


class FamilyChatPolicy(Policy):
    """Permission policy for the household family chat.

    Decisions are based on the actor's family role and room membership role.
    The policy is bound to the family chat scope by ``bound_family_chat``.
    """

    def allows(
        self,
        actor: Actor,
        permission: Permission,
        *,
        scope: Scope,
        resource: Mapping[str, Any] | None = None,
    ) -> AccessDecision:
        if scope != FAMILY_CHAT_SCOPE:
            return AccessDecision.deny(permission, reason="wrong scope")
        if not _family_role(actor):
            return AccessDecision.deny(permission, reason="family role required")

        resource = resource or {}
        kind = str(resource.get("kind") or "")
        is_member = bool(resource.get("is_member"))
        membership_role = _membership_role(actor)

        if permission == Permission.CREATE_CONVERSATION:
            if _is_guest(actor):
                return AccessDecision.deny(permission, reason="guests cannot create conversations")
            return AccessDecision.allow(permission)

        if permission in (Permission.READ_MESSAGES, Permission.SEND_MESSAGE):
            if not is_member:
                return AccessDecision.deny(permission, reason="not a member")
            return AccessDecision.allow(permission)

        if permission == Permission.EDIT_OWN_MESSAGE:
            if not is_member:
                return AccessDecision.deny(permission, reason="not a member")
            if str(resource.get("sender") or "") != actor.subject_id:
                return AccessDecision.deny(permission, reason="not the sender")
            return AccessDecision.allow(permission)

        if permission == Permission.DELETE_OWN_MESSAGE:
            if not is_member:
                return AccessDecision.deny(permission, reason="not a member")
            if str(resource.get("sender") or "") != actor.subject_id:
                return AccessDecision.deny(permission, reason="not the sender")
            return AccessDecision.allow(permission)

        if permission == Permission.DELETE_ANY_MESSAGE:
            if not is_member:
                return AccessDecision.deny(permission, reason="not a member")
            if membership_role == "admin" or _is_parent(actor):
                return AccessDecision.allow(permission)
            return AccessDecision.deny(permission, reason="admin required")

        if permission == Permission.MANAGE_MEMBERS:
            if kind == "dm":
                return AccessDecision.deny(permission, reason="direct messages have fixed members")
            if _is_guest(actor):
                return AccessDecision.deny(permission, reason="guests cannot manage members")
            if not is_member:
                return AccessDecision.deny(permission, reason="not a member")
            if membership_role != "admin":
                return AccessDecision.deny(permission, reason="admin required")
            return AccessDecision.allow(permission)

        # Calls/drop-in are not handled by family chat yet (chat first).
        return AccessDecision.deny(permission, reason="not available in this scope")


def bound_family_chat(*, storage: Any, key_store: Any = None) -> BoundChat[Any, Any]:
    """Return a BoundChat wired to the family chat scope."""
    return BoundChat(
        scope=FAMILY_CHAT_SCOPE,
        policy=FamilyChatPolicy(),
        storage=storage,
        key_store=key_store,
    )
