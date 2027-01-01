"""Real product bindings on top of the shared chat library.

Proves Beloved/private chat and family chat use the same library while keeping
separate storage, keys and permissions.
"""

from __future__ import annotations

import pytest

from services.chat.access import FAMILY_CHAT_SCOPE, bound_family_chat
from services.common.chat_lib import Actor, Permission, ScopeBindingError, assert_separate_scopes
from services.gateway.private_chat_access import PRIVATE_CHAT_SCOPE, bound_private_chat


def test_family_and_private_scopes_are_separate():
    assert_separate_scopes(FAMILY_CHAT_SCOPE, PRIVATE_CHAT_SCOPE)


def test_bound_contexts_use_different_storage_and_keys():
    family = bound_family_chat(storage={"db": "family.sqlite"}, key_store={"kind": "none"})
    private = bound_private_chat(storage={"dir": "/data/private_chat"}, key_store={"kind": "e2ee"})

    assert family.storage is not private.storage
    assert family.key_store is not private.key_store
    assert family.scope.storage_namespace != private.scope.storage_namespace
    assert family.scope.key_namespace != private.scope.key_namespace


def test_family_and_private_permissions_are_independent():
    family = bound_family_chat(storage=object(), key_store=object())
    private = bound_private_chat(storage=object(), key_store=object())

    parent = Actor(subject_id="sam", attributes={"family_role": "father", "membership_role": "admin"})
    child = Actor(subject_id="kid", attributes={"family_role": "child", "membership_role": "member"})

    # Family chat allows a parent member to read/send in a room they belong to.
    family_resource = {"kind": "group", "is_member": True, "sender": "sam"}
    assert family.authorize(parent, Permission.READ_MESSAGES, resource=family_resource).allowed is True
    assert family.authorize(parent, Permission.SEND_MESSAGE, resource=family_resource).allowed is True

    # Private chat allows a parent participant but rejects a child role entirely.
    private_resource = {"participants": ["sam", "alex"]}
    assert private.authorize(parent, Permission.READ_MESSAGES, resource=private_resource).allowed is True
    assert private.authorize(parent, Permission.SEND_MESSAGE, resource=private_resource).allowed is True
    assert private.authorize(child, Permission.READ_MESSAGES, resource=private_resource).allowed is False
    assert private.authorize(child, Permission.SEND_MESSAGE, resource=private_resource).allowed is False

    # A non-participant parent is denied private-chat access.
    outsider = Actor(subject_id="other", attributes={"family_role": "mother"})
    assert private.authorize(outsider, Permission.READ_MESSAGES, resource=private_resource).allowed is False

    # A child cannot manage members in family chat (admin required).
    child_resource = {"kind": "group", "is_member": True, "sender": "kid"}
    assert family.authorize(child, Permission.MANAGE_MEMBERS, resource=child_resource).allowed is False
    assert family.authorize(parent, Permission.MANAGE_MEMBERS, resource=family_resource).allowed is True

    # Private chat never grants "delete any message".
    assert private.authorize(parent, Permission.DELETE_ANY_MESSAGE, resource=private_resource).allowed is False


def test_family_context_rejects_private_scope_resource():
    family = bound_family_chat(storage=object(), key_store=object())
    private = bound_private_chat(storage=object(), key_store=object())
    actor = Actor(subject_id="sam", attributes={"family_role": "father", "membership_role": "admin"})

    with pytest.raises(ScopeBindingError):
        family.authorize(actor, Permission.READ_MESSAGES, resource_scope=private.scope)

    # And the policy itself refuses the wrong scope.
    decision = family.policy.allows(actor, Permission.READ_MESSAGES, scope=private.scope, resource={"is_member": True})
    assert decision.allowed is False
    assert decision.reason == "wrong scope"


def test_private_chat_only_sender_can_edit_or_delete_own_message():
    private = bound_private_chat(storage=object(), key_store=object())
    owner = Actor(subject_id="sam", attributes={"family_role": "father"})
    other_participant = Actor(subject_id="alex", attributes={"family_role": "mother"})
    resource = {"participants": ["sam", "alex"], "sender": "sam"}

    assert private.authorize(owner, Permission.EDIT_OWN_MESSAGE, resource=resource).allowed is True
    assert private.authorize(owner, Permission.DELETE_OWN_MESSAGE, resource=resource).allowed is True

    denied_edit = private.authorize(other_participant, Permission.EDIT_OWN_MESSAGE, resource=resource)
    denied_delete = private.authorize(other_participant, Permission.DELETE_OWN_MESSAGE, resource=resource)

    assert denied_edit.allowed is False
    assert denied_edit.reason == "not the sender"
    assert denied_delete.allowed is False
    assert denied_delete.reason == "not the sender"


def test_private_chat_denies_when_participants_missing():
    private = bound_private_chat(storage=object(), key_store=object())
    parent = Actor(subject_id="sam", attributes={"family_role": "father"})

    # Fail closed: without a confirmed participant list, no one gets access.
    for resource in (None, {}, {"conversation_id": "c1"}):
        for permission in (
            Permission.READ_MESSAGES,
            Permission.SEND_MESSAGE,
            Permission.CREATE_CONVERSATION,
            Permission.START_CALL,
            Permission.JOIN_CALL,
            Permission.END_CALL,
            Permission.OFFER_DROP_IN,
            Permission.ACCEPT_DROP_IN,
        ):
            decision = private.authorize(parent, permission, resource=resource)
            assert decision.allowed is False, (permission, resource)
            assert decision.reason == "participants required"
