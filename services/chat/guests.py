"""Guests of the family chat: relatives and friends a parent invites, and nobody else.

A guest is known here and nowhere else in Jarvis. There is no account in Identity and no key
any other service would accept, so there is no door that has to remember to stay shut. A guest
gets in with a single-use link from a parent, and from then on has a session that opens the
``/guest`` routes below: the rooms a parent put them in, from the moment they joined.

Two sides:

* ``/guests``: parents invite, pause and remove guests, and allow private messages between
  one guest and one child.
* ``/guest``: what a guest may do. Whatever has no route here is not possible.
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, update
from sqlmodel import Session, col, delete, select

from services.chat import files
from services.chat.models import ChatFile, ChatGuest, GuestEvent, GuestInvite, GuestSession, Message, Reaction, Room, RoomMember, utcnow
from services.common.secrets import secret_matches

#: Every guest's name in the chat starts with this; nobody in the household can have such a name.
PREFIX = "guest:"
INVITE_DAYS = 7
IDLE_DAYS = 30
MAX_TEXT = 4000
#: Per guest and five minutes: requests of any kind, and messages with reactions.
WINDOW_S = 300.0
MAX_REQUESTS = 600
MAX_POSTS = 60
#: What a guest can look at. Anything else would be a download.
VIEWABLE = ("image/", "audio/", "video/")

_requests: dict[str, deque[float]] = defaultdict(deque)
_posts: dict[str, deque[float]] = defaultdict(deque)


def is_guest(username: str) -> bool:
    return username.startswith(PREFIX)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(when: datetime) -> datetime:
    """SQLite gives times back without their zone; they were stored in UTC."""
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _db() -> Iterator[Session]:
    from services.chat import main as chat

    yield from chat.get_session()


def _internal(x_internal_secret: str = Header(default="")) -> None:
    from services.chat import main as chat

    if not chat.INTERNAL_SECRET or not secret_matches(x_internal_secret, chat.INTERNAL_SECRET):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _limit(counts: dict[str, deque[float]], username: str, most: int) -> None:
    now = time.monotonic()
    seen = counts[username]
    while seen and now - seen[0] > WINDOW_S:
        seen.popleft()
    if len(seen) >= most:
        raise HTTPException(status_code=429, detail="That was a lot at once. Please wait a few minutes.")
    seen.append(now)


def _note(session: Session, guest: str, action: str, by: str, detail: str = "") -> None:
    session.add(GuestEvent(guest=guest, action=action, by=by, detail=detail, at=utcnow()))


def names(session: Session, usernames: set[str]) -> dict[str, str]:
    """The names of the guests among these people, also of those who are gone."""
    wanted = [name for name in usernames if is_guest(name)]
    rows = session.exec(select(ChatGuest).where(col(ChatGuest.username).in_(wanted))).all() if wanted else []
    return {row.username: f"{row.name} (former guest)" if row.removed_at else row.name for row in rows}


def check_members(session: Session, actor_role: str, members: list[tuple[str, str]], kind: str) -> None:
    """The rules for putting a guest into a room, whichever way it is asked for."""
    from services.chat import main as chat

    guests = [name for name, _role in members if is_guest(name)]
    if not guests:
        return
    if not chat._is_parent_family_role(actor_role):
        raise HTTPException(status_code=403, detail="Only a parent can add a guest")
    for name in guests:
        row = session.get(ChatGuest, name)
        if row is None or row.removed_at is not None:
            raise HTTPException(status_code=400, detail="This guest does not exist")
    if kind == "dm" and any(chat._is_child_family_role(role) for _name, role in members):
        raise HTTPException(status_code=403, detail="Private messages between a guest and a child are switched on per pair")


# --- What parents do ---------------------------------------------------------

parents = APIRouter(prefix="/guests", dependencies=[Depends(_internal)])


def _parent(x_user_id: str = Header(default=""), x_family_role: str = Header(default="")) -> str:
    from services.chat import main as chat

    user = chat._require_user(x_user_id)
    if is_guest(user) or not chat._is_parent_family_role(chat._norm_role(x_family_role)):
        raise HTTPException(status_code=403, detail="Only parents manage guests")
    return user


class InviteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    room_ids: list[str] = Field(default_factory=list, max_length=50)


class PauseRequest(BaseModel):
    paused: bool


class PairRequest(BaseModel):
    allowed: bool
    family_role: str


def _guest_or_404(session: Session, username: str) -> ChatGuest:
    row = session.get(ChatGuest, username)
    if row is None or row.removed_at is not None:
        raise HTTPException(status_code=404, detail="Guest not found")
    return row


def _new_link(session: Session, guest: ChatGuest, parent: str) -> dict[str, Any]:
    """A fresh single-use link. The one before it stops working."""
    session.exec(delete(GuestInvite).where(col(GuestInvite.guest) == guest.username))
    token = secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(days=INVITE_DAYS)
    session.add(GuestInvite(token_hash=_hash(token), guest=guest.username, created_by=parent, expires_at=expires))
    _note(session, guest.username, "invited", parent)
    return {"username": guest.username, "name": guest.name, "token": token, "expires_at": expires.isoformat()}


def _child_rooms(session: Session, guest: str) -> list[tuple[Room, RoomMember]]:
    """The private rooms of this guest with a child, also those switched off."""
    from services.chat import main as chat

    mine = select(RoomMember.room_id).where(RoomMember.username == guest)
    rows = session.exec(
        select(Room, RoomMember)
        .join(RoomMember, col(RoomMember.room_id) == col(Room.id))
        .where(Room.kind == "dm", col(Room.id).in_(mine), RoomMember.username != guest)
    ).all()
    return [(room, other) for room, other in rows if chat._is_child_family_role(other.family_role)]


@parents.get("")
def list_guests(session: Session = Depends(_db), _parent_name: str = Depends(_parent)) -> dict[str, Any]:
    """All guests: where they are, which children they can write to, and what happened last."""
    out = []
    for guest in session.exec(select(ChatGuest).where(col(ChatGuest.removed_at).is_(None)).order_by(ChatGuest.name)).all():
        rooms = session.exec(
            select(Room).join(RoomMember, col(RoomMember.room_id) == col(Room.id)).where(
                RoomMember.username == guest.username, col(RoomMember.removed_at).is_(None),
                Room.kind == "group", col(Room.archived_at).is_(None),
            )
        ).all()
        invite = session.exec(select(GuestInvite).where(GuestInvite.guest == guest.username, col(GuestInvite.used_at).is_(None))).first()
        events = session.exec(
            select(GuestEvent).where(GuestEvent.guest == guest.username).order_by(col(GuestEvent.id).desc()).limit(20)
        ).all()
        out.append({
            "username": guest.username, "name": guest.name, "invited_by": guest.invited_by, "paused": guest.paused,
            "last_seen_at": _aware(guest.last_seen_at).isoformat() if guest.last_seen_at else None,
            "invite_expires_at": _aware(invite.expires_at).isoformat() if invite else None,
            "rooms": [{"id": room.id, "name": room.name} for room in rooms],
            "children": [other.username for room, other in _child_rooms(session, guest.username) if room.archived_at is None],
            "events": [{"action": e.action, "by": e.by, "detail": e.detail, "at": _aware(e.at).isoformat()} for e in events],
        })
    return {"guests": out}


@parents.post("")
def invite_guest(payload: InviteRequest, session: Session = Depends(_db), parent: str = Depends(_parent)) -> dict[str, Any]:
    """Invite somebody by name to group rooms the parent is in. The link is shown this once."""
    from services.chat import main as chat

    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(status_code=400, detail="A guest needs a name")
    for room_id in payload.room_ids:
        room = chat._room_or_404(session, room_id)
        chat._require_member(session, room_id, parent)
        if room.kind != "group":
            raise HTTPException(status_code=400, detail="Guests are invited to group rooms")
    guest = ChatGuest(username=f"{PREFIX}{secrets.token_hex(6)}", name=name, invited_by=parent)
    session.add(guest)
    now = utcnow()
    for room_id in dict.fromkeys(payload.room_ids):
        session.add(RoomMember(
            room_id=room_id, username=guest.username, role="guest", family_role="guest", added_by=parent, joined_at=now,
        ))
    link = _new_link(session, guest, parent)
    session.commit()
    return link


@parents.post("/{username}/link")
def new_link(username: str, session: Session = Depends(_db), parent: str = Depends(_parent)) -> dict[str, Any]:
    """A new link for a guest who signed out, was away for long or has a new phone."""
    link = _new_link(session, _guest_or_404(session, username), parent)
    session.commit()
    return link


@parents.patch("/{username}")
def pause_guest(
    username: str, payload: PauseRequest, session: Session = Depends(_db), parent: str = Depends(_parent),
) -> dict[str, Any]:
    """Shut a guest out for a while, or let them in again. It counts from the next request on."""
    guest = _guest_or_404(session, username)
    guest.paused = payload.paused
    session.add(guest)
    _note(session, username, "paused" if payload.paused else "let in again", parent)
    session.commit()
    return {"username": username, "paused": guest.paused}


@parents.put("/{username}/children/{child}")
def allow_child(
    username: str, child: str, payload: PairRequest, session: Session = Depends(_db), parent: str = Depends(_parent),
) -> dict[str, Any]:
    """Switch private messages between this guest and this child on or off."""
    from services.chat import main as chat

    _guest_or_404(session, username)
    child = child.strip().lower()
    if not chat._is_child_family_role(payload.family_role.strip().lower()):
        raise HTTPException(status_code=400, detail="This is not one of the children")
    now = utcnow()
    room = next((room for room, other in _child_rooms(session, username) if other.username == child), None)
    if payload.allowed and room is None:
        room = Room(id=str(uuid.uuid4()), kind="dm", name="", created_by=parent, created_at=now, updated_at=now, meta={})
        session.add(room)
        for name, role, family_role in ((username, "guest", "guest"), (child, "member", payload.family_role.strip().lower())):
            session.add(RoomMember(room_id=room.id, username=name, role=role, family_role=family_role, added_by=parent, joined_at=now))
    elif room is not None:
        room.archived_at = None if payload.allowed else now
        session.add(room)
    _note(session, username, "may write to a child" if payload.allowed else "may no longer write to a child", parent, child)
    session.commit()
    return {"username": username, "child": child, "allowed": payload.allowed}


@parents.delete("/{username}")
def remove_guest(
    username: str, background: BackgroundTasks, delete_messages: bool = False,
    session: Session = Depends(_db), parent: str = Depends(_parent),
) -> dict[str, Any]:
    """Remove a guest at once: their session, link and rooms. Their messages stay unless asked otherwise."""
    from services.chat import main as chat

    guest = _guest_or_404(session, username)
    now = utcnow()
    guest.removed_at, guest.last_seen_at = now, None
    session.add(guest)
    session.exec(delete(GuestSession).where(col(GuestSession.guest) == username))
    session.exec(delete(GuestInvite).where(col(GuestInvite.guest) == username))
    for member in session.exec(select(RoomMember).where(RoomMember.username == username, col(RoomMember.removed_at).is_(None))).all():
        member.removed_at = now
        session.add(member)
    _note(session, username, "removed", parent, "with their messages" if delete_messages else "")
    session.commit()
    if delete_messages:
        chat.purge_user(username, background, session)
    return {"username": username, "removed": True}


# --- What a guest does -------------------------------------------------------

guest_side = APIRouter(prefix="/guest", dependencies=[Depends(_internal)])


class AcceptRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class SayRequest(BaseModel):
    body: str = Field(max_length=MAX_TEXT)
    reply_to_id: str | None = None


class ReactRequest(BaseModel):
    emoji: str = Field(min_length=1, max_length=16)


class ReadRequest(BaseModel):
    message_id: str


def _me(x_guest_token: str = Header(default=""), session: Session = Depends(_db)) -> str:
    """The guest this session belongs to. Checked with every request, so a removal counts at once."""
    no = HTTPException(status_code=401, detail="Please ask for a new invitation link")
    row = session.get(GuestSession, _hash(x_guest_token)) if x_guest_token else None
    if row is None:
        raise no
    guest = session.get(ChatGuest, row.guest)
    now = utcnow()
    if guest is None or guest.removed_at is not None or now - _aware(row.last_used_at) > timedelta(days=IDLE_DAYS):
        session.delete(row)
        session.commit()
        raise no
    if guest.paused:
        raise HTTPException(status_code=403, detail="Your access is paused. Please ask the family.")
    _limit(_requests, guest.username, MAX_REQUESTS)
    if now - _aware(row.last_used_at) > timedelta(minutes=5) or guest.last_seen_at is None:
        row.last_used_at = guest.last_seen_at = now
        session.add(row)
        session.add(guest)
        session.commit()
    return guest.username


@guest_side.post("/accept")
def accept(payload: AcceptRequest, session: Session = Depends(_db)) -> dict[str, Any]:
    """Use an invitation link, once, and get a session for it."""
    key, now = _hash(payload.token), utcnow()
    invite = session.get(GuestInvite, key)
    guest = session.get(ChatGuest, invite.guest) if invite else None
    # One statement decides who was first when a link is opened twice at the same moment.
    used = session.exec(
        update(GuestInvite)
        .where(col(GuestInvite.token_hash) == key, col(GuestInvite.used_at).is_(None), col(GuestInvite.expires_at) > now)
        .values(used_at=now)
    )
    if guest is None or guest.removed_at is not None or used.rowcount != 1:
        session.rollback()
        raise HTTPException(status_code=404, detail="This link was used already or is too old. Please ask for a new one.")
    token = secrets.token_urlsafe(32)
    session.add(GuestSession(token_hash=_hash(token), guest=guest.username, created_at=now, last_used_at=now))
    guest.last_seen_at = now
    session.add(guest)
    _note(session, guest.username, "signed in", guest.username)
    session.commit()
    return {"name": guest.name, "token": token}


@guest_side.post("/sign-out")
def sign_out(x_guest_token: str = Header(default=""), session: Session = Depends(_db)) -> dict[str, Any]:
    row = session.get(GuestSession, _hash(x_guest_token)) if x_guest_token else None
    if row is not None:
        _note(session, row.guest, "signed out", row.guest)
        session.delete(row)
        session.commit()
    return {"status": "ok"}


def _membership(session: Session, room_id: str, me: str) -> RoomMember:
    """The guest's place in a room, or 404: they are not told which rooms exist."""
    from services.chat import main as chat

    room = session.get(Room, room_id)
    member = chat._active_member(session, room_id, me) if room and room.archived_at is None else None
    if member is None:
        raise HTTPException(status_code=404, detail="Room not found")
    return member


