"""Shared chat/calls/drop-in library: separation and neutrality.

The shared parts must know nothing about Beloved or family chat. Each product
binds its own scope, storage, keys and permissions.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from services.common.chat_lib import (
    AccessDecision,
    Actor,
    BoundChat,
    CallKind,
    ConversationKind,
    ConversationRef,
    DropInKind,
    MessageDraft,
    MessageKind,
    Permission,
    Scope,
    ScopeBindingError,
    assert_separate_scopes,
)


# --- Neutrality ---------------------------------------------------------------


FORBIDDEN_TERMS = (
    "beloved",
    "family",
    "nextcloud",
    "talk",
    "mother",
    "father",
    "jarvis",
)


def test_shared_library_knows_nothing_about_beloved_or_family():
    lib_dir = Path(__file__).resolve().parents[1] / "chat_lib"
    sources = sorted(lib_dir.glob("*.py"))
    assert sources, "chat_lib package must exist"
    for path in sources:
        text = path.read_text(encoding="utf-8").lower()
        for term in FORBIDDEN_TERMS:
            assert term not in text, f"shared library {path.name} mentions {term!r}"


# --- Separation ---------------------------------------------------------------


def test_separate_scopes_cannot_share_storage_or_keys():
    beloved = Scope(name="beloved", storage_namespace="store:beloved", key_namespace="keys:beloved")
    family = Scope(name="family", storage_namespace="store:family", key_namespace="keys:family")
    assert_separate_scopes(beloved, family)


def test_same_storage_namespace_is_rejected():
    a = Scope(name="a", storage_namespace="store:shared", key_namespace="keys:a")
    b = Scope(name="b", storage_namespace="store:shared", key_namespace="keys:b")
    with pytest.raises(ScopeBindingError, match="share a storage namespace"):
        assert_separate_scopes(a, b)


def test_same_key_namespace_is_rejected():
    a = Scope(name="a", storage_namespace="store:a", key_namespace="keys:shared")
    b = Scope(name="b", storage_namespace="store:b", key_namespace="keys:shared")
    with pytest.raises(ScopeBindingError, match="share a key namespace"):
        assert_separate_scopes(a, b)


def test_scope_requires_storage_and_key_namespaces():
    with pytest.raises(ValueError, match="storage_namespace"):
        Scope(name="x", storage_namespace="", key_namespace="keys:x")
    with pytest.raises(ValueError, match="key_namespace"):
        Scope(name="x", storage_namespace="store:x", key_namespace="")


# --- Permissions are scoped and separate -------------------------------------


@dataclass
class _Store:
    name: str
    rows: list[str] | None = None


@dataclass
class _Keys:
    name: str


class _AllowReadsOnly:
    def allows(self, actor: Actor, permission: Permission, *, scope: Scope, resource=None):
        if permission == Permission.READ_MESSAGES:
            return AccessDecision.allow(permission)
        return AccessDecision.deny(permission, reason="not granted")


class _AllowAll:
    def allows(self, actor: Actor, permission: Permission, *, scope: Scope, resource=None):
        return AccessDecision.allow(permission)


def _beloved_context():
    scope = Scope(name="beloved", storage_namespace="db:beloved_private", key_namespace="kms:beloved")
    return BoundChat(scope=scope, policy=_AllowReadsOnly(), storage=_Store("beloved-db"), key_store=_Keys("beloved-kms"))


def _family_context():
    scope = Scope(name="family", storage_namespace="db:family_chat", key_namespace="kms:family")
    return BoundChat(scope=scope, policy=_AllowAll(), storage=_Store("family-db"), key_store=_Keys("family-kms"))


def test_bound_contexts_keep_storage_and_keys_separate():
    beloved = _beloved_context()
    family = _family_context()

    assert beloved.scope.storage_namespace != family.scope.storage_namespace
    assert beloved.scope.key_namespace != family.scope.key_namespace
    assert beloved.storage is not family.storage
    assert beloved.key_store is not family.key_store
    assert beloved.describe()["storage_namespace"] == "db:beloved_private"
    assert family.describe()["storage_namespace"] == "db:family_chat"


def test_permissions_are_evaluated_by_the_scope_policy():
    beloved = _beloved_context()
    family = _family_context()
    actor = Actor(subject_id="alex", attributes={"role": "member"})

    # Beloved policy denies sends; family policy allows them. Same actor, same
    # permission, different scopes -> different decisions.
    beloved_send = beloved.authorize(actor, Permission.SEND_MESSAGE)
    family_send = family.authorize(actor, Permission.SEND_MESSAGE)

    assert beloved_send.allowed is False
    assert beloved_send.permission == Permission.SEND_MESSAGE
    assert family_send.allowed is True


def test_authorize_refuses_resource_from_other_scope():
    beloved = _beloved_context()
    family = _family_context()
    actor = Actor(subject_id="alex")

    with pytest.raises(ScopeBindingError, match="does not match bound scope"):
        beloved.authorize(
            actor,
            Permission.READ_MESSAGES,
            resource_scope=family.scope,
        )


def test_conversation_ref_is_bound_to_scope():
    beloved = _beloved_context()
    family = _family_context()
    ref = ConversationRef(scope=family.scope, conversation_id="room-1")

    family.ensure_conversation(ref)
    with pytest.raises(ScopeBindingError, match="does not match bound scope"):
        beloved.ensure_conversation(ref)


# --- Chat-first primitives ----------------------------------------------------


def test_chat_message_draft_is_scoped():
    family = _family_context()
    ref = ConversationRef(scope=family.scope, conversation_id="room-1")
    draft = MessageDraft(
        conversation=ref,
        sender_id="alex",
        kind=MessageKind.TEXT,
        body="hello",
        metadata={"client_id": "c1"},
    )

    assert draft.conversation.scope.name == "family"
    assert draft.kind == MessageKind.TEXT
    assert draft.metadata["client_id"] == "c1"


def test_conversation_and_message_kinds_are_neutral():
    assert ConversationKind.DIRECT.value == "direct"
    assert ConversationKind.GROUP.value == "group"
    assert MessageKind.TEXT.value == "text"


# --- Calls and drop-in are part of the same library --------------------------


def test_calls_and_dropin_share_the_scope_and_permission_model():
    scope = Scope(name="calls-scope", storage_namespace="store:calls", key_namespace="keys:calls")
    actor = Actor(subject_id="alex")
    policy = _AllowAll()
    ctx = BoundChat(scope=scope, policy=policy, storage=_Store("calls"), key_store=_Keys("calls"))

    assert ctx.authorize(actor, Permission.START_CALL).allowed is True
    assert ctx.authorize(actor, Permission.JOIN_CALL).allowed is True
    assert ctx.authorize(actor, Permission.OFFER_DROP_IN).allowed is True
    assert ctx.authorize(actor, Permission.ACCEPT_DROP_IN).allowed is True
    assert CallKind.VOICE.value == "voice"
    assert CallKind.VIDEO.value == "video"
    assert DropInKind.AUDIO.value == "audio"
    assert DropInKind.VIDEO.value == "video"
