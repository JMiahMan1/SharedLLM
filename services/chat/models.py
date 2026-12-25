"""SQLModel tables for the family chat service.

Data is household-local (SQLite). This is the family-chat store and is
intentionally separate from Beloved/private-chat storage.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Column, UniqueConstraint
from sqlalchemy.types import JSON
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC)


class Room(SQLModel, table=True):
    __tablename__ = "chat_rooms"

    id: str = Field(primary_key=True, index=True)
    kind: str = Field(index=True)  # dm | group
    name: str = Field(default="")
    created_by: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow, index=True)
    archived_at: datetime | None = Field(default=None, index=True)
    # JSON metadata (e.g. avatar, topic). Never secrets.
    meta: dict = Field(default_factory=dict, sa_column=Column(JSON))


class RoomMember(SQLModel, table=True):
    __tablename__ = "chat_room_members"
    __table_args__ = (UniqueConstraint("room_id", "username", name="uq_chat_room_member"),)

    id: int | None = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    username: str = Field(index=True)
    # admin | member | guest
    role: str = Field(default="member", index=True)
    # Jarvis family role at join time (father/mother/child/teen/adult_child/guest/other)
    family_role: str = Field(default="other")
    added_by: str = Field(default="")
    joined_at: datetime = Field(default_factory=utcnow)
    removed_at: datetime | None = Field(default=None, index=True)
    last_read_message_id: str | None = Field(default=None)


class Message(SQLModel, table=True):
    __tablename__ = "chat_messages"

    id: str = Field(primary_key=True, index=True)
    room_id: str = Field(index=True)
    sender: str = Field(index=True)
    # text | system | image | file | voice | card
    kind: str = Field(default="text")
    body: str = Field(default="")
    # Language of the message (ISO 639-1 code, e.g. "en", "es", "fr")
    language: str | None = Field(default=None)
    reply_to_id: str | None = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)
    edited_at: datetime | None = Field(default=None)
    deleted_at: datetime | None = Field(default=None)
    deleted_by: str | None = Field(default=None)
    pinned_at: datetime | None = Field(default=None)
    pinned_by: str | None = Field(default=None)
    # JSON metadata (attachments, card payload, mentions, client id, etc.)
    meta: dict = Field(default_factory=dict, sa_column=Column(JSON))
    #: Counts up over all rooms, together with ChatChange (services/chat/talk_shape.py). Unique by an index made at start.
    number: int | None = Field(default=None)


class ChatChange(SQLModel, table=True):
    """Something happened to an older message (a reaction, an edit, a deletion, a vote)."""

    __tablename__ = "chat_changes"

    number: int | None = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    message_id: str
    at: datetime = Field(default_factory=utcnow)


class ChatFile(SQLModel, table=True):
    """A picture, recording or file of a message. The bytes are in the household's Nextcloud."""

    __tablename__ = "chat_files"

    id: str = Field(primary_key=True)
    room_id: str = Field(index=True)
    message_id: str = Field(index=True)
    sender: str = Field(index=True)
    name: str
    content_type: str
    size: int
    sha256: str = Field(index=True)
    path: str
    preview_path: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)
    deleted_at: datetime | None = Field(default=None)


class ChatGuest(SQLModel, table=True):
    """Somebody from outside the household. Known to the chat only, never to Identity."""

    __tablename__ = "chat_guests"

    username: str = Field(primary_key=True)
    name: str
    invited_by: str
    paused: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime | None = Field(default=None)
    removed_at: datetime | None = Field(default=None)


class GuestInvite(SQLModel, table=True):
    """A single-use link. Only its hash is kept."""

    __tablename__ = "chat_guest_invites"

    token_hash: str = Field(primary_key=True)
    guest: str = Field(index=True)
    created_by: str
    expires_at: datetime
    used_at: datetime | None = Field(default=None)


class GuestSession(SQLModel, table=True):
    """A signed-in browser of a guest. Only the hash of its key is kept."""

    __tablename__ = "chat_guest_sessions"

    token_hash: str = Field(primary_key=True)
    guest: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime = Field(default_factory=utcnow)


class GuestEvent(SQLModel, table=True):
    """Every invitation, sign-in and removal, and what a parent allowed."""

    __tablename__ = "chat_guest_events"

    id: int | None = Field(default=None, primary_key=True)
    guest: str = Field(index=True)
    action: str
    by: str
    detail: str = Field(default="")
    at: datetime = Field(default_factory=utcnow)


class Reaction(SQLModel, table=True):
    __tablename__ = "chat_reactions"
    __table_args__ = (
        UniqueConstraint("message_id", "username", "emoji", name="uq_chat_reaction"),
    )

    id: int | None = Field(default=None, primary_key=True)
    message_id: str = Field(index=True)
    room_id: str = Field(index=True)
    username: str = Field(index=True)
    emoji: str
    created_at: datetime = Field(default_factory=utcnow)


class Poll(SQLModel, table=True):
    __tablename__ = "chat_polls"

    id: str = Field(primary_key=True, index=True)
    room_id: str = Field(index=True)
    message_id: str = Field(index=True)
    question: str
    created_by: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    closed_at: datetime | None = Field(default=None)


class PollOption(SQLModel, table=True):
    __tablename__ = "chat_poll_options"
    __table_args__ = (UniqueConstraint("poll_id", "position", name="uq_chat_poll_option_pos"),)

    id: int | None = Field(default=None, primary_key=True)
    poll_id: str = Field(index=True)
    label: str
    position: int = Field(index=True)


class PollVote(SQLModel, table=True):
    __tablename__ = "chat_poll_votes"
    __table_args__ = (UniqueConstraint("poll_id", "option_id", "username", name="uq_chat_poll_vote"),)

    id: int | None = Field(default=None, primary_key=True)
    poll_id: str = Field(index=True)
    option_id: int = Field(index=True)
    username: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