def _visible(member: RoomMember) -> tuple[Any, ...]:
    """Messages of the room since the guest joined it. What was said before is not theirs to read."""
    return (Message.room_id == member.room_id, Message.created_at >= member.joined_at)


def _message_or_404(session: Session, member: RoomMember, message_id: str) -> Message:
    message = session.exec(select(Message).where(*_visible(member), Message.id == message_id, col(Message.deleted_at).is_(None))).first()
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found")
    return message


def _show(session: Session, messages: list[Message], me: str) -> list[dict[str, Any]]:
    """Messages as a guest sees them: named field by field, so nothing new gets out by itself."""
    ids = [message.id for message in messages]
    people: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for reaction in session.exec(select(Reaction).where(col(Reaction.message_id).in_(ids))).all() if ids else []:
        people[reaction.message_id][reaction.emoji].add(reaction.username)
    called = names(session, {message.sender for message in messages})
    out = []
    for message in messages:
        gone = message.deleted_at is not None
        attachments = [] if gone else (message.meta or {}).get("attachments") or []
        out.append({
            "id": message.id,
            "sender": called.get(message.sender, message.sender),
            "household": message.sender not in called,
            "mine": message.sender == me,
            "text": "" if gone else message.body,
            "at": _aware(message.created_at).isoformat(),
            "edited": message.edited_at is not None,
            "deleted": gone,
            "reply_to_id": message.reply_to_id,
            "files": [
                {"id": a["file_id"], "type": a.get("type", ""), "preview": bool(a.get("preview")),
                 "viewable": str(a.get("type", "")).startswith(VIEWABLE)}
                for a in attachments if isinstance(a, dict) and a.get("file_id")
            ],
            "reactions": [
                {"emoji": emoji, "count": len(who), "mine": me in who} for emoji, who in people[message.id].items()
            ],
        })
    return out


