"""The family chat, asked the way Nextcloud Talk is asked.

Everything that works with the family chat (the chat page, the phones, notices, games, Jarvis'
answers) goes through ``handle_talk`` in the execution service, which speaks Talk's language:
rooms have a token, messages a number, and a phone waits for whatever is newer than the last
number it knows. This module answers the same questions from our own tables, so all of it goes
on working when the household moves off Talk (setting ``family_chat_backend``).

* A room copied from Talk keeps its token, and its messages keep their numbers, so old links
  and "already announced" marks stay right.
* ``ChatChange`` notes what happened to an older message (a reaction, an edit, a deletion, a
  vote) under a number of its own, so that a waiting phone hears of it.
* The rules (who is a member, what a child may do) are those of services/chat/main.py: this
  module calls the same functions.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlmodel import Session, col, delete, select

from services.chat import guests
from services.chat.importer import room_key
from services.chat.models import ChatChange, ChatFile, Message, Poll, PollOption, PollVote, Reaction, Room, RoomMember, utcnow

#: Jarvis writes in the family's rooms without being a member of them.
JARVIS = "jarvis"
MAX_WAIT_S = 30.0
#: How often a waiting request looks for itself, should a wake-up have been missed.
LOOK_AGAIN_S = 5.0
_MENTION = re.compile(r'(?<![\w@])@(?:"([^"\n]{1,80})"|([\w.:-]{1,80}))')


class Person(BaseModel):
    """Somebody of the household. ``account`` is the name the app knows them by in the chat."""

    username: str
    family_role: str = "other"
    display_name: str = ""
    account: str = ""


class Question(BaseModel):
    method: str
    path: str
    params: dict[str, Any] = Field(default_factory=dict)
    data: dict[str, Any] = Field(default_factory=dict)
    username: str
    family_role: str = "other"
    people: list[Person] = Field(default_factory=list)
    #: A message Jarvis writes because of something this person did.
    as_jarvis: bool = False


def _chat() -> Any:
    from services.chat import main

    return main


def _db():
    yield from _chat().get_session()


router = APIRouter()


def number_old_messages(engine: Any) -> int:
    """Give every message that has none its number: Talk's own for a copied one, else in the order of writing."""
    with Session(engine) as session:
        rows = session.exec(
            select(Message).where(col(Message.number).is_(None)).order_by(col(Message.created_at), col(Message.id))
        ).all()
        taken = set(session.exec(select(Message.number).where(col(Message.number).is_not(None))).all())
        later = []
        for row in rows:
            old = (row.meta or {}).get("talk_id")
            if isinstance(old, int) and old not in taken:
                row.number = old
                taken.add(old)
                session.add(row)
            else:
                later.append(row)
        session.flush()
        highest = max(taken, default=0)
        for offset, row in enumerate(later, 1):
            row.number = highest + offset
            session.add(row)
        session.commit()
        session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_message_number ON chat_messages (number)"))
        session.commit()
    return len(rows)


def note_change(session: Session, room_id: str, message_id: str) -> None:
    session.add(ChatChange(room_id=room_id, message_id=message_id, at=utcnow()))


