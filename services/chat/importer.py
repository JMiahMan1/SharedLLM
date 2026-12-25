"""Rooms copied over from Nextcloud Talk (docs/FAMILY_CHAT_PLAN.md, "Talk history").

The gateway reads Talk and sends one room at a time. Rooms and messages keep an id made from
Talk's own, so copying again adds only what is missing. What the family changed here since
(a removed member, a deleted or edited message) stays as they left it.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from services.chat.models import Message, Reaction, Room, RoomMember


class ImportedMember(BaseModel):
    username: str
    family_role: str = "other"
    # The last Talk message this person has read.
    last_read: int | None = None


class ImportedMessage(BaseModel):
    talk_id: int
    sender: str
    kind: str = "text"
    body: str = ""
    created_at: datetime
    reply_to: int | None = None
    edited_at: datetime | None = None
    deleted: bool = False
    reactions: dict[str, list[str]] = Field(default_factory=dict)
    meta: dict[str, Any] = Field(default_factory=dict)


class ImportedRoom(BaseModel):
    token: str
    kind: str = Field(pattern="^(dm|group)$")
    name: str = ""
    members: list[ImportedMember]
    messages: list[ImportedMessage] = Field(default_factory=list)


def room_key(token: str) -> str:
    return f"talk-{token}"


def message_key(token: str, talk_id: int) -> str:
    """Padded, because messages of the same second are ordered by their id."""
    return f"talk-{token}-{talk_id:012d}"


def import_room(session: Session, data: ImportedRoom, membership_role: Any) -> dict[str, int]:
    """Copy one room in one transaction: all of it or nothing."""
    messages = sorted(data.messages, key=lambda m: m.talk_id)
    room_id = room_key(data.token)
    room = session.get(Room, room_id)
    new_room = room is None
    if room is None:
        first, last = (messages[0].created_at, messages[-1].created_at) if messages else (None, None)
        room = Room(id=room_id, kind=data.kind, name=data.name, created_by=data.members[0].username,
                    meta={"source": "talk", "talk_token": data.token},
                    **({"created_at": first, "updated_at": last} if first else {}))
        session.add(room)
    elif data.name and not room.name:
        room.name = data.name

    ids = [m.talk_id for m in messages]
    known = {m.username for m in session.exec(select(RoomMember).where(RoomMember.room_id == room_id))}
    for person in data.members:
        if person.username in known:
            continue
        read = max((i for i in ids if person.last_read is not None and i <= person.last_read), default=None)
        session.add(RoomMember(room_id=room_id, username=person.username, role=membership_role(person.family_role),
                               family_role=person.family_role, added_by="talk",
                               last_read_message_id=message_key(data.token, read) if read is not None else None))

    present = set(ids)
    taken = set(session.exec(select(Message.number).where(col(Message.number).in_(ids))).all()) if ids else set()
    here = {m.id: m for m in session.exec(select(Message).where(Message.room_id == room_id))}
    added = 0
    for item in messages:
        key = message_key(data.token, item.talk_id)
        old = here.get(key)
        if old is not None:
            if old.deleted_at is None and item.deleted:
                old.deleted_at, old.deleted_by, old.body = item.created_at, item.sender, ""
            elif old.deleted_at is None and item.edited_at and (
                old.edited_at is None or old.edited_at.replace(tzinfo=None) < item.edited_at.replace(tzinfo=None)
            ):
                old.edited_at, old.body = item.edited_at, item.body
            continue
        session.add(Message(
            id=key, room_id=room_id, sender=item.sender, kind=item.kind, body="" if item.deleted else item.body,
            reply_to_id=message_key(data.token, item.reply_to) if item.reply_to in present else None,
            created_at=item.created_at, edited_at=item.edited_at,
            deleted_at=item.created_at if item.deleted else None, deleted_by=item.sender if item.deleted else None,
            meta={**item.meta, "source": "talk", "talk_id": item.talk_id},
            number=item.talk_id if item.talk_id not in taken else None,
        ))
        added += 1
        for emoji, people in item.reactions.items():
            for username in dict.fromkeys(people):
                session.add(Reaction(message_id=key, room_id=room_id, username=username, emoji=emoji,
                                     created_at=item.created_at))
    if added and not new_room:
        newest = messages[-1].created_at
        if room.updated_at.replace(tzinfo=None) < newest.replace(tzinfo=None):
            room.updated_at = newest
    session.commit()
    return {"rooms": int(new_room), "messages": added}