@guest_side.get("/rooms")
def rooms(session: Session = Depends(_db), me: str = Depends(_me)) -> dict[str, Any]:
    from services.chat import main as chat

    mine = session.exec(
        select(Room, RoomMember).join(RoomMember, col(RoomMember.room_id) == col(Room.id)).where(
            RoomMember.username == me, col(RoomMember.removed_at).is_(None), col(Room.archived_at).is_(None),
        ).order_by(col(Room.updated_at).desc())
    ).all()
    out = []
    for room, member in mine:
        others = [m.username for m in chat._active_members(session, room.id) if m.username != me]
        called = names(session, set(others))
        newest = session.exec(
            select(Message).where(*_visible(member)).order_by(col(Message.created_at).desc(), col(Message.id).desc()).limit(1)
        ).first()
        out.append({
            "id": room.id, "kind": room.kind, "name": room.name, "people": [{"login": name, "name": called.get(name, "")} for name in others],
            "newest_at": _aware(newest.created_at).isoformat() if newest else None,
            "unread": newest is not None and newest.sender != me and newest.id != member.last_read_message_id,
        })
    guest = session.get(ChatGuest, me)
    session_row = session.exec(select(GuestSession).where(GuestSession.guest == me).order_by(col(GuestSession.last_used_at).desc())).first()
    access_until = (_aware(session_row.last_used_at) + timedelta(days=IDLE_DAYS)).isoformat() if session_row else None
    return {"name": guest.name if guest else "", "access_until": access_until, "rooms": out}