def _seconds(when: datetime | None) -> int:
    if when is None:
        return 0
    return int((when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp())


class View:
    """One person's look at the chat."""

    def __init__(self, session: Session, question: Question) -> None:
        self.session = session
        self.me = question.username.strip().lower()
        self.role = (question.family_role or "other").strip().lower()
        self.as_jarvis = question.as_jarvis
        self.people = {p.username.lower(): p for p in question.people}
        self.by_account = {(p.account or p.username).casefold(): p.username.lower() for p in question.people}

    # --- People ---

    def account(self, username: str) -> str:
        person = self.people.get(username)
        return (person.account or person.username) if person else username.removeprefix("talk:")

    def name(self, username: str, message: Message | None = None) -> str:
        if username == JARVIS:
            return "Jarvis"
        if guests.is_guest(username):
            return guests.names(self.session, {username}).get(username, "Guest")
        person = self.people.get(username)
        if person:
            return person.display_name or person.username
        told = (message.meta or {}).get("sender_name") if message is not None else ""
        return str(told or username.removeprefix("talk:"))

    def username(self, account: Any) -> str:
        """The person behind the name the app sends; what nobody has is refused."""
        wanted = str(account or "").strip().casefold()
        found = self.by_account.get(wanted) or (wanted if wanted in self.people or wanted == JARVIS else "")
        if not found:
            raise HTTPException(status_code=404, detail="Nobody in the household has that name.")
        return found

    def role_of(self, username: str) -> str:
        person = self.people.get(username)
        return (person.family_role if person else "") or "other"

    @staticmethod
    def kind_of(username: str) -> str:
        return "guests" if guests.is_guest(username) else "users"

    # --- Rooms ---

    def room(self, token: str, *, posting: bool = False) -> Room:
        room = self.session.get(Room, room_key(token)) or self.session.get(Room, token)
        if room is None or room.archived_at is not None:
            raise HTTPException(status_code=404, detail="This conversation does not exist any more.")
        if _chat()._active_member(self.session, room.id, self.me) is None and not (
            posting and self.me == JARVIS and room.kind == "group"
        ):
            raise HTTPException(status_code=403, detail="You are not in this conversation.")
        return room

    @staticmethod
    def token(room: Room) -> str:
        return str((room.meta or {}).get("talk_token") or room.id)

    def _number(self, message_id: str | None) -> int:
        row = self.session.get(Message, message_id) if message_id else None
        return int(row.number or 0) if row else 0

    def conversation(self, room: Room) -> dict[str, Any]:
        members = _chat()._active_members(self.session, room.id)
        mine = next((m for m in members if m.username == self.me), None)
        other = next((m.username for m in members if m.username != self.me), None)
        if room.kind == "dm" and other is None:  # the other person left: the chat keeps their name
            other = self.session.exec(
                select(RoomMember.username).where(RoomMember.room_id == room.id, RoomMember.username != self.me)
            ).first()
        read = self._number(mine.last_read_message_id) if mine else 0
        last = self.session.exec(
            select(Message).where(Message.room_id == room.id, col(Message.deleted_at).is_(None))
            .order_by(col(Message.number).desc()).limit(1)
        ).first() if mine else None
        unread = self.session.exec(
            select(Message).where(
                Message.room_id == room.id, col(Message.number) > read, col(Message.deleted_at).is_(None),
                Message.sender != self.me, Message.kind != "system",
            ).order_by(col(Message.number).desc()).limit(1000)
        ).all() if mine else []
        others = [self._number(m.last_read_message_id) for m in members if m.username != self.me]
        return {
            "id": room.id,
            "token": self.token(room),
            "type": 1 if room.kind == "dm" else 2,
            "name": room.name,
            "displayName": self.name(other) if room.kind == "dm" and other else room.name or "Chat",
            "description": str((room.meta or {}).get("description") or ""),
            "unreadMessages": len(unread),
            "unreadMention": any(self.me in self.mentioned(m.body, {m.username for m in members}) for m in unread),
            "lastActivity": _seconds(last.created_at if last else room.updated_at),
            "lastMessage": self.message(last, room) if last else {},
            "lastReadMessage": read,
            "lastCommonReadMessage": min([*others, read]) if others else read,
            "participantType": 2 if mine and mine.role == "admin" else 3,
            "canRead": mine is not None,
            "hasCall": False,
            "canStartCall": True,
        }

    def rooms(self) -> list[dict[str, Any]]:
        ids = set(_chat()._searchable_room_ids(self.session, self.me))
        if self.me == JARVIS:  # so that "tell the family chat ..." finds the room; nothing said in it is shown
            ids |= set(self.session.exec(select(Room.id).where(Room.kind == "group", col(Room.archived_at).is_(None))).all())
        rows = self.session.exec(select(Room).where(col(Room.id).in_(ids)).order_by(col(Room.updated_at).desc())).all() if ids else []
        return [self.conversation(room) for room in rows]

    def open_direct(self, account: Any) -> dict[str, Any]:
        other = self.username(account)
        if other == self.me:
            raise HTTPException(status_code=400, detail="That is you.")
        # Also a chat one of the two has left: writing again brings it back, with what was said.
        pairs: dict[str, dict[str, RoomMember]] = {}
        for member in self.session.exec(
            select(RoomMember).join(Room, col(Room.id) == RoomMember.room_id)
            .where(Room.kind == "dm", col(Room.archived_at).is_(None))
        ).all():
            pairs.setdefault(member.room_id, {})[member.username] = member
        for room_id, members in pairs.items():
            if set(members) == {self.me, other}:
                members[self.me].removed_at = None
                self.session.add(members[self.me])
                self.session.commit()
                return self.conversation(self.room(room_id))
        chat = _chat()
        made = chat.create_room(
            chat.CreateRoomRequest(kind="dm", members=[chat.MemberInput(username=other, family_role=self.role_of(other))]),
            session=self.session, x_user_id=self.me, x_family_role=self.role,
        )
        return self.conversation(self.room(made["id"]))

    def open_group(self, name: Any, invited: Any) -> dict[str, Any]:
        chat = _chat()
        people = [self.username(p) for p in (invited if isinstance(invited, list) else [])]
        made = chat.create_room(
            chat.CreateRoomRequest(
                kind="group", name=str(name or ""),
                members=[chat.MemberInput(username=p, family_role=self.role_of(p)) for p in people],
            ),
            session=self.session, x_user_id=self.me, x_family_role=self.role,
        )
        return self.conversation(self.room(made["id"]))

    def close(self, room: Room) -> dict[str, Any]:
        member = _chat()._active_member(self.session, room.id, self.me)
        if room.kind != "group" or member is None or member.role != "admin" or not _chat()._is_parent_family_role(self.role):
            raise HTTPException(status_code=403, detail="Only a parent can delete this conversation.")
        room.archived_at = utcnow()
        self.session.add(room)
        self.session.commit()
        return {}

    def leave(self, room: Room) -> dict[str, Any]:
        if room.kind == "group":
            _chat().remove_member(room.id, self.me, session=self.session, x_user_id=self.me, x_family_role=self.role)
            return {}
        member = _chat()._active_member(self.session, room.id, self.me)
        member.removed_at = utcnow()
        self.session.add(member)
        self.session.commit()
        return {}

    def participants(self, room: Room) -> list[dict[str, Any]]:
        return [
            {
                "attendeeId": m.id,
                "actorType": "bots" if m.username == JARVIS else self.kind_of(m.username),
                "actorId": self.account(m.username),
                "displayName": self.name(m.username),
                "participantType": 2 if m.role == "admin" else 3,
            }
            for m in _chat()._active_members(self.session, room.id)
        ]

    # --- Messages ---

    def mentioned(self, body: str, members: set[str]) -> dict[str, tuple[int, int]]:
        """Who of the room is meant by an ``@name`` in this text, and where it stands."""
        names = {self.account(m).casefold(): m for m in members} | {m.casefold(): m for m in members}
        found: dict[str, tuple[int, int]] = {}
        for match in _MENTION.finditer(body or ""):
            wanted = (match.group(1) or match.group(2)).casefold()
            person = names.get(wanted) or names.get(wanted.rstrip(".:-"))
            if wanted.rstrip(".:-") == "all":
                found.update({m: match.span() for m in members if m not in found})
            elif person and person not in found:
                end = match.end() if match.group(1) or wanted in names else match.start() + 1 + len(wanted.rstrip(".:-"))
                found[person] = (match.start(), end)
        return found

    def _text(self, message: Message, room: Room) -> tuple[str, dict[str, Any]]:
        """The text with ``{placeholders}``, and what they stand for."""
        shown = _chat()._serialize_message(message) or {}
        body, meta = str(shown.get("body") or ""), message.meta or {}
        if message.kind == "poll":
            return "{object}", {"object": {"type": "talk-poll", "id": message.number, "name": message.body}}
        things: dict[str, Any] = {}
        attachments = meta.get("attachments") or []
        if attachments:
            file = attachments[0]
            things["file"] = {
                "type": "file", "id": message.number, "name": file.get("name"), "mimetype": file.get("type"),
                "size": file.get("size"), "path": f"family-chat/{message.number}/{file.get('name')}",
                "preview-available": "yes" if str(file.get("type") or "").startswith("image/") else "no",
            }
            return body or "{file}", things
        if message.kind == "text" and "@" in body:
            members = {m.username for m in _chat()._active_members(self.session, room.id)}
            places: dict[tuple[int, int], str] = {}
            for person, span in self.mentioned(body, members).items():
                places[span] = "" if span in places else person
            for index, (span, person) in enumerate(sorted(places.items(), reverse=True), 1):
                key = f"mention-user{index}" if person else f"mention-call{index}"
                things[key] = (
                    {"type": self.kind_of(person).removesuffix("s"), "id": self.account(person), "name": self.name(person)}
                    if person else {"type": "call", "id": self.token(room), "name": room.name or "everyone"}
                )
                body = f"{body[:span[0]]}{{{key}}}{body[span[1]:]}"
        return body, things

    def message(self, message: Message, room: Room, *, quoted: bool = False) -> dict[str, Any]:
        gone = message.deleted_at is not None
        body, things = ("Message deleted", {}) if gone else self._text(message, room)
        out = {
            "id": message.number,
            "token": self.token(room),
            "actorType": self.kind_of(message.sender),
            "actorId": self.account(message.sender),
            "actorDisplayName": self.name(message.sender, message),
            "timestamp": _seconds(message.created_at),
            "messageType": "comment_deleted" if gone else "system" if message.kind == "system"
            else "voice-message" if message.kind == "voice" else "comment",
            "systemMessage": "note" if message.kind == "system" and not gone else "",
            "message": body,
            "messageParameters": things,
            "isReplyable": not gone and message.kind != "system",
            "lastEditTimestamp": _seconds(message.edited_at) if message.edited_at else None,
            "reactions": {},
            "reactionsSelf": [],
        }
        if quoted:
            return out
        for reaction in _chat()._serialize_reactions(self.session, message.id) if not gone else []:
            out["reactions"][reaction["emoji"]] = reaction["count"]
            if self.me in reaction["users"]:
                out["reactionsSelf"].append(reaction["emoji"])
        parent = self.session.get(Message, message.reply_to_id) if message.reply_to_id else None
        if parent is not None:
            out["parent"] = self.message(parent, room, quoted=True)
        return out

    def by_number(self, room: Room, number: Any) -> Message:
        row = self.session.exec(select(Message).where(Message.room_id == room.id, Message.number == int(number))).first()
        if row is None:
            raise HTTPException(status_code=404, detail="This message does not exist any more.")
        return row

    def history(self, room: Room, params: dict[str, Any]) -> list[dict[str, Any]]:
        stmt = select(Message).where(Message.room_id == room.id)
        last = int(params.get("lastKnownMessageId") or 0)
        if last:
            stmt = stmt.where(col(Message.number) < last)
        limit = max(1, min(int(params.get("limit") or 50), 200))
        rows = self.session.exec(stmt.order_by(col(Message.number).desc()).limit(limit)).all()
        return [self.message(row, room) for row in rows]

    def news(self, room: Room, last: int, limit: int) -> list[dict[str, Any]]:
        """What is newer than ``last``: messages, and older messages something happened to."""
        rows = self.session.exec(
            select(Message).where(Message.room_id == room.id, col(Message.number) > last)
            .order_by(col(Message.number)).limit(limit)
        ).all()
        found = [(int(row.number or 0), self.message(row, room)) for row in rows]
        changes = self.session.exec(
            select(ChatChange).where(ChatChange.room_id == room.id, col(ChatChange.number) > last)
            .order_by(col(ChatChange.number)).limit(limit)
        ).all()
        for change in changes:
            row = self.session.get(Message, change.message_id)
            if row is not None:
                # What Talk sends for a reaction: the app hides it and loads the older message again.
                found.append((int(change.number or 0), {
                    "id": change.number, "token": self.token(room), "messageType": "system", "systemMessage": "reaction",
                    "message": "", "timestamp": _seconds(change.at), "parent": self.message(row, room, quoted=True),
                }))
        return [item for _number, item in sorted(found, key=lambda pair: pair[0])[:limit]]

    def read_up_to(self, room: Room, number: int | None = None) -> None:
        """Move the read mark forward, never back; without a number up to the newest message."""
        member = _chat()._active_member(self.session, room.id, self.me)
        if member is None:
            return
        stmt = select(Message).where(Message.room_id == room.id)
        if number is not None:
            stmt = stmt.where(col(Message.number) <= number)
        row = self.session.exec(stmt.order_by(col(Message.number).desc()).limit(1)).first()
        if row is not None and int(row.number or 0) > self._number(member.last_read_message_id):
            member.last_read_message_id = row.id
            self.session.add(member)
            self.session.commit()

    async def post(self, room: Room, data: dict[str, Any]) -> dict[str, Any]:
        chat = _chat()
        body = str(data.get("message") or "")
        reply = self.by_number(room, data["replyTo"]).id if data.get("replyTo") else None
        if room.kind == "dm":  # who left a chat of two gets it back with the next message
            for member in self.session.exec(
                select(RoomMember).where(RoomMember.room_id == room.id, col(RoomMember.removed_at).is_not(None))
            ).all():
                if not guests.is_guest(member.username):
                    member.removed_at = None
                    self.session.add(member)
        out = await chat.post_message(
            self.session, room, JARVIS if self.as_jarvis else self.me,
            chat.SendMessageRequest(kind="card" if "```jarvis-envelope" in body else "text", body=body, reply_to_id=reply),
        )
        self.read_up_to(room)
        return self.message(self.session.get(Message, out["id"]), room)

    def reactors(self, message: Message) -> dict[str, list[dict[str, Any]]]:
        found: dict[str, list[dict[str, Any]]] = {}
        for row in self.session.exec(
            select(Reaction).where(Reaction.message_id == message.id).order_by(col(Reaction.created_at))
        ).all():
            found.setdefault(row.emoji, []).append({
                "actorType": self.kind_of(row.username), "actorId": self.account(row.username),
                "actorDisplayName": self.name(row.username), "timestamp": _seconds(row.created_at),
            })
        return found

    # --- Polls: known to the app by the number of their message ---

    def _poll(self, room: Room, number: Any) -> Poll:
        message = self.by_number(room, number)
        poll = self.session.exec(select(Poll).where(Poll.message_id == message.id)).first()
        if poll is None or message.deleted_at is not None:
            raise HTTPException(status_code=404, detail="This poll does not exist any more.")
        return poll

    def _options(self, poll: Poll) -> list[PollOption]:
        return list(self.session.exec(
            select(PollOption).where(PollOption.poll_id == poll.id).order_by(col(PollOption.position))
        ).all())

    def poll(self, room: Room, number: Any) -> dict[str, Any]:
        poll = self._poll(room, number)
        options = self._options(poll)
        votes = self.session.exec(select(PollVote).where(PollVote.poll_id == poll.id)).all()
        place = {option.id: index for index, option in enumerate(options)}
        counts: dict[str, int] = {}
        for vote in votes:
            if vote.option_id in place:
                key = f"option-{place[vote.option_id]}"
                counts[key] = counts.get(key, 0) + 1
        return {
            "id": int(number),
            "question": poll.question,
            "status": 1 if poll.closed_at else 0,
            "options": [option.label for option in options],
            "votes": counts,
            "numVoters": len({vote.username for vote in votes}),
            "votedSelf": sorted(place[v.option_id] for v in votes if v.username == self.me and v.option_id in place),
        }

    async def vote(self, room: Room, number: Any, chosen: list[Any]) -> dict[str, Any]:
        poll = self._poll(room, number)
        options = self._options(poll)
        if poll.closed_at is not None:
            raise HTTPException(status_code=400, detail="This poll is closed.")
        if len(chosen) != 1 or not 0 <= int(chosen[0]) < len(options):
            raise HTTPException(status_code=400, detail="That is not one of the answers.")
        # One answer each; another one replaces it.
        self.session.exec(delete(PollVote).where(col(PollVote.poll_id) == poll.id, col(PollVote.username) == self.me))
        self.session.add(PollVote(poll_id=poll.id, option_id=options[int(chosen[0])].id, username=self.me, created_at=utcnow()))
        note_change(self.session, room.id, poll.message_id)
        self.session.commit()
        await _chat().hub.broadcast(room.id, {"type": "poll.updated", "room_id": room.id, "poll_id": poll.id})
        return self.poll(room, number)

    # --- Who can be written to ---

    def search(self, wanted: Any) -> list[dict[str, Any]]:
        text_ = str(wanted or "").strip().casefold()
        return [
            {"id": self.account(name), "label": self.name(name), "source": "users"}
            for name, person in sorted(self.people.items(), key=lambda pair: self.name(pair[0]).casefold())
            if name != self.me and (text_ in name or text_ in self.name(name).casefold() or text_ in person.account.casefold())
        ][:20]

    def mentions(self, room: Room, wanted: Any) -> list[dict[str, Any]]:
        text_ = str(wanted or "").strip().casefold()
        found = [{"id": "all", "label": room.name or "Everyone", "source": "calls", "mentionId": "all"}] if room.kind == "group" else []
        for member in _chat()._active_members(self.session, room.id):
            if member.username != self.me:
                account = self.account(member.username)
                found.append({"id": account, "label": self.name(member.username), "source": self.kind_of(member.username),
                              "mentionId": account})
        return [item for item in found if text_ in str(item["id"]).casefold() or text_ in str(item["label"]).casefold()][:10]


_CHAT = "/apps/spreed/api/v1/chat/"
_ROOM = "/apps/spreed/api/v4/room"


async def answer(session: Session, question: Question, background: BackgroundTasks) -> Any:
    """What Talk would say. ``HTTPException`` is a refusal, with a sentence for the person."""
    view = View(session, question)
    method, params, data = question.method.upper(), question.params, question.data
    path = question.path.removeprefix("/ocs/v2.php")
    parts = [unquote(p) for p in path.strip("/").split("/")]
    chat = _chat()

    if path == "/core/autocomplete/get" and method == "GET":
        return view.search(params.get("search"))

    if path == _ROOM:
        if method == "GET":
            return view.rooms()
        if str(data.get("roomType")) == "1":
            return view.open_direct(data.get("invite"))
        return view.open_group(data.get("roomName"), data.get("participants"))

    if path.startswith(f"{_ROOM}/"):
        room, rest = view.room(parts[5]), parts[6:]
        if not rest:
            return view.close(room) if method == "DELETE" else view.conversation(room)
        if rest == ["participants"] and method == "GET":
            return view.participants(room)
        if rest == ["participants"] and method == "POST":
            name = view.username(data.get("newParticipant"))
            return chat.add_member(room.id, chat.MemberInput(username=name, family_role=view.role_of(name)),
                                   session=session, x_user_id=view.me, x_family_role=view.role)
        if rest == ["participants", "self"] and method == "DELETE":
            return view.leave(room)
        if rest == ["attendees"] and method == "DELETE":
            member = session.get(RoomMember, int(params.get("attendeeId") or 0))
            if member is None or member.room_id != room.id:
                raise HTTPException(status_code=404, detail="That person is not in this conversation.")
            return chat.remove_member(room.id, member.username, session=session, x_user_id=view.me, x_family_role=view.role)

    if path.startswith(_CHAT):
        room, rest = view.room(parts[5], posting=method == "POST" and len(parts) == 6), parts[6:]
        if not rest and method == "POST":
            return await view.post(room, data)
        if not rest and method == "GET":
            return view.history(room, params)
        if rest == ["read"] and method == "POST":
            view.read_up_to(room)
            return {}
        if rest == ["mentions"] and method == "GET":
            return view.mentions(room, params.get("search"))
        if len(rest) == 2 and rest[1] == "context" and method == "GET":
            return [view.message(view.by_number(room, rest[0]), room)]
        if len(rest) == 1 and rest[0].isdigit():
            message = view.by_number(room, rest[0])
            if method == "PUT":
                await chat.edit_message(room.id, message.id, chat.EditMessageRequest(body=str(data.get("message") or "")),
                                        session=session, x_user_id=view.me)
            elif method == "DELETE":
                _out, stored = await chat.erase_message(session, room, message, view.me, view.role)
                background.add_task(chat._remove_stored, stored)
            session.refresh(message)
            return view.message(message, room)

    if path.startswith("/apps/spreed/api/v1/reaction/") and len(parts) == 7:
        room = view.room(parts[5])
        message = view.by_number(room, parts[6])
        if method == "POST":
            await chat.add_reaction(room.id, message.id, chat.ReactionRequest(emoji=str(data.get("reaction") or "")),
                                    session=session, x_user_id=view.me)
        elif method == "DELETE":
            await chat.remove_reaction(room.id, message.id, emoji=str(params.get("reaction") or ""),
                                       session=session, x_user_id=view.me)
        return view.reactors(message)

    if path.startswith("/apps/spreed/api/v1/poll/"):
        room = view.room(parts[5])
        if len(parts) == 6 and method == "POST":
            made = await chat.create_poll(
                room.id, chat.CreatePollRequest(question=str(data.get("question") or ""), options=data.get("options") or []),
                session=session, x_user_id=view.me,
            )
            view.read_up_to(room)
            return view.poll(room, session.get(Message, made["message_id"]).number)
        if len(parts) == 7:
            return await view.vote(room, parts[6], data.get("optionIds") or []) if method == "POST" else view.poll(room, parts[6])

    if path.startswith("/apps/spreed/api/v4/call/"):
        view.room(parts[5])
        return {}  # calls are the gateway's own (services/gateway/calls.py)

    raise HTTPException(status_code=501, detail="The family chat cannot do that yet.")


async def wait_for_news(question: Question, last: int, timeout: float, limit: int) -> list[dict[str, Any]]:
    """Hold the request until something is newer than ``last``. No database session is held while waiting."""
    chat = _chat()
    ends = time.monotonic() + max(0.0, min(timeout, MAX_WAIT_S))
    token = unquote(question.path.rstrip("/").rsplit("/", 1)[-1])
    first = True
    while True:
        with Session(chat.engine) as session:
            view = View(session, question)
            room = view.room(token)
            bell = chat.hub.bell(room.id)  # hung up before looking, so nothing falls in between
            if first:
                view.read_up_to(room, last)  # what the phone already shows has been read, as in Talk
                first = False
            found = view.news(room, last, limit)
        left = ends - time.monotonic()
        if found or left <= 0:
            return found
        await asyncio.wait([bell], timeout=min(left, LOOK_AGAIN_S))


@router.post("/talk")
async def talk(question: Question, background: BackgroundTasks, session: Session = Depends(_db)) -> dict[str, Any]:
    """``{ok, data, message}``: what the execution service's Talk client gives for every question."""
    try:
        if question.method.upper() == "GET" and str(question.params.get("lookIntoFuture")) == "1":
            session.close()
            params = question.params
            return {"ok": True, "message": "", "data": await wait_for_news(
                question, int(params.get("lastKnownMessageId") or 0), float(params.get("timeout") or 25),
                max(1, min(int(params.get("limit") or 100), 200)),
            )}
        return {"ok": True, "data": await answer(session, question, background), "message": ""}
    except HTTPException as refused:
        session.rollback()
        return {"ok": False, "data": None, "message": str(refused.detail)}


@router.get("/internal/talk/rooms/{token}")
def room_of_token(token: str, session: Session = Depends(_db)) -> dict[str, str]:
    room = session.get(Room, room_key(token)) or session.get(Room, token)
    if room is None or room.archived_at is not None:
        raise HTTPException(status_code=404, detail="This conversation does not exist any more.")
    return {"room_id": room.id}


@router.get("/internal/talk/files/{number}")
def file_of_message(number: int, session: Session = Depends(_db)) -> dict[str, str]:
    """Where the file of a message is. Whether somebody may have it is decided when it is read."""
    row = session.exec(
        select(ChatFile).join(Message, col(Message.id) == ChatFile.message_id)
        .where(Message.number == number, col(ChatFile.deleted_at).is_(None))
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    return {"room_id": row.room_id, "file_id": row.id}


def next_number() -> Any:
    """The next free number, worked out by the database while it writes the row."""
    highest = select(func.coalesce(func.max(Message.number), 0)).scalar_subquery()
    changed = select(func.coalesce(func.max(ChatChange.number), 0)).scalar_subquery()
    return func.max(highest, changed) + 1