@guest_side.get("/rooms/{room_id}/messages")
def read_messages(
    room_id: str, before: str | None = None, limit: int = Query(default=50, ge=1, le=100),
    session: Session = Depends(_db), me: str = Depends(_me),
) -> dict[str, Any]:
    member = _membership(session, room_id, me)
    query = select(Message).where(*_visible(member))
    if before:
        at = _message_or_404(session, member, before)
        query = query.where(or_(
            col(Message.created_at) < at.created_at, (col(Message.created_at) == at.created_at) & (col(Message.id) < at.id),
        ))
    found = list(session.exec(query.order_by(col(Message.created_at).desc(), col(Message.id).desc()).limit(limit)).all())
    return {"messages": _show(session, found[::-1], me)}


async def _tell(room_id: str, kind: str, message: Message, session: Session) -> None:
    from services.chat import main as chat

    await chat.hub.broadcast(room_id, {"type": kind, "room_id": room_id, "message": chat._serialize_message(message, session=session)})


@guest_side.post("/rooms/{room_id}/messages")
async def say(room_id: str, payload: SayRequest, session: Session = Depends(_db), me: str = Depends(_me)) -> dict[str, Any]:
    member = _membership(session, room_id, me)
    text = payload.body.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Please write something first")
    if payload.reply_to_id:
        _message_or_404(session, member, payload.reply_to_id)
    _limit(_posts, me, MAX_POSTS)
    now = utcnow()
    message = Message(
        id=str(uuid.uuid4()), room_id=room_id, sender=me, kind="text", body=text, reply_to_id=payload.reply_to_id, created_at=now, meta={},
    )
    session.add(message)
    room = session.get(Room, room_id)
    if room is not None:
        room.updated_at = now
        session.add(room)
    session.commit()
    await _tell(room_id, "message.created", message, session)
    return _show(session, [message], me)[0]


@guest_side.put("/rooms/{room_id}/messages/{message_id}/reaction")
async def react(
    room_id: str, message_id: str, payload: ReactRequest, session: Session = Depends(_db), me: str = Depends(_me),
) -> dict[str, Any]:
    """Add a reaction, or take the same one back."""
    message = _message_or_404(session, _membership(session, room_id, me), message_id)
    emoji = payload.emoji.strip()
    if not emoji or any(ch.isalnum() and ch.isascii() and ch not in "0123456789" for ch in emoji):
        raise HTTPException(status_code=400, detail="A reaction is an emoji")
    _limit(_posts, me, MAX_POSTS)
    had = session.exec(
        select(Reaction).where(Reaction.message_id == message.id, Reaction.username == me, Reaction.emoji == emoji)
    ).first()
    if had:
        session.delete(had)
    else:
        session.add(Reaction(message_id=message.id, room_id=room_id, username=me, emoji=emoji, created_at=utcnow()))
    session.commit()
    await _tell(room_id, "message.updated", message, session)
    return _show(session, [message], me)[0]


@guest_side.post("/rooms/{room_id}/read")
def read(room_id: str, payload: ReadRequest, session: Session = Depends(_db), me: str = Depends(_me)) -> dict[str, Any]:
    member = _membership(session, room_id, me)
    member.last_read_message_id = _message_or_404(session, member, payload.message_id).id
    session.add(member)
    session.commit()
    return {"status": "ok"}


@guest_side.get("/rooms/{room_id}/files/{file_id}")
async def look_at_file(
    room_id: str, file_id: str, preview: bool = False, session: Session = Depends(_db), me: str = Depends(_me),
    byte_range: str | None = Header(default=None, alias="Range"),
) -> StreamingResponse:
    """A picture, recording or video of the room, to look at: no name to save it under, and not kept."""
    from services.chat import main as chat

    member = _membership(session, room_id, me)
    row = session.get(ChatFile, file_id)
    if row is None or row.room_id != room_id or row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="File not found")
    _message_or_404(session, member, row.message_id)
    if files.download_headers(row.name, row.content_type)["Content-Type"] != row.content_type:
        raise HTTPException(status_code=403, detail="Guests can look at pictures, videos and recordings only")
    answer = await chat.stored_file(session, row, preview, byte_range)
    answer.headers["Content-Disposition"] = "inline"
    answer.headers["Cache-Control"] = "no-store"
    return answer
